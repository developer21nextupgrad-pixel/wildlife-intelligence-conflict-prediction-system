"""Multi-Camera Isolated Real-Time CCTV Detection Worker Architecture (Phase 2).

Key architectural guarantees:
- Non-blocking: all RTSP reading, frame preprocessing, ML inference, ByteTrack tracking,
  and DB persistence run in isolated background threads outside FastAPI request handlers.
- Two-thread design per camera (Reader + Inference) connected by a bounded queue (maxsize=2)
  with drop-oldest backpressure so memory stays strictly O(1) and live streams never lag.
- Reuses existing AnimalDetectionPipeline (MegaDetector + SpeciesNet), ByteTrackWildlifeTracker,
  and Phase 1 draw_detections_on_frame without rewriting Photo or Video detection.
- Two-layer deduplication: ByteTrack track-ID tracking + per-(camera, track_id) and
  per-(camera, species) cooldown window prevents flooding events/sightings/alerts.
- Fault isolation: exceptions or disconnects on one camera trigger exponential-backoff
  reconnection on that camera only, never stopping other active cameras.
- Duplicate-worker prevention via thread-safe manager registry + max active camera cap.
- Guaranteed resource cleanup (OpenCV VideoCapture release + thread join) on stop/shutdown.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import io
import logging
import math
import os
import queue
import threading
import time
from typing import Any, Callable, Protocol
import uuid

import cv2
import numpy as np
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.models import CctvCamera
from app.services.animal_detection import AnimalDetectionPipeline, get_animal_detection_pipeline
from app.services.cctv_integration import record_cctv_detection_event
from app.services.cctv_security import (
    assemble_authenticated_rtsp_url,
    decrypt_cctv_secret,
    validate_cctv_rtsp_url,
)
from app.services.reid_service import normalize_species_family
from app.services.storage import ObjectStorageBackend, get_storage_backend
from app.services.video_detection import draw_detections_on_frame
from app.services.video_tracker import ByteTrackWildlifeTracker

logger = logging.getLogger("wicps.cctv.worker")

MIN_ANIMAL_CROP_PX = 16


def extract_validated_animal_crop(
    pil_image: Image.Image,
    bbox: dict[str, Any] | None,
    *,
    min_crop_px: int = MIN_ANIMAL_CROP_PX,
) -> Image.Image | None:
    """Extract a validated animal crop from a normalized bbox (xmin, ymin, width, height).

    Returns ``None`` instead of silently falling back to the full frame when the bbox is
    missing, non-numeric, non-positive, out of bounds, or smaller than ``min_crop_px``.
    """
    if not isinstance(bbox, dict):
        return None
    img_w, img_h = pil_image.size
    if img_w <= 0 or img_h <= 0:
        return None
    try:
        xmin = float(bbox["xmin"])
        ymin = float(bbox["ymin"])
        width = float(bbox["width"])
        height = float(bbox["height"])
    except (KeyError, TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (xmin, ymin, width, height)):
        return None
    if width <= 0.0 or height <= 0.0:
        return None
    if xmin >= 1.0 or ymin >= 1.0 or (xmin + width) <= 0.0 or (ymin + height) <= 0.0:
        return None

    clamped_x0 = max(0.0, min(1.0, xmin))
    clamped_y0 = max(0.0, min(1.0, ymin))
    clamped_x1 = max(0.0, min(1.0, xmin + width))
    clamped_y1 = max(0.0, min(1.0, ymin + height))
    cx0 = int(round(clamped_x0 * img_w))
    cy0 = int(round(clamped_y0 * img_h))
    cx1 = int(round(clamped_x1 * img_w))
    cy1 = int(round(clamped_y1 * img_h))
    min_px = max(1, int(min_crop_px))
    if (cx1 - cx0) < min_px or (cy1 - cy0) < min_px:
        return None
    return pil_image.crop((cx0, cy0, cx1, cy1))


class CctvFrameSource(Protocol):
    """Abstract frame source implemented by OpenCvRtspFrameSource and mock/test sources."""

    def open(self) -> bool: ...

    def read(self) -> tuple[bool, np.ndarray | None]: ...

    def release(self) -> None: ...


class OpenCvRtspFrameSource:
    """OpenCV FFMPEG RTSP reader with TCP transport and bounded connect/read timeouts."""

    def __init__(
        self,
        rtsp_url: str,
        *,
        connect_timeout_seconds: float = 8.0,
        read_timeout_seconds: float = 8.0,
    ) -> None:
        self._rtsp_url = rtsp_url
        self._connect_timeout_us = int(max(1.0, connect_timeout_seconds) * 1_000_000)
        self._read_timeout_us = int(max(1.0, read_timeout_seconds) * 1_000_000)
        self._cap: cv2.VideoCapture | None = None

    def open(self) -> bool:
        self.release()
        # Force TCP + strict socket timeout so dead RTSP endpoints never hang indefinitely
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
            f"rtsp_transport;tcp|stimeout;{self._connect_timeout_us}|rw_timeout;{self._read_timeout_us}"
        )
        cap = cv2.VideoCapture(self._rtsp_url, cv2.CAP_FFMPEG)
        try:
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        if not cap.isOpened():
            cap.release()
            return False
        self._cap = cap
        return True

    def read(self) -> tuple[bool, np.ndarray | None]:
        if self._cap is None:
            return (False, None)
        ok, frame = self._cap.read()
        if not ok or frame is None or frame.size == 0:
            return (False, None)
        return (True, frame)

    def release(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None


@dataclass
class CctvCameraRuntimeConfig:
    camera_id: uuid.UUID
    camera_code: str
    name: str
    normalized_rtsp_url: str
    username: str | None
    password: str | None
    confidence_threshold: float
    frame_interval_seconds: float
    input_width: int
    detection_cooldown_seconds: int
    reconnect_interval_seconds: int
    country_code: str | None


@dataclass
class CctvWorkerMetrics:
    camera_id: uuid.UUID
    camera_code: str
    worker_status: str = "starting"
    connection_status: str = "connecting"
    frames_read: int = 0
    frames_processed: int = 0
    frames_dropped: int = 0
    events_recorded: int = 0
    reconnect_attempts: int = 0
    active_tracks_count: int = 0
    last_frame_at: datetime | None = None
    last_connected_at: datetime | None = None
    last_detection_at: datetime | None = None
    last_detected_species: str | None = None
    last_error: str | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def _resize_frame_preserving_aspect(frame_bgr: np.ndarray, max_width: int) -> np.ndarray:
    h, w = frame_bgr.shape[:2]
    if w <= max_width or max_width < 120:
        return frame_bgr
    scale = max_width / float(w)
    new_h = max(64, int(round(h * scale)))
    return cv2.resize(frame_bgr, (max_width, new_h), interpolation=cv2.INTER_AREA)


def _encode_bgr_jpeg(frame_bgr: np.ndarray, quality: int = 75) -> bytes | None:
    ok, buf = cv2.imencode(".jpg", frame_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    if not ok:
        return None
    return buf.tobytes()


def _bgr_to_pil_rgb(frame_bgr: np.ndarray) -> Image.Image:
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb)


class CctvCameraWorker:
    """Isolated two-thread worker (Reader + Inference/Tracking) for a single CCTV camera."""

    def __init__(
        self,
        *,
        config: CctvCameraRuntimeConfig,
        settings: Settings,
        session_factory: sessionmaker[Session],
        storage: ObjectStorageBackend,
        pipeline_getter: Callable[[Settings], AnimalDetectionPipeline],
        source_factory: Callable[[CctvCameraRuntimeConfig, Settings], CctvFrameSource],
    ) -> None:
        self.config = config
        self.settings = settings
        self.session_factory = session_factory
        self.storage = storage
        self.pipeline_getter = pipeline_getter
        self.source_factory = source_factory

        self._stop_event = threading.Event()
        self._frame_queue: queue.Queue[tuple[np.ndarray, float]] = queue.Queue(
            maxsize=max(1, settings.cctv_frame_queue_size)
        )
        self._preview_lock = threading.Lock()
        self._latest_preview_jpeg: bytes | None = None
        self._latest_preview_at: datetime | None = None

        self._metrics_lock = threading.Lock()
        self._metrics = CctvWorkerMetrics(
            camera_id=config.camera_id,
            camera_code=config.camera_code,
        )

        # Deduplication state (strictly per-camera):
        # track_id -> last event monotonic time; species_family -> last event monotonic time
        self._emitted_track_times: dict[int, float] = {}
        self._emitted_species_times: dict[str, float] = {}
        self._track_identity_cache: dict[int, dict[str, Any]] = {}

        self._reader_thread: threading.Thread | None = None
        self._inference_thread: threading.Thread | None = None
        self._last_db_heartbeat: float = 0.0
        self._last_storage_preview_upload: float = 0.0

    def start(self) -> None:
        if self.is_alive():
            return
        self._stop_event.clear()
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name=f"cctv-reader-{self.config.camera_code}",
            daemon=True,
        )
        self._inference_thread = threading.Thread(
            target=self._inference_loop,
            name=f"cctv-infer-{self.config.camera_code}",
            daemon=True,
        )
        self._reader_thread.start()
        self._inference_thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        for t in (self._reader_thread, self._inference_thread):
            if t is not None and t.is_alive():
                t.join(timeout=timeout)
        self._update_db_status(connection_status="offline", worker_status="stopped", last_error=None)
        with self._metrics_lock:
            self._metrics.worker_status = "stopped"
            self._metrics.connection_status = "offline"

    def is_alive(self) -> bool:
        return bool(
            (self._reader_thread and self._reader_thread.is_alive())
            or (self._inference_thread and self._inference_thread.is_alive())
        )

    def get_latest_preview(self) -> tuple[bytes | None, datetime | None]:
        with self._preview_lock:
            return (self._latest_preview_jpeg, self._latest_preview_at)

    def get_metrics(self) -> CctvWorkerMetrics:
        with self._metrics_lock:
            return CctvWorkerMetrics(**self._metrics.__dict__)

    def _enqueue_latest_frame(self, frame: np.ndarray) -> None:
        """Bounded queue with drop-oldest backpressure so reader never blocks or grows RAM."""
        item = (frame, time.monotonic())
        while True:
            try:
                self._frame_queue.put_nowait(item)
                return
            except queue.Full:
                try:
                    self._frame_queue.get_nowait()
                    with self._metrics_lock:
                        self._metrics.frames_dropped += 1
                except queue.Empty:
                    return

    def _update_db_status(
        self,
        *,
        connection_status: str | None = None,
        worker_status: str | None = None,
        last_error: str | None = ...,  # type: ignore[assignment]
        connected_now: bool = False,
        heartbeat_now: bool = False,
        preview_object_key: str | None = None,
    ) -> None:
        try:
            with self.session_factory() as db:
                cam = db.get(CctvCamera, self.config.camera_id)
                if cam is None:
                    return
                now = datetime.now(timezone.utc)
                if connection_status is not None:
                    cam.connection_status = connection_status
                if worker_status is not None:
                    cam.worker_status = worker_status
                if last_error is not ...:
                    cam.last_error = last_error[:1000] if last_error else None
                if connected_now:
                    cam.last_connected_at = now
                if heartbeat_now:
                    cam.last_heartbeat_at = now
                if preview_object_key is not None:
                    cam.latest_preview_object_key = preview_object_key
                db.commit()
        except Exception as exc:
            logger.debug("CCTV DB status update skipped for %s: %s", self.config.camera_code, exc)

    def _reader_loop(self) -> None:
        backoff = max(1.0, float(self.config.reconnect_interval_seconds))
        max_backoff = max(backoff, float(self.settings.cctv_max_reconnect_backoff_seconds))

        while not self._stop_event.is_set():
            source: CctvFrameSource | None = None
            try:
                with self._metrics_lock:
                    self._metrics.connection_status = (
                        "reconnecting" if self._metrics.reconnect_attempts > 0 else "connecting"
                    )
                    self._metrics.worker_status = (
                        "reconnecting" if self._metrics.reconnect_attempts > 0 else "starting"
                    )
                self._update_db_status(
                    connection_status=self._metrics.connection_status,
                    worker_status=self._metrics.worker_status,
                )

                source = self.source_factory(self.config, self.settings)
                if not source.open():
                    raise ConnectionError("Unable to open CCTV RTSP stream.")

                # Connected successfully: reset backoff
                backoff = max(1.0, float(self.config.reconnect_interval_seconds))
                now_dt = datetime.now(timezone.utc)
                with self._metrics_lock:
                    self._metrics.connection_status = "online"
                    self._metrics.worker_status = "running"
                    self._metrics.last_connected_at = now_dt
                    self._metrics.last_error = None
                self._update_db_status(
                    connection_status="online",
                    worker_status="running",
                    last_error=None,
                    connected_now=True,
                    heartbeat_now=True,
                )

                consecutive_empty = 0
                while not self._stop_event.is_set():
                    ok, frame = source.read()
                    if not ok or frame is None:
                        consecutive_empty += 1
                        if consecutive_empty >= 3:
                            raise ConnectionError("CCTV stream interrupted or reached EOF.")
                        self._stop_event.wait(0.05)
                        continue

                    consecutive_empty = 0
                    with self._metrics_lock:
                        self._metrics.frames_read += 1
                        self._metrics.last_frame_at = datetime.now(timezone.utc)
                    self._enqueue_latest_frame(frame)

                    now_mono = time.monotonic()
                    if now_mono - self._last_db_heartbeat >= 10.0:
                        self._last_db_heartbeat = now_mono
                        self._update_db_status(heartbeat_now=True)

            except Exception as exc:
                if self._stop_event.is_set():
                    break
                err_msg = str(exc) or exc.__class__.__name__
                logger.warning(
                    "CCTV camera %s stream error (%s); reconnecting in %.1fs",
                    self.config.camera_code,
                    err_msg,
                    backoff,
                )
                with self._metrics_lock:
                    self._metrics.reconnect_attempts += 1
                    self._metrics.connection_status = "reconnecting"
                    self._metrics.worker_status = "reconnecting"
                    self._metrics.last_error = err_msg
                self._update_db_status(
                    connection_status="reconnecting",
                    worker_status="reconnecting",
                    last_error=err_msg,
                )
                self._stop_event.wait(backoff)
                backoff = min(max_backoff, backoff * 1.5)
            finally:
                if source is not None:
                    try:
                        source.release()
                    except Exception:
                        pass

    def _is_event_eligible(
        self,
        *,
        track_id: int,
        species_label: str,
        now_mono: float,
    ) -> tuple[bool, str]:
        """Pure two-layer cooldown check (track-ID + species-family) without mutating state."""
        cooldown = max(1.0, float(self.config.detection_cooldown_seconds))

        # Prune stale keys periodically to keep memory O(active_tracks)
        if len(self._emitted_track_times) > 512:
            cutoff = now_mono - max(cooldown * 4.0, 300.0)
            self._emitted_track_times = {
                tid: ts for tid, ts in self._emitted_track_times.items() if ts >= cutoff
            }
            self._track_identity_cache = {
                tid: val
                for tid, val in self._track_identity_cache.items()
                if tid in self._emitted_track_times
            }

        last_track_ts = self._emitted_track_times.get(track_id)
        if last_track_ts is not None and (now_mono - last_track_ts) < cooldown:
            return (False, "")

        species_family, _ = normalize_species_family(species_label)
        species_key = (species_family or species_label).strip().lower()
        last_species_ts = self._emitted_species_times.get(species_key)
        if last_species_ts is not None and (now_mono - last_species_ts) < cooldown:
            return (False, species_key)

        return (True, species_key)

    def _record_event_emitted(
        self,
        *,
        track_id: int,
        species_key: str,
        now_mono: float,
    ) -> None:
        self._emitted_track_times[track_id] = now_mono
        self._emitted_species_times[species_key] = now_mono

    def _should_emit_event(
        self,
        *,
        track_id: int,
        species_label: str,
        now_mono: float,
    ) -> bool:
        """Two-layer deduplication: track-ID cooldown + species-family cooldown."""
        eligible, species_key = self._is_event_eligible(
            track_id=track_id,
            species_label=species_label,
            now_mono=now_mono,
        )
        if not eligible:
            return False
        self._record_event_emitted(
            track_id=track_id,
            species_key=species_key,
            now_mono=now_mono,
        )
        return True

    def _inference_loop(self) -> None:
        tracker = ByteTrackWildlifeTracker(
            high_conf_threshold=max(0.20, float(self.config.confidence_threshold)),
            low_conf_threshold=max(0.10, float(self.config.confidence_threshold) * 0.5),
            iou_threshold=self.settings.video_tracker_iou_threshold,
            max_lost_seconds=max(
                2.5, float(self.settings.video_tracker_max_lost_seconds)
            ),
        )

        last_infer_mono = 0.0
        frame_seq = 0
        start_mono = time.monotonic()

        while not self._stop_event.is_set():
            try:
                frame_bgr, captured_mono = self._frame_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            now_mono = time.monotonic()
            # Enforce configurable frame processing interval (still keep preview responsive)
            if last_infer_mono > 0 and (now_mono - last_infer_mono) < self.config.frame_interval_seconds:
                continue
            last_infer_mono = now_mono
            frame_seq += 1

            try:
                resized = _resize_frame_preserving_aspect(frame_bgr, self.config.input_width)
                pil_rgb = _bgr_to_pil_rgb(resized)

                pipeline = self.pipeline_getter(self.settings)
                outcome = pipeline.analyze_image(
                    pil_rgb,
                    image_key=f"{self.config.camera_code}_frame_{frame_seq}.jpg",
                    country_code=self.config.country_code,
                )

                # Filter detections strictly by detector confidence threshold (animals only for tracking/events)
                raw_dets: list[dict[str, Any]] = []
                for det in outcome.get("detections") or []:
                    if det.get("category") != "animal":
                        continue
                    det_conf = float(det.get("detector_confidence") or 0.0)
                    if det_conf < self.config.confidence_threshold:
                        continue
                    raw_dets.append(det)

                elapsed_sec = max(0.0, captured_mono - start_mono)
                tracked_items = tracker.update(
                    frame_index=frame_seq,
                    timestamp_seconds=elapsed_sec,
                    detections=raw_dets,
                )

                # Keep long-running 24/7 CCTV worker memory strictly bounded
                if len(tracker.finished_tracks) > 256:
                    tracker.finished_tracks.clear()

                # Draw annotated boxes, stable track IDs, and known permanent Animal IDs
                if not hasattr(self, "_track_identity_cache"):
                    self._track_identity_cache: dict[int, dict[str, Any]] = {}
                known_track_codes = {
                    tid: str(info["animal_code"])
                    for tid, info in self._track_identity_cache.items()
                    if info.get("animal_code")
                }
                annotated_bgr = draw_detections_on_frame(
                    resized,
                    tracked_items,
                    timestamp_seconds=elapsed_sec,
                    unique_animals_so_far=max(
                        len(tracker.active_tracks),
                        self._metrics.events_recorded,
                    ),
                    track_animal_codes=known_track_codes,
                )
                annotated_jpeg = _encode_bgr_jpeg(
                    annotated_bgr, quality=self.settings.cctv_preview_jpeg_quality
                )

                if annotated_jpeg:
                    with self._preview_lock:
                        self._latest_preview_jpeg = annotated_jpeg
                        self._latest_preview_at = datetime.now(timezone.utc)

                    # In external worker mode, periodically persist latest preview to ObjectStorage
                    if (
                        self.settings.cctv_worker_mode.strip().lower() == "external"
                        and (now_mono - self._last_storage_preview_upload) >= 3.0
                    ):
                        self._last_storage_preview_upload = now_mono
                        key = self.storage.put_bytes(
                            f"cctv-live-previews/{self.config.camera_code}/latest.jpg",
                            annotated_jpeg,
                            content_type="image/jpeg",
                        )
                        self._update_db_status(preview_object_key=key, heartbeat_now=True)

                # Persist deduplicated wildlife detection events + shared Animal Re-ID + WICPS integration
                img_w, img_h = pil_rgb.size
                active_track_ids = {int(item.track_id) for item in tracked_items}
                self._track_identity_cache = {
                    tid: info
                    for tid, info in self._track_identity_cache.items()
                    if tid in active_track_ids
                }
                for item in tracked_items:
                    tid = int(item.track_id)
                    sp_label = str(item.species_label or "Unknown / Needs Review")
                    cls_conf = (
                        float(item.classification_confidence)
                        if item.classification_confidence is not None
                        else None
                    )
                    sp_conf = float(item.species_confidence or 0.0)
                    det_conf = float(item.detector_confidence or 0.0)
                    if det_conf < self.config.confidence_threshold:
                        continue

                    species_family, _ = normalize_species_family(sp_label)
                    cached_identity = self._track_identity_cache.get(tid)
                    if cached_identity and cached_identity.get("species_family") not in {None, species_family}:
                        # The track has changed species identity: never reuse Re-ID identity state.
                        self._track_identity_cache.pop(tid, None)
                        cached_identity = None
                    eligible, species_key = self._is_event_eligible(
                        track_id=tid,
                        species_label=sp_label,
                        now_mono=now_mono,
                    )
                    if not eligible:
                        continue

                    bbox_dict = item.bbox or {}
                    animal_crop = extract_validated_animal_crop(pil_rgb, bbox_dict)

                    detected_at = datetime.now(timezone.utc)
                    with self.session_factory() as db:
                        cam = db.get(CctvCamera, self.config.camera_id)
                        if cam is None:
                            break
                        recorded_ev = record_cctv_detection_event(
                            db,
                            camera=cam,
                            storage=self.storage,
                            settings=self.settings,
                            track_id=tid,
                            category=str(item.category or "animal"),
                            species_label=sp_label,
                            common_name=item.common_name,
                            scientific_name=item.scientific_name,
                            detector_confidence=det_conf,
                            species_confidence=sp_conf,
                            classification_confidence=cls_conf,
                            taxonomic_rank=item.taxonomic_rank,
                            classification_status=item.classification_status,
                            taxonomy_id=item.taxonomy_id,
                            taxonomic_hierarchy=item.taxonomic_hierarchy,
                            original_prediction=item.original_prediction,
                            uncertainty_reason=item.uncertainty_reason,
                            needs_review=bool(item.needs_review),
                            bbox=bbox_dict,
                            annotated_jpeg=annotated_jpeg,
                            detected_at=detected_at,
                            dedup_key=f"{self.config.camera_id}:t{tid}:{int(now_mono)}",
                            animal_crop=animal_crop,
                            cached_track_identity=cached_identity,
                        )
                        if recorded_ev.animal_identity_id and recorded_ev.animal_code:
                            self._track_identity_cache[tid] = {
                                "animal_identity_id": str(recorded_ev.animal_identity_id),
                                "animal_code": recorded_ev.animal_code,
                                "reid_similarity_score": recorded_ev.reid_similarity_score,
                                "species_family": species_family,
                            }
                        db.commit()

                    # Commit cooldown only after durable DB persistence succeeds
                    self._record_event_emitted(
                        track_id=tid,
                        species_key=species_key,
                        now_mono=now_mono,
                    )
                    with self._metrics_lock:
                        self._metrics.events_recorded += 1
                        self._metrics.last_detection_at = detected_at
                        self._metrics.last_detected_species = sp_label

                with self._metrics_lock:
                    self._metrics.frames_processed += 1
                    self._metrics.active_tracks_count = len(tracker.active_tracks)

            except Exception as exc:
                err_msg = str(exc) or exc.__class__.__name__
                logger.warning(
                    "CCTV camera %s inference error (isolated; worker continues): %s",
                    self.config.camera_code,
                    err_msg,
                )
                with self._metrics_lock:
                    self._metrics.last_error = err_msg
                self._update_db_status(last_error=err_msg)


def _default_rtsp_source_factory(
    config: CctvCameraRuntimeConfig,
    settings: Settings,
) -> CctvFrameSource:
    # Re-validate SSRF/network policy right before opening socket (guards against DNS rebinding)
    validate_cctv_rtsp_url(
        config.normalized_rtsp_url,
        allowed_hosts=settings.cctv_allowed_hosts_set,
        allowed_cidrs=settings.cctv_allowed_cidrs_list,
        resolve_dns=True,
    )
    full_url = assemble_authenticated_rtsp_url(
        config.normalized_rtsp_url,
        username=config.username,
        password=config.password,
    )
    return OpenCvRtspFrameSource(
        full_url,
        connect_timeout_seconds=settings.cctv_rtsp_connect_timeout_seconds,
        read_timeout_seconds=settings.cctv_rtsp_read_timeout_seconds,
    )


def build_runtime_config_from_model(
    camera: CctvCamera,
    settings: Settings,
) -> CctvCameraRuntimeConfig:
    normalized_url = decrypt_cctv_secret(camera.stream_url_encrypted, settings)
    if not normalized_url:
        raise ValueError("Camera stream URL is missing or corrupted.")
    username = decrypt_cctv_secret(camera.stream_username_encrypted, settings)
    password = decrypt_cctv_secret(camera.stream_password_encrypted, settings)
    return CctvCameraRuntimeConfig(
        camera_id=camera.id,
        camera_code=camera.camera_code,
        name=camera.name,
        normalized_rtsp_url=normalized_url,
        username=username,
        password=password,
        confidence_threshold=float(camera.confidence_threshold),
        frame_interval_seconds=float(camera.frame_interval_seconds),
        input_width=int(camera.input_width),
        detection_cooldown_seconds=int(camera.detection_cooldown_seconds),
        reconnect_interval_seconds=int(camera.reconnect_interval_seconds),
        country_code=camera.country_code,
    )


def test_cctv_rtsp_connection(
    *,
    normalized_url: str,
    username: str | None,
    password: str | None,
    settings: Settings,
    source_factory: Callable[[CctvCameraRuntimeConfig, Settings], CctvFrameSource] | None = None,
) -> dict[str, Any]:
    """Tests RTSP stream connectivity safely without ever echoing credentials back."""
    validate_cctv_rtsp_url(
        normalized_url,
        allowed_hosts=settings.cctv_allowed_hosts_set,
        allowed_cidrs=settings.cctv_allowed_cidrs_list,
        resolve_dns=True,
    )
    dummy_cfg = CctvCameraRuntimeConfig(
        camera_id=uuid.uuid4(),
        camera_code="TEST-PROBE",
        name="Connection Test",
        normalized_rtsp_url=normalized_url,
        username=username,
        password=password,
        confidence_threshold=settings.cctv_default_confidence_threshold,
        frame_interval_seconds=1.0,
        input_width=640,
        detection_cooldown_seconds=30,
        reconnect_interval_seconds=5,
        country_code=settings.speciesnet_default_country,
    )
    factory = source_factory or _default_rtsp_source_factory
    started = time.monotonic()
    source = factory(dummy_cfg, settings)
    try:
        if not source.open():
            return {
                "reachable": False,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "width": None,
                "height": None,
                "message": "Failed to open RTSP stream (verify camera reachability, port, and credentials).",
            }
        ok, frame = source.read()
        elapsed_ms = int((time.monotonic() - started) * 1000)
        if not ok or frame is None:
            return {
                "reachable": False,
                "latency_ms": elapsed_ms,
                "width": None,
                "height": None,
                "message": "Connected to RTSP server, but no video frame could be decoded.",
            }
        h, w = frame.shape[:2]
        return {
            "reachable": True,
            "latency_ms": elapsed_ms,
            "width": int(w),
            "height": int(h),
            "message": f"Successfully decoded live RTSP frame ({w}x{h}) in {elapsed_ms} ms.",
        }
    finally:
        source.release()


class CctvWorkerManager:
    """Thread-safe multi-camera worker registry enforcing no duplicates, max cap, and clean shutdown."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] = SessionLocal,
        storage_getter: Callable[[Settings], ObjectStorageBackend] = get_storage_backend,
        pipeline_getter: Callable[[Settings], AnimalDetectionPipeline] = get_animal_detection_pipeline,
        source_factory: Callable[[CctvCameraRuntimeConfig, Settings], CctvFrameSource] = _default_rtsp_source_factory,
    ) -> None:
        self._lock = threading.Lock()
        self._workers: dict[uuid.UUID, CctvCameraWorker] = {}
        self._session_factory = session_factory
        self._storage_getter = storage_getter
        self._pipeline_getter = pipeline_getter
        self._source_factory = source_factory

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for w in self._workers.values() if w.is_alive())

    def is_running(self, camera_id: uuid.UUID) -> bool:
        with self._lock:
            w = self._workers.get(camera_id)
            return bool(w is not None and w.is_alive())

    def start_camera(self, camera: CctvCamera, settings: Settings) -> CctvWorkerMetrics:
        if not camera.enabled:
            raise ValueError("Cannot start monitoring on a disabled camera. Enable it first.")

        with self._lock:
            existing = self._workers.get(camera.id)
            if existing is not None and existing.is_alive():
                # Strictly prevent duplicate workers for the same camera
                return existing.get_metrics()

            live_count = sum(1 for w in self._workers.values() if w.is_alive())
            if live_count >= settings.cctv_max_active_cameras:
                raise RuntimeError(
                    f"Maximum active CCTV camera limit ({settings.cctv_max_active_cameras}) reached. "
                    "Stop another camera or raise CCTV_MAX_ACTIVE_CAMERAS."
                )

            runtime_cfg = build_runtime_config_from_model(camera, settings)
            worker = CctvCameraWorker(
                config=runtime_cfg,
                settings=settings,
                session_factory=self._session_factory,
                storage=self._storage_getter(settings),
                pipeline_getter=self._pipeline_getter,
                source_factory=self._source_factory,
            )
            self._workers[camera.id] = worker
            worker.start()
            return worker.get_metrics()

    def stop_camera(self, camera_id: uuid.UUID, timeout: float = 5.0) -> bool:
        with self._lock:
            worker = self._workers.pop(camera_id, None)
        if worker is None:
            return False
        worker.stop(timeout=timeout)
        return True

    def stop_all(self, timeout: float = 5.0) -> int:
        with self._lock:
            workers = list(self._workers.values())
            self._workers.clear()
        for worker in workers:
            try:
                worker.stop(timeout=timeout)
            except Exception as exc:
                logger.warning("Error stopping CCTV worker %s: %s", worker.config.camera_code, exc)
        return len(workers)

    def get_preview_jpeg(self, camera_id: uuid.UUID) -> tuple[bytes | None, datetime | None]:
        with self._lock:
            worker = self._workers.get(camera_id)
        if worker is None:
            return (None, None)
        return worker.get_latest_preview()

    def get_camera_metrics(self, camera_id: uuid.UUID) -> CctvWorkerMetrics | None:
        with self._lock:
            worker = self._workers.get(camera_id)
        if worker is None:
            return None
        return worker.get_metrics()

    def health_snapshot(self, settings: Settings) -> dict[str, Any]:
        with self._lock:
            items = list(self._workers.values())
        workers_payload = []
        active = 0
        for w in items:
            m = w.get_metrics()
            alive = w.is_alive()
            if alive:
                active += 1
            workers_payload.append(
                {
                    "camera_id": str(m.camera_id),
                    "camera_code": m.camera_code,
                    "alive": alive,
                    "worker_status": m.worker_status,
                    "connection_status": m.connection_status,
                    "frames_read": m.frames_read,
                    "frames_processed": m.frames_processed,
                    "frames_dropped": m.frames_dropped,
                    "events_recorded": m.events_recorded,
                    "reconnect_attempts": m.reconnect_attempts,
                    "active_tracks_count": m.active_tracks_count,
                    "last_frame_at": m.last_frame_at.isoformat() if m.last_frame_at else None,
                    "last_connected_at": m.last_connected_at.isoformat() if m.last_connected_at else None,
                    "last_detection_at": m.last_detection_at.isoformat() if m.last_detection_at else None,
                    "last_detected_species": m.last_detected_species,
                    "last_error": m.last_error,
                }
            )
        return {
            "worker_mode": settings.cctv_worker_mode,
            "active_workers": active,
            "max_active_cameras": settings.cctv_max_active_cameras,
            "workers": workers_payload,
        }

    def sync_desired_cameras(self, settings: Settings) -> None:
        """Reconciles running workers with DB `enabled=True & monitoring_desired=True` (used by standalone worker)."""
        with self._session_factory() as db:
            cameras = list(db.execute(select(CctvCamera)).scalars().all())
            desired_map = {
                cam.id: cam for cam in cameras if cam.enabled and cam.monitoring_desired
            }

        with self._lock:
            current_ids = list(self._workers.keys())

        # Stop workers no longer desired or disabled
        for cid in current_ids:
            if cid not in desired_map:
                self.stop_camera(cid)

        # Start desired cameras up to max limit
        for cid, cam in desired_map.items():
            if not self.is_running(cid):
                try:
                    self.start_camera(cam, settings)
                except Exception as exc:
                    logger.warning(
                        "Standalone CCTV worker could not start camera %s: %s",
                        cam.camera_code,
                        exc,
                    )


_default_cctv_manager = CctvWorkerManager()


def get_cctv_worker_manager() -> CctvWorkerManager:
    return _default_cctv_manager
