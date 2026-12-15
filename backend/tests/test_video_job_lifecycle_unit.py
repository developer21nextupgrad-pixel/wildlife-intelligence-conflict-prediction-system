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

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.video_job_lifecycle import (  # noqa: E402
    ActiveVideoJobRegistry,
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

    def test_ffmpeg_failure_captures_exit_code_and_stderr_and_validates_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            inp = base / "raw.mp4"
            out = base / "web.mp4"
            inp.write_bytes(b"placeholder")

            # Use a tiny Python script as a fake failing ffmpeg binary
            fake_fail_bin = base / "fake_ffmpeg_fail.py"
            fake_fail_bin.write_text(
                "#!/usr/bin/env python3\n"
                "import sys\n"
                "sys.stderr.write('libx264 encoder error: invalid frame size\\n')\n"
                "sys.exit(2)\n",
                encoding="utf-8",
            )
            fake_fail_bin.chmod(0o755)

            with self.assertRaises(VideoRenderError) as ctx:
                run_cancellable_ffmpeg(
                    str(fake_fail_bin),
                    inp,
                    out,
                    allowed_dir=base,
                    timeout_seconds=5.0,
                )
            self.assertEqual(ctx.exception.returncode, 2)
            self.assertIn("invalid frame size", ctx.exception.stderr)

            # Missing output file fails validation
            with self.assertRaises(VideoRenderError):
                validate_rendered_video_file(base / "does_not_exist.mp4")

            # Empty output file fails validation
            empty_mp4 = base / "empty.mp4"
            empty_mp4.write_bytes(b"")
            with self.assertRaises(VideoRenderError):
                validate_rendered_video_file(empty_mp4)

            # Corrupt header fails validation
            bad_mp4 = base / "corrupt.mp4"
            bad_mp4.write_bytes(b"NOT_MP4_DATA" * 30)
            with self.assertRaises(VideoRenderError):
                validate_rendered_video_file(bad_mp4, require_mp4_header=True)

            # Valid ftyp MP4 header passes validation
            good_mp4 = base / "good.mp4"
            good_mp4.write_bytes(b"\x00\x00\x00\x18ftypisom" + (b"\x00" * 200))
            self.assertEqual(validate_rendered_video_file(good_mp4), 212)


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
