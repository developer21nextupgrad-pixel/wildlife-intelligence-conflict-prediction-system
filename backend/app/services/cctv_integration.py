"""WICPS Integration for Phase 2 Real-Time Live CCTV Detections:
- Persists deduplicated CctvDetectionEvent records + annotated JPEG snapshots in ObjectStorageBackend.
- Creates automated Sighting records with real camera coordinates (verified_by_forest_guard=False)
  so detections appear immediately on GIS Risk Map, Animal Sightings, and Conflict Prediction.
- Evaluates configurable AlertRules for high-risk species and repeated village activity.
- NEVER automatically creates verified Conflict Incidents.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import is_postgres_backend
from app.models import Alert, AlertRule, CctvCamera, CctvDetectionEvent, Sighting, Village
from app.services.reid_service import canonical_species_display
from app.services.spatial import haversine_km, make_point_geom
from app.services.storage import ObjectStorageBackend
from app.services.wildlife_intelligence import (
    ResolvedLocationContext,
    _count_repeat_sightings,
    _rule_matches_detection,
    dispatch_iot_boundary_event,
    route_alert_to_officers,
)

logger = logging.getLogger("wicps.cctv.integration")


def _resolve_cctv_location_context(db: Session, camera: CctvCamera) -> ResolvedLocationContext:
    village: Village | None = db.get(Village, camera.village_id) if camera.village_id else None
    if village is None:
        villages = list(db.execute(select(Village)).scalars().all())
        best_v: Village | None = None
        best_dist = 25.0
        for v in villages:
            dist = haversine_km(camera.latitude, camera.longitude, v.latitude, v.longitude)
            if dist <= best_dist:
                best_dist = dist
                best_v = v
        village = best_v

    return ResolvedLocationContext(
        has_real_location=True,
        camera=None,
        village=village,
        latitude=float(camera.latitude),
        longitude=float(camera.longitude),
        location_name=camera.location_name,
        district=village.district if village else (camera.district or "Bandipur Division"),
        forest_range=camera.forest_range or (village.forest_range if village else "Bandipur Buffer"),
    )


def record_cctv_detection_event(
    db: Session,
    *,
    camera: CctvCamera,
    storage: ObjectStorageBackend,
    settings: Settings,
    track_id: int,
    category: str,
    species_label: str,
    common_name: str | None,
    scientific_name: str | None,
    detector_confidence: float,
    species_confidence: float,
    needs_review: bool,
    bbox: dict[str, Any],
    annotated_jpeg: bytes | None,
    detected_at: datetime | None = None,
    dedup_key: str = "",
) -> CctvDetectionEvent:
    """Persists a deduplicated CCTV detection event, links an automated Sighting, and evaluates AlertRules."""
    now = detected_at or datetime.now(timezone.utc)
    event_id = uuid.uuid4()
    species_clean = canonical_species_display(common_name or species_label) or species_label

    snapshot_key: str | None = None
    if annotated_jpeg:
        date_prefix = now.astimezone(timezone.utc).strftime("%Y-%m-%d")
        snapshot_key = storage.put_bytes(
            f"cctv-snapshots/{camera.camera_code}/{date_prefix}/{event_id}.jpg",
            annotated_jpeg,
            content_type="image/jpeg",
        )

    ctx = _resolve_cctv_location_context(db, camera)

    event = CctvDetectionEvent(
        id=event_id,
        cctv_camera_id=camera.id,
        track_id=int(track_id),
        category=(category or "animal")[:24],
        species_label=species_clean[:160],
        common_name=(common_name or species_clean)[:160] if (common_name or species_clean) else None,
        scientific_name=scientific_name[:160] if scientific_name else None,
        detector_confidence=round(float(detector_confidence), 4),
        species_confidence=round(float(species_confidence), 4),
        needs_review=bool(needs_review),
        bbox=bbox or {},
        detected_at=now,
        latitude=float(camera.latitude),
        longitude=float(camera.longitude),
        location_name=camera.location_name[:200],
        forest_range=camera.forest_range[:120],
        village_id=ctx.village.id if ctx.village else camera.village_id,
        snapshot_object_key=snapshot_key,
        generated_sighting_id=None,
        generated_alert_ids=[],
        alert_triggered=False,
        dedup_key=(dedup_key or f"{camera.id}:{track_id}:{int(now.timestamp())}")[:160],
    )
    db.add(event)
    db.flush()

    api_prefix = settings.api_v1_prefix.rstrip("/")
    snapshot_url = f"{api_prefix}/cctv/events/{event.id}/snapshot" if snapshot_key else None

    # 1. Link automated Wildlife Sighting (NEVER creates a verified Conflict Incident automatically)
    sighting: Sighting | None = None
    if category == "animal" and not needs_review:
        ext_ref = f"cctv:{event.id}"
        sighting = Sighting(
            sighting_code=f"SIGHT-CCTV-{event.id.hex[:8].upper()}",
            species=species_clean[:64],
            timestamp=now,
            latitude=float(camera.latitude),
            longitude=float(camera.longitude),
            geom=make_point_geom(float(camera.latitude), float(camera.longitude), is_postgres_backend(db)),
            location_name=camera.location_name[:200],
            district=ctx.district[:120],
            forest_range=ctx.forest_range[:120],
            herd_size=1,
            movement_direction="Stationary",
            bearing_degrees=0,
            behavior="Observed on Live CCTV",
            juveniles_present=False,
            observation_details=(
                f"Automated Live CCTV detection from {camera.name} ({camera.camera_code}), "
                f"Track #{track_id} (species confidence {species_confidence * 100:.1f}%, "
                f"detector confidence {detector_confidence * 100:.1f}%)."
            ),
            observer_name=f"CCTV {camera.camera_code} ({camera.name})"[:160],
            observer_role="Automated Live CCTV Pipeline",
            verified_by_forest_guard=False,
            photo_url=snapshot_url,
            is_demo=False,
            village_id=ctx.village.id if ctx.village else camera.village_id,
            external_ref_key=ext_ref,
        )
        db.add(sighting)
        db.flush()
        event.generated_sighting_id = sighting.id

    # 2. Evaluate configurable AlertRules (for high-risk species / repeated village activity only)
    created_alert_ids: list[str] = []
    if category == "animal" and not needs_review:
        rules = list(
            db.execute(
                select(AlertRule)
                .where(AlertRule.enabled.is_(True))
                .order_by(AlertRule.created_at.asc())
            )
            .scalars()
            .all()
        )
        affected_village = (
            ctx.village.name if ctx.village else (camera.location_name or "Reserve Perimeter")
        )
        for rule in rules:
            if not _rule_matches_detection(
                rule,
                species_clean=species_clean,
                confidence=float(species_confidence),
                ctx=ctx,
            ):
                continue

            repeat_count = _count_repeat_sightings(
                db,
                species_clean=species_clean,
                animal_identity_id=None,
                village_id=ctx.village.id if ctx.village else None,
                observed_at=now,
                window_minutes=rule.time_window_minutes,
            )
            if sighting is None and repeat_count == 0:
                repeat_count = 1
            if repeat_count < rule.min_repeat_count:
                continue

            ext_key = f"cctv:{event.id}:rule:{rule.id}"
            existing = db.execute(
                select(Alert).where(Alert.external_ref_key == ext_key)
            ).scalar_one_or_none()
            if existing is not None:
                created_alert_ids.append(str(existing.id))
                continue

            reason_text = (
                f"Live CCTV Rule '{rule.name}' triggered on {camera.name} ({camera.camera_code}): "
                f"{species_clean} (Track #{track_id}) near {affected_village} at "
                f"{species_confidence * 100:.1f}% confidence "
                f"(repeat count={repeat_count} in {rule.time_window_minutes}m >= {rule.min_repeat_count})."
            )
            alert = Alert(
                title=f"{rule.risk_level.upper()}: Live CCTV {species_clean} near {affected_village}"[:240],
                message=reason_text,
                severity=rule.risk_level,
                species=species_clean[:64],
                affected_village=affected_village[:160],
                village_id=ctx.village.id if ctx.village else None,
                district=ctx.district[:120],
                latitude=float(camera.latitude),
                longitude=float(camera.longitude),
                geom=make_point_geom(
                    float(camera.latitude), float(camera.longitude), is_postgres_backend(db)
                ),
                alert_time=now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                triggered_at=now,
                acknowledged=False,
                assigned_officer=None,
                response_status="Pending Dispatch",
                is_demo=False,
                sighting_id=sighting.id if sighting else None,
                alert_rule_id=rule.id,
                image_url=snapshot_url,
                risk_reason=reason_text,
                external_ref_key=ext_key,
            )
            db.add(alert)
            db.flush()

            if rule.auto_notify_officer:
                route_alert_to_officers(
                    db,
                    alert=alert,
                    forest_range=ctx.forest_range,
                    settings=settings,
                )

            if rule.auto_dispatch_iot_boundary:
                dispatch_iot_boundary_event(
                    db,
                    alert=alert,
                    camera=None,
                    device_code=camera.camera_code,
                    animal_identity_id=None,
                    animal_code=f"TRACK-{track_id}",
                    species=species_clean,
                    confidence=float(species_confidence),
                    risk_level=rule.risk_level,
                    is_dev_test=False,
                    event_type="cctv_boundary_alert_dispatch",
                )

            created_alert_ids.append(str(alert.id))

    event.generated_alert_ids = created_alert_ids
    event.alert_triggered = len(created_alert_ids) > 0

    # 3. Update camera operational telemetry counters
    camera.last_detection_at = now
    camera.last_detected_species = species_clean[:120]
    camera.total_detections_count = int(camera.total_detections_count or 0) + 1
    if snapshot_key:
        camera.latest_preview_object_key = snapshot_key

    db.flush()
    return event
