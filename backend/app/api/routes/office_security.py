"""REST API routes for the WICPS Office Security & Intrusion Detection Module.

Security & isolation guarantees:
- Independent router under ``/api/v1/office-security``.
- Strict JWT Bearer RBAC via existing ``require_roles`` (``operator``, ``reviewer``, ``admin``).
- Encrypted RTSP URLs/credentials are NEVER returned in any response.
- All dashboard metrics and list endpoints query actual database tables (zero mock data).
- Evidence & camera preview endpoints require Bearer authentication and stream from
  server memory or ``ObjectStorageBackend`` (no raw unauthenticated file paths).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models.cctv import CctvCamera
from app.models.office_security import (
    ObjectMonitoringConfiguration,
    OfficeSecurityCamera,
    OfficeSecuritySchedule,
    OfficeSecuritySetting,
    SecurityAlert,
    SecurityEvent,
    SecurityEvidence,
    SecurityZone,
)
from app.schemas.office_security import (
    AlertRetrySweepResponse,
    AvailableCctvCameraItem,
    CaptureBaselineResponse,
    ConnectionTestResponse,
    EvidenceRetentionCleanupResponse,
    LinkCctvCameraRequest,
    MonitoringActionResponse,
    ObjectDetectorCatalogItem,
    OfficeSecurityAlertResponse,
    OfficeSecurityCameraCreateRequest,
    OfficeSecurityCameraResponse,
    OfficeSecurityCameraUpdateRequest,
    OfficeSecurityCapabilityItem,
    OfficeSecurityDashboardResponse,
    OfficeSecurityEventDetailResponse,
    OfficeSecurityEventResponse,
    OfficeSecurityEventReviewRequest,
    OfficeSecurityEvidenceResponse,
    OfficeSecurityListResponse,
    OfficeSecurityModeStatus,
    OfficeSecurityModuleStatusResponse,
    OfficeSecurityObjectConfigCreateRequest,
    OfficeSecurityObjectConfigResponse,
    OfficeSecurityObjectConfigUpdateRequest,
    OfficeSecurityScheduleCreateRequest,
    OfficeSecurityScheduleResponse,
    OfficeSecurityScheduleUpdateRequest,
    OfficeSecuritySettingsResponse,
    OfficeSecuritySettingsUpdateRequest,
    OfficeSecurityZoneCreateRequest,
    OfficeSecurityZoneResponse,
    OfficeSecurityZoneUpdateRequest,
    ScheduleEvaluateRequest,
    ScheduleManualOverrideRequest,
    WorkerHealthResponse,
)
from app.services.cctv_security import (
    build_safe_stream_hint,
    encrypt_cctv_secret,
    validate_cctv_rtsp_url,
)
from app.services.cctv_worker import test_cctv_rtsp_connection
from app.services.office_security_core import (
    DEFAULT_OFFICE_CLOSING_TIME,
    DEFAULT_OFFICE_OPENING_TIME,
    DEFAULT_OFFICE_TIMEZONE,
    DEFAULT_RESTRICTED_END_TIME,
    DEFAULT_RESTRICTED_START_TIME,
    DEFAULT_WORKING_DAYS,
    EVENT_STATUS_ACKNOWLEDGED,
    EVENT_STATUS_FALSE_POSITIVE,
    EVENT_STATUS_OPEN,
    EVENT_STATUS_RESOLVED,
    OFFICE_SECURITY_DISCLAIMER,
    OfficeScheduleConfig,
    evaluate_office_schedule,
    get_office_capability_matrix,
    normalize_zone_polygon,
    redact_sensitive_text,
    validate_office_schedule_config,
)
from app.services.office_security_notifications import (
    get_office_notification_channel_status,
    process_due_security_alert_retries,
    retry_security_alert,
)
from app.services.office_security_object_detector import (
    extract_baseline_features,
    get_object_detector_catalog,
)
from app.services.office_security_worker import (
    get_office_security_worker_manager,
    resolve_camera_rtsp_config,
)
from app.services.storage import get_storage_backend

router = APIRouter(prefix="/office-security", tags=["Office Security"])


def _camera_to_response(cam: OfficeSecurityCamera) -> OfficeSecurityCameraResponse:
    mgr = get_office_security_worker_manager()
    worker_running = mgr.is_running(cam.id)
    dup_warning = mgr.has_duplicate_stream_worker(cam.linked_cctv_camera_id)
    preview_bytes, _ = mgr.get_preview_jpeg(cam.id)
    return OfficeSecurityCameraResponse(
        id=cam.id,
        camera_code=cam.camera_code,
        name=cam.name,
        office_location=cam.office_location,
        building=cam.building,
        floor_label=cam.floor_label,
        area_label=cam.area_label,
        linked_cctv_camera_id=cam.linked_cctv_camera_id,
        duplicate_stream_warning=dup_warning,
        worker_running=worker_running,
        stream_protocol=cam.stream_protocol,
        masked_stream_hint=cam.masked_stream_hint,
        has_credentials=bool(cam.stream_username_encrypted or cam.stream_password_encrypted),
        has_preview=bool(preview_bytes or cam.latest_preview_object_key),
        enabled=bool(cam.enabled),
        monitoring_desired=bool(cam.monitoring_desired),
        connection_status=cam.connection_status,
        worker_status=cam.worker_status,
        confidence_threshold=float(cam.confidence_threshold),
        frame_interval_seconds=float(cam.frame_interval_seconds),
        input_width=int(cam.input_width),
        detection_cooldown_seconds=int(cam.detection_cooldown_seconds),
        reconnect_interval_seconds=int(cam.reconnect_interval_seconds),
        last_connected_at=cam.last_connected_at,
        last_heartbeat_at=cam.last_heartbeat_at,
        last_detection_at=cam.last_detection_at,
        last_error=cam.last_error,
        created_at=cam.created_at,
        updated_at=cam.updated_at,
    )


def _schedule_row_to_config(row: OfficeSecuritySchedule) -> OfficeScheduleConfig:
    return OfficeScheduleConfig(
        schedule_id=str(row.id),
        name=row.name,
        opening_time=row.opening_time,
        closing_time=row.closing_time,
        restricted_start_time=row.restricted_start_time,
        restricted_end_time=row.restricted_end_time,
        timezone_name=row.timezone_name,
        working_days=tuple(int(d) for d in (row.working_days_json or [])),
        holidays=tuple(str(h) for h in (row.holidays_json or [])),
        temporary_exceptions=tuple(
            dict(x) for x in (row.temporary_exceptions_json or []) if isinstance(x, dict)
        ),
        manual_override_mode=row.manual_override_mode,
        manual_override_until_iso=(
            row.manual_override_until.isoformat() if row.manual_override_until else None
        ),
        enabled=bool(row.enabled),
    )


def _resolve_active_schedule(db: Session) -> tuple[OfficeSecuritySchedule | None, OfficeScheduleConfig]:
    row = db.execute(
        select(OfficeSecuritySchedule)
        .order_by(desc(OfficeSecuritySchedule.is_default), desc(OfficeSecuritySchedule.updated_at))
        .limit(1)
    ).scalar_one_or_none()
    if row is None:
        return None, OfficeScheduleConfig(
            name="Default Office Hours (not yet persisted)",
            opening_time=DEFAULT_OFFICE_OPENING_TIME,
            closing_time=DEFAULT_OFFICE_CLOSING_TIME,
            restricted_start_time=DEFAULT_RESTRICTED_START_TIME,
            restricted_end_time=DEFAULT_RESTRICTED_END_TIME,
            timezone_name=DEFAULT_OFFICE_TIMEZONE,
            working_days=DEFAULT_WORKING_DAYS,
            enabled=True,
        )
    return row, _schedule_row_to_config(row)


def _eval_to_schema(cfg: OfficeScheduleConfig, now_utc: datetime) -> OfficeSecurityModeStatus:
    ev = evaluate_office_schedule(cfg, now_utc)
    return OfficeSecurityModeStatus(
        effective_mode=ev.effective_mode,
        monitoring_active=ev.monitoring_active,
        is_restricted_hours=ev.is_restricted_hours,
        is_office_open=ev.is_office_open,
        is_holiday=ev.is_holiday,
        is_working_day=ev.is_working_day,
        override_source=ev.override_source,
        timezone_name=ev.timezone_name,
        local_timestamp_iso=ev.local_timestamp_iso,
        reason=ev.reason,
    )


def _capabilities_schema() -> dict[str, OfficeSecurityCapabilityItem]:
    raw = get_office_capability_matrix()
    return {k: OfficeSecurityCapabilityItem(**v) for k, v in raw.items()}


def _get_camera_or_404(db: Session, camera_id: uuid.UUID) -> OfficeSecurityCamera:
    cam = db.execute(
        select(OfficeSecurityCamera).where(OfficeSecurityCamera.id == camera_id)
    ).scalar_one_or_none()
    if cam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Office security camera not found.")
    return cam


def _get_schedule_or_404(db: Session, schedule_id: uuid.UUID) -> OfficeSecuritySchedule:
    row = db.execute(
        select(OfficeSecuritySchedule).where(OfficeSecuritySchedule.id == schedule_id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Office security schedule not found.")
    return row


def _get_zone_or_404(db: Session, zone_id: uuid.UUID) -> SecurityZone:
    row = db.execute(select(SecurityZone).where(SecurityZone.id == zone_id)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Security zone not found.")
    return row


def _get_object_config_or_404(db: Session, config_id: uuid.UUID) -> ObjectMonitoringConfiguration:
    row = db.execute(
        select(ObjectMonitoringConfiguration).where(ObjectMonitoringConfiguration.id == config_id)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Object monitoring configuration not found.",
        )
    return row


def _get_event_or_404(db: Session, event_id: uuid.UUID) -> SecurityEvent:
    row = db.execute(select(SecurityEvent).where(SecurityEvent.id == event_id)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Security event not found.")
    return row


def _get_latest_camera_preview_bytes(
    camera: OfficeSecurityCamera,
) -> bytes | None:
    mgr = get_office_security_worker_manager()
    live_jpeg, _ = mgr.get_preview_jpeg(camera.id)
    if live_jpeg:
        return live_jpeg
    if camera.latest_preview_object_key:
        try:
            return get_storage_backend().get_bytes(camera.latest_preview_object_key)
        except Exception:
            return None
    return None


def _has_effective_role(principal: AuthenticatedPrincipal, required: str) -> bool:
    return required in principal.effective_roles


# ---------------------------------------------------------------------------
# Module Status & Dashboard
# ---------------------------------------------------------------------------


@router.get("/status", response_model=OfficeSecurityModuleStatusResponse)
def get_module_status(
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityModuleStatusResponse:
    """Return Office Security runtime mode, schedule status, and honest capability matrix."""
    schedule_row, schedule_cfg = _resolve_active_schedule(db)
    mode = _eval_to_schema(schedule_cfg, datetime.now(timezone.utc))
    return OfficeSecurityModuleStatusResponse(
        module="office_security",
        disclaimer=OFFICE_SECURITY_DISCLAIMER,
        schedule_configured=schedule_row is not None,
        mode=mode,
        capabilities=_capabilities_schema(),
    )


@router.get("/dashboard", response_model=OfficeSecurityDashboardResponse)
def get_dashboard_overview(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityDashboardResponse:
    """Aggregate real database metrics for the Office Security overview dashboard."""
    now_utc = datetime.now(timezone.utc)
    today_start = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)

    cameras = list(db.execute(select(OfficeSecurityCamera)).scalars().all())
    total_cameras = len(cameras)
    online_cameras = sum(1 for c in cameras if c.connection_status == "online")
    offline_cameras = total_cameras - online_cameras
    worker_health = get_office_security_worker_manager().health_snapshot(settings)

    active_incidents = int(
        db.execute(
            select(func.count(SecurityEvent.id)).where(
                SecurityEvent.status.in_(("open", "acknowledged"))
            )
        ).scalar()
        or 0
    )
    today_events = int(
        db.execute(
            select(func.count(SecurityEvent.id)).where(
                SecurityEvent.event_timestamp >= today_start
            )
        ).scalar()
        or 0
    )
    high_risk_events = int(
        db.execute(
            select(func.count(SecurityEvent.id)).where(
                SecurityEvent.severity.in_(("High", "Critical")),
                SecurityEvent.status.in_(("open", "acknowledged")),
            )
        ).scalar()
        or 0
    )

    alert_rows = db.execute(
        select(SecurityAlert.delivery_status, func.count(SecurityAlert.id)).group_by(
            SecurityAlert.delivery_status
        )
    ).all()
    alert_delivery_summary: dict[str, int] = {
        "pending": 0,
        "sent": 0,
        "delivered": 0,
        "failed": 0,
        "skipped": 0,
    }
    for st_name, cnt in alert_rows:
        alert_delivery_summary[str(st_name)] = int(cnt or 0)

    cam_counts_rows = db.execute(
        select(SecurityEvent.camera_id, func.count(SecurityEvent.id))
        .where(SecurityEvent.camera_id.is_not(None))
        .group_by(SecurityEvent.camera_id)
    ).all()
    cam_event_counts = {cid: int(cnt or 0) for cid, cnt in cam_counts_rows}

    camera_activity = [
        {
            "camera_id": str(c.id),
            "camera_code": c.camera_code,
            "name": c.name,
            "office_location": c.office_location,
            "connection_status": c.connection_status,
            "event_count": cam_event_counts.get(c.id, 0),
            "last_detection_at": c.last_detection_at.isoformat() if c.last_detection_at else None,
        }
        for c in cameras
    ]

    recent_rows = list(
        db.execute(
            select(SecurityEvent).order_by(desc(SecurityEvent.event_timestamp)).limit(10)
        )
        .scalars()
        .all()
    )

    schedule_row, schedule_cfg = _resolve_active_schedule(db)
    mode = _eval_to_schema(schedule_cfg, now_utc)
    schedule_summary = (
        {
            "id": str(schedule_row.id),
            "name": schedule_row.name,
            "opening_time": schedule_row.opening_time,
            "closing_time": schedule_row.closing_time,
            "restricted_start_time": schedule_row.restricted_start_time,
            "restricted_end_time": schedule_row.restricted_end_time,
            "timezone_name": schedule_row.timezone_name,
            "manual_override_mode": schedule_row.manual_override_mode,
            "enabled": bool(schedule_row.enabled),
            "configured": True,
        }
        if schedule_row is not None
        else {
            "id": None,
            "name": schedule_cfg.name,
            "opening_time": schedule_cfg.opening_time,
            "closing_time": schedule_cfg.closing_time,
            "restricted_start_time": schedule_cfg.restricted_start_time,
            "restricted_end_time": schedule_cfg.restricted_end_time,
            "timezone_name": schedule_cfg.timezone_name,
            "manual_override_mode": schedule_cfg.manual_override_mode,
            "enabled": schedule_cfg.enabled,
            "configured": False,
        }
    )

    return OfficeSecurityDashboardResponse(
        total_cameras=total_cameras,
        online_cameras=online_cameras,
        offline_cameras=offline_cameras,
        active_workers=int(worker_health["active_workers"]),
        active_incidents=active_incidents,
        today_events=today_events,
        high_risk_events=high_risk_events,
        alert_delivery_summary=alert_delivery_summary,
        camera_activity=camera_activity,
        recent_events=[OfficeSecurityEventResponse.model_validate(r) for r in recent_rows],
        mode=mode,
        schedule_summary=schedule_summary,
        capabilities=_capabilities_schema(),
    )


# ---------------------------------------------------------------------------
# Phase 2: Camera Integration, Linking, Test Connection, Worker Controls
# ---------------------------------------------------------------------------


@router.get("/available-cctv-cameras", response_model=OfficeSecurityListResponse)
def list_available_cctv_cameras(
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityListResponse:
    """List existing Night Watch / Live CCTV cameras that can be linked without exposing secrets."""
    cctv_rows = list(db.execute(select(CctvCamera).order_by(CctvCamera.name)).scalars().all())
    linked_rows = list(
        db.execute(
            select(OfficeSecurityCamera.id, OfficeSecurityCamera.linked_cctv_camera_id).where(
                OfficeSecurityCamera.linked_cctv_camera_id.is_not(None)
            )
        ).all()
    )
    linked_map = {linked_id: off_id for off_id, linked_id in linked_rows if linked_id is not None}
    mgr = get_office_security_worker_manager()

    items: list[dict] = []
    for c in cctv_rows:
        dup = mgr.has_duplicate_stream_worker(c.id)
        items.append(
            AvailableCctvCameraItem(
                id=c.id,
                camera_code=c.camera_code,
                name=c.name,
                zone_name=(
                    getattr(c, "zone_name", None)
                    or getattr(c, "location_name", None)
                    or getattr(c, "forest_range", None)
                ),
                masked_stream_hint=c.masked_stream_hint,
                stream_protocol=c.stream_protocol,
                connection_status=c.connection_status,
                night_watch_worker_running=dup,
                already_linked_office_camera_id=linked_map.get(c.id),
                duplicate_stream_warning=dup,
            ).model_dump(mode="json")
        )
    return OfficeSecurityListResponse(total=len(items), items=items)


@router.get("/cameras", response_model=OfficeSecurityListResponse)
def list_office_cameras(
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityListResponse:
    rows = list(
        db.execute(select(OfficeSecurityCamera).order_by(OfficeSecurityCamera.name)).scalars().all()
    )
    items = [_camera_to_response(c).model_dump(mode="json") for c in rows]
    return OfficeSecurityListResponse(total=len(items), items=items)


@router.get("/cameras/{camera_id}", response_model=OfficeSecurityCameraResponse)
def get_office_camera(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityCameraResponse:
    return _camera_to_response(_get_camera_or_404(db, camera_id))


@router.post("/cameras", response_model=OfficeSecurityCameraResponse, status_code=status.HTTP_201_CREATED)
def create_office_camera(
    payload: OfficeSecurityCameraCreateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityCameraResponse:
    try:
        normalized_url, scheme, embedded_user, embedded_pass = validate_cctv_rtsp_url(
            payload.stream_url,
            allowed_hosts=settings.cctv_allowed_hosts_set,
            allowed_cidrs=settings.cctv_allowed_cidrs_list,
            resolve_dns=True,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=redact_sensitive_text(str(exc)),
        ) from exc

    final_user = payload.username if payload.username is not None else embedded_user
    final_pass = payload.password if payload.password is not None else embedded_pass

    cam = OfficeSecurityCamera(
        camera_code=payload.camera_code.strip().upper(),
        name=payload.name.strip(),
        office_location=payload.office_location.strip(),
        building=payload.building.strip() if payload.building else None,
        floor_label=payload.floor_label.strip() if payload.floor_label else None,
        area_label=payload.area_label.strip() if payload.area_label else None,
        stream_url_encrypted=encrypt_cctv_secret(normalized_url, settings),
        stream_username_encrypted=encrypt_cctv_secret(final_user, settings) if final_user else None,
        stream_password_encrypted=encrypt_cctv_secret(final_pass, settings) if final_pass else None,
        stream_protocol=scheme,
        masked_stream_hint=build_safe_stream_hint(normalized_url, scheme),
        enabled=bool(payload.enabled),
        confidence_threshold=float(payload.confidence_threshold),
        frame_interval_seconds=float(payload.frame_interval_seconds),
        input_width=int(payload.input_width),
        detection_cooldown_seconds=int(payload.detection_cooldown_seconds),
        reconnect_interval_seconds=int(payload.reconnect_interval_seconds),
        created_by_user_id=principal.user_id,
    )
    db.add(cam)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Camera code '{cam.camera_code}' already exists.",
        ) from exc
    db.refresh(cam)
    return _camera_to_response(cam)


@router.post(
    "/cameras/link-cctv",
    response_model=OfficeSecurityCameraResponse,
    status_code=status.HTTP_201_CREATED,
)
def link_existing_cctv_camera(
    payload: LinkCctvCameraRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityCameraResponse:
    """Reuse an existing Night Watch CCTV camera without duplicating encrypted stream secrets."""
    cctv = db.execute(
        select(CctvCamera).where(CctvCamera.id == payload.cctv_camera_id)
    ).scalar_one_or_none()
    if cctv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Night Watch CCTV camera not found.")

    already = db.execute(
        select(OfficeSecurityCamera).where(
            OfficeSecurityCamera.linked_cctv_camera_id == cctv.id
        )
    ).scalar_one_or_none()
    if already is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"This CCTV camera is already linked to Office Security camera '{already.camera_code}'.",
        )

    code = (payload.camera_code or f"OFF-{cctv.camera_code}").strip().upper()[:64]
    cam = OfficeSecurityCamera(
        camera_code=code,
        name=(payload.name or cctv.name).strip()[:160],
        office_location=payload.office_location.strip(),
        building=payload.building.strip() if payload.building else None,
        floor_label=payload.floor_label.strip() if payload.floor_label else None,
        area_label=payload.area_label.strip() if payload.area_label else None,
        linked_cctv_camera_id=cctv.id,
        stream_protocol=cctv.stream_protocol,
        masked_stream_hint=cctv.masked_stream_hint,
        enabled=bool(payload.enabled),
        confidence_threshold=float(payload.confidence_threshold),
        frame_interval_seconds=float(payload.frame_interval_seconds),
        input_width=int(payload.input_width),
        detection_cooldown_seconds=int(payload.detection_cooldown_seconds),
        reconnect_interval_seconds=int(payload.reconnect_interval_seconds),
        created_by_user_id=principal.user_id,
    )
    db.add(cam)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Camera code '{code}' already exists.",
        ) from exc
    db.refresh(cam)
    return _camera_to_response(cam)


@router.put("/cameras/{camera_id}", response_model=OfficeSecurityCameraResponse)
def update_office_camera(
    camera_id: uuid.UUID,
    payload: OfficeSecurityCameraUpdateRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityCameraResponse:
    cam = _get_camera_or_404(db, camera_id)

    if payload.camera_code is not None:
        cam.camera_code = payload.camera_code.strip().upper()
    if payload.name is not None:
        cam.name = payload.name.strip()
    if payload.office_location is not None:
        cam.office_location = payload.office_location.strip()
    if payload.building is not None:
        cam.building = payload.building.strip() or None
    if payload.floor_label is not None:
        cam.floor_label = payload.floor_label.strip() or None
    if payload.area_label is not None:
        cam.area_label = payload.area_label.strip() or None
    if payload.enabled is not None:
        cam.enabled = bool(payload.enabled)
    if payload.confidence_threshold is not None:
        cam.confidence_threshold = float(payload.confidence_threshold)
    if payload.frame_interval_seconds is not None:
        cam.frame_interval_seconds = float(payload.frame_interval_seconds)
    if payload.input_width is not None:
        cam.input_width = int(payload.input_width)
    if payload.detection_cooldown_seconds is not None:
        cam.detection_cooldown_seconds = int(payload.detection_cooldown_seconds)
    if payload.reconnect_interval_seconds is not None:
        cam.reconnect_interval_seconds = int(payload.reconnect_interval_seconds)

    if payload.stream_url is not None:
        try:
            normalized_url, scheme, embedded_user, embedded_pass = validate_cctv_rtsp_url(
                payload.stream_url,
                allowed_hosts=settings.cctv_allowed_hosts_set,
                allowed_cidrs=settings.cctv_allowed_cidrs_list,
                resolve_dns=True,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=redact_sensitive_text(str(exc)),
            ) from exc
        cam.stream_url_encrypted = encrypt_cctv_secret(normalized_url, settings)
        cam.stream_protocol = scheme
        cam.masked_stream_hint = build_safe_stream_hint(normalized_url, scheme)
        if payload.username is None and embedded_user:
            cam.stream_username_encrypted = encrypt_cctv_secret(embedded_user, settings)
        if payload.password is None and embedded_pass:
            cam.stream_password_encrypted = encrypt_cctv_secret(embedded_pass, settings)

    if payload.clear_credentials:
        cam.stream_username_encrypted = None
        cam.stream_password_encrypted = None
    else:
        if payload.username is not None:
            cam.stream_username_encrypted = (
                encrypt_cctv_secret(payload.username, settings) if payload.username.strip() else None
            )
        if payload.password is not None:
            cam.stream_password_encrypted = (
                encrypt_cctv_secret(payload.password, settings) if payload.password.strip() else None
            )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Camera code '{cam.camera_code}' already exists.",
        ) from exc
    db.refresh(cam)
    return _camera_to_response(cam)


@router.delete("/cameras/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_office_camera(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> Response:
    cam = _get_camera_or_404(db, camera_id)
    get_office_security_worker_manager().stop_camera(cam.id, timeout=3.0)
    db.delete(cam)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/cameras/{camera_id}/test-connection", response_model=ConnectionTestResponse)
def test_office_camera_connection(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> ConnectionTestResponse:
    cam = _get_camera_or_404(db, camera_id)
    try:
        norm_url, username, password = resolve_camera_rtsp_config(db, cam, settings)
        result = test_cctv_rtsp_connection(
            normalized_url=norm_url,
            username=username,
            password=password,
            settings=settings,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=redact_sensitive_text(str(exc)),
        ) from exc
    except Exception as exc:
        return ConnectionTestResponse(
            reachable=False,
            latency_ms=0,
            message=redact_sensitive_text(f"Connection test failed: {exc}"),
        )
    return ConnectionTestResponse(**result)


@router.post("/cameras/{camera_id}/start", response_model=MonitoringActionResponse)
def start_office_camera_monitoring(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> MonitoringActionResponse:
    cam = _get_camera_or_404(db, camera_id)
    mgr = get_office_security_worker_manager()
    dup_warning = mgr.has_duplicate_stream_worker(cam.linked_cctv_camera_id)
    try:
        metrics = mgr.start_camera(db, cam, settings)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    cam.monitoring_desired = True
    cam.worker_status = metrics.worker_status
    cam.connection_status = metrics.connection_status
    db.commit()

    msg = f"Monitoring worker started for '{cam.name}'."
    if dup_warning:
        msg += (
            " Warning: Night Watch is already decoding this linked RTSP stream; "
            "monitor CPU/camera session limits."
        )
    return MonitoringActionResponse(
        camera_id=cam.id,
        action="start",
        worker_running=mgr.is_running(cam.id),
        duplicate_stream_warning=dup_warning,
        connection_status=cam.connection_status,
        worker_status=cam.worker_status,
        message=msg,
    )


@router.post("/cameras/{camera_id}/stop", response_model=MonitoringActionResponse)
def stop_office_camera_monitoring(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> MonitoringActionResponse:
    cam = _get_camera_or_404(db, camera_id)
    mgr = get_office_security_worker_manager()
    mgr.stop_camera(cam.id, timeout=5.0)
    cam.monitoring_desired = False
    cam.worker_status = "stopped"
    cam.connection_status = "offline"
    db.commit()
    return MonitoringActionResponse(
        camera_id=cam.id,
        action="stop",
        worker_running=False,
        duplicate_stream_warning=mgr.has_duplicate_stream_worker(cam.linked_cctv_camera_id),
        connection_status=cam.connection_status,
        worker_status=cam.worker_status,
        message=f"Monitoring worker stopped for '{cam.name}'.",
    )


@router.get("/cameras/{camera_id}/preview.jpg")
def get_office_camera_preview(
    camera_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> Response:
    cam = _get_camera_or_404(db, camera_id)
    data = _get_latest_camera_preview_bytes(cam)
    if not data:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No live preview frame available yet. Start camera monitoring first.",
        )
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@router.get("/workers/health", response_model=WorkerHealthResponse)
def get_office_workers_health(
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> WorkerHealthResponse:
    return WorkerHealthResponse(**get_office_security_worker_manager().health_snapshot(settings))


# ---------------------------------------------------------------------------
# Phase 3: Office Schedules & Manual Override
# ---------------------------------------------------------------------------


@router.get("/schedules", response_model=OfficeSecurityListResponse)
def list_office_schedules(
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityListResponse:
    rows = list(
        db.execute(
            select(OfficeSecuritySchedule).order_by(
                desc(OfficeSecuritySchedule.is_default), OfficeSecuritySchedule.name
            )
        )
        .scalars()
        .all()
    )
    items = [OfficeSecurityScheduleResponse.model_validate(r).model_dump(mode="json") for r in rows]
    return OfficeSecurityListResponse(total=len(items), items=items)


@router.post(
    "/schedules",
    response_model=OfficeSecurityScheduleResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_office_schedule(
    payload: OfficeSecurityScheduleCreateRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityScheduleResponse:
    exceptions_raw = [x.model_dump() for x in payload.temporary_exceptions_json]
    cfg = OfficeScheduleConfig(
        name=payload.name.strip(),
        opening_time=payload.opening_time.strip(),
        closing_time=payload.closing_time.strip(),
        restricted_start_time=payload.restricted_start_time.strip(),
        restricted_end_time=payload.restricted_end_time.strip(),
        timezone_name=payload.timezone_name.strip(),
        working_days=tuple(sorted(set(payload.working_days_json))),
        holidays=tuple(sorted(set(h.strip() for h in payload.holidays_json if h.strip()))),
        temporary_exceptions=tuple(exceptions_raw),
        enabled=bool(payload.enabled),
    )
    try:
        validate_office_schedule_config(cfg)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if payload.is_default:
        for existing in db.execute(select(OfficeSecuritySchedule)).scalars().all():
            existing.is_default = False

    row = OfficeSecuritySchedule(
        name=cfg.name,
        office_location=payload.office_location.strip() if payload.office_location else None,
        opening_time=cfg.opening_time,
        closing_time=cfg.closing_time,
        restricted_start_time=cfg.restricted_start_time,
        restricted_end_time=cfg.restricted_end_time,
        timezone_name=cfg.timezone_name,
        working_days_json=list(cfg.working_days),
        holidays_json=list(cfg.holidays),
        temporary_exceptions_json=exceptions_raw,
        enabled=bool(payload.enabled),
        is_default=bool(payload.is_default),
        notes=payload.notes.strip() if payload.notes else None,
        updated_by_user_id=principal.user_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return OfficeSecurityScheduleResponse.model_validate(row)


@router.put("/schedules/{schedule_id}", response_model=OfficeSecurityScheduleResponse)
def update_office_schedule(
    schedule_id: uuid.UUID,
    payload: OfficeSecurityScheduleUpdateRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityScheduleResponse:
    row = _get_schedule_or_404(db, schedule_id)

    name = payload.name.strip() if payload.name is not None else row.name
    opening = payload.opening_time.strip() if payload.opening_time is not None else row.opening_time
    closing = payload.closing_time.strip() if payload.closing_time is not None else row.closing_time
    res_start = (
        payload.restricted_start_time.strip()
        if payload.restricted_start_time is not None
        else row.restricted_start_time
    )
    res_end = (
        payload.restricted_end_time.strip()
        if payload.restricted_end_time is not None
        else row.restricted_end_time
    )
    tz_name = payload.timezone_name.strip() if payload.timezone_name is not None else row.timezone_name
    working_days = (
        sorted(set(payload.working_days_json))
        if payload.working_days_json is not None
        else list(row.working_days_json or [])
    )
    holidays = (
        sorted(set(h.strip() for h in payload.holidays_json if h.strip()))
        if payload.holidays_json is not None
        else list(row.holidays_json or [])
    )
    exceptions_raw = (
        [x.model_dump() for x in payload.temporary_exceptions_json]
        if payload.temporary_exceptions_json is not None
        else list(row.temporary_exceptions_json or [])
    )
    enabled = bool(payload.enabled) if payload.enabled is not None else bool(row.enabled)

    cfg = OfficeScheduleConfig(
        schedule_id=str(row.id),
        name=name,
        opening_time=opening,
        closing_time=closing,
        restricted_start_time=res_start,
        restricted_end_time=res_end,
        timezone_name=tz_name,
        working_days=tuple(working_days),
        holidays=tuple(holidays),
        temporary_exceptions=tuple(exceptions_raw),
        manual_override_mode=row.manual_override_mode,
        manual_override_until_iso=(
            row.manual_override_until.isoformat() if row.manual_override_until else None
        ),
        enabled=enabled,
    )
    try:
        validate_office_schedule_config(cfg)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if payload.is_default is True:
        for existing in db.execute(select(OfficeSecuritySchedule)).scalars().all():
            existing.is_default = existing.id == row.id
    elif payload.is_default is False:
        row.is_default = False

    row.name = name
    if payload.office_location is not None:
        row.office_location = payload.office_location.strip() or None
    row.opening_time = opening
    row.closing_time = closing
    row.restricted_start_time = res_start
    row.restricted_end_time = res_end
    row.timezone_name = tz_name
    row.working_days_json = working_days
    row.holidays_json = holidays
    row.temporary_exceptions_json = exceptions_raw
    row.enabled = enabled
    if payload.notes is not None:
        row.notes = payload.notes.strip() or None
    row.updated_by_user_id = principal.user_id

    db.commit()
    db.refresh(row)
    return OfficeSecurityScheduleResponse.model_validate(row)


@router.delete("/schedules/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_office_schedule(
    schedule_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> Response:
    row = _get_schedule_or_404(db, schedule_id)
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/schedules/{schedule_id}/override", response_model=OfficeSecurityScheduleResponse)
def set_schedule_manual_override(
    schedule_id: uuid.UUID,
    payload: ScheduleManualOverrideRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityScheduleResponse:
    row = _get_schedule_or_404(db, schedule_id)
    row.manual_override_mode = payload.mode
    row.manual_override_until = None if payload.mode == "auto" else payload.until
    if payload.notes is not None:
        row.notes = payload.notes.strip() or None
    row.updated_by_user_id = principal.user_id
    db.commit()
    db.refresh(row)
    return OfficeSecurityScheduleResponse.model_validate(row)


@router.post("/schedules/evaluate", response_model=OfficeSecurityModeStatus)
def evaluate_schedule_timestamp(
    payload: ScheduleEvaluateRequest,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityModeStatus:
    if payload.schedule_id is not None:
        row = _get_schedule_or_404(db, payload.schedule_id)
        cfg = _schedule_row_to_config(row)
    else:
        _, cfg = _resolve_active_schedule(db)

    if payload.timestamp_iso:
        try:
            raw = payload.timestamp_iso.strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="timestamp_iso must be a valid ISO-8601 date-time string.",
            ) from exc
    else:
        dt = datetime.now(timezone.utc)

    return _eval_to_schema(cfg, dt)


# ---------------------------------------------------------------------------
# Phase 3: Security Zones
# ---------------------------------------------------------------------------


@router.get("/zones", response_model=OfficeSecurityListResponse)
def list_security_zones(
    camera_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityListResponse:
    stmt = select(SecurityZone).order_by(SecurityZone.name)
    if camera_id is not None:
        stmt = stmt.where(SecurityZone.camera_id == camera_id)
    rows = list(db.execute(stmt).scalars().all())
    items = [OfficeSecurityZoneResponse.model_validate(r).model_dump(mode="json") for r in rows]
    return OfficeSecurityListResponse(total=len(items), items=items)


@router.post(
    "/zones",
    response_model=OfficeSecurityZoneResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_security_zone(
    payload: OfficeSecurityZoneCreateRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityZoneResponse:
    _get_camera_or_404(db, payload.camera_id)
    try:
        poly = [[round(x, 5), round(y, 5)] for x, y in normalize_zone_polygon(payload.polygon_json)]
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    row = SecurityZone(
        camera_id=payload.camera_id,
        name=payload.name.strip(),
        zone_type=payload.zone_type,
        polygon_json=poly,
        severity=payload.severity,
        loitering_threshold_seconds=int(payload.loitering_threshold_seconds),
        detect_entry=bool(payload.detect_entry),
        detect_exit=bool(payload.detect_exit),
        restricted_hours_only=bool(payload.restricted_hours_only),
        alert_rules_json=dict(payload.alert_rules_json or {}),
        enabled=bool(payload.enabled),
        updated_by_user_id=principal.user_id,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return OfficeSecurityZoneResponse.model_validate(row)


@router.put("/zones/{zone_id}", response_model=OfficeSecurityZoneResponse)
def update_security_zone(
    zone_id: uuid.UUID,
    payload: OfficeSecurityZoneUpdateRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityZoneResponse:
    row = _get_zone_or_404(db, zone_id)
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.zone_type is not None:
        row.zone_type = payload.zone_type
    if payload.polygon_json is not None:
        try:
            row.polygon_json = [
                [round(x, 5), round(y, 5)] for x, y in normalize_zone_polygon(payload.polygon_json)
            ]
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    if payload.severity is not None:
        row.severity = payload.severity
    if payload.loitering_threshold_seconds is not None:
        row.loitering_threshold_seconds = int(payload.loitering_threshold_seconds)
    if payload.detect_entry is not None:
        row.detect_entry = bool(payload.detect_entry)
    if payload.detect_exit is not None:
        row.detect_exit = bool(payload.detect_exit)
    if payload.restricted_hours_only is not None:
        row.restricted_hours_only = bool(payload.restricted_hours_only)
    if payload.alert_rules_json is not None:
        row.alert_rules_json = dict(payload.alert_rules_json)
    if payload.enabled is not None:
        row.enabled = bool(payload.enabled)
    row.updated_by_user_id = principal.user_id

    db.commit()
    db.refresh(row)
    return OfficeSecurityZoneResponse.model_validate(row)


@router.delete("/zones/{zone_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_security_zone(
    zone_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> Response:
    row = _get_zone_or_404(db, zone_id)
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Phase 5: Object / Laptop Monitoring Configurations
# ---------------------------------------------------------------------------


@router.get("/object-detectors", response_model=list[ObjectDetectorCatalogItem])
def list_object_detectors(
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> list[ObjectDetectorCatalogItem]:
    return [ObjectDetectorCatalogItem(**item) for item in get_object_detector_catalog()]


@router.get("/object-configs", response_model=OfficeSecurityListResponse)
def list_object_monitoring_configs(
    camera_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityListResponse:
    stmt = select(ObjectMonitoringConfiguration).order_by(ObjectMonitoringConfiguration.label)
    if camera_id is not None:
        stmt = stmt.where(ObjectMonitoringConfiguration.camera_id == camera_id)
    rows = list(db.execute(stmt).scalars().all())
    items = [
        OfficeSecurityObjectConfigResponse.model_validate(r).model_dump(mode="json") for r in rows
    ]
    return OfficeSecurityListResponse(total=len(items), items=items)


@router.post(
    "/object-configs",
    response_model=OfficeSecurityObjectConfigResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_object_monitoring_config(
    payload: OfficeSecurityObjectConfigCreateRequest,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityObjectConfigResponse:
    _get_camera_or_404(db, payload.camera_id)
    zone = _get_zone_or_404(db, payload.zone_id)
    if zone.camera_id != payload.camera_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Selected zone does not belong to the selected camera.",
        )

    row = ObjectMonitoringConfiguration(
        camera_id=payload.camera_id,
        zone_id=payload.zone_id,
        label=payload.label.strip(),
        object_type=payload.object_type.strip().lower(),
        expected_count=int(payload.expected_count),
        detector_backend=payload.detector_backend.strip(),
        baseline_present_threshold=float(payload.baseline_present_threshold),
        min_brightness=float(payload.min_brightness),
        min_blur_score=float(payload.min_blur_score),
        confirmation_frames=int(payload.confirmation_frames),
        confirmation_seconds=int(payload.confirmation_seconds),
        enabled=bool(payload.enabled),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return OfficeSecurityObjectConfigResponse.model_validate(row)


@router.put("/object-configs/{config_id}", response_model=OfficeSecurityObjectConfigResponse)
def update_object_monitoring_config(
    config_id: uuid.UUID,
    payload: OfficeSecurityObjectConfigUpdateRequest,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecurityObjectConfigResponse:
    row = _get_object_config_or_404(db, config_id)
    if payload.label is not None:
        row.label = payload.label.strip()
    if payload.object_type is not None:
        row.object_type = payload.object_type.strip().lower()
    if payload.expected_count is not None:
        row.expected_count = int(payload.expected_count)
    if payload.detector_backend is not None:
        row.detector_backend = payload.detector_backend.strip()
    if payload.baseline_present_threshold is not None:
        row.baseline_present_threshold = float(payload.baseline_present_threshold)
    if payload.min_brightness is not None:
        row.min_brightness = float(payload.min_brightness)
    if payload.min_blur_score is not None:
        row.min_blur_score = float(payload.min_blur_score)
    if payload.confirmation_frames is not None:
        row.confirmation_frames = int(payload.confirmation_frames)
    if payload.confirmation_seconds is not None:
        row.confirmation_seconds = int(payload.confirmation_seconds)
    if payload.enabled is not None:
        row.enabled = bool(payload.enabled)

    db.commit()
    db.refresh(row)
    return OfficeSecurityObjectConfigResponse.model_validate(row)


@router.delete("/object-configs/{config_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_object_monitoring_config(
    config_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> Response:
    row = _get_object_config_or_404(db, config_id)
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/object-configs/{config_id}/capture-baseline", response_model=CaptureBaselineResponse)
def capture_object_baseline(
    config_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> CaptureBaselineResponse:
    """Capture a baseline snapshot & luminance signature from the camera's latest live frame."""
    row = _get_object_config_or_404(db, config_id)
    cam = _get_camera_or_404(db, row.camera_id)
    zone = _get_zone_or_404(db, row.zone_id)

    frame_jpeg = _get_latest_camera_preview_bytes(cam)
    if not frame_jpeg:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No live preview frame is available yet. Start camera monitoring before capturing a baseline.",
        )

    features = extract_baseline_features(frame_jpeg, polygon=zone.polygon_json)
    if features.get("extractor") == "unavailable":
        return CaptureBaselineResponse(
            config_id=row.id,
            captured=False,
            extractor="unavailable",
            class_verified=False,
            message="Image decoding unavailable (install Pillow or OpenCV in the backend environment).",
        )

    now = datetime.now(timezone.utc)
    retention_setting = db.execute(
        select(OfficeSecuritySetting).where(OfficeSecuritySetting.settings_key == "default")
    ).scalar_one_or_none()
    retention_days = int(retention_setting.retention_days) if retention_setting else 30

    object_key = f"office-security/{cam.id}/baselines/{row.id}-{int(now.timestamp())}.jpg"
    storage = get_storage_backend()
    storage.put_bytes(object_key, frame_jpeg, content_type="image/jpeg")

    ev = SecurityEvidence(
        event_id=None,
        camera_id=cam.id,
        evidence_type="baseline",
        object_key=object_key,
        content_type="image/jpeg",
        size_bytes=len(frame_jpeg),
        sha256_checksum=hashlib.sha256(frame_jpeg).hexdigest(),
        retention_expires_at=now + timedelta(days=max(1, retention_days)),
        captured_at=now,
    )
    db.add(ev)

    row.baseline_snapshot_key = object_key
    row.baseline_metadata_json = features
    row.baseline_captured_at = now
    row.current_status = "present"
    row.last_transition_reason = "Baseline snapshot captured from active camera frame."
    db.commit()

    return CaptureBaselineResponse(
        config_id=row.id,
        captured=True,
        baseline_snapshot_key=object_key,
        baseline_captured_at=now,
        extractor=str(features.get("extractor") or "baseline_diff_heuristic"),
        class_verified=bool(features.get("class_verified")),
        brightness=features.get("brightness"),
        blur_score=features.get("blur_score"),
        message="Baseline captured successfully. Heuristic change detection is now active for this workstation zone.",
    )


# ---------------------------------------------------------------------------
# Phase 6: Security Events & Review Workflow
# ---------------------------------------------------------------------------


@router.get("/events", response_model=OfficeSecurityListResponse)
def list_security_events(
    camera_id: uuid.UUID | None = Query(default=None),
    event_type: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityListResponse:
    stmt = select(SecurityEvent)
    count_stmt = select(func.count(SecurityEvent.id))

    if camera_id is not None:
        stmt = stmt.where(SecurityEvent.camera_id == camera_id)
        count_stmt = count_stmt.where(SecurityEvent.camera_id == camera_id)
    if event_type:
        stmt = stmt.where(SecurityEvent.event_type == event_type)
        count_stmt = count_stmt.where(SecurityEvent.event_type == event_type)
    if severity:
        stmt = stmt.where(SecurityEvent.severity == severity)
        count_stmt = count_stmt.where(SecurityEvent.severity == severity)
    if status_filter:
        stmt = stmt.where(SecurityEvent.status == status_filter)
        count_stmt = count_stmt.where(SecurityEvent.status == status_filter)

    total = int(db.execute(count_stmt).scalar() or 0)
    rows = list(
        db.execute(stmt.order_by(desc(SecurityEvent.event_timestamp)).offset(offset).limit(limit))
        .scalars()
        .all()
    )
    items = [OfficeSecurityEventResponse.model_validate(r).model_dump(mode="json") for r in rows]
    return OfficeSecurityListResponse(total=total, items=items)


@router.get("/events/{event_id}", response_model=OfficeSecurityEventDetailResponse)
def get_security_event_detail(
    event_id: uuid.UUID,
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityEventDetailResponse:
    event = _get_event_or_404(db, event_id)
    alerts = list(
        db.execute(
            select(SecurityAlert)
            .where(SecurityAlert.event_id == event.id)
            .order_by(desc(SecurityAlert.created_at))
        )
        .scalars()
        .all()
    )
    evidence = list(
        db.execute(
            select(SecurityEvidence)
            .where(SecurityEvidence.event_id == event.id)
            .order_by(desc(SecurityEvidence.captured_at))
        )
        .scalars()
        .all()
    )
    base = OfficeSecurityEventResponse.model_validate(event).model_dump()
    return OfficeSecurityEventDetailResponse(
        **base,
        alerts=[OfficeSecurityAlertResponse.model_validate(a) for a in alerts],
        evidence=[OfficeSecurityEvidenceResponse.model_validate(e) for e in evidence],
    )


@router.post("/events/{event_id}/review", response_model=OfficeSecurityEventResponse)
def review_security_event(
    event_id: uuid.UUID,
    payload: OfficeSecurityEventReviewRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityEventResponse:
    if payload.action in {"resolve", "false_positive", "reopen"} and not _has_effective_role(
        principal, "reviewer"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reviewer or Admin role is required to resolve, reopen, or mark events as false positive.",
        )

    event = _get_event_or_404(db, event_id)
    now = datetime.now(timezone.utc)

    if payload.action == "acknowledge":
        event.status = EVENT_STATUS_ACKNOWLEDGED
        if event.acknowledged_at is None:
            event.acknowledged_at = now
    elif payload.action == "resolve":
        event.status = EVENT_STATUS_RESOLVED
        if event.acknowledged_at is None:
            event.acknowledged_at = now
        event.resolved_at = now
    elif payload.action == "false_positive":
        event.status = EVENT_STATUS_FALSE_POSITIVE
        if event.acknowledged_at is None:
            event.acknowledged_at = now
        event.resolved_at = now
    elif payload.action == "reopen":
        event.status = EVENT_STATUS_OPEN
        event.resolved_at = None

    if payload.review_notes is not None:
        event.review_notes = payload.review_notes.strip() or None
    event.assigned_reviewer_user_id = principal.user_id
    event.assigned_reviewer_name = principal.display_name
    event.updated_by_name = principal.display_name

    db.commit()
    db.refresh(event)
    return OfficeSecurityEventResponse.model_validate(event)


# ---------------------------------------------------------------------------
# Phase 6: Alerts, Channel Status & Retries
# ---------------------------------------------------------------------------


@router.get("/alerts", response_model=OfficeSecurityListResponse)
def list_security_alerts(
    event_id: uuid.UUID | None = Query(default=None),
    channel: str | None = Query(default=None),
    delivery_status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> OfficeSecurityListResponse:
    stmt = select(SecurityAlert)
    count_stmt = select(func.count(SecurityAlert.id))
    if event_id is not None:
        stmt = stmt.where(SecurityAlert.event_id == event_id)
        count_stmt = count_stmt.where(SecurityAlert.event_id == event_id)
    if channel:
        stmt = stmt.where(SecurityAlert.channel == channel)
        count_stmt = count_stmt.where(SecurityAlert.channel == channel)
    if delivery_status:
        stmt = stmt.where(SecurityAlert.delivery_status == delivery_status)
        count_stmt = count_stmt.where(SecurityAlert.delivery_status == delivery_status)

    total = int(db.execute(count_stmt).scalar() or 0)
    rows = list(
        db.execute(stmt.order_by(desc(SecurityAlert.created_at)).offset(offset).limit(limit))
        .scalars()
        .all()
    )
    items = [OfficeSecurityAlertResponse.model_validate(r).model_dump(mode="json") for r in rows]
    return OfficeSecurityListResponse(total=total, items=items)


@router.get("/notifications/status")
def get_notifications_status(
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("operator")),
) -> dict:
    return get_office_notification_channel_status(settings)


@router.post("/alerts/{alert_id}/retry", response_model=OfficeSecurityAlertResponse)
def retry_single_alert(
    alert_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> OfficeSecurityAlertResponse:
    alert = db.execute(select(SecurityAlert).where(SecurityAlert.id == alert_id)).scalar_one_or_none()
    if alert is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Security alert not found.")
    updated = retry_security_alert(db, alert, settings=settings)
    db.commit()
    db.refresh(updated)
    return OfficeSecurityAlertResponse.model_validate(updated)


@router.post("/alerts/process-retries", response_model=AlertRetrySweepResponse)
def trigger_alert_retry_sweep(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> AlertRetrySweepResponse:
    res = process_due_security_alert_retries(db, settings=settings)
    return AlertRetrySweepResponse(**res)


# ---------------------------------------------------------------------------
# Phase 6: Authenticated Evidence Center & Retention Cleanup
# ---------------------------------------------------------------------------


@router.get("/evidence", response_model=OfficeSecurityListResponse)
def list_security_evidence(
    camera_id: uuid.UUID | None = Query(default=None),
    event_id: uuid.UUID | None = Query(default=None),
    evidence_type: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> OfficeSecurityListResponse:
    stmt = select(SecurityEvidence)
    count_stmt = select(func.count(SecurityEvidence.id))

    if camera_id is not None:
        stmt = stmt.where(SecurityEvidence.camera_id == camera_id)
        count_stmt = count_stmt.where(SecurityEvidence.camera_id == camera_id)
    if event_id is not None:
        stmt = stmt.where(SecurityEvidence.event_id == event_id)
        count_stmt = count_stmt.where(SecurityEvidence.event_id == event_id)
    if evidence_type:
        stmt = stmt.where(SecurityEvidence.evidence_type == evidence_type)
        count_stmt = count_stmt.where(SecurityEvidence.evidence_type == evidence_type)

    total = int(db.execute(count_stmt).scalar() or 0)
    rows = list(
        db.execute(stmt.order_by(desc(SecurityEvidence.captured_at)).offset(offset).limit(limit))
        .scalars()
        .all()
    )
    items = [OfficeSecurityEvidenceResponse.model_validate(r).model_dump(mode="json") for r in rows]
    return OfficeSecurityListResponse(total=total, items=items)


def _fetch_evidence_blob(
    evidence_id: uuid.UUID,
    db: Session,
    settings: Settings,
) -> tuple[SecurityEvidence, bytes]:
    ev = db.execute(
        select(SecurityEvidence).where(SecurityEvidence.id == evidence_id)
    ).scalar_one_or_none()
    if ev is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence item not found.")
    try:
        blob = get_storage_backend().get_bytes(ev.object_key)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence file is unavailable in object storage.",
        ) from exc
    return ev, blob


@router.get("/evidence/{evidence_id}/file")
def view_evidence_file(
    evidence_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> Response:
    ev, blob = _fetch_evidence_blob(evidence_id, db, settings)
    return Response(
        content=blob,
        media_type=ev.content_type or "application/octet-stream",
        headers={"Cache-Control": "private, max-age=120"},
    )


@router.get("/evidence/{evidence_id}/download")
def download_evidence_file(
    evidence_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
) -> Response:
    ev, blob = _fetch_evidence_blob(evidence_id, db, settings)
    ev.download_count = int(ev.download_count or 0) + 1
    ev.last_downloaded_by = principal.display_name
    ev.last_downloaded_at = datetime.now(timezone.utc)
    db.commit()

    ext = "mp4" if "mp4" in (ev.content_type or "").lower() else "jpg"
    filename = f"wicps-offsec-{ev.evidence_type}-{str(ev.id)[:8]}.{ext}"
    return Response(
        content=blob,
        media_type=ev.content_type or "application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/evidence/retention-cleanup", response_model=EvidenceRetentionCleanupResponse)
def cleanup_expired_evidence(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> EvidenceRetentionCleanupResponse:
    now = datetime.now(timezone.utc)
    expired = list(
        db.execute(
            select(SecurityEvidence).where(
                SecurityEvidence.retention_expires_at.is_not(None),
                SecurityEvidence.retention_expires_at <= now,
            )
        )
        .scalars()
        .all()
    )
    storage = get_storage_backend()
    deleted_blobs = 0
    storage_errors = 0
    for ev in expired:
        try:
            storage.delete(ev.object_key)
            deleted_blobs += 1
        except Exception:
            storage_errors += 1
        db.delete(ev)
    db.commit()
    return EvidenceRetentionCleanupResponse(
        deleted_records=len(expired),
        deleted_blobs=deleted_blobs,
        storage_errors=storage_errors,
    )


# ---------------------------------------------------------------------------
# Settings (Admin-only)
# ---------------------------------------------------------------------------


@router.get("/settings", response_model=OfficeSecuritySettingsResponse)
def get_security_settings(
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecuritySettingsResponse:
    """Admin-only Office Security module settings."""
    row = db.execute(
        select(OfficeSecuritySetting).where(OfficeSecuritySetting.settings_key == "default")
    ).scalar_one_or_none()
    if row is None:
        return OfficeSecuritySettingsResponse(
            retention_days=30,
            enabled_channels=["in_app"],
            email_recipients=[],
            default_person_confidence=0.45,
            default_loitering_seconds=60,
            default_cooldown_seconds=90,
            object_detector_backend="baseline_diff_heuristic",
            updated_at=None,
        )
    return OfficeSecuritySettingsResponse(
        retention_days=int(row.retention_days),
        enabled_channels=list(row.enabled_channels_json or ["in_app"]),
        email_recipients=list(row.email_recipients_json or []),
        default_person_confidence=float(row.default_person_confidence),
        default_loitering_seconds=int(row.default_loitering_seconds),
        default_cooldown_seconds=int(row.default_cooldown_seconds),
        object_detector_backend=row.object_detector_backend,
        updated_at=row.updated_at,
    )


@router.put("/settings", response_model=OfficeSecuritySettingsResponse)
def update_security_settings(
    payload: OfficeSecuritySettingsUpdateRequest,
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_roles("admin")),
) -> OfficeSecuritySettingsResponse:
    """Admin-only update of Office Security retention, notification channels, and default thresholds."""
    cleaned_emails = []
    for raw_email in payload.email_recipients:
        em = raw_email.strip().lower()
        if not em:
            continue
        if "@" not in em or " " in em or "\r" in em or "\n" in em:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid email recipient format: {raw_email!r}",
            )
        if em not in cleaned_emails:
            cleaned_emails.append(em)

    row = db.execute(
        select(OfficeSecuritySetting).where(OfficeSecuritySetting.settings_key == "default")
    ).scalar_one_or_none()
    if row is None:
        row = OfficeSecuritySetting(settings_key="default")
        db.add(row)

    row.retention_days = int(payload.retention_days)
    row.enabled_channels_json = list(dict.fromkeys(payload.enabled_channels))
    row.email_recipients_json = cleaned_emails
    row.default_person_confidence = float(payload.default_person_confidence)
    row.default_loitering_seconds = int(payload.default_loitering_seconds)
    row.default_cooldown_seconds = int(payload.default_cooldown_seconds)
    row.updated_by_user_id = principal.user_id

    db.commit()
    db.refresh(row)

    return OfficeSecuritySettingsResponse(
        retention_days=int(row.retention_days),
        enabled_channels=list(row.enabled_channels_json or ["in_app"]),
        email_recipients=list(row.email_recipients_json or []),
        default_person_confidence=float(row.default_person_confidence),
        default_loitering_seconds=int(row.default_loitering_seconds),
        default_cooldown_seconds=int(row.default_cooldown_seconds),
        object_detector_backend=row.object_detector_backend,
        updated_at=row.updated_at,
    )
