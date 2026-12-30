"""WICPS Integration for Phase 2 Real-Time Live CCTV Detections:
- Persists deduplicated CctvDetectionEvent records + annotated JPEG snapshots in ObjectStorageBackend.
- Resolves permanent Animal Identity through the shared WICPS Re-ID engine (MegaDescriptor + pgvector)
  with per-track identity caching so consecutive frames/cooldowns never create duplicate profiles.
- Creates automated Sighting records with real camera coordinates (verified_by_forest_guard=False)
  linked to the resolved AnimalIdentity so detections appear on GIS Risk Map, Sightings, and Animal Profiles.
- Evaluates configurable AlertRules for high-risk species and repeated village activity.
- NEVER automatically creates verified Conflict Incidents.
"""

from __future__ import annotations

from datetime import datetime, timezone
import io
import logging
from typing import Any
import uuid

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.database import is_postgres_backend
from app.models import (
    Alert,
    AlertRule,
    AnimalIdentity,
    CctvCamera,
    CctvDetectionEvent,
    Sighting,
    Village,
)
from app.services.megadescriptor import MegaDescriptorExtractor, get_megadescriptor_extractor
from app.services.reid_service import canonical_species_display, normalize_species_family, resolve_animal_identity
from app.services.spatial import haversine_km, make_point_geom
from app.services.storage import ObjectStorageBackend, ObjectStorageError
from app.services.taxonomy_service import resolve_taxonomy
from app.services.wildlife_intelligence import (
    ResolvedLocationContext,
    _count_repeat_sightings,
    _rule_matches_detection,
    dispatch_iot_boundary_event,
    route_alert_to_officers,
)

logger = logging.getLogger("wicps.cctv.integration")


def build_cctv_crop_object_key(
    camera_code: str, date_prefix: str, event_id: uuid.UUID
) -> str:
    """Deterministic object-storage key for an individual CCTV animal crop."""
    return f"animal-crops/{date_prefix}/cctv_{camera_code}_{event_id}.jpg"


def _persist_animal_crop_jpeg(
    storage: ObjectStorageBackend,
    key: str,
    crop_image: Image.Image,
    jpeg_quality: int = 82,
) -> str | None:
    """Encode and store an individual animal crop JPEG via ObjectStorageBackend."""
    try:
        width, height = crop_image.size
        if width < 1 or height < 1:
            return None
        quality = max(50, min(95, int(jpeg_quality or 82)))
        buf = io.BytesIO()
        crop_image.convert("RGB").save(buf, format="JPEG", quality=quality)
        return storage.put_bytes(key, buf.getvalue(), content_type="image/jpeg")
    except (ObjectStorageError, ValueError, OSError) as exc:
        logger.warning("Failed to persist CCTV animal crop key=%s: %s", key, exc)
        return None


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


def _resolve_active_identity(
    db: Session, identity_id: uuid.UUID | None
) -> AnimalIdentity | None:
    """Resolves an identity ID, following merged_into_identity_id pointers if merged."""
    if not identity_id:
        return None
    visited: set[uuid.UUID] = set()
    curr = db.get(AnimalIdentity, identity_id)
    while curr is not None and curr.status == "merged" and curr.merged_into_identity_id:
        if curr.id in visited:
            break
        visited.add(curr.id)
        curr = db.get(AnimalIdentity, curr.merged_into_identity_id)
    return curr if (curr is not None and curr.status != "merged") else None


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
    animal_crop: Image.Image | None = None,
    reid_extractor: MegaDescriptorExtractor | None = None,
    cached_track_identity: dict[str, Any] | None = None,
    classification_confidence: float | None = None,
    taxonomic_rank: str | None = None,
    classification_status: str | None = None,
    taxonomy_id: str | None = None,
    taxonomic_hierarchy: dict[str, Any] | None = None,
    original_prediction: str | None = None,
    uncertainty_reason: str | None = None,
) -> CctvDetectionEvent:
    """Persists a deduplicated CCTV detection event, resolves permanent Animal Identity via the shared
    Re-ID engine, links an automated Sighting, and evaluates AlertRules.
    """
    now = detected_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    event_id = uuid.uuid4()
    species_clean = canonical_species_display(common_name or species_label) or species_label
    parsed_tax = resolve_taxonomy(scientific_name or common_name or species_label)
    eff_rank = taxonomic_rank or parsed_tax.taxonomic_rank
    eff_status = classification_status or (
        "needs_review" if needs_review else ("subspecies_confirmed" if eff_rank == "subspecies" else "species_confirmed")
    )
    eff_cls_conf = (
        round(float(classification_confidence), 4)
        if classification_confidence is not None
        else None
    )
    eff_taxonomy_id = taxonomy_id or parsed_tax.taxonomy_id
    eff_hierarchy = taxonomic_hierarchy or parsed_tax.to_hierarchy_dict()
    date_prefix = now.astimezone(timezone.utc).strftime("%Y-%m-%d")

    effective_dedup_key = (dedup_key or f"{camera.id}:{track_id}:{int(now.timestamp())}")[:160]

    # DB-level idempotency guard: if this exact CCTV dedup_key was already recorded, return it directly
    existing_event = db.execute(
        select(CctvDetectionEvent).where(
            CctvDetectionEvent.cctv_camera_id == camera.id,
            CctvDetectionEvent.dedup_key == effective_dedup_key,
        )
    ).scalar_one_or_none()
    if existing_event is not None:
        return existing_event

    snapshot_key: str | None = None
    if annotated_jpeg:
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
        classification_confidence=eff_cls_conf,
        taxonomic_rank=eff_rank[:32] if eff_rank else None,
        classification_status=eff_status[:48] if eff_status else None,
        taxonomy_id=eff_taxonomy_id[:80] if eff_taxonomy_id else None,
        taxonomic_hierarchy=eff_hierarchy,
        original_prediction=(original_prediction or species_clean)[:160] if (original_prediction or species_clean) else None,
        uncertainty_reason=uncertainty_reason[:120] if uncertainty_reason else None,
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
        dedup_key=effective_dedup_key,
    )
    db.add(event)
    db.flush()

    # 0. Shared Unified Animal Identity & Re-Identification (never creates parallel registry)
    resolved_identity_id: uuid.UUID | None = None
    resolved_animal_code: str | None = None
    crop_key: str | None = (
        build_cctv_crop_object_key(camera.camera_code, date_prefix, event_id)
        if (category == "animal" and animal_crop is not None)
        else None
    )
    saved_crop_key: str | None = None

    if category == "animal" and settings.megadescriptor_enabled:
        cached_id_raw = (cached_track_identity or {}).get("animal_identity_id")
        cached_species_family = (cached_track_identity or {}).get("species_family")
        current_species_family, _ = normalize_species_family(common_name or species_label)
        cached_identity: AnimalIdentity | None = None
        if cached_id_raw:
            try:
                cached_identity = _resolve_active_identity(db, uuid.UUID(str(cached_id_raw)))
            except ValueError:
                cached_identity = None

        if cached_identity is not None:
            cached_identity_family, _ = normalize_species_family(cached_identity.species)
            if (
                cached_species_family not in {None, current_species_family}
                or cached_identity_family != current_species_family
            ):
                cached_identity = None

        if cached_identity is not None:
            # Reuse permanent Animal ID already resolved for this active continuous CCTV track
            resolved_identity_id = cached_identity.id
            resolved_animal_code = cached_identity.animal_code
            cached_identity.last_seen_at = max(
                cached_identity.last_seen_at.replace(tzinfo=timezone.utc)
                if cached_identity.last_seen_at.tzinfo is None
                else cached_identity.last_seen_at,
                now,
            )
            event.animal_identity_id = cached_identity.id
            event.animal_code = cached_identity.animal_code
            event.reid_decision = "matched_existing"
            event.reid_similarity_score = (cached_track_identity or {}).get("reid_similarity_score")
        elif animal_crop is not None and crop_key is not None:
            extractor = reid_extractor
            if extractor is None:
                try:
                    extractor = get_megadescriptor_extractor(settings)
                except Exception as exc:
                    logger.warning(
                        "MegaDescriptor unavailable for CCTV camera=%s; skipping Re-ID: %s",
                        camera.camera_code,
                        exc,
                    )
                    extractor = None
            if extractor is not None:
                try:
                    outcome = resolve_animal_identity(
                        db,
                        source_type="cctv",
                        crop_image=animal_crop,
                        species_label=common_name or species_label,
                        scientific_name=scientific_name,
                        needs_review=bool(needs_review),
                        observed_at=now,
                        storage=storage,
                        extractor=extractor,
                        settings=settings,
                        crop_storage_key=crop_key,
                        source_dedup_key=f"cctv:{camera.id}:{effective_dedup_key}",
                        cctv_camera_id=camera.id,
                        cctv_event_id=event.id,
                        track_id=int(track_id),
                        location_name=f"{camera.name} ({camera.location_name})"[:200],
                        latitude=float(camera.latitude),
                        longitude=float(camera.longitude),
                    )
                    resolved_identity_id = outcome.animal_identity_id
                    resolved_animal_code = outcome.animal_code
                    event.animal_identity_id = outcome.animal_identity_id
                    event.animal_code = outcome.animal_code
                    event.reid_match_id = outcome.reid_match_id
                    event.embedding_id = outcome.embedding_id
                    event.reid_decision = outcome.decision
                    event.reid_similarity_score = outcome.similarity_score
                    if outcome.embedding_id is not None:
                        saved_crop_key = crop_key
                except Exception as exc:
                    logger.warning(
                        "Unified Re-ID error for CCTV event=%s camera=%s: %s",
                        event.id,
                        camera.camera_code,
                        exc,
                    )

    # Ensure individual animal crop JPEG is persisted even when Re-ID is disabled, cached, or fails
    if (
        category == "animal"
        and animal_crop is not None
        and crop_key is not None
        and saved_crop_key is None
    ):
        saved_crop_key = _persist_animal_crop_jpeg(
            storage,
            crop_key,
            animal_crop,
            jpeg_quality=int(getattr(settings, "cctv_preview_jpeg_quality", 82) or 82),
        )

    event.crop_object_key = saved_crop_key

    api_prefix = settings.api_v1_prefix.rstrip("/")
    snapshot_url = f"{api_prefix}/cctv/events/{event.id}/snapshot" if snapshot_key else None
    id_suffix = f" · Individual {resolved_animal_code}" if resolved_animal_code else ""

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
                f"Track #{track_id}{id_suffix} (species confidence {species_confidence * 100:.1f}%, "
                f"detector confidence {detector_confidence * 100:.1f}%)."
            ),
            observer_name=f"CCTV {camera.camera_code} ({camera.name})"[:160],
            observer_role="Automated Live CCTV Pipeline",
            verified_by_forest_guard=False,
            photo_url=snapshot_url,
            is_demo=False,
            animal_identity_id=resolved_identity_id,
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
                animal_identity_id=resolved_identity_id,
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

            subject_label = (
                f"{species_clean} ({resolved_animal_code})"
                if resolved_animal_code
                else f"{species_clean} (Track #{track_id})"
            )
            reason_text = (
                f"Live CCTV Rule '{rule.name}' triggered on {camera.name} ({camera.camera_code}): "
                f"{subject_label} near {affected_village} at "
                f"{species_confidence * 100:.1f}% confidence "
                f"(repeat count={repeat_count} in {rule.time_window_minutes}m >= {rule.min_repeat_count})."
            )
            alert = Alert(
                title=f"{rule.risk_level.upper()}: Live CCTV {subject_label} near {affected_village}"[:240],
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
                animal_identity_id=resolved_identity_id,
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
                    animal_identity_id=resolved_identity_id,
                    animal_code=resolved_animal_code or f"TRACK-{track_id}",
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

    # 4. Non-blocking Night Watch hook (evaluated strictly against event timestamp in background)
    if settings.night_watch_enabled and (settings.environment or "").strip().lower() != "test":
        try:
            from app.services.night_watch_service import build_event_dict_from_cctv
            from app.services.night_watch_tasks import get_night_watch_worker_manager

            nw_payload = build_event_dict_from_cctv(
                event,
                camera,
                crop_object_key=saved_crop_key,
                api_prefix=api_prefix,
            )
            get_night_watch_worker_manager(settings).submit_payload_nonblocking(
                nw_payload,
                settings=settings,
            )
        except Exception as nw_exc:
            logger.warning("Night Watch CCTV hook skipped for event=%s: %s", event.id, nw_exc)

    return event
