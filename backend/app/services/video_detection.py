"""Phase 1 Uploaded Video-Based Animal Detection & Tracking pipeline.

Architecture & DSA:
- Strict extension + container magic-byte + OpenCV decode validation.
- Configurable frame sampling (``sample_fps`` + ``max_sampled_frames``) using fast
  ``cap.grab()`` frame skipping so unnecessary frames are never decoded or inferred.
- Bounded ``collections.deque(maxlen=batch_size)`` micro-batch queue for controlled RAM usage.
- Reuses the exact existing ``AnimalDetectionPipeline`` (MegaDetector v5 + Google SpeciesNet).
- ByteTrack two-stage association tracker (``ByteTrackWildlifeTracker``) with O(1) hash map
  track lookups and deduplicated unique animal counts.
- O(1)-memory streaming annotated video writer with optional ``ffmpeg`` H.264 web-faststart
  transcoding (``shell=False`` on internal temp paths) and guaranteed temp cleanup.
- Bounded background ``ThreadPoolExecutor`` worker pool so normal API requests never block
  and Render/CPU memory stays strictly controlled.
"""

from __future__ import annotations

from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import shutil
import socket
import tempfile
import threading
import time
from typing import Any, Callable
import uuid

import cv2
import numpy as np
from PIL import Image
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.models.animal_intelligence import AnimalEmbedding, ReidMatch
from app.models.video_detection import VideoDetectionEvent, VideoDetectionJob
from app.services.animal_detection import AnimalDetectionPipeline, get_animal_detection_pipeline
from app.services.megadescriptor import MegaDescriptorExtractor, get_megadescriptor_extractor
from app.services.reid_service import ResolvedIdentityOutcome, resolve_animal_identity
from app.services.storage import ObjectStorageBackend, get_storage_backend
from app.services.video_consensus_helpers import (
    reconcile_event_fields_with_track_consensus,
    resolve_track_reid_species_fields,
)
from app.services.video_job_lifecycle import (
    ActiveVideoJobRegistry,
    DEFAULT_MIN_RENDERED_VIDEO_BYTES,
    JobExecutionHandle,
    STATUS_CANCELLED,
    STATUS_CANCEL_REQUESTED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PROCESSING,
    STATUS_QUEUED,
    VideoJobCancelledError,
    VideoRenderError,
    VideoRenderTimeoutError,
    compute_render_dimensions,
    compute_stage_progress,
    evaluate_job_staleness,
    is_terminal_status,
    run_cancellable_ffmpeg,
    validate_rendered_video_file,
)
from app.services.video_tracker import ByteTrackWildlifeTracker, TrackedDetectionEvent

logger = logging.getLogger("wicps.video_detection")

SUPPORTED_VIDEO_DETECTION_EXTENSIONS: dict[str, str] = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".avi": "video/x-msvideo",
}

MIN_VIDEO_WIDTH = 64
MIN_VIDEO_HEIGHT = 64
MAX_VIDEO_WIDTH = 7680
MAX_VIDEO_HEIGHT = 4320

# Distinct BGR box colors per track_id (high contrast against forest/grassland)
_TRACK_BGR_PALETTE: tuple[tuple[int, int, int], ...] = (
    (129, 185, 16),   # Emerald
    (11, 158, 245),   # Amber
    (212, 182, 6),    # Cyan
    (246, 92, 139),   # Violet
    (94, 63, 244),    # Rose
    (235, 130, 56),   # Sky Blue
    (22, 204, 132),   # Lime
)


class UnsupportedVideoFormatError(ValueError):
    """Raised when uploaded video format/container is unsupported (HTTP 415)."""


class VideoValidationError(ValueError):
    """Raised when uploaded video is corrupted, unreadable, or exceeds limits (HTTP 422)."""


@dataclass(frozen=True)
class ValidatedVideoMetadata:
    filename: str
    extension: str
    content_type: str
    file_size_bytes: int
    width: int
    height: int
    source_fps: float
    total_frames: int
    duration_seconds: float
    sampled_frames_count: int


def _check_video_magic_bytes(path: Path, ext: str) -> bool:
    """Validates container header bytes to block renamed non-video payloads."""
    try:
        with path.open("rb") as handle:
            header = handle.read(32)
    except OSError:
        return False

    if len(header) < 12:
        return False

    if ext in {".mp4", ".mov"}:
        # ISO Base Media File Format / QuickTime atoms at offset 4
        atom = header[4:8]
        return atom in {b"ftyp", b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot"}

    if ext == ".avi":
        return header[0:4] == b"RIFF" and header[8:12] == b"AVI "

    return False


def compute_sampled_frame_indices(
    *,
    total_frames: int,
    source_fps: float,
    sample_fps: float,
    max_sampled_frames: int,
) -> list[int]:
    """Deterministically selects frame indices to run inference on without processing every frame."""
    if total_frames <= 0:
        return [0]

    safe_source_fps = source_fps if source_fps > 0.1 else 25.0
    safe_sample_fps = max(0.1, min(sample_fps, safe_source_fps))
    step = max(1, int(round(safe_source_fps / safe_sample_fps)))

    indices = list(range(0, total_frames, step))
    if not indices:
        indices = [0]

    if len(indices) > max_sampled_frames:
        # Uniformly downsample indices across the full video duration so tail events aren't dropped
        lin = np.linspace(0, len(indices) - 1, num=max_sampled_frames, dtype=int)
        indices = sorted({indices[int(i)] for i in lin})

    return indices


def validate_and_probe_video_file(
    video_path: Path,
    filename: str,
    *,
    sample_fps: float,
    max_upload_mb: int,
    max_duration_seconds: float,
    max_sampled_frames: int,
) -> ValidatedVideoMetadata:
    """Validates video extension, magic bytes, file size, decodeability, resolution, and duration."""
    clean_name = Path(filename or "upload.mp4").name
    ext = Path(clean_name).suffix.lower()
    if ext not in SUPPORTED_VIDEO_DETECTION_EXTENSIONS:
        raise UnsupportedVideoFormatError(
            f"Unsupported video format '{ext or 'none'}'. Supported formats: MP4, MOV, AVI."
        )

    if not video_path.is_file():
        raise VideoValidationError("Uploaded video file could not be read.")

    file_size = int(video_path.stat().st_size)
    if file_size <= 0:
        raise VideoValidationError("Uploaded video file is empty (0 bytes).")

    max_bytes = max_upload_mb * 1024 * 1024
    if file_size > max_bytes:
        raise VideoValidationError(
            f"Video exceeds maximum allowed size ({max_upload_mb} MB)."
        )

    if not _check_video_magic_bytes(video_path, ext):
        raise UnsupportedVideoFormatError(
            f"File '{clean_name}' does not match a valid {ext.upper().lstrip('.')} video container signature."
        )

    cap = cv2.VideoCapture(str(video_path))
    try:
        if not cap.isOpened():
            raise VideoValidationError(
                f"Uploaded video '{clean_name}' could not be opened by OpenCV decoder."
            )

        ok, first_frame = cap.read()
        if not ok or first_frame is None or first_frame.size == 0:
            raise VideoValidationError(
                f"Uploaded video '{clean_name}' contains no decodable video frames."
            )

        height, width = first_frame.shape[:2]
        if width < MIN_VIDEO_WIDTH or height < MIN_VIDEO_HEIGHT:
            raise VideoValidationError(
                f"Video resolution {width}x{height} is below minimum supported {MIN_VIDEO_WIDTH}x{MIN_VIDEO_HEIGHT}."
            )
        if width > MAX_VIDEO_WIDTH or height > MAX_VIDEO_HEIGHT:
            raise VideoValidationError(
                f"Video resolution {width}x{height} exceeds maximum allowed {MAX_VIDEO_WIDTH}x{MAX_VIDEO_HEIGHT}."
            )

        reported_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        source_fps = reported_fps if 0.5 <= reported_fps <= 240.0 else 25.0
        reported_frames = int(round(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0))

        if reported_frames <= 0:
            # Count frames safely via grab() if container header omitted frame count
            counted = 1
            max_probe_frames = int(max_duration_seconds * source_fps) + 60
            while counted < max_probe_frames and cap.grab():
                counted += 1
            total_frames = counted
        else:
            total_frames = reported_frames

        duration_seconds = round(total_frames / max(0.5, source_fps), 3)
        if duration_seconds > max_duration_seconds:
            raise VideoValidationError(
                f"Video duration ({duration_seconds:.1f}s) exceeds maximum allowed limit ({max_duration_seconds:.0f}s)."
            )

        sampled = compute_sampled_frame_indices(
            total_frames=total_frames,
            source_fps=source_fps,
            sample_fps=sample_fps,
            max_sampled_frames=max_sampled_frames,
        )

        return ValidatedVideoMetadata(
            filename=clean_name[:255],
            extension=ext,
            content_type=SUPPORTED_VIDEO_DETECTION_EXTENSIONS[ext],
            file_size_bytes=file_size,
            width=int(width),
            height=int(height),
            source_fps=round(source_fps, 3),
            total_frames=int(total_frames),
            duration_seconds=duration_seconds,
            sampled_frames_count=len(sampled),
        )
    finally:
        cap.release()


def _format_hud_timestamp(seconds: float) -> str:
    total = max(0.0, float(seconds))
    mins = int(total // 60)
    secs = total - mins * 60
    return f"{mins:02d}:{secs:04.1f}"


def draw_detections_on_frame(
    frame_bgr: np.ndarray,
    events: list[TrackedDetectionEvent],
    *,
    timestamp_seconds: float,
    unique_animals_so_far: int,
    track_animal_codes: dict[int, str] | None = None,
) -> np.ndarray:
    """Draws bounding boxes, stable track IDs, permanent Animal IDs (when matched), species labels, and HUD."""
    annotated = frame_bgr.copy()
    h, w = annotated.shape[:2]
    font = cv2.FONT_HERSHEY_SIMPLEX
    scale = max(0.45, min(0.8, w / 1100.0))
    thickness = max(1, int(round(scale * 2.2)))

    # Semi-transparent top telemetry HUD bar
    hud_h = max(28, int(round(h * 0.065)))
    overlay = annotated.copy()
    cv2.rectangle(overlay, (0, 0), (w, hud_h), (15, 23, 42), -1)
    cv2.addWeighted(overlay, 0.72, annotated, 0.28, 0.0, annotated)
    hud_text = (
        f"WICPS VIDEO AI  |  {_format_hud_timestamp(timestamp_seconds)}  |  "
        f"Active: {len(events)}  |  Unique Animals: {unique_animals_so_far}"
    )
    cv2.putText(
        annotated,
        hud_text,
        (10, int(hud_h * 0.68)),
        font,
        max(0.42, scale * 0.85),
        (167, 243, 208),
        max(1, thickness - 1),
        cv2.LINE_AA,
    )

    for ev in events:
        bbox = ev.bbox or {}
        x1 = int(round(float(bbox.get("xmin", 0.0)) * w))
        y1 = int(round(float(bbox.get("ymin", 0.0)) * h))
        bw = int(round(float(bbox.get("width", 0.0)) * w))
        bh = int(round(float(bbox.get("height", 0.0)) * h))
        x1 = max(0, min(w - 2, x1))
        y1 = max(0, min(h - 2, y1))
        x2 = max(x1 + 1, min(w - 1, x1 + max(1, bw)))
        y2 = max(y1 + 1, min(h - 1, y1 + max(1, bh)))

        color = _TRACK_BGR_PALETTE[(ev.track_id - 1) % len(_TRACK_BGR_PALETTE)]
        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, max(2, thickness))

        display_conf = (
            ev.calibrated_confidence
            if ev.calibrated_confidence is not None
            else ev.species_confidence
        )
        conf_pct = int(round(max(0.0, min(1.0, float(display_conf))) * 100))
        animal_code = track_animal_codes.get(ev.track_id) if track_animal_codes else None
        sp_display = ev.species_label
        if ev.needs_review and "uncertain" not in sp_display.lower() and "unknown" not in sp_display.lower():
            sp_display = f"{sp_display} (uncertain)"
        if animal_code:
            label = f"{animal_code} (T#{ev.track_id}) {sp_display} {conf_pct}%"
        else:
            label = f"#{ev.track_id} {sp_display} {conf_pct}%"
        (tw, th), baseline = cv2.getTextSize(label, font, scale, max(1, thickness - 1))
        label_y1 = max(hud_h + 2, y1 - th - baseline - 8)
        label_y2 = min(h - 1, label_y1 + th + baseline + 8)
        label_x2 = min(w - 1, x1 + tw + 10)
        cv2.rectangle(annotated, (x1, label_y1), (label_x2, label_y2), color, -1)
        cv2.putText(
            annotated,
            label,
            (x1 + 5, label_y2 - baseline - 3),
            font,
            scale,
            (255, 255, 255),
            max(1, thickness - 1),
            cv2.LINE_AA,
        )

    return annotated


def _transcode_to_h264_faststart(
    input_mp4: Path,
    output_mp4: Path,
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
) -> bool:
    """Re-encodes OpenCV's mp4v output into browser-compatible H.264/yuv420p with +faststart.

    Returns ``False`` ONLY when ``ffmpeg`` is not installed on the host.
    When ``ffmpeg`` IS installed, raises ``VideoJobCancelledError``, ``VideoRenderTimeoutError``,
    or ``VideoRenderError`` on cancellation, timeout, non-zero exit code, or invalid output file
    so broken renders are never silently masked.
    """
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        logger.warning(
            "ffmpeg binary not found in PATH; serving OpenCV mp4v output without H.264 transcode."
        )
        return False

    out_size = run_cancellable_ffmpeg(
        ffmpeg_bin=ffmpeg_bin,
        input_path=input_mp4,
        output_path=output_mp4,
        allowed_dir=allowed_dir,
        timeout_seconds=timeout_seconds,
        threads=threads,
        cancel_handle=cancel_handle,
        heartbeat_callback=heartbeat_callback,
        heartbeat_interval_seconds=heartbeat_interval_seconds,
        terminate_timeout_seconds=terminate_timeout_seconds,
        external_cancel_check=external_cancel_check,
        min_output_bytes=min_output_bytes,
        require_mp4_header=True,
    )
    logger.info(
        "FFmpeg H.264 faststart transcode succeeded output=%s size_bytes=%d",
        output_mp4.name,
        out_size,
    )
    return True


def render_annotated_video(
    *,
    source_video_path: Path,
    output_dir: Path,
    source_fps: float,
    sample_fps: float,
    events_by_frame: dict[int, list[TrackedDetectionEvent]],
    best_frame_index: int | None,
    output_max_width: int = 1280,
    output_max_fps: float = 24.0,
    track_animal_codes: dict[int, str] | None = None,
    total_source_frames: int = 0,
    render_timeout_seconds: float = 180.0,
    ffmpeg_threads: int = 2,
    cancel_handle: JobExecutionHandle | None = None,
    external_cancel_check: Callable[[], bool] | None = None,
    progress_callback: Callable[[float], None] | None = None,
    heartbeat_callback: Callable[[], None] | None = None,
    heartbeat_interval_seconds: float = 10.0,
    terminate_timeout_seconds: float = 10.0,
) -> tuple[Path, str, Path | None]:
    """Streams the source video frame-by-frame (O(1) RAM), draws tracked boxes, writes MP4 + thumbnail.

    Reliability hardening:
    - Scales by the LONGEST edge (fixes 1080x1920 portrait videos exhausting memory/CPU in libx264).
    - Enforces cooperative cancellation and total render timeout across both OpenCV encoding and FFmpeg.
    - Emits intermediate progress and heartbeats during rendering so jobs never appear stuck at 78%.
    - Validates final output file existence, non-zero size, and MP4 container header before returning.
    """
    render_started = time.monotonic()
    total_budget = max(5.0, float(render_timeout_seconds))
    hb_interval = max(1.0, float(heartbeat_interval_seconds))

    def _check_cancel_and_timeout() -> None:
        if cancel_handle is not None:
            cancel_handle.raise_if_cancelled()
        if external_cancel_check is not None and external_cancel_check():
            raise VideoJobCancelledError("Cancelled during annotated video rendering")
        elapsed = time.monotonic() - render_started
        if elapsed >= total_budget:
            raise VideoRenderTimeoutError(
                f"Annotated video rendering exceeded timeout of {int(round(total_budget))}s"
            )

    _check_cancel_and_timeout()

    cap = cv2.VideoCapture(str(source_video_path))
    writer: cv2.VideoWriter | None = None
    raw_mp4 = output_dir / "annotated_raw.mp4"
    h264_mp4 = output_dir / "annotated_web.mp4"
    thumb_path = output_dir / "thumbnail.jpg"
    thumb_written = False

    safe_source_fps = source_fps if source_fps > 0.5 else 25.0
    frame_stride = max(
        1, int(round(safe_source_fps / max(1.0, min(safe_source_fps, output_max_fps))))
    )
    out_fps = max(1.0, safe_source_fps / frame_stride)
    hold_seconds = max(0.75, 1.5 / max(0.25, sample_fps))

    # Sorted sampled timestamps for O(1) advancing pointer lookup while streaming sequentially
    sampled_frames_sorted = sorted(events_by_frame.keys())
    sampled_ptr = -1
    seen_animal_track_ids: set[int] = set()
    last_active_events: list[TrackedDetectionEvent] = []
    last_active_ts: float = -1e9
    fallback_thumb_frame: np.ndarray | None = None

    try:
        if not cap.isOpened():
            raise VideoRenderError("Unable to re-open source video for annotation rendering.")

        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        estimated_total_frames = max(
            int(total_source_frames or 0),
            int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0),
            1,
        )
        if src_w <= 0 or src_h <= 0:
            ok_probe, probe_frame = cap.read()
            if not ok_probe or probe_frame is None:
                raise VideoRenderError("Failed to read source frame during video rendering.")
            src_h, src_w = probe_frame.shape[:2]
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

        out_w, out_h = compute_render_dimensions(src_w, src_h, max_dimension=output_max_width)
        logger.info(
            "Rendering annotated video src=%dx%d out=%dx%d fps=%.2f->%.2f stride=%d est_frames=%d timeout=%.0fs",
            src_w,
            src_h,
            out_w,
            out_h,
            safe_source_fps,
            out_fps,
            frame_stride,
            estimated_total_frames,
            total_budget,
        )

        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(raw_mp4), fourcc, out_fps, (out_w, out_h))
        if not writer.isOpened():
            raise VideoRenderError("OpenCV VideoWriter failed to initialize MP4 encoder.")

        frame_idx = 0
        written_frames = 0
        last_hb_ts = time.monotonic()
        last_progress_frac = 0.0

        while True:
            if frame_idx % 4 == 0:
                _check_cancel_and_timeout()

            should_write = (frame_idx % frame_stride == 0)
            is_best_thumb = (best_frame_index is not None and frame_idx == best_frame_index)
            if not should_write and not is_best_thumb:
                if not cap.grab():
                    break
                frame_idx += 1
                continue

            ok, frame = cap.read()
            if not ok or frame is None:
                break

            ts = frame_idx / safe_source_fps

            # Advance pointer to the latest sampled frame <= current frame_idx
            while (
                sampled_ptr + 1 < len(sampled_frames_sorted)
                and sampled_frames_sorted[sampled_ptr + 1] <= frame_idx
            ):
                sampled_ptr += 1
                s_idx = sampled_frames_sorted[sampled_ptr]
                s_events = events_by_frame[s_idx]
                for ev in s_events:
                    if ev.category == "animal":
                        seen_animal_track_ids.add(ev.track_id)
                last_active_events = s_events
                last_active_ts = s_idx / safe_source_fps

            current_events = (
                last_active_events if (ts - last_active_ts) <= hold_seconds else []
            )

            if frame.shape[1] != out_w or frame.shape[0] != out_h:
                frame = cv2.resize(frame, (out_w, out_h), interpolation=cv2.INTER_AREA)

            annotated = draw_detections_on_frame(
                frame,
                current_events,
                timestamp_seconds=ts,
                unique_animals_so_far=len(seen_animal_track_ids),
                track_animal_codes=track_animal_codes,
            )

            if should_write:
                writer.write(annotated)
                written_frames += 1

            if is_best_thumb and not thumb_written:
                cv2.imwrite(str(thumb_path), annotated)
                thumb_written = True
            elif fallback_thumb_frame is None:
                fallback_thumb_frame = annotated

            frame_idx += 1

            # Emit intermediate rendering progress (0.05..0.55 of rendering stage) and heartbeat
            now_m = time.monotonic()
            frame_frac = min(1.0, frame_idx / float(estimated_total_frames))
            stage_frac = 0.05 + 0.50 * frame_frac
            if progress_callback is not None and (stage_frac - last_progress_frac >= 0.08 or frame_idx == 1):
                progress_callback(stage_frac)
                last_progress_frac = stage_frac
            if heartbeat_callback is not None and (now_m - last_hb_ts) >= hb_interval:
                heartbeat_callback()
                last_hb_ts = now_m

        if written_frames <= 0:
            raise VideoRenderError("Annotated video renderer wrote zero output frames.")
    finally:
        if writer is not None:
            writer.release()
        cap.release()

    _check_cancel_and_timeout()

    if not thumb_written and fallback_thumb_frame is not None:
        cv2.imwrite(str(thumb_path), fallback_thumb_frame)
        thumb_written = thumb_path.is_file()

    validate_rendered_video_file(
        raw_mp4,
        min_bytes=DEFAULT_MIN_RENDERED_VIDEO_BYTES,
        require_mp4_header=False,
    )
    if progress_callback is not None:
        progress_callback(0.60)

    remaining_budget = max(5.0, total_budget - (time.monotonic() - render_started))

    def _ffmpeg_hb(_elapsed: float) -> None:
        if heartbeat_callback is not None:
            heartbeat_callback()
        if progress_callback is not None:
            # Gradually nudge progress from 0.65 -> 0.92 while FFmpeg encodes
            frac = min(0.92, 0.65 + 0.27 * min(1.0, _elapsed / max(5.0, remaining_budget * 0.5)))
            progress_callback(frac)

    transcoded = _transcode_to_h264_faststart(
        raw_mp4,
        h264_mp4,
        allowed_dir=output_dir,
        timeout_seconds=remaining_budget,
        threads=ffmpeg_threads,
        cancel_handle=cancel_handle,
        heartbeat_callback=_ffmpeg_hb,
        heartbeat_interval_seconds=min(hb_interval, 5.0),
        terminate_timeout_seconds=terminate_timeout_seconds,
        external_cancel_check=external_cancel_check,
    )

    _check_cancel_and_timeout()

    if transcoded:
        try:
            raw_mp4.unlink(missing_ok=True)
        except OSError:
            pass
        if progress_callback is not None:
            progress_callback(1.0)
        return h264_mp4, "video/mp4", (thumb_path if thumb_written else None)

    if progress_callback is not None:
        progress_callback(1.0)
    return raw_mp4, "video/mp4", (thumb_path if thumb_written else None)


def _crop_pil_from_bbox(pil_img: Image.Image, bbox: dict[str, Any]) -> Image.Image:
    w, h = pil_img.size
    if "pixel_width" in bbox and "pixel_height" in bbox and int(bbox.get("pixel_width") or 0) > 0:
        x0 = max(0, int(bbox.get("pixel_xmin", 0)))
        y0 = max(0, int(bbox.get("pixel_ymin", 0)))
        x1 = min(w, x0 + max(1, int(bbox.get("pixel_width", w - x0))))
        y1 = min(h, y0 + max(1, int(bbox.get("pixel_height", h - y0))))
    else:
        x0 = max(0, int(round(float(bbox.get("xmin", 0.0)) * w)))
        y0 = max(0, int(round(float(bbox.get("ymin", 0.0)) * h)))
        bw = max(1, int(round(float(bbox.get("width", 1.0)) * w)))
        bh = max(1, int(round(float(bbox.get("height", 1.0)) * h)))
        x1 = min(w, x0 + bw)
        y1 = min(h, y0 + bh)
    if x1 <= x0 or y1 <= y0:
        return pil_img.copy()
    return pil_img.crop((x0, y0, x1, y1)).copy()


def _score_and_crop_track_candidate(
    pil_img: Image.Image,
    bbox: dict[str, Any],
    *,
    detector_confidence: float,
    classification_confidence: float | None,
    species_confidence: float,
) -> tuple[float, Image.Image]:
    """Score a detected animal crop using classification certainty, detector score, area, and Laplacian sharpness."""
    crop_pil = _crop_pil_from_bbox(pil_img, bbox)
    area_ratio = max(0.0, min(1.0, float(bbox.get("width", 0.0)) * float(bbox.get("height", 0.0))))
    sharpness_norm = 0.5
    try:
        gray = cv2.cvtColor(np.asarray(crop_pil.convert("RGB")), cv2.COLOR_RGB2GRAY)
        lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        sharpness_norm = max(0.0, min(1.0, lap_var / 180.0))
    except Exception:
        sharpness_norm = 0.5

    cls_val = float(classification_confidence) if classification_confidence is not None else float(species_confidence or 0.0)
    score = (
        cls_val * 0.52
        + float(detector_confidence or 0.0) * 0.23
        + sharpness_norm * 0.15
        + min(0.10, area_ratio * 0.40)
    )
    return (score, crop_pil)


def _default_worker_id() -> str:
    host = socket.gethostname()[:24]
    return f"wicps-vid-{host}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def process_video_detection_job(
    job_id: uuid.UUID,
    *,
    session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
    settings: Settings | None = None,
    storage: ObjectStorageBackend | None = None,
    pipeline: AnimalDetectionPipeline | None = None,
    reid_extractor: MegaDescriptorExtractor | None = None,
    worker_id: str | None = None,
    expected_attempt: int | None = None,
    cancel_handle: JobExecutionHandle | None = None,
    registry: ActiveVideoJobRegistry | None = None,
) -> None:
    """Executes the full video detection, ByteTrack tracking, unified Animal Re-ID,
    annotated video rendering, storage upload, and atomic DB persistence workflow.

    Production reliability guarantees:
    - Worker lease (``worker_id`` + ``execution_attempt``) prevents duplicate execution.
    - Periodic background heartbeat thread updates ``last_heartbeat_at`` and polls DB
      for cross-process ``cancel_requested`` signals.
    - Cooperative cancellation checkpoints before/during every stage + FFmpeg subprocess
      process-group termination.
    - Monotonic stage-weighted progress updates (never hits 100% before output validation & upload).
    - Atomic guarded completion commit ensures a cancelled job can NEVER be marked completed.
    - ``try/finally`` guaranteed cleanup of temporary files, partial storage artifacts, and handles.
    """
    cfg = settings or get_settings()
    store = storage or get_storage_backend()
    cv_pipeline = pipeline or get_animal_detection_pipeline(cfg)
    active_worker_id = worker_id or _default_worker_id()
    started_perf = time.perf_counter()
    job_id_str = str(job_id)

    current_attempt = int(expected_attempt or 1)
    current_progress = 0
    progress_lock = threading.Lock()
    uploaded_temp_keys: list[str] = []
    handle: JobExecutionHandle | None = cancel_handle
    registered_in_registry = False
    heartbeat_stop = threading.Event()
    heartbeat_thread: threading.Thread | None = None
    last_db_cancel_poll = 0.0

    def _cleanup_unfinalized_uploads() -> None:
        while uploaded_temp_keys:
            key = uploaded_temp_keys.pop()
            try:
                store.delete_object(key)
            except Exception:
                logger.debug("Best-effort cleanup failed for partial key=%s", key, exc_info=True)

    def _poll_db_cancel_requested(*, force: bool = False) -> bool:
        nonlocal last_db_cancel_poll
        now_m = time.monotonic()
        if not force and (now_m - last_db_cancel_poll) < 0.75:
            return bool(handle is not None and handle.is_cancelled())
        last_db_cancel_poll = now_m
        try:
            with session_factory() as check_db:
                row = check_db.get(VideoDetectionJob, job_id)
                if row is None or row.is_deleted:
                    if handle is not None:
                        handle.request_cancel(
                            "Job deleted while running",
                            terminate_timeout_seconds=cfg.video_job_cancel_terminate_timeout_seconds,
                        )
                    return True
                if int(row.execution_attempt or 1) != current_attempt:
                    if handle is not None:
                        handle.request_cancel(
                            "Superseded by a newer execution attempt",
                            terminate_timeout_seconds=cfg.video_job_cancel_terminate_timeout_seconds,
                        )
                    return True
                if (row.status or "").strip().lower() in {STATUS_CANCEL_REQUESTED, STATUS_CANCELLED}:
                    if handle is not None:
                        handle.request_cancel(
                            row.cancellation_reason or "Cancelled by user",
                            terminate_timeout_seconds=cfg.video_job_cancel_terminate_timeout_seconds,
                        )
                    return True
        except Exception:
            logger.debug("DB cancellation poll error for job=%s", job_id, exc_info=True)
        return bool(handle is not None and handle.is_cancelled())

    def _check_cancelled(*, force_db: bool = False) -> None:
        if handle is not None and handle.is_cancelled():
            raise VideoJobCancelledError(handle.cancel_reason)
        if _poll_db_cancel_requested(force=force_db):
            reason = handle.cancel_reason if handle is not None else "Cancelled by user"
            raise VideoJobCancelledError(reason)

    def _touch_heartbeat() -> None:
        now_utc = datetime.now(timezone.utc)
        try:
            with session_factory() as hb_db:
                row = hb_db.get(VideoDetectionJob, job_id)
                if row is None or row.is_deleted:
                    if handle is not None:
                        handle.request_cancel("Job removed during execution")
                    return
                if int(row.execution_attempt or 1) != current_attempt:
                    return
                status_lower = (row.status or "").strip().lower()
                if status_lower in {STATUS_CANCEL_REQUESTED, STATUS_CANCELLED}:
                    if handle is not None:
                        handle.request_cancel(
                            row.cancellation_reason or "Cancelled by user",
                            terminate_timeout_seconds=cfg.video_job_cancel_terminate_timeout_seconds,
                        )
                    return
                if status_lower == STATUS_PROCESSING and row.worker_id == active_worker_id:
                    row.last_heartbeat_at = now_utc
                    hb_db.commit()
        except Exception:
            logger.debug("Heartbeat update failed for video job=%s", job_id, exc_info=True)

    def _update_job_progress(
        *,
        stage: str,
        fraction: float = 0.0,
        explicit_progress: int | None = None,
        frames_processed: int | None = None,
        sampled_frames_count: int | None = None,
    ) -> None:
        nonlocal current_progress
        _check_cancelled(force_db=False)
        with progress_lock:
            if explicit_progress is not None:
                target_pct = max(current_progress, max(0, min(99, int(explicit_progress))))
            else:
                target_pct = compute_stage_progress(
                    stage,
                    fraction,
                    previous_progress=current_progress,
                )
            current_progress = target_pct
        now_utc = datetime.now(timezone.utc)
        values: dict[str, Any] = {
            "progress_percent": target_pct,
            "current_stage": stage,
            "last_heartbeat_at": now_utc,
            "last_progress_at": now_utc,
            "updated_at": now_utc,
        }
        if frames_processed is not None:
            values["frames_processed"] = int(frames_processed)
        if sampled_frames_count is not None:
            values["sampled_frames_count"] = int(sampled_frames_count)

        with session_factory() as db_sess:
            res = db_sess.execute(
                update(VideoDetectionJob)
                .where(
                    VideoDetectionJob.id == job_id,
                    VideoDetectionJob.execution_attempt == current_attempt,
                    VideoDetectionJob.worker_id == active_worker_id,
                    VideoDetectionJob.status == STATUS_PROCESSING,
                )
                .values(**values)
            )
            db_sess.commit()
            if res.rowcount == 0:
                # Re-check whether cancellation took ownership
                _check_cancelled(force_db=True)

    def _finalize_cancelled(reason: str | None) -> None:
        _cleanup_unfinalized_uploads()
        clean_reason = (reason or "Cancelled by user").strip()[:255]
        now_utc = datetime.now(timezone.utc)
        duration_ms = max(1, int(round((time.perf_counter() - started_perf) * 1000)))
        try:
            with session_factory() as db:
                job = db.get(VideoDetectionJob, job_id)
                if not job or int(job.execution_attempt or 1) != current_attempt:
                    return
                if (job.status or "").strip().lower() == STATUS_COMPLETED:
                    return
                job.status = STATUS_CANCELLED
                job.current_stage = "cancelled"
                job.cancellation_requested_at = job.cancellation_requested_at or now_utc
                job.cancelled_at = now_utc
                job.cancellation_reason = job.cancellation_reason or clean_reason
                job.error_message = None
                job.completed_at = now_utc
                job.last_heartbeat_at = now_utc
                job.processing_duration_ms = duration_ms
                db.commit()
            logger.info(
                "Cancelled video detection job=%s attempt=%d worker=%s reason=%s duration_ms=%d",
                job_id,
                current_attempt,
                active_worker_id,
                clean_reason,
                duration_ms,
            )
        except Exception:
            logger.exception("Failed to persist cancelled status for video job=%s", job_id)

    tmp_dir_obj = tempfile.TemporaryDirectory(prefix=f"wicps_vid_{job_id.hex[:8]}_")
    tmp_dir = Path(tmp_dir_obj.name)
    # O(unique_tracks) RAM cache: stores only 1 highest-quality animal crop per ByteTrack track_id
    best_track_crops: dict[int, tuple[float, Image.Image, int, float]] = {}

    try:
        # Step 1: Atomically inspect & claim worker lease
        with session_factory() as db:
            job = db.get(VideoDetectionJob, job_id)
            if not job or job.is_deleted:
                return
            current_status = (job.status or "").strip().lower()
            current_attempt = int(job.execution_attempt or 1)
            if expected_attempt is not None and current_attempt != int(expected_attempt):
                logger.info(
                    "Skipping stale execution for video job=%s expected_attempt=%d current_attempt=%d",
                    job_id,
                    expected_attempt,
                    current_attempt,
                )
                return
            if is_terminal_status(current_status):
                return
            if current_status == STATUS_CANCEL_REQUESTED:
                now_utc = datetime.now(timezone.utc)
                job.status = STATUS_CANCELLED
                job.current_stage = "cancelled"
                job.cancelled_at = now_utc
                job.completed_at = now_utc
                job.last_heartbeat_at = now_utc
                db.commit()
                return

            now_utc = datetime.now(timezone.utc)
            claim = db.execute(
                update(VideoDetectionJob)
                .where(
                    VideoDetectionJob.id == job_id,
                    VideoDetectionJob.execution_attempt == current_attempt,
                    VideoDetectionJob.status.in_([STATUS_QUEUED, STATUS_PROCESSING]),
                    VideoDetectionJob.is_deleted.is_(False),
                )
                .values(
                    status=STATUS_PROCESSING,
                    current_stage="loading_video",
                    progress_percent=4,
                    error_message=None,
                    started_at=now_utc,
                    completed_at=None,
                    cancelled_at=None,
                    cancellation_requested_at=None,
                    cancellation_reason=None,
                    worker_id=active_worker_id,
                    last_heartbeat_at=now_utc,
                    last_progress_at=now_utc,
                    frames_processed=0,
                    updated_at=now_utc,
                )
            )
            if claim.rowcount == 0:
                db.rollback()
                return
            # Clear prior events if this is a retry
            db.execute(delete(VideoDetectionEvent).where(VideoDetectionEvent.job_id == job_id))
            db.commit()

            # Re-read metadata snapshot
            job = db.get(VideoDetectionJob, job_id)
            if not job:
                return
            source_key = job.source_video_object_key
            source_filename = job.source_filename
            sample_fps = float(job.sample_fps or cfg.video_detection_default_sample_fps)
            source_fps = float(job.source_fps or 25.0)
            total_frames = int(job.total_frames or 0)
            country_code = job.country_code
            admin1_region = job.admin1_region
            base_observed_at = job.captured_at or job.created_at or datetime.now(timezone.utc)
            if base_observed_at.tzinfo is None:
                base_observed_at = base_observed_at.replace(tzinfo=timezone.utc)
            job_location_name = job.location_name
            job_latitude = job.latitude
            job_longitude = job.longitude
            current_progress = 4

        if registry is not None:
            if handle is None:
                handle = registry.register(job_id_str, current_attempt, active_worker_id)
            else:
                # Ensure handle is registered under this job_id
                existing_h = registry.get(job_id_str)
                if existing_h is None:
                    handle = registry.register(job_id_str, current_attempt, active_worker_id)
            registered_in_registry = True
        elif handle is None:
            handle = JobExecutionHandle(
                job_id=job_id_str,
                execution_attempt=current_attempt,
                worker_id=active_worker_id,
            )

        # Start periodic heartbeat thread
        hb_interval_s = max(1.0, float(cfg.video_job_heartbeat_interval_seconds))

        def _heartbeat_loop() -> None:
            while not heartbeat_stop.wait(timeout=min(hb_interval_s, 5.0)):
                _touch_heartbeat()

        heartbeat_thread = threading.Thread(
            target=_heartbeat_loop,
            name=f"wicps-vid-hb-{job_id.hex[:8]}",
            daemon=True,
        )
        heartbeat_thread.start()

        _check_cancelled(force_db=True)

        # Step 2: Download source video into isolated temp workspace
        ext = Path(source_filename).suffix.lower() or ".mp4"
        local_source_path = tmp_dir / f"source{ext}"
        store.download_to_file(source_key, local_source_path)

        _check_cancelled(force_db=True)

        # Step 3: Compute frame sampling plan
        sampled_indices = compute_sampled_frame_indices(
            total_frames=total_frames,
            source_fps=source_fps,
            sample_fps=sample_fps,
            max_sampled_frames=cfg.video_detection_max_sampled_frames,
        )
        sampled_set = set(sampled_indices)
        total_sampled = max(1, len(sampled_indices))

        _update_job_progress(
            stage="sampling_frames",
            fraction=0.5,
            sampled_frames_count=len(sampled_indices),
            frames_processed=0,
        )

        tracker = ByteTrackWildlifeTracker(
            high_conf_threshold=cfg.video_tracker_high_conf_threshold,
            low_conf_threshold=cfg.video_tracker_low_conf_threshold,
            iou_threshold=cfg.video_tracker_iou_threshold,
            max_lost_seconds=cfg.video_tracker_max_lost_seconds,
        )

        batch_size = max(1, int(cfg.video_detection_batch_size))
        frame_queue: deque[tuple[int, float, Image.Image]] = deque(maxlen=batch_size)
        events_by_frame: dict[int, list[TrackedDetectionEvent]] = {}
        all_events: list[TrackedDetectionEvent] = []
        processed_count = 0
        detector_model_name = getattr(cv_pipeline, "detector_model_name", "MegaDetector v5a")
        classifier_model_name = getattr(cv_pipeline, "classifier_model_name", "Google SpeciesNet")

        def _close_frame_queue() -> None:
            while frame_queue:
                _f, _t, img = frame_queue.popleft()
                try:
                    img.close()
                except Exception:
                    pass

        def _flush_batch() -> None:
            nonlocal processed_count, detector_model_name, classifier_model_name
            if not frame_queue:
                return
            _check_cancelled(force_db=False)
            batch_items = list(frame_queue)
            frame_queue.clear()

            infer_inputs = [
                (f"{source_key}#frame={f_idx}", pil_img)
                for f_idx, _ts, pil_img in batch_items
            ]
            try:
                if hasattr(cv_pipeline, "analyze_image_batch"):
                    batch_outputs = cv_pipeline.analyze_image_batch(
                        infer_inputs,
                        country_code=country_code,
                        admin1_region=admin1_region,
                    )
                else:
                    batch_outputs = [
                        cv_pipeline.analyze_image(
                            pil_img,
                            image_key=img_key,
                            country_code=country_code,
                            admin1_region=admin1_region,
                        )
                        for img_key, pil_img in infer_inputs
                    ]
            except Exception:
                for _f_idx, _ts, pil_img in batch_items:
                    try:
                        pil_img.close()
                    except Exception:
                        pass
                raise

            _check_cancelled(force_db=False)

            for (f_idx, ts, pil_img), analysis in zip(batch_items, batch_outputs):
                try:
                    if analysis.get("detector_model"):
                        detector_model_name = str(analysis["detector_model"])
                    if analysis.get("classifier_model"):
                        classifier_model_name = str(analysis["classifier_model"])

                    frame_events = tracker.update(
                        frame_index=f_idx,
                        timestamp_seconds=ts,
                        detections=analysis.get("detections") or [],
                    )
                    events_by_frame[f_idx] = frame_events
                    all_events.extend(frame_events)

                    for ev in frame_events:
                        if ev.category != "animal":
                            continue
                        bbox = ev.bbox or {}
                        crop_score, crop_pil = _score_and_crop_track_candidate(
                            pil_img,
                            bbox,
                            detector_confidence=float(ev.detector_confidence or 0.0),
                            classification_confidence=ev.classification_confidence,
                            species_confidence=float(ev.species_confidence or 0.0),
                        )
                        prev_entry = best_track_crops.get(ev.track_id)
                        if prev_entry is None or crop_score > prev_entry[0]:
                            if prev_entry is not None:
                                try:
                                    prev_entry[1].close()
                                except Exception:
                                    pass
                            best_track_crops[ev.track_id] = (crop_score, crop_pil, f_idx, ts)
                        else:
                            try:
                                crop_pil.close()
                            except Exception:
                                pass

                    processed_count += 1
                finally:
                    pil_img.close()

            _update_job_progress(
                stage="detecting_animals",
                fraction=processed_count / float(total_sampled),
                frames_processed=processed_count,
            )

        # Step 4: Frame extraction + batched detection
        cap = cv2.VideoCapture(str(local_source_path))
        try:
            if not cap.isOpened():
                raise RuntimeError("Failed to open stored video for frame extraction.")

            max_target_frame = max(sampled_indices) if sampled_indices else 0
            frame_idx = 0
            while frame_idx <= max_target_frame:
                if frame_idx % 8 == 0:
                    _check_cancelled(force_db=False)
                if frame_idx not in sampled_set:
                    if not cap.grab():
                        break
                    frame_idx += 1
                    continue

                ok, frame_bgr = cap.read()
                if not ok or frame_bgr is None:
                    break

                frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
                pil_frame = Image.fromarray(frame_rgb)
                ts = frame_idx / max(0.5, source_fps)
                frame_queue.append((frame_idx, ts, pil_frame))

                if len(frame_queue) >= batch_size:
                    _flush_batch()

                frame_idx += 1

            _flush_batch()
        finally:
            _close_frame_queue()
            cap.release()

        _check_cancelled(force_db=True)

        # Step 5: Finalize ByteTrack trajectories
        _update_job_progress(stage="tracking_animals", fraction=0.5)
        tracks_summary, species_summary = tracker.finalize()
        _update_job_progress(stage="tracking_animals", fraction=1.0)

        _check_cancelled(force_db=True)

        # Step 6: Track-level Unified Animal Identity Resolution
        track_identity_map: dict[int, ResolvedIdentityOutcome] = {}
        track_animal_codes: dict[int, str] = {}
        date_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        if cfg.megadescriptor_enabled and tracks_summary:
            _update_job_progress(stage="matching_animal_identities", fraction=0.1)
            extractor = reid_extractor
            if extractor is None:
                try:
                    extractor = get_megadescriptor_extractor(cfg)
                except Exception as exc:
                    logger.warning(
                        "MegaDescriptor unavailable for video job=%s; skipping individual Re-ID: %s",
                        job_id,
                        exc,
                    )
                    extractor = None

            if extractor is not None:
                animal_tracks = [t for t in tracks_summary if t.get("category") == "animal"]
                with session_factory() as reid_db:
                    for idx_t, track in enumerate(animal_tracks):
                        _check_cancelled(force_db=False)
                        tid = int(track["track_id"])
                        crop_entry = best_track_crops.get(tid)
                        if crop_entry is None:
                            continue
                        _score, crop_img, _best_fidx, best_ts = crop_entry
                        try:
                            reid_species_label, reid_scientific_name = resolve_track_reid_species_fields(
                                track
                            )
                            outcome = resolve_animal_identity(
                                reid_db,
                                source_type="video",
                                crop_image=crop_img,
                                species_label=reid_species_label,
                                scientific_name=reid_scientific_name,
                                needs_review=bool(track.get("needs_review")),
                                observed_at=base_observed_at + timedelta(seconds=float(best_ts)),
                                storage=store,
                                extractor=extractor,
                                settings=cfg,
                                crop_storage_key=(
                                    f"animal-crops/{date_prefix}/video_{job_id}_track_{tid}.jpg"
                                ),
                                source_dedup_key=f"video:{job_id}:track:{tid}",
                                video_job_id=job_id,
                                track_id=tid,
                                location_name=job_location_name,
                                latitude=job_latitude,
                                longitude=job_longitude,
                            )
                            track_identity_map[tid] = outcome
                            if outcome.animal_code:
                                track_animal_codes[tid] = outcome.animal_code
                        except Exception as exc:
                            logger.warning(
                                "Unified Re-ID skipped for video job=%s track=%d: %s",
                                job_id,
                                tid,
                                exc,
                            )
                        _update_job_progress(
                            stage="matching_animal_identities",
                            fraction=(idx_t + 1) / float(max(1, len(animal_tracks))),
                        )
                    reid_db.commit()

        _check_cancelled(force_db=True)

        # Enrich tracks_summary with permanent Animal Identity & Re-ID decision metadata
        enriched_tracks_summary: list[dict[str, Any]] = []
        for track in tracks_summary:
            t_copy = dict(track)
            tid = int(t_copy["track_id"])
            outcome = track_identity_map.get(tid)
            if outcome is not None:
                t_copy["animal_identity_id"] = (
                    str(outcome.animal_identity_id) if outcome.animal_identity_id else None
                )
                t_copy["animal_code"] = outcome.animal_code
                t_copy["reid_match_id"] = str(outcome.reid_match_id)
                t_copy["embedding_id"] = str(outcome.embedding_id)
                t_copy["reid_decision"] = outcome.decision
                t_copy["reid_review_status"] = outcome.review_status
                t_copy["reid_similarity_score"] = outcome.similarity_score
                t_copy["crop_image_url"] = outcome.crop_image_url
            enriched_tracks_summary.append(t_copy)
        tracks_summary = enriched_tracks_summary

        # Reconcile consensus species labels onto stored events so timeline matches track summary
        track_consensus_map: dict[int, dict[str, Any]] = {
            int(t["track_id"]): t for t in tracks_summary
        }
        reconciled_events: list[TrackedDetectionEvent] = []
        reconciled_by_frame: dict[int, list[TrackedDetectionEvent]] = {}
        for ev in all_events:
            summary_t = track_consensus_map.get(ev.track_id)
            if summary_t is not None:
                rec = reconcile_event_fields_with_track_consensus(
                    ev_species_confidence=ev.species_confidence,
                    ev_classification_confidence=ev.classification_confidence,
                    ev_needs_review=ev.needs_review,
                    ev_taxonomic_rank=ev.taxonomic_rank,
                    ev_classification_status=ev.classification_status,
                    ev_taxonomy_id=ev.taxonomy_id,
                    ev_taxonomic_hierarchy=ev.taxonomic_hierarchy,
                    ev_original_prediction=ev.original_prediction,
                    ev_uncertainty_reason=ev.uncertainty_reason,
                    ev_raw_confidence=ev.raw_confidence,
                    ev_calibrated_confidence=ev.calibrated_confidence,
                    ev_confidence_tier=ev.confidence_tier,
                    summary_t=summary_t,
                )
                updated_ev = TrackedDetectionEvent(
                    track_id=ev.track_id,
                    frame_index=ev.frame_index,
                    timestamp_seconds=ev.timestamp_seconds,
                    category=ev.category,
                    species_label=rec["species_label"],
                    common_name=rec["common_name"],
                    scientific_name=rec["scientific_name"],
                    detector_confidence=ev.detector_confidence,
                    species_confidence=rec["species_confidence"],
                    needs_review=rec["needs_review"],
                    bbox=ev.bbox,
                    is_track_first_seen=ev.is_track_first_seen,
                    classification_confidence=rec["classification_confidence"],
                    taxonomic_rank=rec["taxonomic_rank"],
                    classification_status=rec["classification_status"],
                    taxonomy_id=rec["taxonomy_id"],
                    taxonomic_hierarchy=rec["taxonomic_hierarchy"],
                    original_prediction=rec["original_prediction"],
                    uncertainty_reason=rec["uncertainty_reason"],
                    raw_confidence=rec["raw_confidence"],
                    calibrated_confidence=rec["calibrated_confidence"],
                    confidence_tier=rec["confidence_tier"],
                )
            else:
                updated_ev = ev
            reconciled_events.append(updated_ev)
            reconciled_by_frame.setdefault(updated_ev.frame_index, []).append(updated_ev)

        best_frame_idx: int | None = None
        if tracks_summary:
            top_track = max(
                tracks_summary,
                key=lambda t: (
                    t["category"] == "animal",
                    t.get("taxonomic_rank") not in {None, "unknown"}
                    and t.get("species_label") not in {"Unknown / Needs Review", "Unknown Animal"},
                    not bool(t.get("needs_review")),
                    float(t.get("calibrated_confidence") or t.get("max_confidence") or 0.0),
                ),
            )
            best_frame_idx = int(top_track["best_frame_index"])

        # Step 7: Render annotated video with timeout, cancellation, and intermediate progress
        _update_job_progress(stage="rendering_annotated_video", fraction=0.05)

        def _render_progress(frac: float) -> None:
            _update_job_progress(stage="rendering_annotated_video", fraction=frac)

        processed_file_path, processed_ct, thumb_path = render_annotated_video(
            source_video_path=local_source_path,
            output_dir=tmp_dir,
            source_fps=source_fps,
            sample_fps=sample_fps,
            events_by_frame=reconciled_by_frame,
            best_frame_index=best_frame_idx,
            output_max_width=cfg.video_detection_output_max_width,
            output_max_fps=cfg.video_detection_output_max_fps,
            track_animal_codes=track_animal_codes,
            total_source_frames=total_frames,
            render_timeout_seconds=cfg.video_render_timeout_seconds,
            ffmpeg_threads=cfg.video_ffmpeg_threads,
            cancel_handle=handle,
            external_cancel_check=lambda: _poll_db_cancel_requested(force=False),
            progress_callback=_render_progress,
            heartbeat_callback=_touch_heartbeat,
            heartbeat_interval_seconds=hb_interval_s,
            terminate_timeout_seconds=cfg.video_job_cancel_terminate_timeout_seconds,
        )

        # Verify output file before uploading
        processed_size = validate_rendered_video_file(
            processed_file_path,
            min_bytes=DEFAULT_MIN_RENDERED_VIDEO_BYTES,
            require_mp4_header=False,
        )

        _check_cancelled(force_db=True)

        # Step 8: Upload validated output video & thumbnail
        _update_job_progress(stage="uploading_output", fraction=0.1)

        processed_key = store.put_file(
            f"video-detections/{date_prefix}/{job_id}_annotated.mp4",
            processed_file_path,
            content_type=processed_ct,
        )
        uploaded_temp_keys.append(processed_key)

        _check_cancelled(force_db=True)
        _update_job_progress(stage="uploading_output", fraction=0.6)

        thumb_key: str | None = None
        if thumb_path and thumb_path.is_file() and thumb_path.stat().st_size > 0:
            thumb_key = store.put_file(
                f"video-detections/{date_prefix}/{job_id}_thumb.jpg",
                thumb_path,
                content_type="image/jpeg",
            )
            uploaded_temp_keys.append(thumb_key)

        _check_cancelled(force_db=True)
        _update_job_progress(stage="uploading_output", fraction=0.95)

        unique_animals_count = sum(1 for t in tracks_summary if t["category"] == "animal")
        lead_species = species_summary[0] if species_summary else None
        primary_species = lead_species["species_label"] if lead_species else None
        primary_confidence = lead_species["max_confidence"] if lead_species else None
        primary_taxonomic_rank = lead_species.get("taxonomic_rank") if lead_species else None
        primary_classification_status = lead_species.get("classification_status") if lead_species else None
        primary_taxonomy_id = lead_species.get("taxonomy_id") if lead_species else None
        primary_hierarchy = lead_species.get("taxonomic_hierarchy") if lead_species else None
        duration_ms = max(1, int(round((time.perf_counter() - started_perf) * 1000)))

        # Step 9: Atomic guarded completion commit — NEVER mark a cancelled job completed!
        with session_factory() as db:
            job = db.get(VideoDetectionJob, job_id)
            if not job or job.is_deleted:
                raise VideoJobCancelledError("Job was deleted before completion")

            status_now = (job.status or "").strip().lower()
            if (
                status_now in {STATUS_CANCEL_REQUESTED, STATUS_CANCELLED}
                or (handle is not None and handle.is_cancelled())
                or int(job.execution_attempt or 1) != current_attempt
                or job.worker_id != active_worker_id
            ):
                raise VideoJobCancelledError(
                    job.cancellation_reason
                    or (handle.cancel_reason if handle is not None else "Cancelled before final commit")
                )

            representative_event_by_track: dict[int, VideoDetectionEvent] = {}
            if reconciled_events:
                event_rows: list[VideoDetectionEvent] = []
                for ev in reconciled_events:
                    outcome = track_identity_map.get(ev.track_id)
                    ev_row = VideoDetectionEvent(
                        job_id=job_id,
                        track_id=ev.track_id,
                        frame_index=ev.frame_index,
                        timestamp_seconds=ev.timestamp_seconds,
                        category=ev.category,
                        species_label=ev.species_label[:160],
                        common_name=ev.common_name[:160] if ev.common_name else None,
                        scientific_name=(
                            ev.scientific_name[:160] if ev.scientific_name else None
                        ),
                        detector_confidence=ev.detector_confidence,
                        species_confidence=ev.species_confidence,
                        classification_confidence=ev.classification_confidence,
                        taxonomic_rank=ev.taxonomic_rank[:32] if ev.taxonomic_rank else None,
                        classification_status=(
                            ev.classification_status[:48] if ev.classification_status else None
                        ),
                        taxonomy_id=ev.taxonomy_id[:80] if ev.taxonomy_id else None,
                        taxonomic_hierarchy=ev.taxonomic_hierarchy,
                        original_prediction=(
                            ev.original_prediction[:160] if ev.original_prediction else None
                        ),
                        uncertainty_reason=(
                            ev.uncertainty_reason[:120] if ev.uncertainty_reason else None
                        ),
                        needs_review=ev.needs_review,
                        bbox=ev.bbox,
                        is_track_first_seen=ev.is_track_first_seen,
                        animal_identity_id=outcome.animal_identity_id if outcome else None,
                        animal_code=outcome.animal_code if outcome else None,
                        reid_match_id=outcome.reid_match_id if outcome else None,
                        embedding_id=outcome.embedding_id if outcome else None,
                        reid_decision=outcome.decision if outcome else None,
                        reid_similarity_score=outcome.similarity_score if outcome else None,
                    )
                    event_rows.append(ev_row)
                    best_fidx_for_track = (
                        best_track_crops[ev.track_id][2]
                        if ev.track_id in best_track_crops
                        else None
                    )
                    if ev.track_id not in representative_event_by_track or (
                        best_fidx_for_track is not None and ev.frame_index == best_fidx_for_track
                    ):
                        representative_event_by_track[ev.track_id] = ev_row
                db.add_all(event_rows)
                db.flush()

                for tid, outcome in track_identity_map.items():
                    rep_ev = representative_event_by_track.get(tid)
                    if rep_ev is None:
                        continue
                    emb_row = db.get(AnimalEmbedding, outcome.embedding_id)
                    if emb_row is not None:
                        emb_row.video_event_id = rep_ev.id
                    match_row = db.get(ReidMatch, outcome.reid_match_id)
                    if match_row is not None:
                        match_row.video_event_id = rep_ev.id

            now_utc = datetime.now(timezone.utc)
            final_res = db.execute(
                update(VideoDetectionJob)
                .where(
                    VideoDetectionJob.id == job_id,
                    VideoDetectionJob.execution_attempt == current_attempt,
                    VideoDetectionJob.worker_id == active_worker_id,
                    VideoDetectionJob.status == STATUS_PROCESSING,
                )
                .values(
                    processed_video_object_key=processed_key,
                    processed_content_type=processed_ct,
                    processed_file_size_bytes=processed_size,
                    thumbnail_object_key=thumb_key,
                    sampled_frames_count=len(sampled_indices),
                    frames_processed=processed_count,
                    total_detection_events=len(reconciled_events),
                    unique_tracks_count=len(tracks_summary),
                    unique_animals_count=unique_animals_count,
                    primary_species=primary_species,
                    primary_confidence=primary_confidence,
                    primary_taxonomic_rank=(
                        primary_taxonomic_rank[:32] if primary_taxonomic_rank else None
                    ),
                    primary_classification_status=(
                        primary_classification_status[:48] if primary_classification_status else None
                    ),
                    primary_taxonomy_id=(
                        primary_taxonomy_id[:80] if primary_taxonomy_id else None
                    ),
                    primary_hierarchy=primary_hierarchy,
                    species_summary=species_summary,
                    tracks_summary=tracks_summary,
                    detector_model=detector_model_name[:160],
                    classifier_model=classifier_model_name[:160],
                    tracker_name=tracker.tracker_name,
                    processing_duration_ms=duration_ms,
                    status=STATUS_COMPLETED,
                    progress_percent=100,
                    current_stage="completed",
                    error_message=None,
                    completed_at=now_utc,
                    last_heartbeat_at=now_utc,
                    last_progress_at=now_utc,
                    updated_at=now_utc,
                )
            )
            if final_res.rowcount == 0:
                db.rollback()
                raise VideoJobCancelledError(
                    "Job status changed concurrently before completion commit"
                )
            db.commit()
            # Output keys are now durably owned by the completed job
            uploaded_temp_keys.clear()

        # Non-blocking Night Watch per-track submission (NEVER per frame; requires real coordinates)
        if (
            cfg.night_watch_enabled
            and (cfg.environment or "").strip().lower() != "test"
            and tracks_summary
            and job_latitude is not None
            and job_longitude is not None
        ):
            try:
                from app.services.night_watch_service import build_event_dict_from_video_track
                from app.services.night_watch_tasks import get_night_watch_worker_manager

                nw_mgr = get_night_watch_worker_manager(cfg)
                for track_item in tracks_summary:
                    first_sec = float(track_item.get("first_seen_seconds") or 0.0)
                    track_ts = base_observed_at + timedelta(seconds=max(0.0, first_sec))
                    nw_payload = build_event_dict_from_video_track(
                        job_id=job_id,
                        track_summary=track_item,
                        event_timestamp=track_ts,
                        latitude=float(job_latitude),
                        longitude=float(job_longitude),
                        evidence_ref=thumb_key or processed_key,
                    )
                    nw_mgr.submit_payload_nonblocking(
                        nw_payload,
                        session_factory=session_factory,
                        settings=cfg,
                    )
            except Exception as nw_exc:
                logger.warning("Night Watch video track hook skipped for job=%s: %s", job_id, nw_exc)

        logger.info(
            "Completed video detection job=%s attempt=%d worker=%s frames=%d events=%d unique_animals=%d reid_resolved=%d primary=%s duration_ms=%d",
            job_id,
            current_attempt,
            active_worker_id,
            processed_count,
            len(reconciled_events),
            unique_animals_count,
            len(track_identity_map),
            primary_species,
            duration_ms,
        )

    except VideoJobCancelledError as cancel_exc:
        _finalize_cancelled(cancel_exc.reason)

    except Exception as exc:
        # If cancellation triggered an error (e.g., killed FFmpeg subprocess), finalize as cancelled
        if handle is not None and handle.is_cancelled():
            _finalize_cancelled(handle.cancel_reason)
            return

        _cleanup_unfinalized_uploads()
        logger.exception("Video detection job=%s attempt=%d failed: %s", job_id, current_attempt, exc)
        err_text = f"{type(exc).__name__}: {str(exc)}"
        duration_ms = max(1, int(round((time.perf_counter() - started_perf) * 1000)))
        now_utc = datetime.now(timezone.utc)
        try:
            with session_factory() as db:
                job = db.get(VideoDetectionJob, job_id)
                if job and int(job.execution_attempt or 1) == current_attempt:
                    status_now = (job.status or "").strip().lower()
                    if status_now == STATUS_CANCEL_REQUESTED:
                        job.status = STATUS_CANCELLED
                        job.current_stage = "cancelled"
                        job.cancelled_at = now_utc
                        job.completed_at = now_utc
                        job.last_heartbeat_at = now_utc
                        job.processing_duration_ms = duration_ms
                    elif status_now not in {STATUS_COMPLETED, STATUS_CANCELLED}:
                        job.status = STATUS_FAILED
                        job.current_stage = "failed"
                        job.error_message = err_text[:500]
                        job.processing_duration_ms = duration_ms
                        job.completed_at = now_utc
                        job.last_heartbeat_at = now_utc
                    db.commit()
        except Exception:
            logger.exception("Failed to persist failure status for video job=%s", job_id)
    finally:
        heartbeat_stop.set()
        if heartbeat_thread is not None and heartbeat_thread.is_alive():
            heartbeat_thread.join(timeout=2.0)
        if registered_in_registry and registry is not None:
            registry.unregister(job_id_str, handle)
        elif handle is not None:
            handle.mark_finished()
        for _score, crop_img, _fidx, _ts in best_track_crops.values():
            try:
                crop_img.close()
            except Exception:
                pass
        best_track_crops.clear()
        tmp_dir_obj.cleanup()


def recover_stale_video_jobs(
    session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
    *,
    worker_manager: "VideoDetectionWorkerManager | None" = None,
    settings: Settings | None = None,
    startup_orphan_mode: bool = False,
    now: datetime | None = None,
) -> dict[str, int]:
    """Scan active ``processing`` / ``cancel_requested`` jobs and safely recover truly stalled or
    orphaned jobs without ever interrupting legitimately heartbeating work.
    """
    cfg = settings or get_settings()
    now_utc = now or datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)

    current_wid = worker_manager.worker_id if worker_manager is not None else None
    scanned = 0
    recovered_failed = 0
    recovered_cancelled = 0

    with session_factory() as db:
        rows = (
            db.execute(
                select(VideoDetectionJob).where(
                    VideoDetectionJob.is_deleted.is_(False),
                    VideoDetectionJob.status.in_([STATUS_PROCESSING, STATUS_CANCEL_REQUESTED]),
                )
            )
            .scalars()
            .all()
        )
        for job in rows:
            scanned += 1
            is_local = (
                worker_manager.is_job_active(str(job.id))
                if worker_manager is not None
                else False
            )
            decision = evaluate_job_staleness(
                status=job.status,
                last_heartbeat_at=job.last_heartbeat_at,
                started_at=job.started_at,
                updated_at=job.updated_at,
                cancellation_requested_at=job.cancellation_requested_at,
                worker_id=job.worker_id,
                current_worker_id=current_wid,
                is_locally_active=is_local,
                now=now_utc,
                stale_threshold_seconds=cfg.video_job_stale_threshold_seconds,
                cancel_grace_seconds=max(
                    15, int(cfg.video_job_cancel_terminate_timeout_seconds) * 3
                ),
                startup_orphan_mode=startup_orphan_mode,
            )
            if not decision.is_stale or decision.recommended_status is None:
                continue

            if decision.recommended_status == STATUS_CANCELLED:
                res = db.execute(
                    update(VideoDetectionJob)
                    .where(
                        VideoDetectionJob.id == job.id,
                        VideoDetectionJob.execution_attempt == job.execution_attempt,
                        VideoDetectionJob.status == STATUS_CANCEL_REQUESTED,
                    )
                    .values(
                        status=STATUS_CANCELLED,
                        current_stage="cancelled",
                        cancelled_at=now_utc,
                        completed_at=now_utc,
                        cancellation_reason=(
                            job.cancellation_reason or decision.reason or "Cancelled by watchdog"
                        )[:255],
                        updated_at=now_utc,
                    )
                )
                if res.rowcount > 0:
                    recovered_cancelled += 1
                    logger.warning(
                        "Watchdog finalized orphaned cancel_requested video job=%s age=%.1fs",
                        job.id,
                        decision.age_seconds,
                    )
            elif decision.recommended_status == STATUS_FAILED:
                res = db.execute(
                    update(VideoDetectionJob)
                    .where(
                        VideoDetectionJob.id == job.id,
                        VideoDetectionJob.execution_attempt == job.execution_attempt,
                        VideoDetectionJob.status == STATUS_PROCESSING,
                    )
                    .values(
                        status=STATUS_FAILED,
                        current_stage="failed",
                        error_message=(decision.reason or "Video processing stalled")[:500],
                        completed_at=now_utc,
                        updated_at=now_utc,
                    )
                )
                if res.rowcount > 0:
                    recovered_failed += 1
                    logger.warning(
                        "Watchdog recovered stale video job=%s stage=%s progress=%d age=%.1fs -> failed",
                        job.id,
                        job.current_stage,
                        job.progress_percent,
                        decision.age_seconds,
                    )
        db.commit()

    return {
        "scanned": scanned,
        "recovered_failed": recovered_failed,
        "recovered_cancelled": recovered_cancelled,
    }


class VideoDetectionWorkerManager:
    """Bounded thread pool with live per-job cancellation handles, process-group termination,
    and periodic stuck-job watchdog recovery without blocking FastAPI requests.
    """

    def __init__(self, max_workers: int = 1, *, worker_id: str | None = None) -> None:
        self._max_workers = max(1, int(max_workers))
        self.worker_id = worker_id or _default_worker_id()
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._registry = ActiveVideoJobRegistry()
        self._pending_futures: dict[str, Future] = {}
        self._watchdog_stop = threading.Event()
        self._watchdog_thread: threading.Thread | None = None

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers,
                    thread_name_prefix="wicps-video-worker",
                )
            return self._executor

    def is_job_active(self, job_id: uuid.UUID | str) -> bool:
        key = str(job_id)
        if self._registry.get(key) is not None:
            return True
        with self._lock:
            fut = self._pending_futures.get(key)
            return fut is not None and not fut.done()

    def submit_job(
        self,
        job_id: uuid.UUID,
        *,
        session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
        settings: Settings | None = None,
        storage: ObjectStorageBackend | None = None,
        pipeline: AnimalDetectionPipeline | None = None,
        reid_extractor: MegaDescriptorExtractor | None = None,
        expected_attempt: int | None = None,
    ) -> Future:
        job_key = str(job_id)
        executor = self._get_executor()
        fut = executor.submit(
            process_video_detection_job,
            job_id,
            session_factory=session_factory,
            settings=settings,
            storage=storage,
            pipeline=pipeline,
            reid_extractor=reid_extractor,
            worker_id=self.worker_id,
            expected_attempt=expected_attempt,
            registry=self._registry,
        )
        with self._lock:
            self._pending_futures[job_key] = fut

        def _cleanup_future(_done_fut: Future) -> None:
            with self._lock:
                if self._pending_futures.get(job_key) is _done_fut:
                    self._pending_futures.pop(job_key, None)

        fut.add_done_callback(_cleanup_future)
        return fut

    def request_cancel(
        self,
        job_id: uuid.UUID | str,
        *,
        reason: str | None = None,
        terminate_timeout_seconds: float = 10.0,
    ) -> dict[str, Any]:
        """Request immediate cancellation of a queued or actively running job.

        - If still queued in the ThreadPoolExecutor (not yet started), cancels the Future immediately.
        - If currently executing, sets its ``JobExecutionHandle.cancel_event`` and terminates any
          active child subprocesses (FFmpeg) belonging ONLY to that job.
        """
        job_key = str(job_id)
        cancelled_queued_future = False
        with self._lock:
            fut = self._pending_futures.get(job_key)
            if fut is not None and fut.cancel():
                cancelled_queued_future = True
                self._pending_futures.pop(job_key, None)

        handle, terminated_pids = self._registry.request_cancel(
            job_key,
            reason=reason,
            terminate_timeout_seconds=terminate_timeout_seconds,
        )
        return {
            "cancelled_queued_future": cancelled_queued_future,
            "was_active": handle is not None,
            "terminated_pids": terminated_pids,
            "handle": handle,
        }

    def start_watchdog(
        self,
        *,
        session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
        settings: Settings | None = None,
        run_startup_recovery: bool = True,
    ) -> None:
        cfg = settings or get_settings()
        if run_startup_recovery:
            try:
                summary = recover_stale_video_jobs(
                    session_factory,
                    worker_manager=self,
                    settings=cfg,
                    startup_orphan_mode=True,
                )
                if summary["recovered_failed"] or summary["recovered_cancelled"]:
                    logger.warning(
                        "Startup video job recovery completed: scanned=%d recovered_failed=%d recovered_cancelled=%d",
                        summary["scanned"],
                        summary["recovered_failed"],
                        summary["recovered_cancelled"],
                    )
            except Exception as exc:
                logger.warning("Startup video job recovery skipped: %s", exc)

        with self._lock:
            if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
                return
            self._watchdog_stop.clear()
            interval_s = max(5.0, float(cfg.video_job_watchdog_interval_seconds))

            def _watchdog_loop() -> None:
                while not self._watchdog_stop.wait(timeout=interval_s):
                    try:
                        recover_stale_video_jobs(
                            session_factory,
                            worker_manager=self,
                            settings=cfg,
                            startup_orphan_mode=False,
                        )
                    except Exception as exc:
                        logger.warning("Video job watchdog cycle error: %s", exc)

            self._watchdog_thread = threading.Thread(
                target=_watchdog_loop,
                name="wicps-video-watchdog",
                daemon=True,
            )
            self._watchdog_thread.start()

    def stop_watchdog(self, timeout: float = 5.0) -> None:
        self._watchdog_stop.set()
        with self._lock:
            thread = self._watchdog_thread
            self._watchdog_thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.5, float(timeout)))

    def shutdown(self, wait: bool = False) -> None:
        self.stop_watchdog(timeout=2.0)
        for active_id in self._registry.active_job_ids():
            try:
                self._registry.request_cancel(
                    active_id,
                    reason="Server shutting down",
                    terminate_timeout_seconds=3.0,
                )
            except Exception:
                pass
        with self._lock:
            if self._executor is not None:
                self._executor.shutdown(wait=wait)
                self._executor = None


_worker_lock = threading.Lock()
_default_worker_manager: VideoDetectionWorkerManager | None = None


def get_video_worker_manager(settings: Settings | None = None) -> VideoDetectionWorkerManager:
    global _default_worker_manager
    with _worker_lock:
        if _default_worker_manager is None:
            cfg = settings or get_settings()
            _default_worker_manager = VideoDetectionWorkerManager(
                max_workers=cfg.effective_video_job_max_concurrency
            )
        return _default_worker_manager
