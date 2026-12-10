from datetime import datetime, timezone
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from app.core.database import get_db, is_postgres_backend
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models import Alert, AlertDeliveryAttempt
from app.schemas.alert import (
    AlertAcknowledgeRequest,
    AlertAssignRequest,
    AlertAuditLogResponse,
    AlertCreate,
    AlertDeliveryResponse,
    AlertDetailResponse,
    AlertGenerateRequest,
    AlertGenerateResponse,
    AlertNotifyRequest,
    AlertNotifyResponse,
    AlertRecommendationItem,
    AlertResponse,
    AlertSummaryResponse,
    AlertTransitionRequest,
    AlertUpdate,
    InAppNotificationItem,
    NotificationChannelStatusItem,
)
from app.schemas.common import PaginatedResponse
from app.services.alert_decision_engine import (
    acknowledge_alert_lifecycle,
    assign_alert_to_officer,
    build_alert_recommendations,
    compute_alert_summary,
    dispatch_alert_notifications,
    generate_risk_alerts_from_forecast,
    get_alert_detail_bundle,
    get_notification_channel_status,
    infer_lifecycle_status,
    record_alert_audit,
    transition_alert_lifecycle,
)
from app.services.filters import apply_date_window, apply_division_filter, paginate_select
from app.services.spatial import make_point_geom, resolve_village_id

router = APIRouter(prefix="/alerts", tags=["Alerts"])


@router.get(
    "",
    response_model=PaginatedResponse[AlertResponse],
    dependencies=[Depends(require_roles("operator"))],
)
def list_alerts(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    division: str | None = Query(default=None),
    district: str | None = Query(default=None),
    forest_range: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    acknowledged: bool | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    lifecycle_status: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    assigned_officer_id: uuid.UUID | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    date_range: str | None = Query(default=None),
    is_demo: bool | None = Query(default=None),
    search: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AlertResponse]:
    stmt = select(Alert)
    stmt = apply_division_filter(
        stmt,
        division or district,
        [Alert.district, Alert.forest_range, Alert.affected_village, Alert.title, Alert.message],
    )
    if forest_range and forest_range != "All":
        stmt = stmt.where(Alert.forest_range.ilike(f"%{forest_range.strip()}%"))
    if severity and severity != "All":
        if severity in {"Medium", "Moderate"}:
            stmt = stmt.where(Alert.severity.in_(["Medium", "Moderate"]))
        else:
            stmt = stmt.where(Alert.severity == severity)
    if acknowledged is not None:
        stmt = stmt.where(Alert.acknowledged == acknowledged)
    if status_filter and status_filter != "All":
        stmt = stmt.where(Alert.response_status == status_filter)
    if lifecycle_status and lifecycle_status != "All":
        stmt = stmt.where(Alert.lifecycle_status == lifecycle_status)
    if source_type and source_type != "All":
        stmt = stmt.where(Alert.source_type == source_type)
    if assigned_officer_id is not None:
        stmt = stmt.where(Alert.assigned_officer_id == assigned_officer_id)
    if is_demo is not None:
        stmt = stmt.where(Alert.is_demo == is_demo)
    if search and search.strip():
        q = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                Alert.title.ilike(q),
                Alert.message.ilike(q),
                Alert.affected_village.ilike(q),
                Alert.species.ilike(q),
                Alert.forest_range.ilike(q),
            )
        )

    stmt = apply_date_window(stmt, Alert.triggered_at, date_from, date_to, date_range)
    stmt = stmt.order_by(Alert.acknowledged.asc(), Alert.triggered_at.desc())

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
    "/summary",
    response_model=AlertSummaryResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_alerts_summary(
    division: str | None = Query(default=None),
    forest_range: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> AlertSummaryResponse:
    summary = compute_alert_summary(db, division=division, forest_range=forest_range)
    return AlertSummaryResponse.model_validate(summary)


@router.post(
    "/generate-from-prediction",
    response_model=AlertGenerateResponse,
)
def generate_alerts_from_prediction(
    payload: AlertGenerateRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> AlertGenerateResponse:
    result = generate_risk_alerts_from_forecast(
        db,
        principal=principal,
        horizon_hours=payload.horizon_hours,
        division=payload.division,
        species=payload.species,
        min_severity=payload.min_severity,
        data_mode=payload.data_mode,
        notify_channels=list(payload.notify_channels),
    )
    return AlertGenerateResponse(
        horizon_hours=result["horizon_hours"],
        prediction_timestamp=result["prediction_timestamp"],
        scoring_version=result["scoring_version"],
        evaluated_zones_count=result["evaluated_zones_count"],
        eligible_zones_count=result["eligible_zones_count"],
        generated_count=result["generated_count"],
        skipped_duplicates_count=result["skipped_duplicates_count"],
        prediction_available=result["prediction_available"],
        advisory_notice=result["advisory_notice"],
        status_message=result["status_message"],
        generated_alerts=[AlertResponse.model_validate(a) for a in result["generated_alerts"]],
        skipped_zone_refs=result["skipped_zone_refs"],
    )


@router.get(
    "/notifications/status",
    response_model=list[NotificationChannelStatusItem],
    dependencies=[Depends(require_roles("operator"))],
)
def notification_channels_status() -> list[NotificationChannelStatusItem]:
    return [NotificationChannelStatusItem.model_validate(item) for item in get_notification_channel_status()]


@router.get(
    "/notifications/in-app",
    response_model=list[InAppNotificationItem],
    dependencies=[Depends(require_roles("operator"))],
)
def list_in_app_notifications(
    unread_only: bool = Query(default=False),
    limit: int = Query(default=30, ge=1, le=100),
    db: Session = Depends(get_db),
) -> list[InAppNotificationItem]:
    stmt = (
        select(AlertDeliveryAttempt, Alert)
        .join(Alert, Alert.id == AlertDeliveryAttempt.alert_id)
        .where(
            AlertDeliveryAttempt.channel == "in_app",
            AlertDeliveryAttempt.status == "delivered",
        )
    )
    if unread_only:
        stmt = stmt.where(AlertDeliveryAttempt.read_at.is_(None))
    stmt = stmt.order_by(desc(AlertDeliveryAttempt.attempted_at)).limit(limit)
    rows = db.execute(stmt).all()
    return [
        InAppNotificationItem(
            delivery_id=attempt.id,
            alert_id=alert.id,
            alert_title=alert.title,
            severity=alert.severity,
            lifecycle_status=infer_lifecycle_status(alert),
            species=alert.species,
            affected_village=alert.affected_village,
            district=alert.district,
            recipient_name=attempt.officer_name,
            status=attempt.status,
            detail=attempt.detail,
            read_at=attempt.read_at,
            created_at=attempt.attempted_at,
        )
        for attempt, alert in rows
    ]


@router.post(
    "/notifications/{delivery_id}/read",
    response_model=AlertDeliveryResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def mark_in_app_notification_read(
    delivery_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> AlertDeliveryResponse:
    attempt = db.get(AlertDeliveryAttempt, delivery_id)
    if not attempt:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Notification delivery record not found."
        )
    if attempt.read_at is None:
        attempt.read_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(attempt)
    return AlertDeliveryResponse.model_validate(attempt)


@router.get(
    "/{alert_id}/detail",
    response_model=AlertDetailResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_alert_detail(alert_id: uuid.UUID, db: Session = Depends(get_db)) -> AlertDetailResponse:
    record = db.get(Alert, alert_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    bundle = get_alert_detail_bundle(db, alert=record)
    return AlertDetailResponse(
        alert=AlertResponse.model_validate(bundle["alert"]),
        allowed_transitions=bundle["allowed_transitions"],
        recommendations=[AlertRecommendationItem.model_validate(r) for r in bundle["recommendations"]],
        advisory_notice=bundle["advisory_notice"],
        audit_logs=[AlertAuditLogResponse.model_validate(a) for a in bundle["audit_logs"]],
        deliveries=[AlertDeliveryResponse.model_validate(d) for d in bundle["deliveries"]],
        channel_status=[
            NotificationChannelStatusItem.model_validate(c) for c in bundle["channel_status"]
        ],
    )


@router.post(
    "/{alert_id}/acknowledge",
    response_model=AlertResponse,
)
def acknowledge_alert(
    alert_id: uuid.UUID,
    payload: AlertAcknowledgeRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> AlertResponse:
    record = db.get(Alert, alert_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    updated = acknowledge_alert_lifecycle(
        db,
        alert=record,
        principal=principal,
        note=payload.note if payload else None,
    )
    return AlertResponse.model_validate(updated)


@router.post(
    "/{alert_id}/assign",
    response_model=AlertResponse,
)
def assign_alert(
    alert_id: uuid.UUID,
    payload: AlertAssignRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    db: Session = Depends(get_db),
) -> AlertResponse:
    record = db.get(Alert, alert_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    updated, _ = assign_alert_to_officer(
        db,
        alert=record,
        officer_id=payload.officer_id,
        principal=principal,
        note=payload.note,
        notify_channels=list(payload.notify_channels),
    )
    return AlertResponse.model_validate(updated)


@router.post(
    "/{alert_id}/transition",
    response_model=AlertResponse,
)
def transition_alert(
    alert_id: uuid.UUID,
    payload: AlertTransitionRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> AlertResponse:
    record = db.get(Alert, alert_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    updated = transition_alert_lifecycle(
        db,
        alert=record,
        target_status=payload.target_status,
        principal=principal,
        note=payload.note,
        response_status=payload.response_status,
    )
    return AlertResponse.model_validate(updated)


@router.post(
    "/{alert_id}/notify",
    response_model=AlertNotifyResponse,
)
def notify_alert(
    alert_id: uuid.UUID,
    payload: AlertNotifyRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    db: Session = Depends(get_db),
) -> AlertNotifyResponse:
    record = db.get(Alert, alert_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    result = dispatch_alert_notifications(
        db,
        alert=record,
        channels=list(payload.channels),
        principal=principal,
        officer_ids=payload.officer_ids,
        force_retry_failed=payload.force_retry_failed,
    )
    db.commit()
    for d in result["deliveries"]:
        db.refresh(d)
    return AlertNotifyResponse(
        alert_id=result["alert_id"],
        dispatched_count=result["dispatched_count"],
        skipped_duplicates_count=result["skipped_duplicates_count"],
        failed_count=result["failed_count"],
        unconfigured_count=result["unconfigured_count"],
        deliveries=[AlertDeliveryResponse.model_validate(d) for d in result["deliveries"]],
        channel_status=[
            NotificationChannelStatusItem.model_validate(c) for c in result["channel_status"]
        ],
    )


@router.get(
    "/{alert_id}",
    response_model=AlertResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_alert(alert_id: uuid.UUID, db: Session = Depends(get_db)) -> AlertResponse:
    record = db.get(Alert, alert_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")
    return AlertResponse.model_validate(record)


@router.post(
    "",
    response_model=AlertResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_alert(
    payload: AlertCreate,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> AlertResponse:
    now = datetime.now(timezone.utc)
    village_id = resolve_village_id(db, payload.village_id, payload.affected_village)

    triggered = payload.triggered_at or now
    alert_time = payload.alert_time or triggered.strftime("%Y-%m-%d %H:%M UTC")
    initial_lifecycle = (
        "Resolved"
        if payload.response_status == "Area Cleared"
        else "Dismissed"
        if payload.response_status == "False Alarm"
        else "In Progress"
        if payload.response_status in {"RRT En Route", "On Scene"}
        else "Assigned"
        if (payload.assigned_officer or "").strip()
        else "Acknowledged"
        if payload.acknowledged
        else "New"
    )
    recommendations = build_alert_recommendations(
        severity=payload.severity,
        species=payload.species,
        affected_village=payload.affected_village,
        district=payload.district,
        forest_range=payload.forest_range,
    )

    record = Alert(
        title=payload.title,
        message=payload.message,
        severity=payload.severity,
        species=payload.species,
        affected_village=payload.affected_village,
        village_id=village_id,
        district=payload.district,
        forest_range=payload.forest_range,
        latitude=payload.latitude,
        longitude=payload.longitude,
        geom=make_point_geom(payload.latitude, payload.longitude, is_postgres_backend(db)),
        alert_time=alert_time,
        triggered_at=triggered,
        acknowledged=payload.acknowledged,
        acknowledged_by=payload.acknowledged_by or (principal.audit_label if payload.acknowledged else None),
        acknowledged_at=payload.acknowledged_at or (now if payload.acknowledged else None),
        assigned_officer=payload.assigned_officer,
        response_status=payload.response_status,
        lifecycle_status=initial_lifecycle,
        source_type="manual",
        recommended_actions_json=recommendations,
        risk_reason=payload.risk_reason,
        updated_by=principal.audit_label,
        is_demo=False,
    )
    db.add(record)
    db.flush()
    record_alert_audit(
        db,
        alert=record,
        action="created",
        principal=principal,
        from_status=None,
        to_status=initial_lifecycle,
        note="Manual alert created via Alert Management.",
    )
    db.commit()
    db.refresh(record)
    return AlertResponse.model_validate(record)


@router.put(
    "/{alert_id}",
    response_model=AlertResponse,
)
def update_alert(
    alert_id: uuid.UUID,
    payload: AlertUpdate,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> AlertResponse:
    record = db.get(Alert, alert_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")

    prev_lifecycle = infer_lifecycle_status(record)
    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(record, field, value)

    if "village_id" in updates:
        if updates["village_id"] is not None:
            record.village_id = resolve_village_id(db, updates["village_id"])
        elif "affected_village" in updates:
            record.village_id = resolve_village_id(db, None, record.affected_village)
    elif "affected_village" in updates:
        record.village_id = resolve_village_id(db, None, record.affected_village)

    now = datetime.now(timezone.utc)
    if updates.get("acknowledged") is True and "acknowledged_at" not in updates:
        record.acknowledged_at = now
        if not record.acknowledged_by:
            record.acknowledged_by = principal.audit_label
    if updates.get("acknowledged") is False and "acknowledged_at" not in updates:
        record.acknowledged_at = None

    # Keep lifecycle_status synchronized with legacy PUT updates
    next_lifecycle = prev_lifecycle
    if updates.get("response_status") == "Area Cleared":
        next_lifecycle = "Resolved"
        record.resolved_at = record.resolved_at or now
        record.resolved_by = record.resolved_by or principal.audit_label
    elif updates.get("response_status") == "False Alarm":
        next_lifecycle = "Dismissed"
        record.resolved_at = record.resolved_at or now
        record.resolved_by = record.resolved_by or principal.audit_label
    elif updates.get("response_status") in {"RRT En Route", "On Scene"} and prev_lifecycle not in {
        "Resolved",
        "Dismissed",
    }:
        next_lifecycle = "In Progress"
    elif updates.get("acknowledged") is True and prev_lifecycle == "New":
        next_lifecycle = "Acknowledged"

    record.lifecycle_status = next_lifecycle
    record.updated_by = principal.audit_label

    if "latitude" in updates or "longitude" in updates:
        record.geom = make_point_geom(
            record.latitude, record.longitude, is_postgres_backend(db)
        )

    record_alert_audit(
        db,
        alert=record,
        action="updated",
        principal=principal,
        from_status=prev_lifecycle,
        to_status=next_lifecycle,
        note="Alert details updated.",
        metadata={"updated_fields": sorted(updates.keys())},
    )

    db.commit()
    db.refresh(record)
    return AlertResponse.model_validate(record)


@router.delete("/{alert_id}", dependencies=[Depends(require_roles("admin"))])
def delete_alert(alert_id: uuid.UUID, db: Session = Depends(get_db)) -> dict[str, str]:
    record = db.get(Alert, alert_id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Alert not found.")

    db.delete(record)
    db.commit()
    return {"status": "deleted", "id": str(alert_id)}
