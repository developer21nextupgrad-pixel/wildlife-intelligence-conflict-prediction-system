"""WICPS Night Watch & Smart Emergency Alert System — Service Layer & Event Adapters (Part 1).

Connects the pure-Python Night Watch core domain engine (``night_watch_core.py``) with:
- PostgreSQL/PostGIS & SQLite spatial queries over existing ``risk_zones`` and ``villages``
- Existing ``alerts`` / ``alert_audit_logs`` via ``alert_decision_engine.create_night_watch_alert``
- Existing ``incidents``, ``sightings``, ``cameras``, ``cctv_cameras``, ``forest_officers``
- Extensible event adapters for live CCTV, video detection tracks, animal detections,
  incidents, sightings, camera offline monitoring, and future external adapters
- Range-level access control (RBAC) for forest officers, reviewers, and admins
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, desc, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import is_postgres_backend
from app.core.security import AuthenticatedPrincipal
from app.models import (
    Alert,
    Camera,
    CctvCamera,
    CctvDetectionEvent,
    ForestOfficer,
    Incident,
    NightWatchEventRecord,
    NightWatchSchedule,
    NightWatchScheduleAuditLog,
    NightWatchZoneConfig,
    RiskZone,
    Sighting,
    Village,
)
from app.services.alert_decision_engine import (
    TERMINAL_ALERT_STATES,
    create_night_watch_alert,
)
from app.services.night_watch_core import (
    ALL_EVENT_CATEGORIES,
    EVENT_CATEGORY_CAMERA_OFFLINE,
    PROC_STATUS_ALERT_CREATED,
    PROC_STATUS_FAILED,
    PROC_STATUS_LOW_RISK_LOGGED,
    PROC_STATUS_OUTSIDE_SCHEDULE,
    PROC_STATUS_PROCESSING,
    PROC_STATUS_QUEUED,
    PROC_STATUS_REJECTED,
    PROC_STATUS_SUPPRESSED_COOLDOWN,
    PROC_STATUS_SUPPRESSED_DUPLICATE,
    PROC_STATUS_ZONE_INACTIVE,
    RecentAlertSnapshot,
    RiskAssessmentInput,
    ScheduleDefinition,
    assess_night_watch_risk,
    compute_event_fingerprint,
    distance_to_polygon_km,
    evaluate_dedup_and_cooldown,
    evaluate_night_watch_schedule,
    get_detection_capability_matrix,
    haversine_distance_km,
    normalize_event_category,
    parse_hhmm_time,
    point_in_polygon,
    validate_night_watch_event_input,
    validate_timezone_name,
)
from app.services.spatial import make_point_geom

logger = logging.getLogger("wicps.night_watch")


# ---------------------------------------------------------------------------
# Range-Level Access Control (RBAC)
# ---------------------------------------------------------------------------


def resolve_principal_allowed_ranges(
    db: Session,
    principal: AuthenticatedPrincipal,
) -> set[str] | None:
    """Return allowed lowercase forest_range names for ``principal``, or ``None`` if unrestricted.

    Rules:
    - ``admin`` role always has division-wide unrestricted access (returns ``None``).
    - Non-admin principals with explicit ``forest_ranges`` JWT claims are restricted to those ranges.
    - Non-admin principals matching a ``ForestOfficer`` record (by name/email) inherit that officer's
      assigned ``forest_range`` when no explicit JWT range claim was supplied.
    """
    if "admin" in principal.effective_roles:
        return None

    if principal.forest_ranges:
        return {r.strip().lower() for r in principal.forest_ranges if r.strip()}

    # Optional fallback lookup against ForestOfficer by display_name or badge/email prefix
    candidates = [
        v.strip().lower()
        for v in (principal.display_name, principal.email, principal.subject)
        if v and v.strip()
    ]
    if candidates:
        matched_officers = list(
            db.scalars(
                select(ForestOfficer).where(
                    func.lower(ForestOfficer.name).in_(candidates)
                )
            ).all()
        )
        if matched_officers:
            return {
                o.forest_range.strip().lower()
                for o in matched_officers
                if o.forest_range and o.forest_range.strip()
            }

    return None


def assert_night_watch_range_access(
    db: Session,
    principal: AuthenticatedPrincipal,
    target_forest_range: str | None,
    *,
    action: str = "access",
) -> None:
    """Enforce range-level authorization; raises HTTP 403 when caller lacks range permission."""
    allowed = resolve_principal_allowed_ranges(db, principal)
    if allowed is None:
        return
    if not target_forest_range or not target_forest_range.strip():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Division-wide Night Watch {action} requires administrator privileges.",
        )
    if target_forest_range.strip().lower() not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Access denied: your account is not authorized for forest range "
                f"'{target_forest_range}'."
            ),
        )


# ---------------------------------------------------------------------------
# Spatial Zone & Context Resolution (PostGIS + SQLite Parity)
# ---------------------------------------------------------------------------


@dataclass
class ResolvedZoneMatch:
    zone: RiskZone | None
    config: NightWatchZoneConfig | None
    inside_polygon: bool
    distance_km: float | None


def resolve_risk_zone_for_point(
    db: Session,
    *,
    latitude: float,
    longitude: float,
    explicit_risk_zone_id: uuid.UUID | None = None,
    default_buffer_km: float = 1.0,
) -> ResolvedZoneMatch:
    """Resolve matching ``RiskZone`` + ``NightWatchZoneConfig`` using PostGIS when available
    and exact polygon ray-casting / boundary distance fallback on SQLite.
    """
    configs_by_zone: dict[uuid.UUID, NightWatchZoneConfig] = {
        cfg.risk_zone_id: cfg
        for cfg in db.scalars(select(NightWatchZoneConfig)).all()
    }

    if explicit_risk_zone_id is not None:
        rz = db.get(RiskZone, explicit_risk_zone_id)
        if rz is not None:
            cfg = configs_by_zone.get(rz.id)
            inside = point_in_polygon(latitude, longitude, rz.polygon_coordinates or [])
            dist = 0.0 if inside else distance_to_polygon_km(latitude, longitude, rz.polygon_coordinates or [])
            return ResolvedZoneMatch(zone=rz, config=cfg, inside_polygon=inside, distance_km=dist)

    # On PostgreSQL/PostGIS, try native ST_Intersects first for exact spatial index usage
    if is_postgres_backend(db):
        try:
            point_expr = func.ST_SetSRID(func.ST_MakePoint(longitude, latitude), 4326)
            containing = list(
                db.scalars(
                    select(RiskZone)
                    .where(
                        RiskZone.is_demo.is_(False),
                        func.ST_Intersects(RiskZone.geom, point_expr),
                    )
                    .order_by(desc(RiskZone.risk_score))
                ).all()
            )
            if containing:
                best = containing[0]
                return ResolvedZoneMatch(
                    zone=best,
                    config=configs_by_zone.get(best.id),
                    inside_polygon=True,
                    distance_km=0.0,
                )
        except Exception as exc:
            logger.debug("PostGIS ST_Intersects fallback to Python geometry: %s", exc)

    zones = list(
        db.scalars(
            select(RiskZone).where(RiskZone.is_demo.is_(False)).order_by(desc(RiskZone.risk_score))
        ).all()
    )
    if not zones:
        # Also check any non-filtered zones in isolated tests if only demo-flagged zones exist
        zones = list(db.scalars(select(RiskZone).order_by(desc(RiskZone.risk_score))).all())

    # 1. Exact polygon containment (prefer highest risk_score zone if overlapping)
    for rz in zones:
        coords = rz.polygon_coordinates or []
        if coords and point_in_polygon(latitude, longitude, coords):
            return ResolvedZoneMatch(
                zone=rz,
                config=configs_by_zone.get(rz.id),
                inside_polygon=True,
                distance_km=0.0,
            )

    # 2. Proximity buffer match (respecting each zone's configured proximity_buffer_km)
    best_near: ResolvedZoneMatch | None = None
    best_dist = float("inf")
    for rz in zones:
        cfg = configs_by_zone.get(rz.id)
        buffer_km = float(cfg.proximity_buffer_km) if cfg is not None else float(default_buffer_km)
        if buffer_km <= 0.0:
            continue
        coords = rz.polygon_coordinates or []
        dist = (
            distance_to_polygon_km(latitude, longitude, coords)
            if coords
            else haversine_distance_km(latitude, longitude, rz.center_lat, rz.center_lng)
        )
        if dist <= buffer_km and dist < best_dist:
            best_dist = dist
            best_near = ResolvedZoneMatch(
                zone=rz,
                config=cfg,
                inside_polygon=False,
                distance_km=dist,
            )

    if best_near is not None:
        return best_near

    return ResolvedZoneMatch(zone=None, config=None, inside_polygon=False, distance_km=None)


def _find_nearest_village_with_distance(
    db: Session,
    latitude: float,
    longitude: float,
    max_km: float = 25.0,
) -> tuple[Village | None, float | None]:
    villages = list(db.scalars(select(Village)).all())
    best_v: Village | None = None
    best_d = max_km
    for v in villages:
        d = haversine_distance_km(latitude, longitude, v.latitude, v.longitude)
        if d <= best_d:
            best_d = d
            best_v = v
    return (best_v, round(best_d, 3)) if best_v is not None else (None, None)


def _load_schedule_definitions(db: Session) -> list[ScheduleDefinition]:
    rows = list(db.scalars(select(NightWatchSchedule)).all())
    defs: list[ScheduleDefinition] = []
    for row in rows:
        days = tuple(int(d) for d in (row.days_of_week_json or [])) if row.days_of_week_json else None
        overrides = tuple(ov for ov in (row.overrides_json or []) if isinstance(ov, dict))
        defs.append(
            ScheduleDefinition(
                schedule_id=str(row.id),
                name=row.name,
                scope_type=row.scope_type,
                forest_range=row.forest_range,
                risk_zone_id=str(row.risk_zone_id) if row.risk_zone_id else None,
                start_time=row.start_time,
                end_time=row.end_time,
                timezone_name=row.timezone_name,
                day_type=row.day_type,
                days_of_week=days,
                enabled=bool(row.enabled),
                priority=int(row.priority or 0),
                overrides=overrides,
            )
        )
    return defs


def _gather_historical_context(
    db: Session,
    *,
    latitude: float,
    longitude: float,
    event_timestamp: datetime,
    risk_zone_id: uuid.UUID | None,
    event_category: str,
    species: str | None,
    animal_identity_id: uuid.UUID | None,
    current_event_id: uuid.UUID | None = None,
    radius_km: float = 5.0,
) -> dict[str, int]:
    """Gather real WICPS historical incident, recent sighting, and repeated-movement counts
    strictly bounded at or before ``event_timestamp`` (zero future data leakage).
    """
    ev_utc = (
        event_timestamp.astimezone(timezone.utc)
        if event_timestamp.tzinfo is not None
        else event_timestamp.replace(tzinfo=timezone.utc)
    )
    inc_since = ev_utc - timedelta(days=90)
    sight_since = ev_utc - timedelta(hours=24)
    repeat_since = ev_utc - timedelta(hours=6)

    # Bounding-box pre-filter (~0.06 deg ~= 6.6 km)
    lat_delta = max(0.05, radius_km / 111.0)
    lng_delta = max(0.05, radius_km / 90.0)

    incidents = list(
        db.scalars(
            select(Incident).where(
                Incident.is_demo.is_(False),
                Incident.date_time >= inc_since,
                Incident.date_time <= ev_utc,
                Incident.latitude >= latitude - lat_delta,
                Incident.latitude <= latitude + lat_delta,
                Incident.longitude >= longitude - lng_delta,
                Incident.longitude <= longitude + lng_delta,
            )
        ).all()
    )
    hist_count = 0
    severe_count = 0
    human_inj_count = 0
    livestock_count = 0
    for inc in incidents:
        if haversine_distance_km(latitude, longitude, inc.latitude, inc.longitude) <= radius_km:
            hist_count += 1
            if (inc.severity or "").strip().lower() in {"high", "critical"}:
                severe_count += 1
            if int(inc.human_injuries_count or 0) > 0 or (inc.human_injury or "None") != "None":
                human_inj_count += 1
            if int(inc.livestock_loss_count or 0) > 0:
                livestock_count += 1

    sightings = list(
        db.scalars(
            select(Sighting).where(
                Sighting.is_demo.is_(False),
                Sighting.timestamp >= sight_since,
                Sighting.timestamp <= ev_utc,
                Sighting.latitude >= latitude - lat_delta,
                Sighting.latitude <= latitude + lat_delta,
                Sighting.longitude >= longitude - lng_delta,
                Sighting.longitude <= longitude + lng_delta,
            )
        ).all()
    )
    recent_sightings = sum(
        1
        for s in sightings
        if haversine_distance_km(latitude, longitude, s.latitude, s.longitude) <= radius_km
    )

    # Repeated Night Watch movement in last 6 hours (same zone or animal identity)
    repeat_stmt = select(func.count(NightWatchEventRecord.id)).where(
        NightWatchEventRecord.event_timestamp.is_not(None),
        NightWatchEventRecord.event_timestamp >= repeat_since,
        NightWatchEventRecord.event_timestamp <= ev_utc,
        NightWatchEventRecord.event_category == event_category,
        NightWatchEventRecord.processing_status != PROC_STATUS_REJECTED,
    )
    if current_event_id is not None:
        repeat_stmt = repeat_stmt.where(NightWatchEventRecord.id != current_event_id)
    if animal_identity_id is not None:
        repeat_stmt = repeat_stmt.where(NightWatchEventRecord.animal_identity_id == animal_identity_id)
    elif risk_zone_id is not None:
        repeat_stmt = repeat_stmt.where(NightWatchEventRecord.risk_zone_id == risk_zone_id)
    repeated_count = int(db.scalar(repeat_stmt) or 0)

    return {
        "historical_incidents_count": hist_count,
        "severe_incidents_count": severe_count,
        "human_injury_incidents_count": human_inj_count,
        "livestock_loss_incidents_count": livestock_count,
        "recent_sightings_24h": recent_sightings,
        "repeated_movement_count": repeated_count,
    }


def _load_recent_night_watch_alerts(
    db: Session,
    *,
    risk_zone_id: uuid.UUID | None,
    forest_range: str | None,
    event_timestamp: datetime,
    lookback_minutes: int,
) -> list[RecentAlertSnapshot]:
    ev_utc = (
        event_timestamp.astimezone(timezone.utc)
        if event_timestamp.tzinfo is not None
        else event_timestamp.replace(tzinfo=timezone.utc)
    )
    window_start = ev_utc - timedelta(minutes=max(60, lookback_minutes + 30))
    window_end = ev_utc + timedelta(minutes=max(60, lookback_minutes + 30))

    stmt = select(Alert).where(
        Alert.source_type == "night_watch",
        Alert.triggered_at >= window_start,
        Alert.triggered_at <= window_end,
        Alert.lifecycle_status.notin_(list(TERMINAL_ALERT_STATES)),
    )
    if risk_zone_id is not None:
        stmt = stmt.where(Alert.risk_zone_id == risk_zone_id)
    elif forest_range:
        stmt = stmt.where(func.lower(Alert.forest_range) == forest_range.strip().lower())

    rows = list(db.scalars(stmt.order_by(desc(Alert.triggered_at)).limit(50)).all())
    snapshots: list[RecentAlertSnapshot] = []
    for alert in rows:
        ev_json = alert.supporting_evidence_json or {}
        snapshots.append(
            RecentAlertSnapshot(
                alert_id=str(alert.id),
                severity=alert.severity,
                event_category=ev_json.get("event_category"),
                species=ev_json.get("species") or alert.species,
                event_fingerprint=ev_json.get("event_fingerprint"),
                animal_identity_id=(
                    str(alert.animal_identity_id) if alert.animal_identity_id else None
                ),
                triggered_at=alert.triggered_at,
                lifecycle_status=alert.lifecycle_status,
            )
        )
    return snapshots


# ---------------------------------------------------------------------------
# Extensible Event Source Adapters
# ---------------------------------------------------------------------------


def build_event_dict_from_cctv(
    event: CctvDetectionEvent,
    camera: CctvCamera,
    *,
    crop_object_key: str | None = None,
    api_prefix: str = "/api/v1",
) -> dict[str, Any]:
    """Adapt a live ``CctvDetectionEvent`` into a canonical Night Watch ingestion payload."""
    category = normalize_event_category(
        species=event.common_name or event.species_label,
        detector_category=event.category,
    )
    confidence = float(event.species_confidence or event.detector_confidence or 0.0)
    prefix = (api_prefix or "/api/v1").rstrip("/")
    snapshot_url = (
        f"{prefix}/cctv/events/{event.id}/snapshot" if event.snapshot_object_key else None
    )
    if crop_object_key:
        crop_image_url: str | None = f"{prefix}/cctv/events/{event.id}/crop"
    elif event.embedding_id:
        crop_image_url = f"{prefix}/animal-intelligence/crops/{event.embedding_id}/image"
    else:
        crop_image_url = None
    return {
        "source_type": "live_cctv",
        "source_id": str(camera.id),
        "detection_id": str(event.id),
        "cctv_camera_id": camera.id,
        "animal_identity_id": event.animal_identity_id,
        "event_category": category,
        "species": event.common_name or event.species_label,
        "event_timestamp": event.detected_at,
        "latitude": float(event.latitude),
        "longitude": float(event.longitude),
        "forest_range": event.forest_range or camera.forest_range,
        "district": camera.district,
        "confidence_score": confidence,
        "track_id": int(event.track_id),
        "is_verified_source": False,
        "evidence_ref": snapshot_url,
        "evidence_json": {
            "event_id": str(event.id),
            "camera_code": camera.camera_code,
            "camera_name": camera.name,
            "location_name": event.location_name,
            "track_id": event.track_id,
            "detector_confidence": event.detector_confidence,
            "species_confidence": event.species_confidence,
            "classification_confidence": getattr(event, "classification_confidence", None),
            "common_name": event.common_name,
            "scientific_name": event.scientific_name,
            "taxonomic_rank": getattr(event, "taxonomic_rank", None),
            "classification_status": getattr(event, "classification_status", None),
            "taxonomy_id": getattr(event, "taxonomy_id", None),
            "original_prediction": getattr(event, "original_prediction", None),
            "uncertainty_reason": getattr(event, "uncertainty_reason", None),
            "needs_review": bool(getattr(event, "needs_review", False)),
            "bbox": event.bbox or {},
            "reid_decision": event.reid_decision,
            "animal_code": event.animal_code,
            "embedding_id": str(event.embedding_id) if event.embedding_id else None,
            "snapshot_object_key": event.snapshot_object_key,
            "snapshot_url": snapshot_url,
            "crop_object_key": crop_object_key,
            "crop_image_url": crop_image_url,
        },
        "idempotency_key": f"live_cctv:{event.id}",
    }


def build_event_dict_from_video_track(
    *,
    job_id: uuid.UUID,
    track_summary: dict[str, Any],
    event_timestamp: datetime,
    latitude: float | None,
    longitude: float | None,
    forest_range: str | None = None,
    district: str | None = None,
    camera_id: uuid.UUID | None = None,
    evidence_ref: str | None = None,
) -> dict[str, Any]:
    """Adapt ONE tracked animal/human/vehicle summary from a completed video detection job.

    CRITICAL: Produces one Night Watch event per tracked entity, NEVER one per video frame!
    """
    track_id = int(track_summary.get("track_id", 0))
    species = track_summary.get("common_name") or track_summary.get("species_label")
    category = normalize_event_category(
        species=species,
        detector_category=track_summary.get("category"),
    )
    confidence = float(
        track_summary.get("max_confidence")
        or track_summary.get("avg_confidence")
        or 0.0
    )
    raw_identity = track_summary.get("animal_identity_id")
    identity_uuid: uuid.UUID | None = None
    if raw_identity:
        try:
            identity_uuid = uuid.UUID(str(raw_identity))
        except ValueError:
            identity_uuid = None

    return {
        "source_type": "video_detection",
        "source_id": str(job_id),
        "detection_id": f"{job_id}:track:{track_id}",
        "camera_id": camera_id,
        "animal_identity_id": identity_uuid,
        "event_category": category,
        "species": species,
        "event_timestamp": event_timestamp,
        "latitude": latitude,
        "longitude": longitude,
        "forest_range": forest_range,
        "district": district,
        "confidence_score": confidence,
        "track_id": track_id,
        "is_verified_source": False,
        "evidence_ref": evidence_ref,
        "evidence_json": {
            "video_job_id": str(job_id),
            "track_id": track_id,
            "frame_count": track_summary.get("frame_count"),
            "first_seen_seconds": track_summary.get("first_seen_seconds"),
            "last_seen_seconds": track_summary.get("last_seen_seconds"),
        },
        "idempotency_key": f"video_detection:{job_id}:track:{track_id}",
    }


def build_event_dict_from_camera_offline(
    camera: CctvCamera,
    *,
    detected_at: datetime,
    error_detail: str | None = None,
) -> dict[str, Any]:
    """Adapt a live CCTV camera offline/error telemetry transition into a CAMERA_OFFLINE event."""
    bucket_30m = int(detected_at.astimezone(timezone.utc).timestamp()) // 1800
    return {
        "source_type": "camera_monitoring",
        "source_id": str(camera.id),
        "detection_id": f"offline:{camera.id}:{bucket_30m}",
        "cctv_camera_id": camera.id,
        "event_category": EVENT_CATEGORY_CAMERA_OFFLINE,
        "species": None,
        "event_timestamp": detected_at,
        "latitude": float(camera.latitude),
        "longitude": float(camera.longitude),
        "forest_range": camera.forest_range,
        "district": camera.district,
        "confidence_score": None,
        "is_verified_source": True,
        "evidence_ref": camera.latest_preview_object_key,
        "evidence_json": {
            "camera_code": camera.camera_code,
            "camera_name": camera.name,
            "connection_status": camera.connection_status,
            "last_error": error_detail or camera.last_error,
        },
        "idempotency_key": f"camera_offline:{camera.id}:{bucket_30m}",
    }


# ---------------------------------------------------------------------------
# Core 10-Step Event Persistence & Evaluation Pipeline
# ---------------------------------------------------------------------------


def create_night_watch_event_record(
    db: Session,
    payload: dict[str, Any],
    *,
    settings: Settings | None = None,
) -> tuple[NightWatchEventRecord, bool]:
    """Persist an incoming Night Watch event record idempotently before/during processing.

    Returns ``(record, created_new)``. If ``idempotency_key`` already exists (even under
    concurrent requests), returns the existing record cleanly without creating a duplicate.
    """
    cfg = settings or get_settings()
    idem_key = (str(payload.get("idempotency_key") or "").strip() or None)
    if idem_key:
        idem_key = idem_key[:200]
        existing = db.scalars(
            select(NightWatchEventRecord).where(NightWatchEventRecord.idempotency_key == idem_key)
        ).first()
        if existing is not None:
            return existing, False

    raw_lat = payload.get("latitude")
    raw_lng = payload.get("longitude")
    safe_lat: float | None = None
    safe_lng: float | None = None
    geom_val: object | None = None
    try:
        if raw_lat is not None and raw_lng is not None:
            f_lat, f_lng = float(raw_lat), float(raw_lng)
            if -90.0 <= f_lat <= 90.0 and -180.0 <= f_lng <= 180.0:
                safe_lat, safe_lng = f_lat, f_lng
                geom_val = make_point_geom(f_lat, f_lng, is_postgres_backend(db))
    except (TypeError, ValueError):
        pass

    raw_conf = payload.get("confidence_score")
    safe_conf: float | None = None
    try:
        if raw_conf is not None:
            f_conf = float(raw_conf)
            if 0.0 <= f_conf <= 1.0:
                safe_conf = round(f_conf, 4)
    except (TypeError, ValueError):
        pass

    ev_json = dict(payload.get("evidence_json") or {})
    # Preserve raw invalid fields in evidence_json so rejected events have full forensic context
    if raw_lat is not None and safe_lat is None:
        ev_json["raw_latitude"] = raw_lat
    if raw_lng is not None and safe_lng is None:
        ev_json["raw_longitude"] = raw_lng
    if raw_conf is not None and safe_conf is None:
        ev_json["raw_confidence_score"] = raw_conf
    if payload.get("track_id") is not None:
        ev_json["track_id"] = payload.get("track_id")
    if payload.get("is_verified_source"):
        ev_json["is_verified_source"] = True

    raw_ev_ts = payload.get("event_timestamp")
    stored_ev_ts: datetime | None = None
    if isinstance(raw_ev_ts, datetime):
        if raw_ev_ts.tzinfo is None:
            ev_json["event_timestamp_was_naive"] = True
            stored_ev_ts = raw_ev_ts
        else:
            stored_ev_ts = raw_ev_ts.astimezone(timezone.utc)

    record = NightWatchEventRecord(
        source_type=str(payload.get("source_type") or "unknown").strip().lower()[:48],
        source_id=str(payload["source_id"])[:160] if payload.get("source_id") else None,
        detection_id=str(payload["detection_id"])[:160] if payload.get("detection_id") else None,
        camera_id=payload.get("camera_id"),
        cctv_camera_id=payload.get("cctv_camera_id"),
        animal_identity_id=payload.get("animal_identity_id"),
        risk_zone_id=payload.get("risk_zone_id"),
        event_category=str(payload.get("event_category") or "OTHER").strip().upper()[:48],
        species=str(payload["species"]).strip()[:120] if payload.get("species") else None,
        event_timestamp=stored_ev_ts,
        latitude=safe_lat,
        longitude=safe_lng,
        geom=geom_val,
        forest_range=str(payload["forest_range"]).strip()[:120] if payload.get("forest_range") else None,
        district=str(payload["district"]).strip()[:120] if payload.get("district") else None,
        confidence_score=safe_conf,
        evidence_ref=str(payload["evidence_ref"])[:512] if payload.get("evidence_ref") else None,
        evidence_json=ev_json or None,
        processing_status=PROC_STATUS_QUEUED,
        idempotency_key=idem_key,
        max_retries=int(cfg.night_watch_task_max_retries),
    )

    try:
        with db.begin_nested():
            db.add(record)
            db.flush()
        return record, True
    except IntegrityError:
        if idem_key:
            existing = db.scalars(
                select(NightWatchEventRecord).where(
                    NightWatchEventRecord.idempotency_key == idem_key
                )
            ).first()
            if existing is not None:
                return existing, False
        raise


def process_night_watch_event_record(
    db: Session,
    event_id: uuid.UUID,
    *,
    principal: AuthenticatedPrincipal | None = None,
    settings: Settings | None = None,
    now_utc: datetime | None = None,
) -> NightWatchEventRecord:
    """Execute the full 10-step Night Watch decision pipeline on a persisted event record.

    Pipeline:
      1. Structure/source/timestamp/coordinate validation (never fabricates missing fields)
      2. Camera resolution (fills coordinates ONLY from real registered Camera/CctvCamera)
      3. Zone spatial intersection / proximity buffer check against existing ``risk_zones``
      4. Schedule check using strictly ``event_timestamp`` in schedule timezone
      5. Zone activation, category filter, and confidence threshold check
      6. Historical incidents, recent sightings, village proximity & repeated movement context
      7. Explainable heuristic risk assessment (``night_watch_heuristic_v1.0``)
      8. Stable event fingerprint computation
      9. Deduplication, cooldown, and Critical-event bypass evaluation
      10. Unified Alert Decision Engine creation (``create_night_watch_alert``) -> notification-ready
    """
    cfg = settings or get_settings()
    record = db.get(NightWatchEventRecord, event_id)
    if record is None:
        raise ValueError(f"NightWatchEventRecord {event_id} not found.")

    # Idempotency guard: already finalized terminal processing outcomes are never re-alerted
    if record.processing_status in {
        PROC_STATUS_ALERT_CREATED,
        PROC_STATUS_SUPPRESSED_DUPLICATE,
        PROC_STATUS_SUPPRESSED_COOLDOWN,
        PROC_STATUS_OUTSIDE_SCHEDULE,
        PROC_STATUS_ZONE_INACTIVE,
        PROC_STATUS_LOW_RISK_LOGGED,
        PROC_STATUS_REJECTED,
    }:
        return record

    eval_now = now_utc or datetime.now(timezone.utc)
    if eval_now.tzinfo is None:
        eval_now = eval_now.replace(tzinfo=timezone.utc)

    record.processing_status = PROC_STATUS_PROCESSING
    ev_json = dict(record.evidence_json or {})

    # Resolve real camera metadata if camera_id / cctv_camera_id is linked (never fabricates GPS)
    if record.cctv_camera_id is not None:
        cctv_cam = db.get(CctvCamera, record.cctv_camera_id)
        if cctv_cam is not None:
            if record.latitude is None and record.longitude is None and "raw_latitude" not in ev_json:
                record.latitude = float(cctv_cam.latitude)
                record.longitude = float(cctv_cam.longitude)
                record.geom = make_point_geom(record.latitude, record.longitude, is_postgres_backend(db))
            if not record.forest_range:
                record.forest_range = cctv_cam.forest_range
            if not record.district:
                record.district = cctv_cam.district
    elif record.camera_id is not None:
        cam = db.get(Camera, record.camera_id)
        if cam is not None:
            if record.latitude is None and record.longitude is None and "raw_latitude" not in ev_json:
                record.latitude = float(cam.latitude)
                record.longitude = float(cam.longitude)
                record.geom = make_point_geom(record.latitude, record.longitude, is_postgres_backend(db))
            if not record.forest_range:
                record.forest_range = cam.zone_name

    # Step 1: Pre-zone structural validation (source, category, timestamp, coordinates)
    raw_lat = ev_json.get("raw_latitude", record.latitude)
    raw_lng = ev_json.get("raw_longitude", record.longitude)
    raw_conf = ev_json.get("raw_confidence_score", record.confidence_score)

    # Restore UTC tzinfo when SQLite strips offset on read-back, while preserving naive-rejection
    # if the original caller submitted a naive timestamp.
    effective_event_ts = record.event_timestamp
    if effective_event_ts is not None:
        if ev_json.get("event_timestamp_was_naive"):
            effective_event_ts = effective_event_ts.replace(tzinfo=None)
        elif effective_event_ts.tzinfo is None:
            effective_event_ts = effective_event_ts.replace(tzinfo=timezone.utc)

    base_val = validate_night_watch_event_input(
        source_type=record.source_type,
        event_category=record.event_category,
        event_timestamp=effective_event_ts,
        latitude=raw_lat,
        longitude=raw_lng,
        confidence_score=raw_conf,
        min_confidence_threshold=0.0,  # threshold checked after zone config resolution
        now_utc=eval_now,
    )
    if not base_val.is_valid:
        record.processing_status = PROC_STATUS_REJECTED
        record.rejection_reason = f"[{base_val.rejection_code}] {base_val.rejection_reason}"
        record.processed_at = eval_now
        db.commit()
        db.refresh(record)
        logger.info(
            "NightWatch event=%s rejected code=%s reason=%s",
            record.id,
            base_val.rejection_code,
            base_val.rejection_reason,
        )
        return record

    assert effective_event_ts is not None
    assert record.latitude is not None and record.longitude is not None

    # Step 2: Resolve spatial zone & zone-specific Night Watch configuration
    zone_match = resolve_risk_zone_for_point(
        db,
        latitude=record.latitude,
        longitude=record.longitude,
        explicit_risk_zone_id=record.risk_zone_id,
    )
    if zone_match.zone is not None:
        record.risk_zone_id = zone_match.zone.id
        if not record.forest_range:
            record.forest_range = zone_match.zone.forest_range
        if not record.district:
            record.district = zone_match.zone.district

    zone_cfg = zone_match.config
    if zone_cfg is not None and not zone_cfg.monitoring_enabled:
        record.processing_status = PROC_STATUS_ZONE_INACTIVE
        record.suppression_reason = (
            f"Night Watch monitoring is deactivated for zone '{zone_match.zone.name}'."
            if zone_match.zone
            else "Night Watch monitoring is deactivated for this zone."
        )
        record.processed_at = eval_now
        db.commit()
        db.refresh(record)
        return record

    # Step 3: Evaluate Night Watch schedule using strictly the EVENT OCCURRENCE TIMESTAMP
    schedule_defs = _load_schedule_definitions(db)
    sched_res = evaluate_night_watch_schedule(
        effective_event_ts,
        schedules=schedule_defs,
        forest_range=record.forest_range,
        risk_zone_id=str(record.risk_zone_id) if record.risk_zone_id else None,
        default_start_time=cfg.night_watch_default_start_time,
        default_end_time=cfg.night_watch_default_end_time,
        default_timezone=cfg.night_watch_default_timezone,
    )
    record.schedule_matched = sched_res.is_active
    record.schedule_reason = sched_res.reason[:255]
    if sched_res.matched_schedule_id:
        try:
            record.schedule_id = uuid.UUID(sched_res.matched_schedule_id)
        except ValueError:
            record.schedule_id = None

    if not sched_res.is_active:
        record.processing_status = PROC_STATUS_OUTSIDE_SCHEDULE
        record.suppression_reason = sched_res.reason
        record.processed_at = eval_now
        db.commit()
        db.refresh(record)
        return record

    # Step 4: Zone-specific confidence threshold & event category allowlist validation
    effective_min_conf = (
        float(zone_cfg.min_confidence_threshold)
        if zone_cfg is not None
        else float(cfg.night_watch_default_min_confidence)
    )
    conf_val = validate_night_watch_event_input(
        source_type=record.source_type,
        event_category=record.event_category,
        event_timestamp=effective_event_ts,
        latitude=record.latitude,
        longitude=record.longitude,
        confidence_score=record.confidence_score,
        min_confidence_threshold=effective_min_conf,
        now_utc=eval_now,
    )
    if not conf_val.is_valid:
        record.processing_status = PROC_STATUS_REJECTED
        record.rejection_reason = f"[{conf_val.rejection_code}] {conf_val.rejection_reason}"
        record.processed_at = eval_now
        db.commit()
        db.refresh(record)
        return record

    if (
        zone_cfg is not None
        and zone_cfg.enabled_event_categories_json
        and record.event_category not in set(zone_cfg.enabled_event_categories_json)
    ):
        record.processing_status = PROC_STATUS_REJECTED
        record.rejection_reason = (
            f"[category_disabled_for_zone] Event category '{record.event_category}' is not enabled "
            f"for zone '{zone_match.zone.name if zone_match.zone else record.risk_zone_id}'."
        )
        record.processed_at = eval_now
        db.commit()
        db.refresh(record)
        return record

    # Step 5: Gather real WICPS geospatial, village, historical incident, and recent sighting context
    nearest_village, nearest_village_dist = _find_nearest_village_with_distance(
        db, record.latitude, record.longitude
    )
    if nearest_village is not None:
        record.village_id = nearest_village.id
        if not record.district:
            record.district = nearest_village.district
        if not record.forest_range:
            record.forest_range = nearest_village.forest_range

    hist_ctx = _gather_historical_context(
        db,
        latitude=record.latitude,
        longitude=record.longitude,
        event_timestamp=effective_event_ts,
        risk_zone_id=record.risk_zone_id,
        event_category=record.event_category,
        species=record.species,
        animal_identity_id=record.animal_identity_id,
        current_event_id=record.id,
    )

    # Optional read-only conflict prediction score from existing RiskZone / latest prediction alert
    prediction_score: float | None = None
    if zone_match.zone is not None:
        latest_pred_alert = db.scalars(
            select(Alert)
            .where(
                Alert.source_type == "conflict_prediction",
                Alert.risk_zone_id == zone_match.zone.id,
                Alert.risk_score.is_not(None),
            )
            .order_by(desc(Alert.triggered_at))
            .limit(1)
        ).first()
        if latest_pred_alert is not None and latest_pred_alert.risk_score is not None:
            prediction_score = float(latest_pred_alert.risk_score)

    # Step 6: Explainable heuristic risk assessment
    risk_res = assess_night_watch_risk(
        RiskAssessmentInput(
            event_category=record.event_category,
            species=record.species,
            confidence_score=record.confidence_score,
            source_type=record.source_type,
            is_verified_source=bool(ev_json.get("is_verified_source", False)),
            nearest_village_name=nearest_village.name if nearest_village else None,
            nearest_village_distance_km=nearest_village_dist,
            village_population=nearest_village.population if nearest_village else None,
            solar_fence_breached=bool(
                nearest_village and (nearest_village.fence_status or "").lower() == "breached"
            ),
            zone_name=zone_match.zone.name if zone_match.zone else None,
            zone_risk_level=zone_match.zone.risk_level if zone_match.zone else None,
            zone_risk_score=float(zone_match.zone.risk_score) if zone_match.zone else None,
            zone_is_restricted=bool(zone_cfg.is_restricted) if zone_cfg else bool(zone_match.zone),
            zone_severity_override=zone_cfg.severity_override if zone_cfg else None,
            inside_zone_polygon=zone_match.inside_polygon,
            historical_incidents_count=hist_ctx["historical_incidents_count"],
            severe_incidents_count=hist_ctx["severe_incidents_count"],
            human_injury_incidents_count=hist_ctx["human_injury_incidents_count"],
            livestock_loss_incidents_count=hist_ctx["livestock_loss_incidents_count"],
            recent_sightings_24h=hist_ctx["recent_sightings_24h"],
            repeated_movement_count=hist_ctx["repeated_movement_count"],
            prediction_risk_score=prediction_score,
        )
    )

    record.risk_score = risk_res.risk_score
    record.risk_category = risk_res.risk_category
    record.scoring_version = risk_res.scoring_version
    record.risk_factors_json = risk_res.risk_factors
    record.decision_explanation = risk_res.decision_explanation

    # Step 7: Compute stable event fingerprint
    fingerprint = compute_event_fingerprint(
        event_category=record.event_category,
        species=record.species,
        event_timestamp=effective_event_ts,
        risk_zone_id=str(record.risk_zone_id) if record.risk_zone_id else None,
        latitude=record.latitude,
        longitude=record.longitude,
        camera_id=str(record.cctv_camera_id or record.camera_id)
        if (record.cctv_camera_id or record.camera_id)
        else None,
        animal_identity_id=str(record.animal_identity_id) if record.animal_identity_id else None,
        track_id=ev_json.get("track_id"),
        bucket_minutes=int(cfg.night_watch_dedup_bucket_minutes),
    )
    record.event_fingerprint = fingerprint

    if not risk_res.requires_alert:
        record.processing_status = PROC_STATUS_LOW_RISK_LOGGED
        record.suppression_reason = (
            f"Routine Low-risk event (score {risk_res.risk_score:.1f}/100); logged without emergency alert."
        )
        record.processed_at = eval_now
        db.commit()
        db.refresh(record)
        return record

    # Step 8: Deduplication, Cooldown & Critical-Event Bypass check
    cooldown_minutes = (
        int(zone_cfg.cooldown_minutes)
        if zone_cfg is not None
        else int(cfg.night_watch_default_cooldown_minutes)
    )
    critical_bypass = bool(zone_cfg.critical_bypass_cooldown) if zone_cfg is not None else True

    recent_alerts = _load_recent_night_watch_alerts(
        db,
        risk_zone_id=record.risk_zone_id,
        forest_range=record.forest_range,
        event_timestamp=effective_event_ts,
        lookback_minutes=cooldown_minutes,
    )
    suppression = evaluate_dedup_and_cooldown(
        event_fingerprint=fingerprint,
        event_category=record.event_category,
        species=record.species,
        risk_category=risk_res.risk_category,
        event_timestamp=effective_event_ts,
        animal_identity_id=str(record.animal_identity_id) if record.animal_identity_id else None,
        recent_alerts=recent_alerts,
        cooldown_minutes=cooldown_minutes,
        critical_bypass_cooldown=critical_bypass,
    )

    if not suppression.should_create_alert:
        record.processing_status = suppression.processing_status
        record.suppression_reason = suppression.reason
        if suppression.matched_alert_id:
            try:
                record.alert_id = uuid.UUID(suppression.matched_alert_id)
            except ValueError:
                pass
        record.processed_at = eval_now
        db.commit()
        db.refresh(record)
        return record

    # Step 9: Create alert through the EXISTING WICPS Alert Decision Engine (concurrency-safe)
    schedule_context = {
        "matched_schedule_id": sched_res.matched_schedule_id,
        "matched_schedule_name": sched_res.matched_schedule_name,
        "scope_type": sched_res.scope_type,
        "timezone_name": sched_res.timezone_name,
        "event_local_iso": sched_res.event_local_iso,
        "shift_date": sched_res.shift_date,
        "window_start": sched_res.window_start,
        "window_end": sched_res.window_end,
        "override_applied": sched_res.override_applied,
        "reason": sched_res.reason,
        "critical_bypass_applied": suppression.critical_bypass_applied,
    }
    affected_village_name = (
        nearest_village.name
        if nearest_village
        else (zone_match.zone.name if zone_match.zone else (record.forest_range or "Restricted Zone"))
    )
    district_name = record.district or (
        nearest_village.district
        if nearest_village
        else (zone_match.zone.district if zone_match.zone else "Bandipur Division")
    )

    animal_det_uuid: uuid.UUID | None = None
    if record.source_type == "animal_detection" and record.detection_id:
        try:
            animal_det_uuid = uuid.UUID(record.detection_id)
        except ValueError:
            animal_det_uuid = None

    merged_supporting_evidence = {**ev_json, **(risk_res.supporting_evidence or {})}

    try:
        with db.begin_nested():
            alert, created_new, notification_payload = create_night_watch_alert(
                db,
                night_watch_event_id=record.id,
                event_category=record.event_category,
                species=record.species,
                severity=risk_res.risk_category,
                risk_score=risk_res.risk_score,
                scoring_version=risk_res.scoring_version,
                event_timestamp=effective_event_ts,
                latitude=record.latitude,
                longitude=record.longitude,
                affected_village=affected_village_name,
                village_id=record.village_id,
                district=district_name,
                forest_range=record.forest_range,
                risk_zone_id=record.risk_zone_id,
                zone_name=zone_match.zone.name if zone_match.zone else None,
                animal_identity_id=record.animal_identity_id,
                animal_detection_id=animal_det_uuid,
                evidence_ref=record.evidence_ref,
                event_fingerprint=fingerprint,
                decision_explanation=risk_res.decision_explanation,
                supporting_evidence=merged_supporting_evidence,
                risk_factors=risk_res.risk_factors,
                schedule_context=schedule_context,
                assigned_officer_ids=(
                    list(zone_cfg.assigned_officer_ids_json)
                    if zone_cfg and zone_cfg.assigned_officer_ids_json
                    else None
                ),
                principal=principal,
                settings=cfg,
            )
    except IntegrityError:
        # Concurrent worker created the exact same fingerprinted alert first -> treat as duplicate
        existing_alert = db.scalars(
            select(Alert).where(Alert.external_ref_key == f"nw:{fingerprint}"[:160])
        ).first()
        record.processing_status = PROC_STATUS_SUPPRESSED_DUPLICATE
        record.suppression_reason = "Concurrent duplicate resolved via unique alert fingerprint."
        if existing_alert is not None:
            record.alert_id = existing_alert.id
        record.processed_at = eval_now
        db.commit()
        db.refresh(record)
        return record

    record.alert_id = alert.id
    record.processed_at = eval_now
    if created_new:
        record.processing_status = PROC_STATUS_ALERT_CREATED
        record.notification_ready = True
        record.notification_payload_json = notification_payload
        if suppression.critical_bypass_applied:
            record.suppression_reason = suppression.reason
    else:
        record.processing_status = PROC_STATUS_SUPPRESSED_DUPLICATE
        record.suppression_reason = f"Idempotent match against existing alert {alert.id}."
        record.notification_ready = False

    db.commit()
    db.refresh(record)

    # Night Watch Part 2: Trigger non-blocking initial smart notification & escalation record
    # ONLY when auto-dispatch is enabled and a new alert was created (never blocks if WhatsApp is off)
    if created_new and getattr(cfg, "night_watch_auto_dispatch_enabled", False):
        try:
            from app.services.night_watch_escalation_service import (
                trigger_initial_night_watch_dispatch,
            )

            trigger_initial_night_watch_dispatch(
                db,
                alert=alert,
                principal=principal,
                settings=cfg,
            )
        except Exception as exc:
            logger.warning(
                "Night Watch Part 2 initial dispatch failed safely for alert %s: %s",
                alert.id,
                exc,
            )

    return record


# ---------------------------------------------------------------------------
# Schedule CRUD + Audit History
# ---------------------------------------------------------------------------


def _serialize_schedule_snapshot(sched: NightWatchSchedule) -> dict[str, Any]:
    return {
        "name": sched.name,
        "scope_type": sched.scope_type,
        "forest_range": sched.forest_range,
        "risk_zone_id": str(sched.risk_zone_id) if sched.risk_zone_id else None,
        "start_time": sched.start_time,
        "end_time": sched.end_time,
        "timezone_name": sched.timezone_name,
        "day_type": sched.day_type,
        "days_of_week_json": sched.days_of_week_json,
        "enabled": sched.enabled,
        "priority": sched.priority,
        "overrides_json": sched.overrides_json,
        "notes": sched.notes,
    }


def create_night_watch_schedule(
    db: Session,
    *,
    name: str,
    scope_type: str,
    forest_range: str | None,
    risk_zone_id: uuid.UUID | None,
    start_time: str,
    end_time: str,
    timezone_name: str,
    day_type: str,
    days_of_week: list[int] | None,
    enabled: bool,
    priority: int,
    overrides: list[dict[str, Any]],
    notes: str | None,
    principal: AuthenticatedPrincipal,
) -> NightWatchSchedule:
    parse_hhmm_time(start_time)
    parse_hhmm_time(end_time)
    validate_timezone_name(timezone_name)

    resolved_range = forest_range.strip() if forest_range and forest_range.strip() else None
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
        resolved_range = rz.forest_range
    elif scope_type == "forest_range":
        if not resolved_range:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="forest_range is required when scope_type='forest_range'.",
            )
        risk_zone_id = None
    else:
        resolved_range = None
        risk_zone_id = None

    assert_night_watch_range_access(db, principal, resolved_range, action="schedule creation")

    if day_type == "custom" and not days_of_week:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="days_of_week must be provided when day_type='custom'.",
        )

    sched = NightWatchSchedule(
        name=name.strip(),
        scope_type=scope_type,
        forest_range=resolved_range,
        risk_zone_id=risk_zone_id,
        start_time=start_time.strip(),
        end_time=end_time.strip(),
        timezone_name=timezone_name.strip(),
        day_type=day_type,
        days_of_week_json=days_of_week,
        enabled=bool(enabled),
        priority=int(priority),
        overrides_json=overrides,
        notes=notes,
        created_by=principal.audit_label,
        updated_by=principal.audit_label,
    )
    db.add(sched)
    db.flush()

    db.add(
        NightWatchScheduleAuditLog(
            schedule_id=sched.id,
            action="created",
            actor_name=principal.audit_label,
            actor_role=principal.primary_role,
            acted_by_user_id=principal.user_id,
            before_json=None,
            after_json=_serialize_schedule_snapshot(sched),
            note=f"Created Night Watch schedule '{sched.name}' ({sched.scope_type}).",
        )
    )
    db.commit()
    db.refresh(sched)
    return sched


def update_night_watch_schedule(
    db: Session,
    *,
    schedule_id: uuid.UUID,
    updates: dict[str, Any],
    audit_note: str | None,
    principal: AuthenticatedPrincipal,
) -> NightWatchSchedule:
    sched = db.get(NightWatchSchedule, schedule_id)
    if sched is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Night Watch schedule not found.",
        )

    assert_night_watch_range_access(db, principal, sched.forest_range, action="schedule update")
    before_snap = _serialize_schedule_snapshot(sched)

    if "start_time" in updates and updates["start_time"] is not None:
        parse_hhmm_time(updates["start_time"])
        sched.start_time = updates["start_time"].strip()
    if "end_time" in updates and updates["end_time"] is not None:
        parse_hhmm_time(updates["end_time"])
        sched.end_time = updates["end_time"].strip()
    if "timezone_name" in updates and updates["timezone_name"] is not None:
        validate_timezone_name(updates["timezone_name"])
        sched.timezone_name = updates["timezone_name"].strip()
    if "name" in updates and updates["name"] is not None:
        sched.name = updates["name"].strip()
    if "day_type" in updates and updates["day_type"] is not None:
        sched.day_type = updates["day_type"]
    if "days_of_week" in updates:
        sched.days_of_week_json = updates["days_of_week"]
    if "enabled" in updates and updates["enabled"] is not None:
        sched.enabled = bool(updates["enabled"])
    if "priority" in updates and updates["priority"] is not None:
        sched.priority = int(updates["priority"])
    if "overrides" in updates and updates["overrides"] is not None:
        sched.overrides_json = updates["overrides"]
    if "notes" in updates:
        sched.notes = updates["notes"]

    if sched.day_type == "custom" and not sched.days_of_week_json:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="days_of_week must be provided when day_type='custom'.",
        )

    sched.updated_by = principal.audit_label
    after_snap = _serialize_schedule_snapshot(sched)
    action = "toggled" if (before_snap["enabled"] != after_snap["enabled"] and len(updates) == 1) else (
        "override_updated" if ("overrides" in updates and len(updates) == 1) else "updated"
    )

    db.add(
        NightWatchScheduleAuditLog(
            schedule_id=sched.id,
            action=action,
            actor_name=principal.audit_label,
            actor_role=principal.primary_role,
            acted_by_user_id=principal.user_id,
            before_json=before_snap,
            after_json=after_snap,
            note=audit_note or f"Updated Night Watch schedule '{sched.name}'.",
        )
    )
    db.commit()
    db.refresh(sched)
    return sched


# ---------------------------------------------------------------------------
# Restricted Zone Configuration Management (Over Existing RiskZones)
# ---------------------------------------------------------------------------


def list_night_watch_zones(
    db: Session,
    *,
    principal: AuthenticatedPrincipal,
    forest_range: str | None = None,
    district: str | None = None,
    monitoring_enabled: bool | None = None,
    settings: Settings | None = None,
) -> list[dict[str, Any]]:
    cfg = settings or get_settings()
    allowed_ranges = resolve_principal_allowed_ranges(db, principal)
    stmt = select(RiskZone).order_by(desc(RiskZone.risk_score), RiskZone.name.asc())
    if district and district != "All":
        stmt = stmt.where(RiskZone.district.ilike(f"%{district.strip()}%"))
    if forest_range and forest_range != "All":
        assert_night_watch_range_access(db, principal, forest_range, action="zone listing")
        stmt = stmt.where(func.lower(RiskZone.forest_range) == forest_range.strip().lower())
    elif allowed_ranges is not None:
        stmt = stmt.where(func.lower(RiskZone.forest_range).in_(list(allowed_ranges)))

    zones = list(db.scalars(stmt).all())
    configs = {c.risk_zone_id: c for c in db.scalars(select(NightWatchZoneConfig)).all()}
    sched_defs = _load_schedule_definitions(db)
    now_utc = datetime.now(timezone.utc)

    items: list[dict[str, Any]] = []
    for rz in zones:
        zcfg = configs.get(rz.id)
        is_enabled = bool(zcfg.monitoring_enabled) if zcfg is not None else True
        if monitoring_enabled is not None and is_enabled != monitoring_enabled:
            continue
        sched_eval = evaluate_night_watch_schedule(
            now_utc,
            schedules=sched_defs,
            forest_range=rz.forest_range,
            risk_zone_id=str(rz.id),
            default_start_time=cfg.night_watch_default_start_time,
            default_end_time=cfg.night_watch_default_end_time,
            default_timezone=cfg.night_watch_default_timezone,
        )
        items.append(
            {
                "risk_zone_id": rz.id,
                "name": rz.name,
                "district": rz.district,
                "forest_range": rz.forest_range,
                "village_id": rz.village_id,
                "risk_level": rz.risk_level,
                "risk_score": rz.risk_score,
                "dominant_species": rz.dominant_species,
                "center_lat": rz.center_lat,
                "center_lng": rz.center_lng,
                "monitoring_enabled": is_enabled,
                "is_restricted": bool(zcfg.is_restricted) if zcfg is not None else True,
                "severity_override": zcfg.severity_override if zcfg is not None else None,
                "min_confidence_threshold": (
                    float(zcfg.min_confidence_threshold)
                    if zcfg is not None
                    else float(cfg.night_watch_default_min_confidence)
                ),
                "cooldown_minutes": (
                    int(zcfg.cooldown_minutes)
                    if zcfg is not None
                    else int(cfg.night_watch_default_cooldown_minutes)
                ),
                "critical_bypass_cooldown": (
                    bool(zcfg.critical_bypass_cooldown) if zcfg is not None else True
                ),
                "proximity_buffer_km": float(zcfg.proximity_buffer_km) if zcfg is not None else 1.0,
                "assigned_officer_ids": list(zcfg.assigned_officer_ids_json) if zcfg is not None else [],
                "enabled_event_categories": zcfg.enabled_event_categories_json if zcfg is not None else None,
                "notes": zcfg.notes if zcfg is not None else None,
                "active_schedule_name": sched_eval.matched_schedule_name,
                "active_schedule_window": f"{sched_eval.window_start}-{sched_eval.window_end} ({sched_eval.timezone_name})",
                "updated_by": zcfg.updated_by if zcfg is not None else None,
                "updated_at": zcfg.updated_at if zcfg is not None else rz.updated_at,
            }
        )
    return items


def upsert_night_watch_zone_config(
    db: Session,
    *,
    zone_id: uuid.UUID,
    updates: dict[str, Any],
    principal: AuthenticatedPrincipal,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    rz = db.get(RiskZone, zone_id)
    if rz is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Risk zone not found.",
        )

    assert_night_watch_range_access(db, principal, rz.forest_range, action="zone configuration update")

    zcfg = db.scalars(
        select(NightWatchZoneConfig).where(NightWatchZoneConfig.risk_zone_id == zone_id)
    ).first()
    if zcfg is None:
        zcfg = NightWatchZoneConfig(
            risk_zone_id=zone_id,
            min_confidence_threshold=float(cfg.night_watch_default_min_confidence),
            cooldown_minutes=int(cfg.night_watch_default_cooldown_minutes),
            assigned_officer_ids_json=[],
        )
        db.add(zcfg)

    if updates.get("monitoring_enabled") is not None:
        zcfg.monitoring_enabled = bool(updates["monitoring_enabled"])
    if updates.get("is_restricted") is not None:
        zcfg.is_restricted = bool(updates["is_restricted"])
    if updates.get("clear_severity_override"):
        zcfg.severity_override = None
    elif updates.get("severity_override") is not None:
        zcfg.severity_override = updates["severity_override"]
    if updates.get("min_confidence_threshold") is not None:
        zcfg.min_confidence_threshold = float(updates["min_confidence_threshold"])
    if updates.get("cooldown_minutes") is not None:
        zcfg.cooldown_minutes = int(updates["cooldown_minutes"])
    if updates.get("critical_bypass_cooldown") is not None:
        zcfg.critical_bypass_cooldown = bool(updates["critical_bypass_cooldown"])
    if updates.get("proximity_buffer_km") is not None:
        zcfg.proximity_buffer_km = float(updates["proximity_buffer_km"])
    if updates.get("assigned_officer_ids") is not None:
        # Validate referenced officers exist
        raw_ids = [uuid.UUID(str(oid)) for oid in updates["assigned_officer_ids"]]
        if raw_ids:
            existing_ids = set(
                db.scalars(select(ForestOfficer.id).where(ForestOfficer.id.in_(raw_ids))).all()
            )
            missing = [str(oid) for oid in raw_ids if oid not in existing_ids]
            if missing:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Unknown assigned_officer_ids: {', '.join(missing)}",
                )
        zcfg.assigned_officer_ids_json = [str(oid) for oid in raw_ids]
    if updates.get("enabled_event_categories") is not None:
        cats = [str(c).strip().upper() for c in updates["enabled_event_categories"] if str(c).strip()]
        invalid = [c for c in cats if c not in ALL_EVENT_CATEGORIES]
        if invalid:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unsupported event categories: {', '.join(invalid)}",
            )
        zcfg.enabled_event_categories_json = cats or None
    if "notes" in updates and updates["notes"] is not None:
        zcfg.notes = updates["notes"]

    zcfg.updated_by = principal.audit_label
    db.commit()
    db.refresh(zcfg)

    items = list_night_watch_zones(db, principal=principal, forest_range=rz.forest_range, settings=cfg)
    for item in items:
        if item["risk_zone_id"] == zone_id:
            return item
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Updated zone not found.")


# ---------------------------------------------------------------------------
# Status & Dashboard Aggregations
# ---------------------------------------------------------------------------


def build_night_watch_status(
    db: Session,
    *,
    forest_range: str | None = None,
    risk_zone_id: uuid.UUID | None = None,
    executor_mode: str = "thread_pool",
    celery_configured: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    now_utc = datetime.now(timezone.utc)
    sched_defs = _load_schedule_definitions(db)
    eval_res = evaluate_night_watch_schedule(
        now_utc,
        schedules=sched_defs,
        forest_range=forest_range,
        risk_zone_id=str(risk_zone_id) if risk_zone_id else None,
        default_start_time=cfg.night_watch_default_start_time,
        default_end_time=cfg.night_watch_default_end_time,
        default_timezone=cfg.night_watch_default_timezone,
    )
    monitored_zones = int(db.scalar(select(func.count(RiskZone.id))) or 0)
    disabled_zones = int(
        db.scalar(
            select(func.count(NightWatchZoneConfig.id)).where(
                NightWatchZoneConfig.monitoring_enabled.is_(False)
            )
        )
        or 0
    )
    from app.services.whatsapp_cloud_service import get_whatsapp_provider_status

    wa_status = get_whatsapp_provider_status(cfg)
    return {
        "module": "WICPS Night Watch & Smart Emergency Alert System (Part 1 & Part 2)",
        "enabled": bool(cfg.night_watch_enabled),
        "currently_active": bool(cfg.night_watch_enabled and eval_res.is_active),
        "evaluated_at_utc": now_utc,
        "default_window": f"{cfg.night_watch_default_start_time}-{cfg.night_watch_default_end_time}",
        "default_timezone": cfg.night_watch_default_timezone,
        "active_schedule_name": eval_res.matched_schedule_name,
        "active_schedule_reason": eval_res.reason,
        "configured_schedules_count": len(sched_defs),
        "monitored_zones_count": max(0, monitored_zones - disabled_zones),
        "background_executor_mode": executor_mode,
        "celery_broker_configured": celery_configured,
        "whatsapp_delivery_phase": f"Part 2 Active — {wa_status['status']} ({wa_status['provider_name']})",
        "whatsapp_provider_status": wa_status,
        "detection_capabilities": get_detection_capability_matrix(),
    }


def build_night_watch_dashboard(
    db: Session,
    *,
    principal: AuthenticatedPrincipal,
    window_hours: int = 24,
    forest_range: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    now_utc = datetime.now(timezone.utc)
    since = now_utc - timedelta(hours=max(1, min(168, int(window_hours))))
    allowed_ranges = resolve_principal_allowed_ranges(db, principal)

    if forest_range and forest_range != "All":
        assert_night_watch_range_access(db, principal, forest_range, action="dashboard view")

    ev_stmt = select(NightWatchEventRecord).where(NightWatchEventRecord.created_at >= since)
    alert_stmt = select(func.count(Alert.id)).where(
        Alert.source_type == "night_watch",
        Alert.lifecycle_status.notin_(list(TERMINAL_ALERT_STATES)),
    )
    zone_stmt = select(func.count(RiskZone.id))

    if forest_range and forest_range != "All":
        fr_l = forest_range.strip().lower()
        ev_stmt = ev_stmt.where(func.lower(NightWatchEventRecord.forest_range) == fr_l)
        alert_stmt = alert_stmt.where(func.lower(Alert.forest_range) == fr_l)
        zone_stmt = zone_stmt.where(func.lower(RiskZone.forest_range) == fr_l)
    elif allowed_ranges is not None:
        ev_stmt = ev_stmt.where(func.lower(NightWatchEventRecord.forest_range).in_(list(allowed_ranges)))
        alert_stmt = alert_stmt.where(func.lower(Alert.forest_range).in_(list(allowed_ranges)))
        zone_stmt = zone_stmt.where(func.lower(RiskZone.forest_range).in_(list(allowed_ranges)))

    events = list(db.scalars(ev_stmt.order_by(desc(NightWatchEventRecord.created_at))).all())

    by_risk: dict[str, int] = {"Critical": 0, "High": 0, "Medium": 0, "Low": 0}
    by_cat: dict[str, int] = {}
    counts = {
        PROC_STATUS_ALERT_CREATED: 0,
        PROC_STATUS_SUPPRESSED_DUPLICATE: 0,
        PROC_STATUS_SUPPRESSED_COOLDOWN: 0,
        PROC_STATUS_OUTSIDE_SCHEDULE: 0,
        PROC_STATUS_REJECTED: 0,
        PROC_STATUS_FAILED: 0,
    }
    notification_ready_count = 0
    for ev in events:
        st = ev.processing_status
        if st in counts:
            counts[st] += 1
        elif st == "dead_letter":
            counts[PROC_STATUS_FAILED] += 1
        if ev.notification_ready:
            notification_ready_count += 1
        if ev.risk_category and ev.risk_category in by_risk:
            by_risk[ev.risk_category] += 1
        by_cat[ev.event_category] = by_cat.get(ev.event_category, 0) + 1

    sched_defs = _load_schedule_definitions(db)
    sched_eval = evaluate_night_watch_schedule(
        now_utc,
        schedules=sched_defs,
        forest_range=forest_range if forest_range and forest_range != "All" else None,
        default_start_time=cfg.night_watch_default_start_time,
        default_end_time=cfg.night_watch_default_end_time,
        default_timezone=cfg.night_watch_default_timezone,
    )

    from app.models import AlertDeliveryAttempt, NightWatchEscalationEvent
    from app.services.whatsapp_cloud_service import get_whatsapp_provider_status

    unack_stmt = select(func.count(Alert.id)).where(
        Alert.source_type == "night_watch",
        Alert.acknowledged.is_(False),
        Alert.lifecycle_status.notin_(list(TERMINAL_ALERT_STATES)),
    )
    if forest_range and forest_range != "All":
        unack_stmt = unack_stmt.where(func.lower(Alert.forest_range) == forest_range.strip().lower())
    elif allowed_ranges is not None:
        unack_stmt = unack_stmt.where(func.lower(Alert.forest_range).in_(list(allowed_ranges)))

    nw_alert_ids_stmt = select(Alert.id).where(Alert.source_type == "night_watch")
    if forest_range and forest_range != "All":
        nw_alert_ids_stmt = nw_alert_ids_stmt.where(
            func.lower(Alert.forest_range) == forest_range.strip().lower()
        )
    elif allowed_ranges is not None:
        nw_alert_ids_stmt = nw_alert_ids_stmt.where(
            func.lower(Alert.forest_range).in_(list(allowed_ranges))
        )

    escalated_alerts_count = int(
        db.scalar(
            select(func.count(func.distinct(NightWatchEscalationEvent.alert_id))).where(
                NightWatchEscalationEvent.alert_id.in_(nw_alert_ids_stmt),
                NightWatchEscalationEvent.event_type.in_(["auto_escalated", "manual_escalated"]),
                NightWatchEscalationEvent.created_at >= since,
            )
        )
        or 0
    )
    failed_deliveries_count = int(
        db.scalar(
            select(func.count(AlertDeliveryAttempt.id)).where(
                AlertDeliveryAttempt.alert_id.in_(nw_alert_ids_stmt),
                AlertDeliveryAttempt.status.in_(["FAILED", "failed", "RETRYING"]),
                AlertDeliveryAttempt.attempted_at >= since,
            )
        )
        or 0
    )
    sent_whatsapp_count = int(
        db.scalar(
            select(func.count(AlertDeliveryAttempt.id)).where(
                AlertDeliveryAttempt.alert_id.in_(nw_alert_ids_stmt),
                AlertDeliveryAttempt.channel == "whatsapp",
                AlertDeliveryAttempt.status.in_(["SENT", "DELIVERED", "READ", "sent", "delivered"]),
                AlertDeliveryAttempt.attempted_at >= since,
            )
        )
        or 0
    )

    return {
        "generated_at_utc": now_utc,
        "window_hours": window_hours,
        "currently_active": bool(cfg.night_watch_enabled and sched_eval.is_active),
        "active_schedule_summary": f"{sched_eval.matched_schedule_name}: {sched_eval.reason}",
        "total_events": len(events),
        "alerts_created_count": counts[PROC_STATUS_ALERT_CREATED],
        "suppressed_duplicate_count": counts[PROC_STATUS_SUPPRESSED_DUPLICATE],
        "suppressed_cooldown_count": counts[PROC_STATUS_SUPPRESSED_COOLDOWN],
        "outside_schedule_count": counts[PROC_STATUS_OUTSIDE_SCHEDULE],
        "rejected_events_count": counts[PROC_STATUS_REJECTED],
        "failed_events_count": counts[PROC_STATUS_FAILED],
        "notification_ready_count": notification_ready_count,
        "events_by_risk_category": by_risk,
        "events_by_category": by_cat,
        "active_night_watch_alerts_count": int(db.scalar(alert_stmt) or 0),
        "unacknowledged_alerts_count": int(db.scalar(unack_stmt) or 0),
        "escalated_alerts_count": escalated_alerts_count,
        "failed_deliveries_count": failed_deliveries_count,
        "sent_whatsapp_count": sent_whatsapp_count,
        "whatsapp_provider_status": get_whatsapp_provider_status(cfg),
        "monitored_zones_count": int(db.scalar(zone_stmt) or 0),
        "recent_events": events[:20],
    }
