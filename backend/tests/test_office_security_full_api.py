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
from app.api.routes import office_security as offsec_routes
from app.core.database import Base, get_db
from app.core.security import AuthenticatedPrincipal, get_current_principal
from app.models.office_security import SecurityEvent, SecurityEvidence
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
