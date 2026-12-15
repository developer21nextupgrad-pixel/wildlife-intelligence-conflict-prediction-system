"""Pure-Python video job lifecycle state machine, cancellation controller,
controllable FFmpeg subprocess runner, and stale-job staleness evaluator.

This module intentionally uses only the Python standard library so all core
concurrency, cancellation, subprocess termination, progress monotonicity, and
watchdog classification invariants can be verified directly via ``unittest``
without requiring ML runtimes or database engines.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import signal
import subprocess
import threading
import time

logger = logging.getLogger("wicps.video_job_lifecycle")

# Minimum valid rendered MP4 output size in bytes (covers ftyp + minimal moov/mdat framing).
# Matches the existing validation threshold across video rendering and upload verification.
DEFAULT_MIN_RENDERED_VIDEO_BYTES = 128

# Canonical lowercase status values matching existing WICPS database & frontend conventions.
STATUS_QUEUED = "queued"
STATUS_PROCESSING = "processing"
STATUS_CANCEL_REQUESTED = "cancel_requested"
STATUS_CANCELLED = "cancelled"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"

ALL_VIDEO_JOB_STATUSES = frozenset(
    {
        STATUS_QUEUED,
        STATUS_PROCESSING,
        STATUS_CANCEL_REQUESTED,
        STATUS_CANCELLED,
        STATUS_COMPLETED,
        STATUS_FAILED,
    }
)

ACTIVE_VIDEO_JOB_STATUSES = frozenset(
    {
        STATUS_QUEUED,
        STATUS_PROCESSING,
        STATUS_CANCEL_REQUESTED,
    }
)

TERMINAL_VIDEO_JOB_STATUSES = frozenset(
    {
        STATUS_COMPLETED,
        STATUS_FAILED,
        STATUS_CANCELLED,
    }
)

CANCELLABLE_VIDEO_JOB_STATUSES = frozenset(
    {
        STATUS_QUEUED,
        STATUS_PROCESSING,
    }
)

RETRYABLE_VIDEO_JOB_STATUSES = frozenset(
    {
        STATUS_FAILED,
        STATUS_CANCELLED,
    }
)

ALLOWED_VIDEO_JOB_TRANSITIONS: dict[str, frozenset[str]] = {
    STATUS_QUEUED: frozenset(
        {
            STATUS_PROCESSING,
            STATUS_CANCEL_REQUESTED,
            STATUS_CANCELLED,
            STATUS_FAILED,
        }
    ),
    STATUS_PROCESSING: frozenset(
        {
            STATUS_PROCESSING,
            STATUS_CANCEL_REQUESTED,
            STATUS_CANCELLED,
            STATUS_COMPLETED,
            STATUS_FAILED,
        }
    ),
    STATUS_CANCEL_REQUESTED: frozenset(
        {
            STATUS_CANCEL_REQUESTED,
            STATUS_CANCELLED,
            STATUS_FAILED,
        }
    ),
    STATUS_CANCELLED: frozenset(
        {
            STATUS_QUEUED,  # explicit retry
        }
    ),
    STATUS_FAILED: frozenset(
        {
            STATUS_QUEUED,  # explicit retry
        }
    ),
    STATUS_COMPLETED: frozenset(),
}

# Canonical stage names and monotonic progress ranges (0-100).
# Progress NEVER reaches 100 until output rendering, validation, storage upload, and DB commit succeed.
STAGE_PROGRESS_RANGES: dict[str, tuple[int, int]] = {
    "queued": (0, 2),
    "loading_video": (2, 10),
    "sampling_frames": (10, 18),
    "detecting_animals": (18, 56),
    "extracting_and_detecting": (18, 56),
    "tracking_animals": (56, 66),
    "aggregating_tracks": (56, 66),
    "matching_animal_identities": (66, 76),
    "rendering_annotated_video": (76, 90),
    "uploading_output": (90, 98),
    "uploading_processed_video": (90, 98),
    "completed": (100, 100),
    "cancel_requested": (0, 99),
    "cancelled": (0, 99),
    "failed": (0, 99),
}


class VideoJobCancelledError(RuntimeError):
    """Raised internally when a running video job hits a cancellation checkpoint."""

    def __init__(self, reason: str | None = None) -> None:
        self.reason = (reason or "Cancelled by user").strip()[:255]
        super().__init__(self.reason)


class VideoRenderError(RuntimeError):
    """Raised when annotated video rendering or FFmpeg transcoding fails."""

    def __init__(
        self,
        message: str,
        *,
        returncode: int | None = None,
        stderr: str = "",
    ) -> None:
        self.returncode = returncode
        self.stderr = stderr
        super().__init__(message)


class VideoRenderTimeoutError(VideoRenderError):
    """Raised when annotated video rendering or FFmpeg transcoding exceeds the configured timeout."""


def normalize_status(status: str | None) -> str:
    return (status or "").strip().lower()


def is_terminal_status(status: str | None) -> bool:
    return normalize_status(status) in TERMINAL_VIDEO_JOB_STATUSES


def is_active_status(status: str | None) -> bool:
    return normalize_status(status) in ACTIVE_VIDEO_JOB_STATUSES


def can_cancel_status(status: str | None) -> bool:
    return normalize_status(status) in CANCELLABLE_VIDEO_JOB_STATUSES


def can_retry_status(status: str | None) -> bool:
    return normalize_status(status) in RETRYABLE_VIDEO_JOB_STATUSES


def can_transition_video_job_status(current_status: str, next_status: str) -> bool:
    cur = normalize_status(current_status)
    nxt = normalize_status(next_status)
    allowed = ALLOWED_VIDEO_JOB_TRANSITIONS.get(cur)
    if allowed is None:
        return False
    return nxt in allowed


def compute_stage_progress(
    stage: str,
    fraction: float = 0.0,
    *,
    previous_progress: int = 0,
) -> int:
    """Compute bounded, monotonic progress percent for a given processing stage.

    Guarantees:
    - Non-terminal stages are clamped strictly to [0, 99].
    - Only ``completed`` returns 100.
    - Progress never moves backwards within the same execution attempt.
    """
    clean_stage = (stage or "").strip().lower()
    if clean_stage == "completed":
        return 100

    clamped_fraction = max(0.0, min(1.0, float(fraction)))
    low, high = STAGE_PROGRESS_RANGES.get(clean_stage, (0, 95))
    computed = int(round(low + (high - low) * clamped_fraction))
    computed = max(0, min(99, computed))
    prev = max(0, min(99, int(previous_progress)))
    return max(prev, computed)


def compute_render_dimensions(
    src_width: int,
    src_height: int,
    max_dimension: int = 1280,
) -> tuple[int, int]:
    """Compute even output dimensions bounded on the LONGEST edge.

    Fixes the portrait 1080x1920 OOM/hang bug where checking only width left
    vertical videos unscaled at 1080x1920 (~2.07MP/frame) instead of scaling
    to 720x1280 (~0.92MP/frame, 56% lower libx264 memory and CPU load).
    """
    safe_w = max(2, int(src_width))
    safe_h = max(2, int(src_height))
    limit = max(64, int(max_dimension))
    longest_edge = max(safe_w, safe_h)
    scale = min(1.0, limit / float(longest_edge))
    out_w = max(2, int(round(safe_w * scale)) // 2 * 2)
    out_h = max(2, int(round(safe_h * scale)) // 2 * 2)
    return out_w, out_h


def _is_within_directory(path: Path, directory: Path) -> bool:
    try:
        path.resolve().relative_to(directory.resolve())
        return True
    except ValueError:
        return False


def build_ffmpeg_transcode_command(
    ffmpeg_bin: str,
    input_path: Path,
    output_path: Path,
    *,
    allowed_dir: Path | None = None,
    threads: int = 2,
    preset: str = "veryfast",
    crf: int = 24,
) -> list[str]:
    """Construct a safe, shell-free, memory-bounded FFmpeg H.264/faststart command list."""
    if not ffmpeg_bin or not str(ffmpeg_bin).strip():
        raise ValueError("ffmpeg_bin must be a non-empty executable path.")

    in_path = Path(input_path)
    out_path = Path(output_path)
    if allowed_dir is not None:
        if not _is_within_directory(in_path, allowed_dir):
            raise ValueError("FFmpeg input path escapes the job temporary directory.")
        if not _is_within_directory(out_path, allowed_dir):
            raise ValueError("FFmpeg output path escapes the job temporary directory.")

    bounded_threads = max(1, min(8, int(threads)))
    bounded_crf = max(16, min(35, int(crf)))
    allowed_presets = {"ultrafast", "superfast", "veryfast", "faster", "fast", "medium"}
    safe_preset = preset if preset in allowed_presets else "veryfast"

    return [
        str(ffmpeg_bin),
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        "-threads",
        str(bounded_threads),
        "-i",
        str(in_path),
        "-c:v",
        "libx264",
        "-preset",
        safe_preset,
        "-crf",
        str(bounded_crf),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-an",
        str(out_path),
    ]


def terminate_process_safely(
    proc: subprocess.Popen[bytes] | subprocess.Popen[str],
    *,
    timeout_seconds: float = 10.0,
) -> int | None:
    """Terminate ONLY the target child process (and its isolated process group on POSIX).

    Never terminates the parent backend process or unrelated worker jobs.
    Sends SIGTERM -> bounded wait -> SIGKILL -> final wait.
    """
    if proc.poll() is not None:
        return proc.returncode

    wait_budget = max(0.2, float(timeout_seconds))
    pid = getattr(proc, "pid", None)
    use_pgroup = os.name != "nt" and isinstance(pid, int) and pid > 0 and pid != os.getpid()

    try:
        if use_pgroup:
            try:
                pgid = os.getpgid(pid)
                if pgid != os.getpgrp():
                    os.killpg(pgid, signal.SIGTERM)
                else:
                    proc.terminate()
            except ProcessLookupError:
                return proc.poll()
            except PermissionError:
                proc.terminate()
        else:
            proc.terminate()
    except ProcessLookupError:
        return proc.poll()
    except Exception:
        logger.debug("Graceful terminate failed for pid=%s", pid, exc_info=True)

    try:
        return proc.wait(timeout=wait_budget)
    except subprocess.TimeoutExpired:
        pass

    # Escalate to SIGKILL only on the target child / process group
    try:
        if use_pgroup:
            try:
                pgid = os.getpgid(pid)
                if pgid != os.getpgrp():
                    os.killpg(pgid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                return proc.poll()
            except PermissionError:
                proc.kill()
        else:
            proc.kill()
    except ProcessLookupError:
        return proc.poll()
    except Exception:
        logger.debug("Force kill failed for pid=%s", pid, exc_info=True)

    try:
        return proc.wait(timeout=min(5.0, wait_budget))
    except subprocess.TimeoutExpired:
        return proc.poll()


@dataclass
class JobExecutionHandle:
    """Tracks live cooperative cancellation and child subprocesses for ONE video job."""

    job_id: str
    execution_attempt: int
    worker_id: str
    cancel_event: threading.Event = field(default_factory=threading.Event)
    finished_event: threading.Event = field(default_factory=threading.Event)
    cancel_reason: str | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _active_processes: set[subprocess.Popen] = field(default_factory=set, repr=False)

    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise VideoJobCancelledError(self.cancel_reason)

    def register_process(self, proc: subprocess.Popen) -> None:
        should_terminate_now = False
        with self._lock:
            self._active_processes.add(proc)
            should_terminate_now = self.cancel_event.is_set()
        if should_terminate_now:
            terminate_process_safely(proc, timeout_seconds=2.0)

    def unregister_process(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._active_processes.discard(proc)

    def request_cancel(
        self,
        reason: str | None = None,
        *,
        terminate_timeout_seconds: float = 10.0,
    ) -> list[int]:
        """Signal cooperative cancellation and terminate any active subprocesses for THIS job only."""
        with self._lock:
            if reason and not self.cancel_reason:
                self.cancel_reason = reason.strip()[:255]
            self.cancel_event.set()
            procs = list(self._active_processes)

        terminated_pids: list[int] = []
        for proc in procs:
            if proc.poll() is None:
                if proc.pid:
                    terminated_pids.append(proc.pid)
                terminate_process_safely(proc, timeout_seconds=terminate_timeout_seconds)
        return terminated_pids

    def mark_finished(self) -> None:
        self.finished_event.set()

    def wait_until_finished(self, timeout: float = 2.0) -> bool:
        return self.finished_event.wait(timeout=max(0.0, float(timeout)))


class ActiveVideoJobRegistry:
    """Thread-safe registry mapping active job_id -> JobExecutionHandle."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._handles: dict[str, JobExecutionHandle] = {}

    def register(self, job_id: str, execution_attempt: int, worker_id: str) -> JobExecutionHandle:
        handle = JobExecutionHandle(
            job_id=job_id,
            execution_attempt=execution_attempt,
            worker_id=worker_id,
        )
        with self._lock:
            self._handles[job_id] = handle
        return handle

    def get(self, job_id: str) -> JobExecutionHandle | None:
        with self._lock:
            return self._handles.get(job_id)

    def unregister(self, job_id: str, handle: JobExecutionHandle | None = None) -> None:
        with self._lock:
            existing = self._handles.get(job_id)
            if existing is not None and (handle is None or existing is handle):
                existing.mark_finished()
                self._handles.pop(job_id, None)

    def request_cancel(
        self,
        job_id: str,
        *,
        reason: str | None = None,
        terminate_timeout_seconds: float = 10.0,
    ) -> tuple[JobExecutionHandle | None, list[int]]:
        handle = self.get(job_id)
        if handle is None:
            return None, []
        pids = handle.request_cancel(
            reason=reason,
            terminate_timeout_seconds=terminate_timeout_seconds,
        )
        return handle, pids

    def active_job_ids(self) -> list[str]:
        with self._lock:
            return list(self._handles.keys())


def _resolve_min_output_bytes(min_bytes: int | None) -> int:
    """Resolve optional minimum output-size threshold safely to a positive integer."""
    if min_bytes is None:
        return DEFAULT_MIN_RENDERED_VIDEO_BYTES
    return max(1, int(min_bytes))


def validate_rendered_video_file(
    path: Path,
    *,
    min_bytes: int | None = DEFAULT_MIN_RENDERED_VIDEO_BYTES,
    require_mp4_header: bool = True,
) -> int:
    """Verify rendered output exists, is a regular file, meets minimum size, and has valid MP4 header."""
    effective_min_bytes = _resolve_min_output_bytes(min_bytes)
    if not path.exists() or not path.is_file():
        raise VideoRenderError(f"Rendered video file is missing: {path.name}")
    size = path.stat().st_size
    if size == 0:
        raise VideoRenderError(
            f"Rendered video file is empty (0 bytes, minimum {effective_min_bytes} bytes): {path.name}"
        )
    if size < effective_min_bytes:
        raise VideoRenderError(
            f"Rendered video file is truncated ({size} bytes < minimum {effective_min_bytes} bytes): {path.name}"
        )
    if require_mp4_header:
        with path.open("rb") as fh:
            header = fh.read(32)
        if len(header) < 12 or header[4:8] != b"ftyp":
            raise VideoRenderError(
                f"Rendered video file does not have a valid MP4 ftyp header: {path.name}"
            )
    return size


def run_cancellable_subprocess(
    cmd: list[str],
    *,
    timeout_seconds: float,
    cancel_handle: JobExecutionHandle | None = None,
    heartbeat_callback: Callable[[float], None] | None = None,
    heartbeat_interval_seconds: float = 5.0,
    poll_interval_seconds: float = 0.2,
    terminate_timeout_seconds: float = 10.0,
    external_cancel_check: Callable[[], bool] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Run an external command (e.g., FFmpeg) via ``subprocess.Popen`` with:
    - ``shell=False`` and isolated POSIX process group (``start_new_session=True``)
    - Cooperative cancellation checks (both in-memory event and optional DB check)
    - Strict wall-clock render timeout enforcement
    - Periodic heartbeat callback during long runs
    - Guaranteed stderr draining (avoids pipe-buffer deadlocks!) and process cleanup in ``finally``.
    """
    if not cmd or not isinstance(cmd, list):
        raise ValueError("Command must be a non-empty argument list.")

    if cancel_handle is not None:
        cancel_handle.raise_if_cancelled()
    if external_cancel_check is not None and external_cancel_check():
        raise VideoJobCancelledError("Cancelled before subprocess start")

    popen_kwargs: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "shell": False,
    }
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)  # noqa: S603
    if cancel_handle is not None:
        cancel_handle.register_process(proc)

    stdout_chunks: list[bytes] = []
    stderr_chunks: list[bytes] = []
    max_capture_bytes = 65536

    def _drain_stream(stream, target: list[bytes]) -> None:
        captured = 0
        try:
            if stream is None:
                return
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                if captured < max_capture_bytes:
                    remaining = max_capture_bytes - captured
                    target.append(chunk[:remaining])
                    captured += min(len(chunk), remaining)
        except Exception:
            pass

    t_out = threading.Thread(target=_drain_stream, args=(proc.stdout, stdout_chunks), daemon=True)
    t_err = threading.Thread(target=_drain_stream, args=(proc.stderr, stderr_chunks), daemon=True)
    t_out.start()
    t_err.start()

    start_monotonic = time.monotonic()
    last_heartbeat = start_monotonic
    deadline = start_monotonic + max(0.5, float(timeout_seconds))
    hb_interval = max(0.5, float(heartbeat_interval_seconds))
    poll_sleep = max(0.05, min(0.5, float(poll_interval_seconds)))

    try:
        while True:
            if cancel_handle is not None and cancel_handle.is_cancelled():
                terminate_process_safely(proc, timeout_seconds=terminate_timeout_seconds)
                raise VideoJobCancelledError(cancel_handle.cancel_reason)

            if external_cancel_check is not None and external_cancel_check():
                terminate_process_safely(proc, timeout_seconds=terminate_timeout_seconds)
                raise VideoJobCancelledError("Cancelled by user")

            rc = proc.poll()
            if rc is not None:
                break

            now_m = time.monotonic()
            if now_m >= deadline:
                terminate_process_safely(proc, timeout_seconds=terminate_timeout_seconds)
                t_err.join(timeout=1.0)
                stderr_text = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
                raise VideoRenderTimeoutError(
                    f"Video rendering exceeded timeout of {int(round(timeout_seconds))}s",
                    returncode=proc.returncode,
                    stderr=stderr_text[:1000],
                )

            if heartbeat_callback is not None and (now_m - last_heartbeat) >= hb_interval:
                elapsed = now_m - start_monotonic
                try:
                    heartbeat_callback(elapsed)
                except Exception:
                    logger.debug("Subprocess heartbeat callback error", exc_info=True)
                last_heartbeat = now_m

            time.sleep(poll_sleep)

        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)

        # Re-check cancellation after process exit in case request_cancel() terminated
        # the child process concurrently right before proc.poll() returned non-None.
        if cancel_handle is not None and cancel_handle.is_cancelled():
            raise VideoJobCancelledError(cancel_handle.cancel_reason)
        if external_cancel_check is not None and external_cancel_check():
            raise VideoJobCancelledError("Cancelled by user")

        return subprocess.CompletedProcess(
            args=cmd,
            returncode=int(proc.returncode or 0),
            stdout=b"".join(stdout_chunks),
            stderr=b"".join(stderr_chunks),
        )
    finally:
        if proc.poll() is None:
            terminate_process_safely(proc, timeout_seconds=terminate_timeout_seconds)
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        if cancel_handle is not None:
            cancel_handle.unregister_process(proc)


def run_cancellable_ffmpeg(
    ffmpeg_bin: str,
    input_path: Path,
    output_path: Path,
    *,
    allowed_dir: Path | None = None,
    timeout_seconds: float = 180.0,
    threads: int = 2,
    cancel_handle: JobExecutionHandle | None = None,
    heartbeat_callback: Callable[[float], None] | None = None,
    heartbeat_interval_seconds: float = 5.0,
    terminate_timeout_seconds: float = 10.0,
    external_cancel_check: Callable[[], bool] | None = None,
    min_output_bytes: int | None = DEFAULT_MIN_RENDERED_VIDEO_BYTES,
    require_mp4_header: bool = True,
) -> int:
    """Execute FFmpeg H.264/faststart transcoding with full cancellation, timeout,
    stderr diagnostics, partial-output cleanup, and output validation.
    Returns validated output file size in bytes.
    """
    resolved_min_bytes = _resolve_min_output_bytes(min_output_bytes)
    cmd = build_ffmpeg_transcode_command(
        ffmpeg_bin=ffmpeg_bin,
        input_path=input_path,
        output_path=output_path,
        allowed_dir=allowed_dir,
        threads=threads,
    )

    def _cleanup_partial_output() -> None:
        try:
            if output_path.resolve() != input_path.resolve() and output_path.exists():
                output_path.unlink(missing_ok=True)
        except OSError:
            pass

    try:
        result = run_cancellable_subprocess(
            cmd,
            timeout_seconds=timeout_seconds,
            cancel_handle=cancel_handle,
            heartbeat_callback=heartbeat_callback,
            heartbeat_interval_seconds=heartbeat_interval_seconds,
            terminate_timeout_seconds=terminate_timeout_seconds,
            external_cancel_check=external_cancel_check,
        )
        if cancel_handle is not None:
            cancel_handle.raise_if_cancelled()
        if external_cancel_check is not None and external_cancel_check():
            raise VideoJobCancelledError("Cancelled after FFmpeg subprocess exit")

        if result.returncode != 0:
            stderr_text = (result.stderr or b"").decode("utf-8", errors="replace").strip()
            summary = stderr_text.splitlines()[-1] if stderr_text else "no stderr output"
            raise VideoRenderError(
                f"FFmpeg transcoding failed (exit code {result.returncode}): {summary[:300]}",
                returncode=result.returncode,
                stderr=stderr_text[:1000],
            )

        out_size = validate_rendered_video_file(
            output_path,
            min_bytes=resolved_min_bytes,
            require_mp4_header=require_mp4_header,
        )

        # Final race guard before returning success
        if cancel_handle is not None:
            cancel_handle.raise_if_cancelled()
        if external_cancel_check is not None and external_cancel_check():
            raise VideoJobCancelledError("Cancelled before FFmpeg completion handoff")

        return out_size
    except BaseException:
        _cleanup_partial_output()
        raise


@dataclass(frozen=True)
class StaleJobDecision:
    is_stale: bool
    recommended_status: str | None
    reason: str | None
    age_seconds: float


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def evaluate_job_staleness(
    *,
    status: str,
    last_heartbeat_at: datetime | None,
    started_at: datetime | None,
    updated_at: datetime | None,
    cancellation_requested_at: datetime | None = None,
    worker_id: str | None = None,
    current_worker_id: str | None = None,
    is_locally_active: bool = False,
    now: datetime | None = None,
    stale_threshold_seconds: int = 180,
    cancel_grace_seconds: int = 30,
    startup_orphan_mode: bool = False,
) -> StaleJobDecision:
    """Classify whether an active video job is genuinely stalled/orphaned vs. legitimately busy.

    Key reliability rules:
    - Slow jobs with fresh ``last_heartbeat_at`` are NEVER falsely killed.
    - Jobs actively tracked in the local worker registry with fresh heartbeat are healthy.
    - Jobs in ``cancel_requested`` whose worker died or failed to finish within ``cancel_grace_seconds``
      transition safely to ``cancelled`` (never stuck forever in ``cancel_requested``).
    - During startup recovery (``startup_orphan_mode=True``), a ``processing`` job owned by a
      different (dead) ``worker_id`` or with no worker_id whose heartbeat/update exceeds the
      threshold — or any ``processing`` job not running in this single-node worker on restart —
      is transitioned to ``failed`` with an explicit diagnostic message (never silently marked
      ``cancelled`` unless cancellation was actually requested).
    """
    norm_status = normalize_status(status)
    if norm_status not in {STATUS_PROCESSING, STATUS_CANCEL_REQUESTED}:
        return StaleJobDecision(False, None, None, 0.0)

    now_utc = _as_utc(now) or datetime.now(timezone.utc)
    threshold = max(10, int(stale_threshold_seconds))
    cancel_grace = max(5, int(cancel_grace_seconds))

    hb = _as_utc(last_heartbeat_at)
    started = _as_utc(started_at)
    updated = _as_utc(updated_at)
    cancel_req = _as_utc(cancellation_requested_at)

    reference_ts = hb or updated or started
    age_seconds = max(0.0, (now_utc - reference_ts).total_seconds()) if reference_ts else float(threshold + 1)

    if norm_status == STATUS_CANCEL_REQUESTED:
        cancel_ref = cancel_req or hb or updated or started
        cancel_age = max(0.0, (now_utc - cancel_ref).total_seconds()) if cancel_ref else float(cancel_grace + 1)
        if not is_locally_active and (
            startup_orphan_mode
            or (current_worker_id and worker_id and worker_id != current_worker_id and cancel_age >= cancel_grace)
            or cancel_age >= cancel_grace
        ):
            return StaleJobDecision(
                is_stale=True,
                recommended_status=STATUS_CANCELLED,
                reason=(
                    f"Cancellation finalized by watchdog after worker did not respond for "
                    f"{int(round(cancel_age))}s."
                ),
                age_seconds=cancel_age,
            )
        return StaleJobDecision(False, None, None, cancel_age)

    # norm_status == STATUS_PROCESSING
    if is_locally_active and age_seconds < threshold:
        return StaleJobDecision(False, None, None, age_seconds)

    if startup_orphan_mode and not is_locally_active:
        # On server startup/restart, if the job belonged to a previous worker instance or has no heartbeat,
        # only recover it if its heartbeat is stale OR it explicitly belonged to a different worker_id
        # whose heartbeat is no longer updating (at least > 2x heartbeat interval / startup orphan).
        if worker_id and current_worker_id and worker_id != current_worker_id and age_seconds >= min(threshold, 60):
            return StaleJobDecision(
                is_stale=True,
                recommended_status=STATUS_FAILED,
                reason=(
                    f"Worker instance '{worker_id}' stopped unexpectedly before completing this video "
                    f"(last heartbeat {int(round(age_seconds))}s ago). Retry processing to run again."
                ),
                age_seconds=age_seconds,
            )
        if age_seconds >= threshold:
            return StaleJobDecision(
                is_stale=True,
                recommended_status=STATUS_FAILED,
                reason=(
                    f"Video processing stalled without worker heartbeat for {int(round(age_seconds))}s "
                    f"(threshold {threshold}s), likely due to a worker restart or memory limit. "
                    f"Retry processing to run again."
                ),
                age_seconds=age_seconds,
            )
        return StaleJobDecision(False, None, None, age_seconds)

    if age_seconds >= threshold:
        return StaleJobDecision(
            is_stale=True,
            recommended_status=STATUS_FAILED,
            reason=(
                f"Video processing stalled without worker heartbeat for {int(round(age_seconds))}s "
                f"(threshold {threshold}s). Marked failed by watchdog; retry processing to run again."
            ),
            age_seconds=age_seconds,
        )

    return StaleJobDecision(False, None, None, age_seconds)
