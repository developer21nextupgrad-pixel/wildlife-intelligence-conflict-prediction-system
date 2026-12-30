"""Isolated Multi-Camera RTSP Worker for the WICPS Office Security Module.

Architecture & safety guarantees:
- Leaves ``cctv_worker.py`` and Wildlife Detection completely unmodified.
- Reuses ``OpenCvRtspFrameSource``, ``cctv_security``, ``ByteTrackWildlifeTracker``,
  ``AnimalDetectionPipeline`` (filtering strictly ``category == 'human'``),
  and ``ObjectStorageBackend``.
- Two-thread design per camera (Reader + Inference) with bounded drop-oldest queue
  so memory remains O(1) and live streams never stall FastAPI handlers.
- Rolling frame buffer supports short MP4 clip capture via OpenCV ``VideoWriter``
  with graceful JPEG snapshot fallback if MP4 encoding is unavailable.
- Emits ``camera_disconnected``, ``camera_restored``, ``unauthorized_person_detected``,
  ``restricted_zone_entry``, ``loitering_detected``, and ``possible_laptop_removal``
  events with strict deduplication, cooldown, and notification dispatch.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import os
import queue
import tempfile
import threading
import time
from typing import Any, Callable
import uuid

from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal
from app.models.cctv import CctvCamera
from app.models.office_security import (
    ObjectMonitoringConfiguration,
    OfficeSecurityCamera,
    OfficeSecuritySchedule,
    OfficeSecuritySetting,
    SecurityEvent,
    SecurityEvidence,
    SecurityZone,
)
from app.services.cctv_security import (
    assemble_authenticated_rtsp_url,
    decrypt_cctv_secret,
    validate_cctv_rtsp_url,
)
from app.services.office_security_core import (
    DEFAULT_OFFICE_CLOSING_TIME,
    DEFAULT_OFFICE_OPENING_TIME,
    DEFAULT_OFFICE_TIMEZONE,
    DEFAULT_RESTRICTED_END_TIME,
    DEFAULT_RESTRICTED_START_TIME,
    DEFAULT_WORKING_DAYS,
    EVENT_CAMERA_DISCONNECTED,
    EVENT_CAMERA_RESTORED,
    EVENT_LOITERING_DETECTED,
    EVENT_POSSIBLE_LAPTOP_REMOVAL,
    EVENT_RESTRICTED_ZONE_ENTRY,
    EVENT_UNAUTHORIZED_PERSON,
    ObjectMonitorState,
    ObjectObservationInput,
    OfficeScheduleConfig,
    ZonePresenceTracker,
    bbox_anchor_point,
    bbox_iou,
    compute_office_event_dedup_key,
    evaluate_object_monitoring_state,
    evaluate_office_schedule,
    normalize_zone_polygon,
    point_in_normalized_polygon,
    polygon_bounding_bbox,
    redact_sensitive_text,
    should_suppress_by_cooldown,
)
from app.services.office_security_notifications import dispatch_security_event_alerts
from app.services.office_security_object_detector import (
    crop_jpeg_to_polygon_bbox,
    get_object_detector,
)
from app.services.storage import ObjectStorageBackend, get_storage_backend

logger = logging.getLogger("wicps.office_security.worker")


@dataclass
class OfficeCameraRuntimeConfig:
    camera_id: uuid.UUID
    camera_code: str
    name: str
    office_location: str
    linked_cctv_camera_id: uuid.UUID | None
    normalized_rtsp_url: str
    username: str | None
    password: str | None
    confidence_threshold: float
    frame_interval_seconds: float
    input_width: int
    detection_cooldown_seconds: int
    reconnect_interval_seconds: int


@dataclass
class OfficeWorkerMetrics:
    camera_id: uuid.UUID
    camera_code: str
    worker_status: str = "starting"
    connection_status: str = "connecting"
    frames_read: int = 0
    frames_processed: int = 0
    frames_dropped: int = 0
    events_recorded: int = 0
    reconnect_attempts: int = 0
    active_person_tracks: int = 0
    last_frame_at: datetime | None = None
    last_connected_at: datetime | None = None
    last_detection_at: datetime | None = None
    last_error: str | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


def resolve_camera_rtsp_config(
    db: Session,
    camera: OfficeSecurityCamera,
    settings: Settings,
) -> tuple[str, str | None, str | None]:
    """Decrypt & validate RTSP URL/credentials from standalone camera or linked CctvCamera."""
    if camera.stream_url_encrypted:
        raw_url = decrypt_cctv_secret(camera.stream_url_encrypted, settings) or ""
        username = decrypt_cctv_secret(camera.stream_username_encrypted, settings)
        password = decrypt_cctv_secret(camera.stream_password_encrypted, settings)
    elif camera.linked_cctv_camera_id is not None:
        linked = db.execute(
            select(CctvCamera).where(CctvCamera.id == camera.linked_cctv_camera_id)
        ).scalar_one_or_none()
        if linked is None:
            raise ValueError("Linked Night Watch CCTV camera no longer exists.")
        raw_url = decrypt_cctv_secret(linked.stream_url_encrypted, settings) or ""
        username = decrypt_cctv_secret(linked.stream_username_encrypted, settings)
        password = decrypt_cctv_secret(linked.stream_password_encrypted, settings)
    else:
        raise ValueError("Camera has no RTSP stream URL and is not linked to a CCTV camera.")

    normalized_url, _, embedded_user, embedded_pass = validate_cctv_rtsp_url(
        raw_url,
        allowed_hosts=settings.cctv_allowed_hosts_set,
        allowed_cidrs=settings.cctv_allowed_cidrs_list,
        resolve_dns=True,
    )
    return (
        normalized_url,
        username if username is not None else embedded_user,
        password if password is not None else embedded_pass,
    )


def _default_source_factory(config: OfficeCameraRuntimeConfig, settings: Settings):
    from app.services.cctv_worker import OpenCvRtspFrameSource

    full_url = assemble_authenticated_rtsp_url(
        config.normalized_rtsp_url,
        config.username,
        config.password,
    )
    return OpenCvRtspFrameSource(
        full_url,
        connect_timeout_seconds=float(settings.cctv_rtsp_connect_timeout_seconds),
        read_timeout_seconds=float(settings.cctv_rtsp_read_timeout_seconds),
    )


def _default_pipeline_getter(settings: Settings):
    from app.services.animal_detection import get_animal_detection_pipeline

    return get_animal_detection_pipeline(settings)


def _resize_and_encode_jpeg(frame_bgr: Any, max_width: int, quality: int = 75) -> tuple[Any, bytes | None]:
    import cv2

    h, w = frame_bgr.shape[:2]
    resized = frame_bgr
    if w > max_width >= 120:
        scale = max_width / float(w)
        new_h = max(64, int(round(h * scale)))
        resized = cv2.resize(frame_bgr, (max_width, new_h), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", resized, [int(cv2.IMWRITE_JPEG_QUALITY), int(quality)])
    return resized, (buf.tobytes() if ok else None)


def _encode_clip_mp4(frames_bgr: list[Any], fps: float = 2.0) -> tuple[bytes | None, float | None]:
    """Best-effort MP4 clip encoding from buffered BGR frames; returns (bytes, duration_sec)."""
    if len(frames_bgr) < 2:
        return (None, None)
    try:
        import cv2

        h, w = frames_bgr[0].shape[:2]
        tmp_fd, tmp_path = tempfile.mkstemp(suffix=".mp4")
        os.close(tmp_fd)
        try:
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            writer = cv2.VideoWriter(tmp_path, fourcc, max(1.0, float(fps)), (w, h))
            if not writer.isOpened():
                return (None, None)
            for frm in frames_bgr:
                if frm.shape[:2] != (h, w):
                    frm = cv2.resize(frm, (w, h))
                writer.write(frm)
            writer.release()
            with open(tmp_path, "rb") as fh:
                data = fh.read()
            if not data:
                return (None, None)
            duration = round(len(frames_bgr) / max(1.0, float(fps)), 2)
            return (data, duration)
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    except Exception:
        return (None, None)


def _save_evidence_record(
    db: Session,
    storage: ObjectStorageBackend,
    *,
    event: SecurityEvent,
    camera_id: uuid.UUID,
    evidence_type: str,
    data: bytes,
    content_type: str,
    extension: str,
    retention_days: int,
    duration_seconds: float | None = None,
) -> SecurityEvidence:
    object_key = f"office-security/{camera_id}/{event.id}/{evidence_type}.{extension}"
    storage.put_bytes(object_key, data, content_type=content_type)
    expires_at = datetime.now(timezone.utc) + timedelta(days=max(1, int(retention_days)))
    ev = SecurityEvidence(
        event_id=event.id,
        camera_id=camera_id,
        evidence_type=evidence_type,
        object_key=object_key,
        content_type=content_type,
        size_bytes=len(data),
        duration_seconds=duration_seconds,
        sha256_checksum=hashlib.sha256(data).hexdigest(),
        retention_expires_at=expires_at,
        captured_at=event.event_timestamp,
    )
    db.add(ev)
    return ev


def _load_schedule_config(db: Session) -> OfficeScheduleConfig:
    row = db.execute(
        select(OfficeSecuritySchedule)
        .order_by(desc(OfficeSecuritySchedule.is_default), desc(OfficeSecuritySchedule.updated_at))
        .limit(1)
    ).scalar_one_or_none()
    if row is None:
        return OfficeScheduleConfig(
            name="Default Office Security Schedule",
            opening_time=DEFAULT_OFFICE_OPENING_TIME,
            closing_time=DEFAULT_OFFICE_CLOSING_TIME,
            restricted_start_time=DEFAULT_RESTRICTED_START_TIME,
            restricted_end_time=DEFAULT_RESTRICTED_END_TIME,
            timezone_name=DEFAULT_OFFICE_TIMEZONE,
            working_days=DEFAULT_WORKING_DAYS,
            enabled=True,
        )
    return OfficeScheduleConfig(
        schedule_id=str(row.id),
        name=row.name,
        opening_time=row.opening_time,
        closing_time=row.closing_time,
        restricted_start_time=row.restricted_start_time,
        restricted_end_time=row.restricted_end_time,
        timezone_name=row.timezone_name,
        working_days=tuple(int(d) for d in (row.working_days_json or [])),
        holidays=tuple(str(h) for h in (row.holidays_json or [])),
        temporary_exceptions=tuple(
            dict(x) for x in (row.temporary_exceptions_json or []) if isinstance(x, dict)
        ),
        manual_override_mode=row.manual_override_mode,
        manual_override_until_iso=(
            row.manual_override_until.isoformat() if row.manual_override_until else None
        ),
        enabled=bool(row.enabled),
    )


def _get_retention_days(db: Session) -> int:
    s = db.execute(
        select(OfficeSecuritySetting).where(OfficeSecuritySetting.settings_key == "default")
    ).scalar_one_or_none()
    return int(s.retention_days) if s else 30


class OfficeSecurityCameraWorker:
    """Isolated two-thread RTSP worker dedicated to Office Security analysis."""

    def __init__(
        self,
        *,
        config: OfficeCameraRuntimeConfig,
        settings: Settings,
        session_factory: sessionmaker[Session],
        storage: ObjectStorageBackend,
        pipeline_getter: Callable[[Settings], Any] = _default_pipeline_getter,
        source_factory: Callable[[OfficeCameraRuntimeConfig, Settings], Any] = _default_source_factory,
    ) -> None:
        self.config = config
        self.settings = settings
        self.session_factory = session_factory
        self.storage = storage
        self.pipeline_getter = pipeline_getter
        self.source_factory = source_factory

        self._stop_event = threading.Event()
        self._frame_queue: queue.Queue[tuple[Any, float]] = queue.Queue(maxsize=2)
        self._clip_buffer: deque[Any] = deque(maxlen=16)

        self._preview_lock = threading.Lock()
        self._latest_preview_jpeg: bytes | None = None
        self._latest_preview_at: datetime | None = None

        self._metrics_lock = threading.Lock()
        self._metrics = OfficeWorkerMetrics(
            camera_id=config.camera_id,
            camera_code=config.camera_code,
        )

        self._zone_tracker = ZonePresenceTracker(exit_grace_seconds=5.0)
        self._object_states: dict[str, ObjectMonitorState] = {}
        self._last_event_at: dict[str, datetime] = {}
        self._was_connected_before = False
        self._disconnect_event_emitted = False

        self._reader_thread: threading.Thread | None = None
        self._infer_thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop_event.clear()
        self._reader_thread = threading.Thread(
            target=self._reader_loop,
            name=f"offsec-reader-{self.config.camera_code}",
            daemon=True,
        )
        self._infer_thread = threading.Thread(
            target=self._inference_loop,
            name=f"offsec-infer-{self.config.camera_code}",
            daemon=True,
        )
        self._reader_thread.start()
        self._infer_thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        if self._reader_thread is not None:
            self._reader_thread.join(timeout=timeout)
        if self._infer_thread is not None:
            self._infer_thread.join(timeout=timeout)
        self._update_camera_db_state(connection_status="offline", worker_status="stopped")

    def is_alive(self) -> bool:
        return bool(
            (self._reader_thread and self._reader_thread.is_alive())
            or (self._infer_thread and self._infer_thread.is_alive())
        )

    def get_metrics(self) -> OfficeWorkerMetrics:
        with self._metrics_lock:
            return OfficeWorkerMetrics(**self._metrics.__dict__)

    def get_latest_preview(self) -> tuple[bytes | None, datetime | None]:
        with self._preview_lock:
            return (self._latest_preview_jpeg, self._latest_preview_at)

    def _update_camera_db_state(
        self,
        *,
        connection_status: str | None = None,
        worker_status: str | None = None,
        last_error: str | None = None,
        clear_error: bool = False,
        connected_now: bool = False,
        detection_now: bool = False,
        preview_key: str | None = None,
    ) -> None:
        try:
            with self.session_factory() as db:
                cam = db.execute(
                    select(OfficeSecurityCamera).where(OfficeSecurityCamera.id == self.config.camera_id)
                ).scalar_one_or_none()
                if cam is None:
                    return
                now = datetime.now(timezone.utc)
                if connection_status is not None:
                    cam.connection_status = connection_status
                if worker_status is not None:
                    cam.worker_status = worker_status
                if connected_now:
                    cam.last_connected_at = now
                if detection_now:
                    cam.last_detection_at = now
                if preview_key is not None:
                    cam.latest_preview_object_key = preview_key
                cam.last_heartbeat_at = now
                if clear_error:
                    cam.last_error = None
                elif last_error is not None:
                    cam.last_error = redact_sensitive_text(last_error)[:500]
                db.commit()
        except Exception as exc:
            logger.warning("Failed to update camera state for %s: %s", self.config.camera_code, exc)

    def _record_event(
        self,
        *,
        event_type: str,
        severity: str,
        summary: str,
        confidence: float | None = None,
        zone_id: uuid.UUID | None = None,
        object_config_id: uuid.UUID | None = None,
        track_id: int | None = None,
        entry_time: datetime | None = None,
        duration_seconds: float | None = None,
        metadata: dict[str, Any] | None = None,
        snapshot_jpeg: bytes | None = None,
        include_clip: bool = False,
        dedup_bucket_seconds: int = 120,
        respect_cooldown: bool = True,
    ) -> SecurityEvent | None:
        now = datetime.now(timezone.utc)
        cooldown_key = f"{event_type}:{zone_id or 'global'}:{track_id if track_id is not None else 'none'}"
        if respect_cooldown and should_suppress_by_cooldown(
            last_event_at=self._last_event_at.get(cooldown_key),
            now_utc=now,
            cooldown_seconds=self.config.detection_cooldown_seconds,
        ):
            return None

        dedup_key = compute_office_event_dedup_key(
            camera_id=str(self.config.camera_id),
            event_type=event_type,
            zone_id=str(zone_id) if zone_id else None,
            track_id=track_id,
            bucket_seconds=dedup_bucket_seconds,
            event_timestamp=now,
        )

        with self.session_factory() as db:
            existing = db.execute(
                select(SecurityEvent).where(SecurityEvent.dedup_key == dedup_key)
            ).scalar_one_or_none()
            if existing is not None:
                return None

            cam = db.execute(
                select(OfficeSecurityCamera).where(OfficeSecurityCamera.id == self.config.camera_id)
            ).scalar_one_or_none()
            retention_days = _get_retention_days(db)

            event = SecurityEvent(
                camera_id=self.config.camera_id,
                zone_id=zone_id,
                object_config_id=object_config_id,
                event_type=event_type,
                severity=severity,
                confidence=confidence,
                event_timestamp=now,
                track_id=track_id,
                entry_time=entry_time,
                duration_seconds=duration_seconds,
                summary=summary[:320],
                metadata_json=metadata or {},
                dedup_key=dedup_key,
                status="open",
            )
            db.add(event)
            try:
                db.flush()
            except IntegrityError:
                db.rollback()
                return None

            if snapshot_jpeg:
                try:
                    ev_snap = _save_evidence_record(
                        db,
                        self.storage,
                        event=event,
                        camera_id=self.config.camera_id,
                        evidence_type="snapshot",
                        data=snapshot_jpeg,
                        content_type="image/jpeg",
                        extension="jpg",
                        retention_days=retention_days,
                    )
                    event.snapshot_object_key = ev_snap.object_key
                except Exception as exc:
                    logger.warning("Snapshot save failed for %s: %s", self.config.camera_code, exc)

            if include_clip and len(self._clip_buffer) >= 2:
                clip_bytes, clip_dur = _encode_clip_mp4(list(self._clip_buffer), fps=2.0)
                if clip_bytes:
                    try:
                        ev_clip = _save_evidence_record(
                            db,
                            self.storage,
                            event=event,
                            camera_id=self.config.camera_id,
                            evidence_type="video_clip",
                            data=clip_bytes,
                            content_type="video/mp4",
                            extension="mp4",
                            retention_days=retention_days,
                            duration_seconds=clip_dur,
                        )
                        event.video_clip_object_key = ev_clip.object_key
                    except Exception as exc:
                        logger.warning("Clip save failed for %s: %s", self.config.camera_code, exc)

            if cam is not None and event_type not in {EVENT_CAMERA_DISCONNECTED, EVENT_CAMERA_RESTORED}:
                cam.last_detection_at = now

            try:
                dispatch_security_event_alerts(db, event=event, camera=cam, settings=self.settings)
            except Exception as exc:
                logger.warning("Alert dispatch failed for event %s: %s", event.id, redact_sensitive_text(str(exc)))

            db.commit()
            db.refresh(event)

        self._last_event_at[cooldown_key] = now
        with self._metrics_lock:
            self._metrics.events_recorded += 1
            if event_type not in {EVENT_CAMERA_DISCONNECTED, EVENT_CAMERA_RESTORED}:
                self._metrics.last_detection_at = now
        return event

    def _reader_loop(self) -> None:
        backoff = max(2, int(self.config.reconnect_interval_seconds))
        source = None
        try:
            while not self._stop_event.is_set():
                try:
                    source = self.source_factory(self.config, self.settings)
                    if not source.open():
                        raise ConnectionError("Unable to open RTSP stream.")

                    with self._metrics_lock:
                        self._metrics.connection_status = "online"
                        self._metrics.worker_status = "running"
                        self._metrics.last_connected_at = datetime.now(timezone.utc)
                        self._metrics.last_error = None
                    self._update_camera_db_state(
                        connection_status="online",
                        worker_status="running",
                        connected_now=True,
                        clear_error=True,
                    )

                    if self._was_connected_before and self._disconnect_event_emitted:
                        self._record_event(
                            event_type=EVENT_CAMERA_RESTORED,
                            severity="Low",
                            summary=f"Camera '{self.config.name}' stream restored.",
                            respect_cooldown=False,
                            dedup_bucket_seconds=30,
                        )
                    self._was_connected_before = True
                    self._disconnect_event_emitted = False
                    backoff = max(2, int(self.config.reconnect_interval_seconds))

                    while not self._stop_event.is_set():
                        ok, frame = source.read()
                        if not ok or frame is None:
                            raise ConnectionError("RTSP frame read failed or stream ended.")
                        with self._metrics_lock:
                            self._metrics.frames_read += 1
                            self._metrics.last_frame_at = datetime.now(timezone.utc)
                        mono = time.monotonic()
                        if self._frame_queue.full():
                            try:
                                self._frame_queue.get_nowait()
                                with self._metrics_lock:
                                    self._metrics.frames_dropped += 1
                            except queue.Empty:
                                pass
                        try:
                            self._frame_queue.put_nowait((frame, mono))
                        except queue.Full:
                            pass
                except Exception as exc:
                    err_msg = redact_sensitive_text(str(exc)) or type(exc).__name__
                    with self._metrics_lock:
                        self._metrics.connection_status = "reconnecting"
                        self._metrics.worker_status = "reconnecting"
                        self._metrics.reconnect_attempts += 1
                        self._metrics.last_error = err_msg
                    self._update_camera_db_state(
                        connection_status="reconnecting",
                        worker_status="reconnecting",
                        last_error=err_msg,
                    )
                    if not self._disconnect_event_emitted:
                        self._disconnect_event_emitted = True
                        self._record_event(
                            event_type=EVENT_CAMERA_DISCONNECTED,
                            severity="High",
                            summary=f"Camera '{self.config.name}' disconnected ({err_msg[:120]}).",
                            respect_cooldown=False,
                            dedup_bucket_seconds=60,
                        )
                    if self._stop_event.wait(timeout=backoff):
                        break
                    backoff = min(60, backoff * 2)
                finally:
                    if source is not None:
                        try:
                            source.release()
                        except Exception:
                            pass
                        source = None
        finally:
            if source is not None:
                try:
                    source.release()
                except Exception:
                    pass

    def _inference_loop(self) -> None:
        from app.services.video_tracker import ByteTrackWildlifeTracker
        import cv2
        from PIL import Image

        tracker = ByteTrackWildlifeTracker(
            high_conf_threshold=max(0.2, self.config.confidence_threshold),
            low_conf_threshold=0.1,
            max_lost_seconds=4.0,
        )
        start_mono = time.monotonic()
        last_infer_mono = 0.0
        frame_seq = 0

        while not self._stop_event.is_set():
            try:
                frame_bgr, captured_mono = self._frame_queue.get(timeout=0.5)
            except queue.Empty:
                continue

            now_mono = time.monotonic()
            if last_infer_mono > 0 and (now_mono - last_infer_mono) < self.config.frame_interval_seconds:
                continue
            last_infer_mono = now_mono
            frame_seq += 1

            try:
                resized, preview_jpeg = _resize_and_encode_jpeg(
                    frame_bgr,
                    self.config.input_width,
                    quality=self.settings.cctv_preview_jpeg_quality,
                )
                if preview_jpeg:
                    with self._preview_lock:
                        self._latest_preview_jpeg = preview_jpeg
                        self._latest_preview_at = datetime.now(timezone.utc)
                self._clip_buffer.append(resized.copy())

                with self.session_factory() as db:
                    schedule_cfg = _load_schedule_config(db)
                    zones = list(
                        db.execute(
                            select(SecurityZone).where(
                                SecurityZone.camera_id == self.config.camera_id,
                                SecurityZone.enabled.is_(True),
                            )
                        )
                        .scalars()
                        .all()
                    )
                    obj_configs = list(
                        db.execute(
                            select(ObjectMonitoringConfiguration).where(
                                ObjectMonitoringConfiguration.camera_id == self.config.camera_id,
                                ObjectMonitoringConfiguration.enabled.is_(True),
                            )
                        )
                        .scalars()
                        .all()
                    )

                now_utc = datetime.now(timezone.utc)
                sched_eval = evaluate_office_schedule(schedule_cfg, now_utc)

                pil_rgb = Image.fromarray(cv2.cvtColor(resized, cv2.COLOR_BGR2RGB))
                pipeline = self.pipeline_getter(self.settings)
                outcome = pipeline.analyze_image(
                    pil_rgb,
                    image_key=f"offsec_{self.config.camera_code}_{frame_seq}.jpg",
                    country_code=None,
                )

                # Filter strictly HUMAN detections (never wildlife!)
                human_dets = [
                    det
                    for det in (outcome.get("detections") or [])
                    if str(det.get("category") or "").lower() in {"human", "person"}
                    and float(det.get("detector_confidence") or 0.0) >= self.config.confidence_threshold
                ]
                elapsed_sec = max(0.0, captured_mono - start_mono)
                tracked_people = tracker.update(
                    frame_index=frame_seq,
                    timestamp_seconds=elapsed_sec,
                    detections=human_dets,
                )
                if len(tracker.finished_tracks) > 256:
                    tracker.finished_tracks.clear()

                with self._metrics_lock:
                    self._metrics.frames_processed += 1
                    self._metrics.active_person_tracks = len(tracker.active_tracks)

                person_bboxes: list[dict[str, Any]] = []
                for person in tracked_people:
                    bbox = person.bbox if isinstance(getattr(person, "bbox", None), dict) else {}
                    if bbox:
                        person_bboxes.append(bbox)

                    if sched_eval.monitoring_active:
                        self._record_event(
                            event_type=EVENT_UNAUTHORIZED_PERSON,
                            severity="High" if sched_eval.is_restricted_hours else "Medium",
                            summary=(
                                f"Human detected on {self.config.name} during {sched_eval.effective_mode.replace('_', ' ')}."
                            ),
                            confidence=float(person.detector_confidence or 0.0),
                            track_id=int(person.track_id),
                            metadata={
                                "schedule_mode": sched_eval.effective_mode,
                                "bbox": bbox,
                            },
                            snapshot_jpeg=preview_jpeg,
                            include_clip=True,
                        )

                # Evaluate restricted zones & loitering
                zone_map: dict[uuid.UUID, SecurityZone] = {}
                for zone in zones:
                    zone_map[zone.id] = zone
                    if zone.restricted_hours_only and not sched_eval.monitoring_active:
                        continue
                    try:
                        poly = normalize_zone_polygon(zone.polygon_json)
                    except ValueError:
                        continue
                    tracks_in_zone: set[int] = set()
                    for person in tracked_people:
                        bbox = person.bbox if isinstance(getattr(person, "bbox", None), dict) else {}
                        if not bbox:
                            continue
                        ax, ay = bbox_anchor_point(bbox, mode="bottom_center")
                        if point_in_normalized_polygon(ax, ay, poly):
                            tracks_in_zone.add(int(person.track_id))

                    transitions = self._zone_tracker.observe(
                        camera_id=str(self.config.camera_id),
                        zone_id=str(zone.id),
                        active_track_ids=tracks_in_zone,
                        now_utc=now_utc,
                        loitering_threshold_seconds=float(zone.loitering_threshold_seconds),
                        detect_entry=bool(zone.detect_entry),
                        detect_exit=bool(zone.detect_exit),
                    )
                    for tr in transitions:
                        if tr.transition == "entry":
                            self._record_event(
                                event_type=EVENT_RESTRICTED_ZONE_ENTRY,
                                severity=zone.severity,
                                summary=f"Person entered restricted zone '{zone.name}' on {self.config.name}.",
                                zone_id=zone.id,
                                track_id=tr.track_id,
                                entry_time=tr.entered_at,
                                metadata={"zone_type": zone.zone_type, "zone_name": zone.name},
                                snapshot_jpeg=preview_jpeg,
                                include_clip=True,
                                respect_cooldown=False,
                                dedup_bucket_seconds=60,
                            )
                        elif tr.transition == "loitering":
                            self._record_event(
                                event_type=EVENT_LOITERING_DETECTED,
                                severity="Critical" if zone.severity in {"High", "Critical"} else "High",
                                summary=(
                                    f"Loitering ({int(tr.dwell_seconds)}s) in '{zone.name}' on {self.config.name}."
                                ),
                                zone_id=zone.id,
                                track_id=tr.track_id,
                                entry_time=tr.entered_at,
                                duration_seconds=tr.dwell_seconds,
                                metadata={"zone_type": zone.zone_type, "zone_name": zone.name},
                                snapshot_jpeg=preview_jpeg,
                                include_clip=True,
                                respect_cooldown=False,
                                dedup_bucket_seconds=300,
                            )

                # Evaluate workstation object monitoring (occlusion & visibility aware)
                if preview_jpeg and obj_configs:
                    self._evaluate_object_configs(
                        obj_configs=obj_configs,
                        zone_map=zone_map,
                        preview_jpeg=preview_jpeg,
                        person_bboxes=person_bboxes,
                        now_utc=now_utc,
                    )
            except Exception as exc:
                logger.warning(
                    "Office Security inference error on %s: %s",
                    self.config.camera_code,
                    redact_sensitive_text(str(exc)),
                )

    def _evaluate_object_configs(
        self,
        *,
        obj_configs: list[ObjectMonitoringConfiguration],
        zone_map: dict[uuid.UUID, SecurityZone],
        preview_jpeg: bytes,
        person_bboxes: list[dict[str, Any]],
        now_utc: datetime,
    ) -> None:
        for cfg in obj_configs:
            if not cfg.baseline_metadata_json or not cfg.baseline_metadata_json.get("grid"):
                continue
            zone = zone_map.get(cfg.zone_id)
            poly = zone.polygon_json if zone else None
            zone_bbox = polygon_bounding_bbox(normalize_zone_polygon(poly)) if poly and len(poly) >= 3 else None
            occluded = False
            if zone_bbox:
                occluded = any(bbox_iou(zone_bbox, pb) > 0.05 for pb in person_bboxes)

            crop_jpeg = crop_jpeg_to_polygon_bbox(preview_jpeg, poly)
            detector = get_object_detector(cfg.detector_backend)
            sample = detector.analyze_zone_crop(
                crop_jpeg,
                baseline_features=cfg.baseline_metadata_json,
                object_type=cfg.object_type,
            )

            key = str(cfg.id)
            state = self._object_states.get(key)
            if state is None:
                state = ObjectMonitorState(
                    config_id=key,
                    status=cfg.current_status or "uninitialized",
                    expected_count=int(cfg.expected_count),
                )
                self._object_states[key] = state

            result = evaluate_object_monitoring_state(
                state,
                ObjectObservationInput(
                    observed_at=now_utc,
                    detected_count=sample.detected_count,
                    similarity_to_baseline=sample.similarity_to_baseline,
                    frame_brightness=sample.frame_brightness,
                    frame_blur_score=sample.frame_blur_score,
                    person_overlaps_zone=occluded,
                    min_brightness=float(cfg.min_brightness),
                    min_blur_score=float(cfg.min_blur_score),
                    baseline_present_threshold=float(cfg.baseline_present_threshold),
                    confirmation_frames=int(cfg.confirmation_frames),
                    confirmation_seconds=float(cfg.confirmation_seconds),
                ),
            )

            with self.session_factory() as db:
                db_cfg = db.execute(
                    select(ObjectMonitoringConfiguration).where(
                        ObjectMonitoringConfiguration.id == cfg.id
                    )
                ).scalar_one_or_none()
                if db_cfg is not None:
                    db_cfg.current_status = result.new_status
                    db_cfg.last_observed_count = state.last_observed_count
                    db_cfg.last_evaluated_at = now_utc
                    db_cfg.last_transition_reason = result.reason
                    db.commit()

            if result.emit_possible_removal:
                self._record_event(
                    event_type=EVENT_POSSIBLE_LAPTOP_REMOVAL,
                    severity="High" if not sample.class_verified else "Critical",
                    confidence=result.confidence,
                    summary=(
                        f"Possible {cfg.object_type} removal in '{cfg.label}' "
                        f"({'verified detector' if sample.class_verified else 'heuristic baseline change'})."
                    ),
                    zone_id=cfg.zone_id,
                    object_config_id=cfg.id,
                    metadata={
                        "backend": sample.backend,
                        "class_verified": sample.class_verified,
                        "similarity": sample.similarity_to_baseline,
                        "reason": result.reason,
                    },
                    snapshot_jpeg=preview_jpeg,
                    include_clip=True,
                    respect_cooldown=False,
                    dedup_bucket_seconds=300,
                )


class OfficeSecurityWorkerManager:
    """Thread-safe registry for isolated Office Security RTSP workers."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] = SessionLocal,
        storage_getter: Callable[[Settings], ObjectStorageBackend] = get_storage_backend,
        pipeline_getter: Callable[[Settings], Any] = _default_pipeline_getter,
        source_factory: Callable[[OfficeCameraRuntimeConfig, Settings], Any] = _default_source_factory,
    ) -> None:
        self._lock = threading.Lock()
        self._workers: dict[uuid.UUID, OfficeSecurityCameraWorker] = {}
        self._session_factory = session_factory
        self._storage_getter = storage_getter
        self._pipeline_getter = pipeline_getter
        self._source_factory = source_factory

    def is_running(self, camera_id: uuid.UUID) -> bool:
        with self._lock:
            w = self._workers.get(camera_id)
            return bool(w is not None and w.is_alive())

    def has_duplicate_stream_worker(self, linked_cctv_camera_id: uuid.UUID | None) -> bool:
        """Check whether the existing wildlife CCTV worker is already decoding the same stream."""
        if linked_cctv_camera_id is None:
            return False
        try:
            from app.services.cctv_worker import get_cctv_worker_manager

            return bool(get_cctv_worker_manager().is_running(linked_cctv_camera_id))
        except Exception:
            return False

    def start_camera(self, db: Session, camera: OfficeSecurityCamera, settings: Settings) -> OfficeWorkerMetrics:
        if not camera.enabled:
            raise ValueError("Cannot start monitoring on a disabled camera. Enable it first.")
        with self._lock:
            existing = self._workers.get(camera.id)
            if existing is not None and existing.is_alive():
                return existing.get_metrics()
            active = sum(1 for w in self._workers.values() if w.is_alive())
            if active >= settings.cctv_max_active_cameras:
                raise RuntimeError(
                    f"Maximum active camera worker limit ({settings.cctv_max_active_cameras}) reached."
                )
            norm_url, username, password = resolve_camera_rtsp_config(db, camera, settings)
            cfg = OfficeCameraRuntimeConfig(
                camera_id=camera.id,
                camera_code=camera.camera_code,
                name=camera.name,
                office_location=camera.office_location,
                linked_cctv_camera_id=camera.linked_cctv_camera_id,
                normalized_rtsp_url=norm_url,
                username=username,
                password=password,
                confidence_threshold=float(camera.confidence_threshold),
                frame_interval_seconds=float(camera.frame_interval_seconds),
                input_width=int(camera.input_width),
                detection_cooldown_seconds=int(camera.detection_cooldown_seconds),
                reconnect_interval_seconds=int(camera.reconnect_interval_seconds),
            )
            worker = OfficeSecurityCameraWorker(
                config=cfg,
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
        for w in workers:
            try:
                w.stop(timeout=timeout)
            except Exception as exc:
                logger.warning("Error stopping Office Security worker %s: %s", w.config.camera_code, exc)
        return len(workers)

    def get_preview_jpeg(self, camera_id: uuid.UUID) -> tuple[bytes | None, datetime | None]:
        with self._lock:
            w = self._workers.get(camera_id)
        return w.get_latest_preview() if w is not None else (None, None)

    def get_metrics(self, camera_id: uuid.UUID) -> OfficeWorkerMetrics | None:
        with self._lock:
            w = self._workers.get(camera_id)
        return w.get_metrics() if w is not None else None

    def health_snapshot(self, settings: Settings) -> dict[str, Any]:
        with self._lock:
            items = list(self._workers.values())
        workers = []
        active = 0
        for w in items:
            m = w.get_metrics()
            alive = w.is_alive()
            if alive:
                active += 1
            workers.append(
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
                    "active_person_tracks": m.active_person_tracks,
                    "last_frame_at": m.last_frame_at.isoformat() if m.last_frame_at else None,
                    "last_detection_at": m.last_detection_at.isoformat() if m.last_detection_at else None,
                    "last_error": m.last_error,
                }
            )
        return {
            "active_workers": active,
            "max_active_cameras": settings.cctv_max_active_cameras,
            "workers": workers,
        }


_default_office_manager = OfficeSecurityWorkerManager()


def get_office_security_worker_manager() -> OfficeSecurityWorkerManager:
    return _default_office_manager
