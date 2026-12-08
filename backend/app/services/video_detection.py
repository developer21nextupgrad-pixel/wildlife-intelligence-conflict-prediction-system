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
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable
import uuid

import cv2
import numpy as np
from PIL import Image
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.models.animal_intelligence import AnimalEmbedding, ReidMatch
from app.models.video_detection import VideoDetectionEvent, VideoDetectionJob
from app.services.animal_detection import AnimalDetectionPipeline, get_animal_detection_pipeline
from app.services.megadescriptor import MegaDescriptorExtractor, get_megadescriptor_extractor
from app.services.reid_service import ResolvedIdentityOutcome, resolve_animal_identity
from app.services.storage import ObjectStorageBackend, get_storage_backend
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

        conf_pct = int(round(ev.species_confidence * 100))
        animal_code = track_animal_codes.get(ev.track_id) if track_animal_codes else None
        if animal_code:
            label = f"{animal_code} (T#{ev.track_id}) {ev.species_label} {conf_pct}%"
        else:
            label = f"#{ev.track_id} {ev.species_label} {conf_pct}%"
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


def _transcode_to_h264_faststart(input_mp4: Path, output_mp4: Path) -> bool:
    """Transcodes OpenCV MP4 to browser-compatible H.264/yuv420p MP4 with faststart if ffmpeg exists."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return False

    cmd = [
        ffmpeg_bin,
        "-y",
        "-loglevel",
        "error",
        "-i",
        str(input_mp4),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "24",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-an",
        str(output_mp4),
    ]
    try:
        proc = subprocess.run(
            cmd,
            shell=False,
            check=False,
            capture_output=True,
            timeout=180,
        )
        return proc.returncode == 0 and output_mp4.is_file() and output_mp4.stat().st_size > 0
    except Exception as exc:
        logger.warning("ffmpeg H.264 transcode skipped due to error: %s", exc)
        return False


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
) -> tuple[Path, str, Path | None]:
    """Streams the source video frame-by-frame (O(1) RAM), draws tracked boxes, writes MP4 + thumbnail."""
    cap = cv2.VideoCapture(str(source_video_path))
    writer: cv2.VideoWriter | None = None
    raw_mp4 = output_dir / "annotated_raw.mp4"
    h264_mp4 = output_dir / "annotated_web.mp4"
    thumb_path = output_dir / "thumbnail.jpg"
    thumb_written = False

    safe_source_fps = source_fps if source_fps > 0.5 else 25.0
    frame_stride = max(1, int(round(safe_source_fps / max(1.0, min(safe_source_fps, output_max_fps)))))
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
            raise RuntimeError("Unable to re-open source video for annotation rendering.")

        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if src_w <= 0 or src_h <= 0:
            ok_probe, probe_frame = cap.read()
            if not ok_probe or probe_frame is None:
                raise RuntimeError("Failed to read source frame during video rendering.")
            src_h, src_w = probe_frame.shape[:2]
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

        scale = min(1.0, output_max_width / float(max(1, src_w)))
        out_w = max(2, int(round(src_w * scale)) // 2 * 2)
        out_h = max(2, int(round(src_h * scale)) // 2 * 2)

        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(raw_mp4), fourcc, out_fps, (out_w, out_h))
        if not writer.isOpened():
            raise RuntimeError("OpenCV VideoWriter failed to initialize MP4 encoder.")

        frame_idx = 0
        while True:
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

            if is_best_thumb and not thumb_written:
                cv2.imwrite(str(thumb_path), annotated)
                thumb_written = True
            elif fallback_thumb_frame is None:
                fallback_thumb_frame = annotated

            frame_idx += 1
    finally:
        if writer is not None:
            writer.release()
        cap.release()

    if not thumb_written and fallback_thumb_frame is not None:
        cv2.imwrite(str(thumb_path), fallback_thumb_frame)
        thumb_written = thumb_path.is_file()

    if not raw_mp4.is_file() or raw_mp4.stat().st_size == 0:
        raise RuntimeError("Annotated video writer produced an empty file.")

    if _transcode_to_h264_faststart(raw_mp4, h264_mp4):
        try:
            raw_mp4.unlink(missing_ok=True)
        except OSError:
            pass
        return h264_mp4, "video/mp4", (thumb_path if thumb_written else None)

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


def process_video_detection_job(
    job_id: uuid.UUID,
    *,
    session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
    settings: Settings | None = None,
    storage: ObjectStorageBackend | None = None,
    pipeline: AnimalDetectionPipeline | None = None,
    reid_extractor: MegaDescriptorExtractor | None = None,
) -> None:
    """Executes the full video detection, ByteTrack tracking, unified Animal Re-ID, DB persistence, and rendering workflow.

    Designed to run safely in a background worker thread with isolated DB session & temp workspace.
    """
    cfg = settings or get_settings()
    store = storage or get_storage_backend()
    cv_pipeline = pipeline or get_animal_detection_pipeline(cfg)
    started_perf = time.perf_counter()

    def _update_job_progress(
        *,
        status_val: str | None = None,
        progress: int | None = None,
        stage: str | None = None,
        frames_processed: int | None = None,
        sampled_frames_count: int | None = None,
        error_msg: str | None = None,
    ) -> None:
        with session_factory() as db_sess:
            row = db_sess.get(VideoDetectionJob, job_id)
            if not row:
                return
            if status_val is not None:
                row.status = status_val
            if progress is not None:
                row.progress_percent = max(0, min(100, int(progress)))
            if stage is not None:
                row.current_stage = stage
            if frames_processed is not None:
                row.frames_processed = int(frames_processed)
            if sampled_frames_count is not None:
                row.sampled_frames_count = int(sampled_frames_count)
            if error_msg is not None:
                row.error_message = error_msg[:500]
            db_sess.commit()

    tmp_dir_obj = tempfile.TemporaryDirectory(prefix=f"wicps_vid_{job_id.hex[:8]}_")
    tmp_dir = Path(tmp_dir_obj.name)
    # O(unique_tracks) RAM cache: stores only 1 highest-quality animal crop per ByteTrack track_id
    best_track_crops: dict[int, tuple[float, Image.Image, int, float]] = {}

    try:
        with session_factory() as db:
            job = db.get(VideoDetectionJob, job_id)
            if not job or job.is_deleted:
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

            job.status = "processing"
            job.current_stage = "loading_video"
            job.progress_percent = 5
            job.error_message = None
            job.started_at = datetime.now(timezone.utc)
            job.frames_processed = 0
            # Clear prior events if this is a retry (existing Re-ID embeddings/matches stay deduplicated via source_dedup_key)
            db.execute(delete(VideoDetectionEvent).where(VideoDetectionEvent.job_id == job_id))
            db.commit()

        ext = Path(source_filename).suffix.lower() or ".mp4"
        local_source_path = tmp_dir / f"source{ext}"
        store.download_to_file(source_key, local_source_path)

        sampled_indices = compute_sampled_frame_indices(
            total_frames=total_frames,
            source_fps=source_fps,
            sample_fps=sample_fps,
            max_sampled_frames=cfg.video_detection_max_sampled_frames,
        )
        sampled_set = set(sampled_indices)
        total_sampled = max(1, len(sampled_indices))

        _update_job_progress(
            progress=12,
            stage="extracting_and_detecting",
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
        # Bounded frame queue: holds at most `batch_size` RGB frames in memory at once
        frame_queue: deque[tuple[int, float, Image.Image]] = deque(maxlen=batch_size)
        events_by_frame: dict[int, list[TrackedDetectionEvent]] = {}
        all_events: list[TrackedDetectionEvent] = []
        processed_count = 0
        detector_model_name = getattr(cv_pipeline, "detector_model_name", "MegaDetector v5a")
        classifier_model_name = getattr(cv_pipeline, "classifier_model_name", "Google SpeciesNet")

        def _flush_batch() -> None:
            nonlocal processed_count, detector_model_name, classifier_model_name
            if not frame_queue:
                return
            batch_items = list(frame_queue)
            frame_queue.clear()

            infer_inputs = [
                (f"{source_key}#frame={f_idx}", pil_img)
                for f_idx, _ts, pil_img in batch_items
            ]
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

                    # Track-level best crop selection: retain strictly 1 best crop per track_id in memory
                    for ev in frame_events:
                        if ev.category != "animal":
                            continue
                        bbox = ev.bbox or {}
                        area_ratio = float(bbox.get("width", 0.0)) * float(bbox.get("height", 0.0))
                        crop_score = (
                            float(ev.species_confidence or 0.0) * 0.60
                            + float(ev.detector_confidence or 0.0) * 0.30
                            + min(0.10, area_ratio * 0.40)
                        )
                        prev_entry = best_track_crops.get(ev.track_id)
                        if prev_entry is None or crop_score > prev_entry[0]:
                            crop_pil = _crop_pil_from_bbox(pil_img, bbox)
                            if prev_entry is not None:
                                try:
                                    prev_entry[1].close()
                                except Exception:
                                    pass
                            best_track_crops[ev.track_id] = (crop_score, crop_pil, f_idx, ts)

                    processed_count += 1
                finally:
                    pil_img.close()

            # Map inference progress smoothly to 15% .. 70%
            pct = 15 + int(round((processed_count / total_sampled) * 55))
            _update_job_progress(
                progress=min(70, pct),
                stage="running_detection_and_tracking",
                frames_processed=processed_count,
            )

        cap = cv2.VideoCapture(str(local_source_path))
        try:
            if not cap.isOpened():
                raise RuntimeError("Failed to open stored video for frame extraction.")

            max_target_frame = max(sampled_indices) if sampled_indices else 0
            frame_idx = 0
            while frame_idx <= max_target_frame:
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
            cap.release()

        tracks_summary, species_summary = tracker.finalize()

        # Track-level Unified Animal Identity Resolution (1 Re-ID resolution per unique animal track)
        track_identity_map: dict[int, ResolvedIdentityOutcome] = {}
        track_animal_codes: dict[int, str] = {}
        date_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        if cfg.megadescriptor_enabled and tracks_summary:
            _update_job_progress(progress=74, stage="matching_animal_identities")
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
                with session_factory() as reid_db:
                    for track in tracks_summary:
                        if track.get("category") != "animal":
                            continue
                        tid = int(track["track_id"])
                        crop_entry = best_track_crops.get(tid)
                        if crop_entry is None:
                            continue
                        _score, crop_img, _best_fidx, best_ts = crop_entry
                        try:
                            outcome = resolve_animal_identity(
                                reid_db,
                                source_type="video",
                                crop_image=crop_img,
                                species_label=str(
                                    track.get("common_name")
                                    or track.get("species_label")
                                    or "Unknown Wildlife"
                                ),
                                scientific_name=track.get("scientific_name"),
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
                    reid_db.commit()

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
                updated_ev = TrackedDetectionEvent(
                    track_id=ev.track_id,
                    frame_index=ev.frame_index,
                    timestamp_seconds=ev.timestamp_seconds,
                    category=ev.category,
                    species_label=str(summary_t["species_label"]),
                    common_name=summary_t.get("common_name"),
                    scientific_name=summary_t.get("scientific_name"),
                    detector_confidence=ev.detector_confidence,
                    species_confidence=ev.species_confidence,
                    needs_review=bool(summary_t.get("needs_review", ev.needs_review)),
                    bbox=ev.bbox,
                    is_track_first_seen=ev.is_track_first_seen,
                )
            else:
                updated_ev = ev
            reconciled_events.append(updated_ev)
            reconciled_by_frame.setdefault(updated_ev.frame_index, []).append(updated_ev)

        best_frame_idx: int | None = None
        if tracks_summary:
            top_track = max(tracks_summary, key=lambda t: (t["category"] == "animal", t["max_confidence"]))
            best_frame_idx = int(top_track["best_frame_index"])

        _update_job_progress(progress=78, stage="rendering_annotated_video")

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
        )

        _update_job_progress(progress=90, stage="uploading_processed_video")

        processed_key = store.put_file(
            f"video-detections/{date_prefix}/{job_id}_annotated.mp4",
            processed_file_path,
            content_type=processed_ct,
        )
        processed_size = int(processed_file_path.stat().st_size)

        thumb_key: str | None = None
        if thumb_path and thumb_path.is_file():
            thumb_key = store.put_file(
                f"video-detections/{date_prefix}/{job_id}_thumb.jpg",
                thumb_path,
                content_type="image/jpeg",
            )

        unique_animals_count = sum(1 for t in tracks_summary if t["category"] == "animal")
        primary_species = species_summary[0]["species_label"] if species_summary else None
        primary_confidence = species_summary[0]["max_confidence"] if species_summary else None
        duration_ms = max(1, int(round((time.perf_counter() - started_perf) * 1000)))

        with session_factory() as db:
            job = db.get(VideoDetectionJob, job_id)
            if not job:
                return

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
                        best_track_crops[ev.track_id][2] if ev.track_id in best_track_crops else None
                    )
                    if ev.track_id not in representative_event_by_track or (
                        best_fidx_for_track is not None and ev.frame_index == best_fidx_for_track
                    ):
                        representative_event_by_track[ev.track_id] = ev_row
                db.add_all(event_rows)
                db.flush()

                # Back-link representative VideoDetectionEvent IDs onto AnimalEmbedding & ReidMatch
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

            job.processed_video_object_key = processed_key
            job.processed_content_type = processed_ct
            job.processed_file_size_bytes = processed_size
            job.thumbnail_object_key = thumb_key
            job.sampled_frames_count = len(sampled_indices)
            job.frames_processed = processed_count
            job.total_detection_events = len(reconciled_events)
            job.unique_tracks_count = len(tracks_summary)
            job.unique_animals_count = unique_animals_count
            job.primary_species = primary_species
            job.primary_confidence = primary_confidence
            job.species_summary = species_summary
            job.tracks_summary = tracks_summary
            job.detector_model = detector_model_name[:160]
            job.classifier_model = classifier_model_name[:160]
            job.tracker_name = tracker.tracker_name
            job.processing_duration_ms = duration_ms
            job.status = "completed"
            job.progress_percent = 100
            job.current_stage = "completed"
            job.error_message = None
            job.completed_at = datetime.now(timezone.utc)
            db.commit()

        logger.info(
            "Completed video detection job=%s frames=%d events=%d unique_animals=%d reid_resolved=%d primary=%s duration_ms=%d",
            job_id,
            processed_count,
            len(reconciled_events),
            unique_animals_count,
            len(track_identity_map),
            primary_species,
            duration_ms,
        )

    except Exception as exc:
        logger.exception("Video detection job=%s failed: %s", job_id, exc)
        err_text = f"{type(exc).__name__}: {str(exc)}"
        duration_ms = max(1, int(round((time.perf_counter() - started_perf) * 1000)))
        try:
            with session_factory() as db:
                job = db.get(VideoDetectionJob, job_id)
                if job:
                    job.status = "failed"
                    job.current_stage = "failed"
                    job.error_message = err_text[:500]
                    job.processing_duration_ms = duration_ms
                    job.completed_at = datetime.now(timezone.utc)
                    db.commit()
        except Exception:
            logger.exception("Failed to persist failure status for video job=%s", job_id)
    finally:
        for _score, crop_img, _fidx, _ts in best_track_crops.values():
            try:
                crop_img.close()
            except Exception:
                pass
        best_track_crops.clear()
        tmp_dir_obj.cleanup()


class VideoDetectionWorkerManager:
    """Bounded thread pool for CPU-safe background video processing without blocking FastAPI."""

    def __init__(self, max_workers: int = 1) -> None:
        self._max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers,
                    thread_name_prefix="wicps-video-worker",
                )
            return self._executor

    def submit_job(
        self,
        job_id: uuid.UUID,
        *,
        session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
        settings: Settings | None = None,
        storage: ObjectStorageBackend | None = None,
        pipeline: AnimalDetectionPipeline | None = None,
        reid_extractor: MegaDescriptorExtractor | None = None,
    ) -> Future:
        return self._get_executor().submit(
            process_video_detection_job,
            job_id,
            session_factory=session_factory,
            settings=settings,
            storage=storage,
            pipeline=pipeline,
            reid_extractor=reid_extractor,
        )

    def shutdown(self, wait: bool = False) -> None:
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
                max_workers=cfg.video_detection_max_workers
            )
        return _default_worker_manager
