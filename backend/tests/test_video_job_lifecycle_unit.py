"""Pure-Python stdlib unit tests for WICPS video job lifecycle, cancellation,
controllable subprocess termination, portrait render dimension scaling,
FFmpeg command safety, output validation, and watchdog staleness classification.

Executes directly via ``python3 -m unittest -v backend/tests/test_video_job_lifecycle_unit.py``
with zero third-party dependencies.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.video_job_lifecycle import (  # noqa: E402
    ActiveVideoJobRegistry,
    DEFAULT_MIN_RENDERED_VIDEO_BYTES,
    STATUS_CANCELLED,
    STATUS_CANCEL_REQUESTED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PROCESSING,
    STATUS_QUEUED,
    VideoJobCancelledError,
    VideoRenderError,
    VideoRenderTimeoutError,
    build_ffmpeg_transcode_command,
    can_cancel_status,
    can_retry_status,
    can_transition_video_job_status,
    compute_render_dimensions,
    compute_stage_progress,
    evaluate_job_staleness,
    run_cancellable_ffmpeg,
    run_cancellable_subprocess,
    validate_rendered_video_file,
)


class VideoJobLifecycleStateMachineTests(unittest.TestCase):
    def test_allowed_and_forbidden_state_transitions(self) -> None:
        self.assertTrue(can_transition_video_job_status(STATUS_QUEUED, STATUS_PROCESSING))
        self.assertTrue(can_transition_video_job_status(STATUS_QUEUED, STATUS_CANCEL_REQUESTED))
        self.assertTrue(can_transition_video_job_status(STATUS_QUEUED, STATUS_CANCELLED))
        self.assertTrue(can_transition_video_job_status(STATUS_PROCESSING, STATUS_CANCEL_REQUESTED))
        self.assertTrue(can_transition_video_job_status(STATUS_CANCEL_REQUESTED, STATUS_CANCELLED))
        self.assertTrue(can_transition_video_job_status(STATUS_CANCELLED, STATUS_QUEUED))
        self.assertTrue(can_transition_video_job_status(STATUS_FAILED, STATUS_QUEUED))

        # Forbidden transitions: completed is terminal; cancelled/cancel_requested can NEVER complete
        self.assertFalse(can_transition_video_job_status(STATUS_COMPLETED, STATUS_CANCELLED))
        self.assertFalse(can_transition_video_job_status(STATUS_COMPLETED, STATUS_CANCEL_REQUESTED))
        self.assertFalse(can_transition_video_job_status(STATUS_CANCEL_REQUESTED, STATUS_COMPLETED))
        self.assertFalse(can_transition_video_job_status(STATUS_CANCELLED, STATUS_COMPLETED))

        self.assertTrue(can_cancel_status(STATUS_QUEUED))
        self.assertTrue(can_cancel_status(STATUS_PROCESSING))
        self.assertFalse(can_cancel_status(STATUS_CANCEL_REQUESTED))
        self.assertFalse(can_cancel_status(STATUS_CANCELLED))
        self.assertFalse(can_cancel_status(STATUS_COMPLETED))
        self.assertFalse(can_cancel_status(STATUS_FAILED))

        self.assertTrue(can_retry_status(STATUS_FAILED))
        self.assertTrue(can_retry_status(STATUS_CANCELLED))
        self.assertFalse(can_retry_status(STATUS_QUEUED))
        self.assertFalse(can_retry_status(STATUS_PROCESSING))
        self.assertFalse(can_retry_status(STATUS_COMPLETED))

    def test_monotonic_stage_progress_never_regresses_or_fakes_100(self) -> None:
        p = 0
        sequence = [
            ("loading_video", 0.5),
            ("sampling_frames", 1.0),
            ("detecting_animals", 0.5),
            ("detecting_animals", 1.0),
            ("tracking_animals", 1.0),
            ("matching_animal_identities", 1.0),
            ("rendering_annotated_video", 0.05),
            ("rendering_annotated_video", 0.50),
            ("rendering_annotated_video", 1.0),
            ("uploading_output", 0.99),
        ]
        for stage, frac in sequence:
            nxt = compute_stage_progress(stage, frac, previous_progress=p)
            self.assertGreaterEqual(nxt, p)
            self.assertLess(nxt, 100)
            p = nxt

        # Regression attempt is clamped to previous progress
        regressed = compute_stage_progress("loading_video", 0.0, previous_progress=78)
        self.assertEqual(regressed, 78)

        # Only completed reaches 100
        self.assertEqual(compute_stage_progress("completed", 1.0, previous_progress=95), 100)

    def test_portrait_1080x1920_render_dimensions_downscale_longest_edge(self) -> None:
        # Root cause fix for 210733.mp4 (1080x1920): longest edge 1920 -> 1280, width 1080 -> 720
        out_w, out_h = compute_render_dimensions(1080, 1920, max_dimension=1280)
        self.assertEqual((out_w, out_h), (720, 1280))
        self.assertEqual(out_w % 2, 0)
        self.assertEqual(out_h % 2, 0)

        # Landscape 1920x1080 -> 1280x720
        self.assertEqual(compute_render_dimensions(1920, 1080, max_dimension=1280), (1280, 720))

        # Small clips are not upscaled
        self.assertEqual(compute_render_dimensions(640, 480, max_dimension=1280), (640, 480))


class FfmpegSafetyAndSubprocessControlTests(unittest.TestCase):
    def test_ffmpeg_command_builder_enforces_list_threads_and_path_confinement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inp = base / "in.mp4"
            out = base / "out.mp4"
            cmd = build_ffmpeg_transcode_command(
                "/usr/bin/ffmpeg",
                inp,
                out,
                allowed_dir=base,
                threads=2,
            )
            self.assertIsInstance(cmd, list)
            self.assertIn("-nostdin", cmd)
            self.assertIn("-threads", cmd)
            self.assertEqual(cmd[cmd.index("-threads") + 1], "2")
            self.assertIn("+faststart", cmd)

            # Path traversal outside allowed temp dir must raise ValueError
            with self.assertRaises(ValueError):
                build_ffmpeg_transcode_command(
                    "/usr/bin/ffmpeg",
                    base.parent / "escaped.mp4",
                    out,
                    allowed_dir=base,
                )

    def test_cancellable_subprocess_terminates_only_target_job_promptly(self) -> None:
        registry = ActiveVideoJobRegistry()
        handle_target = registry.register("job-target", 1, "worker-a")
        handle_sibling = registry.register("job-sibling", 1, "worker-a")

        sibling_completed = threading.Event()
        sibling_errors: list[Exception] = []

        def _run_sibling() -> None:
            try:
                res = run_cancellable_subprocess(
                    [sys.executable, "-c", "import time; time.sleep(0.8); print('ok')"],
                    timeout_seconds=10.0,
                    cancel_handle=handle_sibling,
                    poll_interval_seconds=0.05,
                )
                self.assertEqual(res.returncode, 0)
                sibling_completed.set()
            except Exception as exc:
                sibling_errors.append(exc)

        t_sibling = threading.Thread(target=_run_sibling)
        t_sibling.start()

        # Cancel target job after 0.25s while it runs a 30s sleep process
        def _trigger_cancel() -> None:
            time.sleep(0.25)
            registry.request_cancel(
                "job-target",
                reason="Operator pressed cancel",
                terminate_timeout_seconds=2.0,
            )

        t_cancel = threading.Thread(target=_trigger_cancel)
        t_cancel.start()

        started = time.monotonic()
        with self.assertRaises(VideoJobCancelledError) as ctx:
            run_cancellable_subprocess(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                timeout_seconds=20.0,
                cancel_handle=handle_target,
                poll_interval_seconds=0.05,
                terminate_timeout_seconds=2.0,
            )
        elapsed = time.monotonic() - started
        t_cancel.join(timeout=3.0)
        t_sibling.join(timeout=5.0)

        self.assertIn("Operator pressed cancel", str(ctx.exception))
        self.assertLess(elapsed, 4.0)
        self.assertTrue(sibling_completed.is_set(), f"Sibling job failed: {sibling_errors}")
        self.assertEqual(sibling_errors, [])

    def test_subprocess_render_timeout_kills_hung_process_and_raises(self) -> None:
        hb_calls: list[float] = []
        started = time.monotonic()
        with self.assertRaises(VideoRenderTimeoutError):
            run_cancellable_subprocess(
                [sys.executable, "-c", "import time; time.sleep(20)"],
                timeout_seconds=0.8,
                heartbeat_callback=lambda elapsed: hb_calls.append(elapsed),
                heartbeat_interval_seconds=0.3,
                poll_interval_seconds=0.05,
                terminate_timeout_seconds=2.0,
            )
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 4.0)
        self.assertGreaterEqual(len(hb_calls), 1)

    def _write_fake_ffmpeg(self, base: Path, name: str, body: str) -> Path:
        script = base / name
        script.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
        script.chmod(0o755)
        fake_scripts = getattr(self, "_fake_ffmpeg_scripts", None)
        if fake_scripts is None:
            fake_scripts = {}
            self._fake_ffmpeg_scripts = fake_scripts

            def build_test_command(
                ffmpeg_bin: str,
                input_path: Path,
                output_path: Path,
                **kwargs: object,
            ) -> list[str]:
                fake_script = fake_scripts.get(str(ffmpeg_bin))
                if fake_script is None:
                    return build_ffmpeg_transcode_command(
                        ffmpeg_bin,
                        input_path,
                        output_path,
                        **kwargs,
                    )
                return [sys.executable, str(fake_script), str(output_path)]

            command_patcher = patch(
                "app.services.video_job_lifecycle.build_ffmpeg_transcode_command",
                side_effect=build_test_command,
            )
            command_patcher.start()
            self.addCleanup(command_patcher.stop)
        fake_scripts[str(script)] = script
        return script

    def test_ffmpeg_success_default_and_none_min_output_bytes(self) -> None:
        """Regression for NameError: name 'min_bytes' is not defined in run_cancellable_ffmpeg."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inp = base / "raw.mp4"
            out_default = base / "web_default.mp4"
            out_none = base / "web_none.mp4"
            out_custom = base / "web_custom.mp4"
            inp.write_bytes(b"source-raw-mp4")

            fake_ok = self._write_fake_ffmpeg(
                base,
                "fake_ffmpeg_ok.py",
                (
                    "import pathlib, sys\n"
                    "out_path = pathlib.Path(sys.argv[-1])\n"
                    "out_path.write_bytes(b'\\x00\\x00\\x00\\x18ftypisom' + (b'\\x01' * 244))\n"
                    "sys.exit(0)\n"
                ),
            )

            # 1. Successful FFmpeg rendering with omitted min_output_bytes (uses default 128)
            size_default = run_cancellable_ffmpeg(
                str(fake_ok),
                inp,
                out_default,
                allowed_dir=base,
                timeout_seconds=5.0,
            )
            self.assertEqual(size_default, 256)
            self.assertTrue(out_default.is_file())
            self.assertGreaterEqual(size_default, DEFAULT_MIN_RENDERED_VIDEO_BYTES)

            # 2. Explicit min_output_bytes=None safely falls back to DEFAULT_MIN_RENDERED_VIDEO_BYTES
            size_none = run_cancellable_ffmpeg(
                str(fake_ok),
                inp,
                out_none,
                allowed_dir=base,
                timeout_seconds=5.0,
                min_output_bytes=None,
            )
            self.assertEqual(size_none, 256)
            self.assertTrue(out_none.is_file())

            # 3. Output smaller than custom configured min_output_bytes is rejected and cleaned up
            with self.assertRaises(VideoRenderError) as small_ctx:
                run_cancellable_ffmpeg(
                    str(fake_ok),
                    inp,
                    out_custom,
                    allowed_dir=base,
                    timeout_seconds=5.0,
                    min_output_bytes=512,
                )
            self.assertIn("256 bytes < minimum 512 bytes", str(small_ctx.exception))
            self.assertFalse(out_custom.exists(), "Truncated output file must be cleaned up")

    def test_ffmpeg_rejects_missing_empty_corrupt_and_nonzero_exit_and_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inp = base / "raw.mp4"
            inp.write_bytes(b"placeholder")

            # Missing output file (exit 0 without creating output)
            fake_missing = self._write_fake_ffmpeg(base, "fake_missing.py", "import sys; sys.exit(0)\n")
            out_missing = base / "missing.mp4"
            with self.assertRaises(VideoRenderError) as missing_ctx:
                run_cancellable_ffmpeg(str(fake_missing), inp, out_missing, allowed_dir=base, timeout_seconds=5.0)
            self.assertIn("missing", str(missing_ctx.exception).lower())

            # Zero-byte output file -> rejected & cleaned up
            fake_zero = self._write_fake_ffmpeg(
                base,
                "fake_zero.py",
                "import pathlib, sys; pathlib.Path(sys.argv[-1]).write_bytes(b''); sys.exit(0)\n",
            )
            out_zero = base / "zero.mp4"
            with self.assertRaises(VideoRenderError) as zero_ctx:
                run_cancellable_ffmpeg(str(fake_zero), inp, out_zero, allowed_dir=base, timeout_seconds=5.0)
            self.assertIn("empty", str(zero_ctx.exception).lower())
            self.assertFalse(out_zero.exists(), "Zero-byte output must be cleaned up")

            # Corrupt non-MP4 header -> rejected & cleaned up
            fake_corrupt = self._write_fake_ffmpeg(
                base,
                "fake_corrupt.py",
                "import pathlib, sys; pathlib.Path(sys.argv[-1]).write_bytes(b'NOT_MP4' * 40); sys.exit(0)\n",
            )
            out_corrupt = base / "corrupt.mp4"
            with self.assertRaises(VideoRenderError) as corrupt_ctx:
                run_cancellable_ffmpeg(str(fake_corrupt), inp, out_corrupt, allowed_dir=base, timeout_seconds=5.0)
            self.assertIn("ftyp", str(corrupt_ctx.exception).lower())
            self.assertFalse(out_corrupt.exists(), "Corrupt output must be cleaned up")

            # Non-zero exit code -> captures exit code & stderr and cleans up partial file
            fake_fail = self._write_fake_ffmpeg(
                base,
                "fake_ffmpeg_fail.py",
                (
                    "import pathlib, sys\n"
                    "pathlib.Path(sys.argv[-1]).write_bytes(b'partial-corrupt')\n"
                    "sys.stderr.write('libx264 encoder error: invalid frame size\\n')\n"
                    "sys.exit(2)\n"
                ),
            )
            out_fail = base / "fail.mp4"
            with self.assertRaises(VideoRenderError) as fail_ctx:
                run_cancellable_ffmpeg(str(fake_fail), inp, out_fail, allowed_dir=base, timeout_seconds=5.0)
            self.assertEqual(fail_ctx.exception.returncode, 2)
            self.assertIn("invalid frame size", fail_ctx.exception.stderr)
            self.assertFalse(out_fail.exists(), "Partial output from failed FFmpeg must be cleaned up")

            # Direct validator checks
            self.assertEqual(
                validate_rendered_video_file(
                    self._write_valid_mp4(base / "good.mp4", 212),
                    min_bytes=None,
                ),
                212,
            )

    def _write_valid_mp4(self, path: Path, total_bytes: int = 212) -> Path:
        header = b"\x00\x00\x00\x18ftypisom"
        path.write_bytes(header + (b"\x00" * max(0, total_bytes - len(header))))
        return path

    def test_ffmpeg_timeout_and_cancellation_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inp = base / "raw.mp4"
            inp.write_bytes(b"placeholder")

            # Fake hanging FFmpeg that writes partial bytes then sleeps
            fake_hang = self._write_fake_ffmpeg(
                base,
                "fake_hang.py",
                (
                    "import pathlib, sys, time\n"
                    "pathlib.Path(sys.argv[-1]).write_bytes(b'\\x00\\x00\\x00\\x18ftypisom' + b'x' * 200)\n"
                    "time.sleep(20)\n"
                ),
            )

            # Timeout kills process, raises VideoRenderTimeoutError, and removes partial output
            out_timeout = base / "timeout.mp4"
            with self.assertRaises(VideoRenderTimeoutError):
                run_cancellable_ffmpeg(
                    str(fake_hang),
                    inp,
                    out_timeout,
                    allowed_dir=base,
                    timeout_seconds=0.6,
                    terminate_timeout_seconds=2.0,
                )
            self.assertFalse(out_timeout.exists(), "Partial output must be removed on FFmpeg timeout")

            # Cancellation during FFmpeg rendering terminates process, raises VideoJobCancelledError,
            # and cleans up the partial output file
            registry = ActiveVideoJobRegistry()
            handle = registry.register("job-ffmpeg-cancel", 1, "worker-1")
            out_cancel = base / "cancelled.mp4"

            def _cancel_soon() -> None:
                time.sleep(0.25)
                registry.request_cancel("job-ffmpeg-cancel", reason="User clicked cancel", terminate_timeout_seconds=2.0)

            t = threading.Thread(target=_cancel_soon)
            t.start()
            with self.assertRaises(VideoJobCancelledError) as cancel_ctx:
                run_cancellable_ffmpeg(
                    str(fake_hang),
                    inp,
                    out_cancel,
                    allowed_dir=base,
                    timeout_seconds=10.0,
                    cancel_handle=handle,
                    terminate_timeout_seconds=2.0,
                )
            t.join(timeout=3.0)
            self.assertIn("User clicked cancel", str(cancel_ctx.exception))
            self.assertFalse(out_cancel.exists(), "Partial output must be removed on FFmpeg cancellation")



class WatchdogStalenessEvaluationTests(unittest.TestCase):
    def test_slow_job_with_fresh_heartbeat_is_not_killed(self) -> None:
        now = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)
        decision = evaluate_job_staleness(
            status=STATUS_PROCESSING,
            last_heartbeat_at=now - timedelta(seconds=15),
            started_at=now - timedelta(minutes=20),
            updated_at=now - timedelta(seconds=15),
            worker_id="worker-1",
            current_worker_id="worker-1",
            is_locally_active=True,
            now=now,
            stale_threshold_seconds=180,
        )
        self.assertFalse(decision.is_stale)
        self.assertIsNone(decision.recommended_status)

    def test_stale_processing_job_stuck_at_78_is_recovered_to_failed(self) -> None:
        now = datetime(2026, 12, 15, 10, 10, 0, tzinfo=timezone.utc)
        decision = evaluate_job_staleness(
            status=STATUS_PROCESSING,
            last_heartbeat_at=now - timedelta(seconds=400),
            started_at=now - timedelta(minutes=10),
            updated_at=now - timedelta(seconds=400),
            worker_id="dead-worker-old",
            current_worker_id="worker-new",
            is_locally_active=False,
            now=now,
            stale_threshold_seconds=180,
        )
        self.assertTrue(decision.is_stale)
        self.assertEqual(decision.recommended_status, STATUS_FAILED)
        self.assertIn("stalled", (decision.reason or "").lower())

    def test_startup_recovery_detects_dead_worker_orphan(self) -> None:
        now = datetime(2026, 12, 15, 10, 10, 0, tzinfo=timezone.utc)
        decision = evaluate_job_staleness(
            status=STATUS_PROCESSING,
            last_heartbeat_at=now - timedelta(seconds=90),
            started_at=now - timedelta(minutes=3),
            updated_at=now - timedelta(seconds=90),
            worker_id="old-container-pid-12",
            current_worker_id="new-container-pid-1",
            is_locally_active=False,
            now=now,
            stale_threshold_seconds=180,
            startup_orphan_mode=True,
        )
        self.assertTrue(decision.is_stale)
        self.assertEqual(decision.recommended_status, STATUS_FAILED)

    def test_orphaned_cancel_requested_job_finalizes_to_cancelled(self) -> None:
        now = datetime(2026, 12, 15, 10, 10, 0, tzinfo=timezone.utc)
        decision = evaluate_job_staleness(
            status=STATUS_CANCEL_REQUESTED,
            last_heartbeat_at=now - timedelta(seconds=60),
            started_at=now - timedelta(minutes=4),
            updated_at=now - timedelta(seconds=45),
            cancellation_requested_at=now - timedelta(seconds=45),
            worker_id="old-worker",
            current_worker_id="new-worker",
            is_locally_active=False,
            now=now,
            cancel_grace_seconds=30,
        )
        self.assertTrue(decision.is_stale)
        self.assertEqual(decision.recommended_status, STATUS_CANCELLED)


if __name__ == "__main__":
    unittest.main()
