"""Pytest API integration tests for the full WICPS Office Security module (Phases 2–7).

Executes locally when pytest, fastapi, httpx, and sqlalchemy are installed.
Verifies full CRUD, RBAC enforcement, camera linking, schedule evaluation,
zone polygon validation, event review workflow, notification status, and
authenticated evidence retention cleanup.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("sqlalchemy")
pytest.importorskip("httpx")

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401  # register all ORM tables (incl. Office Security & FK targets) on Base.metadata
from app.api.routes import api_router
from app.api.routes import office_security as offsec_routes
from app.core.database import Base, get_db
from app.core.security import AuthenticatedPrincipal, get_current_principal
from app.main import create_application
from app.models.cctv import CctvCamera
from app.models.office_security import SecurityAlert, SecurityEvent, SecurityEvidence
from app.models.user import UserAccount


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


def _ensure_test_user(session_factory, role: str) -> uuid.UUID:
    email = f"{role}@example.com"
    with session_factory() as db:
        existing = db.execute(
            select(UserAccount).where(UserAccount.email == email)
        ).scalar_one_or_none()
        if existing is not None:
            return existing.id
        user = UserAccount(
            id=uuid.uuid4(),
            email=email,
            username=f"{role}_tester",
            display_name=f"{role.title()} Tester",
            role=role,
            password_hash="!test-only-disabled-password-hash",
            is_active=True,
        )
        db.add(user)
        db.commit()
        return user.id


def _build_client(role: str, session_factory=None):
    sf = _make_session_factory() if session_factory is None else session_factory
    user_id = _ensure_test_user(sf, role)

    app = FastAPI()
    app.include_router(offsec_routes.router, prefix="/api/v1")

    principal = AuthenticatedPrincipal(
        subject=f"{role}-user",
        email=f"{role}@example.com",
        display_name=f"{role.title()} Tester",
        roles=frozenset({role}),
        auth_method="local_jwt",
        user_id=user_id,
    )

    def _override_db():
        db = sf()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_current_principal] = lambda: principal
    return TestClient(app), sf


def test_rbac_enforcement_matrix():
    op_client, sf = _build_client("operator")
    rev_client, _ = _build_client("reviewer", sf)
    adm_client, _ = _build_client("admin", sf)

    assert op_client.get("/api/v1/office-security/status").status_code == 200
    assert op_client.get("/api/v1/office-security/dashboard").status_code == 200
    assert op_client.get("/api/v1/office-security/evidence").status_code == 403
    assert op_client.get("/api/v1/office-security/settings").status_code == 403
    assert op_client.get("/api/v1/office-security/available-cctv-cameras").status_code == 403

    assert rev_client.get("/api/v1/office-security/evidence").status_code == 200
    assert rev_client.get("/api/v1/office-security/settings").status_code == 403

    assert adm_client.get("/api/v1/office-security/settings").status_code == 200
    assert adm_client.get("/api/v1/office-security/available-cctv-cameras").status_code == 200


def test_schedule_crud_override_and_evaluate():
    adm_client, _ = _build_client("admin")
    create_res = adm_client.post(
        "/api/v1/office-security/schedules",
        json={
            "name": "HQ Schedule",
            "opening_time": "10:00",
            "closing_time": "22:00",
            "restricted_start_time": "22:00",
            "restricted_end_time": "06:00",
            "timezone_name": "Asia/Kolkata",
            "working_days_json": [0, 1, 2, 3, 4, 5],
            "holidays_json": ["2026-12-25"],
            "is_default": True,
        },
    )
    assert create_res.status_code == 201
    sched_id = create_res.json()["id"]

    # Evaluate overnight restricted hour (23:30 IST == 18:00 UTC)
    eval_res = adm_client.post(
        "/api/v1/office-security/schedules/evaluate",
        json={"schedule_id": sched_id, "timestamp_iso": "2026-12-21T18:00:00Z"},
    )
    assert eval_res.status_code == 200
    assert eval_res.json()["is_restricted_hours"] is True
    assert eval_res.json()["monitoring_active"] is True

    # Apply manual override -> maintenance
    ovr = adm_client.post(
        f"/api/v1/office-security/schedules/{sched_id}/override",
        json={"mode": "maintenance"},
    )
    assert ovr.status_code == 200
    assert ovr.json()["manual_override_mode"] == "maintenance"


def test_event_review_workflow_rbac():
    adm_client, sf = _build_client("admin")
    op_client, _ = _build_client("operator", sf)
    rev_client, _ = _build_client("reviewer", sf)

    with sf() as db:
        ev = SecurityEvent(
            event_type="unauthorized_person_detected",
            severity="High",
            summary="Person after hours",
            dedup_key=f"dedup-{uuid.uuid4()}",
            status="open",
        )
        db.add(ev)
        db.commit()
        ev_id = str(ev.id)

    # Operator can acknowledge, but cannot resolve or mark false positive
    ack = op_client.post(
        f"/api/v1/office-security/events/{ev_id}/review",
        json={"action": "acknowledge", "review_notes": "Checking stream"},
    )
    assert ack.status_code == 200
    assert ack.json()["status"] == "acknowledged"

    forbidden_resolve = op_client.post(
        f"/api/v1/office-security/events/{ev_id}/review",
        json={"action": "resolve", "review_notes": "Nope"},
    )
    assert forbidden_resolve.status_code == 403

    # Same DB via admin client
    with sf() as db:
        ev_row = db.get(SecurityEvent, uuid.UUID(ev_id))
        assert ev_row is not None
    res_adm = adm_client.post(
        f"/api/v1/office-security/events/{ev_id}/review",
        json={"action": "resolve", "review_notes": "Verified maintenance staff."},
    )
    assert res_adm.status_code == 200
    assert res_adm.json()["status"] == "resolved"
    assert res_adm.json()["review_notes"] == "Verified maintenance staff."

    # Also verify notification status and retention cleanup execute cleanly
    assert rev_client.get("/api/v1/office-security/notifications/status").status_code == 200
    with sf() as db:
        db.add(
            SecurityEvidence(
                evidence_type="snapshot",
                object_key=f"office-security/expired/{uuid.uuid4()}.jpg",
                content_type="image/jpeg",
                size_bytes=123,
                retention_expires_at=datetime.now(timezone.utc) - timedelta(days=2),
            )
        )
        db.commit()
    cleanup = adm_client.post("/api/v1/office-security/evidence/retention-cleanup")
    assert cleanup.status_code == 200
    assert cleanup.json()["deleted_records"] == 1


def test_router_registered_on_app_openapi():
    route_paths = {getattr(r, "path", "") for r in api_router.routes}
    assert "/office-security/status" in route_paths
    assert "/office-security/cameras" in route_paths

    app = create_application()
    openapi = app.openapi()
    paths = openapi.get("paths", {})
    expected = {
        "/api/v1/office-security/status": {"get"},
        "/api/v1/office-security/dashboard": {"get"},
        "/api/v1/office-security/available-cctv-cameras": {"get"},
        "/api/v1/office-security/cameras": {"get", "post"},
        "/api/v1/office-security/cameras/link-cctv": {"post"},
        "/api/v1/office-security/cameras/{camera_id}": {"get", "put", "delete"},
        "/api/v1/office-security/cameras/{camera_id}/preview.jpg": {"get"},
        "/api/v1/office-security/schedules": {"get", "post"},
        "/api/v1/office-security/zones": {"get", "post"},
        "/api/v1/office-security/object-detectors": {"get"},
        "/api/v1/office-security/object-configs": {"get", "post"},
        "/api/v1/office-security/events": {"get"},
        "/api/v1/office-security/events/{event_id}": {"get"},
        "/api/v1/office-security/events/{event_id}/review": {"post"},
        "/api/v1/office-security/evidence": {"get"},
        "/api/v1/office-security/evidence/{evidence_id}/file": {"get"},
        "/api/v1/office-security/evidence/{evidence_id}/download": {"get"},
        "/api/v1/office-security/evidence/retention-cleanup": {"post"},
        "/api/v1/office-security/settings": {"get", "put"},
    }
    for path, methods in expected.items():
        assert path in paths, f"Missing OpenAPI path: {path}"
        registered = set(paths[path].keys())
        assert methods.issubset(registered), f"Missing methods for {path}: {methods - registered}"


def test_camera_crud_and_night_watch_linking(monkeypatch):
    adm_client, sf = _build_client("admin")

    monkeypatch.setattr(
        offsec_routes,
        "validate_cctv_rtsp_url",
        lambda url, **_kw: ("rtsp://192.0.2.10:554/stream1", "rtsp", None, None),
    )
    monkeypatch.setattr(
        offsec_routes,
        "encrypt_cctv_secret",
        lambda val, _settings: f"enc:{val}",
    )

    # Create standalone camera
    create_res = adm_client.post(
        "/api/v1/office-security/cameras",
        json={
            "camera_code": "off-hq-01",
            "name": "Lobby Entry",
            "office_location": "HQ Floor 1",
            "stream_url": "rtsp://user:secret@192.0.2.10:554/stream1",
            "username": "camuser",
            "password": "campassword",
        },
    )
    assert create_res.status_code == 201
    cam = create_res.json()
    cam_id = cam["id"]
    assert cam["camera_code"] == "OFF-HQ-01"
    assert cam["has_credentials"] is True
    assert "secret" not in str(cam)
    assert "campassword" not in str(cam)

    # Duplicate code returns 409
    dup_res = adm_client.post(
        "/api/v1/office-security/cameras",
        json={
            "camera_code": "OFF-HQ-01",
            "name": "Duplicate",
            "office_location": "HQ Floor 1",
            "stream_url": "rtsp://192.0.2.10:554/stream1",
        },
    )
    assert dup_res.status_code == 409

    # Read, update, delete
    assert adm_client.get(f"/api/v1/office-security/cameras/{cam_id}").status_code == 200
    upd_res = adm_client.put(
        f"/api/v1/office-security/cameras/{cam_id}",
        json={"name": "Main Lobby Entry", "clear_credentials": True},
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["name"] == "Main Lobby Entry"
    assert upd_res.json()["has_credentials"] is False

    # Seed Night Watch CCTV camera and verify linking & zone_name fallback
    with sf() as db:
        cctv = CctvCamera(
            camera_code="NW-CORR-01",
            name="North Corridor",
            location_name="North Gate",
            forest_range="Bandipur",
            district="Bandipur Division",
            latitude=11.66,
            longitude=76.62,
            geom="POINT(76.62 11.66)",
            stream_protocol="rtsp",
            stream_url_encrypted="enc:secret-url",
            masked_stream_hint="rtsp://[protected-camera]:554/live",
        )
        db.add(cctv)
        db.commit()
        cctv_id = str(cctv.id)

    avail = adm_client.get("/api/v1/office-security/available-cctv-cameras")
    assert avail.status_code == 200
    assert avail.json()["total"] == 1
    avail_item = avail.json()["items"][0]
    assert avail_item["zone_name"] == "North Gate"
    assert "secret-url" not in str(avail_item)

    link_res = adm_client.post(
        "/api/v1/office-security/cameras/link-cctv",
        json={"cctv_camera_id": cctv_id, "office_location": "HQ Perimeter"},
    )
    assert link_res.status_code == 201
    assert link_res.json()["linked_cctv_camera_id"] == cctv_id

    dup_link = adm_client.post(
        "/api/v1/office-security/cameras/link-cctv",
        json={"cctv_camera_id": cctv_id, "office_location": "HQ Perimeter"},
    )
    assert dup_link.status_code == 409

    assert adm_client.delete(f"/api/v1/office-security/cameras/{cam_id}").status_code == 204
    assert adm_client.get(f"/api/v1/office-security/cameras/{cam_id}").status_code == 404


def test_zone_and_object_config_crud_validation(monkeypatch):
    adm_client, _ = _build_client("admin")
    monkeypatch.setattr(
        offsec_routes,
        "validate_cctv_rtsp_url",
        lambda url, **_kw: ("rtsp://192.0.2.11:554/s1", "rtsp", None, None),
    )
    monkeypatch.setattr(
        offsec_routes,
        "encrypt_cctv_secret",
        lambda val, _settings: f"enc:{val}",
    )

    cam_a = adm_client.post(
        "/api/v1/office-security/cameras",
        json={
            "camera_code": "OFF-Z-01",
            "name": "Lab Cam A",
            "office_location": "Lab A",
            "stream_url": "rtsp://192.0.2.11:554/s1",
        },
    ).json()["id"]
    cam_b = adm_client.post(
        "/api/v1/office-security/cameras",
        json={
            "camera_code": "OFF-Z-02",
            "name": "Lab Cam B",
            "office_location": "Lab B",
            "stream_url": "rtsp://192.0.2.11:554/s2",
        },
    ).json()["id"]

    # Invalid degenerate polygon rejected
    bad_zone = adm_client.post(
        "/api/v1/office-security/zones",
        json={
            "camera_id": cam_a,
            "name": "Bad Zone",
            "zone_type": "restricted",
            "polygon_json": [[0.1, 0.1], [0.2, 0.1], [0.3, 0.1]],
        },
    )
    assert bad_zone.status_code == 422

    zone_res = adm_client.post(
        "/api/v1/office-security/zones",
        json={
            "camera_id": cam_a,
            "name": "Laptop Desk",
            "zone_type": "workstation",
            "polygon_json": [[0.1, 0.1], [0.6, 0.1], [0.6, 0.6], [0.1, 0.6]],
            "severity": "High",
            "loitering_threshold_seconds": 30,
        },
    )
    assert zone_res.status_code == 201
    zone_id = zone_res.json()["id"]

    assert adm_client.get(f"/api/v1/office-security/zones?camera_id={cam_a}").json()["total"] == 1
    assert adm_client.get("/api/v1/office-security/object-detectors").status_code == 200

    # Cross-camera zone mismatch rejected
    mismatch = adm_client.post(
        "/api/v1/office-security/object-configs",
        json={
            "camera_id": cam_b,
            "zone_id": zone_id,
            "label": "Wrong Cam Laptop",
        },
    )
    assert mismatch.status_code == 422

    cfg_res = adm_client.post(
        "/api/v1/office-security/object-configs",
        json={
            "camera_id": cam_a,
            "zone_id": zone_id,
            "label": "Desk 1 Laptops",
            "object_type": "laptop",
            "expected_count": 2,
        },
    )
    assert cfg_res.status_code == 201
    cfg_id = cfg_res.json()["id"]
    assert adm_client.put(
        f"/api/v1/office-security/object-configs/{cfg_id}",
        json={"expected_count": 3},
    ).json()["expected_count"] == 3
    assert adm_client.delete(f"/api/v1/office-security/object-configs/{cfg_id}").status_code == 204
    assert adm_client.delete(f"/api/v1/office-security/zones/{zone_id}").status_code == 204


def test_event_filtering_detail_and_evidence_storage_integration(monkeypatch):
    adm_client, sf = _build_client("admin")
    rev_client, _ = _build_client("reviewer", sf)

    blobs = {"office-security/test/snap.jpg": b"\xff\xd8\xff\xe0testjpeg"}

    class _FakeStorage:
        def get_bytes(self, key: str) -> bytes:
            return blobs[key]

        def delete(self, key: str) -> None:
            blobs.pop(key, None)

    monkeypatch.setattr(offsec_routes, "get_storage_backend", lambda: _FakeStorage())

    with sf() as db:
        ev = SecurityEvent(
            event_type="restricted_zone_entry",
            severity="Critical",
            summary="Server room entry",
            dedup_key=f"dedup-{uuid.uuid4()}",
            status="open",
        )
        db.add(ev)
        db.flush()
        db.add(
            SecurityAlert(
                event_id=ev.id,
                channel="in_app",
                recipient_masked="ops-dashboard",
                delivery_status="delivered",
            )
        )
        evidence = SecurityEvidence(
            event_id=ev.id,
            evidence_type="snapshot",
            object_key="office-security/test/snap.jpg",
            content_type="image/jpeg",
            size_bytes=len(blobs["office-security/test/snap.jpg"]),
            retention_expires_at=datetime.now(timezone.utc) + timedelta(days=10),
        )
        db.add(evidence)
        db.commit()
        ev_id = str(ev.id)
        evidence_id = str(evidence.id)

    filtered = rev_client.get(
        "/api/v1/office-security/events?severity=Critical&status=open&event_type=restricted_zone_entry"
    )
    assert filtered.status_code == 200
    assert filtered.json()["total"] == 1

    detail = rev_client.get(f"/api/v1/office-security/events/{ev_id}")
    assert detail.status_code == 200
    assert len(detail.json()["alerts"]) == 1
    assert len(detail.json()["evidence"]) == 1

    ev_list = rev_client.get(f"/api/v1/office-security/evidence?event_id={ev_id}")
    assert ev_list.status_code == 200
    assert ev_list.json()["total"] == 1

    file_res = rev_client.get(f"/api/v1/office-security/evidence/{evidence_id}/file")
    assert file_res.status_code == 200
    assert file_res.content == blobs["office-security/test/snap.jpg"]

    dl_res = adm_client.get(f"/api/v1/office-security/evidence/{evidence_id}/download")
    assert dl_res.status_code == 200
    assert "attachment" in dl_res.headers.get("content-disposition", "")

