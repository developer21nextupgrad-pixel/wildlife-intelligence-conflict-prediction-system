"""Individual Animal Movement Intelligence service.

Aggregates historical geographical observations for registered animals across:
- Image detections (`AnimalDetection` + `AnimalEmbedding` + `ReidMatch`)
- Uploaded video detections (`VideoDetectionJob` + `VideoDetectionEvent` + `AnimalEmbedding`)
- Live CCTV streams (`CctvCamera` + `CctvDetectionEvent` + `AnimalEmbedding`)
- Field sightings (`Sighting` linked via `animal_identity_id`)

Strict identity separation:
- Category A (`confirmed`): Verified / confirmed identity links only. Used for primary movement
  timeline, trajectory displacement segments, and optional advisory HMM state estimation.
- Category B (`provisional`): Unconfirmed / pending / needs-review probabilistic links. Exposed
  strictly in a separate provisional layer — NEVER silently merged into confirmed movement.
- Category C (`rejected`): Rejected or uncertain matches — excluded from movement calculations
  while preserving audit logs and review workflows.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import (
    AnimalDetection,
    AnimalEmbedding,
    AnimalIdentity,
    CctvCamera,
    CctvDetectionEvent,
    ReidMatch,
    Sighting,
    VideoDetectionEvent,
    VideoDetectionJob,
)
from app.services.spatial_algorithms import (
    INFERRED_ROUTE_LABEL,
    ObservationPoint,
    build_inferred_trajectory,
    deduplicate_observations,
    ensure_utc,
    estimate_movement_states_hmm,
    is_valid_coordinate,
)
from app.services.spatial_analysis_service import compute_spatial_extent

CONFIRMED_REVIEW_STATUSES = {"confirmed", "verified", "approved", "auto_confirmed"}
PROVISIONAL_REVIEW_STATUSES = {"pending", "needs_review", "provisional"}
REJECTED_REVIEW_STATUSES = {"rejected", "uncertain", "dismissed", "invalid"}
CONFIRMED_IDENTITY_STATUSES = {"confirmed", "verified", "auto_confirmed"}


def _normalize_source_type(raw: str | None) -> str:
    val = (raw or "image").strip().lower()
    if val in {"video", "uploaded_video"}:
        return "video"
    if val in {"cctv", "live_cctv", "rtsp"}:
        return "cctv"
    if val in {"field", "sighting", "field_sighting"}:
        return "field"
    return "image"


def _classify_embedding_confidence(
    identity: AnimalIdentity,
    match: ReidMatch | None,
    *,
    is_suggested_only: bool = False,
) -> tuple[str, str]:
    """Classifies an embedding observation strictly into confirmed | provisional | rejected."""
    if is_suggested_only:
        if match is not None:
            rev = (match.review_status or "pending").strip().lower()
            if rev in REJECTED_REVIEW_STATUSES:
                return "rejected", rev
        return "provisional", (match.review_status if match else "pending")

    if match is not None:
        rev = (match.review_status or "pending").strip().lower()
        dec = (match.decision or "").strip().lower()
        if rev in REJECTED_REVIEW_STATUSES:
            return "rejected", rev
        if rev in CONFIRMED_REVIEW_STATUSES:
            return "confirmed", rev
        if rev in PROVISIONAL_REVIEW_STATUSES:
            return "provisional", rev
        if dec == "auto_matched" and (identity.verification_status or "").strip().lower() in CONFIRMED_IDENTITY_STATUSES:
            return "confirmed", rev or "auto_confirmed"
        return "provisional", rev or "pending"

    ident_status = (identity.verification_status or "provisional").strip().lower()
    if ident_status in CONFIRMED_IDENTITY_STATUSES:
        return "confirmed", ident_status
    if ident_status in REJECTED_REVIEW_STATUSES:
        return "rejected", ident_status
    return "provisional", ident_status


def _in_bbox(
    lat: float | None,
    lng: float | None,
    min_lat: float | None,
    max_lat: float | None,
    min_lng: float | None,
    max_lng: float | None,
) -> bool:
    if min_lat is None and max_lat is None and min_lng is None and max_lng is None:
        return True
    if not is_valid_coordinate(lat, lng):
        return False
    assert lat is not None and lng is not None
    if min_lat is not None and lat < min_lat:
        return False
    if max_lat is not None and lat > max_lat:
        return False
    if min_lng is not None and lng < min_lng:
        return False
    if max_lng is not None and lng > max_lng:
        return False
    return True


def _batch_enrich_embeddings(
    db: Session,
    embeddings: list[AnimalEmbedding],
) -> tuple[
    dict[uuid.UUID, AnimalDetection],
    dict[uuid.UUID, VideoDetectionJob],
    dict[uuid.UUID, VideoDetectionEvent],
    dict[uuid.UUID, CctvDetectionEvent],
    dict[uuid.UUID, CctvCamera],
]:
    """Loads all parent media/camera/event rows in 5 bounded IN-queries (no N+1)."""
    det_ids = {e.detection_id for e in embeddings if e.detection_id}
    vjob_ids = {e.video_job_id for e in embeddings if e.video_job_id}
    vev_ids = {e.video_event_id for e in embeddings if e.video_event_id}
    cev_ids = {e.cctv_event_id for e in embeddings if e.cctv_event_id}
    ccam_ids = {e.cctv_camera_id for e in embeddings if e.cctv_camera_id}

    det_map: dict[uuid.UUID, AnimalDetection] = {}
    if det_ids:
        for row in db.execute(select(AnimalDetection).where(AnimalDetection.id.in_(det_ids))).scalars().all():
            det_map[row.id] = row

    vjob_map: dict[uuid.UUID, VideoDetectionJob] = {}
    if vjob_ids:
        for row in db.execute(select(VideoDetectionJob).where(VideoDetectionJob.id.in_(vjob_ids))).scalars().all():
            vjob_map[row.id] = row

    vev_map: dict[uuid.UUID, VideoDetectionEvent] = {}
    if vev_ids:
        for row in db.execute(select(VideoDetectionEvent).where(VideoDetectionEvent.id.in_(vev_ids))).scalars().all():
            vev_map[row.id] = row

    cev_map: dict[uuid.UUID, CctvDetectionEvent] = {}
    if cev_ids:
        for row in db.execute(select(CctvDetectionEvent).where(CctvDetectionEvent.id.in_(cev_ids))).scalars().all():
            cev_map[row.id] = row
            ccam_ids.add(row.cctv_camera_id)

    ccam_map: dict[uuid.UUID, CctvCamera] = {}
    if ccam_ids:
        for row in db.execute(select(CctvCamera).where(CctvCamera.id.in_(ccam_ids))).scalars().all():
            ccam_map[row.id] = row

    return det_map, vjob_map, vev_map, cev_map, ccam_map


def _resolve_embedding_observation(
    emb: AnimalEmbedding,
    *,
    identity: AnimalIdentity,
    match: ReidMatch | None,
    is_suggested_only: bool,
    det_map: dict[uuid.UUID, AnimalDetection],
    vjob_map: dict[uuid.UUID, VideoDetectionJob],
    vev_map: dict[uuid.UUID, VideoDetectionEvent],
    cev_map: dict[uuid.UUID, CctvDetectionEvent],
    ccam_map: dict[uuid.UUID, CctvCamera],
    api_prefix: str,
) -> ObservationPoint:
    src = _normalize_source_type(emb.source_type)
    confidence_category, review_status = _classify_embedding_confidence(
        identity, match, is_suggested_only=is_suggested_only
    )
    observed_at = ensure_utc(emb.observed_at or (match.observed_at if match else None) or emb.created_at)
    assert observed_at is not None

    lat = emb.latitude
    lng = emb.longitude
    loc_name = emb.location_name
    det_conf: float | None = None
    camera_name: str | None = None
    video_filename: str | None = None
    source_record_id: str | None = None
    source_media_url: str | None = None
    crop_url = f"{api_prefix}/animal-intelligence/crops/{emb.id}/image"

    if src == "image":
        det = det_map.get(emb.detection_id) if emb.detection_id else None
        source_record_id = str(emb.detection_id) if emb.detection_id else str(emb.id)
        if det is not None:
            lat = lat if lat is not None else det.latitude
            lng = lng if lng is not None else det.longitude
            loc_name = loc_name or det.location_name
            det_conf = det.primary_confidence
            source_media_url = f"{api_prefix}/detections/{det.id}/image"
    elif src == "video":
        vjob = vjob_map.get(emb.video_job_id) if emb.video_job_id else None
        vev = vev_map.get(emb.video_event_id) if emb.video_event_id else None
        source_record_id = str(emb.video_event_id or emb.video_job_id or emb.id)
        if vjob is not None:
            video_filename = vjob.source_filename
            lat = lat if lat is not None else vjob.latitude
            lng = lng if lng is not None else vjob.longitude
            loc_name = loc_name or vjob.location_name
            if vjob.thumbnail_object_key:
                source_media_url = f"{api_prefix}/detections/videos/{vjob.id}/thumbnail"
        if vev is not None:
            det_conf = float(vev.species_confidence)
    elif src == "cctv":
        cev = cev_map.get(emb.cctv_event_id) if emb.cctv_event_id else None
        cam_id = emb.cctv_camera_id or (cev.cctv_camera_id if cev else None)
        ccam = ccam_map.get(cam_id) if cam_id else None
        source_record_id = str(emb.cctv_event_id or emb.id)
        if ccam is not None:
            camera_name = f"{ccam.name} ({ccam.camera_code})"
            lat = lat if lat is not None else float(ccam.latitude)
            lng = lng if lng is not None else float(ccam.longitude)
            loc_name = loc_name or ccam.location_name
        if cev is not None:
            det_conf = float(cev.species_confidence)
            lat = lat if lat is not None else float(cev.latitude)
            lng = lng if lng is not None else float(cev.longitude)
            loc_name = loc_name or cev.location_name
            if cev.snapshot_object_key:
                source_media_url = f"{api_prefix}/cctv/events/{cev.id}/snapshot"

    return ObservationPoint(
        observation_id=f"emb:{emb.id}",
        observed_at=observed_at,
        latitude=float(lat) if lat is not None else None,
        longitude=float(lng) if lng is not None else None,
        source_type=src,
        confidence_category=confidence_category,
        source_record_id=source_record_id,
        source_dedup_key=emb.source_dedup_key,
        location_name=loc_name,
        species=emb.species or identity.species,
        confidence_score=round(float(det_conf), 4) if det_conf is not None else None,
        similarity_score=round(float(match.similarity_score), 4) if match and match.similarity_score is not None else None,
        review_status=review_status,
        metadata={
            "animal_id": str(identity.id),
            "animal_code": identity.animal_code,
            "embedding_id": str(emb.id),
            "reid_match_id": str(match.id) if match else None,
            "reid_decision": match.decision if match else None,
            "camera_name": camera_name,
            "video_filename": video_filename,
            "track_id": emb.track_id,
            "crop_image_url": crop_url,
            "source_media_url": source_media_url or crop_url,
            "is_suggested_only": is_suggested_only,
        },
    )


def _serialize_observation(obs: ObservationPoint) -> dict[str, Any]:
    meta = obs.metadata or {}
    return {
        "observation_id": obs.observation_id,
        "animal_id": meta.get("animal_id"),
        "animal_code": meta.get("animal_code"),
        "species": obs.species,
        "source_type": obs.source_type,
        "confidence_category": obs.confidence_category,
        "review_status": obs.review_status,
        "observed_at": ensure_utc(obs.observed_at),
        "latitude": round(float(obs.latitude), 6) if is_valid_coordinate(obs.latitude, obs.longitude) else None,
        "longitude": round(float(obs.longitude), 6) if is_valid_coordinate(obs.latitude, obs.longitude) else None,
        "has_valid_coordinates": is_valid_coordinate(obs.latitude, obs.longitude),
        "location_name": obs.location_name,
        "confidence_score": obs.confidence_score,
        "similarity_score": obs.similarity_score,
        "reid_decision": meta.get("reid_decision"),
        "reid_match_id": meta.get("reid_match_id"),
        "camera_name": meta.get("camera_name"),
        "video_filename": meta.get("video_filename"),
        "track_id": meta.get("track_id"),
        "crop_image_url": meta.get("crop_image_url"),
        "source_media_url": meta.get("source_media_url"),
        "source_record_id": obs.source_record_id,
    }


def get_individual_animal_movement(
    db: Session,
    *,
    animal_id: uuid.UUID,
    api_prefix: str,
    source_filter: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    include_provisional: bool = True,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lng: float | None = None,
    max_lng: float | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any] | None:
    """Computes confirmed + separate provisional movement intelligence for one registered animal."""
    identity = db.get(AnimalIdentity, animal_id)
    if identity is None:
        return None

    df_utc = ensure_utc(date_from)
    dt_utc = ensure_utc(date_to)
    src_norm = _normalize_source_type(source_filter) if source_filter and source_filter != "All" else None

    # 1. Load direct embeddings for this animal (DB-filtered by date/source where possible)
    emb_stmt = select(AnimalEmbedding).where(AnimalEmbedding.animal_identity_id == animal_id)
    if df_utc is not None:
        emb_stmt = emb_stmt.where(AnimalEmbedding.observed_at >= df_utc)
    if dt_utc is not None:
        emb_stmt = emb_stmt.where(AnimalEmbedding.observed_at <= dt_utc)
    if src_norm in {"image", "video", "cctv"}:
        emb_stmt = emb_stmt.where(AnimalEmbedding.source_type == src_norm)
    emb_stmt = emb_stmt.order_by(AnimalEmbedding.observed_at.asc(), AnimalEmbedding.created_at.asc())
    direct_embeddings = list(db.execute(emb_stmt).scalars().all())

    # 2. Load ReidMatches referencing this animal (matched OR suggested provisional candidates)
    match_stmt = select(ReidMatch).where(
        or_(
            ReidMatch.matched_animal_id == animal_id,
            ReidMatch.suggested_animal_id == animal_id,
        )
    )
    if df_utc is not None:
        match_stmt = match_stmt.where(ReidMatch.observed_at >= df_utc)
    if dt_utc is not None:
        match_stmt = match_stmt.where(ReidMatch.observed_at <= dt_utc)
    matches = list(db.execute(match_stmt).scalars().all())

    match_by_emb_id: dict[uuid.UUID, ReidMatch] = {}
    suggested_emb_ids: set[uuid.UUID] = set()
    direct_emb_id_set = {e.id for e in direct_embeddings}

    for m in matches:
        if m.embedding_id:
            # Prefer a match directly associated with this animal_id
            if m.embedding_id not in match_by_emb_id or m.matched_animal_id == animal_id:
                match_by_emb_id[m.embedding_id] = m
            if (
                m.suggested_animal_id == animal_id
                and m.matched_animal_id != animal_id
                and m.embedding_id not in direct_emb_id_set
            ):
                suggested_emb_ids.add(m.embedding_id)

    suggested_embeddings: list[AnimalEmbedding] = []
    if suggested_emb_ids:
        s_emb_stmt = select(AnimalEmbedding).where(AnimalEmbedding.id.in_(list(suggested_emb_ids)))
        if src_norm in {"image", "video", "cctv"}:
            s_emb_stmt = s_emb_stmt.where(AnimalEmbedding.source_type == src_norm)
        suggested_embeddings = list(db.execute(s_emb_stmt).scalars().all())

    all_embeddings = direct_embeddings + suggested_embeddings
    det_map, vjob_map, vev_map, cev_map, ccam_map = _batch_enrich_embeddings(db, all_embeddings)

    # Track sightings already generated by image/CCTV detections so we never double-count
    linked_sighting_ids: set[uuid.UUID] = set()
    for det in det_map.values():
        if det.generated_sighting_id:
            linked_sighting_ids.add(det.generated_sighting_id)
    for cev in cev_map.values():
        if cev.generated_sighting_id:
            linked_sighting_ids.add(cev.generated_sighting_id)

    raw_confirmed: list[ObservationPoint] = []
    raw_provisional: list[ObservationPoint] = []
    rejected_count = 0

    for emb in direct_embeddings:
        obs = _resolve_embedding_observation(
            emb,
            identity=identity,
            match=match_by_emb_id.get(emb.id),
            is_suggested_only=False,
            det_map=det_map,
            vjob_map=vjob_map,
            vev_map=vev_map,
            cev_map=cev_map,
            ccam_map=ccam_map,
            api_prefix=api_prefix,
        )
        if not _in_bbox(obs.latitude, obs.longitude, min_lat, max_lat, min_lng, max_lng):
            continue
        if obs.confidence_category == "rejected":
            rejected_count += 1
        elif obs.confidence_category == "confirmed":
            raw_confirmed.append(obs)
        else:
            raw_provisional.append(obs)

    for emb in suggested_embeddings:
        obs = _resolve_embedding_observation(
            emb,
            identity=identity,
            match=match_by_emb_id.get(emb.id),
            is_suggested_only=True,
            det_map=det_map,
            vjob_map=vjob_map,
            vev_map=vev_map,
            cev_map=cev_map,
            ccam_map=ccam_map,
            api_prefix=api_prefix,
        )
        if not _in_bbox(obs.latitude, obs.longitude, min_lat, max_lat, min_lng, max_lng):
            continue
        if obs.confidence_category == "rejected":
            rejected_count += 1
        else:
            raw_provisional.append(obs)

    # 3. Load field Sighting records linked via animal_identity_id (when source filter allows field)
    if src_norm is None or src_norm == "field":
        s_stmt = select(Sighting).where(Sighting.animal_identity_id == animal_id)
        if df_utc is not None:
            s_stmt = s_stmt.where(Sighting.timestamp >= df_utc)
        if dt_utc is not None:
            s_stmt = s_stmt.where(Sighting.timestamp <= dt_utc)
        s_stmt = s_stmt.order_by(Sighting.timestamp.asc())
        sightings = list(db.execute(s_stmt).scalars().all())
        ident_confirmed = (identity.verification_status or "").strip().lower() in CONFIRMED_IDENTITY_STATUSES

        for s in sightings:
            if s.id in linked_sighting_ids:
                continue
            if not _in_bbox(s.latitude, s.longitude, min_lat, max_lat, min_lng, max_lng):
                continue
            is_conf = bool(s.verified_by_forest_guard) or ident_confirmed
            obs = ObservationPoint(
                observation_id=f"sighting:{s.id}",
                observed_at=ensure_utc(s.timestamp) or datetime.now(timezone.utc),
                latitude=float(s.latitude) if s.latitude is not None else None,
                longitude=float(s.longitude) if s.longitude is not None else None,
                source_type="field",
                confidence_category="confirmed" if is_conf else "provisional",
                source_record_id=str(s.id),
                source_dedup_key=s.external_ref_key or f"sighting:{s.id}",
                location_name=s.location_name or s.forest_range or s.district,
                species=s.species or identity.species,
                confidence_score=None,
                similarity_score=None,
                review_status="verified" if s.verified_by_forest_guard else ("confirmed" if is_conf else "provisional"),
                metadata={
                    "animal_id": str(identity.id),
                    "animal_code": identity.animal_code,
                    "sighting_code": s.sighting_code,
                    "behavior": s.behavior,
                },
            )
            if is_conf:
                raw_confirmed.append(obs)
            else:
                raw_provisional.append(obs)

    # Deduplicate confirmed and provisional independently (never merging provisional into confirmed)
    dedup_confirmed, dup_confirmed_count = deduplicate_observations(raw_confirmed)
    dedup_provisional, dup_provisional_count = deduplicate_observations(raw_provisional)

    # Trajectory strictly from CONFIRMED observations only
    trajectory = build_inferred_trajectory(dedup_confirmed)
    hmm_summary = estimate_movement_states_hmm(trajectory["segments"])

    confirmed_valid_points = [
        _serialize_observation(o)
        for o in trajectory["ordered_observations"]
    ]
    provisional_valid_points = [
        _serialize_observation(o)
        for o in dedup_provisional
        if is_valid_coordinate(o.latitude, o.longitude)
    ]
    provisional_invalid_count = sum(
        1 for o in dedup_provisional if not is_valid_coordinate(o.latitude, o.longitude)
    )

    # Combined timeline for display (strictly preserving `confidence_category` badge)
    timeline_pool = list(dedup_confirmed) + (list(dedup_provisional) if include_provisional else [])
    timeline_pool.sort(
        key=lambda o: (ensure_utc(o.observed_at) or datetime.min.replace(tzinfo=timezone.utc), o.observation_id),
        reverse=True,
    )
    total_timeline = len(timeline_pool)
    start_idx = (page - 1) * page_size
    page_items = [_serialize_observation(o) for o in timeline_pool[start_idx : start_idx + page_size]]

    # Source breakdown across confirmed & provisional
    source_counts: dict[str, int] = {}
    for o in dedup_confirmed + dedup_provisional:
        source_counts[o.source_type] = source_counts.get(o.source_type, 0) + 1

    # Primary profile image from reference or latest embedding
    primary_emb_id: uuid.UUID | None = None
    for emb in direct_embeddings:
        if emb.is_reference:
            primary_emb_id = emb.id
            break
    if primary_emb_id is None and direct_embeddings:
        primary_emb_id = direct_embeddings[-1].id
    profile_image_url = (
        f"{api_prefix}/animal-intelligence/crops/{primary_emb_id}/image"
        if primary_emb_id
        else None
    )

    # Last known observation (prefer latest confirmed; surface latest provisional separately)
    last_confirmed = (
        _serialize_observation(trajectory["ordered_observations"][-1])
        if trajectory["ordered_observations"]
        else (_serialize_observation(dedup_confirmed[-1]) if dedup_confirmed else None)
    )
    last_provisional = (
        _serialize_observation(dedup_provisional[-1]) if dedup_provisional else None
    )

    extent_coords: list[tuple[float, float]] = [
        (p["latitude"], p["longitude"]) for p in confirmed_valid_points if p["latitude"] is not None
    ]
    if include_provisional:
        extent_coords.extend(
            (p["latitude"], p["longitude"]) for p in provisional_valid_points if p["latitude"] is not None
        )

    return {
        "animal_id": str(identity.id),
        "animal_code": identity.animal_code,
        "species": identity.species,
        "scientific_name": identity.scientific_name,
        "verification_status": identity.verification_status,
        "status": identity.status,
        "profile_image_url": profile_image_url,
        "first_seen_at": ensure_utc(identity.first_seen_at),
        "last_seen_at": ensure_utc(identity.last_seen_at),
        "confirmed_observations_count": len(dedup_confirmed),
        "confirmed_mapped_count": len(confirmed_valid_points),
        "provisional_observations_count": len(dedup_provisional),
        "provisional_mapped_count": len(provisional_valid_points),
        "rejected_or_uncertain_excluded_count": rejected_count,
        "invalid_coordinates_excluded_count": int(trajectory["invalid_coordinate_count"]) + provisional_invalid_count,
        "deduplicated_events_count": dup_confirmed_count + dup_provisional_count,
        "source_counts": source_counts,
        "sources": [s for s in ("image", "video", "cctv", "field") if source_counts.get(s, 0) > 0],
        "route_label": INFERRED_ROUTE_LABEL,
        "insufficient_observations": bool(trajectory["insufficient_observations"]),
        "total_inferred_displacement_km": trajectory["total_inferred_displacement_km"],
        "last_confirmed_observation": last_confirmed,
        "last_provisional_observation": last_provisional,
        "confirmed_points": confirmed_valid_points,
        "provisional_points": provisional_valid_points if include_provisional else [],
        "trajectory_segments": [
            {
                "from_observation_id": seg.from_observation_id,
                "to_observation_id": seg.to_observation_id,
                "from_observed_at": seg.from_observed_at,
                "to_observed_at": seg.to_observed_at,
                "from_lat": seg.from_lat,
                "from_lng": seg.from_lng,
                "to_lat": seg.to_lat,
                "to_lng": seg.to_lng,
                "distance_km": seg.distance_km,
                "elapsed_hours": seg.elapsed_hours,
                "apparent_displacement_kmh": seg.apparent_displacement_kmh,
                "label": seg.label,
                "flags": list(seg.flags),
            }
            for seg in trajectory["segments"]
        ],
        "flagged_anomalies": trajectory["flagged_anomalies"],
        "movement_state_estimate": hmm_summary,
        "spatial_extent": compute_spatial_extent(extent_coords),
        "timeline": {
            "items": page_items,
            "total": total_timeline,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total_timeline + page_size - 1) // page_size),
        },
    }


def list_movement_observations(
    db: Session,
    *,
    api_prefix: str,
    animal_id: uuid.UUID | None = None,
    species: str | None = None,
    source_type: str | None = None,
    confidence_category: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    min_lat: float | None = None,
    max_lat: float | None = None,
    min_lng: float | None = None,
    max_lng: float | None = None,
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    """Paginated cross-animal movement observations with DB-side temporal, species, and source filters."""
    df_utc = ensure_utc(date_from)
    dt_utc = ensure_utc(date_to)
    src_norm = _normalize_source_type(source_type) if source_type and source_type != "All" else None
    cat_norm = (
        confidence_category.strip().lower()
        if confidence_category and confidence_category != "All"
        else None
    )

    # Load matching embeddings with DB-side filters
    emb_stmt = select(AnimalEmbedding)
    if animal_id is not None:
        emb_stmt = emb_stmt.where(AnimalEmbedding.animal_identity_id == animal_id)
    if species and species != "All":
        emb_stmt = emb_stmt.where(AnimalEmbedding.species.ilike(f"%{species.strip()}%"))
    if src_norm in {"image", "video", "cctv"}:
        emb_stmt = emb_stmt.where(AnimalEmbedding.source_type == src_norm)
    if df_utc is not None:
        emb_stmt = emb_stmt.where(AnimalEmbedding.observed_at >= df_utc)
    if dt_utc is not None:
        emb_stmt = emb_stmt.where(AnimalEmbedding.observed_at <= dt_utc)
    emb_stmt = emb_stmt.order_by(AnimalEmbedding.observed_at.desc(), AnimalEmbedding.created_at.desc()).limit(500)
    embeddings = list(db.execute(emb_stmt).scalars().all()) if src_norm != "field" else []

    ident_ids = {e.animal_identity_id for e in embeddings if e.animal_identity_id}
    if animal_id is not None:
        ident_ids.add(animal_id)

    ident_map: dict[uuid.UUID, AnimalIdentity] = {}
    if ident_ids:
        for row in db.execute(select(AnimalIdentity).where(AnimalIdentity.id.in_(list(ident_ids)))).scalars().all():
            ident_map[row.id] = row

    emb_ids = [e.id for e in embeddings]
    match_by_emb_id: dict[uuid.UUID, ReidMatch] = {}
    if emb_ids:
        for m in db.execute(select(ReidMatch).where(ReidMatch.embedding_id.in_(emb_ids))).scalars().all():
            if m.embedding_id and m.embedding_id not in match_by_emb_id:
                match_by_emb_id[m.embedding_id] = m

    det_map, vjob_map, vev_map, cev_map, ccam_map = _batch_enrich_embeddings(db, embeddings)

    observations: list[ObservationPoint] = []
    for emb in embeddings:
        if emb.animal_identity_id is None or emb.animal_identity_id not in ident_map:
            continue
        identity = ident_map[emb.animal_identity_id]
        obs = _resolve_embedding_observation(
            emb,
            identity=identity,
            match=match_by_emb_id.get(emb.id),
            is_suggested_only=False,
            det_map=det_map,
            vjob_map=vjob_map,
            vev_map=vev_map,
            cev_map=cev_map,
            ccam_map=ccam_map,
            api_prefix=api_prefix,
        )
        if obs.confidence_category == "rejected":
            continue
        if cat_norm and obs.confidence_category != cat_norm:
            continue
        if not _in_bbox(obs.latitude, obs.longitude, min_lat, max_lat, min_lng, max_lng):
            continue
        observations.append(obs)

    # Include linked field Sightings when source filter permits
    if src_norm is None or src_norm == "field":
        s_stmt = select(Sighting).where(Sighting.animal_identity_id.is_not(None))
        if animal_id is not None:
            s_stmt = s_stmt.where(Sighting.animal_identity_id == animal_id)
        if species and species != "All":
            s_stmt = s_stmt.where(Sighting.species.ilike(f"%{species.strip()}%"))
        if df_utc is not None:
            s_stmt = s_stmt.where(Sighting.timestamp >= df_utc)
        if dt_utc is not None:
            s_stmt = s_stmt.where(Sighting.timestamp <= dt_utc)
        s_stmt = s_stmt.order_by(Sighting.timestamp.desc()).limit(300)
        sightings = list(db.execute(s_stmt).scalars().all())
        missing_ident_ids = {s.animal_identity_id for s in sightings if s.animal_identity_id and s.animal_identity_id not in ident_map}
        if missing_ident_ids:
            for row in db.execute(select(AnimalIdentity).where(AnimalIdentity.id.in_(list(missing_ident_ids)))).scalars().all():
                ident_map[row.id] = row
        for s in sightings:
            if not s.animal_identity_id or s.animal_identity_id not in ident_map:
                continue
            ident = ident_map[s.animal_identity_id]
            is_conf = bool(s.verified_by_forest_guard) or (ident.verification_status or "").strip().lower() in CONFIRMED_IDENTITY_STATUSES
            cat = "confirmed" if is_conf else "provisional"
            if cat_norm and cat != cat_norm:
                continue
            if not _in_bbox(s.latitude, s.longitude, min_lat, max_lat, min_lng, max_lng):
                continue
            observations.append(
                ObservationPoint(
                    observation_id=f"sighting:{s.id}",
                    observed_at=ensure_utc(s.timestamp) or datetime.now(timezone.utc),
                    latitude=float(s.latitude) if s.latitude is not None else None,
                    longitude=float(s.longitude) if s.longitude is not None else None,
                    source_type="field",
                    confidence_category=cat,
                    source_record_id=str(s.id),
                    source_dedup_key=s.external_ref_key or f"sighting:{s.id}",
                    location_name=s.location_name or s.forest_range or s.district,
                    species=s.species or ident.species,
                    review_status="verified" if s.verified_by_forest_guard else cat,
                    metadata={
                        "animal_id": str(ident.id),
                        "animal_code": ident.animal_code,
                    },
                )
            )

    deduped, dedup_count = deduplicate_observations(observations)
    deduped.sort(
        key=lambda o: (ensure_utc(o.observed_at) or datetime.min.replace(tzinfo=timezone.utc), o.observation_id),
        reverse=True,
    )
    total = len(deduped)
    start_idx = (page - 1) * page_size
    page_items = [_serialize_observation(o) for o in deduped[start_idx : start_idx + page_size]]

    confirmed_total = sum(1 for o in deduped if o.confidence_category == "confirmed")
    provisional_total = sum(1 for o in deduped if o.confidence_category == "provisional")

    return {
        "items": page_items,
        "total": total,
        "confirmed_total": confirmed_total,
        "provisional_total": provisional_total,
        "deduplicated_count": dedup_count,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    }
