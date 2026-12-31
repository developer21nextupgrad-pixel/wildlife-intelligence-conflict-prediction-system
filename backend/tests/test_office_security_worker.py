"""Pytest integration tests for the isolated Office Security RTSP worker.

Executes locally when pytest, sqlalchemy, numpy, cv2, and Pillow are installed.
Uses fake frame sources and fake human-detection pipelines (no live camera needed).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest

pytest.importorskip("sqlalchemy")
pytest.importorskip("fastapi")

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  # register all ORM tables (incl. FK targets) on Base.metadata
from app.core.config import Settings
from app.core.database import Base
from app.models.office_security import (
    ObjectMonitoringConfiguration,
    OfficeSecurityCamera,
    OfficeSecuritySchedule,
    OfficeSecuritySetting,
    SecurityAlert,
    SecurityEvent,
    SecurityZone,
)
from app.services.office_security_core import (
    EVENT_CAMERA_DISCONNECTED,
    EVENT_CAMERA_RESTORED,
    EVENT_LOITERING_DETECTED,
    EVENT_RESTRICTED_ZONE_ENTRY,
    EVENT_UNAUTHORIZED_PERSON,
)
from app.services.office_security_worker import (
    OfficeCameraRuntimeConfig,
    OfficeSecurityCameraWorker,
    OfficeSecurityWorkerManager,
)


class _InMemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self.blobs[key] = data
        return key

    def get_bytes(self, key: str) -> bytes:
        return self.blobs[key]

    def delete(self, key: str) -> None:
        self.blobs.pop(key, None)


def _make_session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _seed_camera_and_schedule(session_factory):
    with session_factory() as db:
        cam = OfficeSecurityCamera(
            camera_code="OFF-TST-01",
            name="Test Office Cam",
            office_location="HQ Floor 1",
            stream_protocol="rtsp",
            masked_stream_hint="rtsp://[protected-camera]:554/stream",
            enabled=True,
            confidence_threshold=0.4,
            frame_interval_seconds=0.25,
            detection_cooldown_seconds=60,
            reconnect_interval_seconds=2,
        )
        db.add(cam)
        sched = OfficeSecuritySchedule(
            name="Always Armed Test",
            opening_time="10:00",
            closing_time="22:00",
            restricted_start_time="22:00",
            restricted_end_time="06:00",
            timezone_name="Asia/Kolkata",
            working_days_json=[0, 1, 2, 3, 4, 5],
            manual_override_mode="armed",
            enabled=True,
            is_default=True,
        )
        db.add(sched)
        db.add(OfficeSecuritySetting(settings_key="default", enabled_channels_json=["in_app"]))
        db.flush()
        zone = SecurityZone(
            camera_id=cam.id,
            name="Server Room",
            zone_type="server_room",
            polygon_json=[[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
            severity="Critical",
            loitering_threshold_seconds=5,
            detect_entry=True,
            detect_exit=True,
            restricted_hours_only=True,
            enabled=True,
        )
        db.add(zone)
        db.commit()
        return cam.id, zone.id


def test_worker_record_event_dedup_cooldown_and_in_app_alert():
    sf = _make_session_factory()
    cam_id, zone_id = _seed_camera_and_schedule(sf)
    storage = _InMemoryStorage()
    settings = Settings()

    worker = OfficeSecurityCameraWorker(
        config=OfficeCameraRuntimeConfig(
            camera_id=cam_id,
            camera_code="OFF-TST-01",
            name="Test Office Cam",
            office_location="HQ Floor 1",
            linked_cctv_camera_id=None,
            normalized_rtsp_url="rtsp://camera.example.com:554/stream",
            username=None,
            password=None,
            confidence_threshold=0.4,
            frame_interval_seconds=0.5,
            input_width=640,
            detection_cooldown_seconds=120,
            reconnect_interval_seconds=2,
        ),
        settings=settings,
        session_factory=sf,
        storage=storage,
    )

    ev1 = worker._record_event(
        event_type=EVENT_UNAUTHORIZED_PERSON,
        severity="High",
        summary="Human detected after hours.",
        confidence=0.88,
        track_id=7,
        snapshot_jpeg=b"\xff\xd8\xff\xe0fakejpeg",
    )
    assert ev1 is not None

    # Immediate duplicate must be suppressed by cooldown
    ev2 = worker._record_event(
        event_type=EVENT_UNAUTHORIZED_PERSON,
        severity="High",
        summary="Human detected after hours.",
        confidence=0.88,
        track_id=7,
    )
    assert ev2 is None

    # Zone entry & loitering events bypass unauthorized cooldown
    ev_entry = worker._record_event(
        event_type=EVENT_RESTRICTED_ZONE_ENTRY,
        severity="Critical",
        summary="Entered Server Room",
        zone_id=zone_id,
        track_id=7,
        respect_cooldown=False,
        dedup_bucket_seconds=60,
    )
    ev_loiter = worker._record_event(
        event_type=EVENT_LOITERING_DETECTED,
        severity="Critical",
        summary="Loitering in Server Room",
        zone_id=zone_id,
        track_id=7,
        duration_seconds=12.0,
        respect_cooldown=False,
        dedup_bucket_seconds=300,
    )
    assert ev_entry is not None
    assert ev_loiter is not None

    # Disconnect & restore events
    ev_disc = worker._record_event(
        event_type=EVENT_CAMERA_DISCONNECTED,
        severity="High",
        summary="Stream dropped",
        respect_cooldown=False,
    )
    ev_rest = worker._record_event(
        event_type=EVENT_CAMERA_RESTORED,
        severity="Low",
        summary="Stream restored",
        respect_cooldown=False,
    )
    assert ev_disc is not None
    assert ev_rest is not None

    with sf() as db:
        events = list(db.execute(select(SecurityEvent)).scalars().all())
        alerts = list(db.execute(select(SecurityAlert)).scalars().all())
        assert len(events) == 5
        assert len(alerts) == 5
        assert all(a.channel == "in_app" and a.delivery_status == "delivered" for a in alerts)
        assert len(storage.blobs) == 1


def test_duplicate_stream_warning_helper():
    mgr = OfficeSecurityWorkerManager(session_factory=_make_session_factory())
    assert mgr.has_duplicate_stream_worker(None) is False
    # Random UUID is not running in Night Watch
    assert mgr.has_duplicate_stream_worker(uuid.uuid4()) is False


def test_object_config_without_baseline_does_not_emit_false_alarm():
    sf = _make_session_factory()
    cam_id, zone_id = _seed_camera_and_schedule(sf)
    with sf() as db:
        cfg = ObjectMonitoringConfiguration(
            camera_id=cam_id,
            zone_id=zone_id,
            label="Desk Laptops",
            object_type="laptop",
            expected_count=2,
            detector_backend="baseline_diff_heuristic",
            baseline_metadata_json={},
        )
        db.add(cfg)
        db.commit()
        db.refresh(cfg)

    worker = OfficeSecurityCameraWorker(
        config=OfficeCameraRuntimeConfig(
            camera_id=cam_id,
            camera_code="OFF-TST-01",
            name="Test Office Cam",
            office_location="HQ Floor 1",
            linked_cctv_camera_id=None,
            normalized_rtsp_url="rtsp://camera.example.com:554/stream",
            username=None,
            password=None,
            confidence_threshold=0.4,
            frame_interval_seconds=0.5,
            input_width=640,
            detection_cooldown_seconds=60,
            reconnect_interval_seconds=2,
        ),
        settings=Settings(),
        session_factory=sf,
        storage=_InMemoryStorage(),
    )
    worker._evaluate_object_configs(
        obj_configs=[cfg],
        zone_map={},
        preview_jpeg=b"\xff\xd8\xff\xe0fakejpeg",
        person_bboxes=[],
        now_utc=datetime.now(timezone.utc) + timedelta(seconds=1),
    )
    with sf() as db:
        assert list(db.execute(select(SecurityEvent)).scalars().all()) == []


def test_worker_manager_health_and_shutdown_safety():
    storage = _InMemoryStorage()
    mgr = OfficeSecurityWorkerManager(
        session_factory=_make_session_factory(),
        storage_getter=lambda: storage,
    )
    snap = mgr.health_snapshot(Settings())
    assert snap["active_workers"] == 0
    assert snap["workers"] == []
    assert mgr.get_preview_jpeg(uuid.uuid4()) == (None, None)
    assert mgr.is_running(uuid.uuid4()) is False
    # Calling stop_all on an idle manager must be a safe no-op
    assert mgr.stop_all() == 0

