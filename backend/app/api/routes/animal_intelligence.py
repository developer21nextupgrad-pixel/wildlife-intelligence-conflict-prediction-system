from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any, Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models import (
    Alert,
    AlertDeliveryAttempt,
    AlertRule,
    AnimalDetection,
    AnimalEmbedding,
    AnimalIdentity,
    CctvCamera,
    CctvDetectionEvent,
    ForestOfficer,
    IdentityReviewLog,
    IotEventRecord,
    ReidMatch,
    Sighting,
    VideoDetectionEvent,
    VideoDetectionJob,
)
from app.schemas.animal_intelligence import (
    AlertDeliveryAttemptResponse,
    AlertRuleCreate,
    AlertRuleResponse,
    AlertRuleUpdate,
    AnimalEmbeddingImageResponse,
    AnimalHistoryClearRequest,
    AnimalHistoryClearResponse,
    AnimalHistoryDeleteResponse,
    AnimalIdentityDeleteResponse,
    AnimalIdentityDetailResponse,
    AnimalIdentitySummaryResponse,
    AnimalMergeRequest,
    AnimalMergeResponse,
    ForestOfficerResponse,
    IdentityReviewLogResponse,
    ReidMatchDeleteResponse,
    ReidMatchResponse,
    ReidReviewRequest,
    TaxonReferenceItem,
    TaxonReferenceListResponse,
    UnifiedDetectionHistoryItem,
)
from app.schemas.common import PaginatedResponse
from app.schemas.conflict_prediction import (
    IndividualAnimalMovementResponse,
    MovementObservationsPageResponse,
)
from app.schemas.sighting import SightingResponse
from app.services.animal_movement_service import (
    get_individual_animal_movement,
    list_movement_observations,
)
from app.services.filters import paginate_select
from app.services.media_cleanup import (
    CONFIRMED_VERIFICATION_STATUSES,
    ActiveVideoJobConflictError,
    AnimalIdentityDeleteBlockedError,
    MediaCleanupNotFoundError,
    MediaCleanupPermissionError,
    can_delete_animal_identity,
    delete_animal_history_items,
    delete_animal_identity_permanently,
    delete_reid_match_permanently,
)
from app.services.reid_service import apply_manual_review, merge_animal_identities
from app.services.storage import ObjectStorageBackend, get_storage_backend
from app.services.taxonomy_service import get_taxonomy_registry

logger = logging.getLogger("wicps.animal_intelligence")

router = APIRouter(prefix="/animal-intelligence", tags=["Wildlife Re-ID & Intelligence"])

_SOURCE_ORDER = ("image", "video", "cctv")


def _normalize_source_type(raw: str | None) -> Literal["image", "video", "cctv"]:
    val = (raw or "image").strip().lower()
    if val == "video":
        return "video"
    if val == "cctv":
        return "cctv"
    return "image"


def _ensure_utc_dt(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _source_image_url_for(
    api_prefix: str,
    *,
    source_type: str | None,
    detection_id: uuid.UUID | None,
    video_job_id: uuid.UUID | None,
    cctv_event_id: uuid.UUID | None,
) -> str | None:
    src = _normalize_source_type(source_type)
    if src == "image" and detection_id:
        return f"{api_prefix}/detections/{detection_id}/image"
    if src == "video" and video_job_id:
        return f"{api_prefix}/detections/videos/{video_job_id}/thumbnail"
    if src == "cctv" and cctv_event_id:
        return f"{api_prefix}/cctv/events/{cctv_event_id}/snapshot"
    if detection_id:
        return f"{api_prefix}/detections/{detection_id}/image"
    return None


def _embedding_to_response(
    emb: AnimalEmbedding,
    *,
    api_prefix: str,
) -> AnimalEmbeddingImageResponse:
    src = _normalize_source_type(getattr(emb, "source_type", "image"))
    return AnimalEmbeddingImageResponse(
        id=emb.id,
        source_type=src,
        detection_id=emb.detection_id,
        video_job_id=emb.video_job_id,
        video_event_id=emb.video_event_id,
        cctv_camera_id=emb.cctv_camera_id,
        cctv_event_id=emb.cctv_event_id,
        track_id=emb.track_id,
        observed_at=emb.observed_at or emb.created_at,
        location_name=emb.location_name,
        detection_item_index=emb.detection_item_index,
        animal_identity_id=emb.animal_identity_id,
        crop_image_url=f"{api_prefix}/animal-intelligence/crops/{emb.id}/image",
        source_image_url=_source_image_url_for(
            api_prefix,
            source_type=src,
            detection_id=emb.detection_id,
            video_job_id=emb.video_job_id,
            cctv_event_id=emb.cctv_event_id,
        ),
        species=emb.species,
        model_name=emb.model_name,
        model_version=emb.model_version,
        embedding_dim=emb.embedding_dim,
        crop_width=emb.crop_width,
        crop_height=emb.crop_height,
        blur_score=emb.blur_score,
        quality_passed=emb.quality_passed,
        is_reference=emb.is_reference,
        created_at=emb.created_at,
    )


def _identity_to_summary(
    record: AnimalIdentity,
    api_prefix: str,
    primary_embedding_id: uuid.UUID | None = None,
    aggregates: dict[str, Any] | None = None,
    *,
    can_delete: bool = False,
) -> AnimalIdentitySummaryResponse:
    crop_url = (
        f"{api_prefix}/animal-intelligence/crops/{primary_embedding_id}/image"
        if primary_embedding_id
        else None
    )
    agg = aggregates or {}
    source_counts = dict(agg.get("source_counts") or {})
    detection_sources = list(agg.get("detection_sources") or [])
    total_events = int(agg.get("total_detection_events", record.total_sightings or 0))
    last_location = agg.get("last_location")

    return AnimalIdentitySummaryResponse(
        id=record.id,
        animal_code=record.animal_code,
        species=record.species,
        species_family=record.species_family,
        scientific_name=record.scientific_name,
        taxonomic_rank=getattr(record, "taxonomic_rank", None),
        taxonomy_id=getattr(record, "taxonomy_id", None),
        taxonomic_hierarchy=getattr(record, "taxonomic_hierarchy", None),
        species_prefix=record.species_prefix,
        status=record.status,
        verification_status=record.verification_status,
        merged_into_identity_id=record.merged_into_identity_id,
        primary_crop_url=crop_url,
        first_seen_at=record.first_seen_at,
        last_seen_at=record.last_seen_at,
        total_sightings=record.total_sightings,
        reference_image_count=record.reference_image_count,
        detection_sources=detection_sources,
        source_counts=source_counts,
        total_detection_events=total_events,
        last_location=last_location,
        notes=record.notes,
        can_delete=can_delete,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _match_to_response(
    m: ReidMatch,
    *,
    api_prefix: str,
    code_by_id: dict[uuid.UUID, str],
    can_delete: bool = False,
) -> ReidMatchResponse:
    src = _normalize_source_type(getattr(m, "source_type", "image"))
    return ReidMatchResponse(
        id=m.id,
        source_type=src,
        detection_id=m.detection_id,
        video_job_id=m.video_job_id,
        video_event_id=m.video_event_id,
        cctv_camera_id=m.cctv_camera_id,
        cctv_event_id=m.cctv_event_id,
        track_id=m.track_id,
        observed_at=m.observed_at or m.created_at,
        location_name=m.location_name,
        embedding_id=m.embedding_id,
        detection_item_index=m.detection_item_index,
        species=m.species,
        matched_animal_id=m.matched_animal_id,
        matched_animal_code=code_by_id.get(m.matched_animal_id) if m.matched_animal_id else None,
        suggested_animal_id=m.suggested_animal_id,
        suggested_animal_code=code_by_id.get(m.suggested_animal_id) if m.suggested_animal_id else None,
        similarity_score=m.similarity_score,
        decision=m.decision,
        review_status=m.review_status,
        review_reason=m.review_reason,
        top_candidates=m.top_candidates or [],
        crop_image_url=f"{api_prefix}/animal-intelligence/crops/{m.embedding_id}/image",
        source_image_url=_source_image_url_for(
            api_prefix,
            source_type=src,
            detection_id=m.detection_id,
            video_job_id=m.video_job_id,
            cctv_event_id=m.cctv_event_id,
        ),
        model_version=m.model_version,
        thresholds_snapshot=m.thresholds_snapshot or {},
        can_delete=can_delete,
        created_at=m.created_at,
        updated_at=m.updated_at,
    )


def _resolve_identity_aggregates(
    db: Session, identity_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Batch-resolves primary crop, source counts, detection sources, and last location (no N+1)."""
    if not identity_ids:
        return {}
    rows = db.execute(
        select(
            AnimalEmbedding.animal_identity_id,
            AnimalEmbedding.id,
            AnimalEmbedding.is_reference,
            AnimalEmbedding.source_type,
            AnimalEmbedding.location_name,
            AnimalEmbedding.observed_at,
            AnimalEmbedding.created_at,
        )
        .where(AnimalEmbedding.animal_identity_id.in_(identity_ids))
        .order_by(AnimalEmbedding.observed_at.desc(), AnimalEmbedding.created_at.desc())
    ).all()

    result: dict[uuid.UUID, dict[str, Any]] = {}
    for ident_id, emb_id, is_ref, raw_source, loc_name, _obs_at, _created_at in rows:
        if ident_id is None:
            continue
        entry = result.setdefault(
            ident_id,
            {
                "primary_embedding_id": None,
                "primary_is_ref": False,
                "source_counts": {},
                "total_detection_events": 0,
                "last_location": None,
            },
        )
        src = _normalize_source_type(raw_source)
        entry["source_counts"][src] = entry["source_counts"].get(src, 0) + 1
        entry["total_detection_events"] += 1
        if entry["last_location"] is None and loc_name and loc_name.strip():
            entry["last_location"] = loc_name.strip()
        if entry["primary_embedding_id"] is None or (is_ref and not entry["primary_is_ref"]):
            entry["primary_embedding_id"] = emb_id
            entry["primary_is_ref"] = bool(is_ref)

    for entry in result.values():
        counts = entry["source_counts"]
        entry["detection_sources"] = [s for s in _SOURCE_ORDER if counts.get(s, 0) > 0]

    return result


def _resolve_animal_codes_for_matches(
    db: Session, matches: list[ReidMatch]
) -> dict[uuid.UUID, str]:
    ids: set[uuid.UUID] = set()
    for m in matches:
        if m.matched_animal_id:
            ids.add(m.matched_animal_id)
        if m.suggested_animal_id:
            ids.add(m.suggested_animal_id)
    if not ids:
        return {}
    rows = db.execute(
        select(AnimalIdentity.id, AnimalIdentity.animal_code).where(
            AnimalIdentity.id.in_(list(ids))
        )
    ).all()
    return {row[0]: row[1] for row in rows}


def _build_unified_detection_history(
    db: Session,
    *,
    embeddings: list[AnimalEmbedding],
    matches: list[ReidMatch],
    api_prefix: str,
) -> list[UnifiedDetectionHistoryItem]:
    """Builds a unified chronological detection timeline across Image, Video, and Live CCTV."""
    if not embeddings:
        return []

    match_by_emb_id: dict[uuid.UUID, ReidMatch] = {}
    for m in matches:
        if m.embedding_id and m.embedding_id not in match_by_emb_id:
            match_by_emb_id[m.embedding_id] = m

    det_ids = {e.detection_id for e in embeddings if e.detection_id}
    video_job_ids = {e.video_job_id for e in embeddings if e.video_job_id}
    video_event_ids = {e.video_event_id for e in embeddings if e.video_event_id}
    cctv_event_ids = {e.cctv_event_id for e in embeddings if e.cctv_event_id}
    cctv_camera_ids = {e.cctv_camera_id for e in embeddings if e.cctv_camera_id}

    det_map: dict[uuid.UUID, AnimalDetection] = {}
    if det_ids:
        for row in db.execute(select(AnimalDetection).where(AnimalDetection.id.in_(det_ids))).scalars().all():
            det_map[row.id] = row

    vjob_map: dict[uuid.UUID, VideoDetectionJob] = {}
    if video_job_ids:
        for row in db.execute(select(VideoDetectionJob).where(VideoDetectionJob.id.in_(video_job_ids))).scalars().all():
            vjob_map[row.id] = row

    vev_map: dict[uuid.UUID, VideoDetectionEvent] = {}
    if video_event_ids:
        for row in db.execute(select(VideoDetectionEvent).where(VideoDetectionEvent.id.in_(video_event_ids))).scalars().all():
            vev_map[row.id] = row

    cev_map: dict[uuid.UUID, CctvDetectionEvent] = {}
    if cctv_event_ids:
        for row in db.execute(select(CctvDetectionEvent).where(CctvDetectionEvent.id.in_(cctv_event_ids))).scalars().all():
            cev_map[row.id] = row
            cctv_camera_ids.add(row.cctv_camera_id)

    ccam_map: dict[uuid.UUID, CctvCamera] = {}
    if cctv_camera_ids:
        for row in db.execute(select(CctvCamera).where(CctvCamera.id.in_(cctv_camera_ids))).scalars().all():
            ccam_map[row.id] = row

    history: list[UnifiedDetectionHistoryItem] = []
    for emb in embeddings:
        src = _normalize_source_type(getattr(emb, "source_type", "image"))
        m = match_by_emb_id.get(emb.id)
        observed_at = _ensure_utc_dt(emb.observed_at or (m.observed_at if m else None) or emb.created_at)
        crop_url = f"{api_prefix}/animal-intelligence/crops/{emb.id}/image"

        confidence: float | None = None
        location_name = emb.location_name
        latitude = emb.latitude
        longitude = emb.longitude
        camera_name: str | None = None
        video_filename: str | None = None
        video_timestamp_seconds: float | None = None
        source_media_url: str | None = None
        thumbnail_url: str | None = None

        if src == "image":
            det = det_map.get(emb.detection_id) if emb.detection_id else None
            if det is not None:
                confidence = det.primary_confidence
                for det_item in det.detections or []:
                    if int(det_item.get("index", 0)) == emb.detection_item_index:
                        item_conf = det_item.get("species_confidence") or det_item.get("detector_confidence")
                        if item_conf is not None:
                            confidence = float(item_conf)
                        break
                location_name = location_name or det.location_name
                latitude = latitude if latitude is not None else det.latitude
                longitude = longitude if longitude is not None else det.longitude
                source_media_url = f"{api_prefix}/detections/{det.id}/image"
                thumbnail_url = source_media_url
        elif src == "video":
            vjob = vjob_map.get(emb.video_job_id) if emb.video_job_id else None
            vev = vev_map.get(emb.video_event_id) if emb.video_event_id else None
            if vjob is not None:
                video_filename = vjob.source_filename
                location_name = location_name or vjob.location_name
                latitude = latitude if latitude is not None else vjob.latitude
                longitude = longitude if longitude is not None else vjob.longitude
                if vjob.processed_video_object_key and vjob.status == "completed":
                    source_media_url = f"{api_prefix}/detections/videos/{vjob.id}/video?variant=processed"
                else:
                    source_media_url = f"{api_prefix}/detections/videos/{vjob.id}/video?variant=source"
                if vjob.thumbnail_object_key:
                    thumbnail_url = f"{api_prefix}/detections/videos/{vjob.id}/thumbnail"
                for tr in vjob.tracks_summary or []:
                    if emb.track_id is not None and int(tr.get("track_id", -1)) == int(emb.track_id):
                        if tr.get("max_confidence") is not None:
                            confidence = float(tr["max_confidence"])
                        if tr.get("best_timestamp_seconds") is not None:
                            video_timestamp_seconds = float(tr["best_timestamp_seconds"])
                        break
            if vev is not None:
                confidence = confidence if confidence is not None else float(vev.species_confidence)
                video_timestamp_seconds = (
                    video_timestamp_seconds
                    if video_timestamp_seconds is not None
                    else float(vev.timestamp_seconds)
                )
        elif src == "cctv":
            cev = cev_map.get(emb.cctv_event_id) if emb.cctv_event_id else None
            cam_id = emb.cctv_camera_id or (cev.cctv_camera_id if cev else None)
            ccam = ccam_map.get(cam_id) if cam_id else None
            if ccam is not None:
                camera_name = f"{ccam.name} ({ccam.camera_code})"
                location_name = location_name or ccam.location_name
                latitude = latitude if latitude is not None else float(ccam.latitude)
                longitude = longitude if longitude is not None else float(ccam.longitude)
            if cev is not None:
                confidence = float(cev.species_confidence)
                location_name = location_name or cev.location_name
                latitude = latitude if latitude is not None else float(cev.latitude)
                longitude = longitude if longitude is not None else float(cev.longitude)
                if cev.snapshot_object_key:
                    source_media_url = f"{api_prefix}/cctv/events/{cev.id}/snapshot"
                    thumbnail_url = source_media_url

        history.append(
            UnifiedDetectionHistoryItem(
                id=str(emb.id),
                source_type=src,
                observed_at=observed_at,
                species=emb.species,
                confidence=round(float(confidence), 4) if confidence is not None else None,
                location_name=location_name,
                latitude=latitude,
                longitude=longitude,
                camera_name=camera_name,
                video_filename=video_filename,
                track_id=emb.track_id,
                video_timestamp_seconds=video_timestamp_seconds,
                detection_id=emb.detection_id,
                video_job_id=emb.video_job_id,
                video_event_id=emb.video_event_id,
                cctv_camera_id=emb.cctv_camera_id or (cev_map[emb.cctv_event_id].cctv_camera_id if emb.cctv_event_id in cev_map else None),
                cctv_event_id=emb.cctv_event_id,
                reid_match_id=m.id if m else None,
                reid_decision=m.decision if m else None,
                review_status=m.review_status if m else None,
                similarity_score=m.similarity_score if m else None,
                crop_image_url=crop_url,
                source_media_url=source_media_url,
                thumbnail_url=thumbnail_url or crop_url,
            )
        )

    history.sort(key=lambda item: item.observed_at, reverse=True)
    return history


def _has_valid_registry_presence_clause():
    """SQL predicate retaining confirmed identities and any identity with valid detection or operational records.

    Excludes empty unconfirmed/provisional identities (0 embeddings, 0 sightings, 0 alerts,
    0 video/CCTV/IoT events) from the Unified Animal Registry list without mutating DB rows.
    """
    return or_(
        func.lower(AnimalIdentity.verification_status).in_(CONFIRMED_VERIFICATION_STATUSES),
        exists(
            select(1).where(AnimalEmbedding.animal_identity_id == AnimalIdentity.id)
        ),
        exists(
            select(1).where(Sighting.animal_identity_id == AnimalIdentity.id)
        ),
        exists(
            select(1).where(Alert.animal_identity_id == AnimalIdentity.id)
        ),
        exists(
            select(1).where(CctvDetectionEvent.animal_identity_id == AnimalIdentity.id)
        ),
        exists(
            select(1).where(VideoDetectionEvent.animal_identity_id == AnimalIdentity.id)
        ),
        exists(
            select(1).where(IotEventRecord.animal_identity_id == AnimalIdentity.id)
        ),
    )


def _resolve_identity_delete_permissions(
    db: Session,
    identities: list[AnimalIdentity],
    principal: AuthenticatedPrincipal,
) -> dict[uuid.UUID, bool]:
    """Batch-resolves can_delete for Unified Animal Registry cards without N+1 queries."""
    if not identities:
        return {}
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return {item.id: True for item in identities}
    if principal.user_id is None:
        return {item.id: False for item in identities}

    ident_ids = [item.id for item in identities]
    embs = list(
        db.execute(
            select(
                AnimalEmbedding.animal_identity_id,
                AnimalEmbedding.detection_id,
                AnimalEmbedding.video_job_id,
            ).where(AnimalEmbedding.animal_identity_id.in_(ident_ids))
        ).all()
    )
    det_ids = {det_id for _, det_id, _ in embs if det_id is not None}
    job_ids = {job_id for _, _, job_id in embs if job_id is not None}

    det_owners: dict[uuid.UUID, uuid.UUID | None] = {}
    if det_ids:
        for row_id, owner_id in db.execute(
            select(AnimalDetection.id, AnimalDetection.uploaded_by_user_id).where(
                AnimalDetection.id.in_(list(det_ids))
            )
        ).all():
            det_owners[row_id] = owner_id

    job_owners: dict[uuid.UUID, uuid.UUID | None] = {}
    if job_ids:
        for row_id, owner_id in db.execute(
            select(VideoDetectionJob.id, VideoDetectionJob.uploaded_by_user_id).where(
                VideoDetectionJob.id.in_(list(job_ids))
            )
        ).all():
            job_owners[row_id] = owner_id

    embs_by_ident: dict[uuid.UUID, list[tuple[uuid.UUID | None, uuid.UUID | None]]] = {}
    for ident_id, det_id, job_id in embs:
        if ident_id is not None:
            embs_by_ident.setdefault(ident_id, []).append((det_id, job_id))

    perms: dict[uuid.UUID, bool] = {}
    for item in identities:
        item_embs = embs_by_ident.get(item.id) or []
        if not item_embs:
            perms[item.id] = False
            continue
        allowed = True
        for det_id, job_id in item_embs:
            owned_det = det_id is not None and det_owners.get(det_id) == principal.user_id
            owned_job = job_id is not None and job_owners.get(job_id) == principal.user_id
            if not (owned_det or owned_job):
                allowed = False
                break
        perms[item.id] = allowed
    return perms


@router.get(
    "/animals",
    response_model=PaginatedResponse[AnimalIdentitySummaryResponse],
)
def list_animal_identities(
    response: Response,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    species: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    verification_status: str | None = Query(default=None),
    source: str | None = Query(default=None),
    location: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    include_merged: bool = Query(default=False),
    search: str | None = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[AnimalIdentitySummaryResponse]:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    stmt = select(AnimalIdentity)
    if status_filter and status_filter != "All":
        stmt = stmt.where(AnimalIdentity.status == status_filter)
    elif not include_merged:
        stmt = stmt.where(AnimalIdentity.status != "merged")

    if status_filter != "merged" and not include_merged:
        stmt = stmt.where(_has_valid_registry_presence_clause())

    if species and species != "All":
        stmt = stmt.where(AnimalIdentity.species.ilike(f"%{species.strip()}%"))
    if verification_status and verification_status != "All":
        stmt = stmt.where(AnimalIdentity.verification_status == verification_status)
    if source and source != "All":
        src_norm = _normalize_source_type(source)
        stmt = stmt.where(
            exists(
                select(1).where(
                    AnimalEmbedding.animal_identity_id == AnimalIdentity.id,
                    AnimalEmbedding.source_type == src_norm,
                )
            )
        )
    if location and location.strip():
        loc_q = f"%{location.strip()}%"
        stmt = stmt.where(
            exists(
                select(1).where(
                    AnimalEmbedding.animal_identity_id == AnimalIdentity.id,
                    AnimalEmbedding.location_name.ilike(loc_q),
                )
            )
        )
    if date_from is not None:
        df_utc = _ensure_utc_dt(date_from)
        stmt = stmt.where(AnimalIdentity.last_seen_at >= df_utc)
    if date_to is not None:
        dt_utc = _ensure_utc_dt(date_to)
        stmt = stmt.where(AnimalIdentity.first_seen_at <= dt_utc)

    if search and search.strip():
        q = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                AnimalIdentity.animal_code.ilike(q),
                AnimalIdentity.species.ilike(q),
                AnimalIdentity.scientific_name.ilike(q),
                AnimalIdentity.notes.ilike(q),
                exists(
                    select(1).where(
                        AnimalEmbedding.animal_identity_id == AnimalIdentity.id,
                        AnimalEmbedding.location_name.ilike(q),
                    )
                ),
            )
        )
    stmt = stmt.order_by(AnimalIdentity.last_seen_at.desc(), AnimalIdentity.created_at.desc())
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    api_prefix = settings.api_v1_prefix.rstrip("/")
    aggregates_map = _resolve_identity_aggregates(db, [item.id for item in items])
    delete_perms = _resolve_identity_delete_permissions(db, items, principal)
    return PaginatedResponse[AnimalIdentitySummaryResponse](
        items=[
            _identity_to_summary(
                item,
                api_prefix,
                (aggregates_map.get(item.id) or {}).get("primary_embedding_id"),
                aggregates_map.get(item.id),
                can_delete=delete_perms.get(item.id, False),
            )
            for item in items
        ],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.post("/animals/merge", response_model=AnimalMergeResponse)
def merge_duplicate_animal_identities(
    payload: AnimalMergeRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    db: Session = Depends(get_db),
) -> AnimalMergeResponse:
    """Authorized non-destructive merge of a duplicate AnimalIdentity into a canonical identity."""
    try:
        result = merge_animal_identities(
            db,
            source_identity_id=payload.source_animal_id,
            target_identity_id=payload.target_animal_id,
            reviewed_by=principal.audit_label,
            reason=payload.reason,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    db.commit()
    logger.info(
        "Merged animal identity %s -> %s by %s counts=%s",
        result["source_animal_code"],
        result["target_animal_code"],
        principal.audit_label,
        result["reassigned_counts"],
    )
    return AnimalMergeResponse(**result)


@router.get(
    "/animals/{animal_id}",
    response_model=AnimalIdentityDetailResponse,
)
def get_animal_identity(
    animal_id: uuid.UUID,
    response: Response,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AnimalIdentityDetailResponse:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    identity = db.get(AnimalIdentity, animal_id)
    if not identity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Animal identity not found.",
        )

    api_prefix = settings.api_v1_prefix.rstrip("/")
    embeddings = list(
        db.execute(
            select(AnimalEmbedding)
            .where(AnimalEmbedding.animal_identity_id == animal_id)
            .order_by(AnimalEmbedding.observed_at.desc(), AnimalEmbedding.created_at.desc())
        )
        .scalars()
        .all()
    )
    matches = list(
        db.execute(
            select(ReidMatch)
            .where(
                or_(
                    ReidMatch.matched_animal_id == animal_id,
                    ReidMatch.suggested_animal_id == animal_id,
                )
            )
            .order_by(ReidMatch.observed_at.desc(), ReidMatch.created_at.desc())
        )
        .scalars()
        .all()
    )
    match_ids = [m.id for m in matches]
    logs_stmt = select(IdentityReviewLog).where(
        or_(
            IdentityReviewLog.animal_identity_id == animal_id,
            IdentityReviewLog.previous_animal_id == animal_id,
            IdentityReviewLog.match_id.in_(match_ids) if match_ids else False,
        )
    ).order_by(IdentityReviewLog.reviewed_at.desc())
    review_logs = list(db.execute(logs_stmt).scalars().all())

    merged_from_codes = list(
        db.execute(
            select(AnimalIdentity.animal_code)
            .where(AnimalIdentity.merged_into_identity_id == animal_id)
            .order_by(AnimalIdentity.animal_code.asc())
        )
        .scalars()
        .all()
    )

    aggregates_map = _resolve_identity_aggregates(db, [animal_id])
    agg = aggregates_map.get(animal_id)
    primary_emb_id = (agg or {}).get("primary_embedding_id") or (embeddings[0].id if embeddings else None)
    summary = _identity_to_summary(
        identity,
        api_prefix,
        primary_emb_id,
        agg,
        can_delete=can_delete_animal_identity(db, identity, principal),
    )
    code_by_id = _resolve_animal_codes_for_matches(db, matches)
    detection_history = _build_unified_detection_history(
        db,
        embeddings=embeddings,
        matches=matches,
        api_prefix=api_prefix,
    )

    return AnimalIdentityDetailResponse(
        **summary.model_dump(),
        images=[_embedding_to_response(emb, api_prefix=api_prefix) for emb in embeddings],
        matches=[
            _match_to_response(m, api_prefix=api_prefix, code_by_id=code_by_id)
            for m in matches
        ],
        review_logs=[IdentityReviewLogResponse.model_validate(log) for log in review_logs],
        detection_history=detection_history,
        merged_from_codes=merged_from_codes,
    )


@router.delete(
    "/animals/{animal_id}",
    response_model=AnimalIdentityDeleteResponse,
)
def delete_animal_identity_record(
    animal_id: uuid.UUID,
    response: Response,
    reason: str | None = Query(default=None, max_length=255),
    expected_animal_code: str | None = Query(default=None, max_length=32),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> AnimalIdentityDeleteResponse:
    """Validates dependencies and permanently deletes an AnimalIdentity and its exclusive records.

    Blocks with 409 Conflict when protected operational/confirmed references exist or when
    `expected_animal_code` does not match the target database UUID.
    """
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    try:
        res = delete_animal_identity_permanently(
            db,
            animal_id=animal_id,
            principal=principal,
            storage=storage,
            settings=settings,
            reason=reason,
            expected_animal_code=expected_animal_code,
        )
    except MediaCleanupPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except (AnimalIdentityDeleteBlockedError, ActiveVideoJobConflictError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception:
        logger.exception("Failed to permanently delete animal identity id=%s", animal_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete animal identity. Database changes were rolled back.",
        )

    return AnimalIdentityDeleteResponse(
        status="already_deleted" if res.status == "already_deleted" else "deleted",
        id=res.id,
        animal_code=res.animal_code,
        species=res.species,
        records_deleted=res.records_deleted,
        source_detections_deleted=res.source_detections_deleted,
        reid_records_deleted=res.reid_records_deleted,
        storage_objects_cleaned=res.storage_objects_cleaned,
        storage_objects_preserved=res.storage_objects_preserved,
        storage_cleanup_failed=res.storage_cleanup_failed,
        storage_preserved_reason=res.storage_preserved_reason,
        deleted_at=res.deleted_at,
        deleted_by=res.deleted_by,
    )


@router.delete(
    "/animals/{animal_id}/history/{history_item_id}",
    response_model=AnimalHistoryDeleteResponse,
)
def delete_animal_history_record(
    animal_id: uuid.UUID,
    history_item_id: uuid.UUID,
    reason: str | None = Query(default=None, max_length=255),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> AnimalHistoryDeleteResponse:
    """Permanently deletes a single detection history record for an animal profile without deleting the animal identity."""
    try:
        res = delete_animal_history_items(
            db,
            animal_id=animal_id,
            history_item_ids=[history_item_id],
            clear_all=False,
            principal=principal,
            storage=storage,
            settings=settings,
            reason=reason,
            require_exact_match=True,
        )
    except MediaCleanupNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MediaCleanupPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ActiveVideoJobConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception:
        logger.exception(
            "Failed to delete detection history item=%s for animal=%s",
            history_item_id,
            animal_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete detection history record. Database changes were rolled back.",
        )

    return AnimalHistoryDeleteResponse(
        status="deleted",
        animal_id=res.animal_id,
        animal_code=res.animal_code,
        history_item_id=history_item_id,
        preserved_identity=res.preserved_identity,
        identity_removed=res.identity_removed,
        remaining_history_count=res.remaining_history_count,
        updated_reference_image_count=res.updated_reference_image_count,
        updated_total_sightings=res.updated_total_sightings,
        storage_objects_cleaned=res.storage_objects_cleaned,
        storage_objects_preserved=res.storage_objects_preserved,
        storage_cleanup_failed=res.storage_cleanup_failed,
        deleted_at=res.deleted_at,
        deleted_by=res.deleted_by,
    )


@router.post(
    "/animals/{animal_id}/history/clear",
    response_model=AnimalHistoryClearResponse,
)
def clear_animal_history_records(
    animal_id: uuid.UUID,
    payload: AnimalHistoryClearRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> AnimalHistoryClearResponse:
    """Clears selected or all detection history records for an animal profile while preserving the AnimalIdentity."""
    if not payload.clear_all and not payload.history_item_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Select at least one detection history record or set clear_all=true.",
        )

    try:
        res = delete_animal_history_items(
            db,
            animal_id=animal_id,
            history_item_ids=payload.history_item_ids,
            clear_all=payload.clear_all,
            source_type=payload.source_type,
            principal=principal,
            storage=storage,
            settings=settings,
            reason=payload.reason,
            require_exact_match=False,
        )
    except MediaCleanupNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except MediaCleanupPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ActiveVideoJobConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception:
        logger.exception("Failed to clear detection history for animal=%s", animal_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to clear detection history. Database changes were rolled back.",
        )

    return AnimalHistoryClearResponse(
        status="cleared",
        animal_id=res.animal_id,
        animal_code=res.animal_code,
        cleared_count=res.cleared_count,
        skipped_unauthorized_count=res.skipped_unauthorized_count,
        preserved_identity=res.preserved_identity,
        identity_removed=res.identity_removed,
        remaining_history_count=res.remaining_history_count,
        updated_reference_image_count=res.updated_reference_image_count,
        updated_total_sightings=res.updated_total_sightings,
        storage_objects_cleaned=res.storage_objects_cleaned,
        storage_objects_preserved=res.storage_objects_preserved,
        storage_cleanup_failed=res.storage_cleanup_failed,
        deleted_at=res.deleted_at,
        deleted_by=res.deleted_by,
    )


@router.get(
    "/animals/{animal_id}/sightings",
    response_model=PaginatedResponse[SightingResponse],
    dependencies=[Depends(require_roles("operator"))],
)
def get_animal_identity_sightings(
    animal_id: uuid.UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedResponse[SightingResponse]:
    identity = db.get(AnimalIdentity, animal_id)
    if not identity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Animal identity not found.",
        )
    stmt = (
        select(Sighting)
        .where(Sighting.animal_identity_id == animal_id)
        .order_by(Sighting.timestamp.desc(), Sighting.created_at.desc())
    )
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[SightingResponse](
        items=[SightingResponse.model_validate(item) for item in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get(
    "/animals/{animal_id}/images",
    response_model=PaginatedResponse[AnimalEmbeddingImageResponse],
    dependencies=[Depends(require_roles("operator"))],
)
def get_animal_identity_images(
    animal_id: uuid.UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[AnimalEmbeddingImageResponse]:
    identity = db.get(AnimalIdentity, animal_id)
    if not identity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Animal identity not found.",
        )
    stmt = (
        select(AnimalEmbedding)
        .where(AnimalEmbedding.animal_identity_id == animal_id)
        .order_by(AnimalEmbedding.observed_at.desc(), AnimalEmbedding.created_at.desc())
    )
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    api_prefix = settings.api_v1_prefix.rstrip("/")
    return PaginatedResponse[AnimalEmbeddingImageResponse](
        items=[_embedding_to_response(emb, api_prefix=api_prefix) for emb in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


def _resolve_match_delete_permissions(
    db: Session,
    matches: list[ReidMatch],
    principal: AuthenticatedPrincipal,
) -> dict[uuid.UUID, bool]:
    """Batch-resolves can_delete for Re-ID match list responses without N+1 queries."""
    if not matches:
        return {}
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return {m.id: True for m in matches}
    if principal.user_id is None:
        return {m.id: False for m in matches}

    det_ids = {m.detection_id for m in matches if m.detection_id is not None}
    job_ids = {m.video_job_id for m in matches if m.video_job_id is not None}

    det_owners: dict[uuid.UUID, uuid.UUID | None] = {}
    if det_ids:
        for row_id, owner_id in db.execute(
            select(AnimalDetection.id, AnimalDetection.uploaded_by_user_id).where(
                AnimalDetection.id.in_(list(det_ids))
            )
        ).all():
            det_owners[row_id] = owner_id

    job_owners: dict[uuid.UUID, uuid.UUID | None] = {}
    if job_ids:
        for row_id, owner_id in db.execute(
            select(VideoDetectionJob.id, VideoDetectionJob.uploaded_by_user_id).where(
                VideoDetectionJob.id.in_(list(job_ids))
            )
        ).all():
            job_owners[row_id] = owner_id

    perms: dict[uuid.UUID, bool] = {}
    for m in matches:
        allowed = False
        if m.detection_id is not None and det_owners.get(m.detection_id) == principal.user_id:
            allowed = True
        elif m.video_job_id is not None and job_owners.get(m.video_job_id) == principal.user_id:
            allowed = True
        perms[m.id] = allowed
    return perms


@router.get(
    "/matches",
    response_model=PaginatedResponse[ReidMatchResponse],
)
def list_reid_matches(
    response: Response,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    decision: str | None = Query(default=None),
    review_status: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    species: str | None = Query(default=None),
    animal_identity_id: uuid.UUID | None = Query(default=None),
    needs_review_only: bool = Query(default=False),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[ReidMatchResponse]:
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    stmt = select(ReidMatch)
    if decision and decision != "All":
        stmt = stmt.where(ReidMatch.decision == decision)
    if review_status and review_status != "All":
        stmt = stmt.where(ReidMatch.review_status == review_status)
    if source_type and source_type != "All":
        stmt = stmt.where(ReidMatch.source_type == _normalize_source_type(source_type))
    if needs_review_only:
        stmt = stmt.where(
            or_(
                ReidMatch.decision == "needs_review",
                ReidMatch.review_status == "pending_review",
            )
        )
    if species and species != "All":
        stmt = stmt.where(ReidMatch.species.ilike(f"%{species.strip()}%"))
    if animal_identity_id is not None:
        stmt = stmt.where(
            or_(
                ReidMatch.matched_animal_id == animal_identity_id,
                ReidMatch.suggested_animal_id == animal_identity_id,
            )
        )
    stmt = stmt.order_by(ReidMatch.observed_at.desc(), ReidMatch.created_at.desc())
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    api_prefix = settings.api_v1_prefix.rstrip("/")
    code_by_id = _resolve_animal_codes_for_matches(db, items)
    delete_perms = _resolve_match_delete_permissions(db, items, principal)
    return PaginatedResponse[ReidMatchResponse](
        items=[
            _match_to_response(
                m,
                api_prefix=api_prefix,
                code_by_id=code_by_id,
                can_delete=delete_perms.get(m.id, False),
            )
            for m in items
        ],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.delete(
    "/matches/{match_id}",
    response_model=ReidMatchDeleteResponse,
)
def delete_reid_match_record(
    match_id: uuid.UUID,
    response: Response,
    reason: str | None = Query(default=None, max_length=255),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> ReidMatchDeleteResponse:
    """Permanently deletes an individual detection/review record and its exclusively owned media.

    - For uploaded image detections without sibling detections, deletes the AnimalDetection row and
      exclusively owned original image + crop.
    - For video-derived detections, removes only the detection match/embedding and its exclusive crop
      while preserving the original video job and other tracks.
    - Removes empty unreferenced provisional AnimalIdentity rows while preserving confirmed/referenced ones.
    - Idempotent: returns status='already_deleted' if already removed.
    """
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    try:
        res = delete_reid_match_permanently(
            db,
            match_id=match_id,
            principal=principal,
            storage=storage,
            settings=settings,
            reason=reason,
        )
    except MediaCleanupPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except ActiveVideoJobConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception:
        logger.exception("Failed to permanently delete Re-ID match id=%s", match_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete detection record. Database changes were rolled back.",
        )

    return ReidMatchDeleteResponse(
        status="already_deleted" if res.status == "already_deleted" else "deleted",
        id=res.id,
        source_type=res.source_type,
        species=res.species,
        deleted_source_detection=res.deleted_source_detection,
        records_deleted=res.records_deleted,
        reid_records_deleted=res.reid_records_deleted,
        affected_identity_ids=res.affected_identity_ids,
        removed_identity_ids=res.removed_identity_ids,
        preserved_identity=res.preserved_identity,
        identity_removed=res.identity_removed,
        storage_objects_cleaned=res.storage_objects_cleaned,
        storage_objects_preserved=res.storage_objects_preserved,
        storage_cleanup_failed=res.storage_cleanup_failed,
        storage_preserved_reason=res.storage_preserved_reason,
        deleted_at=res.deleted_at,
        deleted_by=res.deleted_by,
    )


@router.post("/matches/{match_id}/review", response_model=ReidMatchResponse)
def review_reid_match(
    match_id: uuid.UUID,
    payload: ReidReviewRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ReidMatchResponse:
    match = db.get(ReidMatch, match_id)
    if not match:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Re-ID match record not found.",
        )

    try:
        updated = apply_manual_review(
            db,
            match=match,
            action=payload.action,
            reviewed_by=principal.audit_label,
            reason=payload.reason,
            target_animal_identity_id=payload.target_animal_identity_id,
            create_new_identity=payload.create_new_identity,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    db.commit()
    db.refresh(updated)
    api_prefix = settings.api_v1_prefix.rstrip("/")
    code_by_id = _resolve_animal_codes_for_matches(db, [updated])
    return _match_to_response(updated, api_prefix=api_prefix, code_by_id=code_by_id, can_delete=True)


@router.get("/crops/{embedding_id}/image", dependencies=[Depends(require_roles("operator"))])
def get_animal_crop_image(
    embedding_id: uuid.UUID,
    db: Session = Depends(get_db),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> Response:
    emb = db.get(AnimalEmbedding, embedding_id)
    if not emb:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Animal crop embedding record not found.",
        )
    try:
        data = storage.get_bytes(emb.crop_object_key)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored animal crop JPEG could not be located.",
        ) from exc
    except Exception as exc:
        if type(exc).__name__ == "ObjectStorageError":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Object storage is temporarily unavailable.",
            ) from exc
        raise

    return Response(
        content=data,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, no-cache",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get(
    "/alert-rules",
    response_model=PaginatedResponse[AlertRuleResponse],
    dependencies=[Depends(require_roles("operator"))],
)
def list_alert_rules(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    enabled: bool | None = Query(default=None),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AlertRuleResponse]:
    stmt = select(AlertRule)
    if enabled is not None:
        stmt = stmt.where(AlertRule.enabled.is_(enabled))
    stmt = stmt.order_by(AlertRule.created_at.desc())
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[AlertRuleResponse](
        items=[AlertRuleResponse.model_validate(r) for r in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.post(
    "/alert-rules",
    response_model=AlertRuleResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_roles("admin"))],
)
def create_alert_rule(
    payload: AlertRuleCreate,
    db: Session = Depends(get_db),
) -> AlertRuleResponse:
    existing = db.execute(
        select(AlertRule).where(func.lower(AlertRule.name) == payload.name.strip().lower())
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"An alert rule named '{payload.name}' already exists.",
        )

    rule = AlertRule(
        name=payload.name.strip(),
        species_filter=payload.species_filter.strip() if payload.species_filter else None,
        risk_level=payload.risk_level,
        village_id=payload.village_id,
        zone_name=payload.zone_name.strip() if payload.zone_name else None,
        min_repeat_count=payload.min_repeat_count,
        time_window_minutes=payload.time_window_minutes,
        min_species_confidence=payload.min_species_confidence,
        enabled=payload.enabled,
        auto_notify_officer=payload.auto_notify_officer,
        auto_dispatch_iot_boundary=payload.auto_dispatch_iot_boundary,
        description=payload.description.strip() if payload.description else None,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return AlertRuleResponse.model_validate(rule)


@router.patch(
    "/alert-rules/{rule_id}",
    response_model=AlertRuleResponse,
    dependencies=[Depends(require_roles("admin"))],
)
def update_alert_rule(
    rule_id: uuid.UUID,
    payload: AlertRuleUpdate,
    db: Session = Depends(get_db),
) -> AlertRuleResponse:
    rule = db.get(AlertRule, rule_id)
    if not rule:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert rule not found.",
        )
    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if isinstance(value, str):
            value = value.strip() or None
        setattr(rule, field, value)
    db.commit()
    db.refresh(rule)
    return AlertRuleResponse.model_validate(rule)


@router.delete("/alert-rules/{rule_id}", dependencies=[Depends(require_roles("admin"))])
def delete_alert_rule(
    rule_id: uuid.UUID,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    rule = db.get(AlertRule, rule_id)
    if not rule:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert rule not found.",
        )
    db.delete(rule)
    db.commit()
    return {"status": "deleted", "id": str(rule_id)}


@router.get(
    "/officers",
    response_model=PaginatedResponse[ForestOfficerResponse],
    dependencies=[Depends(require_roles("operator"))],
)
def list_forest_officers(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    on_duty: bool | None = Query(default=None),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ForestOfficerResponse]:
    stmt = select(ForestOfficer)
    if on_duty is not None:
        stmt = stmt.where(ForestOfficer.on_duty.is_(on_duty))
    stmt = stmt.order_by(ForestOfficer.on_duty.desc(), ForestOfficer.name.asc())
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[ForestOfficerResponse](
        items=[ForestOfficerResponse.model_validate(o) for o in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get(
    "/deliveries",
    response_model=PaginatedResponse[AlertDeliveryAttemptResponse],
    dependencies=[Depends(require_roles("operator"))],
)
def list_alert_delivery_attempts(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    alert_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AlertDeliveryAttemptResponse]:
    stmt = select(AlertDeliveryAttempt)
    if alert_id is not None:
        stmt = stmt.where(AlertDeliveryAttempt.alert_id == alert_id)
    stmt = stmt.order_by(AlertDeliveryAttempt.attempted_at.desc())
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[AlertDeliveryAttemptResponse](
        items=[AlertDeliveryAttemptResponse.model_validate(d) for d in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get(
    "/animals/{animal_id}/movement",
    response_model=IndividualAnimalMovementResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_animal_movement_intelligence(
    animal_id: uuid.UUID,
    response: Response,
    source: str | None = Query(default=None, description="image, video, cctv, field, or All"),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    include_provisional: bool = Query(default=True),
    min_lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    max_lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    min_lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    max_lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> IndividualAnimalMovementResponse:
    """Returns confirmed movement timeline, inferred displacement trajectory, and separate provisional layer."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    api_prefix = settings.api_v1_prefix.rstrip("/")
    payload = get_individual_animal_movement(
        db,
        animal_id=animal_id,
        api_prefix=api_prefix,
        source_filter=source,
        date_from=date_from,
        date_to=date_to,
        include_provisional=include_provisional,
        min_lat=min_lat,
        max_lat=max_lat,
        min_lng=min_lng,
        max_lng=max_lng,
        page=page,
        page_size=page_size,
    )
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Animal identity not found.",
        )
    return IndividualAnimalMovementResponse(**payload)


@router.get(
    "/movement/observations",
    response_model=MovementObservationsPageResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_movement_observations_list(
    response: Response,
    animal_id: uuid.UUID | None = Query(default=None),
    species: str | None = Query(default=None),
    source: str | None = Query(default=None),
    confidence_category: Literal["confirmed", "provisional", "All"] | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    min_lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    max_lat: float | None = Query(default=None, ge=-90.0, le=90.0),
    min_lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    max_lng: float | None = Query(default=None, ge=-180.0, le=180.0),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MovementObservationsPageResponse:
    """Returns paginated movement observations filtered by animal, species, source, date, and bounding box."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    api_prefix = settings.api_v1_prefix.rstrip("/")
    payload = list_movement_observations(
        db,
        api_prefix=api_prefix,
        animal_id=animal_id,
        species=species,
        source_type=source,
        confidence_category=confidence_category,
        date_from=date_from,
        date_to=date_to,
        min_lat=min_lat,
        max_lat=max_lat,
        min_lng=min_lng,
        max_lng=max_lng,
        page=page,
        page_size=page_size,
    )
    return MovementObservationsPageResponse(**payload)


@router.get(
    "/taxonomy/taxa",
    response_model=TaxonReferenceListResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def list_supported_reference_taxa(
    search: str | None = Query(default=None),
    family: str | None = Query(default=None),
) -> TaxonReferenceListResponse:
    """Returns canonical reference wildlife taxonomy entries supported by WICPS classification."""
    registry = get_taxonomy_registry()
    records = registry.list_reference_taxa()
    q = (search or "").strip().lower()
    fam_q = (family or "").strip().lower()
    filtered = []
    for item in records:
        if fam_q and fam_q != "all":
            item_fam = str(item.get("hierarchy", {}).get("family") or item.get("species_family") or "").lower()
            if fam_q not in item_fam and fam_q != str(item.get("species_family") or "").lower():
                continue
        if q:
            haystack = " ".join(
                [
                    str(item.get("common_name") or ""),
                    str(item.get("scientific_name") or ""),
                    str(item.get("species_family") or ""),
                    " ".join(str(a) for a in (item.get("aliases") or [])),
                    " ".join(str(v) for v in (item.get("hierarchy") or {}).values() if v),
                ]
            ).lower()
            if q not in haystack:
                continue
        filtered.append(
            TaxonReferenceItem(
                taxonomy_id=item["taxonomy_id"],
                scientific_name=item["scientific_name"],
                common_name=item["common_name"],
                taxonomic_rank=item["taxonomic_rank"],
                hierarchy=dict(item.get("hierarchy") or {}),
                species_family=item.get("species_family"),
                aliases=list(item.get("aliases") or []),
            )
        )
    return TaxonReferenceListResponse(items=filtered, total=len(filtered))

