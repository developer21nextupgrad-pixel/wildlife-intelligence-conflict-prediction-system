"""WICPS Night Watch Part 2 — Smart Notification Delivery, Retries & Intelligent Escalation Service.

Reuses WICPS's unified ``alerts``, ``alert_audit_logs``, ``alert_delivery_attempts``, and
``forest_officers`` tables without duplicating alert or notification systems.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from fastapi import HTTPException, status
import httpx
from sqlalchemy import desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import AuthenticatedPrincipal
from app.models import (
    Alert,
    AlertDeliveryAttempt,
    ForestOfficer,
    NightWatchEscalationEvent,
    NightWatchEscalationPolicy,
    RiskZone,
)
from app.services.alert_decision_engine import (
    TERMINAL_ALERT_STATES,
    _send_external_webhook,
    infer_lifecycle_status,
    record_alert_audit,
)
from app.services.night_watch_delivery_core import (
    DELIVERY_STATUS_CANCELLED,
    DELIVERY_STATUS_DELIVERED,
    DELIVERY_STATUS_FAILED,
    DELIVERY_STATUS_PROCESSING,
    DELIVERY_STATUS_READ,
    DELIVERY_STATUS_RETRYING,
    DELIVERY_STATUS_SENT,
    EscalationOfficerCandidate,
    EscalationPolicySpec,
    compute_retry_schedule,
    evaluate_alert_escalation_step,
    is_officer_eligible_for_escalation,
    select_matching_escalation_policy,
)
from app.services.night_watch_service import (
    assert_night_watch_range_access,
    resolve_principal_allowed_ranges,
)
from app.services.whatsapp_cloud_service import send_whatsapp_alert_message
from app.services.wildlife_intelligence import rank_officers_for_alert

logger = logging.getLogger("wicps.night_watch.escalation")


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _officer_to_candidate(off: ForestOfficer) -> EscalationOfficerCandidate:
    return EscalationOfficerCandidate(
        officer_id=str(off.id),
        name=off.name,
        role=off.role,
        forest_range=off.forest_range,
        is_active=bool(getattr(off, "is_active", True)),
        on_duty=bool(off.on_duty),
        notification_enabled=bool(off.notification_enabled),
        whatsapp_opt_in=bool(off.whatsapp_opt_in),
        whatsapp_phone=getattr(off, "whatsapp_phone", None),
    )


def _policy_to_spec(policy: NightWatchEscalationPolicy) -> EscalationPolicySpec:
    channels = tuple(
        ch.strip().lower()
        for ch in (policy.channels_json or ["in_app", "whatsapp"])
        if str(ch).strip().lower() in {"in_app", "whatsapp", "sms"}
    ) or ("in_app",)
    return EscalationPolicySpec(
        policy_id=str(policy.id),
        name=policy.name,
        scope_type=policy.scope_type,
        forest_range=policy.forest_range,
        risk_zone_id=str(policy.risk_zone_id) if policy.risk_zone_id else None,
        min_severity=policy.min_severity,
        enabled=bool(policy.enabled),
        ack_timeout_minutes=int(policy.ack_timeout_minutes),
        max_escalation_levels=int(policy.max_escalation_levels),
        retry_interval_minutes=int(policy.retry_interval_minutes),
        max_notification_retries=int(policy.max_notification_retries),
        critical_immediate_dispatch=bool(policy.critical_immediate_dispatch),
        critical_notify_supervisor=bool(policy.critical_notify_supervisor),
        channels=channels,
        primary_officer_id=str(policy.primary_officer_id) if policy.primary_officer_id else None,
        backup_officer_id=str(policy.backup_officer_id) if policy.backup_officer_id else None,
        supervisor_officer_id=str(policy.supervisor_officer_id) if policy.supervisor_officer_id else None,
    )


def _default_policy_spec(settings: Settings) -> EscalationPolicySpec:
    channels: list[str] = ["in_app"]
    if settings.whatsapp_provider_enabled:
        channels.append("whatsapp")
    return EscalationPolicySpec(
        policy_id=None,
        name="Default Night Watch Escalation Policy",
        scope_type="global",
        forest_range=None,
        risk_zone_id=None,
        min_severity="Medium",
        enabled=True,
        ack_timeout_minutes=max(1, int(settings.night_watch_default_ack_timeout_minutes)),
        max_escalation_levels=max(1, min(3, int(settings.night_watch_default_max_escalation_levels))),
        retry_interval_minutes=5,
        max_notification_retries=max(0, int(settings.night_watch_notification_max_retries)),
        critical_immediate_dispatch=True,
        critical_notify_supervisor=False,
        channels=tuple(channels),
        primary_officer_id=None,
        backup_officer_id=None,
        supervisor_officer_id=None,
    )


def resolve_policy_for_alert(
    db: Session,
    alert: Alert,
    *,
    settings: Settings | None = None,
) -> EscalationPolicySpec:
    cfg = settings or get_settings()
    policies = list(
        db.scalars(
            select(NightWatchEscalationPolicy).order_by(NightWatchEscalationPolicy.created_at.asc())
        ).all()
    )
    specs = [_policy_to_spec(p) for p in policies]
    matched = select_matching_escalation_policy(
        specs,
        risk_zone_id=str(alert.risk_zone_id) if alert.risk_zone_id else None,
        forest_range=alert.forest_range,
        severity=alert.severity,
    )
    if matched is not None:
        return matched
    # If an explicit global policy exists and is disabled, respect disabled state
    explicit_disabled_global = any(
        p.scope_type == "global" and not p.enabled for p in policies
    )
    if explicit_disabled_global and not any(p.enabled for p in policies):
        return EscalationPolicySpec(
            policy_id=None,
            name="Escalation Disabled",
            scope_type="global",
            forest_range=None,
            risk_zone_id=None,
            min_severity="Critical",
            enabled=False,
            ack_timeout_minutes=int(cfg.night_watch_default_ack_timeout_minutes),
            max_escalation_levels=1,
            retry_interval_minutes=5,
            max_notification_retries=int(cfg.night_watch_notification_max_retries),
            critical_immediate_dispatch=False,
            critical_notify_supervisor=False,
            channels=("in_app",),
            primary_officer_id=None,
            backup_officer_id=None,
            supervisor_officer_id=None,
        )
    return _default_policy_spec(cfg)


# ---------------------------------------------------------------------------
# Escalation Policy CRUD (RBAC + Range Scoped)
# ---------------------------------------------------------------------------


def list_escalation_policies(
    db: Session,
    *,
    principal: AuthenticatedPrincipal,
    scope_type: str | None = None,
    forest_range: str | None = None,
    enabled: bool | None = None,
) -> list[NightWatchEscalationPolicy]:
    allowed_ranges = resolve_principal_allowed_ranges(db, principal)
    stmt = select(NightWatchEscalationPolicy).order_by(
        NightWatchEscalationPolicy.scope_type.desc(),
        NightWatchEscalationPolicy.created_at.desc(),
    )
    if scope_type and scope_type != "All":
        stmt = stmt.where(NightWatchEscalationPolicy.scope_type == scope_type.strip())
    if enabled is not None:
        stmt = stmt.where(NightWatchEscalationPolicy.enabled.is_(enabled))
    if forest_range and forest_range != "All":
        assert_night_watch_range_access(db, principal, forest_range, action="escalation policy listing")
        stmt = stmt.where(
            func.lower(NightWatchEscalationPolicy.forest_range) == forest_range.strip().lower()
        )
    elif allowed_ranges is not None:
        stmt = stmt.where(
            or_(
                NightWatchEscalationPolicy.scope_type == "global",
                func.lower(NightWatchEscalationPolicy.forest_range).in_(list(allowed_ranges)),
            )
        )
    return list(db.scalars(stmt).all())


def _validate_policy_officers(
    db: Session,
    *,
    primary_officer_id: uuid.UUID | None,
    backup_officer_id: uuid.UUID | None,
    supervisor_officer_id: uuid.UUID | None,
) -> None:
    for label, oid in (
        ("primary_officer_id", primary_officer_id),
        ("backup_officer_id", backup_officer_id),
        ("supervisor_officer_id", supervisor_officer_id),
    ):
        if oid is not None:
            off = db.get(ForestOfficer, oid)
            if off is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Referenced {label} does not exist.",
                )


def create_escalation_policy(
    db: Session,
    *,
    payload: dict[str, Any],
    principal: AuthenticatedPrincipal,
) -> NightWatchEscalationPolicy:
    scope_type = str(payload.get("scope_type") or "global").strip()
    forest_range = (payload.get("forest_range") or "").strip() or None
    risk_zone_id = payload.get("risk_zone_id")

    if scope_type == "risk_zone":
        if risk_zone_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="risk_zone_id is required when scope_type='risk_zone'.",
            )
        rz = db.get(RiskZone, risk_zone_id)
        if rz is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Referenced risk_zone_id does not exist.",
            )
        forest_range = rz.forest_range
    elif scope_type == "forest_range":
        if not forest_range:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="forest_range is required when scope_type='forest_range'.",
            )
        risk_zone_id = None
    else:
        forest_range = None
        risk_zone_id = None

    assert_night_watch_range_access(db, principal, forest_range, action="escalation policy creation")
    _validate_policy_officers(
        db,
        primary_officer_id=payload.get("primary_officer_id"),
        backup_officer_id=payload.get("backup_officer_id"),
        supervisor_officer_id=payload.get("supervisor_officer_id"),
    )

    channels = [
        str(c).strip().lower()
        for c in (payload.get("channels") or ["in_app", "whatsapp"])
        if str(c).strip().lower() in {"in_app", "whatsapp", "sms"}
    ] or ["in_app"]

    policy = NightWatchEscalationPolicy(
        name=str(payload["name"]).strip(),
        scope_type=scope_type,
        forest_range=forest_range,
        risk_zone_id=risk_zone_id,
        min_severity=str(payload.get("min_severity") or "Medium"),
        enabled=bool(payload.get("enabled", True)),
        ack_timeout_minutes=int(payload.get("ack_timeout_minutes", 10)),
        max_escalation_levels=int(payload.get("max_escalation_levels", 2)),
        retry_interval_minutes=int(payload.get("retry_interval_minutes", 5)),
        max_notification_retries=int(payload.get("max_notification_retries", 3)),
        critical_immediate_dispatch=bool(payload.get("critical_immediate_dispatch", True)),
        critical_notify_supervisor=bool(payload.get("critical_notify_supervisor", False)),
        channels_json=channels,
        primary_officer_id=payload.get("primary_officer_id"),
        backup_officer_id=payload.get("backup_officer_id"),
        supervisor_officer_id=payload.get("supervisor_officer_id"),
        notes=payload.get("notes"),
        created_by=principal.audit_label,
        updated_by=principal.audit_label,
    )
    db.add(policy)
    db.commit()
    db.refresh(policy)
    return policy


def update_escalation_policy(
    db: Session,
    *,
    policy_id: uuid.UUID,
    updates: dict[str, Any],
    principal: AuthenticatedPrincipal,
) -> NightWatchEscalationPolicy:
    policy = db.get(NightWatchEscalationPolicy, policy_id)
    if policy is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Escalation policy not found.",
        )
    assert_night_watch_range_access(db, principal, policy.forest_range, action="escalation policy update")
    _validate_policy_officers(
        db,
        primary_officer_id=updates.get("primary_officer_id"),
        backup_officer_id=updates.get("backup_officer_id"),
        supervisor_officer_id=updates.get("supervisor_officer_id"),
    )

    for field in (
        "name",
        "min_severity",
        "enabled",
        "ack_timeout_minutes",
        "max_escalation_levels",
        "retry_interval_minutes",
        "max_notification_retries",
        "critical_immediate_dispatch",
        "critical_notify_supervisor",
        "primary_officer_id",
        "backup_officer_id",
        "supervisor_officer_id",
        "notes",
    ):
        if field in updates:
            setattr(policy, field, updates[field])
    if "channels" in updates and updates["channels"] is not None:
        cleaned = [
            str(c).strip().lower()
            for c in updates["channels"]
            if str(c).strip().lower() in {"in_app", "whatsapp", "sms"}
        ]
        if cleaned:
            policy.channels_json = cleaned

    policy.updated_by = principal.audit_label
    db.commit()
    db.refresh(policy)
    return policy


# ---------------------------------------------------------------------------
# Notification Delivery Engine with Retries, Backoff & Idempotency
# ---------------------------------------------------------------------------


def dispatch_night_watch_notification(
    db: Session,
    *,
    alert: Alert,
    officer: ForestOfficer,
    channels: list[str] | tuple[str, ...],
    escalation_level: int = 0,
    routing_basis: str = "night_watch_primary",
    max_retries: int | None = None,
    principal: AuthenticatedPrincipal | None = None,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
    force_retry: bool = False,
) -> list[AlertDeliveryAttempt]:
    """Dispatch idempotent Night Watch notifications across requested channels for one officer.

    Provider-honest semantics:
    - ``in_app`` -> ``DELIVERED`` (persisted into WICPS inbox)
    - ``whatsapp`` -> ``SENT`` on real Meta wamid response (only webhooks advance to DELIVERED/READ);
      ``RETRYING`` on transient failures; ``FAILED`` + dead-letter on permanent failures;
      ``disabled`` / ``configuration_required`` / ``opt_out`` when unconfigured or opted out.
    """
    cfg = settings or get_settings()
    if getattr(alert, "is_demo", False):
        return []

    now_utc = datetime.now(timezone.utc)
    eff_max_retries = (
        max(0, int(max_retries))
        if max_retries is not None
        else max(0, int(cfg.night_watch_notification_max_retries))
    )
    unique_channels: list[str] = []
    for ch in channels:
        norm = str(ch).strip().lower()
        if norm in {"in_app", "whatsapp", "sms"} and norm not in unique_channels:
            unique_channels.append(norm)
    if not unique_channels:
        unique_channels = ["in_app"]

    created_or_updated: list[AlertDeliveryAttempt] = []

    for channel in unique_channels:
        dedup_key = f"nw:alert:{alert.id}:lvl:{escalation_level}:ch:{channel}:off:{officer.id}"
        existing = db.scalars(
            select(AlertDeliveryAttempt)
            .where(AlertDeliveryAttempt.dedup_key == dedup_key)
            .order_by(desc(AlertDeliveryAttempt.attempt_number))
        ).first()

        if existing is not None and not force_retry:
            if (existing.status or "").upper() in {
                DELIVERY_STATUS_SENT,
                DELIVERY_STATUS_DELIVERED,
                DELIVERY_STATUS_READ,
                DELIVERY_STATUS_PROCESSING,
                DELIVERY_STATUS_RETRYING,
            }:
                continue
            if existing.status in {"delivered", "sent", "disabled", "configuration_required", "opt_out"}:
                continue

        attempt_num = (existing.attempt_number + 1) if existing is not None else 1

        if channel == "in_app":
            attempt = AlertDeliveryAttempt(
                alert_id=alert.id,
                officer_id=officer.id,
                recipient_user_id=getattr(officer, "user_id", None),
                officer_name=officer.name,
                channel="in_app",
                provider_name="wicps_in_app_inbox",
                routing_basis=routing_basis,
                status=DELIVERY_STATUS_DELIVERED,
                attempt_number=attempt_num,
                dedup_key=dedup_key,
                escalation_level=escalation_level,
                retry_count=0,
                max_retries=0,
                sent_at=now_utc,
                delivered_at=now_utc,
                detail=(
                    f"Night Watch Level {escalation_level} in-app emergency alert recorded for "
                    f"{officer.name} ({officer.role})."
                ),
                attempted_at=now_utc,
                updated_at=now_utc,
            )
            db.add(attempt)
            created_or_updated.append(attempt)
            continue

        if channel == "whatsapp":
            outcome = send_whatsapp_alert_message(
                officer=officer,
                alert=alert,
                escalation_level=escalation_level,
                settings=cfg,
                http_client=http_client,
            )
            final_status = outcome.status
            next_retry_at: datetime | None = None
            dead_lettered_at: datetime | None = None
            retry_count = 0

            if outcome.status == DELIVERY_STATUS_FAILED:
                decision = compute_retry_schedule(
                    current_retry_count=0,
                    max_retries=eff_max_retries,
                    base_delay_seconds=int(cfg.night_watch_notification_retry_base_seconds),
                    retryable=outcome.retryable,
                    now_utc=now_utc,
                )
                final_status = decision.next_status
                next_retry_at = decision.next_retry_at
                if decision.is_dead_letter:
                    dead_lettered_at = now_utc

            attempt = AlertDeliveryAttempt(
                alert_id=alert.id,
                officer_id=officer.id,
                recipient_user_id=getattr(officer, "user_id", None),
                officer_name=officer.name,
                channel="whatsapp",
                provider_name=outcome.provider_name,
                routing_basis=routing_basis,
                status=final_status,
                attempt_number=attempt_num,
                dedup_key=dedup_key,
                error_code=outcome.error_code,
                detail=outcome.detail,
                provider_message_id=outcome.provider_message_id,
                provider_status=outcome.provider_status,
                provider_response_json=outcome.provider_response_json,
                failure_category=outcome.failure_category,
                escalation_level=escalation_level,
                retry_count=retry_count,
                max_retries=eff_max_retries,
                next_retry_at=next_retry_at,
                sent_at=now_utc if final_status == DELIVERY_STATUS_SENT else None,
                dead_lettered_at=dead_lettered_at,
                template_name=outcome.template_name,
                attempted_at=now_utc,
                updated_at=now_utc,
            )
            db.add(attempt)
            created_or_updated.append(attempt)
            continue

        if channel == "sms":
            if not officer.sms_opt_in:
                sms_status = "opt_out"
                sms_provider = "sms_opt_out"
                sms_err = "recipient_not_opted_in"
                sms_detail = f"Officer {officer.name} has not opted in to SMS notifications."
            elif not cfg.sms_provider_enabled:
                sms_status = "disabled"
                sms_provider = "unconfigured"
                sms_err = "provider_disabled"
                sms_detail = "SMS notifications are disabled in system configuration."
            elif not (cfg.sms_api_url and cfg.sms_api_token):
                sms_status = "configuration_required"
                sms_provider = "unconfigured"
                sms_err = "missing_credentials"
                sms_detail = "SMS provider credentials (SMS_API_URL / SMS_API_TOKEN) are not configured."
            else:
                sms_provider = "sms_webhook"
                raw_st, sms_err, sms_detail = _send_external_webhook(
                    channel="sms",
                    url=cfg.sms_api_url,
                    token=cfg.sms_api_token,
                    from_number=cfg.sms_from_number,
                    officer=officer,
                    alert=alert,
                    settings=cfg,
                )
                sms_status = DELIVERY_STATUS_SENT if raw_st == "delivered" else DELIVERY_STATUS_FAILED

            attempt = AlertDeliveryAttempt(
                alert_id=alert.id,
                officer_id=officer.id,
                recipient_user_id=getattr(officer, "user_id", None),
                officer_name=officer.name,
                channel="sms",
                provider_name=sms_provider,
                routing_basis=routing_basis,
                status=sms_status,
                attempt_number=attempt_num,
                dedup_key=dedup_key,
                error_code=sms_err,
                detail=sms_detail,
                escalation_level=escalation_level,
                retry_count=0,
                max_retries=eff_max_retries,
                sent_at=now_utc if sms_status == DELIVERY_STATUS_SENT else None,
                attempted_at=now_utc,
                updated_at=now_utc,
            )
            db.add(attempt)
            created_or_updated.append(attempt)

    if created_or_updated:
        db.flush()
        record_alert_audit(
            db,
            alert=alert,
            action="night_watch_notification_dispatched",
            principal=principal,
            actor_fallback="WICPS Night Watch Notifier",
            from_status=infer_lifecycle_status(alert),
            to_status=infer_lifecycle_status(alert),
            note=(
                f"Night Watch Level {escalation_level} notifications processed for {officer.name}: "
                + ", ".join(f"{a.channel}={a.status}" for a in created_or_updated)
            ),
            metadata={
                "officer_id": str(officer.id),
                "escalation_level": escalation_level,
                "deliveries": [
                    {
                        "delivery_id": str(a.id),
                        "channel": a.channel,
                        "status": a.status,
                        "provider_message_id": a.provider_message_id,
                    }
                    for a in created_or_updated
                ],
            },
        )
    return created_or_updated


def process_due_notification_retries(
    db: Session,
    *,
    limit: int = 50,
    now_utc: datetime | None = None,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, int]:
    """Retry due ``RETRYING`` delivery attempts with exponential backoff and dead-letter handling."""
    cfg = settings or get_settings()
    ref_now = _ensure_utc(now_utc)

    due_rows = list(
        db.scalars(
            select(AlertDeliveryAttempt)
            .where(
                AlertDeliveryAttempt.status == DELIVERY_STATUS_RETRYING,
                or_(
                    AlertDeliveryAttempt.next_retry_at.is_(None),
                    AlertDeliveryAttempt.next_retry_at <= ref_now,
                ),
            )
            .order_by(AlertDeliveryAttempt.next_retry_at.asc())
            .limit(limit)
        ).all()
    )

    scanned = len(due_rows)
    sent_count = 0
    retrying_count = 0
    dead_lettered_count = 0
    cancelled_count = 0

    for attempt in due_rows:
        alert = db.get(Alert, attempt.alert_id)
        if alert is None or infer_lifecycle_status(alert) in TERMINAL_ALERT_STATES:
            attempt.status = DELIVERY_STATUS_CANCELLED
            attempt.next_retry_at = None
            attempt.detail = "Retry cancelled because parent alert is already resolved or dismissed."
            attempt.updated_at = ref_now
            cancelled_count += 1
            continue

        officer = db.get(ForestOfficer, attempt.officer_id) if attempt.officer_id else None
        if officer is None or not getattr(officer, "is_active", True):
            attempt.status = DELIVERY_STATUS_CANCELLED
            attempt.next_retry_at = None
            attempt.detail = "Retry cancelled because recipient officer is inactive or unavailable."
            attempt.updated_at = ref_now
            cancelled_count += 1
            continue

        attempt.status = DELIVERY_STATUS_PROCESSING
        attempt.retry_count = int(attempt.retry_count or 0) + 1
        attempt.attempt_number = int(attempt.attempt_number or 1) + 1
        attempt.attempted_at = ref_now
        attempt.updated_at = ref_now
        db.flush()

        if attempt.channel == "whatsapp":
            outcome = send_whatsapp_alert_message(
                officer=officer,
                alert=alert,
                escalation_level=int(attempt.escalation_level or 0),
                settings=cfg,
                http_client=http_client,
            )
            attempt.provider_name = outcome.provider_name
            attempt.provider_status = outcome.provider_status
            attempt.provider_response_json = outcome.provider_response_json
            attempt.failure_category = outcome.failure_category
            attempt.error_code = outcome.error_code
            attempt.detail = outcome.detail
            attempt.template_name = outcome.template_name

            if outcome.status == DELIVERY_STATUS_SENT:
                attempt.status = DELIVERY_STATUS_SENT
                attempt.provider_message_id = outcome.provider_message_id
                attempt.sent_at = ref_now
                attempt.next_retry_at = None
                sent_count += 1
            else:
                decision = compute_retry_schedule(
                    current_retry_count=attempt.retry_count,
                    max_retries=int(attempt.max_retries or cfg.night_watch_notification_max_retries),
                    base_delay_seconds=int(cfg.night_watch_notification_retry_base_seconds),
                    retryable=outcome.retryable,
                    now_utc=ref_now,
                )
                attempt.status = decision.next_status
                attempt.next_retry_at = decision.next_retry_at
                if decision.is_dead_letter:
                    attempt.dead_lettered_at = ref_now
                    dead_lettered_count += 1
                else:
                    retrying_count += 1
        else:
            attempt.status = DELIVERY_STATUS_FAILED
            attempt.next_retry_at = None
            attempt.dead_lettered_at = ref_now
            dead_lettered_count += 1

        attempt.updated_at = ref_now

    db.commit()
    return {
        "scanned": scanned,
        "sent": sent_count,
        "retrying": retrying_count,
        "dead_lettered": dead_lettered_count,
        "cancelled": cancelled_count,
    }


def manual_retry_delivery_attempt(
    db: Session,
    *,
    delivery_id: uuid.UUID,
    principal: AuthenticatedPrincipal,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
) -> AlertDeliveryAttempt:
    """Manually retry a FAILED/RETRYING/unconfigured delivery attempt with range RBAC."""
    cfg = settings or get_settings()
    attempt = db.get(AlertDeliveryAttempt, delivery_id)
    if attempt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification delivery attempt not found.",
        )
    alert = db.get(Alert, attempt.alert_id)
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Parent alert not found.")
    assert_night_watch_range_access(db, principal, alert.forest_range, action="notification retry")

    if (attempt.status or "").upper() in {DELIVERY_STATUS_SENT, DELIVERY_STATUS_DELIVERED, DELIVERY_STATUS_READ}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Delivery is already in state '{attempt.status}' and cannot be duplicated.",
        )
    if infer_lifecycle_status(alert) in TERMINAL_ALERT_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot retry notification for a resolved or dismissed alert.",
        )
    officer = db.get(ForestOfficer, attempt.officer_id) if attempt.officer_id else None
    if officer is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Cannot retry delivery without an assigned forest officer record.",
        )

    now_utc = datetime.now(timezone.utc)
    attempt.retry_count = int(attempt.retry_count or 0) + 1
    attempt.attempt_number = int(attempt.attempt_number or 1) + 1
    attempt.attempted_at = now_utc
    attempt.updated_at = now_utc

    if attempt.channel == "whatsapp":
        outcome = send_whatsapp_alert_message(
            officer=officer,
            alert=alert,
            escalation_level=int(attempt.escalation_level or 0),
            settings=cfg,
            http_client=http_client,
        )
        attempt.provider_name = outcome.provider_name
        attempt.provider_status = outcome.provider_status
        attempt.provider_response_json = outcome.provider_response_json
        attempt.failure_category = outcome.failure_category
        attempt.error_code = outcome.error_code
        attempt.detail = outcome.detail
        attempt.template_name = outcome.template_name
        attempt.status = outcome.status
        if outcome.status == DELIVERY_STATUS_SENT:
            attempt.provider_message_id = outcome.provider_message_id
            attempt.sent_at = now_utc
            attempt.next_retry_at = None
            attempt.dead_lettered_at = None
        elif outcome.status == DELIVERY_STATUS_FAILED:
            decision = compute_retry_schedule(
                current_retry_count=attempt.retry_count,
                max_retries=int(attempt.max_retries or cfg.night_watch_notification_max_retries),
                base_delay_seconds=int(cfg.night_watch_notification_retry_base_seconds),
                retryable=outcome.retryable,
                now_utc=now_utc,
            )
            attempt.status = decision.next_status
            attempt.next_retry_at = decision.next_retry_at
            attempt.dead_lettered_at = now_utc if decision.is_dead_letter else None
    elif attempt.channel == "in_app":
        attempt.status = DELIVERY_STATUS_DELIVERED
        attempt.delivered_at = now_utc
        attempt.detail = f"In-app alert notification re-delivered for {officer.name}."
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Manual retry is not supported for channel '{attempt.channel}'.",
        )

    record_alert_audit(
        db,
        alert=alert,
        action="notification_manual_retry",
        principal=principal,
        from_status=infer_lifecycle_status(alert),
        to_status=infer_lifecycle_status(alert),
        note=f"Manual retry triggered for {attempt.channel} delivery to {attempt.officer_name} -> {attempt.status}.",
        metadata={"delivery_id": str(attempt.id), "status": attempt.status},
    )
    db.commit()
    db.refresh(attempt)
    return attempt


# ---------------------------------------------------------------------------
# Intelligent Escalation Engine (Initial Dispatch + Timeout Auto-Escalation)
# ---------------------------------------------------------------------------


def _select_primary_officer(
    db: Session,
    alert: Alert,
    policy: EscalationPolicySpec,
) -> tuple[ForestOfficer | None, str, list[dict[str, str]]]:
    skipped: list[dict[str, str]] = []
    if policy.primary_officer_id:
        off = db.get(ForestOfficer, uuid.UUID(policy.primary_officer_id))
        ok, reason = is_officer_eligible_for_escalation(
            _officer_to_candidate(off) if off else None,
            alert_forest_range=alert.forest_range,
        )
        if ok and off is not None:
            return off, "policy_primary_officer", skipped
        skipped.append(
            {"officer_id": policy.primary_officer_id, "level": "0", "reason": reason or "Ineligible"}
        )

    # Check zone/payload recipient officers next
    evidence = alert.supporting_evidence_json or {}
    notif_payload = evidence.get("notification_payload") if isinstance(evidence, dict) else None
    if isinstance(notif_payload, dict) and isinstance(notif_payload.get("recipients"), list):
        for rec in notif_payload["recipients"]:
            oid_str = rec.get("officer_id") if isinstance(rec, dict) else None
            if not oid_str:
                continue
            try:
                off = db.get(ForestOfficer, uuid.UUID(str(oid_str)))
            except ValueError:
                continue
            ok, reason = is_officer_eligible_for_escalation(
                _officer_to_candidate(off) if off else None,
                alert_forest_range=alert.forest_range,
            )
            if ok and off is not None:
                return off, "zone_assigned_officer", skipped
            skipped.append({"officer_id": str(oid_str), "level": "0", "reason": reason or "Ineligible"})

    # Ranked on-duty officers in range/district
    ranked = rank_officers_for_alert(
        db,
        latitude=alert.latitude,
        longitude=alert.longitude,
        district=alert.district,
        forest_range=alert.forest_range,
    )
    for off, basis, _dist in ranked:
        ok, _reason = is_officer_eligible_for_escalation(
            _officer_to_candidate(off),
            alert_forest_range=alert.forest_range,
        )
        if ok:
            return off, basis, skipped

    return None, "no_eligible_officer", skipped


def trigger_initial_night_watch_dispatch(
    db: Session,
    *,
    alert: Alert,
    principal: AuthenticatedPrincipal | None = None,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Perform idempotent Level 0 Night Watch notification dispatch (and critical supervisor notify)."""
    cfg = settings or get_settings()
    if getattr(alert, "is_demo", False):
        return {"dispatched": False, "reason": "Demo alerts are never dispatched."}

    idem_key = f"nw-esc:{alert.id}:lvl:0"
    existing_ev = db.scalars(
        select(NightWatchEscalationEvent).where(NightWatchEscalationEvent.idempotency_key == idem_key)
    ).first()
    if existing_ev is not None:
        return {"dispatched": False, "reason": "Initial dispatch already recorded.", "event_id": str(existing_ev.id)}

    policy = resolve_policy_for_alert(db, alert, settings=cfg)
    if not policy.enabled:
        return {"dispatched": False, "reason": "Escalation/notification policy is disabled."}

    primary_off, routing_basis, skipped = _select_primary_officer(db, alert, policy)
    now_utc = datetime.now(timezone.utc)

    # Record idempotent Level 0 event first inside a savepoint to guard against concurrent workers
    ev = NightWatchEscalationEvent(
        alert_id=alert.id,
        policy_id=uuid.UUID(policy.policy_id) if policy.policy_id else None,
        escalation_level=0,
        event_type="initial_dispatch" if primary_off else "officer_skipped",
        target_officer_id=primary_off.id if primary_off else None,
        target_officer_name=primary_off.name if primary_off else None,
        previous_status=infer_lifecycle_status(alert),
        new_status=infer_lifecycle_status(alert),
        actor_name=principal.audit_label if principal else "WICPS Night Watch Engine",
        actor_role=principal.primary_role if principal else "system",
        acted_by_user_id=principal.user_id if principal else None,
        reason=(
            f"Initial Level 0 dispatch to {primary_off.name} ({primary_off.role}) via {policy.name}."
            if primary_off
            else "No eligible active on-duty primary officer available for initial dispatch."
        ),
        idempotency_key=idem_key,
        metadata_json={
            "policy_name": policy.name,
            "channels": list(policy.channels),
            "routing_basis": routing_basis,
            "skipped_officers": skipped,
        },
        created_at=now_utc,
    )
    try:
        with db.begin_nested():
            db.add(ev)
            db.flush()
    except IntegrityError:
        return {"dispatched": False, "reason": "Concurrent initial dispatch already recorded."}

    deliveries: list[AlertDeliveryAttempt] = []
    if primary_off is not None:
        # Assign officer WITHOUT marking alert acknowledged so ack_timeout escalation still runs
        if alert.assigned_officer_id is None:
            alert.assigned_officer_id = primary_off.id
            alert.assigned_officer = primary_off.name
            alert.assigned_at = now_utc
            alert.assigned_by = principal.audit_label if principal else "WICPS Night Watch Engine"

        deliveries.extend(
            dispatch_night_watch_notification(
                db,
                alert=alert,
                officer=primary_off,
                channels=policy.channels,
                escalation_level=0,
                routing_basis=routing_basis,
                max_retries=policy.max_notification_retries,
                principal=principal,
                settings=cfg,
                http_client=http_client,
            )
        )

    # Critical alert immediate supervisor copy policy (optional per policy config)
    if (
        alert.severity == "Critical"
        and policy.critical_immediate_dispatch
        and policy.critical_notify_supervisor
        and policy.supervisor_officer_id
    ):
        sup = db.get(ForestOfficer, uuid.UUID(policy.supervisor_officer_id))
        if sup is not None and (primary_off is None or sup.id != primary_off.id):
            ok_sup, _ = is_officer_eligible_for_escalation(
                _officer_to_candidate(sup), alert_forest_range=alert.forest_range
            )
            if ok_sup:
                deliveries.extend(
                    dispatch_night_watch_notification(
                        db,
                        alert=alert,
                        officer=sup,
                        channels=policy.channels,
                        escalation_level=0,
                        routing_basis="critical_immediate_supervisor",
                        max_retries=policy.max_notification_retries,
                        principal=principal,
                        settings=cfg,
                        http_client=http_client,
                    )
                )

    db.commit()
    return {
        "dispatched": True,
        "event_id": str(ev.id),
        "primary_officer_id": str(primary_off.id) if primary_off else None,
        "deliveries_count": len(deliveries),
    }


def evaluate_pending_escalations(
    db: Session,
    *,
    now_utc: datetime | None = None,
    limit: int = 100,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, int]:
    """Evaluate all active unacknowledged Night Watch alerts and escalate those past timeout."""
    cfg = settings or get_settings()
    ref_now = _ensure_utc(now_utc)

    active_alerts = list(
        db.scalars(
            select(Alert)
            .where(
                Alert.source_type == "night_watch",
                Alert.acknowledged.is_(False),
                Alert.lifecycle_status.notin_(list(TERMINAL_ALERT_STATES)),
                Alert.is_demo.is_(False),
            )
            .order_by(Alert.triggered_at.asc())
            .limit(limit)
        ).all()
    )

    all_officers = list(db.scalars(select(ForestOfficer)).all())
    officers_orm_by_id = {str(o.id): o for o in all_officers}
    officers_cand_by_id = {oid: _officer_to_candidate(o) for oid, o in officers_orm_by_id.items()}

    scanned = len(active_alerts)
    escalated_count = 0
    waiting_count = 0
    max_level_count = 0
    skipped_inactive_count = 0

    for alert in active_alerts:
        policy = resolve_policy_for_alert(db, alert, settings=cfg)
        events = list(
            db.scalars(
                select(NightWatchEscalationEvent)
                .where(NightWatchEscalationEvent.alert_id == alert.id)
                .order_by(desc(NightWatchEscalationEvent.created_at))
            ).all()
        )
        # Highest escalation level already triggered
        current_level = max(
            (
                int(e.escalation_level)
                for e in events
                if e.event_type in {"initial_dispatch", "auto_escalated", "manual_escalated"}
            ),
            default=0,
        )
        last_event_time = (
            _ensure_utc(events[0].created_at) if events else _ensure_utc(alert.triggered_at)
        )

        # Fallback ranked on-duty officers for this alert
        ranked = rank_officers_for_alert(
            db,
            latitude=alert.latitude,
            longitude=alert.longitude,
            district=alert.district,
            forest_range=alert.forest_range,
        )
        fallback_cands = [_officer_to_candidate(off) for off, _b, _d in ranked]

        decision = evaluate_alert_escalation_step(
            alert_id=str(alert.id),
            alert_lifecycle_status=infer_lifecycle_status(alert),
            alert_acknowledged=bool(alert.acknowledged),
            alert_forest_range=alert.forest_range,
            current_escalation_level=current_level,
            last_activity_at=last_event_time,
            now_utc=ref_now,
            policy=policy,
            officers_by_id=officers_cand_by_id,
            fallback_officers=fallback_cands,
        )

        skipped_inactive_count += len(decision.skipped_officers)

        if decision.action == "wait" or decision.action == "noop":
            waiting_count += 1
            continue

        if decision.action == "max_level_reached":
            max_level_count += 1
            max_idem = f"nw-esc:{alert.id}:max:{policy.max_escalation_levels}"
            if not db.scalars(
                select(NightWatchEscalationEvent).where(
                    NightWatchEscalationEvent.idempotency_key == max_idem
                )
            ).first():
                try:
                    with db.begin_nested():
                        db.add(
                            NightWatchEscalationEvent(
                                alert_id=alert.id,
                                policy_id=uuid.UUID(policy.policy_id) if policy.policy_id else None,
                                escalation_level=current_level,
                                event_type="max_level_reached",
                                previous_status=infer_lifecycle_status(alert),
                                new_status=infer_lifecycle_status(alert),
                                actor_name="WICPS Escalation Engine",
                                actor_role="system",
                                reason=decision.reason,
                                idempotency_key=max_idem,
                                metadata_json={"skipped_officers": decision.skipped_officers},
                                created_at=ref_now,
                            )
                        )
                        db.flush()
                except IntegrityError:
                    pass
            continue

        if decision.action == "escalate" and decision.target_officer is not None and decision.next_level is not None:
            target_orm = officers_orm_by_id.get(decision.target_officer.officer_id)
            if target_orm is None:
                continue
            prev_officer_id = alert.assigned_officer_id
            esc_event = NightWatchEscalationEvent(
                alert_id=alert.id,
                policy_id=uuid.UUID(policy.policy_id) if policy.policy_id else None,
                escalation_level=decision.next_level,
                event_type="auto_escalated",
                target_officer_id=target_orm.id,
                target_officer_name=target_orm.name,
                previous_officer_id=prev_officer_id,
                previous_status=infer_lifecycle_status(alert),
                new_status=infer_lifecycle_status(alert),
                actor_name="WICPS Escalation Engine",
                actor_role="system",
                reason=decision.reason,
                idempotency_key=decision.idempotency_key,
                metadata_json={
                    "policy_name": policy.name,
                    "skipped_officers": decision.skipped_officers,
                },
                created_at=ref_now,
            )
            try:
                with db.begin_nested():
                    db.add(esc_event)
                    db.flush()
            except IntegrityError:
                # Another concurrent worker escalated this exact level first
                continue

            alert.assigned_officer_id = target_orm.id
            alert.assigned_officer = target_orm.name
            alert.assigned_at = ref_now
            alert.assigned_by = "WICPS Escalation Engine"
            alert.updated_by = "WICPS Escalation Engine"

            record_alert_audit(
                db,
                alert=alert,
                action="auto_escalated",
                principal=None,
                actor_fallback="WICPS Escalation Engine",
                from_status=infer_lifecycle_status(alert),
                to_status=infer_lifecycle_status(alert),
                note=decision.reason,
                metadata={
                    "escalation_level": decision.next_level,
                    "target_officer_id": str(target_orm.id),
                    "target_officer_name": target_orm.name,
                    "skipped_officers": decision.skipped_officers,
                },
            )

            dispatch_night_watch_notification(
                db,
                alert=alert,
                officer=target_orm,
                channels=policy.channels,
                escalation_level=decision.next_level,
                routing_basis=f"escalation_level_{decision.next_level}",
                max_retries=policy.max_notification_retries,
                principal=None,
                settings=cfg,
                http_client=http_client,
            )
            escalated_count += 1

    db.commit()
    return {
        "scanned": scanned,
        "escalated": escalated_count,
        "waiting": waiting_count,
        "max_level_reached": max_level_count,
        "skipped_inactive_officers": skipped_inactive_count,
    }


# ---------------------------------------------------------------------------
# Officer Acknowledgement, Investigation, Action Taken, Resolution & Manual Escalation
# ---------------------------------------------------------------------------


def _cancel_pending_retries_for_alert(db: Session, alert_id: uuid.UUID, reason: str, now_utc: datetime) -> int:
    rows = list(
        db.scalars(
            select(AlertDeliveryAttempt).where(
                AlertDeliveryAttempt.alert_id == alert_id,
                AlertDeliveryAttempt.status == DELIVERY_STATUS_RETRYING,
            )
        ).all()
    )
    for row in rows:
        row.status = DELIVERY_STATUS_CANCELLED
        row.next_retry_at = None
        row.detail = reason
        row.updated_at = now_utc
    return len(rows)


def _check_officer_ownership_or_supervisor(
    db: Session,
    *,
    alert: Alert,
    principal: AuthenticatedPrincipal,
    require_supervisor: bool = False,
) -> None:
    """Enforce range RBAC plus assignment/supervisor permission checks."""
    assert_night_watch_range_access(db, principal, alert.forest_range, action="alert lifecycle action")
    is_supervisor = "reviewer" in principal.effective_roles or "admin" in principal.effective_roles
    if require_supervisor and not is_supervisor:
        # Allow currently assigned officer to manually escalate their own alert
        assigned_match = False
        if alert.assigned_officer_id is not None:
            off = db.get(ForestOfficer, alert.assigned_officer_id)
            if off is not None:
                if getattr(off, "user_id", None) == principal.user_id:
                    assigned_match = True
                elif (principal.display_name or "").strip().lower() == off.name.strip().lower():
                    assigned_match = True
        if not assigned_match:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only reviewers, supervisors, administrators, or the assigned officer may manually escalate this alert.",
            )


def perform_night_watch_alert_action(
    db: Session,
    *,
    alert: Alert,
    action: str,  # acknowledge | investigate | action_taken | resolve | escalate
    principal: AuthenticatedPrincipal,
    remarks: str | None = None,
    target_officer_id: uuid.UUID | None = None,
    notify_channels: list[str] | None = None,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
) -> dict[str, Any]:
    """Execute a validated officer action on a Night Watch alert with immutable audit & escalation logs."""
    cfg = settings or get_settings()
    norm_action = action.strip().lower()
    if norm_action not in {"acknowledge", "investigate", "action_taken", "resolve", "escalate"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unsupported Night Watch alert action '{action}'.",
        )

    _check_officer_ownership_or_supervisor(
        db,
        alert=alert,
        principal=principal,
        require_supervisor=(norm_action == "escalate"),
    )

    current_status = infer_lifecycle_status(alert)
    if current_status in TERMINAL_ALERT_STATES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Alert is already in terminal state '{current_status}' and cannot be modified.",
        )

    now_utc = datetime.now(timezone.utc)
    clean_remarks = (remarks or "").strip() or None
    deliveries: list[AlertDeliveryAttempt] = []
    esc_event: NightWatchEscalationEvent | None = None

    if norm_action == "acknowledge":
        if alert.acknowledged and current_status == "Acknowledged":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Alert is already acknowledged.",
            )
        alert.acknowledged = True
        alert.acknowledged_by = principal.audit_label
        alert.acknowledged_at = now_utc
        if current_status in {"New", "Assigned"}:
            alert.lifecycle_status = "Acknowledged"
        alert.updated_by = principal.audit_label

        record_alert_audit(
            db,
            alert=alert,
            action="night_watch_acknowledged",
            principal=principal,
            from_status=current_status,
            to_status=alert.lifecycle_status,
            note=clean_remarks or f"Alert acknowledged by {principal.audit_label}; auto-escalation stopped.",
        )
        esc_event = NightWatchEscalationEvent(
            alert_id=alert.id,
            escalation_level=0,
            event_type="escalation_stopped",
            target_officer_id=alert.assigned_officer_id,
            target_officer_name=alert.assigned_officer,
            previous_status=current_status,
            new_status=alert.lifecycle_status,
            actor_name=principal.audit_label,
            actor_role=principal.primary_role,
            acted_by_user_id=principal.user_id,
            reason=clean_remarks or "Officer acknowledged alert; escalation chain stopped.",
            created_at=now_utc,
        )
        db.add(esc_event)

    elif norm_action == "investigate":
        if not alert.acknowledged:
            alert.acknowledged = True
            alert.acknowledged_by = principal.audit_label
            alert.acknowledged_at = now_utc
        alert.lifecycle_status = "In Progress"
        alert.response_status = "RRT En Route"
        alert.updated_by = principal.audit_label

        record_alert_audit(
            db,
            alert=alert,
            action="night_watch_investigating",
            principal=principal,
            from_status=current_status,
            to_status="In Progress",
            note=clean_remarks or f"Officer {principal.audit_label} marked alert as Investigating.",
            metadata={"response_status": alert.response_status},
        )
        esc_event = NightWatchEscalationEvent(
            alert_id=alert.id,
            escalation_level=0,
            event_type="escalation_stopped",
            target_officer_id=alert.assigned_officer_id,
            target_officer_name=alert.assigned_officer,
            previous_status=current_status,
            new_status="In Progress",
            actor_name=principal.audit_label,
            actor_role=principal.primary_role,
            acted_by_user_id=principal.user_id,
            reason=clean_remarks or "Officer began field investigation; escalation stopped.",
            created_at=now_utc,
        )
        db.add(esc_event)

    elif norm_action == "action_taken":
        if not alert.acknowledged:
            alert.acknowledged = True
            alert.acknowledged_by = principal.audit_label
            alert.acknowledged_at = now_utc
        alert.lifecycle_status = "In Progress"
        alert.response_status = "On Scene"
        alert.updated_by = principal.audit_label
        if clean_remarks:
            existing_notes = (alert.resolution_notes or "").strip()
            alert.resolution_notes = (
                f"{existing_notes}\n[{now_utc.strftime('%H:%M UTC')} Action Taken] {clean_remarks}".strip()
                if existing_notes
                else f"[Action Taken] {clean_remarks}"
            )

        record_alert_audit(
            db,
            alert=alert,
            action="night_watch_action_taken",
            principal=principal,
            from_status=current_status,
            to_status="In Progress",
            note=clean_remarks or f"Field mitigation action recorded by {principal.audit_label}.",
            metadata={"response_status": alert.response_status},
        )
        esc_event = NightWatchEscalationEvent(
            alert_id=alert.id,
            escalation_level=0,
            event_type="action_taken",
            target_officer_id=alert.assigned_officer_id,
            target_officer_name=alert.assigned_officer,
            previous_status=current_status,
            new_status="In Progress",
            actor_name=principal.audit_label,
            actor_role=principal.primary_role,
            acted_by_user_id=principal.user_id,
            reason=clean_remarks or "Officer recorded on-scene mitigation action.",
            created_at=now_utc,
        )
        db.add(esc_event)

    elif norm_action == "resolve":
        if not alert.acknowledged:
            alert.acknowledged = True
            alert.acknowledged_by = principal.audit_label
            alert.acknowledged_at = now_utc
        alert.lifecycle_status = "Resolved"
        alert.response_status = "Area Cleared"
        alert.resolved_at = now_utc
        alert.resolved_by = principal.audit_label
        if clean_remarks:
            alert.resolution_notes = clean_remarks
        alert.updated_by = principal.audit_label

        cancelled = _cancel_pending_retries_for_alert(
            db, alert.id, "Cancelled upon alert resolution.", now_utc
        )
        record_alert_audit(
            db,
            alert=alert,
            action="night_watch_resolved",
            principal=principal,
            from_status=current_status,
            to_status="Resolved",
            note=clean_remarks or f"Alert resolved by {principal.audit_label}.",
            metadata={"cancelled_retries": cancelled},
        )
        esc_event = NightWatchEscalationEvent(
            alert_id=alert.id,
            escalation_level=0,
            event_type="escalation_stopped",
            target_officer_id=alert.assigned_officer_id,
            target_officer_name=alert.assigned_officer,
            previous_status=current_status,
            new_status="Resolved",
            actor_name=principal.audit_label,
            actor_role=principal.primary_role,
            acted_by_user_id=principal.user_id,
            reason=clean_remarks or "Alert resolved by officer; escalation closed.",
            created_at=now_utc,
        )
        db.add(esc_event)

    elif norm_action == "escalate":
        policy = resolve_policy_for_alert(db, alert, settings=cfg)
        existing_levels = list(
            db.scalars(
                select(NightWatchEscalationEvent.escalation_level).where(
                    NightWatchEscalationEvent.alert_id == alert.id,
                    NightWatchEscalationEvent.event_type.in_(
                        ["initial_dispatch", "auto_escalated", "manual_escalated"]
                    ),
                )
            ).all()
        )
        next_level = min(10, (max(existing_levels) if existing_levels else 0) + 1)

        target_off: ForestOfficer | None = None
        if target_officer_id is not None:
            target_off = db.get(ForestOfficer, target_officer_id)
            if target_off is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Target escalation officer not found.",
                )
            ok_off, err_off = is_officer_eligible_for_escalation(
                _officer_to_candidate(target_off),
                alert_forest_range=alert.forest_range,
            )
            if not ok_off:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=err_off or "Target officer is inactive or ineligible for escalation.",
                )
        else:
            # Auto-pick next eligible supervisor or backup officer from policy
            for candidate_id in (policy.supervisor_officer_id, policy.backup_officer_id):
                if not candidate_id:
                    continue
                cand_orm = db.get(ForestOfficer, uuid.UUID(candidate_id))
                if cand_orm is None or cand_orm.id == alert.assigned_officer_id:
                    continue
                ok_off, _ = is_officer_eligible_for_escalation(
                    _officer_to_candidate(cand_orm),
                    alert_forest_range=alert.forest_range,
                )
                if ok_off:
                    target_off = cand_orm
                    break
            if target_off is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="No eligible backup or supervisor officer found. Specify target_officer_id explicitly.",
                )

        prev_officer_id = alert.assigned_officer_id
        alert.assigned_officer_id = target_off.id
        alert.assigned_officer = target_off.name
        alert.assigned_at = now_utc
        alert.assigned_by = principal.audit_label
        alert.updated_by = principal.audit_label

        esc_event = NightWatchEscalationEvent(
            alert_id=alert.id,
            policy_id=uuid.UUID(policy.policy_id) if policy.policy_id else None,
            escalation_level=next_level,
            event_type="manual_escalated",
            target_officer_id=target_off.id,
            target_officer_name=target_off.name,
            previous_officer_id=prev_officer_id,
            previous_status=current_status,
            new_status=alert.lifecycle_status,
            actor_name=principal.audit_label,
            actor_role=principal.primary_role,
            acted_by_user_id=principal.user_id,
            reason=clean_remarks or f"Manually escalated to {target_off.name} ({target_off.role}).",
            created_at=now_utc,
        )
        db.add(esc_event)

        record_alert_audit(
            db,
            alert=alert,
            action="night_watch_manual_escalated",
            principal=principal,
            from_status=current_status,
            to_status=alert.lifecycle_status,
            note=clean_remarks or f"Manually escalated to {target_off.name} ({target_off.role}) at Level {next_level}.",
            metadata={
                "escalation_level": next_level,
                "target_officer_id": str(target_off.id),
                "target_officer_name": target_off.name,
            },
        )

        channels_to_use = notify_channels if notify_channels else list(policy.channels)
        deliveries = dispatch_night_watch_notification(
            db,
            alert=alert,
            officer=target_off,
            channels=channels_to_use,
            escalation_level=next_level,
            routing_basis="manual_escalation",
            max_retries=policy.max_notification_retries,
            principal=principal,
            settings=cfg,
            http_client=http_client,
        )

    db.commit()
    db.refresh(alert)
    if esc_event is not None:
        db.refresh(esc_event)
    for d in deliveries:
        db.refresh(d)

    return {
        "alert": alert,
        "escalation_event": esc_event,
        "deliveries": deliveries,
    }
