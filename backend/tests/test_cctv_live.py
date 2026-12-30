"""Comprehensive backend tests for Phase 2 Real-Time Live CCTV Wildlife Detection.

Covers:
- Camera CRUD (create, list, get, update, enable/disable, delete)
- Credential encryption at rest (Fernet) and zero exposure of raw RTSP URLs/usernames/passwords in API responses
- SSRF & camera network validation (blocks http/file/loopback/metadata/unapproved private IPs; supports CCTV_ALLOWED_CIDRS)
- RTSP connection test endpoint
- Start/stop monitoring, duplicate worker prevention, max active cameras cap, resource cleanup
- Multiple simultaneous cameras + fault isolation (Camera A fails & auto-reconnects while Camera B keeps running)
- Real-time detection, ByteTrack tracking, duplicate event suppression (track ID + cooldown)
- Secure authenticated preview JPEG & event snapshot retrieval
- WICPS integration (Sighting created with camera coords, AlertRule evaluated, zero auto-created Incidents)
- Authentication (401) & RBAC authorization (403 operator on admin CRUD, 200 operator on viewing/start/stop)
- Backward-compatible Alembic migration 0009 upgrade & downgrade on SQLite preserving Photo & Video tables
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
import threading
import time
from typing import Any
import uuid

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import numpy as np
import pytest
from sqlalchemy import create_engine, event, inspect, select
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.main import create_application
from app.models import Alert, AlertRule, CctvCamera, CctvDetectionEvent, Incident, Sighting, Village
from app.services.cctv_security import (
    decrypt_cctv_secret,
    encrypt_cctv_secret,
    validate_cctv_rtsp_url,
)
from app.services.cctv_worker import (
    CctvCameraRuntimeConfig,
    CctvWorkerMetrics,
    CctvWorkerManager,
    get_cctv_worker_manager,
)
from app.services.storage import FilesystemObjectStorage, get_storage_backend
from tests.conftest import auth_headers, make_test_settings


def test_standalone_worker_camera_start_accepts_settings_in_storage_getter(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from app.services import cctv_worker, storage

    settings = make_test_settings(
        storage_backend="filesystem",
        local_storage_dir=str(tmp_path / "storage"),
        cctv_max_active_cameras=1,
    )
    expected_storage = FilesystemObjectStorage(settings.local_storage_dir)
    storage_build_calls: list[Settings] = []

    def build_storage(passed_settings: Settings) -> FilesystemObjectStorage:
        storage_build_calls.append(passed_settings)
        return expected_storage

    class FakeWorker:
        def __init__(self, **kwargs: Any) -> None:
            self.config = kwargs["config"]
            self.storage = kwargs["storage"]
            self.alive = False

        def start(self) -> None:
            self.alive = True

        def is_alive(self) -> bool:
            return self.alive

        def get_metrics(self) -> CctvWorkerMetrics:
            return CctvWorkerMetrics(
                camera_id=self.config.camera_id,
                camera_code=self.config.camera_code,
            )

    camera_id = uuid.uuid4()
    runtime_config = CctvCameraRuntimeConfig(
        camera_id=camera_id,
        camera_code="TEST-RTSP-01",
        name="Test camera",
        normalized_rtsp_url="rtsp://mediamtx:8554/TEST-RTSP-01",
        username=None,
        password=None,
        confidence_threshold=0.5,
        frame_interval_seconds=1.0,
        input_width=640,
        detection_cooldown_seconds=30,
        reconnect_interval_seconds=5,
        country_code=None,
    )
    monkeypatch.setattr(storage, "build_storage_backend", build_storage)
    monkeypatch.setattr(
        cctv_worker,
        "build_runtime_config_from_model",
        lambda _camera, _settings: runtime_config,
    )
    monkeypatch.setattr(cctv_worker, "CctvCameraWorker", FakeWorker)

    manager = CctvWorkerManager()
    metrics = manager.start_camera(
        SimpleNamespace(id=camera_id, enabled=True),
        settings,
    )

    assert metrics.camera_code == "TEST-RTSP-01"
    assert storage_build_calls == [settings]
    assert manager._workers[camera_id].storage is expected_storage


class FakeLiveWildlifePipeline:
    """Deterministic wildlife detector matching AnimalDetectionPipeline.analyze_image contract."""

    def __init__(self) -> None:
        self.calls: int = 0
        self._lock = threading.Lock()

    def analyze_image(
        self,
        pil_image: Any,
        *,
        image_key: str,
        country_code: str | None = None,
        admin1_region: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            self.calls += 1
            idx = self.calls
        width, height = pil_image.size
        # Emit an Asian Elephant moving slightly so ByteTrack maintains Track #1 across frames
        shift = min(0.08, (idx % 5) * 0.01)
        det = {
            "index": 1,
            "category": "animal",
            "detector_confidence": 0.94,
            "species_label": "Asian Elephant",
            "common_name": "Asian Elephant",
            "scientific_name": "Elephas maximus",
            "species_confidence": 0.91,
            "needs_review": False,
            "bbox": {
                "xmin": 0.15 + shift,
                "ymin": 0.25,
                "width": 0.25,
                "height": 0.30,
                "pixel_xmin": int((0.15 + shift) * width),
                "pixel_ymin": int(0.25 * height),
                "pixel_width": int(0.25 * width),
                "pixel_height": int(0.30 * height),
            },
        }
        return {
            "processing_status": "completed",
            "detection_count": 1,
            "animal_count": 1,
            "primary_species": "Asian Elephant",
            "primary_common_name": "Asian Elephant",
            "primary_scientific_name": "Elephas maximus",
            "primary_confidence": 0.91,
            "detector_model": "MegaDetector v5a (test)",
            "classifier_model": "Google SpeciesNet (test)",
            "inference_duration_ms": 8,
            "detections": [det],
        }


@dataclass
class FakeSourceTracker:
    open_calls: int = 0
    release_calls: int = 0
    fail_until_open_attempt: int = 0
    drop_after_reads: int = 0


class SyntheticRtspSource:
    """Thread-safe synthetic RTSP frame generator supporting disconnect/reconnect simulation."""

    def __init__(self, tracker: FakeSourceTracker) -> None:
        self.tracker = tracker
        self._opened = False
        self._reads = 0

    def open(self) -> bool:
        self.tracker.open_calls += 1
        if self.tracker.open_calls <= self.tracker.fail_until_open_attempt:
            return False
        self._opened = True
        self._reads = 0
        return True

    def read(self) -> tuple[bool, np.ndarray | None]:
        if not self._opened:
            return (False, None)
        self._reads += 1
        if self.tracker.drop_after_reads > 0 and self._reads > self.tracker.drop_after_reads:
            time.sleep(0.02)
            return (False, None)
        frame = np.full((240, 320, 3), (22, 48, 30), dtype=np.uint8)
        frame[60:132, 48:128] = (180, 210, 220)
        time.sleep(0.02)
        return (True, frame)

    def release(self) -> None:
        if self._opened:
            self._opened = False
        self.tracker.release_calls += 1


@pytest.fixture()
def cctv_test_env(tmp_path: Path):
    db_file = tmp_path / "cctv_live_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 30},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_conn, _conn_record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    storage = FilesystemObjectStorage(str(tmp_path / "storage"))
    pipeline = FakeLiveWildlifePipeline()
    source_trackers: dict[str, FakeSourceTracker] = {}

    def source_factory(cfg: CctvCameraRuntimeConfig, _settings: Settings) -> SyntheticRtspSource:
        tracker = source_trackers.setdefault(cfg.camera_code, FakeSourceTracker())
        return SyntheticRtspSource(tracker)

    settings = make_test_settings(
        cctv_worker_mode="embedded",
        cctv_credentials_encryption_key="test-cctv-encryption-passphrase-32bytes!",
        cctv_allowed_cidrs="10.24.0.0/16,192.168.50.0/24",
        cctv_allowed_hosts="cams.bandipur.example",
        cctv_max_active_cameras=2,
        cctv_default_frame_interval_seconds=0.25,
        cctv_default_detection_cooldown_seconds=30,
        cctv_default_reconnect_interval_seconds=2,
        megadescriptor_enabled=False,
    )

    manager = CctvWorkerManager(
        session_factory=TestSession,
        storage_getter=lambda _s: storage,
        pipeline_getter=lambda _s: pipeline,
        source_factory=source_factory,
    )

    # Seed one village and one high-risk Elephant AlertRule for WICPS integration testing
    with TestSession() as db:
        village = Village(
            name="Mangala",
            district="Chamarajanagar",
            forest_range="Bandipur",
            population=1250,
            households=280,
            forest_distance_km=0.6,
            latitude=11.664,
            longitude=76.629,
            geom="POINT(76.629 11.664)",
            risk_level="High",
            risk_score=82.0,
            active_solar_fence=True,
            fence_status="Active",
            assigned_rrt="RRT-Alpha",
            emergency_contact="1926",
            recent_incidents_30d=2,
            is_demo=False,
        )
        db.add(village)
        db.flush()
        rule = AlertRule(
            name="Elephant Near Mangala Live CCTV",
            species_filter="Elephant",
            risk_level="High",
            village_id=village.id,
            zone_name="Bandipur",
            min_repeat_count=1,
            time_window_minutes=60,
            min_species_confidence=0.60,
            enabled=True,
            auto_notify_officer=False,
            auto_dispatch_iot_boundary=False,
            description="Trigger high-risk alert when elephant appears near Mangala.",
        )
        db.add(rule)
        db.commit()
        village_id = str(village.id)

    app = create_application(custom_settings=settings)

    def override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_storage_backend] = lambda: storage
    app.dependency_overrides[get_cctv_worker_manager] = lambda: manager

    try:
        yield {
            "app": app,
            "settings": settings,
            "Session": TestSession,
            "storage": storage,
            "manager": manager,
            "pipeline": pipeline,
            "source_trackers": source_trackers,
            "village_id": village_id,
        }
    finally:
        manager.stop_all(timeout=3.0)
        app.dependency_overrides.clear()
        engine.dispose()


def test_cctv_ssrf_and_credential_encryption_unit() -> None:
    settings = make_test_settings(
        cctv_credentials_encryption_key="super-secret-cctv-fernet-seed-key-2026"
    )
    # Encryption round-trip
    enc = encrypt_cctv_secret("rtsp://10.24.1.10:554/stream1", settings)
    assert "10.24.1.10" not in enc
    assert decrypt_cctv_secret(enc, settings) == "rtsp://10.24.1.10:554/stream1"

    # Blocks non-RTSP schemes
    with pytest.raises(ValueError, match="rtsp"):
        validate_cctv_rtsp_url("http://10.24.1.10/video", allowed_cidrs=["10.24.0.0/16"])
    with pytest.raises(ValueError, match="rtsp"):
        validate_cctv_rtsp_url("file:///etc/passwd")

    # Blocks loopback, metadata, link-local even when private CIDRs are configured
    for bad_url in (
        "rtsp://127.0.0.1:554/live",
        "rtsp://localhost:554/live",
        "rtsp://169.254.169.254:554/latest/meta-data",
        "rtsp://metadata.google.internal:554/computeMetadata",
        "rtsp://10.99.0.5:554/live",  # private IP outside allowed CIDR
    ):
        with pytest.raises(ValueError):
            validate_cctv_rtsp_url(bad_url, allowed_cidrs=["10.24.0.0/16"], resolve_dns=False)

    # Allows authorized camera VLAN CIDR and strips embedded credentials cleanly
    norm, proto, user, pwd = validate_cctv_rtsp_url(
        "rtsp://ranger:TopSecret99@10.24.5.12:554/h264/ch1",
        allowed_cidrs=["10.24.0.0/16"],
        resolve_dns=False,
    )
    assert proto == "rtsp"
    assert norm == "rtsp://10.24.5.12:554/h264/ch1"
    assert user == "ranger"
    assert pwd == "TopSecret99"


def test_cctv_auth_rbac_crud_and_zero_credential_exposure(cctv_test_env) -> None:
    app = cctv_test_env["app"]
    settings = cctv_test_env["settings"]
    Session = cctv_test_env["Session"]
    village_id = cctv_test_env["village_id"]

    admin_hdr = auth_headers(settings, role="admin")
    op_hdr = auth_headers(settings, role="operator")

    payload = {
        "camera_code": "CCTV-BP-01",
        "name": "Mangala Waterhole Gate",
        "location_name": "Mangala East Perimeter",
        "forest_range": "Bandipur",
        "district": "Chamarajanagar",
        "village_id": village_id,
        "latitude": 11.6643,
        "longitude": 76.6291,
        "rtsp_url": "rtsp://10.24.1.25:554/Streaming/Channels/101",
        "stream_username": "cam_admin",
        "stream_password": "UltraSecretCamPassword!",
        "confidence_threshold": 0.45,
        "frame_interval_seconds": 0.3,
        "input_width": 640,
        "detection_cooldown_seconds": 30,
        "reconnect_interval_seconds": 2,
    }

    with TestClient(app) as tc:
        # 1. Unauthenticated requests -> 401
        assert tc.get("/api/v1/cctv/cameras").status_code == 401
        assert tc.post("/api/v1/cctv/cameras", json=payload).status_code == 401
        assert tc.get("/api/v1/cctv/events").status_code == 401

        # 2. Operator cannot create/edit/delete cameras -> 403
        assert tc.post("/api/v1/cctv/cameras", json=payload, headers=op_hdr).status_code == 403

        # 3. Admin creates camera -> 201 and response NEVER leaks RTSP IP, username, or password
        create_resp = tc.post("/api/v1/cctv/cameras", json=payload, headers=admin_hdr)
        assert create_resp.status_code == 201, create_resp.text
        body_text = create_resp.text
        assert "10.24.1.25" not in body_text
        assert "cam_admin" not in body_text
        assert "UltraSecretCamPassword!" not in body_text

        cam = create_resp.json()
        cam_id = cam["id"]
        assert cam["camera_code"] == "CCTV-BP-01"
        assert cam["has_credentials"] is True
        assert cam["masked_stream_hint"].startswith("rtsp://[protected-camera]:554/")

        # Verify DB stores ciphertext, not plaintext
        with Session() as db:
            row = db.get(CctvCamera, uuid.UUID(cam_id))
            assert row is not None
            assert "10.24.1.25" not in row.stream_url_encrypted
            assert "UltraSecretCamPassword!" not in (row.stream_password_encrypted or "")

        # 4. SSRF attempt via API -> 422
        bad_payload = dict(payload, camera_code="CCTV-BAD", rtsp_url="rtsp://169.254.169.254:554/meta")
        assert tc.post("/api/v1/cctv/cameras", json=bad_payload, headers=admin_hdr).status_code == 422

        # 5. Operator can list & inspect cameras
        list_resp = tc.get("/api/v1/cctv/cameras", headers=op_hdr)
        assert list_resp.status_code == 200
        assert list_resp.json()["total"] == 1

        # 6. Admin can edit & disable camera; disabled camera rejects /start (409)
        patch_resp = tc.patch(
            f"/api/v1/cctv/cameras/{cam_id}",
            json={"name": "Mangala Waterhole Updated", "enabled": False},
            headers=admin_hdr,
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["enabled"] is False
        assert tc.post(f"/api/v1/cctv/cameras/{cam_id}/start", headers=op_hdr).status_code == 409

        # 7. Operator cannot delete -> 403; Admin deletes cleanly -> 200
        assert tc.delete(f"/api/v1/cctv/cameras/{cam_id}", headers=op_hdr).status_code == 403
        assert tc.delete(f"/api/v1/cctv/cameras/{cam_id}", headers=admin_hdr).status_code == 200
        assert tc.get(f"/api/v1/cctv/cameras/{cam_id}", headers=op_hdr).status_code == 404


def test_cctv_multicamera_realtime_tracking_dedup_fault_isolation_and_wicps_integration(
    cctv_test_env,
) -> None:
    app = cctv_test_env["app"]
    settings = cctv_test_env["settings"]
    Session = cctv_test_env["Session"]
    manager: CctvWorkerManager = cctv_test_env["manager"]
    trackers: dict[str, FakeSourceTracker] = cctv_test_env["source_trackers"]
    village_id = cctv_test_env["village_id"]

    # Configure Camera A to fail first open attempt, then recover; Camera B runs smoothly
    trackers["CCTV-CAM-A"] = FakeSourceTracker(fail_until_open_attempt=1)
    trackers["CCTV-CAM-B"] = FakeSourceTracker()

    admin_hdr = auth_headers(settings, role="admin")
    op_hdr = auth_headers(settings, role="operator")

    def make_cam(code: str, ip: str, name: str) -> dict[str, Any]:
        return {
            "camera_code": code,
            "name": name,
            "location_name": "Mangala East Perimeter",
            "forest_range": "Bandipur",
            "district": "Chamarajanagar",
            "village_id": village_id,
            "latitude": 11.6643,
            "longitude": 76.6291,
            "rtsp_url": f"rtsp://{ip}:554/stream1",
            "confidence_threshold": 0.45,
            "frame_interval_seconds": 0.25,
            "input_width": 320,
            "detection_cooldown_seconds": 60,
            "reconnect_interval_seconds": 2,
        }

    with TestClient(app) as tc:
        cam_a = tc.post("/api/v1/cctv/cameras", json=make_cam("CCTV-CAM-A", "10.24.2.10", "Cam A"), headers=admin_hdr).json()
        cam_b = tc.post("/api/v1/cctv/cameras", json=make_cam("CCTV-CAM-B", "10.24.2.11", "Cam B"), headers=admin_hdr).json()
        cam_c = tc.post("/api/v1/cctv/cameras", json=make_cam("CCTV-CAM-C", "10.24.2.12", "Cam C"), headers=admin_hdr).json()

        # Start Camera A & Camera B simultaneously (operator role allowed)
        assert tc.post(f"/api/v1/cctv/cameras/{cam_a['id']}/start", headers=op_hdr).status_code == 200
        assert tc.post(f"/api/v1/cctv/cameras/{cam_b['id']}/start", headers=op_hdr).status_code == 200

        # Starting Camera B again must NOT spawn a duplicate worker
        assert tc.post(f"/api/v1/cctv/cameras/{cam_b['id']}/start", headers=op_hdr).status_code == 200
        assert manager.active_count() == 2

        # Starting Camera C exceeds CCTV_MAX_ACTIVE_CAMERAS=2 -> 429
        assert tc.post(f"/api/v1/cctv/cameras/{cam_c['id']}/start", headers=op_hdr).status_code == 429

        # Wait for Camera B to process multiple frames AND Camera A to auto-reconnect after its initial failure
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            m_b = manager.get_camera_metrics(uuid.UUID(cam_b["id"]))
            m_a = manager.get_camera_metrics(uuid.UUID(cam_a["id"]))
            if (
                m_b
                and m_b.frames_processed >= 3
                and m_b.events_recorded >= 1
                and m_a
                and m_a.reconnect_attempts >= 1
                and m_a.connection_status == "online"
            ):
                break
            time.sleep(0.1)

        m_a = manager.get_camera_metrics(uuid.UUID(cam_a["id"]))
        m_b = manager.get_camera_metrics(uuid.UUID(cam_b["id"]))
        assert m_b is not None and m_b.frames_processed >= 3
        # Deduplication guarantee: despite >=3 frames with Asian Elephant, cooldown keeps events_recorded == 1!
        assert m_b.events_recorded == 1
        # Fault isolation + auto-reconnect guarantee: Camera A recovered independently without stopping Camera B
        assert m_a is not None and m_a.reconnect_attempts >= 1 and m_a.connection_status == "online"

        # Secure preview JPEG endpoint returns valid annotated JPEG
        prev_resp = tc.get(f"/api/v1/cctv/cameras/{cam_b['id']}/preview.jpg", headers=op_hdr)
        assert prev_resp.status_code == 200
        assert prev_resp.headers["content-type"].startswith("image/jpeg")
        assert prev_resp.content[:2] == b"\xff\xd8"

        # Worker health endpoint reports both active workers cleanly
        health = tc.get("/api/v1/cctv/workers/health", headers=op_hdr)
        assert health.status_code == 200
        assert health.json()["active_workers"] == 2

        # Events endpoint + snapshot retrieval
        ev_resp = tc.get("/api/v1/cctv/events", params={"camera_id": cam_b["id"]}, headers=op_hdr)
        assert ev_resp.status_code == 200
        events = ev_resp.json()["items"]
        assert len(events) == 1
        ev = events[0]
        assert ev["species_label"] == "Asian Elephant"
        assert ev["generated_sighting_id"] is not None
        assert ev["alert_triggered"] is True
        assert len(ev["generated_alert_ids"]) == 1

        snap_resp = tc.get(f"/api/v1/cctv/events/{ev['id']}/snapshot", headers=op_hdr)
        assert snap_resp.status_code == 200
        assert snap_resp.content[:2] == b"\xff\xd8"

        # Verify WICPS integration in DB: Sighting & Alert created, ZERO auto-created Incidents!
        with Session() as db:
            sightings = db.execute(select(Sighting)).scalars().all()
            alerts = db.execute(select(Alert)).scalars().all()
            incidents = db.execute(select(Incident)).scalars().all()
            assert len(sightings) >= 1
            assert sightings[0].verified_by_forest_guard is False
            assert len(alerts) >= 1
            assert len(incidents) == 0

        # Stop cameras and verify clean resource release
        assert tc.post(f"/api/v1/cctv/cameras/{cam_a['id']}/stop", headers=op_hdr).status_code == 200
        assert tc.post(f"/api/v1/cctv/cameras/{cam_b['id']}/stop", headers=op_hdr).status_code == 200
        assert manager.active_count() == 0
        assert trackers["CCTV-CAM-A"].release_calls >= 1
        assert trackers["CCTV-CAM-B"].release_calls >= 1

        # Existing Photo & Phase 1 Video routes remain completely unaffected
        assert tc.get("/api/v1/detections", headers=op_hdr).status_code == 200
        assert tc.get("/api/v1/detections/videos", headers=op_hdr).status_code == 200


def test_alembic_migration_0009_upgrade_and_downgrade_on_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "alembic_0009_test.db"
    backend_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    get_settings.cache_clear()

    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    try:
        alembic_command.upgrade(alembic_cfg, "head")
        engine = create_engine(f"sqlite:///{db_path}", future=True)
        tables_up = set(inspect(engine).get_table_names())
        assert "animal_detections" in tables_up
        assert "video_detection_jobs" in tables_up
        assert "cctv_cameras" in tables_up
        assert "cctv_detection_events" in tables_up
        engine.dispose()

        alembic_command.downgrade(alembic_cfg, "0008_video_animal_detections")
        engine2 = create_engine(f"sqlite:///{db_path}", future=True)
        tables_down = set(inspect(engine2).get_table_names())
        assert "animal_detections" in tables_down
        assert "video_detection_jobs" in tables_down
        assert "cctv_cameras" not in tables_down
        assert "cctv_detection_events" not in tables_down
        engine2.dispose()
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()


def test_alembic_migration_0019_direct_crop_key_upgrade_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "alembic_0019_test.db"
    backend_dir = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_path}")
    get_settings.cache_clear()

    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")

    try:
        alembic_command.upgrade(alembic_cfg, "0019_cctv_crop_key")
        engine = create_engine(f"sqlite:///{db_path}", future=True)
        columns_up = {c["name"] for c in inspect(engine).get_columns("cctv_detection_events")}
        assert "crop_object_key" in columns_up
        engine.dispose()

        alembic_command.downgrade(alembic_cfg, "0018_fine_grained_taxonomy")
        engine = create_engine(f"sqlite:///{db_path}", future=True)
        columns_down = {c["name"] for c in inspect(engine).get_columns("cctv_detection_events")}
        assert "crop_object_key" not in columns_down
        engine.dispose()
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()


def test_alert_rule_species_filter_coarse_clade_and_strict_boundaries() -> None:
    from app.services.wildlife_intelligence import rule_matches_species_filter

    # Unqualified coarse common group terms match member species
    assert rule_matches_species_filter("Elephant", "Asian Elephant") is True
    assert rule_matches_species_filter("Elephant", "African Savanna Elephant") is True
    assert rule_matches_species_filter("Deer", "Spotted Deer") is True
    assert rule_matches_species_filter("Deer", "Sambar Deer") is True
    assert rule_matches_species_filter("Bear", "Sloth Bear") is True
    assert rule_matches_species_filter("Fox", "Red Fox") is True
    assert rule_matches_species_filter("Boar", "Wild Boar") is True

    # Higher-rank taxonomic clade rules match constituent species
    assert rule_matches_species_filter("Elephantidae", "Asian Elephant") is True
    assert rule_matches_species_filter("Elephantidae Family", "African Savanna Elephant") is True
    assert rule_matches_species_filter("Panthera", "Bengal Tiger") is True
    assert rule_matches_species_filter("Panthera", "Snow Leopard") is True
    assert rule_matches_species_filter("Canidae", "Gray Wolf") is True
    assert rule_matches_species_filter("Canidae", "Red Fox") is True

    # Specific named species rules must remain strictly species-isolated
    assert rule_matches_species_filter("Asian Elephant", "Asian Elephant") is True
    assert rule_matches_species_filter("Asian Elephant", "African Savanna Elephant") is False
    assert rule_matches_species_filter("Snow Leopard", "Indian Leopard") is False
    assert rule_matches_species_filter("Gray Wolf", "Domestic Dog") is False
    assert rule_matches_species_filter("Elephant", "Bengal Tiger") is False
