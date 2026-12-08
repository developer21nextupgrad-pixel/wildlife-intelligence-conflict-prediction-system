"""Unified Individual Animal Identity & Re-Identification service.

Single shared identity engine for:
- Image-based animal detections (AnimalDetection)
- Uploaded video detections (VideoDetectionJob / VideoDetectionEvent, track-level aggregation)
- Live CCTV detections (CctvDetectionEvent, per-camera track cache + cooldown dedup)

Core guarantees:
- Reuses the exact existing Animal Registry (animal_identities, animal_embeddings, reid_matches,
  identity_review_logs, animal_code_sequences).
- 4-level duplicate prevention: frame -> track -> visual embedding similarity -> DB unique dedup key.
- Concurrency-safe permanent animal code generation (pg_advisory_xact_lock on PostgreSQL).
- Non-destructive authorized identity merging with full audit trail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import heapq
import io
import logging
import re
from typing import Any
import uuid

import numpy as np
from PIL import Image
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import Settings
from app.core.database import is_postgres_backend
from app.models import (
    Alert,
    AnimalCodeSequence,
    AnimalDetection,
    AnimalEmbedding,
    AnimalIdentity,
    CctvDetectionEvent,
    IdentityReviewLog,
    IotEventRecord,
    ReidMatch,
    Sighting,
    VideoDetectionEvent,
    VideoDetectionJob,
)
from app.services.megadescriptor import (
    CropQualityResult,
    MegaDescriptorExtractor,
    assess_crop_quality,
)
from app.services.spatial import haversine_km
from app.services.storage import ObjectStorageBackend

logger = logging.getLogger("wicps.reid")

EMBEDDING_DIM = 768

_SPECIES_FAMILY_ALIASES: list[tuple[tuple[str, ...], str, str]] = [
    (("elephantidae", "asian elephant", "indian elephant", "elephas", "elephant"), "elephant", "ELE"),
    (("panthera tigris", "bengal tiger", "tiger"), "tiger", "TIG"),
    (("panthera pardus", "indian leopard", "leopard"), "leopard", "LEO"),
    (("melursus ursinus", "sloth bear"), "sloth_bear", "SLB"),
    (("sus scrofa", "wild boar"), "wild_boar", "WBR"),
    (("bos gaurus", "gaur", "indian bison"), "gaur", "GAU"),
    (("cuon alpinus", "dhole", "indian wild dog"), "dhole", "DHL"),
    (("rusa unicolor", "sambar"), "sambar", "SMB"),
    (("axis axis", "chital", "spotted deer"), "chital", "CHT"),
]


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_species_family(species: str | None) -> tuple[str, str]:
    """Maps SpeciesNet labels and WICPS species names to a canonical family key + 3-letter ID prefix."""
    raw = (species or "").strip().lower()
    if not raw or raw in {"unknown", "unknown / needs review", "blank", "animal"}:
        return ("unknown", "ANM")

    for keywords, family_key, prefix in _SPECIES_FAMILY_ALIASES:
        if any(kw in raw for kw in keywords):
            return (family_key, prefix)

    cleaned = re.sub(r"[^a-z]", "", raw)
    prefix = (cleaned[:3] if len(cleaned) >= 3 else (cleaned + "XXX")[:3]).upper()
    return (re.sub(r"\s+", "_", raw), prefix)


def canonical_species_display(species: str | None) -> str:
    """Normalizes common SpeciesNet outputs into clean WICPS registry species labels when matched."""
    raw = (species or "").strip()
    family, _ = normalize_species_family(raw)
    mapping = {
        "elephant": "Asian Elephant",
        "tiger": "Bengal Tiger",
        "leopard": "Indian Leopard",
        "sloth_bear": "Sloth Bear",
        "wild_boar": "Wild Boar",
        "gaur": "Gaur",
    }
    return mapping.get(family, raw or "Unknown Wildlife")


def _encode_crop_jpeg(crop: Image.Image) -> bytes:
    buf = io.BytesIO()
    crop.convert("RGB").save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _advisory_lock_key(species_family: str) -> int:
    digest = hashlib.blake2b(f"wicps-reid:{species_family}".encode("utf-8"), digest_size=8).digest()
    # PostgreSQL pg_advisory_xact_lock takes a signed 64-bit bigint
    return int.from_bytes(digest, byteorder="big", signed=True)


def _acquire_species_xact_lock(db: Session, species_family: str) -> None:
    """Serializes new identity creation per species family on PostgreSQL to prevent race duplicates."""
    if not is_postgres_backend(db):
        return
    try:
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _advisory_lock_key(species_family)},
        )
    except Exception as exc:
        logger.debug("pg_advisory_xact_lock skipped: %s", exc)


def allocate_animal_code(db: Session, species: str | None) -> tuple[str, str]:
    """Concurrency-safe persistent animal code allocator (e.g. ELE-001, TIG-002)."""
    family, prefix = normalize_species_family(species)
    _acquire_species_xact_lock(db, family)

    # Ensure sequence floor stays >= max existing numeric suffix for this prefix
    existing_codes = list(
        db.execute(
            select(AnimalIdentity.animal_code).where(
                AnimalIdentity.species_prefix == prefix
            )
        )
        .scalars()
        .all()
    )
    existing_max = 0
    for code in existing_codes:
        m = re.search(r"-(\d+)$", code or "")
        if m:
            existing_max = max(existing_max, int(m.group(1)))

    if is_postgres_backend(db):
        stmt = (
            pg_insert(AnimalCodeSequence)
            .values(species_prefix=prefix, last_number=max(1, existing_max + 1))
            .on_conflict_do_update(
                index_elements=[AnimalCodeSequence.species_prefix],
                set_={
                    "last_number": func.greatest(
                        AnimalCodeSequence.last_number + 1, existing_max + 1
                    )
                },
            )
            .returning(AnimalCodeSequence.last_number)
        )
        next_num = int(db.execute(stmt).scalar_one())
    else:
        stmt = (
            sqlite_insert(AnimalCodeSequence)
            .values(species_prefix=prefix, last_number=max(1, existing_max + 1))
            .on_conflict_do_update(
                index_elements=[AnimalCodeSequence.species_prefix],
                set_={
                    "last_number": func.max(
                        AnimalCodeSequence.last_number + 1, existing_max + 1
                    )
                },
            )
            .returning(AnimalCodeSequence.last_number)
        )
        next_num = int(db.execute(stmt).scalar_one())

    return f"{prefix}-{next_num:03d}", prefix


@dataclass
class CandidateMatch:
    animal_identity_id: uuid.UUID
    animal_code: str
    species: str
    similarity_score: float
    crop_object_key: str
    reference_embedding_id: uuid.UUID
    supporting_context: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResolvedIdentityOutcome:
    """Unified return object from resolve_animal_identity across Image, Video, and Live CCTV."""

    source_type: str
    embedding_id: uuid.UUID
    reid_match_id: uuid.UUID
    animal_identity_id: uuid.UUID | None
    animal_code: str | None
    decision: str
    review_status: str
    similarity_score: float | None
    review_reason: str
    top_candidates: list[dict[str, Any]]
    crop_object_key: str
    crop_image_url: str
    crop_quality: dict[str, Any]
    reused_existing_dedup: bool = False


def find_similar_individuals(
    db: Session,
    *,
    query_embedding: list[float],
    species_label: str,
    limit: int = 5,
    observed_at: datetime | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> list[CandidateMatch]:
    """Finds top-K matching individual identities within the same species family using cosine similarity.

    DSA:
    - PostgreSQL: pgvector HNSW index (O(log N)) filtered by species_family + active status.
    - SQLite / fallback: exact dot product on unit-normalized vectors.
    - Per-identity deduplication via O(1) hash map + top-K selection via heapq.nlargest O(M log K).
    - Optional spatial/temporal proximity is attached strictly as supporting metadata, never as proof.
    """
    target_family, _ = normalize_species_family(species_label)
    if target_family == "unknown":
        return []

    query_vec = np.asarray(query_embedding, dtype=np.float32)
    q_norm = float(np.linalg.norm(query_vec))
    if q_norm <= 1e-12:
        return []
    query_vec = query_vec / q_norm

    obs_utc = _ensure_utc(observed_at) if observed_at is not None else None
    best_by_identity: dict[uuid.UUID, CandidateMatch] = {}

    def _build_supporting_context(emb: AnimalEmbedding, identity: AnimalIdentity) -> dict[str, Any]:
        ctx: dict[str, Any] = {}
        ref_ts = emb.observed_at or identity.last_seen_at
        if obs_utc is not None and ref_ts is not None:
            delta_hours = abs((obs_utc - _ensure_utc(ref_ts)).total_seconds()) / 3600.0
            ctx["hours_apart"] = round(delta_hours, 2)
        if (
            latitude is not None
            and longitude is not None
            and emb.latitude is not None
            and emb.longitude is not None
        ):
            ctx["distance_km"] = round(
                haversine_km(latitude, longitude, emb.latitude, emb.longitude), 2
            )
        if emb.location_name:
            ctx["last_location"] = emb.location_name
        ctx["reference_source"] = emb.source_type or "image"
        return ctx

    if is_postgres_backend(db):
        dist_col = AnimalEmbedding.embedding.cosine_distance(query_vec.tolist()).label("dist")
        rows = db.execute(
            select(AnimalEmbedding, AnimalIdentity, dist_col)
            .join(AnimalIdentity, AnimalEmbedding.animal_identity_id == AnimalIdentity.id)
            .where(
                AnimalEmbedding.is_reference.is_(True),
                AnimalEmbedding.animal_identity_id.is_not(None),
                AnimalEmbedding.species_family == target_family,
                AnimalIdentity.species_family == target_family,
                AnimalIdentity.status.not_in(["retired", "merged"]),
            )
            .order_by(dist_col.asc())
            .limit(max(25, limit * 6))
        ).all()

        for emb, identity, dist in rows:
            sim = float(max(-1.0, min(1.0, 1.0 - float(dist))))
            existing = best_by_identity.get(identity.id)
            if existing is None or sim > existing.similarity_score:
                best_by_identity[identity.id] = CandidateMatch(
                    animal_identity_id=identity.id,
                    animal_code=identity.animal_code,
                    species=identity.species,
                    similarity_score=round(sim, 4),
                    crop_object_key=emb.crop_object_key,
                    reference_embedding_id=emb.id,
                    supporting_context=_build_supporting_context(emb, identity),
                )
    else:
        rows = db.execute(
            select(AnimalEmbedding, AnimalIdentity)
            .join(AnimalIdentity, AnimalEmbedding.animal_identity_id == AnimalIdentity.id)
            .where(
                AnimalEmbedding.is_reference.is_(True),
                AnimalEmbedding.animal_identity_id.is_not(None),
                AnimalEmbedding.species_family == target_family,
                AnimalIdentity.species_family == target_family,
                AnimalIdentity.status.not_in(["retired", "merged"]),
            )
        ).all()
        for emb, identity in rows:
            cand_vec = np.asarray(emb.embedding, dtype=np.float32)
            c_norm = float(np.linalg.norm(cand_vec))
            if c_norm <= 1e-12:
                continue
            sim = float(np.dot(query_vec, cand_vec / c_norm))
            sim = float(max(-1.0, min(1.0, sim)))
            existing = best_by_identity.get(identity.id)
            if existing is None or sim > existing.similarity_score:
                best_by_identity[identity.id] = CandidateMatch(
                    animal_identity_id=identity.id,
                    animal_code=identity.animal_code,
                    species=identity.species,
                    similarity_score=round(sim, 4),
                    crop_object_key=emb.crop_object_key,
                    reference_embedding_id=emb.id,
                    supporting_context=_build_supporting_context(emb, identity),
                )

    return heapq.nlargest(
        max(1, int(limit)),
        best_by_identity.values(),
        key=lambda c: c.similarity_score,
    )


def recompute_identity_stats(db: Session, identity_id: uuid.UUID) -> None:
    """Recomputes reference counts, sighting counts, and first/last seen timestamps cleanly."""
    identity = db.get(AnimalIdentity, identity_id)
    if not identity:
        return

    embeddings = list(
        db.execute(
            select(AnimalEmbedding).where(AnimalEmbedding.animal_identity_id == identity_id)
        )
        .scalars()
        .all()
    )
    matches = list(
        db.execute(select(ReidMatch).where(ReidMatch.matched_animal_id == identity_id))
        .scalars()
        .all()
    )

    ref_count = sum(1 for emb in embeddings if emb.is_reference)
    matched_count = len(matches)
    identity.reference_image_count = ref_count
    identity.total_sightings = max(1 if ref_count > 0 else 0, matched_count)

    timestamps: list[datetime] = []
    for emb in embeddings:
        timestamps.append(_ensure_utc(emb.observed_at or emb.created_at))
    for m in matches:
        timestamps.append(_ensure_utc(m.observed_at or m.created_at))
    if timestamps:
        identity.first_seen_at = min(timestamps)
        identity.last_seen_at = max(timestamps)

    if not identity.primary_crop_object_key and embeddings:
        best_ref = next((e for e in embeddings if e.is_reference and e.quality_passed), embeddings[0])
        identity.primary_crop_object_key = best_ref.crop_object_key


def resolve_animal_identity(
    db: Session,
    *,
    source_type: str,
    crop_image: Image.Image,
    species_label: str,
    scientific_name: str | None,
    needs_review: bool,
    observed_at: datetime,
    storage: ObjectStorageBackend,
    extractor: MegaDescriptorExtractor,
    settings: Settings,
    crop_storage_key: str,
    source_dedup_key: str,
    detection_id: uuid.UUID | None = None,
    detection_item_index: int = 1,
    video_job_id: uuid.UUID | None = None,
    video_event_id: uuid.UUID | None = None,
    cctv_camera_id: uuid.UUID | None = None,
    cctv_event_id: uuid.UUID | None = None,
    track_id: int | None = None,
    location_name: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
) -> ResolvedIdentityOutcome:
    """Single shared Animal Identity & Re-ID resolution routine for Image, Uploaded Video, and Live CCTV.

    Guarantees:
    - Idempotent by ``source_dedup_key`` (retries / duplicate event deliveries never duplicate rows).
    - Uses MegaDescriptor embeddings + pgvector cosine similarity within the same species family.
    - Never creates duplicate identities on uncertain / blurry / ambiguous matches (routes to review).
    - Uses transaction-scoped advisory locks on PostgreSQL before creating a brand-new identity.
    """
    obs_utc = _ensure_utc(observed_at)
    api_prefix = settings.api_v1_prefix.rstrip("/")
    dedup_key_clean = source_dedup_key.strip()[:160]

    # Level 4 DB-level idempotency check: reuse existing match + embedding if already processed
    existing_match = db.execute(
        select(ReidMatch).where(ReidMatch.source_dedup_key == dedup_key_clean)
    ).scalar_one_or_none()
    if existing_match is not None:
        existing_emb = db.get(AnimalEmbedding, existing_match.embedding_id)
        existing_identity = (
            db.get(AnimalIdentity, existing_match.matched_animal_id)
            if existing_match.matched_animal_id
            else None
        )
        # Ensure video_event_id / cctv_event_id back-links are refreshed if this is a retry
        if video_event_id is not None and existing_match.video_event_id != video_event_id:
            existing_match.video_event_id = video_event_id
            if existing_emb is not None:
                existing_emb.video_event_id = video_event_id
        if cctv_event_id is not None and existing_match.cctv_event_id != cctv_event_id:
            existing_match.cctv_event_id = cctv_event_id
            if existing_emb is not None:
                existing_emb.cctv_event_id = cctv_event_id
        crop_key = existing_emb.crop_object_key if existing_emb else crop_storage_key
        crop_quality_dict = {
            "passed": bool(existing_emb.quality_passed) if existing_emb else True,
            "reason": None,
            "width": int(existing_emb.crop_width) if existing_emb else 0,
            "height": int(existing_emb.crop_height) if existing_emb else 0,
            "blur_score": float(existing_emb.blur_score) if existing_emb else 0.0,
        }
        return ResolvedIdentityOutcome(
            source_type=existing_match.source_type or source_type,
            embedding_id=existing_match.embedding_id,
            reid_match_id=existing_match.id,
            animal_identity_id=existing_identity.id if existing_identity else None,
            animal_code=existing_identity.animal_code if existing_identity else None,
            decision=existing_match.decision,
            review_status=existing_match.review_status,
            similarity_score=existing_match.similarity_score,
            review_reason=existing_match.review_reason or "",
            top_candidates=list(existing_match.top_candidates or []),
            crop_object_key=crop_key,
            crop_image_url=f"{api_prefix}/animal-intelligence/crops/{existing_match.embedding_id}/image",
            crop_quality=crop_quality_dict,
            reused_existing_dedup=True,
        )

    thresholds_snapshot = {
        "match_threshold": settings.reid_match_threshold,
        "ambiguous_threshold": settings.reid_ambiguous_threshold,
        "margin_threshold": settings.reid_margin_threshold,
        "min_crop_px": settings.reid_min_crop_px,
        "min_blur_laplacian": settings.reid_min_blur_laplacian,
    }

    crop_bytes = _encode_crop_jpeg(crop_image)
    stored_crop_key = storage.put_bytes(
        crop_storage_key,
        crop_bytes,
        content_type="image/jpeg",
    )

    quality: CropQualityResult = assess_crop_quality(
        crop_image,
        min_crop_px=settings.reid_min_crop_px,
        min_blur_laplacian=settings.reid_min_blur_laplacian,
    )
    embedding_vec = extractor.extract_embedding(crop_image)
    raw_species = (species_label or "Unknown Wildlife").strip()
    species_norm = canonical_species_display(raw_species)
    species_family_val, _ = normalize_species_family(species_norm)

    def _search_candidates() -> list[CandidateMatch]:
        if needs_review:
            return []
        return find_similar_individuals(
            db,
            query_embedding=embedding_vec,
            species_label=raw_species,
            limit=5,
            observed_at=obs_utc,
            latitude=latitude,
            longitude=longitude,
        )

    candidates = _search_candidates()
    best = candidates[0] if candidates else None
    second = candidates[1] if len(candidates) >= 2 else None
    best_score = best.similarity_score if best else None

    matched_identity: AnimalIdentity | None = None
    suggested_identity_id: uuid.UUID | None = best.animal_identity_id if best else None
    decision: str
    review_status: str
    review_reason: str
    is_reference = False

    if needs_review:
        decision = "needs_review"
        review_status = "pending_review"
        review_reason = (
            "Species identification requires manual verification before individual assignment."
        )
        suggested_identity_id = None
    elif not quality.quality_passed:
        decision = "needs_review"
        review_status = "pending_review"
        review_reason = (
            f"Crop quality check flagged ({quality.reason}; "
            f"{quality.crop_width}x{quality.crop_height}px, blur={quality.blur_score:.1f}). "
            "Requires human confirmation before linking to an individual."
        )
        if best_score is not None and best_score < settings.reid_ambiguous_threshold:
            suggested_identity_id = None
    elif best is not None and best.similarity_score >= settings.reid_match_threshold:
        if (
            second is not None
            and second.similarity_score >= settings.reid_ambiguous_threshold
            and (best.similarity_score - second.similarity_score) < settings.reid_margin_threshold
        ):
            decision = "needs_review"
            review_status = "pending_review"
            review_reason = (
                f"Close probabilistic tie between {best.animal_code} ({best.similarity_score:.3f}) "
                f"and {second.animal_code} ({second.similarity_score:.3f}); "
                "similarity alone does not prove biological identity."
            )
        else:
            decision = "matched_existing"
            review_status = "auto_accepted"
            matched_identity = db.get(AnimalIdentity, best.animal_identity_id)
            is_reference = True
            review_reason = (
                f"Visual similarity {best.similarity_score:.3f} >= {settings.reid_match_threshold:.2f} "
                f"with {best.animal_code} (probabilistic MegaDescriptor visual match from {source_type})."
            )
            if matched_identity is not None:
                matched_identity.first_seen_at = min(_ensure_utc(matched_identity.first_seen_at), obs_utc)
                matched_identity.last_seen_at = max(_ensure_utc(matched_identity.last_seen_at), obs_utc)
                matched_identity.total_sightings += 1
                matched_identity.reference_image_count += 1
    elif best is not None and best.similarity_score >= settings.reid_ambiguous_threshold:
        decision = "needs_review"
        review_status = "pending_review"
        review_reason = (
            f"Ambiguous similarity ({best.similarity_score:.3f}) in review band "
            f"[{settings.reid_ambiguous_threshold:.2f}, {settings.reid_match_threshold:.2f}) "
            f"against {best.animal_code}; manual review required."
        )
    else:
        # Acquire per-species advisory lock on PostgreSQL and double-check before creating new profile
        _acquire_species_xact_lock(db, species_family_val)
        rechecked = _search_candidates() if is_postgres_backend(db) else candidates
        recheck_best = rechecked[0] if rechecked else None
        if recheck_best is not None and recheck_best.similarity_score >= settings.reid_match_threshold:
            candidates = rechecked
            best = recheck_best
            best_score = best.similarity_score
            suggested_identity_id = best.animal_identity_id
            matched_identity = db.get(AnimalIdentity, best.animal_identity_id)
            decision = "matched_existing"
            review_status = "auto_accepted"
            is_reference = True
            review_reason = (
                f"Matched concurrent registry profile {best.animal_code} "
                f"(similarity {best.similarity_score:.3f} >= {settings.reid_match_threshold:.2f})."
            )
            if matched_identity is not None:
                matched_identity.first_seen_at = min(_ensure_utc(matched_identity.first_seen_at), obs_utc)
                matched_identity.last_seen_at = max(_ensure_utc(matched_identity.last_seen_at), obs_utc)
                matched_identity.total_sightings += 1
                matched_identity.reference_image_count += 1
        elif recheck_best is not None and recheck_best.similarity_score >= settings.reid_ambiguous_threshold:
            candidates = rechecked
            best = recheck_best
            best_score = best.similarity_score
            suggested_identity_id = best.animal_identity_id
            decision = "needs_review"
            review_status = "pending_review"
            review_reason = (
                f"Ambiguous similarity ({best.similarity_score:.3f}) after concurrency check "
                f"against {best.animal_code}; manual review required."
            )
        else:
            animal_code, prefix = allocate_animal_code(db, species_norm)
            matched_identity = AnimalIdentity(
                animal_code=animal_code,
                species=species_norm,
                species_family=species_family_val,
                scientific_name=scientific_name,
                species_prefix=prefix,
                status="active",
                verification_status="provisional",
                primary_crop_object_key=stored_crop_key,
                first_seen_at=obs_utc,
                last_seen_at=obs_utc,
                total_sightings=1,
                reference_image_count=1,
            )
            db.add(matched_identity)
            db.flush()
            decision = "new_individual"
            review_status = "auto_accepted"
            suggested_identity_id = matched_identity.id
            is_reference = True
            review_reason = (
                f"No reference exceeded ambiguity threshold ({settings.reid_ambiguous_threshold:.2f}); "
                f"assigned new provisional ID {animal_code} from {source_type} detection."
            )

    embedding_row = AnimalEmbedding(
        detection_id=detection_id,
        detection_item_index=max(1, int(detection_item_index)),
        source_type=source_type[:24],
        video_job_id=video_job_id,
        video_event_id=video_event_id,
        cctv_camera_id=cctv_camera_id,
        cctv_event_id=cctv_event_id,
        track_id=int(track_id) if track_id is not None else None,
        observed_at=obs_utc,
        location_name=location_name[:200] if location_name else None,
        latitude=float(latitude) if latitude is not None else None,
        longitude=float(longitude) if longitude is not None else None,
        source_dedup_key=dedup_key_clean,
        animal_identity_id=matched_identity.id if matched_identity else None,
        crop_object_key=stored_crop_key,
        species=species_norm,
        species_family=species_family_val,
        model_name=extractor.model_name,
        model_version=extractor.model_version,
        embedding_dim=len(embedding_vec),
        embedding=embedding_vec,
        crop_width=quality.crop_width,
        crop_height=quality.crop_height,
        blur_score=quality.blur_score,
        quality_passed=quality.quality_passed,
        is_reference=is_reference,
    )
    db.add(embedding_row)
    db.flush()

    top_candidates_payload = [
        {
            "animal_identity_id": str(c.animal_identity_id),
            "animal_code": c.animal_code,
            "species": c.species,
            "similarity_score": c.similarity_score,
            "crop_image_url": f"{api_prefix}/animal-intelligence/crops/{c.reference_embedding_id}/image",
            "supporting_context": c.supporting_context,
        }
        for c in candidates
    ]

    reid_match = ReidMatch(
        detection_id=detection_id,
        embedding_id=embedding_row.id,
        detection_item_index=max(1, int(detection_item_index)),
        source_type=source_type[:24],
        video_job_id=video_job_id,
        video_event_id=video_event_id,
        cctv_camera_id=cctv_camera_id,
        cctv_event_id=cctv_event_id,
        track_id=int(track_id) if track_id is not None else None,
        observed_at=obs_utc,
        location_name=location_name[:200] if location_name else None,
        source_dedup_key=dedup_key_clean,
        species=species_norm,
        matched_animal_id=matched_identity.id if matched_identity else None,
        suggested_animal_id=suggested_identity_id,
        similarity_score=best_score,
        decision=decision,
        review_status=review_status,
        review_reason=review_reason,
        top_candidates=top_candidates_payload,
        model_version=extractor.model_version,
        thresholds_snapshot=thresholds_snapshot,
    )
    db.add(reid_match)
    db.flush()

    crop_image_url = f"{api_prefix}/animal-intelligence/crops/{embedding_row.id}/image"
    return ResolvedIdentityOutcome(
        source_type=source_type,
        embedding_id=embedding_row.id,
        reid_match_id=reid_match.id,
        animal_identity_id=matched_identity.id if matched_identity else None,
        animal_code=matched_identity.animal_code if matched_identity else None,
        decision=decision,
        review_status=review_status,
        similarity_score=best_score,
        review_reason=review_reason,
        top_candidates=top_candidates_payload,
        crop_object_key=stored_crop_key,
        crop_image_url=crop_image_url,
        crop_quality={
            "passed": quality.quality_passed,
            "reason": quality.reason,
            "width": quality.crop_width,
            "height": quality.crop_height,
            "blur_score": quality.blur_score,
        },
        reused_existing_dedup=False,
    )


def run_reid_for_detection(
    db: Session,
    *,
    detection: AnimalDetection,
    pil_image: Image.Image,
    storage: ObjectStorageBackend,
    extractor: MegaDescriptorExtractor,
    settings: Settings,
    observed_at: datetime,
) -> list[dict[str, Any]]:
    """Extracts crop embeddings, runs pgvector similarity matching, and persists Re-ID records for images."""
    items = list(detection.detections or [])
    if not items or not settings.megadescriptor_enabled:
        return items

    width, height = pil_image.size
    date_prefix = _ensure_utc(observed_at).strftime("%Y-%m-%d")

    updated_items: list[dict[str, Any]] = []
    for raw_item in items:
        item = dict(raw_item)
        if item.get("category") != "animal":
            item["individual_reid_status"] = "not_applicable"
            updated_items.append(item)
            continue

        idx = int(item.get("index", len(updated_items) + 1))
        bbox = item.get("bbox") or {}
        x0 = max(0, int(bbox.get("pixel_xmin", 0)))
        y0 = max(0, int(bbox.get("pixel_ymin", 0)))
        pw = max(1, int(bbox.get("pixel_width", width - x0)))
        ph = max(1, int(bbox.get("pixel_height", height - y0)))
        x1 = min(width, x0 + pw)
        y1 = min(height, y0 + ph)
        crop_img = pil_image.crop((x0, y0, x1, y1)) if x1 > x0 and y1 > y0 else pil_image

        raw_species = item.get("common_name") or item.get("species_label") or "Unknown Wildlife"
        outcome = resolve_animal_identity(
            db,
            source_type="image",
            crop_image=crop_img,
            species_label=raw_species,
            scientific_name=item.get("scientific_name"),
            needs_review=bool(item.get("needs_review")),
            observed_at=observed_at,
            storage=storage,
            extractor=extractor,
            settings=settings,
            crop_storage_key=f"animal-crops/{date_prefix}/{detection.id}_{idx}.jpg",
            source_dedup_key=f"image:{detection.id}:item:{idx}",
            detection_id=detection.id,
            detection_item_index=idx,
            location_name=detection.location_name,
            latitude=detection.latitude,
            longitude=detection.longitude,
        )

        item["individual_reid_status"] = outcome.decision
        item["reid_match_id"] = str(outcome.reid_match_id)
        item["embedding_id"] = str(outcome.embedding_id)
        item["animal_identity_id"] = (
            str(outcome.animal_identity_id) if outcome.animal_identity_id else None
        )
        item["animal_code"] = outcome.animal_code
        item["reid_decision"] = outcome.decision
        item["reid_review_status"] = outcome.review_status
        item["reid_similarity_score"] = outcome.similarity_score
        item["reid_review_reason"] = outcome.review_reason
        item["reid_top_candidates"] = outcome.top_candidates
        item["crop_object_key"] = outcome.crop_object_key
        item["crop_image_url"] = outcome.crop_image_url
        item["crop_quality"] = outcome.crop_quality
        updated_items.append(item)

    detection.detections = updated_items
    flag_modified(detection, "detections")
    return updated_items


def apply_manual_review(
    db: Session,
    *,
    match: ReidMatch,
    action: str,
    reviewed_by: str,
    reason: str | None = None,
    target_animal_identity_id: uuid.UUID | None = None,
    create_new_identity: bool = False,
) -> ReidMatch:
    """Applies a human verification decision to an Image, Video, or Live CCTV Re-ID match
    and propagates the updated identity to linked detections, tracks, sightings, and alerts.
    Never silently merges two animal identities.
    """
    embedding = db.get(AnimalEmbedding, match.embedding_id)
    detection = db.get(AnimalDetection, match.detection_id) if match.detection_id else None
    previous_id = match.matched_animal_id
    now = datetime.now(timezone.utc)

    new_identity_id: uuid.UUID | None = None

    if action == "confirm":
        chosen_id = target_animal_identity_id or match.matched_animal_id or match.suggested_animal_id
        if not chosen_id:
            raise ValueError(
                "No target or suggested animal identity is available to confirm this match."
            )
        identity = db.get(AnimalIdentity, chosen_id)
        if not identity or identity.status == "merged":
            raise ValueError("Referenced animal identity does not exist or has been merged.")
        match.matched_animal_id = identity.id
        match.decision = "matched_existing" if match.decision == "needs_review" else match.decision
        match.review_status = "confirmed"
        match.review_reason = reason or "Confirmed by human reviewer."
        identity.verification_status = "confirmed"
        identity.status = "active"
        if embedding is not None:
            embedding.animal_identity_id = identity.id
            embedding.is_reference = bool(embedding.quality_passed)
        new_identity_id = identity.id

    elif action == "reject":
        match.review_status = "rejected"
        match.decision = "rejected"
        match.review_reason = reason or "Match rejected by human reviewer."
        if create_new_identity:
            new_code, prefix = allocate_animal_code(db, match.species)
            new_family, _ = normalize_species_family(match.species)
            crop_key = embedding.crop_object_key if embedding else None
            obs_ts = _ensure_utc(match.observed_at or (embedding.observed_at if embedding else None) or now)
            created_identity = AnimalIdentity(
                animal_code=new_code,
                species=canonical_species_display(match.species),
                species_family=new_family,
                species_prefix=prefix,
                status="active",
                verification_status="confirmed",
                primary_crop_object_key=crop_key,
                first_seen_at=obs_ts,
                last_seen_at=obs_ts,
                total_sightings=1,
                reference_image_count=1 if (embedding and embedding.quality_passed) else 0,
                notes=f"Created upon manual rejection of prior suggestion ({reason or 'distinct individual'}).",
            )
            db.add(created_identity)
            db.flush()
            match.matched_animal_id = created_identity.id
            if embedding is not None:
                embedding.animal_identity_id = created_identity.id
                embedding.is_reference = bool(embedding.quality_passed)
            new_identity_id = created_identity.id
        else:
            match.matched_animal_id = None
            if embedding is not None:
                embedding.animal_identity_id = None
                embedding.is_reference = False
            new_identity_id = None

    elif action == "mark_needs_review":
        if match.matched_animal_id and not match.suggested_animal_id:
            match.suggested_animal_id = match.matched_animal_id
        match.matched_animal_id = None
        match.decision = "needs_review"
        match.review_status = "pending_review"
        match.review_reason = reason or "Flagged for human verification."
        if embedding is not None:
            embedding.animal_identity_id = None
            embedding.is_reference = False
        new_identity_id = None

    elif action == "reassign":
        if not target_animal_identity_id:
            raise ValueError("target_animal_identity_id is required for reassign action.")
        target_identity = db.get(AnimalIdentity, target_animal_identity_id)
        if not target_identity or target_identity.status == "merged":
            raise ValueError("Target animal identity does not exist or has been merged.")
        match.matched_animal_id = target_identity.id
        match.decision = "reassigned"
        match.review_status = "reassigned"
        match.review_reason = reason or f"Reassigned to {target_identity.animal_code} by reviewer."
        target_identity.verification_status = "confirmed"
        target_identity.status = "active"
        if embedding is not None:
            embedding.animal_identity_id = target_identity.id
            embedding.is_reference = bool(embedding.quality_passed)
        new_identity_id = target_identity.id

    else:
        raise ValueError(f"Unsupported review action: {action}")

    new_identity = db.get(AnimalIdentity, new_identity_id) if new_identity_id else None

    # 1. Sync Image Detection metadata + linked Sighting / Alerts
    if detection is not None:
        updated_items: list[dict[str, Any]] = []
        for item in detection.detections or []:
            if int(item.get("index", 0)) == match.detection_item_index:
                item = dict(item)
                item["animal_identity_id"] = str(new_identity.id) if new_identity else None
                item["animal_code"] = new_identity.animal_code if new_identity else None
                item["reid_decision"] = match.decision
                item["individual_reid_status"] = match.decision
                item["reid_review_status"] = match.review_status
                item["reid_review_reason"] = match.review_reason
            updated_items.append(item)
        detection.detections = updated_items
        flag_modified(detection, "detections")

        if match.detection_item_index == 1:
            linked_sightings = list(
                db.execute(
                    select(Sighting).where(Sighting.animal_detection_id == detection.id)
                )
                .scalars()
                .all()
            )
            for s in linked_sightings:
                s.animal_identity_id = new_identity_id
            linked_alerts = list(
                db.execute(
                    select(Alert).where(Alert.animal_detection_id == detection.id)
                )
                .scalars()
                .all()
            )
            for a in linked_alerts:
                a.animal_identity_id = new_identity_id

    # 2. Sync Uploaded Video Detection track summary + VideoDetectionEvent rows
    if match.video_job_id is not None:
        video_job = db.get(VideoDetectionJob, match.video_job_id)
        if video_job is not None and match.track_id is not None:
            updated_tracks: list[dict[str, Any]] = []
            for track in video_job.tracks_summary or []:
                t_copy = dict(track)
                if int(t_copy.get("track_id", -1)) == int(match.track_id):
                    t_copy["animal_identity_id"] = str(new_identity.id) if new_identity else None
                    t_copy["animal_code"] = new_identity.animal_code if new_identity else None
                    t_copy["reid_decision"] = match.decision
                    t_copy["reid_review_status"] = match.review_status
                    t_copy["reid_match_id"] = str(match.id)
                updated_tracks.append(t_copy)
            video_job.tracks_summary = updated_tracks
            flag_modified(video_job, "tracks_summary")

            video_events = list(
                db.execute(
                    select(VideoDetectionEvent).where(
                        VideoDetectionEvent.job_id == match.video_job_id,
                        VideoDetectionEvent.track_id == match.track_id,
                    )
                )
                .scalars()
                .all()
            )
            for vev in video_events:
                vev.animal_identity_id = new_identity.id if new_identity else None
                vev.animal_code = new_identity.animal_code if new_identity else None
                vev.reid_decision = match.decision

    # 3. Sync Live CCTV Detection event + linked Sighting / Alerts
    if match.cctv_event_id is not None:
        cctv_event = db.get(CctvDetectionEvent, match.cctv_event_id)
        if cctv_event is not None:
            cctv_event.animal_identity_id = new_identity.id if new_identity else None
            cctv_event.animal_code = new_identity.animal_code if new_identity else None
            cctv_event.reid_decision = match.decision
            if cctv_event.generated_sighting_id:
                s_row = db.get(Sighting, cctv_event.generated_sighting_id)
                if s_row is not None:
                    s_row.animal_identity_id = new_identity_id
            for raw_aid in cctv_event.generated_alert_ids or []:
                try:
                    a_row = db.get(Alert, uuid.UUID(str(raw_aid)))
                    if a_row is not None:
                        a_row.animal_identity_id = new_identity_id
                except ValueError:
                    continue

    if previous_id:
        recompute_identity_stats(db, previous_id)
    if new_identity_id and new_identity_id != previous_id:
        recompute_identity_stats(db, new_identity_id)

    log_entry = IdentityReviewLog(
        match_id=match.id,
        animal_identity_id=new_identity_id,
        previous_animal_id=previous_id,
        action=action,
        reviewed_by=reviewed_by.strip(),
        reviewed_at=now,
        reason=reason.strip() if reason else None,
    )
    db.add(log_entry)
    db.flush()
    return match


def merge_animal_identities(
    db: Session,
    *,
    source_identity_id: uuid.UUID,
    target_identity_id: uuid.UUID,
    reviewed_by: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Non-destructively merges a duplicate AnimalIdentity (source) into the canonical AnimalIdentity (target).

    Guarantees:
    - Same-species-family validation (never merges different species).
    - Reassigns all embeddings, Re-ID matches, sightings, alerts, IoT events, video events, CCTV events,
      and VideoDetectionJob.tracks_summary JSON links from source -> target.
    - Marks source.status='merged' and source.merged_into_identity_id=target.id (never deletes history).
    - Appends an IdentityReviewLog(action='merge') audit entry.
    """
    if source_identity_id == target_identity_id:
        raise ValueError("Source and target animal identities must be different.")

    source = db.get(AnimalIdentity, source_identity_id)
    target = db.get(AnimalIdentity, target_identity_id)
    if source is None:
        raise ValueError("Source animal identity not found.")
    if target is None:
        raise ValueError("Target animal identity not found.")
    if source.status == "merged":
        raise ValueError(f"{source.animal_code} has already been merged.")
    if target.status in {"merged", "retired"}:
        raise ValueError(f"Cannot merge into {target.animal_code} because its status is '{target.status}'.")
    if source.species_family != target.species_family:
        raise ValueError(
            f"Cannot merge different species families: {source.species} ({source.species_family}) "
            f"vs {target.species} ({target.species_family})."
        )

    now = datetime.now(timezone.utc)
    reassigned_counts = {
        "embeddings": 0,
        "matches": 0,
        "sightings": 0,
        "alerts": 0,
        "iot_events": 0,
        "video_events": 0,
        "cctv_events": 0,
        "image_detections": 0,
        "video_jobs": 0,
    }

    # 1. Reassign embeddings
    src_embeddings = list(
        db.execute(select(AnimalEmbedding).where(AnimalEmbedding.animal_identity_id == source.id))
        .scalars()
        .all()
    )
    affected_detection_ids: set[uuid.UUID] = set()
    affected_video_job_ids: set[uuid.UUID] = set()
    for emb in src_embeddings:
        emb.animal_identity_id = target.id
        reassigned_counts["embeddings"] += 1
        if emb.detection_id:
            affected_detection_ids.add(emb.detection_id)
        if emb.video_job_id:
            affected_video_job_ids.add(emb.video_job_id)

    # 2. Reassign Re-ID matches (both matched_animal_id and suggested_animal_id)
    src_matches = list(
        db.execute(
            select(ReidMatch).where(
                (ReidMatch.matched_animal_id == source.id)
                | (ReidMatch.suggested_animal_id == source.id)
            )
        )
        .scalars()
        .all()
    )
    for m in src_matches:
        if m.matched_animal_id == source.id:
            m.matched_animal_id = target.id
            reassigned_counts["matches"] += 1
        if m.suggested_animal_id == source.id:
            m.suggested_animal_id = target.id
        if m.detection_id:
            affected_detection_ids.add(m.detection_id)
        if m.video_job_id:
            affected_video_job_ids.add(m.video_job_id)

    # 3. Reassign Sightings, Alerts, IoT Events, Video Events, CCTV Events
    for s in db.execute(select(Sighting).where(Sighting.animal_identity_id == source.id)).scalars().all():
        s.animal_identity_id = target.id
        reassigned_counts["sightings"] += 1

    for a in db.execute(select(Alert).where(Alert.animal_identity_id == source.id)).scalars().all():
        a.animal_identity_id = target.id
        reassigned_counts["alerts"] += 1

    for iot in db.execute(select(IotEventRecord).where(IotEventRecord.animal_identity_id == source.id)).scalars().all():
        iot.animal_identity_id = target.id
        reassigned_counts["iot_events"] += 1

    for vev in db.execute(select(VideoDetectionEvent).where(VideoDetectionEvent.animal_identity_id == source.id)).scalars().all():
        vev.animal_identity_id = target.id
        vev.animal_code = target.animal_code
        affected_video_job_ids.add(vev.job_id)
        reassigned_counts["video_events"] += 1

    for cev in db.execute(select(CctvDetectionEvent).where(CctvDetectionEvent.animal_identity_id == source.id)).scalars().all():
        cev.animal_identity_id = target.id
        cev.animal_code = target.animal_code
        reassigned_counts["cctv_events"] += 1

    # 4. Sync cached JSON on affected AnimalDetection and VideoDetectionJob records
    src_id_str = str(source.id)
    tgt_id_str = str(target.id)

    for det_id in affected_detection_ids:
        det = db.get(AnimalDetection, det_id)
        if not det or not det.detections:
            continue
        changed = False
        new_items: list[dict[str, Any]] = []
        for item in det.detections:
            copy_item = dict(item)
            if copy_item.get("animal_identity_id") == src_id_str:
                copy_item["animal_identity_id"] = tgt_id_str
                copy_item["animal_code"] = target.animal_code
                changed = True
            new_items.append(copy_item)
        if changed:
            det.detections = new_items
            flag_modified(det, "detections")
            reassigned_counts["image_detections"] += 1

    for job_id in affected_video_job_ids:
        job = db.get(VideoDetectionJob, job_id)
        if not job or not job.tracks_summary:
            continue
        changed = False
        new_tracks: list[dict[str, Any]] = []
        for track in job.tracks_summary:
            copy_t = dict(track)
            if copy_t.get("animal_identity_id") == src_id_str:
                copy_t["animal_identity_id"] = tgt_id_str
                copy_t["animal_code"] = target.animal_code
                changed = True
            new_tracks.append(copy_t)
        if changed:
            job.tracks_summary = new_tracks
            flag_modified(job, "tracks_summary")
            reassigned_counts["video_jobs"] += 1

    # 5. Archive source non-destructively & recompute target stats
    merge_note = f"Merged into {target.animal_code} by {reviewed_by.strip()} at {now.isoformat()}"
    if reason and reason.strip():
        merge_note += f" ({reason.strip()})"
    source.status = "merged"
    source.merged_into_identity_id = target.id
    source.notes = f"{source.notes}\n{merge_note}".strip() if source.notes else merge_note
    source.reference_image_count = 0
    source.total_sightings = 0

    target.status = "active"
    target.verification_status = "confirmed"
    recompute_identity_stats(db, target.id)

    # 6. Append immutable merge audit log
    log_entry = IdentityReviewLog(
        match_id=None,
        animal_identity_id=target.id,
        previous_animal_id=source.id,
        action="merge",
        reviewed_by=reviewed_by.strip(),
        reviewed_at=now,
        reason=(reason.strip() if reason and reason.strip() else f"Merged duplicate {source.animal_code} into {target.animal_code}."),
    )
    db.add(log_entry)
    db.flush()

    return {
        "source_animal_id": source.id,
        "source_animal_code": source.animal_code,
        "target_animal_id": target.id,
        "target_animal_code": target.animal_code,
        "reassigned_counts": reassigned_counts,
        "merged_at": now,
    }
