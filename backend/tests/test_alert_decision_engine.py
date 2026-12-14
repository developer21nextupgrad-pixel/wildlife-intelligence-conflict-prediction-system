"""Comprehensive tests for WICPS Phase 3: Alert & Decision Engine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import is_postgres_backend
from app.models import (
    Alert,
    AlertAuditLog,
    AlertDeliveryAttempt,
    ForestOfficer,
    Incident,
    Patrol,
    RiskZone,
    Sighting,
    Village,
)
from app.services.alert_decision_engine import dispatch_alert_notifications
from app.services.spatial import make_point_geom, make_polygon_geom
from tests.conftest import make_test_settings


def _seed_high_risk_prediction_world(db: Session) -> tuple[RiskZone, ForestOfficer]:
    now = datetime.now(timezone.utc)
    is_pg = is_postgres_backend(db)
    village = Village(
        name="Dudhwa Buffer Village",
        district="Dudhwa Division",
        forest_range="Gauriphanta Range",
        population=1800,
        households=360,
        forest_distance_km=0.6,
        latitude=28.501,
        longitude=80.651,
        geom=make_point_geom(28.501, 80.651, is_pg),
        risk_level="Critical",
        risk_score=88,
        active_solar_fence=True,
        fence_status="Breached",
        assigned_rrt="Dudhwa RRT Alpha",
        emergency_contact="+91-0000000000",
        recent_incidents_30d=4,
    )
    db.add(village)
    db.flush()

    zone_poly = [[28.49, 80.64], [28.51, 80.64], [28.51, 80.66], [28.49, 80.66]]
    zone = RiskZone(
        name="Gauriphanta Corridor Sector 2",
        district="Dudhwa Division",
        forest_range="Gauriphanta Range",
        village_id=village.id,
        risk_level="Critical",
        risk_score=86,
        dominant_species="Bengal Tiger",
        center_lat=28.502,
        center_lng=80.652,
        polygon_coordinates=zone_poly,
        geom=make_polygon_geom(zone_poly, is_pg),
        active_alert_count=0,
        primary_risk_factor="Repeated nocturnal boundary crossings near settlement",
    )
    db.add(zone)

    # 4 recent High/Critical verified incidents concentrated inside the registered RiskZone
    for idx in range(4):
        inc_lat = 28.502 + idx * 0.001
        inc_lng = 80.652 + idx * 0.001
        db.add(
            Incident(
                incident_code=f"INC-P3-{idx + 1}",
                species="Bengal Tiger",
                date_time=now - timedelta(hours=6 + idx * 12),
                latitude=inc_lat,
                longitude=inc_lng,
                geom=make_point_geom(inc_lat, inc_lng, is_pg),
                village_id=village.id,
                village=village.name,
                district="Dudhwa Division",
                forest_range="Gauriphanta Range",
                incident_type="Livestock Predation",
                severity="Critical" if idx < 2 else "High",
                human_injury="None",
                human_injuries_count=0,
                livestock_loss_count=1,
                crop_damage_estimated_acres=0.0,
                description="Verified corridor conflict event.",
                status="Verified",
                reported_by="Beat Guard",
                is_demo=False,
                verification_status="VERIFIED",
                verified_by="DFO Reviewer",
                verified_at=now,
                original_source="Dudhwa Historical Register",
                gps_valid=True,
                submitted_by="Field Desk",
                submitted_at=now,
            )
        )

    # 6 additional verified older low-severity historical baseline incidents spread across
    # Pilibhit Division so production data-readiness gates (>=10 verified incidents, >=2 divisions,
    # >=3 species, >=2 verified sources) are genuinely met without creating competing High zones.
    baseline_species = ["Asian Elephant", "Indian Leopard", "Wild Boar"]
    for idx in range(6):
        b_lat = 28.72 + idx * 0.08
        b_lng = 80.10 + idx * 0.08
        db.add(
            Incident(
                incident_code=f"INC-P3-BASE-{idx + 1}",
                species=baseline_species[idx % len(baseline_species)],
                date_time=now - timedelta(days=20 + idx * 5),
                latitude=b_lat,
                longitude=b_lng,
                geom=make_point_geom(b_lat, b_lng, is_pg),
                village=f"Pilibhit Fringe {idx + 1}",
                district="Pilibhit Division",
                forest_range="Mala Range",
                incident_type="Village Incursion",
                severity="Low",
                human_injury="None",
                human_injuries_count=0,
                livestock_loss_count=0,
                crop_damage_estimated_acres=0.2,
                description="Verified historical baseline incident.",
                status="Verified",
                reported_by="Range Forest Officer",
                is_demo=False,
                verification_status="VERIFIED",
                verified_by="DFO Reviewer",
                verified_at=now,
                original_source="Pilibhit Historical Register",
                gps_valid=True,
                submitted_by="Field Desk",
                submitted_at=now,
            )
        )

    # 3 recent verified sightings inside the registered RiskZone
    for idx in range(3):
        s_lat = 28.5025
        s_lng = 80.6525
        db.add(
            Sighting(
                sighting_code=f"SGT-P3-{idx + 1}",
                species="Bengal Tiger",
                timestamp=now - timedelta(hours=2 + idx * 4),
                latitude=s_lat,
                longitude=s_lng,
                geom=make_point_geom(s_lat, s_lng, is_pg),
                location_name="Gauriphanta Edge Track",
                district="Dudhwa Division",
                forest_range="Gauriphanta Range",
                herd_size=1,
                movement_direction="East",
                bearing_degrees=90,
                behavior="Moving towards village",
                juveniles_present=False,
                observation_details="Camera trap and guard visual confirmation.",
                observer_name="Guard Ramesh",
                observer_role="Beat Guard",
                verified_by_forest_guard=True,
                observation_source="camera_trap",
                is_demo=False,
                verification_status="VERIFIED",
                verified_by="DFO Reviewer",
                verified_at=now,
                original_source="Camera Trap Log",
                gps_valid=True,
                submitted_by="Field Desk",
                submitted_at=now,
            )
        )

    # 12 additional verified older sightings spread across Pilibhit Division to satisfy >=15 verified sightings
    for idx in range(12):
        bs_lat = 28.74 + idx * 0.06
        bs_lng = 79.95 + idx * 0.06
        db.add(
            Sighting(
                sighting_code=f"SGT-P3-BASE-{idx + 1}",
                species=baseline_species[idx % len(baseline_species)],
                timestamp=now - timedelta(days=14 + idx),
                latitude=bs_lat,
                longitude=bs_lng,
                geom=make_point_geom(bs_lat, bs_lng, is_pg),
                location_name=f"Pilibhit Patrol Point {idx + 1}",
                district="Pilibhit Division",
                forest_range="Mala Range",
                herd_size=1,
                movement_direction="Stationary",
                bearing_degrees=0,
                behavior="Foraging",
                juveniles_present=False,
                observation_details="Verified historical patrol sighting.",
                observer_name="Beat Officer",
                observer_role="Forest Guard",
                verified_by_forest_guard=True,
                observation_source="field_patrol",
                is_demo=False,
                verification_status="VERIFIED",
                verified_by="DFO Reviewer",
                verified_at=now,
                original_source="Patrol GPS Log",
                gps_valid=True,
                submitted_by="Field Desk",
                submitted_at=now,
            )
        )

    officer = ForestOfficer(
        name="RFO Ananya Verma",
        badge_number="UPFD-RFO-301",
        role="Range Forest Officer",
        forest_range="Gauriphanta Range",
        district="Dudhwa Division",
        latitude=28.505,
        longitude=80.655,
        whatsapp_opt_in=True,
        sms_opt_in=True,
        duty_status="On Duty",
        on_duty=True,
        notification_enabled=True,
    )
    db.add(officer)
    db.commit()
    db.refresh(zone)
    db.refresh(officer)
    return zone, officer


def test_generate_alerts_for_high_and_critical_zones_and_prevent_duplicates(
    operator_client: TestClient,
    db_session: Session,
) -> None:
    zone, _officer = _seed_high_risk_prediction_world(db_session)
    patrols_before = len(list(db_session.scalars(select(Patrol)).all()))

    resp1 = operator_client.post(
        "/api/v1/alerts/generate-from-prediction",
        json={"horizon_hours": 24, "min_severity": "High", "notify_channels": ["in_app"]},
    )
    assert resp1.status_code == 200, resp1.text
    body1 = resp1.json()
    assert body1["prediction_available"] is True
    assert body1["generated_count"] >= 1
    assert body1["skipped_duplicates_count"] == 0
    assert "not calibrated probabilities" in body1["advisory_notice"].lower()

    alert = body1["generated_alerts"][0]
    assert alert["severity"] in {"High", "Critical"}
    assert alert["lifecycle_status"] == "New"
    assert alert["source_type"] == "conflict_prediction"
    assert alert["is_heuristic_score"] is True
    assert alert["risk_score"] is not None
    assert alert["forecast_horizon_hours"] == 24
    assert alert["risk_zone_id"] == str(zone.id)
    assert "not a calibrated probability or confirmed wildlife attack" in alert["message"].lower()
    assert isinstance(alert["recommended_actions_json"], list)
    assert len(alert["recommended_actions_json"]) >= 2
    assert all(rec["advisory_only"] is True and rec["auto_dispatched"] is False for rec in alert["recommended_actions_json"])

    # Safety invariant: Patrols table MUST NOT be mutated by alert generation
    patrols_after = len(list(db_session.scalars(select(Patrol)).all()))
    assert patrols_after == patrols_before

    # Duplicate prevention on immediate second run
    resp2 = operator_client.post(
        "/api/v1/alerts/generate-from-prediction",
        json={"horizon_hours": 24, "min_severity": "High", "notify_channels": ["in_app"]},
    )
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["generated_count"] == 0
    assert body2["skipped_duplicates_count"] == body1["generated_count"]


def test_missing_or_empty_prediction_data_handled_safely(operator_client: TestClient) -> None:
    resp = operator_client.post(
        "/api/v1/alerts/generate-from-prediction",
        json={"horizon_hours": 48, "min_severity": "High"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["generated_count"] == 0
    assert data["evaluated_zones_count"] == 0
    assert data["prediction_available"] is True

    # Simulate unexpected failure inside conflict prediction service
    with patch(
        "app.services.alert_decision_engine.generate_conflict_forecast",
        side_effect=RuntimeError("Forecast engine temporarily unavailable"),
    ):
        err_resp = operator_client.post(
            "/api/v1/alerts/generate-from-prediction",
            json={"horizon_hours": 24, "min_severity": "High"},
        )
        assert err_resp.status_code == 200
        err_data = err_resp.json()
        assert err_data["prediction_available"] is False
        assert err_data["generated_count"] == 0


def test_lifecycle_transitions_rbac_audit_and_invalid_transition_rejection(
    operator_client: TestClient,
    reviewer_client: TestClient,
    db_session: Session,
) -> None:
    _zone, officer = _seed_high_risk_prediction_world(db_session)

    # Create alert via prediction engine
    gen = operator_client.post(
        "/api/v1/alerts/generate-from-prediction",
        json={"horizon_hours": 24, "min_severity": "High"},
    )
    alert_id = gen.json()["generated_alerts"][0]["id"]

    # Invalid direct jump New -> Resolved must be rejected (HTTP 409)
    bad_jump = operator_client.post(
        f"/api/v1/alerts/{alert_id}/transition",
        json={"target_status": "Resolved", "note": "Skipping ack"},
    )
    assert bad_jump.status_code == 409

    # Valid transition: Operator acknowledges alert (New -> Acknowledged)
    ack = operator_client.post(
        f"/api/v1/alerts/{alert_id}/acknowledge",
        json={"note": "Verified alert details at range desk."},
    )
    assert ack.status_code == 200
    assert ack.json()["lifecycle_status"] == "Acknowledged"
    assert ack.json()["acknowledged"] is True

    # RBAC check: Operator cannot assign officer (403) or dismiss alert (403)
    op_assign = operator_client.post(
        f"/api/v1/alerts/{alert_id}/assign",
        json={"officer_id": str(officer.id)},
    )
    assert op_assign.status_code == 403

    op_dismiss = operator_client.post(
        f"/api/v1/alerts/{alert_id}/transition",
        json={"target_status": "Dismissed", "note": "Unauthorized dismiss attempt"},
    )
    assert op_dismiss.status_code == 403

    # Reviewer assigns officer (Acknowledged -> Assigned)
    rev_assign = reviewer_client.post(
        f"/api/v1/alerts/{alert_id}/assign",
        json={"officer_id": str(officer.id), "note": "Assigning range duty officer."},
    )
    assert rev_assign.status_code == 200
    assert rev_assign.json()["lifecycle_status"] == "Assigned"
    assert rev_assign.json()["assigned_officer_id"] == str(officer.id)
    assert rev_assign.json()["assigned_officer"] == officer.name

    # Assigned -> In Progress -> Resolved
    in_prog = operator_client.post(
        f"/api/v1/alerts/{alert_id}/transition",
        json={"target_status": "In Progress", "note": "Field verification underway."},
    )
    assert in_prog.status_code == 200
    assert in_prog.json()["lifecycle_status"] == "In Progress"

    resolved = operator_client.post(
        f"/api/v1/alerts/{alert_id}/transition",
        json={"target_status": "Resolved", "note": "Corridor verified clear."},
    )
    assert resolved.status_code == 200
    assert resolved.json()["lifecycle_status"] == "Resolved"
    assert resolved.json()["resolved_by"] is not None

    # Terminal state protection: Resolved -> In Progress must be rejected (409)
    post_terminal = reviewer_client.post(
        f"/api/v1/alerts/{alert_id}/transition",
        json={"target_status": "In Progress"},
    )
    assert post_terminal.status_code == 409

    # Audit history completeness check
    detail = operator_client.get(f"/api/v1/alerts/{alert_id}/detail")
    assert detail.status_code == 200
    actions = [entry["action"] for entry in detail.json()["audit_logs"]]
    assert "generated_from_prediction" in actions
    assert "acknowledged" in actions
    assert "assigned" in actions
    assert "in_progress" in actions
    assert "resolved" in actions


def test_notification_deduplication_unconfigured_and_failure_recording(
    reviewer_client: TestClient,
    db_session: Session,
) -> None:
    _zone, officer = _seed_high_risk_prediction_world(db_session)
    alert = Alert(
        title="Notification Dedup Test Alert",
        message="Advisory test alert.",
        severity="High",
        species="Bengal Tiger",
        affected_village="Dudhwa Buffer Village",
        district="Dudhwa Division",
        forest_range="Gauriphanta Range",
        latitude=28.502,
        longitude=80.652,
        geom=make_point_geom(28.502, 80.652, is_postgres_backend(db_session)),
        alert_time="2026-12-09 10:00 UTC",
        triggered_at=datetime.now(timezone.utc),
        acknowledged=False,
        response_status="Pending Dispatch",
        lifecycle_status="New",
        source_type="manual",
        assigned_officer_id=officer.id,
        assigned_officer=officer.name,
    )
    db_session.add(alert)
    db_session.commit()
    db_session.refresh(alert)

    # First dispatch: in_app delivers, whatsapp & sms are honestly disabled
    r1 = reviewer_client.post(
        f"/api/v1/alerts/{alert.id}/notify",
        json={"channels": ["in_app", "whatsapp", "sms"], "officer_ids": [str(officer.id)]},
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["dispatched_count"] == 1
    assert d1["unconfigured_count"] == 2
    assert d1["failed_count"] == 0

    # Immediate duplicate dispatch must be deduplicated
    r2 = reviewer_client.post(
        f"/api/v1/alerts/{alert.id}/notify",
        json={"channels": ["in_app", "whatsapp", "sms"], "officer_ids": [str(officer.id)]},
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["dispatched_count"] == 0
    assert d2["skipped_duplicates_count"] == 3

    # Provider failure handling when configured URL fails SSRF/network check
    failing_settings: Settings = make_test_settings(
        whatsapp_provider_enabled=True,
        whatsapp_api_url="http://127.0.0.1:9999/unsafe",  # Blocked by HTTPS/loopback guard
        whatsapp_api_token="test-token-value",
    )
    fail_result = dispatch_alert_notifications(
        db_session,
        alert=alert,
        channels=["whatsapp"],
        officer_ids=[officer.id],
        force_retry_failed=True,
        settings=failing_settings,
    )
    db_session.commit()
    assert fail_result["failed_count"] == 1
    assert fail_result["deliveries"][0].status == "failed"
    assert fail_result["deliveries"][0].error_code == "invalid_provider_url"


def test_authentication_required_and_existing_alert_patrol_regression(
    anon_client: TestClient,
    client: TestClient,
    db_session: Session,
) -> None:
    # Unauthenticated requests must be rejected with 401 across all alert & notification routes
    assert anon_client.get("/api/v1/alerts").status_code == 401
    assert anon_client.get("/api/v1/alerts/summary").status_code == 401
    assert anon_client.get("/api/v1/alerts/notifications/status").status_code == 401
    assert anon_client.get("/api/v1/alerts/notifications/in-app").status_code == 401
    assert anon_client.post("/api/v1/alerts/generate-from-prediction", json={"horizon_hours": 24}).status_code == 401

    # Existing Alert CRUD (POST -> GET -> PUT -> DELETE) still works seamlessly
    create_resp = client.post(
        "/api/v1/alerts",
        json={
            "title": "Regression Test Alert",
            "message": "Manual corridor advisory.",
            "severity": "Medium",
            "species": "Asian Elephant",
            "affected_village": "Katerniaghat Village",
            "district": "Katerniaghat Division",
            "latitude": 28.33,
            "longitude": 81.12,
            "response_status": "Pending Dispatch",
        },
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    assert created["lifecycle_status"] == "New"

    # Unauthenticated lifecycle & notification mutations on an existing alert must also return 401
    alert_id = created["id"]
    assert anon_client.get(f"/api/v1/alerts/{alert_id}/detail").status_code == 401
    assert anon_client.post(f"/api/v1/alerts/{alert_id}/acknowledge").status_code == 401
    assert (
        anon_client.post(
            f"/api/v1/alerts/{alert_id}/assign",
            json={"officer_id": str(uuid.uuid4())},
        ).status_code
        == 401
    )
    assert (
        anon_client.post(
            f"/api/v1/alerts/{alert_id}/transition",
            json={"target_status": "Acknowledged"},
        ).status_code
        == 401
    )
    assert (
        anon_client.post(
            f"/api/v1/alerts/{alert_id}/notify",
            json={"channels": ["in_app"]},
        ).status_code
        == 401
    )

    # Audit log created on POST
    logs = list(
        db_session.scalars(
            select(AlertAuditLog).where(AlertAuditLog.alert_id == uuid.UUID(created["id"]))
        ).all()
    )
    assert len(logs) == 1
    assert logs[0].action == "created"

    # Existing Patrols API unaffected
    patrols_resp = client.get("/api/v1/patrols")
    assert patrols_resp.status_code == 200
    assert "items" in patrols_resp.json()

    del_resp = client.delete(f"/api/v1/alerts/{created['id']}")
    assert del_resp.status_code == 200


def test_alembic_migration_0012_and_0013_upgrade_downgrade_on_sqlite(
    tmp_path,
    monkeypatch,
) -> None:
    """Verify migrations 0012, 0013, and 0014 upgrade & downgrade cleanly on SQLite while preserving data."""
    from pathlib import Path

    from alembic import command as alembic_command
    from alembic.config import Config as AlembicConfig
    from sqlalchemy import create_engine, inspect, text

    from app.core.config import get_settings

    db_path = tmp_path / "alembic_0012_0013_test.db"
    db_url = f"sqlite:///{db_path}"
    backend_dir = Path(__file__).resolve().parents[1]

    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()

    cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    alert_id = str(uuid.uuid4())
    try:
        alembic_command.upgrade(cfg, "0011_movement_conflict")

        # Seed a pre-0012 alert row to prove non-destructive upgrade, backfill, and downgrade
        eng_pre = create_engine(db_url, future=True)
        with eng_pre.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO alerts (
                        id, title, message, severity, species, affected_village,
                        district, latitude, longitude, geom, alert_time, triggered_at,
                        acknowledged, response_status, created_at, updated_at, is_demo
                    ) VALUES (
                        :id, 'Pre-0012 Elephant Alert', 'Legacy alert row', 'High',
                        'Asian Elephant', 'Mangala', 'Bandipur Division',
                        11.664, 76.629, 'POINT(76.629 11.664)', '2026-12-09 10:00 UTC',
                        '2026-12-09 10:00:00', 1, 'Pending Dispatch',
                        '2026-12-09 10:00:00', '2026-12-09 10:00:00', 0
                    )
                    """
                ),
                {"id": alert_id},
            )
        eng_pre.dispose()

        # Upgrade through 0012 -> 0013 -> 0014 (head)
        alembic_command.upgrade(cfg, "head")

        eng_up = create_engine(db_url, future=True)
        insp_up = inspect(eng_up)
        alert_cols = {c["name"] for c in insp_up.get_columns("alerts")}
        assert {"risk_zone_id", "assigned_officer_id", "lifecycle_status", "dedup_key"}.issubset(
            alert_cols
        )
        delivery_cols = {c["name"] for c in insp_up.get_columns("alert_delivery_attempts")}
        assert {"recipient_user_id", "provider_name", "dedup_key"}.issubset(delivery_cols)
        incident_cols = {c["name"] for c in insp_up.get_columns("incidents")}
        assert {"verified_by_user_id", "import_batch_id", "submitted_by_user_id"}.issubset(
            incident_cols
        )
        sighting_cols = {c["name"] for c in insp_up.get_columns("sightings")}
        assert {"verified_by_user_id", "import_batch_id", "submitted_by_user_id"}.issubset(
            sighting_cols
        )
        assert "alert_audit_logs" in set(insp_up.get_table_names())
        assert "hotspot_zones" in set(insp_up.get_table_names())

        with eng_up.connect() as conn:
            lifecycle = conn.execute(
                text("SELECT lifecycle_status FROM alerts WHERE id = :id"),
                {"id": alert_id},
            ).scalar_one()
            assert lifecycle == "Acknowledged"
        eng_up.dispose()

        # Downgrade safely back to 0011 while preserving the pre-existing alert row
        alembic_command.downgrade(cfg, "0011_movement_conflict")

        eng_down = create_engine(db_url, future=True)
        insp_down = inspect(eng_down)
        assert "alert_audit_logs" not in set(insp_down.get_table_names())
        assert "data_import_batches" not in set(insp_down.get_table_names())
        assert "hotspot_zones" not in set(insp_down.get_table_names())
        alert_cols_down = {c["name"] for c in insp_down.get_columns("alerts")}
        assert "risk_zone_id" not in alert_cols_down
        assert "assigned_officer_id" not in alert_cols_down
        with eng_down.connect() as conn:
            preserved_title = conn.execute(
                text("SELECT title FROM alerts WHERE id = :id"),
                {"id": alert_id},
            ).scalar_one()
            assert preserved_title == "Pre-0012 Elephant Alert"
        eng_down.dispose()
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        get_settings.cache_clear()
