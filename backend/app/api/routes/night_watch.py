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

from datetime import datetime
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models import (
    Alert,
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
from app.schemas.common import PaginatedResponse
from app.schemas.night_watch import (
    NightWatchDashboardResponse,
    NightWatchEventIngestRequest,
    NightWatchEventResponse,
    NightWatchRecoveryResponse,
    NightWatchScheduleAuditLogResponse,
    NightWatchScheduleCreate,
    NightWatchScheduleResponse,
    NightWatchScheduleUpdate,
    NightWatchStatusResponse,
    NightWatchZoneConfigUpdate,
    NightWatchZoneItem,
)
from app.services.alert_decision_engine import get_alert_detail_bundle
from app.services.filters import apply_date_window, paginate_select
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
