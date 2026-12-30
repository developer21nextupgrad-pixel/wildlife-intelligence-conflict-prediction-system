"""Phase 1 API, RBAC, and Alembic migration tests for the Office Security module."""

from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.main import create_application
from tests.conftest import auth_headers, make_test_settings


def test_office_security_phase1_rbac_and_real_empty_state(db_session: Session) -> None:
    settings = make_test_settings()
    app = create_application(settings)
    app.dependency_overrides[get_db] = lambda: db_session

    with TestClient(app) as tc:
        # Unauthenticated requests rejected
        assert tc.get("/api/v1/office-security/status").status_code == 401
        assert tc.get("/api/v1/office-security/dashboard").status_code == 401
        assert tc.get("/api/v1/office-security/settings").status_code == 401

        op_hdrs = auth_headers(settings, role="operator")
        rev_hdrs = auth_headers(settings, role="reviewer")
        admin_hdrs = auth_headers(settings, role="admin")

        # Operator can view status & dashboard (honest zero counts, no fake data)
        status_resp = tc.get("/api/v1/office-security/status", headers=op_hdrs)
        assert status_resp.status_code == 200
        status_body = status_resp.json()
        assert status_body["module"] == "office_security"
        assert status_body["schedule_configured"] is False
        assert "laptop_object_monitoring" in status_body["capabilities"]

        dash_resp = tc.get("/api/v1/office-security/dashboard", headers=op_hdrs)
        assert dash_resp.status_code == 200
        dash = dash_resp.json()
        assert dash["total_cameras"] == 0
        assert dash["active_incidents"] == 0
        assert dash["recent_events"] == []

        # Operator denied evidence listing (reviewer+) and settings (admin)
        assert tc.get("/api/v1/office-security/evidence", headers=op_hdrs).status_code == 403
        assert tc.get("/api/v1/office-security/settings", headers=op_hdrs).status_code == 403

        # Reviewer can access evidence listing, denied settings
        assert tc.get("/api/v1/office-security/evidence", headers=rev_hdrs).status_code == 200
        assert tc.get("/api/v1/office-security/settings", headers=rev_hdrs).status_code == 403

        # Admin can read and update settings cleanly
        put_resp = tc.put(
            "/api/v1/office-security/settings",
            headers=admin_hdrs,
            json={
                "retention_days": 45,
                "enabled_channels": ["in_app", "email"],
                "email_recipients": ["security@example.org"],
                "default_person_confidence": 0.55,
                "default_loitering_seconds": 90,
                "default_cooldown_seconds": 120,
            },
        )
        assert put_resp.status_code == 200
        updated = put_resp.json()
        assert updated["retention_days"] == 45
        assert updated["enabled_channels"] == ["in_app", "email"]
        assert updated["email_recipients"] == ["security@example.org"]

        # Reject invalid email recipient
        bad_resp = tc.put(
            "/api/v1/office-security/settings",
            headers=admin_hdrs,
            json={
                "retention_days": 30,
                "enabled_channels": ["in_app"],
                "email_recipients": ["not-an-email"],
            },
        )
        assert bad_resp.status_code == 422


def test_alembic_0019_office_security_offline_sql_upgrade_and_downgrade(monkeypatch) -> None:
    from alembic import command as alembic_command
    from alembic.config import Config as AlembicConfig

    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://wicps_user:pw%40123@localhost:5433/wicps",
    )

    backend_dir = Path(__file__).resolve().parents[1]

    up_buf = io.StringIO()
    up_cfg = AlembicConfig(str(backend_dir / "alembic.ini"), output_buffer=up_buf)
    up_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_command.upgrade(up_cfg, "0018_fine_grained_taxonomy:0019_office_security_module", sql=True)
    up_sql = up_buf.getvalue()
    for table_name in (
        "office_security_cameras",
        "office_security_schedules",
        "office_security_zones",
        "office_security_object_configs",
        "office_security_events",
        "office_security_alerts",
        "office_security_evidence",
        "office_security_settings",
    ):
        assert table_name in up_sql

    down_buf = io.StringIO()
    down_cfg = AlembicConfig(str(backend_dir / "alembic.ini"), output_buffer=down_buf)
    down_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_command.downgrade(
        down_cfg, "0019_office_security_module:0018_fine_grained_taxonomy", sql=True
    )
    down_sql = down_buf.getvalue()
    assert "DROP TABLE office_security_settings" in down_sql
    assert "DROP TABLE office_security_cameras" in down_sql
