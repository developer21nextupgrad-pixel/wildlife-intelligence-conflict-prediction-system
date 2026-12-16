"""REST API routes for WICPS Night Watch & Smart Emergency Alert System (Part 1).

All endpoints require authentication via WICPS's existing JWT/RBAC layer (``require_roles``)
and enforce range-level access control (``resolve_principal_allowed_ranges`` /
``assert_night_watch_range_access``) so range-scoped officers and reviewers cannot read or
modify schedules, zones, events, or alerts outside their assigned forest range(s).

Outbound WhatsApp/SMS notifications are strictly deferred to Part 2; Night Watch alerts are
created inside WICPS's unified ``alerts`` table with ``notification_ready=true`` and structured
``notification_payload_json``.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models import (
    Alert,
    AlertDeliveryAttempt,
    ForestOfficer,
    NightWatchEscalationEvent,
    NightWatchEventRecord,
    NightWatchSchedule,
    NightWatchScheduleAuditLog,
    RiskZone,
)
from app.schemas.alert import (
    AlertAuditLogResponse,
    AlertDeliveryResponse,
    AlertDetailResponse,
    AlertRecommendationItem,
    AlertResponse,
    NotificationChannelStatusItem,
)
from app.schemas.animal_intelligence import ForestOfficerResponse
from app.schemas.common import PaginatedResponse
from app.schemas.night_watch import (
    NightWatchAlertActionRequest,
    NightWatchDashboardResponse,
    NightWatchEscalationEventResponse,
    NightWatchEscalationPolicyCreate,
    NightWatchEscalationPolicyResponse,
    NightWatchEscalationPolicyUpdate,
    NightWatchEscalationSweepResponse,
    NightWatchEventIngestRequest,
    NightWatchEventResponse,
    NightWatchNotificationStatusResponse,
    NightWatchOfficerContactUpdate,
    NightWatchRecoveryResponse,
    NightWatchRetrySweepResponse,
    NightWatchScheduleAuditLogResponse,
    NightWatchScheduleCreate,
    NightWatchScheduleResponse,
    NightWatchScheduleUpdate,
    NightWatchStatusResponse,
    NightWatchZoneConfigUpdate,
    NightWatchZoneItem,
    WhatsAppWebhookResultResponse,
)
from app.services.alert_decision_engine import (
    get_alert_detail_bundle,
    get_notification_channel_status,
)
from app.services.filters import apply_date_window, paginate_select
from app.services.night_watch_delivery_core import mask_phone_number, normalize_e164_phone
from app.services.night_watch_escalation_service import (
    create_escalation_policy,
    evaluate_pending_escalations,
    list_escalation_policies,
    manual_retry_delivery_attempt,
    perform_night_watch_alert_action,
    process_due_notification_retries,
    update_escalation_policy,
)
from app.services.night_watch_service import (
    assert_night_watch_range_access,
    build_night_watch_dashboard,
    build_night_watch_status,
    create_night_watch_event_record,
    create_night_watch_schedule,
    list_night_watch_zones,
    process_night_watch_event_record,
    resolve_principal_allowed_ranges,
    update_night_watch_schedule,
    upsert_night_watch_zone_config,
)
from app.services.night_watch_tasks import (
    get_night_watch_worker_manager,
    recover_failed_night_watch_events,
)
from app.services.whatsapp_cloud_service import (
    get_whatsapp_provider_status,
    process_meta_whatsapp_webhook,
    verify_meta_webhook_challenge,
)

router = APIRouter(prefix="/night-watch", tags=["Night Watch"])


# ---------------------------------------------------------------------------
# Status & Operational Dashboard
# ---------------------------------------------------------------------------


@router.get(
    "/status",
    response_model=NightWatchStatusResponse,
    summary="Get current Night Watch operational status and honest detection capability matrix",
)
def get_night_watch_status(
    forest_range: str | None = Query(default=None),
    risk_zone_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> NightWatchStatusResponse:
    target_range = forest_range
    if risk_zone_id is not None:
        rz = db.get(RiskZone, risk_zone_id)
        if rz is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Risk zone not found.",
            )
        target_range = rz.forest_range
    if target_range and target_range != "All":
        assert_night_watch_range_access(db, principal, target_range, action="status query")

    mgr = get_night_watch_worker_manager(settings)
    data = build_night_watch_status(
        db,
        forest_range=target_range if target_range and target_range != "All" else None,
        risk_zone_id=risk_zone_id,
        executor_mode=mgr.executor_mode,
        celery_configured=mgr.celery_configured,
        settings=settings,
    )
    return NightWatchStatusResponse(**data)


@router.get(
    "/dashboard",
    response_model=NightWatchDashboardResponse,
    summary="Get Night Watch event, suppression, and active alert summary for authorized ranges",
)
def get_night_watch_dashboard(
    window_hours: int = Query(default=24, ge=1, le=168),
    forest_range: str | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> NightWatchDashboardResponse:
    data = build_night_watch_dashboard(
        db,
        principal=principal,
        window_hours=window_hours,
        forest_range=forest_range,
        settings=settings,
    )
    return NightWatchDashboardResponse(
        **{
            **data,
            "recent_events": [
                NightWatchEventResponse.model_validate(item)
                for item in data.get("recent_events", [])
            ],
        }
    )


# ---------------------------------------------------------------------------
# Event Ingestion & Querying
# ---------------------------------------------------------------------------


@router.post(
    "/events/ingest",
    response_model=NightWatchEventResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ingest a wildlife/security/camera event into the Night Watch decision pipeline",
)
def ingest_night_watch_event(
    payload: NightWatchEventIngestRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> NightWatchEventResponse:
    if not settings.night_watch_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Night Watch monitoring module is currently disabled by configuration.",
        )

    # Enforce range-level RBAC before persisting event if range or zone was specified
    target_range = payload.forest_range
    if payload.risk_zone_id is not None:
        rz = db.get(RiskZone, payload.risk_zone_id)
        if rz is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Referenced risk_zone_id does not exist.",
            )
        target_range = target_range or rz.forest_range
    if target_range:
        assert_night_watch_range_access(db, principal, target_range, action="event ingestion")

    record, created = create_night_watch_event_record(
        db,
        payload.model_dump(),
        settings=settings,
    )
    db.commit()

    if payload.async_processing and created:
        mgr = get_night_watch_worker_manager(settings)
        task_id = mgr.submit_event_id(record.id, settings=settings)
        record.task_id = task_id[:128]
        db.commit()
        db.refresh(record)
        return NightWatchEventResponse.model_validate(record)

    processed = process_night_watch_event_record(
        db,
        record.id,
        principal=principal,
        settings=settings,
    )
    return NightWatchEventResponse.model_validate(processed)


@router.get(
    "/events",
    response_model=PaginatedResponse[NightWatchEventResponse],
    summary="List processed and logged Night Watch events with range-scoped filtering",
)
def list_night_watch_events(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    processing_status: str | None = Query(default=None),
    risk_category: str | None = Query(default=None),
    event_category: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    forest_range: str | None = Query(default=None),
    risk_zone_id: uuid.UUID | None = Query(default=None),
    notification_ready: bool | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    date_range: str | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> PaginatedResponse[NightWatchEventResponse]:
    allowed_ranges = resolve_principal_allowed_ranges(db, principal)
    stmt = select(NightWatchEventRecord)

    if forest_range and forest_range != "All":
        assert_night_watch_range_access(db, principal, forest_range, action="event listing")
        stmt = stmt.where(func.lower(NightWatchEventRecord.forest_range) == forest_range.strip().lower())
    elif allowed_ranges is not None:
        stmt = stmt.where(func.lower(NightWatchEventRecord.forest_range).in_(list(allowed_ranges)))

    if risk_zone_id is not None:
        rz = db.get(RiskZone, risk_zone_id)
        if rz is not None:
            assert_night_watch_range_access(db, principal, rz.forest_range, action="zone event listing")
        stmt = stmt.where(NightWatchEventRecord.risk_zone_id == risk_zone_id)

    if processing_status and processing_status != "All":
        stmt = stmt.where(NightWatchEventRecord.processing_status == processing_status.strip())
    if risk_category and risk_category != "All":
        stmt = stmt.where(NightWatchEventRecord.risk_category == risk_category.strip())
    if event_category and event_category != "All":
        stmt = stmt.where(NightWatchEventRecord.event_category == event_category.strip().upper())
    if source_type and source_type != "All":
        stmt = stmt.where(NightWatchEventRecord.source_type == source_type.strip().lower())
    if notification_ready is not None:
        stmt = stmt.where(NightWatchEventRecord.notification_ready.is_(notification_ready))

    stmt = apply_date_window(stmt, NightWatchEventRecord.created_at, date_from, date_to, date_range)
    stmt = stmt.order_by(desc(NightWatchEventRecord.created_at))

    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[NightWatchEventResponse](
        items=[NightWatchEventResponse.model_validate(item) for item in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get(
    "/events/{event_id}",
    response_model=NightWatchEventResponse,
    summary="Inspect a single Night Watch event record including scoring and suppression explanation",
)
def get_night_watch_event(
    event_id: uuid.UUID,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> NightWatchEventResponse:
    record = db.get(NightWatchEventRecord, event_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Night Watch event not found.",
        )
    assert_night_watch_range_access(db, principal, record.forest_range, action="event detail")
    return NightWatchEventResponse.model_validate(record)


# ---------------------------------------------------------------------------
# Unified Night Watch Alerts (Backed by Existing `alerts` Table)
# ---------------------------------------------------------------------------


@router.get(
    "/alerts",
    response_model=PaginatedResponse[AlertResponse],
    summary="List Night Watch alerts stored in WICPS's unified alerts table",
)
def list_night_watch_alerts(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    severity: str | None = Query(default=None),
    lifecycle_status: str | None = Query(default=None),
    forest_range: str | None = Query(default=None),
    risk_zone_id: uuid.UUID | None = Query(default=None),
    acknowledged: bool | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    date_range: str | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> PaginatedResponse[AlertResponse]:
    allowed_ranges = resolve_principal_allowed_ranges(db, principal)
    stmt = select(Alert).where(Alert.source_type == "night_watch")

    if forest_range and forest_range != "All":
        assert_night_watch_range_access(db, principal, forest_range, action="alert listing")
        stmt = stmt.where(func.lower(Alert.forest_range) == forest_range.strip().lower())
    elif allowed_ranges is not None:
        stmt = stmt.where(func.lower(Alert.forest_range).in_(list(allowed_ranges)))

    if risk_zone_id is not None:
        rz = db.get(RiskZone, risk_zone_id)
        if rz is not None:
            assert_night_watch_range_access(db, principal, rz.forest_range, action="zone alert listing")
        stmt = stmt.where(Alert.risk_zone_id == risk_zone_id)

    if severity and severity != "All":
        stmt = stmt.where(Alert.severity == severity.strip())
    if lifecycle_status and lifecycle_status != "All":
        stmt = stmt.where(Alert.lifecycle_status == lifecycle_status.strip())
    if acknowledged is not None:
        stmt = stmt.where(Alert.acknowledged.is_(acknowledged))

    stmt = apply_date_window(stmt, Alert.triggered_at, date_from, date_to, date_range)
    stmt = stmt.order_by(Alert.acknowledged.asc(), desc(Alert.triggered_at))

    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[AlertResponse](
        items=[AlertResponse.model_validate(item) for item in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get(
    "/alerts/{alert_id}",
    response_model=AlertDetailResponse,
    summary="Get complete Night Watch alert detail, recommendations, audit trail, and delivery logs",
)
def get_night_watch_alert_detail(
    alert_id: uuid.UUID,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> AlertDetailResponse:
    alert = db.get(Alert, alert_id)
    if alert is None or alert.source_type != "night_watch":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Night Watch alert not found.",
        )
    assert_night_watch_range_access(db, principal, alert.forest_range, action="alert detail")
    bundle = get_alert_detail_bundle(db, alert=alert, settings=settings)
    return AlertDetailResponse(
        alert=AlertResponse.model_validate(bundle["alert"]),
        allowed_transitions=bundle["allowed_transitions"],
        recommendations=[
            AlertRecommendationItem.model_validate(r) for r in bundle["recommendations"]
        ],
        advisory_notice=bundle["advisory_notice"],
        audit_logs=[AlertAuditLogResponse.model_validate(a) for a in bundle["audit_logs"]],
        deliveries=[AlertDeliveryResponse.model_validate(d) for d in bundle["deliveries"]],
        channel_status=[
            NotificationChannelStatusItem.model_validate(c) for c in bundle["channel_status"]
        ],
    )


# ---------------------------------------------------------------------------
# Schedule Management & Audit History
# ---------------------------------------------------------------------------


@router.get(
    "/schedules",
    response_model=list[NightWatchScheduleResponse],
    summary="List Night Watch monitoring schedules (global, range-level, and zone-level)",
)
def list_night_watch_schedules(
    scope_type: str | None = Query(default=None),
    forest_range: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> list[NightWatchScheduleResponse]:
    allowed_ranges = resolve_principal_allowed_ranges(db, principal)
    stmt = select(NightWatchSchedule).order_by(
        NightWatchSchedule.priority.asc(),
        NightWatchSchedule.created_at.asc(),
    )
    if scope_type and scope_type != "All":
        stmt = stmt.where(NightWatchSchedule.scope_type == scope_type.strip())
    if enabled is not None:
        stmt = stmt.where(NightWatchSchedule.enabled.is_(enabled))
    if forest_range and forest_range != "All":
        assert_night_watch_range_access(db, principal, forest_range, action="schedule listing")
        stmt = stmt.where(func.lower(NightWatchSchedule.forest_range) == forest_range.strip().lower())
    elif allowed_ranges is not None:
        stmt = stmt.where(
            or_(
                NightWatchSchedule.scope_type == "global",
                func.lower(NightWatchSchedule.forest_range).in_(list(allowed_ranges)),
            )
        )

    rows = list(db.scalars(stmt).all())
    return [NightWatchScheduleResponse.model_validate(row) for row in rows]


@router.post(
    "/schedules",
    response_model=NightWatchScheduleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new Night Watch schedule (writes immutable audit log)",
)
def create_schedule_endpoint(
    payload: NightWatchScheduleCreate,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> NightWatchScheduleResponse:
    sched = create_night_watch_schedule(
        db,
        name=payload.name,
        scope_type=payload.scope_type,
        forest_range=payload.forest_range,
        risk_zone_id=payload.risk_zone_id,
        start_time=payload.start_time,
        end_time=payload.end_time,
        timezone_name=payload.timezone_name,
        day_type=payload.day_type,
        days_of_week=payload.days_of_week,
        enabled=payload.enabled,
        priority=payload.priority,
        overrides=[item.model_dump(mode="json") for item in payload.overrides],
        notes=payload.notes,
        principal=principal,
    )
    return NightWatchScheduleResponse.model_validate(sched)


@router.patch(
    "/schedules/{schedule_id}",
    response_model=NightWatchScheduleResponse,
    summary="Update a Night Watch schedule, toggle activation, or modify overrides (writes audit log)",
)
def update_schedule_endpoint(
    schedule_id: uuid.UUID,
    payload: NightWatchScheduleUpdate,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> NightWatchScheduleResponse:
    raw_updates = payload.model_dump(exclude_unset=True)
    audit_note = raw_updates.pop("audit_note", None)
    if "overrides" in raw_updates and payload.overrides is not None:
        raw_updates["overrides"] = [item.model_dump(mode="json") for item in payload.overrides]

    sched = update_night_watch_schedule(
        db,
        schedule_id=schedule_id,
        updates=raw_updates,
        audit_note=audit_note,
        principal=principal,
    )
    return NightWatchScheduleResponse.model_validate(sched)


@router.get(
    "/schedules/{schedule_id}/audit-logs",
    response_model=list[NightWatchScheduleAuditLogResponse],
    summary="Retrieve immutable audit history for a Night Watch schedule",
)
def get_schedule_audit_logs(
    schedule_id: uuid.UUID,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> list[NightWatchScheduleAuditLogResponse]:
    sched = db.get(NightWatchSchedule, schedule_id)
    if sched is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Night Watch schedule not found.",
        )
    if sched.scope_type != "global":
        assert_night_watch_range_access(db, principal, sched.forest_range, action="schedule audit log view")

    logs = list(
        db.scalars(
            select(NightWatchScheduleAuditLog)
            .where(NightWatchScheduleAuditLog.schedule_id == schedule_id)
            .order_by(desc(NightWatchScheduleAuditLog.created_at))
        ).all()
    )
    return [NightWatchScheduleAuditLogResponse.model_validate(row) for row in logs]


# ---------------------------------------------------------------------------
# Restricted Zone Configuration (Over Existing RiskZones)
# ---------------------------------------------------------------------------


@router.get(
    "/zones",
    response_model=list[NightWatchZoneItem],
    summary="List existing RiskZones with their Night Watch monitoring configuration",
)
def list_zones_endpoint(
    forest_range: str | None = Query(default=None),
    district: str | None = Query(default=None),
    monitoring_enabled: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> list[NightWatchZoneItem]:
    items = list_night_watch_zones(
        db,
        principal=principal,
        forest_range=forest_range,
        district=district,
        monitoring_enabled=monitoring_enabled,
        settings=settings,
    )
    return [NightWatchZoneItem(**item) for item in items]


@router.patch(
    "/zones/{zone_id}/configuration",
    response_model=NightWatchZoneItem,
    summary="Update Night Watch configuration for an existing RiskZone",
)
def update_zone_configuration_endpoint(
    zone_id: uuid.UUID,
    payload: NightWatchZoneConfigUpdate,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    settings: Settings = Depends(get_settings),
) -> NightWatchZoneItem:
    item = upsert_night_watch_zone_config(
        db,
        zone_id=zone_id,
        updates=payload.model_dump(exclude_unset=True),
        principal=principal,
        settings=settings,
    )
    return NightWatchZoneItem(**item)


# ---------------------------------------------------------------------------
# Failed Task Recovery (Admin Only)
# ---------------------------------------------------------------------------


@router.post(
    "/tasks/recover",
    response_model=NightWatchRecoveryResponse,
    summary="Retry failed/queued Night Watch events whose backoff window has elapsed (admin only)",
)
def recover_night_watch_tasks_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
    settings: Settings = Depends(get_settings),
) -> NightWatchRecoveryResponse:
    _ = principal
    summary = recover_failed_night_watch_events(settings=settings, limit=limit)
    return NightWatchRecoveryResponse(**summary)


# ---------------------------------------------------------------------------
# Part 2: Officer Alert Lifecycle Actions & Escalation Timeline
# ---------------------------------------------------------------------------


def _load_night_watch_alert_or_404(db: Session, alert_id: uuid.UUID) -> Alert:
    alert = db.get(Alert, alert_id)
    if alert is None or alert.source_type != "night_watch":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Night Watch alert not found.",
        )
    return alert


@router.post(
    "/alerts/{alert_id}/acknowledge",
    response_model=AlertResponse,
    summary="Acknowledge a Night Watch alert and stop automatic escalation",
)
def acknowledge_night_watch_alert(
    alert_id: uuid.UUID,
    payload: NightWatchAlertActionRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> AlertResponse:
    alert = _load_night_watch_alert_or_404(db, alert_id)
    res = perform_night_watch_alert_action(
        db,
        alert=alert,
        action="acknowledge",
        principal=principal,
        remarks=payload.remarks if payload else None,
        settings=settings,
    )
    return AlertResponse.model_validate(res["alert"])


@router.post(
    "/alerts/{alert_id}/investigate",
    response_model=AlertResponse,
    summary="Mark a Night Watch alert as Investigating (In Progress)",
)
def investigate_night_watch_alert(
    alert_id: uuid.UUID,
    payload: NightWatchAlertActionRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> AlertResponse:
    alert = _load_night_watch_alert_or_404(db, alert_id)
    res = perform_night_watch_alert_action(
        db,
        alert=alert,
        action="investigate",
        principal=principal,
        remarks=payload.remarks if payload else None,
        settings=settings,
    )
    return AlertResponse.model_validate(res["alert"])


@router.post(
    "/alerts/{alert_id}/action-taken",
    response_model=AlertResponse,
    summary="Record field mitigation action taken for a Night Watch alert",
)
def action_taken_night_watch_alert(
    alert_id: uuid.UUID,
    payload: NightWatchAlertActionRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> AlertResponse:
    alert = _load_night_watch_alert_or_404(db, alert_id)
    res = perform_night_watch_alert_action(
        db,
        alert=alert,
        action="action_taken",
        principal=principal,
        remarks=payload.remarks if payload else None,
        settings=settings,
    )
    return AlertResponse.model_validate(res["alert"])


@router.post(
    "/alerts/{alert_id}/resolve",
    response_model=AlertResponse,
    summary="Resolve a Night Watch alert, stop escalation, and cancel pending retries",
)
def resolve_night_watch_alert(
    alert_id: uuid.UUID,
    payload: NightWatchAlertActionRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> AlertResponse:
    alert = _load_night_watch_alert_or_404(db, alert_id)
    res = perform_night_watch_alert_action(
        db,
        alert=alert,
        action="resolve",
        principal=principal,
        remarks=payload.remarks if payload else None,
        settings=settings,
    )
    return AlertResponse.model_validate(res["alert"])


@router.post(
    "/alerts/{alert_id}/escalate",
    response_model=AlertResponse,
    summary="Manually escalate a Night Watch alert to backup or supervisor officer",
)
def manual_escalate_night_watch_alert(
    alert_id: uuid.UUID,
    payload: NightWatchAlertActionRequest | None = None,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> AlertResponse:
    alert = _load_night_watch_alert_or_404(db, alert_id)
    res = perform_night_watch_alert_action(
        db,
        alert=alert,
        action="escalate",
        principal=principal,
        remarks=payload.remarks if payload else None,
        target_officer_id=payload.target_officer_id if payload else None,
        notify_channels=list(payload.notify_channels) if payload and payload.notify_channels else None,
        settings=settings,
    )
    return AlertResponse.model_validate(res["alert"])


@router.get(
    "/alerts/{alert_id}/escalations",
    response_model=list[NightWatchEscalationEventResponse],
    summary="Get immutable escalation and officer-response timeline for a Night Watch alert",
)
def list_night_watch_alert_escalations(
    alert_id: uuid.UUID,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> list[NightWatchEscalationEventResponse]:
    alert = _load_night_watch_alert_or_404(db, alert_id)
    assert_night_watch_range_access(db, principal, alert.forest_range, action="escalation history")
    rows = list(
        db.scalars(
            select(NightWatchEscalationEvent)
            .where(NightWatchEscalationEvent.alert_id == alert_id)
            .order_by(desc(NightWatchEscalationEvent.created_at))
        ).all()
    )
    return [NightWatchEscalationEventResponse.model_validate(r) for r in rows]


# ---------------------------------------------------------------------------
# Part 2: Escalation Policy CRUD & Manual Sweep Trigger
# ---------------------------------------------------------------------------


@router.get(
    "/escalation-policies",
    response_model=list[NightWatchEscalationPolicyResponse],
    summary="List configurable Night Watch escalation policies (global, range, zone)",
)
def list_escalation_policies_endpoint(
    scope_type: str | None = Query(default=None),
    forest_range: str | None = Query(default=None),
    enabled: bool | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> list[NightWatchEscalationPolicyResponse]:
    rows = list_escalation_policies(
        db,
        principal=principal,
        scope_type=scope_type,
        forest_range=forest_range,
        enabled=enabled,
    )
    return [NightWatchEscalationPolicyResponse.model_validate(r) for r in rows]


@router.post(
    "/escalation-policies",
    response_model=NightWatchEscalationPolicyResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a Night Watch escalation policy (reviewer/admin only)",
)
def create_escalation_policy_endpoint(
    payload: NightWatchEscalationPolicyCreate,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> NightWatchEscalationPolicyResponse:
    row = create_escalation_policy(db, payload=payload.model_dump(), principal=principal)
    return NightWatchEscalationPolicyResponse.model_validate(row)


@router.patch(
    "/escalation-policies/{policy_id}",
    response_model=NightWatchEscalationPolicyResponse,
    summary="Update a Night Watch escalation policy (reviewer/admin only)",
)
def update_escalation_policy_endpoint(
    policy_id: uuid.UUID,
    payload: NightWatchEscalationPolicyUpdate,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> NightWatchEscalationPolicyResponse:
    row = update_escalation_policy(
        db,
        policy_id=policy_id,
        updates=payload.model_dump(exclude_unset=True),
        principal=principal,
    )
    return NightWatchEscalationPolicyResponse.model_validate(row)


@router.post(
    "/escalations/evaluate",
    response_model=NightWatchEscalationSweepResponse,
    summary="Evaluate unacknowledged Night Watch alerts for timeout escalation (reviewer/admin)",
)
def evaluate_escalations_endpoint(
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    settings: Settings = Depends(get_settings),
) -> NightWatchEscalationSweepResponse:
    _ = principal
    summary = evaluate_pending_escalations(db, limit=limit, settings=settings)
    return NightWatchEscalationSweepResponse(**summary)


# ---------------------------------------------------------------------------
# Part 2: Notification Monitoring, Status & Retry Endpoints
# ---------------------------------------------------------------------------


@router.get(
    "/notifications/status",
    response_model=NightWatchNotificationStatusResponse,
    summary="Get honest Meta WhatsApp Cloud API & notification channel readiness and queue counts",
)
def get_night_watch_notification_status(
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    settings: Settings = Depends(get_settings),
) -> NightWatchNotificationStatusResponse:
    allowed_ranges = resolve_principal_allowed_ranges(db, principal)
    nw_alert_ids = select(Alert.id).where(Alert.source_type == "night_watch")
    if allowed_ranges is not None:
        nw_alert_ids = nw_alert_ids.where(func.lower(Alert.forest_range).in_(list(allowed_ranges)))

    rows = list(
        db.scalars(
            select(AlertDeliveryAttempt).where(AlertDeliveryAttempt.alert_id.in_(nw_alert_ids))
        ).all()
    )
    totals: dict[str, int] = {}
    retrying = 0
    dead_letter = 0
    for r in rows:
        st = (r.status or "UNKNOWN").upper()
        totals[st] = totals.get(st, 0) + 1
        if st == "RETRYING":
            retrying += 1
        if r.dead_lettered_at is not None:
            dead_letter += 1

    return NightWatchNotificationStatusResponse(
        generated_at_utc=datetime.now(timezone.utc),
        whatsapp=get_whatsapp_provider_status(settings),
        channels=get_notification_channel_status(settings),
        totals_by_status=totals,
        retrying_queue_count=retrying,
        dead_letter_count=dead_letter,
    )


@router.get(
    "/notifications",
    response_model=PaginatedResponse[AlertDeliveryResponse],
    summary="List Night Watch notification delivery attempts with provider status & retry metadata",
)
def list_night_watch_notifications(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    channel: str | None = Query(default=None),
    delivery_status: str | None = Query(default=None, alias="status"),
    alert_id: uuid.UUID | None = Query(default=None),
    forest_range: str | None = Query(default=None),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> PaginatedResponse[AlertDeliveryResponse]:
    allowed_ranges = resolve_principal_allowed_ranges(db, principal)
    alert_filter = select(Alert.id).where(Alert.source_type == "night_watch")
    if forest_range and forest_range != "All":
        assert_night_watch_range_access(db, principal, forest_range, action="notification listing")
        alert_filter = alert_filter.where(func.lower(Alert.forest_range) == forest_range.strip().lower())
    elif allowed_ranges is not None:
        alert_filter = alert_filter.where(func.lower(Alert.forest_range).in_(list(allowed_ranges)))

    stmt = select(AlertDeliveryAttempt).where(AlertDeliveryAttempt.alert_id.in_(alert_filter))
    if alert_id is not None:
        stmt = stmt.where(AlertDeliveryAttempt.alert_id == alert_id)
    if channel and channel != "All":
        stmt = stmt.where(func.lower(AlertDeliveryAttempt.channel) == channel.strip().lower())
    if delivery_status and delivery_status != "All":
        stmt = stmt.where(func.upper(AlertDeliveryAttempt.status) == delivery_status.strip().upper())

    stmt = stmt.order_by(desc(AlertDeliveryAttempt.attempted_at))
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[AlertDeliveryResponse](
        items=[AlertDeliveryResponse.model_validate(item) for item in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.post(
    "/notifications/{delivery_id}/retry",
    response_model=AlertDeliveryResponse,
    summary="Manually retry a failed or retrying Night Watch notification (reviewer/admin)",
)
def retry_night_watch_notification_endpoint(
    delivery_id: uuid.UUID,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    settings: Settings = Depends(get_settings),
) -> AlertDeliveryResponse:
    row = manual_retry_delivery_attempt(
        db,
        delivery_id=delivery_id,
        principal=principal,
        settings=settings,
    )
    return AlertDeliveryResponse.model_validate(row)


@router.post(
    "/notifications/process-retries",
    response_model=NightWatchRetrySweepResponse,
    summary="Process due Night Watch notification retries (admin only)",
)
def process_night_watch_retries_endpoint(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
    settings: Settings = Depends(get_settings),
) -> NightWatchRetrySweepResponse:
    _ = principal
    summary = process_due_notification_retries(db, limit=limit, settings=settings)
    return NightWatchRetrySweepResponse(**summary)


@router.patch(
    "/officers/{officer_id}/contact",
    response_model=ForestOfficerResponse,
    summary="Update an authorized officer's WhatsApp E.164 phone, opt-in, and duty flags (reviewer/admin)",
)
def update_officer_contact_endpoint(
    officer_id: uuid.UUID,
    payload: NightWatchOfficerContactUpdate,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> ForestOfficerResponse:
    officer = db.get(ForestOfficer, officer_id)
    if officer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Forest officer not found.",
        )
    assert_night_watch_range_access(db, principal, officer.forest_range, action="officer contact update")
    updates = payload.model_dump(exclude_unset=True)
    if "whatsapp_phone" in updates:
        raw_phone = updates["whatsapp_phone"]
        if raw_phone is None or str(raw_phone).strip() == "":
            officer.whatsapp_phone = None
        else:
            ok, digits, err = normalize_e164_phone(raw_phone)
            if not ok or not digits:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=err or "Invalid E.164 WhatsApp phone number.",
                )
            officer.whatsapp_phone = f"+{digits}"
    for field in ("whatsapp_opt_in", "sms_opt_in", "notification_enabled", "on_duty", "is_active"):
        if field in updates and updates[field] is not None:
            setattr(officer, field, bool(updates[field]))
    db.commit()
    db.refresh(officer)
    resp = ForestOfficerResponse.model_validate(officer)
    resp.has_whatsapp_phone = bool(officer.whatsapp_phone)
    resp.whatsapp_phone_masked = mask_phone_number(officer.whatsapp_phone)
    return resp


# ---------------------------------------------------------------------------
# Part 2: Official Meta WhatsApp Cloud API Webhook (Verification & Delivery Receipts)
# ---------------------------------------------------------------------------


@router.get(
    "/webhooks/whatsapp",
    response_class=PlainTextResponse,
    summary="Meta WhatsApp Cloud API webhook verification challenge",
)
def verify_whatsapp_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
    settings: Settings = Depends(get_settings),
) -> Response:
    ok, challenge, err = verify_meta_webhook_challenge(
        hub_mode=hub_mode,
        hub_verify_token=hub_verify_token,
        hub_challenge=hub_challenge,
        expected_verify_token=settings.whatsapp_webhook_verify_token,
    )
    if not ok or challenge is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=err or "WhatsApp webhook verification failed.",
        )
    return PlainTextResponse(content=challenge, status_code=status.HTTP_200_OK)


@router.post(
    "/webhooks/whatsapp",
    response_model=WhatsAppWebhookResultResponse,
    summary="Meta WhatsApp Cloud API signed delivery status callback (SENT/DELIVERED/READ/FAILED)",
)
async def receive_whatsapp_webhook(
    request: Request,
    x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> WhatsAppWebhookResultResponse:
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8")) if raw_body else {}
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON webhook payload.",
        )
    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Webhook payload must be a JSON object.",
        )

    result = process_meta_whatsapp_webhook(
        db,
        raw_body=raw_body,
        payload=payload,
        signature_header=x_hub_signature_256,
        settings=settings,
    )
    if not result["signature_verified"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=result.get("error") or "Invalid WhatsApp webhook signature.",
        )
    return WhatsAppWebhookResultResponse(
        signature_verified=True,
        processed_count=result["processed_count"],
        applied_count=result["applied_count"],
        duplicate_count=result["duplicate_count"],
        ignored_count=result["ignored_count"],
    )
