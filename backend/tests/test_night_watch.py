"""Full FastAPI + SQLAlchemy + Alembic + RBAC integration test suite for WICPS Night Watch (Part 1).

Run on Python 3.12 / backend virtualenv with:
    APP_ENV=test python -m pytest -vv --tb=short tests/test_night_watch.py
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid
from zoneinfo import ZoneInfo

from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, func, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import Base, is_postgres_backend
from app.core.security import create_access_token
from app.models import (
    Alert,
    AlertAuditLog,
    AlertDeliveryAttempt,
    NightWatchEventRecord,
    NightWatchScheduleAuditLog,
    RiskZone,
    Village,
)
from app.services.night_watch_service import (
    create_night_watch_event_record,
    process_night_watch_event_record,
)
from app.services.night_watch_tasks import (
    execute_night_watch_event_task,
    recover_failed_night_watch_events,
)
from app.services.spatial import make_point_geom, make_polygon_geom
from tests.conftest import make_test_settings

IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc


def _range_headers(
    settings: Settings,
    *,
    role: str = "operator",
    forest_ranges: list[str] | None = None,
    subject: str = "range-officer@wicps.test",
) -> dict[str, str]:
    token = create_access_token(
        subject=subject,
        email=subject,
        display_name="Range Officer",
        role=role,
        settings=settings,
        forest_ranges=forest_ranges,
    )
    return {"Authorization": f"Bearer {token}"}


def _seed_zone_and_village(
    db: Session,
    *,
    name: str = "Mangala Restricted Corridor",
    forest_range: str = "Gundlupet",
    district: str = "Chamarajanagar",
    risk_level: str = "High",
    risk_score: int = 82,
) -> tuple[RiskZone, Village]:
    """Create valid Village and RiskZone rows using WICPS's PortableGeometry helpers."""
    use_postgis = is_postgres_backend(db)
    village_lat = 11.681
    village_lng = 76.641
    poly_coords = [
        [11.65, 76.60],
        [11.65, 76.68],
        [11.72, 76.68],
        [11.72, 76.60],
        [11.65, 76.60],
    ]

    village = Village(
        name=f"Village {name[:18]}",
        district=district,
        forest_range=forest_range,
        population=920,
        households=210,
        forest_distance_km=0.4,
        latitude=village_lat,
        longitude=village_lng,
        geom=make_point_geom(village_lat, village_lng, use_postgis),
        risk_level=risk_level,
        risk_score=risk_score,
        active_solar_fence=True,
        fence_status="Breached",
        assigned_rrt=f"{forest_range} RRT-1",
        emergency_contact="+91-8229-236000",
        is_demo=False,
    )
    db.add(village)
    db.flush()

    zone = RiskZone(
        name=name,
        district=district,
        forest_range=forest_range,
        village_id=village.id,
        risk_level=risk_level,
        risk_score=risk_score,
        dominant_species="Elephant",
        center_lat=11.68,
        center_lng=76.64,
        polygon_coordinates=poly_coords,
        geom=make_polygon_geom(poly_coords, use_postgis),
        primary_risk_factor="Nocturnal elephant and carnivore corridor near settlement boundary",
        is_demo=False,
    )
    db.add(zone)
    db.commit()
    db.refresh(zone)
    db.refresh(village)
    return zone, village


def test_night_watch_active_window_creates_unified_alert_and_audit_without_whatsapp(
    client: TestClient,
    db_session: Session,
) -> None:
    zone, _village = _seed_zone_and_village(db_session)
    event_ts = datetime(2025, 11, 16, 1, 30, 0, tzinfo=IST)

    resp = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "source_id": "cam-01",
            "detection_id": "det-001",
            "event_category": "TIGER_MOVEMENT",
            "species": "Tiger",
            "event_timestamp": event_ts.isoformat(),
            "latitude": 11.6805,
            "longitude": 76.6405,
            "confidence_score": 0.91,
            "evidence_ref": "/api/v1/cctv/events/demo/snapshot",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["processing_status"] == "alert_created"
    assert body["risk_category"] == "Critical"
    assert body["risk_zone_id"] == str(zone.id)
    assert body["alert_id"] is not None
    assert body["notification_ready"] is True
    assert body["notification_payload_json"]["dispatch_status"] == "notification_ready_part2_pending"

    # Verify alert lives in existing `alerts` table and appears in existing /api/v1/alerts
    alert_id = uuid.UUID(body["alert_id"])
    alert = db_session.get(Alert, alert_id)
    assert alert is not None
    assert alert.source_type == "night_watch"
    assert alert.is_heuristic_score is True

    # Audit log recorded in existing `alert_audit_logs`
    audits = list(
        db_session.scalars(select(AlertAuditLog).where(AlertAuditLog.alert_id == alert_id)).all()
    )
    assert any(a.action == "generated_from_night_watch" for a in audits)

    # Strictly NO WhatsApp or SMS delivery attempts in Part 1
    deliveries = list(
        db_session.scalars(
            select(AlertDeliveryAttempt).where(AlertDeliveryAttempt.alert_id == alert_id)
        ).all()
    )
    assert all(d.channel == "in_app" for d in deliveries)

    # Existing /api/v1/alerts and /api/v1/night-watch/alerts both expose the alert
    existing_alerts_resp = client.get("/api/v1/alerts", params={"source_type": "night_watch"})
    assert existing_alerts_resp.status_code == 200
    assert any(a["id"] == str(alert_id) for a in existing_alerts_resp.json()["items"])

    nw_detail_resp = client.get(f"/api/v1/night-watch/alerts/{alert_id}")
    assert nw_detail_resp.status_code == 200
    assert nw_detail_resp.json()["alert"]["id"] == str(alert_id)


def test_outside_schedule_and_exact_boundary_times_and_delayed_ingestion(
    client: TestClient,
    db_session: Session,
) -> None:
    _seed_zone_and_village(db_session)

    # 1. Outside active window (14:00 IST) -> logged as outside_schedule, NO alert
    r_day = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "species": "Elephant",
            "event_timestamp": datetime(2025, 11, 16, 14, 0, 0, tzinfo=IST).isoformat(),
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.88,
        },
    )
    assert r_day.status_code == 201
    assert r_day.json()["processing_status"] == "outside_schedule"
    assert r_day.json()["alert_id"] is None

    # 2. Exact boundary 06:00:00 IST -> exclusive end -> outside_schedule
    r_6am = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "species": "Elephant",
            "event_timestamp": datetime(2025, 11, 16, 6, 0, 0, tzinfo=IST).isoformat(),
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.88,
        },
    )
    assert r_6am.status_code == 201
    assert r_6am.json()["processing_status"] == "outside_schedule"

    # 3. Exact boundary 23:00:00 IST (sent as 17:30:00Z UTC) -> inclusive start -> alert_created
    r_11pm = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "species": "Elephant",
            "event_timestamp": datetime(2025, 11, 15, 17, 30, 0, tzinfo=UTC).isoformat(),
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.88,
        },
    )
    assert r_11pm.status_code == 201
    assert r_11pm.json()["processing_status"] == "alert_created"

    # 4. Delayed processing: event occurred at 02:00 IST, processed at 07:30 IST -> MUST trigger
    rec, _ = create_night_watch_event_record(
        db_session,
        {
            "source_type": "live_cctv",
            "event_category": "LEOPARD_MOVEMENT",
            "species": "Leopard",
            "event_timestamp": datetime(2025, 11, 17, 2, 0, 0, tzinfo=IST),
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.85,
        },
    )
    db_session.commit()
    processed = process_night_watch_event_record(
        db_session,
        rec.id,
        now_utc=datetime(2025, 11, 17, 7, 30, 0, tzinfo=IST).astimezone(UTC),
    )
    assert processed.processing_status == "alert_created"
    assert processed.alert_id is not None


def test_schedule_crud_audit_logs_and_override_behavior(
    client: TestClient,
    db_session: Session,
) -> None:
    _seed_zone_and_village(db_session)

    # Create global schedule with daytime force_active override (historical past date)
    create_resp = client.post(
        "/api/v1/night-watch/schedules",
        json={
            "name": "Bandipur Night Watch Primary",
            "scope_type": "global",
            "start_time": "23:00",
            "end_time": "06:00",
            "timezone_name": "Asia/Kolkata",
            "day_type": "all",
            "enabled": True,
            "overrides": [
                {
                    "mode": "force_active",
                    "reason": "Daytime elephant herd corridor emergency",
                    "start_at": "2025-11-20T13:00:00+05:30",
                    "end_at": "2025-11-20T16:00:00+05:30",
                    "enabled": True,
                }
            ],
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    sched_id = create_resp.json()["id"]

    # Event at 14:30 IST on 2025-11-20 triggers due to temporary override
    ev_resp = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "species": "Elephant",
            "event_timestamp": "2025-11-20T14:30:00+05:30",
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.90,
        },
    )
    assert ev_resp.status_code == 201
    assert ev_resp.json()["processing_status"] == "alert_created"

    # Toggle schedule off -> audit log records action='toggled'
    patch_resp = client.patch(
        f"/api/v1/night-watch/schedules/{sched_id}",
        json={"enabled": False, "audit_note": "Temporarily paused for sensor calibration"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["enabled"] is False

    logs_resp = client.get(f"/api/v1/night-watch/schedules/{sched_id}/audit-logs")
    assert logs_resp.status_code == 200
    actions = [item["action"] for item in logs_resp.json()]
    assert "created" in actions
    assert "toggled" in actions
    audit_count = int(db_session.scalar(select(func.count(NightWatchScheduleAuditLog.id))) or 0)
    assert audit_count >= 2


def test_zone_deactivation_validation_rejections_and_dedup_cooldown_bypass(
    client: TestClient,
    db_session: Session,
) -> None:
    zone, _ = _seed_zone_and_village(db_session)

    # 1. Invalid coordinates (0, 0), missing timestamp, low confidence, native fire fabrication -> rejected
    bad_payloads = [
        {
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "event_timestamp": "2025-11-16T01:00:00+05:30",
            "latitude": 0.0,
            "longitude": 0.0,
            "confidence_score": 0.9,
        },
        {
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.9,
        },
        {
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "event_timestamp": "2025-11-16T01:05:00+05:30",
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.20,
        },
        {
            "source_type": "live_cctv",
            "event_category": "FIRE_DETECTION",
            "event_timestamp": "2025-11-16T01:06:00+05:30",
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.95,
        },
    ]
    for payload in bad_payloads:
        r = client.post("/api/v1/night-watch/events/ingest", json=payload)
        assert r.status_code == 201, r.text
        assert r.json()["processing_status"] == "rejected"
        assert r.json()["rejection_reason"]

    # 2. First High event creates alert; identical bucket event suppressed_duplicate;
    #    12m later same severity suppressed_cooldown; Critical escalation bypasses cooldown
    t0 = datetime(2025, 11, 16, 1, 10, 0, tzinfo=IST)
    r1 = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "species": "Elephant",
            "event_timestamp": t0.isoformat(),
            "latitude": 11.66,
            "longitude": 76.62,
            "confidence_score": 0.55,
        },
    )
    assert r1.status_code == 201
    assert r1.json()["processing_status"] == "alert_created"
    assert r1.json()["risk_category"] == "High"

    # Same 10-min bucket -> duplicate
    r_dup = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "species": "Elephant",
            "event_timestamp": (t0 + timedelta(minutes=2)).isoformat(),
            "latitude": 11.66,
            "longitude": 76.62,
            "confidence_score": 0.55,
        },
    )
    assert r_dup.json()["processing_status"] == "suppressed_duplicate"

    # 12 minutes later (new bucket, inside 30m cooldown, same High severity) -> cooldown
    r_cool = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "species": "Elephant",
            "event_timestamp": (t0 + timedelta(minutes=12)).isoformat(),
            "latitude": 11.66,
            "longitude": 76.62,
            "confidence_score": 0.55,
        },
    )
    assert r_cool.json()["processing_status"] == "suppressed_cooldown"

    # 22 minutes later (new bucket, inside 30m cooldown, Critical escalation right at village) -> BYPASS!
    r_bypass = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "ELEPHANT_MOVEMENT",
            "species": "Elephant",
            "event_timestamp": (t0 + timedelta(minutes=22)).isoformat(),
            "latitude": 11.6805,
            "longitude": 76.6405,
            "confidence_score": 0.93,
        },
    )
    assert r_bypass.json()["processing_status"] == "alert_created"
    assert r_bypass.json()["risk_category"] == "Critical"

    # Deactivate zone -> subsequent events return zone_inactive
    cfg_resp = client.patch(
        f"/api/v1/night-watch/zones/{zone.id}/configuration",
        json={"monitoring_enabled": False},
    )
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["monitoring_enabled"] is False

    r_inact = client.post(
        "/api/v1/night-watch/events/ingest",
        json={
            "source_type": "live_cctv",
            "event_category": "TIGER_MOVEMENT",
            "species": "Tiger",
            "event_timestamp": (t0 + timedelta(minutes=45)).isoformat(),
            "latitude": 11.68,
            "longitude": 76.64,
            "confidence_score": 0.92,
        },
    )
    assert r_inact.json()["processing_status"] == "zone_inactive"


def test_range_level_rbac_blocks_unauthorized_zone_and_schedule_access(
    anon_client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    zone_bandipur, _ = _seed_zone_and_village(
        db_session, name="Bandipur Core", forest_range="Bandipur"
    )
    zone_gundlupet, _ = _seed_zone_and_village(
        db_session, name="Gundlupet Edge", forest_range="Gundlupet"
    )

    # Unauthenticated -> 401
    assert anon_client.get("/api/v1/night-watch/status").status_code == 401

    # Operator scoped strictly to Gundlupet
    gund_op = _range_headers(test_settings, role="operator", forest_ranges=["Gundlupet"])
    # Reviewer scoped strictly to Gundlupet
    gund_rev = _range_headers(test_settings, role="reviewer", forest_ranges=["Gundlupet"])

    # Operator cannot modify schedules/zones (requires reviewer)
    assert (
        anon_client.patch(
            f"/api/v1/night-watch/zones/{zone_gundlupet.id}/configuration",
            json={"cooldown_minutes": 15},
            headers=gund_op,
        ).status_code
        == 403
    )

    # Reviewer scoped to Gundlupet CAN configure Gundlupet zone, CANNOT configure Bandipur zone
    ok_resp = anon_client.patch(
        f"/api/v1/night-watch/zones/{zone_gundlupet.id}/configuration",
        json={"cooldown_minutes": 15},
        headers=gund_rev,
    )
    assert ok_resp.status_code == 200

    forbid_resp = anon_client.patch(
        f"/api/v1/night-watch/zones/{zone_bandipur.id}/configuration",
        json={"cooldown_minutes": 15},
        headers=gund_rev,
    )
    assert forbid_resp.status_code == 403

    # Reviewer scoped to Gundlupet CANNOT create global schedule (403)
    global_forbid = anon_client.post(
        "/api/v1/night-watch/schedules",
        json={"name": "Unauthorized Global", "scope_type": "global"},
        headers=gund_rev,
    )
    assert global_forbid.status_code == 403

    # Zone listing for Gundlupet operator ONLY returns Gundlupet zones
    zones_resp = anon_client.get("/api/v1/night-watch/zones", headers=gund_op)
    assert zones_resp.status_code == 200
    returned_ranges = {z["forest_range"] for z in zones_resp.json()}
    assert returned_ranges == {"Gundlupet"}


def test_concurrent_event_processing_creates_single_alert(tmp_path: Path) -> None:
    db_file = tmp_path / "nw_concurrent.sqlite"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 30},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    with SessionFactory() as db:
        _seed_zone_and_village(db)

    ts = datetime(2025, 11, 16, 2, 15, 0, tzinfo=IST)
    event_ids: list[uuid.UUID] = []
    with SessionFactory() as db:
        for idx in range(6):
            rec, _ = create_night_watch_event_record(
                db,
                {
                    "source_type": "live_cctv",
                    "source_id": "cam-concurrent",
                    "detection_id": f"det-c-{idx}",
                    "event_category": "TIGER_MOVEMENT",
                    "species": "Tiger",
                    "event_timestamp": ts + timedelta(seconds=idx * 5),
                    "latitude": 11.6805,
                    "longitude": 76.6405,
                    "confidence_score": 0.92,
                },
            )
            event_ids.append(rec.id)
        db.commit()

    def _run_one(eid: uuid.UUID) -> str:
        with SessionFactory() as local_db:
            out = process_night_watch_event_record(local_db, eid, settings=make_test_settings())
            return out.processing_status

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(_run_one, event_ids))

    with SessionFactory() as db:
        alerts = list(db.scalars(select(Alert).where(Alert.source_type == "night_watch")).all())
        assert len(alerts) == 1
        assert statuses.count("alert_created") == 1
    engine.dispose()


def test_failed_task_recovery_and_dead_letter_transition(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "nw_retry.sqlite"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    cfg = make_test_settings(night_watch_task_max_retries=2, night_watch_task_retry_backoff_seconds=1)

    with SessionFactory() as db:
        rec, _ = create_night_watch_event_record(
            db,
            {
                "source_type": "live_cctv",
                "event_category": "TIGER_MOVEMENT",
                "species": "Tiger",
                "event_timestamp": datetime(2025, 11, 16, 2, 0, 0, tzinfo=IST),
                "latitude": 11.68,
                "longitude": 76.64,
                "confidence_score": 0.90,
            },
            settings=cfg,
        )
        db.commit()
        event_id = rec.id

    import app.services.night_watch_tasks as nw_tasks

    def _boom(*_args, **_kwargs):
        raise RuntimeError("Simulated transient DB outage")

    monkeypatch.setattr(nw_tasks, "process_night_watch_event_record", _boom)

    # Attempt 1 fails -> status='failed', retry_count=1, next_retry_at set
    with pytest.raises(RuntimeError):
        execute_night_watch_event_task(event_id, session_factory=SessionFactory, settings=cfg)

    with SessionFactory() as db:
        row = db.get(NightWatchEventRecord, event_id)
        assert row is not None
        assert row.processing_status == "failed"
        assert row.retry_count == 1
        assert row.next_retry_at is not None

    # Recovery after backoff window hits attempt 2 == max_retries -> transitions to 'dead_letter'
    summary = recover_failed_night_watch_events(
        session_factory=SessionFactory,
        settings=cfg,
        now_utc=datetime.now(UTC) + timedelta(minutes=5),
    )
    assert summary["scanned"] == 1
    assert summary["dead_lettered"] == 1

    with SessionFactory() as db:
        row = db.get(NightWatchEventRecord, event_id)
        assert row is not None
        assert row.processing_status == "dead_letter"
        assert row.retry_count == 2
    engine.dispose()


def test_alembic_0016_night_watch_migration_sqlite_upgrade_and_downgrade(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "alembic_nw_test.sqlite"
    backend_dir = Path(__file__).resolve().parents[1]
    sqlite_url = f"sqlite:///{db_file}"

    # Match WICPS's alembic/env.py URL resolution precedence (DATABASE_URL env overrides Settings)
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("DATABASE_URL", sqlite_url)
    get_settings.cache_clear()

    alembic_cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", sqlite_url)

    try:
        # 1. Verify Alembic script directory discovers revision 0016 chained cleanly from 0015
        # and current head 0018 chains downstream cleanly
        script_dir = ScriptDirectory.from_config(alembic_cfg)
        assert script_dir.get_heads() == ["0018_fine_grained_taxonomy"]
        rev_0016 = script_dir.get_revision("0016_night_watch_foundation")
        assert rev_0016 is not None
        assert rev_0016.down_revision == "0015_video_job_lifecycle"

        # 2. Upgrade from empty SQLite DB specifically to revision 0016 (0001..0016)
        command.upgrade(alembic_cfg, "0016_night_watch_foundation")

        engine_up = create_engine(sqlite_url, future=True)
        try:
            insp_up = inspect(engine_up)
            tables_after_up = set(insp_up.get_table_names())
            expected_nw_tables = {
                "night_watch_schedules",
                "night_watch_schedule_audit_logs",
                "night_watch_zone_configs",
                "night_watch_event_records",
            }
            assert expected_nw_tables.issubset(tables_after_up)
            assert {"alerts", "risk_zones", "villages", "video_detection_jobs"}.issubset(
                tables_after_up
            )

            # Verify expected indexes introduced by migration 0016
            sched_indexes = {idx["name"] for idx in insp_up.get_indexes("night_watch_schedules")}
            assert {
                "ix_nw_schedules_scope_enabled",
                "ix_nw_schedules_range_enabled",
                "ix_nw_schedules_zone_enabled",
            }.issubset(sched_indexes)

            audit_indexes = {
                idx["name"] for idx in insp_up.get_indexes("night_watch_schedule_audit_logs")
            }
            assert "ix_nw_sched_audit_schedule_created" in audit_indexes

            zone_cfg_indexes = {
                idx["name"] for idx in insp_up.get_indexes("night_watch_zone_configs")
            }
            assert "ix_nw_zone_cfg_enabled_restricted" in zone_cfg_indexes

            event_indexes = {
                idx["name"] for idx in insp_up.get_indexes("night_watch_event_records")
            }
            assert {
                "ix_nw_events_status_ts",
                "ix_nw_events_zone_cat_ts",
                "ix_nw_events_range_ts",
                "ix_nw_events_fingerprint",
                "ix_nw_events_retry_queue",
                "ix_nw_events_alert_id",
            }.issubset(event_indexes)

            with engine_up.connect() as conn:
                ver_up = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                assert ver_up == "0016_night_watch_foundation"
        finally:
            engine_up.dispose()

        # 3. Downgrade strictly one revision (0016 -> 0015): removes ONLY Night Watch objects
        command.downgrade(alembic_cfg, "0015_video_job_lifecycle")

        engine_down = create_engine(sqlite_url, future=True)
        try:
            tables_after_down = set(inspect(engine_down).get_table_names())
            assert "night_watch_event_records" not in tables_after_down
            assert "night_watch_zone_configs" not in tables_after_down
            assert "night_watch_schedule_audit_logs" not in tables_after_down
            assert "night_watch_schedules" not in tables_after_down
            # Existing pre-0016 WICPS tables MUST remain intact
            assert {"alerts", "risk_zones", "villages", "video_detection_jobs"}.issubset(
                tables_after_down
            )
            with engine_down.connect() as conn:
                ver_down = conn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                assert ver_down == "0015_video_job_lifecycle"
        finally:
            engine_down.dispose()

        # 4. Re-upgrade cleanly back to 0016 (and verify full head chain still upgrades cleanly)
        command.upgrade(alembic_cfg, "0016_night_watch_foundation")

        engine_reup = create_engine(sqlite_url, future=True)
        try:
            tables_re_up = set(inspect(engine_reup).get_table_names())
            assert {
                "night_watch_schedules",
                "night_watch_schedule_audit_logs",
                "night_watch_zone_configs",
                "night_watch_event_records",
            }.issubset(tables_re_up)
            with engine_reup.connect() as conn:
                ver_reup = conn.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
                assert ver_reup == "0016_night_watch_foundation"
        finally:
            engine_reup.dispose()
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("ENVIRONMENT", raising=False)
        get_settings.cache_clear()
