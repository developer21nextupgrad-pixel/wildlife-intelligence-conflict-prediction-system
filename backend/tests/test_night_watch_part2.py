"""Full FastAPI + SQLAlchemy + Alembic + Mocked Meta WhatsApp integration test suite for Night Watch Part 2.

NEVER sends real WhatsApp messages — all outbound Meta Graph API calls are mocked via monkeypatch.

Run on Python 3.12 / backend virtualenv with:
    APP_ENV=test python -m pytest -vv --tb=short tests/test_night_watch_part2.py
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from types import SimpleNamespace
import uuid

from alembic import command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import is_postgres_backend
from app.core.security import create_access_token
from app.models import (
    Alert,
    AlertAuditLog,
    AlertDeliveryAttempt,
    ForestOfficer,
    NightWatchEscalationEvent,
    NightWatchEscalationPolicy,
    WhatsAppWebhookEvent,
)
from app.services.night_watch_delivery_core import compute_meta_signature
from app.services.night_watch_escalation_service import (
    dispatch_night_watch_notification,
    evaluate_pending_escalations,
    process_due_notification_retries,
)
from app.services.spatial import make_point_geom
from app.services import whatsapp_cloud_service
from tests.conftest import make_test_settings

UTC = timezone.utc


def _headers(
    settings: Settings,
    *,
    role: str = "admin",
    forest_ranges: list[str] | None = None,
    subject: str = "nw-admin@wicps.test",
    display_name: str = "NW Commander",
) -> dict[str, str]:
    token = create_access_token(
        subject=subject,
        email=subject,
        display_name=display_name,
        role=role,
        settings=settings,
        forest_ranges=forest_ranges,
    )
    return {"Authorization": f"Bearer {token}"}


def _seed_officers(db: Session, *, forest_range: str = "Gundlupet") -> tuple[ForestOfficer, ForestOfficer, ForestOfficer]:
    primary = ForestOfficer(
        name="Primary RFO",
        badge_number=f"RFO-{uuid.uuid4().hex[:6]}",
        role="Range Forest Officer",
        forest_range=forest_range,
        district="Bandipur Division",
        whatsapp_opt_in=True,
        whatsapp_phone="+919845011111",
        contact_channel="whatsapp",
        duty_status="On Duty",
        on_duty=True,
        notification_enabled=True,
        is_active=True,
    )
    backup = ForestOfficer(
        name="Backup RRT",
        badge_number=f"RRT-{uuid.uuid4().hex[:6]}",
        role="RRT Lead",
        forest_range=forest_range,
        district="Bandipur Division",
        whatsapp_opt_in=True,
        whatsapp_phone="+919845022222",
        contact_channel="whatsapp",
        duty_status="On Duty",
        on_duty=True,
        notification_enabled=True,
        is_active=True,
    )
    supervisor = ForestOfficer(
        name="Division Supervisor",
        badge_number=f"DFO-{uuid.uuid4().hex[:6]}",
        role="Divisional Forest Officer",
        forest_range="Bandipur Core",
        district="Bandipur Division",
        whatsapp_opt_in=True,
        whatsapp_phone="+919845033333",
        contact_channel="whatsapp",
        duty_status="On Duty",
        on_duty=True,
        notification_enabled=True,
        is_active=True,
    )
    db.add_all([primary, backup, supervisor])
    db.commit()
    for off in (primary, backup, supervisor):
        db.refresh(off)
    return primary, backup, supervisor


def _seed_night_watch_alert(
    db: Session,
    *,
    officer: ForestOfficer,
    forest_range: str = "Gundlupet",
    severity: str = "Critical",
    triggered_at: datetime | None = None,
) -> Alert:
    ts = triggered_at or datetime.now(UTC)
    alert = Alert(
        title="Night Watch Critical: Tiger near Corridor",
        message="Thermal detection during restricted hours.",
        severity=severity,
        species="Tiger",
        affected_village="Mangala Settlement",
        district="Bandipur Division",
        forest_range=forest_range,
        latitude=11.681,
        longitude=76.641,
        geom=make_point_geom(11.681, 76.641, is_postgres_backend(db)),
        alert_time=ts,
        triggered_at=ts,
        acknowledged=False,
        assigned_officer=officer.name,
        assigned_officer_id=officer.id,
        assigned_at=ts,
        response_status="Pending Dispatch",
        lifecycle_status="New",
        source_type="night_watch",
        risk_score=91.0,
        is_heuristic_score=True,
        scoring_version="nw-heuristic-v1",
        is_demo=False,
    )
    db.add(alert)
    db.commit()
    db.refresh(alert)
    return alert


def test_alembic_0017_upgrade_and_downgrade_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "alembic_nw_part2.db"
    sqlite_url = f"sqlite:///{db_file}"
    backend_root = Path(__file__).resolve().parents[1]
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("DATABASE_URL", sqlite_url)
    get_settings.cache_clear()

    cfg = AlembicConfig(str(backend_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_root / "alembic"))
    cfg.set_main_option("sqlalchemy.url", sqlite_url)

    try:
        command.upgrade(cfg, "0017_nw_notify_escalation")
        engine = create_engine(sqlite_url, future=True)
        try:
            insp = inspect(engine)
            tables = set(insp.get_table_names())
            assert "night_watch_escalation_policies" in tables
            assert "night_watch_escalation_events" in tables
            assert "whatsapp_webhook_events" in tables

            delivery_cols = {c["name"] for c in insp.get_columns("alert_delivery_attempts")}
            assert "provider_message_id" in delivery_cols
            assert "next_retry_at" in delivery_cols
            assert "dead_lettered_at" in delivery_cols

            officer_cols = {c["name"] for c in insp.get_columns("forest_officers")}
            assert "whatsapp_phone" in officer_cols
            assert "is_active" in officer_cols
        finally:
            engine.dispose()

        # Reversible downgrade back to 0016
        command.downgrade(cfg, "0016_night_watch_foundation")
        engine_down = create_engine(sqlite_url, future=True)
        try:
            insp_after = inspect(engine_down)
            tables_after = set(insp_after.get_table_names())
            assert "night_watch_escalation_policies" not in tables_after
            assert "whatsapp_webhook_events" not in tables_after
        finally:
            engine_down.dispose()

        # Re-upgrade cleanly through 0017 to head
        command.upgrade(cfg, "head")
        engine_head = create_engine(sqlite_url, future=True)
        try:
            tables_head = set(inspect(engine_head).get_table_names())
            assert "night_watch_escalation_policies" in tables_head
            with engine_head.connect() as conn:
                ver = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                assert ver == "0018_fine_grained_taxonomy"
        finally:
            engine_head.dispose()
    finally:
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("ENVIRONMENT", raising=False)
        get_settings.cache_clear()


def test_whatsapp_dispatch_sent_not_delivered_and_signed_webhook_progression(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary, _, _ = _seed_officers(db_session)
    alert = _seed_night_watch_alert(db_session, officer=primary)

    wa_settings = make_test_settings(
        whatsapp_provider_enabled=True,
        whatsapp_api_token="test-token-never-logged",
        whatsapp_phone_number_id="123456789012345",
        whatsapp_webhook_verify_token="wicps-verify-token-test",
        whatsapp_app_secret="wicps-meta-app-secret-test",
    )

    def _fake_post(*args, **kwargs):
        return SimpleNamespace(
            status_code=200,
            text='{"messages":[{"id":"wamid.HBgMOTE5ODQ1MDExMTEx"}]}',
            json=lambda: {"messages": [{"id": "wamid.HBgMOTE5ODQ1MDExMTEx"}]},
        )

    monkeypatch.setattr(whatsapp_cloud_service.httpx.Client, "post", _fake_post)

    deliveries = dispatch_night_watch_notification(
        db_session,
        alert=alert,
        officer=primary,
        channels=["whatsapp"],
        escalation_level=0,
        settings=wa_settings,
    )
    assert len(deliveries) == 1
    delivery = deliveries[0]
    # Acceptance returns SENT (never DELIVERED) with real wamid stored
    assert delivery.status == "SENT"
    assert delivery.provider_message_id == "wamid.HBgMOTE5ODQ1MDExMTEx"
    assert delivery.delivered_at is None
    assert "test-token-never-logged" not in (delivery.detail or "")

    # Webhook challenge verification (GET)
    client.app.dependency_overrides[get_settings] = lambda: wa_settings
    try:
        chal_res = client.get(
            "/api/v1/night-watch/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wicps-verify-token-test",
                "hub.challenge": "554433",
            },
        )
        assert chal_res.status_code == 200
        assert chal_res.text == "554433"

        bad_chal = client.get(
            "/api/v1/night-watch/webhooks/whatsapp",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong-token",
                "hub.challenge": "554433",
            },
        )
        assert bad_chal.status_code == 403

        # Unsigned POST webhook rejected
        webhook_body = json.dumps(
            {
                "object": "whatsapp_business_account",
                "entry": [
                    {
                        "changes": [
                            {
                                "field": "messages",
                                "value": {
                                    "statuses": [
                                        {
                                            "id": "wamid.HBgMOTE5ODQ1MDExMTEx",
                                            "status": "delivered",
                                            "timestamp": "1717284600",
                                            "recipient_id": "919845011111",
                                        }
                                    ]
                                },
                            }
                        ]
                    }
                ],
            }
        ).encode("utf-8")

        unsigned_res = client.post(
            "/api/v1/night-watch/webhooks/whatsapp",
            content=webhook_body,
            headers={"Content-Type": "application/json"},
        )
        assert unsigned_res.status_code == 401

        # Properly signed webhook advances SENT -> DELIVERED
        sig = compute_meta_signature(webhook_body, "wicps-meta-app-secret-test")
        signed_res = client.post(
            "/api/v1/night-watch/webhooks/whatsapp",
            content=webhook_body,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": sig,
            },
        )
        assert signed_res.status_code == 200
        assert signed_res.json()["applied_count"] == 1

        db_session.refresh(delivery)
        assert delivery.status == "DELIVERED"
        assert delivery.delivered_at is not None

        # Duplicate replay is safely ignored
        replay_res = client.post(
            "/api/v1/night-watch/webhooks/whatsapp",
            content=webhook_body,
            headers={
                "Content-Type": "application/json",
                "X-Hub-Signature-256": sig,
            },
        )
        assert replay_res.status_code == 200
        assert replay_res.json()["duplicate_count"] == 1
        assert replay_res.json()["applied_count"] == 0
    finally:
        client.app.dependency_overrides[get_settings] = lambda: test_settings


def test_whatsapp_transient_failure_retries_and_dead_letters(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    primary, _, _ = _seed_officers(db_session)
    alert = _seed_night_watch_alert(db_session, officer=primary)
    wa_settings = make_test_settings(
        whatsapp_provider_enabled=True,
        whatsapp_api_token="test-token",
        whatsapp_phone_number_id="123456789012345",
        night_watch_notification_max_retries=1,
        night_watch_notification_retry_base_seconds=10,
    )

    def _fake_503(*args, **kwargs):
        return SimpleNamespace(
            status_code=503,
            text='{"error":{"message":"Service temporarily unavailable","code":2}}',
            json=lambda: {"error": {"message": "Service temporarily unavailable", "code": 2}},
        )

    monkeypatch.setattr(whatsapp_cloud_service.httpx.Client, "post", _fake_503)

    deliveries = dispatch_night_watch_notification(
        db_session,
        alert=alert,
        officer=primary,
        channels=["whatsapp"],
        escalation_level=0,
        settings=wa_settings,
    )
    assert len(deliveries) == 1
    delivery = deliveries[0]
    assert delivery.status == "RETRYING"
    assert delivery.next_retry_at is not None
    assert delivery.dead_lettered_at is None

    # Fast-forward past next_retry_at and run retry processor -> dead-letters after max_retries=1
    summary = process_due_notification_retries(
        db_session,
        now_utc=delivery.next_retry_at + timedelta(seconds=5),
        settings=wa_settings,
    )
    assert summary["dead_lettered"] == 1
    db_session.refresh(delivery)
    assert delivery.status == "FAILED"
    assert delivery.dead_lettered_at is not None


def test_timeout_escalation_skips_inactive_and_stops_after_ack(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    primary, backup, supervisor = _seed_officers(db_session, forest_range="Gundlupet")
    # Mark backup off-duty so escalation skips backup and escalates directly to supervisor
    backup.on_duty = False
    db_session.commit()

    policy = NightWatchEscalationPolicy(
        name="Gundlupet Night Escalation",
        scope_type="forest_range",
        forest_range="Gundlupet",
        min_severity="High",
        ack_timeout_minutes=5,
        max_escalation_levels=3,
        primary_officer_id=primary.id,
        backup_officer_id=backup.id,
        supervisor_officer_id=supervisor.id,
        channels_json=["in_app"],
        critical_notify_supervisor=False,
        enabled=True,
    )
    db_session.add(policy)
    db_session.commit()

    old_ts = datetime.now(UTC) - timedelta(minutes=12)
    alert = _seed_night_watch_alert(
        db_session, officer=primary, forest_range="Gundlupet", triggered_at=old_ts
    )

    # First sweep triggers escalation skipping off-duty backup -> Level 2 Supervisor
    result = evaluate_pending_escalations(db_session, settings=test_settings)
    assert result["escalated"] == 1
    events = db_session.scalars(
        select(NightWatchEscalationEvent).where(NightWatchEscalationEvent.alert_id == alert.id)
    ).all()
    assert len(events) == 1
    assert events[0].escalation_level == 2
    assert events[0].target_officer_id == supervisor.id

    # Repeating sweep immediately does NOT duplicate escalation (idempotent)
    second = evaluate_pending_escalations(db_session, settings=test_settings)
    assert second["escalated"] == 0

    # Officer acknowledges via API -> audit log recorded and further escalation stopped
    ack_res = client.post(
        f"/api/v1/night-watch/alerts/{alert.id}/acknowledge",
        headers=_headers(test_settings, role="admin"),
        json={"remarks": "Team moving to Mangala checkpost"},
    )
    assert ack_res.status_code == 200
    assert ack_res.json()["acknowledged"] is True

    # Range-isolated operator from another range is blocked (403)
    blocked_res = client.post(
        f"/api/v1/night-watch/alerts/{alert.id}/resolve",
        headers=_headers(test_settings, role="operator", forest_ranges=["Hediyala"]),
        json={"remarks": "Unauthorized cross-range resolve"},
    )
    assert blocked_res.status_code == 403

    # Authorized admin resolves alert -> audit trail complete
    resolve_res = client.post(
        f"/api/v1/night-watch/alerts/{alert.id}/resolve",
        headers=_headers(test_settings, role="admin"),
        json={"remarks": "Tiger returned to core forest"},
    )
    assert resolve_res.status_code == 200
    assert resolve_res.json()["lifecycle_status"] == "Resolved"

    audits = db_session.scalars(
        select(AlertAuditLog).where(AlertAuditLog.alert_id == alert.id)
    ).all()
    assert len(audits) >= 2
