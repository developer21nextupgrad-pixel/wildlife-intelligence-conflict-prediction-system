from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading
import uuid

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import AuthenticatedPrincipal
from app.models import (
    Alert,
    AnimalDetection,
    AnimalEmbedding,
    AnimalIdentity,
    CctvCamera,
    CctvDetectionEvent,
    IdentityReviewLog,
    IotEventRecord,
    ReidMatch,
    Sighting,
    VideoDetectionEvent,
    VideoDetectionJob,
)
from app.services.storage import ObjectStorageBackend, validate_object_key

logger = logging.getLogger("wicps.media_cleanup")

ACTIVE_VIDEO_JOB_STATUSES = frozenset({"queued", "processing", "cancel_requested"})
CONFIRMED_VERIFICATION_STATUSES = frozenset({"confirmed", "verified"})
PROVISIONAL_VERIFICATION_STATUSES = frozenset({"provisional"})
_RETRY_QUEUE_FILENAME = "_cleanup_retry_queue.jsonl"
_retry_queue_lock = threading.Lock()


class ActiveVideoJobConflictError(RuntimeError):
    """Raised when attempting to delete an actively queued or processing video job."""


class MediaCleanupPermissionError(PermissionError):
    """Raised when the authenticated principal lacks permission to delete a target record."""


class MediaCleanupNotFoundError(LookupError):
    """Raised when a target record or animal identity cannot be found."""


class AnimalIdentityDeleteBlockedError(RuntimeError):
    """Raised when an AnimalIdentity cannot be permanently deleted due to protected dependencies."""


@dataclass
class StorageCleanupOutcome:
    cleaned_keys: list[str] = field(default_factory=list)
    preserved_keys: dict[str, str] = field(default_factory=dict)
    failed_keys: dict[str, str] = field(default_factory=dict)

    @property
    def cleaned_count(self) -> int:
        return len(self.cleaned_keys)

    @property
    def preserved_count(self) -> int:
        return len(self.preserved_keys)

    @property
    def failed_count(self) -> int:
        return len(self.failed_keys)


@dataclass
class ImagePermanentDeleteResult:
    id: uuid.UUID
    source_filename: str
    deleted_at: datetime
    deleted_by: str
    records_deleted: int
    reid_records_deleted: int
    affected_identity_ids: list[uuid.UUID]
    storage_cleaned: bool
    storage_objects_cleaned: int
    storage_objects_preserved: int
    storage_cleanup_failed: int
    storage_preserved_reason: str | None
    removed_identity_ids: list[uuid.UUID] = field(default_factory=list)


@dataclass
class VideoPermanentDeleteResult:
    id: uuid.UUID
    source_filename: str
    deleted_at: datetime
    deleted_by: str
    events_deleted: int
    reid_records_deleted: int
    affected_identity_ids: list[uuid.UUID]
    storage_objects_cleaned: int
    storage_objects_preserved: int
    storage_cleanup_failed: int
    removed_identity_ids: list[uuid.UUID] = field(default_factory=list)


@dataclass
class AnimalHistoryCleanupResult:
    animal_id: uuid.UUID
    animal_code: str
    cleared_count: int
    skipped_unauthorized_count: int
    preserved_identity: bool
    identity_removed: bool
    remaining_history_count: int
    updated_reference_image_count: int
    updated_total_sightings: int
    storage_objects_cleaned: int
    storage_objects_preserved: int
    storage_cleanup_failed: int
    deleted_at: datetime
    deleted_by: str


@dataclass
class ReidMatchPermanentDeleteResult:
    id: uuid.UUID
    status: str
    source_type: str
    species: str
    deleted_source_detection: bool
    records_deleted: int
    reid_records_deleted: int
    affected_identity_ids: list[uuid.UUID]
    removed_identity_ids: list[uuid.UUID]
    preserved_identity: bool
    identity_removed: bool
    storage_objects_cleaned: int
    storage_objects_preserved: int
    storage_cleanup_failed: int
    storage_preserved_reason: str | None
    deleted_at: datetime
    deleted_by: str


@dataclass
class AnimalIdentityPermanentDeleteResult:
    id: uuid.UUID
    status: str
    animal_code: str
    species: str
    records_deleted: int
    source_detections_deleted: int
    reid_records_deleted: int
    storage_objects_cleaned: int
    storage_objects_preserved: int
    storage_cleanup_failed: int
    storage_preserved_reason: str | None
    deleted_at: datetime
    deleted_by: str


class StorageCleanupFailureStore:
    """Durable, path-confined retry ledger for post-commit storage deletion failures."""

    def __init__(self, base_dir: str | Path) -> None:
        self._base_dir = Path(base_dir).resolve()
        self._queue_path = (self._base_dir / _RETRY_QUEUE_FILENAME).resolve()
        try:
            self._queue_path.relative_to(self._base_dir)
        except ValueError as exc:
            raise ValueError("Cleanup retry queue path escapes storage directory.") from exc

    @property
    def queue_path(self) -> Path:
        return self._queue_path

    def record_failure(
        self,
        object_key: str,
        *,
        context_type: str,
        context_id: str,
        error: str,
    ) -> dict[str, object]:
        normalized_key = validate_object_key(object_key)
        entry: dict[str, object] = {
            "object_key": normalized_key,
            "context_type": context_type[:64],
            "context_id": context_id[:64],
            "error": str(error)[:500],
            "attempts": 1,
            "failed_at": datetime.now(timezone.utc).isoformat(),
        }
        with _retry_queue_lock:
            self._base_dir.mkdir(parents=True, exist_ok=True)
            with self._queue_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return entry

    def list_pending(self) -> list[dict[str, object]]:
        with _retry_queue_lock:
            if not self._queue_path.exists():
                return []
            entries: list[dict[str, object]] = []
            for raw_line in self._queue_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict) and parsed.get("object_key"):
                        entries.append(parsed)
                except json.JSONDecodeError:
                    logger.warning("Skipping malformed line in storage cleanup retry queue.")
            return entries

    def retry_pending(self, storage: ObjectStorageBackend) -> dict[str, int]:
        """Idempotently retries pending failed storage deletions and rewrites remaining failures."""
        with _retry_queue_lock:
            if not self._queue_path.exists():
                return {"retried": 0, "resolved": 0, "remaining": 0}
            pending: list[dict[str, object]] = []
            for raw_line in self._queue_path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    parsed = json.loads(line)
                    if isinstance(parsed, dict) and parsed.get("object_key"):
                        pending.append(parsed)
                except json.JSONDecodeError:
                    continue

            still_failed: list[dict[str, object]] = []
            resolved = 0
            for entry in pending:
                key = str(entry["object_key"])
                try:
                    normalized = validate_object_key(key)
                    storage.delete(normalized)
                    resolved += 1
                except Exception as exc:
                    updated = dict(entry)
                    updated["attempts"] = int(entry.get("attempts") or 1) + 1
                    updated["error"] = str(exc)[:500]
                    updated["last_retry_at"] = datetime.now(timezone.utc).isoformat()
                    still_failed.append(updated)

            tmp_path = self._queue_path.with_suffix(".jsonl.tmp")
            payload = "".join(json.dumps(item, sort_keys=True) + "\n" for item in still_failed)
            tmp_path.write_text(payload, encoding="utf-8")
            tmp_path.replace(self._queue_path)
            return {
                "retried": len(pending),
                "resolved": resolved,
                "remaining": len(still_failed),
            }


def can_delete_detection_record(
    record: AnimalDetection,
    principal: AuthenticatedPrincipal,
) -> bool:
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return True
    if principal.user_id is not None and record.uploaded_by_user_id is not None:
        return record.uploaded_by_user_id == principal.user_id
    return False


def can_delete_video_job(
    job: VideoDetectionJob,
    principal: AuthenticatedPrincipal,
) -> bool:
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return True
    if principal.user_id is not None and job.uploaded_by_user_id is not None:
        return job.uploaded_by_user_id == principal.user_id
    return False


def can_delete_history_embedding(
    db: Session,
    embedding: AnimalEmbedding,
    principal: AuthenticatedPrincipal,
) -> bool:
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return True
    if principal.user_id is None:
        return False
    if embedding.detection_id is not None:
        det = db.get(AnimalDetection, embedding.detection_id)
        if det is not None and det.uploaded_by_user_id == principal.user_id:
            return True
    if embedding.video_job_id is not None:
        job = db.get(VideoDetectionJob, embedding.video_job_id)
        if job is not None and job.uploaded_by_user_id == principal.user_id:
            return True
    return False


def can_delete_reid_match(
    db: Session,
    match: ReidMatch,
    principal: AuthenticatedPrincipal,
) -> bool:
    """Checks whether the authenticated principal can permanently delete a Re-ID match/review record."""
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return True
    if principal.user_id is None:
        return False
    if match.detection_id is not None:
        det = db.get(AnimalDetection, match.detection_id)
        if det is not None and det.uploaded_by_user_id == principal.user_id:
            return True
    if match.video_job_id is not None:
        job = db.get(VideoDetectionJob, match.video_job_id)
        if job is not None and job.uploaded_by_user_id == principal.user_id:
            return True
    if match.embedding_id is not None:
        emb = db.get(AnimalEmbedding, match.embedding_id)
        if emb is not None:
            return can_delete_history_embedding(db, emb, principal)
    return False


def can_delete_animal_identity(
    db: Session,
    identity: AnimalIdentity,
    principal: AuthenticatedPrincipal,
) -> bool:
    """Checks whether the authenticated principal can permanently delete an AnimalIdentity."""
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return True
    if principal.user_id is None:
        return False

    # Operators may only delete an identity when every linked embedding belongs to
    # an image/video they uploaded themselves (and no CCTV records are attached).
    embeddings = list(
        db.execute(
            select(AnimalEmbedding).where(AnimalEmbedding.animal_identity_id == identity.id)
        )
        .scalars()
        .all()
    )
    if not embeddings:
        return False
    for emb in embeddings:
        if not can_delete_history_embedding(db, emb, principal):
            return False
    return True


def ensure_video_job_not_running(job: VideoDetectionJob) -> None:
    if (job.status or "").strip().lower() in ACTIVE_VIDEO_JOB_STATUSES:
        raise ActiveVideoJobConflictError(
            "Cannot delete a video detection job while it is queued, currently processing, or cancelling. "
            "Wait for processing or cancellation to finish before deleting."
        )


def find_storage_key_reference_reason(
    db: Session,
    object_key: str,
    *,
    exclude_detection_id: uuid.UUID | None = None,
    exclude_video_job_id: uuid.UUID | None = None,
    exclude_embedding_ids: set[uuid.UUID] | None = None,
) -> str | None:
    """Checks all tables for any remaining reference to a storage object key."""
    clean_key = (object_key or "").strip()
    if not clean_key:
        return None

    reasons: list[str] = []

    det_stmt = select(func.count(AnimalDetection.id)).where(
        AnimalDetection.image_object_key == clean_key,
        AnimalDetection.is_deleted.is_(False),
    )
    if exclude_detection_id is not None:
        det_stmt = det_stmt.where(AnimalDetection.id != exclude_detection_id)
    if int(db.execute(det_stmt).scalar_one() or 0) > 0:
        reasons.append("another image detection record")

    emb_stmt = select(func.count(AnimalEmbedding.id)).where(
        AnimalEmbedding.crop_object_key == clean_key
    )
    if exclude_embedding_ids:
        emb_stmt = emb_stmt.where(AnimalEmbedding.id.notin_(list(exclude_embedding_ids)))
    if int(db.execute(emb_stmt).scalar_one() or 0) > 0:
        reasons.append("animal identity reference embedding(s)")

    ident_count = int(
        db.execute(
            select(func.count(AnimalIdentity.id)).where(
                AnimalIdentity.primary_crop_object_key == clean_key
            )
        ).scalar_one()
        or 0
    )
    if ident_count > 0:
        reasons.append("animal identity profile cover image")

    video_stmt = select(func.count(VideoDetectionJob.id)).where(
        VideoDetectionJob.is_deleted.is_(False),
        or_(
            VideoDetectionJob.source_video_object_key == clean_key,
            VideoDetectionJob.processed_video_object_key == clean_key,
            VideoDetectionJob.thumbnail_object_key == clean_key,
        ),
    )
    if exclude_video_job_id is not None:
        video_stmt = video_stmt.where(VideoDetectionJob.id != exclude_video_job_id)
    if int(db.execute(video_stmt).scalar_one() or 0) > 0:
        reasons.append("another video detection job")

    cctv_event_count = int(
        db.execute(
            select(func.count(CctvDetectionEvent.id)).where(
                CctvDetectionEvent.snapshot_object_key == clean_key
            )
        ).scalar_one()
        or 0
    )
    if cctv_event_count > 0:
        reasons.append("CCTV detection event snapshot(s)")

    cctv_cam_count = int(
        db.execute(
            select(func.count(CctvCamera.id)).where(
                CctvCamera.latest_preview_object_key == clean_key
            )
        ).scalar_one()
        or 0
    )
    if cctv_cam_count > 0:
        reasons.append("CCTV camera preview frame")

    sighting_url_count = int(
        db.execute(
            select(func.count(Sighting.id)).where(
                Sighting.photo_url.is_not(None),
                Sighting.photo_url.contains(clean_key),
            )
        ).scalar_one()
        or 0
    )
    if sighting_url_count > 0:
        reasons.append("linked sighting media")

    alert_url_count = int(
        db.execute(
            select(func.count(Alert.id)).where(
                Alert.image_url.is_not(None),
                Alert.image_url.contains(clean_key),
            )
        ).scalar_one()
        or 0
    )
    if alert_url_count > 0:
        reasons.append("linked alert media")

    if not reasons:
        return None
    return "Preserved in storage because asset is still referenced by " + ", ".join(reasons) + "."


def _find_detection_linked_operational_reason(
    db: Session,
    record: AnimalDetection,
) -> str | None:
    """Checks whether operational Sighting or Alert records reference this detection's image."""
    reasons: list[str] = []
    det_id_str = str(record.id)

    sighting_count = int(
        db.execute(
            select(func.count(Sighting.id)).where(
                or_(
                    Sighting.animal_detection_id == record.id,
                    Sighting.id == record.generated_sighting_id
                    if record.generated_sighting_id is not None
                    else False,
                    Sighting.photo_url.contains(det_id_str),
                )
            )
        ).scalar_one()
        or 0
    )
    if sighting_count > 0:
        reasons.append("linked sighting record(s)")

    alert_id_uuids: list[uuid.UUID] = []
    raw_alert_ids = record.generated_alert_ids
    if isinstance(raw_alert_ids, (list, tuple, set)):
        iterable_alert_ids = raw_alert_ids
    elif raw_alert_ids is not None:
        iterable_alert_ids = (raw_alert_ids,)
    else:
        iterable_alert_ids = ()
    for raw_id in iterable_alert_ids:
        try:
            alert_id_uuids.append(uuid.UUID(str(raw_id)))
        except (ValueError, TypeError):
            continue

    alert_conditions = [
        Alert.animal_detection_id == record.id,
        Alert.image_url.contains(det_id_str),
    ]
    if alert_id_uuids:
        alert_conditions.append(Alert.id.in_(alert_id_uuids))

    alert_count = int(
        db.execute(select(func.count(Alert.id)).where(or_(*alert_conditions))).scalar_one() or 0
    )
    if alert_count > 0:
        reasons.append("linked alert record(s)")

    if not reasons:
        return None
    return "Preserved source media because it is referenced by " + ", ".join(reasons) + "."


def preserve_review_logs_for_matches(db: Session, match_ids: list[uuid.UUID]) -> int:
    """Detaches IdentityReviewLog rows before deleting ReidMatch rows so audit logs survive."""
    if not match_ids:
        return 0
    result = db.execute(
        update(IdentityReviewLog)
        .where(IdentityReviewLog.match_id.in_(match_ids))
        .values(match_id=None)
    )
    return int(result.rowcount or 0)


def recalculate_animal_identity_metrics(
    db: Session,
    identity_id: uuid.UUID,
) -> AnimalIdentity | None:
    """Recalculates counts and cover crop for an AnimalIdentity without ever deleting it."""
    identity = db.get(AnimalIdentity, identity_id)
    if identity is None:
        return None

    remaining_embeddings = list(
        db.execute(
            select(AnimalEmbedding)
            .where(AnimalEmbedding.animal_identity_id == identity_id)
            .order_by(AnimalEmbedding.observed_at.desc(), AnimalEmbedding.created_at.desc())
        )
        .scalars()
        .all()
    )

    remaining_sightings = list(
        db.execute(
            select(Sighting.timestamp)
            .where(Sighting.animal_identity_id == identity_id)
            .order_by(Sighting.timestamp.asc())
        )
        .scalars()
        .all()
    )

    reference_embeddings = [e for e in remaining_embeddings if e.is_reference]
    identity.reference_image_count = len(reference_embeddings)
    identity.total_sightings = max(len(remaining_sightings), len(remaining_embeddings))

    valid_crop_keys = {e.crop_object_key for e in remaining_embeddings if e.crop_object_key}
    if identity.primary_crop_object_key not in valid_crop_keys:
        if reference_embeddings:
            identity.primary_crop_object_key = reference_embeddings[0].crop_object_key
        elif remaining_embeddings:
            identity.primary_crop_object_key = remaining_embeddings[0].crop_object_key
        else:
            identity.primary_crop_object_key = None

    timestamps: list[datetime] = []
    for emb in remaining_embeddings:
        ts = emb.observed_at or emb.created_at
        if ts is not None:
            timestamps.append(ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc))
    for ts in remaining_sightings:
        if ts is not None:
            timestamps.append(ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc))

    if timestamps:
        identity.first_seen_at = min(timestamps)
        identity.last_seen_at = max(timestamps)

    return identity


def is_identity_removable_empty_provisional(
    db: Session,
    identity: AnimalIdentity,
) -> bool:
    """Returns True ONLY if an AnimalIdentity is an unconfirmed provisional record with zero remaining references.

    Always preserves:
    - Confirmed/verified or non-provisional identities (e.g. 'confirmed', 'verified', 'auto_matched')
    - Merged identities or canonical identities referenced by merged child profiles
    - Provisional identities with any remaining embedding, Re-ID match, sighting, alert, CCTV event,
      video detection event, IoT event, or primary crop reference.

    Note: Historical IdentityReviewLog audit rows are preserved independently with detached
    foreign keys (`animal_identity_id=None`, `previous_animal_id=None`) when an empty
    provisional identity is cleaned up, consistent with `delete_animal_identity_permanently`.
    """
    if (identity.status or "").strip().lower() == "merged":
        return False
    norm_verification = (identity.verification_status or "").strip().lower()
    if (
        norm_verification in CONFIRMED_VERIFICATION_STATUSES
        or norm_verification not in PROVISIONAL_VERIFICATION_STATUSES
    ):
        return False
    if identity.primary_crop_object_key:
        return False

    identity_id = identity.id
    reference_checks = (
        select(1).where(AnimalEmbedding.animal_identity_id == identity_id).limit(1),
        select(1)
        .where(
            or_(
                ReidMatch.matched_animal_id == identity_id,
                ReidMatch.suggested_animal_id == identity_id,
            )
        )
        .limit(1),
        select(1).where(Sighting.animal_identity_id == identity_id).limit(1),
        select(1).where(Alert.animal_identity_id == identity_id).limit(1),
        select(1).where(CctvDetectionEvent.animal_identity_id == identity_id).limit(1),
        select(1).where(VideoDetectionEvent.animal_identity_id == identity_id).limit(1),
        select(1).where(IotEventRecord.animal_identity_id == identity_id).limit(1),
        select(1).where(AnimalIdentity.merged_into_identity_id == identity_id).limit(1),
    )
    for query in reference_checks:
        if db.execute(query).first() is not None:
            return False

    return True


def cleanup_empty_provisional_identity_if_unreferenced(
    db: Session,
    identity_id: uuid.UUID,
) -> bool:
    """Safely removes an empty, unreferenced provisional AnimalIdentity inside the active transaction."""
    identity = db.get(AnimalIdentity, identity_id)
    if identity is None:
        return False
    if not is_identity_removable_empty_provisional(db, identity):
        return False
    # Preserve compliance audit logs by detaching identity foreign keys before deletion.
    db.execute(
        update(IdentityReviewLog)
        .where(IdentityReviewLog.animal_identity_id == identity_id)
        .values(animal_identity_id=None)
    )
    db.execute(
        update(IdentityReviewLog)
        .where(IdentityReviewLog.previous_animal_id == identity_id)
        .values(previous_animal_id=None)
    )
    db.flush()
    db.delete(identity)
    db.flush()
    return True


def execute_post_commit_storage_cleanup(
    storage: ObjectStorageBackend,
    settings: Settings,
    keys_to_delete: list[str],
    *,
    preserved_keys: dict[str, str] | None = None,
    context_type: str,
    context_id: str,
) -> StorageCleanupOutcome:
    """Deletes unreferenced storage keys after DB commit; records any failures for retry."""
    outcome = StorageCleanupOutcome(preserved_keys=dict(preserved_keys or {}))
    seen: set[str] = set()
    failure_store: StorageCleanupFailureStore | None = None

    for raw_key in keys_to_delete:
        clean = (raw_key or "").strip()
        if not clean or clean in seen:
            continue
        seen.add(clean)
        try:
            validated = validate_object_key(clean)
            storage.delete(validated)
            outcome.cleaned_keys.append(validated)
        except Exception as exc:
            outcome.failed_keys[clean] = str(exc)
            logger.warning(
                "Post-commit storage deletion failed; queued for retry context=%s:%s key=%s err=%s",
                context_type,
                context_id,
                clean,
                exc,
            )
            try:
                if failure_store is None:
                    failure_store = StorageCleanupFailureStore(settings.local_storage_dir)
                failure_store.record_failure(
                    clean,
                    context_type=context_type,
                    context_id=context_id,
                    error=str(exc),
                )
            except Exception:
                logger.exception(
                    "Unable to persist storage cleanup failure entry for key=%s", clean
                )

    return outcome


def delete_image_detection_permanently(
    db: Session,
    record: AnimalDetection,
    *,
    principal: AuthenticatedPrincipal,
    storage: ObjectStorageBackend,
    settings: Settings,
    reason: str | None = None,
) -> ImagePermanentDeleteResult:
    """Permanently removes an image detection record, orphaned Re-ID links, and unused media.

    Preserves sightings, alerts, incidents, compliance audit logs, animal identities,
    and any media asset still referenced elsewhere.
    """
    if not can_delete_detection_record(record, principal):
        raise MediaCleanupPermissionError(
            "Insufficient permissions. Only the uploader, a reviewer, or an administrator "
            "can delete this detection record."
        )

    now = datetime.now(timezone.utc)
    det_id = record.id
    source_filename = record.source_filename
    source_image_key = record.image_object_key
    _ = reason  # Reserved for audit logging below

    preserved_keys: dict[str, str] = {}
    keys_to_delete: list[str] = []
    affected_identity_ids: set[uuid.UUID] = set()
    reid_deleted_count = 0

    try:
        operational_reason = _find_detection_linked_operational_reason(db, record)

        embeddings = list(
            db.execute(
                select(AnimalEmbedding).where(AnimalEmbedding.detection_id == det_id)
            )
            .scalars()
            .all()
        )
        emb_ids = [e.id for e in embeddings]
        candidate_crop_keys = [e.crop_object_key for e in embeddings if e.crop_object_key]

        match_conditions = [ReidMatch.detection_id == det_id]
        if emb_ids:
            match_conditions.append(ReidMatch.embedding_id.in_(emb_ids))
        matches = list(
            db.execute(select(ReidMatch).where(or_(*match_conditions))).scalars().all()
        )
        match_ids = [m.id for m in matches]

        for emb in embeddings:
            if emb.animal_identity_id is not None:
                affected_identity_ids.add(emb.animal_identity_id)
        for match in matches:
            if match.matched_animal_id is not None:
                affected_identity_ids.add(match.matched_animal_id)
            if match.suggested_animal_id is not None:
                affected_identity_ids.add(match.suggested_animal_id)

        # Preserve compliance review logs before deleting matches.
        preserve_review_logs_for_matches(db, match_ids)

        # Detach operational records without deleting them.
        db.execute(
            update(Sighting)
            .where(Sighting.animal_detection_id == det_id)
            .values(animal_detection_id=None)
        )
        db.execute(
            update(Alert)
            .where(Alert.animal_detection_id == det_id)
            .values(animal_detection_id=None)
        )
        db.execute(
            update(VideoDetectionJob)
            .where(VideoDetectionJob.summary_detection_id == det_id)
            .values(summary_detection_id=None)
        )

        # Clear any defensive back-pointers on video/CCTV events before removing embeddings/matches.
        if emb_ids:
            db.execute(
                update(VideoDetectionEvent)
                .where(VideoDetectionEvent.embedding_id.in_(emb_ids))
                .values(embedding_id=None)
            )
            db.execute(
                update(CctvDetectionEvent)
                .where(CctvDetectionEvent.embedding_id.in_(emb_ids))
                .values(embedding_id=None)
            )
        if match_ids:
            db.execute(
                update(VideoDetectionEvent)
                .where(VideoDetectionEvent.reid_match_id.in_(match_ids))
                .values(reid_match_id=None)
            )
            db.execute(
                update(CctvDetectionEvent)
                .where(CctvDetectionEvent.reid_match_id.in_(match_ids))
                .values(reid_match_id=None)
            )

        # Flush leaf-to-parent so DB ON DELETE CASCADE never removes child rows
        # ahead of pending ORM DELETE statements.
        for match in matches:
            db.delete(match)
        if matches:
            db.flush()
        for emb in embeddings:
            db.delete(emb)
        if embeddings:
            db.flush()
        reid_deleted_count = len(matches) + len(embeddings)

        db.delete(record)
        db.flush()

        for identity_id in affected_identity_ids:
            recalculate_animal_identity_metrics(db, identity_id)
        db.flush()

        removed_identity_ids: list[uuid.UUID] = []
        for identity_id in sorted(affected_identity_ids, key=str):
            if cleanup_empty_provisional_identity_if_unreferenced(db, identity_id):
                removed_identity_ids.append(identity_id)

        # Evaluate storage references AFTER staging all DB deletions and metric updates.
        if source_image_key:
            if operational_reason:
                preserved_keys[source_image_key] = operational_reason
            else:
                shared_reason = find_storage_key_reference_reason(db, source_image_key)
                if shared_reason:
                    preserved_keys[source_image_key] = shared_reason
                else:
                    keys_to_delete.append(source_image_key)

        for crop_key in candidate_crop_keys:
            if crop_key in preserved_keys:
                continue
            shared_reason = find_storage_key_reference_reason(db, crop_key)
            if shared_reason:
                preserved_keys[crop_key] = shared_reason
            else:
                keys_to_delete.append(crop_key)

        db.commit()
    except Exception:
        db.rollback()
        raise

    storage_outcome = execute_post_commit_storage_cleanup(
        storage,
        settings,
        keys_to_delete,
        preserved_keys=preserved_keys,
        context_type="image_detection",
        context_id=str(det_id),
    )

    normalized_source_key: str | None = None
    if source_image_key:
        try:
            normalized_source_key = validate_object_key(source_image_key)
        except Exception:
            normalized_source_key = source_image_key
    source_cleaned = bool(
        normalized_source_key and normalized_source_key in storage_outcome.cleaned_keys
    )
    preserved_reason = preserved_keys.get(source_image_key) if source_image_key else None
    if preserved_reason is None and preserved_keys:
        preserved_reason = next(iter(preserved_keys.values()))

    logger.info(
        "Permanently deleted image detection id=%s actor=%s reid_deleted=%d storage_cleaned=%d preserved=%d failed=%d",
        det_id,
        principal.audit_label,
        reid_deleted_count,
        storage_outcome.cleaned_count,
        storage_outcome.preserved_count,
        storage_outcome.failed_count,
    )
    return ImagePermanentDeleteResult(
        id=det_id,
        source_filename=source_filename,
        deleted_at=now,
        deleted_by=principal.audit_label,
        records_deleted=1,
        reid_records_deleted=reid_deleted_count,
        affected_identity_ids=sorted(affected_identity_ids, key=str),
        removed_identity_ids=removed_identity_ids,
        storage_cleaned=source_cleaned,
        storage_objects_cleaned=storage_outcome.cleaned_count,
        storage_objects_preserved=storage_outcome.preserved_count,
        storage_cleanup_failed=storage_outcome.failed_count,
        storage_preserved_reason=preserved_reason,
    )


def delete_video_detection_job_permanently(
    db: Session,
    job: VideoDetectionJob,
    *,
    principal: AuthenticatedPrincipal,
    storage: ObjectStorageBackend,
    settings: Settings,
    reason: str | None = None,
) -> VideoPermanentDeleteResult:
    """Permanently deletes a finished video detection job, its events, Re-ID records, and unused media.

    Blocks deletion of queued or processing jobs with ActiveVideoJobConflictError.
    Preserves AnimalIdentity profiles, sightings, alerts, compliance logs, and shared media.
    """
    if not can_delete_video_job(job, principal):
        raise MediaCleanupPermissionError(
            "Insufficient permissions. Only the uploader, a reviewer, or an administrator "
            "can delete this video detection job."
        )

    ensure_video_job_not_running(job)

    now = datetime.now(timezone.utc)
    job_id = job.id
    source_filename = job.source_filename
    _ = reason

    candidate_video_keys = [
        k
        for k in (
            job.source_video_object_key,
            job.processed_video_object_key,
            job.thumbnail_object_key,
        )
        if k
    ]
    preserved_keys: dict[str, str] = {}
    keys_to_delete: list[str] = []
    affected_identity_ids: set[uuid.UUID] = set()

    try:
        events = list(
            db.execute(
                select(VideoDetectionEvent).where(VideoDetectionEvent.job_id == job_id)
            )
            .scalars()
            .all()
        )
        event_ids = [ev.id for ev in events]

        emb_conditions = [AnimalEmbedding.video_job_id == job_id]
        if event_ids:
            emb_conditions.append(AnimalEmbedding.video_event_id.in_(event_ids))
        embeddings = list(
            db.execute(select(AnimalEmbedding).where(or_(*emb_conditions))).scalars().all()
        )
        emb_ids = [e.id for e in embeddings]
        candidate_crop_keys = [e.crop_object_key for e in embeddings if e.crop_object_key]

        match_conditions = [ReidMatch.video_job_id == job_id]
        if event_ids:
            match_conditions.append(ReidMatch.video_event_id.in_(event_ids))
        if emb_ids:
            match_conditions.append(ReidMatch.embedding_id.in_(emb_ids))
        matches = list(
            db.execute(select(ReidMatch).where(or_(*match_conditions))).scalars().all()
        )
        match_ids = [m.id for m in matches]

        for ev in events:
            if ev.animal_identity_id is not None:
                affected_identity_ids.add(ev.animal_identity_id)
        for emb in embeddings:
            if emb.animal_identity_id is not None:
                affected_identity_ids.add(emb.animal_identity_id)
        for match in matches:
            if match.matched_animal_id is not None:
                affected_identity_ids.add(match.matched_animal_id)
            if match.suggested_animal_id is not None:
                affected_identity_ids.add(match.suggested_animal_id)

        preserve_review_logs_for_matches(db, match_ids)

        if emb_ids:
            db.execute(
                update(CctvDetectionEvent)
                .where(CctvDetectionEvent.embedding_id.in_(emb_ids))
                .values(embedding_id=None)
            )
        if match_ids:
            db.execute(
                update(CctvDetectionEvent)
                .where(CctvDetectionEvent.reid_match_id.in_(match_ids))
                .values(reid_match_id=None)
            )

        for match in matches:
            db.delete(match)
        if matches:
            db.flush()
        for emb in embeddings:
            db.delete(emb)
        if embeddings:
            db.flush()
        for ev in events:
            db.delete(ev)
        if events:
            db.flush()
        db.delete(job)
        db.flush()

        for identity_id in affected_identity_ids:
            recalculate_animal_identity_metrics(db, identity_id)
        db.flush()

        removed_identity_ids: list[uuid.UUID] = []
        for identity_id in sorted(affected_identity_ids, key=str):
            if cleanup_empty_provisional_identity_if_unreferenced(db, identity_id):
                removed_identity_ids.append(identity_id)

        for key in [*candidate_video_keys, *candidate_crop_keys]:
            if key in preserved_keys:
                continue
            shared_reason = find_storage_key_reference_reason(db, key)
            if shared_reason:
                preserved_keys[key] = shared_reason
            else:
                keys_to_delete.append(key)

        db.commit()
    except Exception:
        db.rollback()
        raise

    storage_outcome = execute_post_commit_storage_cleanup(
        storage,
        settings,
        keys_to_delete,
        preserved_keys=preserved_keys,
        context_type="video_detection",
        context_id=str(job_id),
    )

    logger.info(
        "Permanently deleted video job id=%s actor=%s events=%d reid=%d storage_cleaned=%d preserved=%d failed=%d",
        job_id,
        principal.audit_label,
        len(events),
        len(matches) + len(embeddings),
        storage_outcome.cleaned_count,
        storage_outcome.preserved_count,
        storage_outcome.failed_count,
    )
    return VideoPermanentDeleteResult(
        id=job_id,
        source_filename=source_filename,
        deleted_at=now,
        deleted_by=principal.audit_label,
        events_deleted=len(events),
        reid_records_deleted=len(matches) + len(embeddings),
        affected_identity_ids=sorted(affected_identity_ids, key=str),
        removed_identity_ids=removed_identity_ids,
        storage_objects_cleaned=storage_outcome.cleaned_count,
        storage_objects_preserved=storage_outcome.preserved_count,
        storage_cleanup_failed=storage_outcome.failed_count,
    )


def delete_animal_history_items(
    db: Session,
    *,
    animal_id: uuid.UUID,
    history_item_ids: list[uuid.UUID] | None = None,
    clear_all: bool = False,
    source_type: str | None = None,
    principal: AuthenticatedPrincipal,
    storage: ObjectStorageBackend,
    settings: Settings,
    reason: str | None = None,
    require_exact_match: bool = False,
) -> AnimalHistoryCleanupResult:
    """Permanently deletes selected or all detection history entries for an AnimalIdentity.

    Never deletes the AnimalIdentity itself, never deletes unrelated animals, CCTV events,
    sightings, alerts, or compliance review logs, and preserves any media referenced elsewhere.
    """
    identity = db.get(AnimalIdentity, animal_id)
    if identity is None:
        raise MediaCleanupNotFoundError("Animal identity not found.")

    now = datetime.now(timezone.utc)
    _ = reason

    animal_code = identity.animal_code
    stmt = select(AnimalEmbedding).where(AnimalEmbedding.animal_identity_id == animal_id)
    if source_type and source_type.strip().lower() in {"image", "video", "cctv"}:
        stmt = stmt.where(AnimalEmbedding.source_type == source_type.strip().lower())
    if not clear_all:
        requested_ids = list(dict.fromkeys(history_item_ids or []))
        if not requested_ids:
            return AnimalHistoryCleanupResult(
                animal_id=animal_id,
                animal_code=animal_code,
                cleared_count=0,
                skipped_unauthorized_count=0,
                preserved_identity=True,
                identity_removed=False,
                remaining_history_count=int(
                    db.execute(
                        select(func.count(AnimalEmbedding.id)).where(
                            AnimalEmbedding.animal_identity_id == animal_id
                        )
                    ).scalar_one()
                    or 0
                ),
                updated_reference_image_count=identity.reference_image_count,
                updated_total_sightings=identity.total_sightings,
                storage_objects_cleaned=0,
                storage_objects_preserved=0,
                storage_cleanup_failed=0,
                deleted_at=now,
                deleted_by=principal.audit_label,
            )
        stmt = stmt.where(AnimalEmbedding.id.in_(requested_ids))

    matched_embeddings = list(db.execute(stmt).scalars().all())
    if require_exact_match and not matched_embeddings:
        raise MediaCleanupNotFoundError(
            "Detection history record not found for this animal profile."
        )

    eligible: list[AnimalEmbedding] = []
    skipped_unauthorized = 0
    for emb in matched_embeddings:
        if can_delete_history_embedding(db, emb, principal):
            eligible.append(emb)
        else:
            skipped_unauthorized += 1

    if require_exact_match and skipped_unauthorized > 0 and not eligible:
        raise MediaCleanupPermissionError(
            "Insufficient permissions. Only the uploader, a reviewer, or an administrator "
            "can delete this detection history record."
        )

    if not eligible and skipped_unauthorized > 0 and not clear_all:
        raise MediaCleanupPermissionError(
            "Insufficient permissions to delete the selected detection history record(s)."
        )

    if not eligible:
        remaining_count = int(
            db.execute(
                select(func.count(AnimalEmbedding.id)).where(
                    AnimalEmbedding.animal_identity_id == animal_id
                )
            ).scalar_one()
            or 0
        )
        identity_removed = False
        updated_ref_count = identity.reference_image_count
        updated_total_sightings = identity.total_sightings
        if clear_all and source_type is None and skipped_unauthorized == 0 and remaining_count == 0:
            try:
                recalculate_animal_identity_metrics(db, animal_id)
                db.flush()
                updated_ref_count = identity.reference_image_count
                updated_total_sightings = identity.total_sightings
                identity_removed = cleanup_empty_provisional_identity_if_unreferenced(
                    db, animal_id
                )
                if identity_removed:
                    db.commit()
            except Exception:
                db.rollback()
                raise
        return AnimalHistoryCleanupResult(
            animal_id=animal_id,
            animal_code=animal_code,
            cleared_count=0,
            skipped_unauthorized_count=skipped_unauthorized,
            preserved_identity=not identity_removed,
            identity_removed=identity_removed,
            remaining_history_count=remaining_count,
            updated_reference_image_count=updated_ref_count,
            updated_total_sightings=updated_total_sightings,
            storage_objects_cleaned=0,
            storage_objects_preserved=0,
            storage_cleanup_failed=0,
            deleted_at=now,
            deleted_by=principal.audit_label,
        )

    # Protect running video jobs before mutating anything.
    linked_video_job_ids = {e.video_job_id for e in eligible if e.video_job_id is not None}
    if linked_video_job_ids:
        linked_jobs = list(
            db.execute(
                select(VideoDetectionJob).where(
                    VideoDetectionJob.id.in_(list(linked_video_job_ids))
                )
            )
            .scalars()
            .all()
        )
        for job in linked_jobs:
            ensure_video_job_not_running(job)

    preserved_keys: dict[str, str] = {}
    keys_to_delete: list[str] = []

    try:
        emb_ids = [e.id for e in eligible]
        candidate_crop_keys = [e.crop_object_key for e in eligible if e.crop_object_key]

        matches = list(
            db.execute(select(ReidMatch).where(ReidMatch.embedding_id.in_(emb_ids)))
            .scalars()
            .all()
        )
        match_ids = [m.id for m in matches]

        # Preserve compliance audit records before deleting matches.
        preserve_review_logs_for_matches(db, match_ids)

        # Detach video/CCTV event links without deleting CCTV events or video jobs.
        db.execute(
            update(VideoDetectionEvent)
            .where(VideoDetectionEvent.embedding_id.in_(emb_ids))
            .values(
                embedding_id=None,
                reid_match_id=None,
                animal_identity_id=None,
                animal_code=None,
            )
        )
        db.execute(
            update(CctvDetectionEvent)
            .where(CctvDetectionEvent.embedding_id.in_(emb_ids))
            .values(
                embedding_id=None,
                reid_match_id=None,
                animal_identity_id=None,
                animal_code=None,
            )
        )
        if match_ids:
            db.execute(
                update(VideoDetectionEvent)
                .where(VideoDetectionEvent.reid_match_id.in_(match_ids))
                .values(reid_match_id=None)
            )
            db.execute(
                update(CctvDetectionEvent)
                .where(CctvDetectionEvent.reid_match_id.in_(match_ids))
                .values(reid_match_id=None)
            )

        for match in matches:
            db.delete(match)
        if matches:
            db.flush()
        for emb in eligible:
            db.delete(emb)
        db.flush()

        # Recalculate identity counters/cover crop, then safely remove only if empty & unreferenced provisional.
        recalculate_animal_identity_metrics(db, animal_id)
        db.flush()

        updated_ref_count = identity.reference_image_count
        updated_total_sightings = identity.total_sightings
        identity_removed = cleanup_empty_provisional_identity_if_unreferenced(db, animal_id)

        for crop_key in candidate_crop_keys:
            if crop_key in preserved_keys:
                continue
            shared_reason = find_storage_key_reference_reason(db, crop_key)
            if shared_reason:
                preserved_keys[crop_key] = shared_reason
            else:
                keys_to_delete.append(crop_key)

        remaining_count = int(
            db.execute(
                select(func.count(AnimalEmbedding.id)).where(
                    AnimalEmbedding.animal_identity_id == animal_id
                )
            ).scalar_one()
            or 0
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    storage_outcome = execute_post_commit_storage_cleanup(
        storage,
        settings,
        keys_to_delete,
        preserved_keys=preserved_keys,
        context_type="animal_history",
        context_id=str(animal_id),
    )

    logger.info(
        "Cleared animal history animal=%s (%s) actor=%s cleared=%d skipped=%d remaining=%d identity_removed=%s storage_cleaned=%d preserved=%d failed=%d",
        animal_code,
        animal_id,
        principal.audit_label,
        len(eligible),
        skipped_unauthorized,
        remaining_count,
        identity_removed,
        storage_outcome.cleaned_count,
        storage_outcome.preserved_count,
        storage_outcome.failed_count,
    )
    return AnimalHistoryCleanupResult(
        animal_id=animal_id,
        animal_code=animal_code,
        cleared_count=len(eligible),
        skipped_unauthorized_count=skipped_unauthorized,
        preserved_identity=not identity_removed,
        identity_removed=identity_removed,
        remaining_history_count=remaining_count,
        updated_reference_image_count=updated_ref_count,
        updated_total_sightings=updated_total_sightings,
        storage_objects_cleaned=storage_outcome.cleaned_count,
        storage_objects_preserved=storage_outcome.preserved_count,
        storage_cleanup_failed=storage_outcome.failed_count,
        deleted_at=now,
        deleted_by=principal.audit_label,
    )


def delete_reid_match_permanently(
    db: Session,
    *,
    match_id: uuid.UUID,
    principal: AuthenticatedPrincipal,
    storage: ObjectStorageBackend,
    settings: Settings,
    reason: str | None = None,
) -> ReidMatchPermanentDeleteResult:
    """Permanently deletes an individual Re-ID review/detection record and its exclusively owned media.

    Behavior by source type:
    - Image detection where this record is the sole detection/match on the uploaded image:
      delegates to `delete_image_detection_permanently` so the AnimalDetection row, original uploaded
      image (if unreferenced), crop, embedding, match, and empty unreferenced provisional identity
      are cleaned atomically.
    - Image detection sharing a multi-animal photo with other matches/embeddings:
      deletes ONLY this match/embedding and its exclusive crop while keeping the parent image and
      other animals intact.
    - Video-derived detection:
      deletes ONLY this match/embedding and its exclusive crop, detaches the linked VideoDetectionEvent
      Re-ID link, and NEVER deletes the parent VideoDetectionJob or original/processed video files.
    - CCTV-derived detection:
      deletes ONLY this match/embedding and its exclusive crop while preserving CctvDetectionEvent,
      CctvCamera, and CCTV snapshots.

    Idempotent: if `match_id` no longer exists, returns `status='already_deleted'` without error.
    """
    now = datetime.now(timezone.utc)
    match = db.get(ReidMatch, match_id)
    if match is None:
        return ReidMatchPermanentDeleteResult(
            id=match_id,
            status="already_deleted",
            source_type="image",
            species="",
            deleted_source_detection=False,
            records_deleted=0,
            reid_records_deleted=0,
            affected_identity_ids=[],
            removed_identity_ids=[],
            preserved_identity=True,
            identity_removed=False,
            storage_objects_cleaned=0,
            storage_objects_preserved=0,
            storage_cleanup_failed=0,
            storage_preserved_reason=None,
            deleted_at=now,
            deleted_by=principal.audit_label,
        )

    if not can_delete_reid_match(db, match, principal):
        raise MediaCleanupPermissionError(
            "Insufficient permissions. Only the uploader, a reviewer, or an administrator "
            "can delete this detection record."
        )

    source_type = (match.source_type or "image").strip().lower()
    species = match.species
    embedding_id = match.embedding_id

    # 1. Uploaded image source: if this match is the sole Re-ID record on the parent AnimalDetection,
    #    permanently remove the parent AnimalDetection + exclusively owned original image + crop.
    if source_type == "image" and match.detection_id is not None:
        parent_det = db.get(AnimalDetection, match.detection_id)
        if parent_det is not None:
            other_matches_count = int(
                db.execute(
                    select(func.count(ReidMatch.id)).where(
                        ReidMatch.detection_id == parent_det.id,
                        ReidMatch.id != match.id,
                    )
                ).scalar_one()
                or 0
            )
            other_embs_stmt = select(func.count(AnimalEmbedding.id)).where(
                AnimalEmbedding.detection_id == parent_det.id
            )
            if embedding_id is not None:
                other_embs_stmt = other_embs_stmt.where(AnimalEmbedding.id != embedding_id)
            other_embs_count = int(db.execute(other_embs_stmt).scalar_one() or 0)

            if other_matches_count == 0 and other_embs_count == 0:
                img_res = delete_image_detection_permanently(
                    db,
                    parent_det,
                    principal=principal,
                    storage=storage,
                    settings=settings,
                    reason=reason,
                )
                return ReidMatchPermanentDeleteResult(
                    id=match_id,
                    status="deleted",
                    source_type=source_type,
                    species=species,
                    deleted_source_detection=True,
                    records_deleted=img_res.records_deleted,
                    reid_records_deleted=img_res.reid_records_deleted,
                    affected_identity_ids=img_res.affected_identity_ids,
                    removed_identity_ids=img_res.removed_identity_ids,
                    preserved_identity=not bool(img_res.removed_identity_ids),
                    identity_removed=bool(img_res.removed_identity_ids),
                    storage_objects_cleaned=img_res.storage_objects_cleaned,
                    storage_objects_preserved=img_res.storage_objects_preserved,
                    storage_cleanup_failed=img_res.storage_cleanup_failed,
                    storage_preserved_reason=img_res.storage_preserved_reason,
                    deleted_at=img_res.deleted_at,
                    deleted_by=img_res.deleted_by,
                )

    # 2. Protect actively running video jobs before mutating video-derived records.
    if match.video_job_id is not None:
        parent_job = db.get(VideoDetectionJob, match.video_job_id)
        if parent_job is not None:
            ensure_video_job_not_running(parent_job)

    preserved_keys: dict[str, str] = {}
    keys_to_delete: list[str] = []
    affected_identity_ids: set[uuid.UUID] = set()
    removed_identity_ids: list[uuid.UUID] = []
    reid_deleted_count = 0

    try:
        emb = db.get(AnimalEmbedding, embedding_id) if embedding_id is not None else None
        can_delete_emb = False
        if emb is not None:
            other_match_using_emb = int(
                db.execute(
                    select(func.count(ReidMatch.id)).where(
                        ReidMatch.embedding_id == emb.id,
                        ReidMatch.id != match.id,
                    )
                ).scalar_one()
                or 0
            )
            can_delete_emb = other_match_using_emb == 0

        if match.matched_animal_id is not None:
            affected_identity_ids.add(match.matched_animal_id)
        if match.suggested_animal_id is not None:
            affected_identity_ids.add(match.suggested_animal_id)
        if emb is not None and emb.animal_identity_id is not None:
            affected_identity_ids.add(emb.animal_identity_id)

        candidate_crop_keys: list[str] = []
        if emb is not None and can_delete_emb and emb.crop_object_key:
            candidate_crop_keys.append(emb.crop_object_key)

        # Preserve compliance audit review logs before deleting ReidMatch.
        preserve_review_logs_for_matches(db, [match.id])

        # Detach video/CCTV event links without deleting parent video jobs or operational CCTV events.
        db.execute(
            update(VideoDetectionEvent)
            .where(VideoDetectionEvent.reid_match_id == match.id)
            .values(
                reid_match_id=None,
                embedding_id=None if can_delete_emb else VideoDetectionEvent.embedding_id,
                animal_identity_id=None,
                animal_code=None,
            )
        )
        db.execute(
            update(CctvDetectionEvent)
            .where(CctvDetectionEvent.reid_match_id == match.id)
            .values(
                reid_match_id=None,
                embedding_id=None if can_delete_emb else CctvDetectionEvent.embedding_id,
                animal_identity_id=None,
                animal_code=None,
            )
        )
        if emb is not None and can_delete_emb:
            db.execute(
                update(VideoDetectionEvent)
                .where(VideoDetectionEvent.embedding_id == emb.id)
                .values(
                    embedding_id=None,
                    animal_identity_id=None,
                    animal_code=None,
                )
            )
            db.execute(
                update(CctvDetectionEvent)
                .where(CctvDetectionEvent.embedding_id == emb.id)
                .values(
                    embedding_id=None,
                    animal_identity_id=None,
                    animal_code=None,
                )
            )

        # If this was one animal out of a multi-animal image, detach only its item's Re-ID links
        # on the parent AnimalDetection JSON without deleting the shared photo or other animals.
        if match.detection_id is not None:
            parent_det = db.get(AnimalDetection, match.detection_id)
            if parent_det is not None and isinstance(parent_det.detections, list):
                updated_items = []
                changed = False
                match_id_str = str(match.id)
                emb_id_str = str(emb.id) if emb is not None else None
                for entry in parent_det.detections:
                    if isinstance(entry, dict) and (
                        str(entry.get("reid_match_id") or "") == match_id_str
                        or (emb_id_str and str(entry.get("embedding_id") or "") == emb_id_str)
                    ):
                        cleaned_entry = dict(entry)
                        cleaned_entry["reid_match_id"] = None
                        if can_delete_emb:
                            cleaned_entry["embedding_id"] = None
                            cleaned_entry["crop_object_key"] = None
                        cleaned_entry["animal_identity_id"] = None
                        cleaned_entry["animal_code"] = None
                        cleaned_entry["reid_decision"] = None
                        cleaned_entry["reid_review_status"] = None
                        updated_items.append(cleaned_entry)
                        changed = True
                    else:
                        updated_items.append(entry)
                if changed:
                    parent_det.detections = updated_items

        db.delete(match)
        reid_deleted_count += 1
        db.flush()
        if emb is not None and can_delete_emb:
            db.delete(emb)
            reid_deleted_count += 1
            db.flush()

        for identity_id in sorted(affected_identity_ids, key=str):
            recalculate_animal_identity_metrics(db, identity_id)
        db.flush()

        for identity_id in sorted(affected_identity_ids, key=str):
            if cleanup_empty_provisional_identity_if_unreferenced(db, identity_id):
                removed_identity_ids.append(identity_id)

        for crop_key in candidate_crop_keys:
            if crop_key in preserved_keys:
                continue
            shared_reason = find_storage_key_reference_reason(db, crop_key)
            if shared_reason:
                preserved_keys[crop_key] = shared_reason
            else:
                keys_to_delete.append(crop_key)

        db.commit()
    except Exception:
        db.rollback()
        raise

    storage_outcome = execute_post_commit_storage_cleanup(
        storage,
        settings,
        keys_to_delete,
        preserved_keys=preserved_keys,
        context_type="reid_match",
        context_id=str(match_id),
    )
    preserved_reason = next(iter(preserved_keys.values()), None)

    logger.info(
        "Permanently deleted Re-ID match id=%s source=%s actor=%s reid_deleted=%d removed_identities=%d storage_cleaned=%d preserved=%d failed=%d",
        match_id,
        source_type,
        principal.audit_label,
        reid_deleted_count,
        len(removed_identity_ids),
        storage_outcome.cleaned_count,
        storage_outcome.preserved_count,
        storage_outcome.failed_count,
    )
    return ReidMatchPermanentDeleteResult(
        id=match_id,
        status="deleted",
        source_type=source_type,
        species=species,
        deleted_source_detection=False,
        records_deleted=1,
        reid_records_deleted=reid_deleted_count,
        affected_identity_ids=sorted(affected_identity_ids, key=str),
        removed_identity_ids=removed_identity_ids,
        preserved_identity=not bool(removed_identity_ids),
        identity_removed=bool(removed_identity_ids),
        storage_objects_cleaned=storage_outcome.cleaned_count,
        storage_objects_preserved=storage_outcome.preserved_count,
        storage_cleanup_failed=storage_outcome.failed_count,
        storage_preserved_reason=preserved_reason,
        deleted_at=now,
        deleted_by=principal.audit_label,
    )


def _find_identity_blocking_dependencies(
    db: Session,
    identity: AnimalIdentity,
) -> list[str]:
    """Returns human-readable blocking dependency reasons preventing permanent deletion of an AnimalIdentity."""
    reasons: list[str] = []
    identity_id = identity.id

    merged_children_count = int(
        db.execute(
            select(func.count(AnimalIdentity.id)).where(
                AnimalIdentity.merged_into_identity_id == identity_id
            )
        ).scalar_one()
        or 0
    )
    if merged_children_count > 0:
        reasons.append(f"{merged_children_count} merged duplicate profile(s)")

    sighting_count = int(
        db.execute(
            select(func.count(Sighting.id)).where(Sighting.animal_identity_id == identity_id)
        ).scalar_one()
        or 0
    )
    if sighting_count > 0:
        reasons.append(f"{sighting_count} linked GIS sighting(s)")

    alert_count = int(
        db.execute(
            select(func.count(Alert.id)).where(Alert.animal_identity_id == identity_id)
        ).scalar_one()
        or 0
    )
    if alert_count > 0:
        reasons.append(f"{alert_count} linked conflict alert(s)")

    iot_count = int(
        db.execute(
            select(func.count(IotEventRecord.id)).where(
                IotEventRecord.animal_identity_id == identity_id
            )
        ).scalar_one()
        or 0
    )
    if iot_count > 0:
        reasons.append(f"{iot_count} linked IoT boundary event(s)")

    cctv_count = int(
        db.execute(
            select(func.count(CctvDetectionEvent.id)).where(
                CctvDetectionEvent.animal_identity_id == identity_id
            )
        ).scalar_one()
        or 0
    )
    if cctv_count > 0:
        reasons.append(f"{cctv_count} linked live CCTV detection event(s)")

    # Block if any linked uploaded video job is actively queued or processing.
    emb_job_ids = set(
        db.execute(
            select(AnimalEmbedding.video_job_id).where(
                AnimalEmbedding.animal_identity_id == identity_id,
                AnimalEmbedding.video_job_id.is_not(None),
            )
        )
        .scalars()
        .all()
    )
    match_job_ids = set(
        db.execute(
            select(ReidMatch.video_job_id).where(
                or_(
                    ReidMatch.matched_animal_id == identity_id,
                    ReidMatch.suggested_animal_id == identity_id,
                ),
                ReidMatch.video_job_id.is_not(None),
            )
        )
        .scalars()
        .all()
    )
    linked_job_ids = [jid for jid in (emb_job_ids | match_job_ids) if jid is not None]
    if linked_job_ids:
        active_jobs_count = int(
            db.execute(
                select(func.count(VideoDetectionJob.id)).where(
                    VideoDetectionJob.id.in_(linked_job_ids),
                    func.lower(VideoDetectionJob.status).in_(ACTIVE_VIDEO_JOB_STATUSES),
                )
            ).scalar_one()
            or 0
        )
        if active_jobs_count > 0:
            reasons.append(f"{active_jobs_count} actively processing video job(s)")

    # Protect human-confirmed identities that have valid operational, detection, or audit references.
    is_confirmed = (identity.verification_status or "").strip().lower() in CONFIRMED_VERIFICATION_STATUSES
    if is_confirmed:
        emb_count = int(
            db.execute(
                select(func.count(AnimalEmbedding.id)).where(
                    AnimalEmbedding.animal_identity_id == identity_id
                )
            ).scalar_one()
            or 0
        )
        video_event_count = int(
            db.execute(
                select(func.count(VideoDetectionEvent.id)).where(
                    VideoDetectionEvent.animal_identity_id == identity_id
                )
            ).scalar_one()
            or 0
        )
        review_log_count = int(
            db.execute(
                select(func.count(IdentityReviewLog.id)).where(
                    or_(
                        IdentityReviewLog.animal_identity_id == identity_id,
                        IdentityReviewLog.previous_animal_id == identity_id,
                    )
                )
            ).scalar_one()
            or 0
        )
        if reasons or emb_count > 0 or video_event_count > 0 or review_log_count > 0:
            evidence_parts: list[str] = []
            if emb_count > 0:
                evidence_parts.append(f"{emb_count} reference/detection embedding(s)")
            if video_event_count > 0:
                evidence_parts.append(f"{video_event_count} video detection event(s)")
            if review_log_count > 0:
                evidence_parts.append(f"{review_log_count} audit review log(s)")
            reasons.insert(
                0,
                "confirmed animal identity protection"
                + (f" ({', '.join(evidence_parts)})" if evidence_parts else ""),
            )

    return reasons


def delete_animal_identity_permanently(
    db: Session,
    *,
    animal_id: uuid.UUID,
    principal: AuthenticatedPrincipal,
    storage: ObjectStorageBackend,
    settings: Settings,
    reason: str | None = None,
    expected_animal_code: str | None = None,
) -> AnimalIdentityPermanentDeleteResult:
    """Safely validates dependencies and permanently deletes an AnimalIdentity and its exclusive records.

    Critical data safety guarantees:
    - If `expected_animal_code` is provided, verifies it matches `identity.animal_code` before
      deleting or inspecting dependencies so a mismatched UUID can never target another animal.
    - Blocks deletion with AnimalIdentityDeleteBlockedError (HTTP 409) when the identity is linked
      to GIS sightings, conflict alerts, IoT events, live CCTV events, merged child profiles,
      actively processing video jobs, or is a human-confirmed identity with valid references.
    - Never deletes shared media files, unrelated animal detections, multi-animal photos,
      video detection jobs/files, or compliance IdentityReviewLog audit records.
    - Permanently deletes only exclusively associated embeddings, Re-ID matches, exclusively owned
      unlinked image detections, the AnimalIdentity record itself, and unused media files post-commit.
    - Idempotent: returns status='already_deleted' if `animal_id` no longer exists.
    """
    now = datetime.now(timezone.utc)
    _ = reason
    identity = db.get(AnimalIdentity, animal_id)
    if identity is None:
        return AnimalIdentityPermanentDeleteResult(
            id=animal_id,
            status="already_deleted",
            animal_code="",
            species="",
            records_deleted=0,
            source_detections_deleted=0,
            reid_records_deleted=0,
            storage_objects_cleaned=0,
            storage_objects_preserved=0,
            storage_cleanup_failed=0,
            storage_preserved_reason=None,
            deleted_at=now,
            deleted_by=principal.audit_label,
        )

    if not can_delete_animal_identity(db, identity, principal):
        raise MediaCleanupPermissionError(
            "Insufficient permissions. Only a reviewer, an administrator, or the sole uploader "
            "of this animal's detections can permanently delete this registry profile."
        )

    expected_code_clean = (expected_animal_code or "").strip().upper()
    if expected_code_clean and (identity.animal_code or "").strip().upper() != expected_code_clean:
        raise AnimalIdentityDeleteBlockedError(
            f"Target mismatch: deletion was requested for {expected_code_clean}, "
            f"but record ID {animal_id} belongs to {identity.animal_code}. "
            "Refresh the Unified Animal Registry and retry."
        )

    blocking_reasons = _find_identity_blocking_dependencies(db, identity)
    if blocking_reasons:
        raise AnimalIdentityDeleteBlockedError(
            f"Cannot permanently delete animal identity {identity.animal_code} because it has "
            f"protected dependencies: {', '.join(blocking_reasons)}. "
            "Clear or unlink non-protected detections instead, or merge duplicate profiles."
        )

    animal_code = identity.animal_code
    species = identity.species
    preserved_keys: dict[str, str] = {}
    keys_to_delete: list[str] = []
    source_detections_deleted = 0
    reid_records_deleted = 0

    try:
        embeddings = list(
            db.execute(
                select(AnimalEmbedding).where(AnimalEmbedding.animal_identity_id == animal_id)
            )
            .scalars()
            .all()
        )
        emb_ids = [e.id for e in embeddings]
        emb_id_strs = {str(eid) for eid in emb_ids}
        candidate_crop_keys: list[str] = [
            e.crop_object_key for e in embeddings if e.crop_object_key
        ]
        if identity.primary_crop_object_key:
            candidate_crop_keys.append(identity.primary_crop_object_key)
        linked_det_ids = sorted(
            {e.detection_id for e in embeddings if e.detection_id is not None}, key=str
        )

        # Matches owned by this identity (either via its embeddings or matched_animal_id).
        match_conditions = [ReidMatch.matched_animal_id == animal_id]
        if emb_ids:
            match_conditions.append(ReidMatch.embedding_id.in_(emb_ids))
        matches = list(
            db.execute(select(ReidMatch).where(or_(*match_conditions))).scalars().all()
        )
        match_ids = [m.id for m in matches]
        match_id_strs = {str(mid) for mid in match_ids}

        # Preserve compliance audit records without deleting any IdentityReviewLog rows.
        preserve_review_logs_for_matches(db, match_ids)
        db.execute(
            update(IdentityReviewLog)
            .where(IdentityReviewLog.animal_identity_id == animal_id)
            .values(animal_identity_id=None)
        )
        db.execute(
            update(IdentityReviewLog)
            .where(IdentityReviewLog.previous_animal_id == animal_id)
            .values(previous_animal_id=None)
        )
        db.flush()

        # Detach any unrelated matches that merely listed this identity as suggested_animal_id.
        db.execute(
            update(ReidMatch)
            .where(
                ReidMatch.suggested_animal_id == animal_id,
                ReidMatch.id.notin_(match_ids) if match_ids else True,
            )
            .values(suggested_animal_id=None)
        )

        # Detach VideoDetectionEvent Re-ID pointers without deleting VideoDetectionJob or video files.
        video_ev_conditions = [VideoDetectionEvent.animal_identity_id == animal_id]
        if emb_ids:
            video_ev_conditions.append(VideoDetectionEvent.embedding_id.in_(emb_ids))
        if match_ids:
            video_ev_conditions.append(VideoDetectionEvent.reid_match_id.in_(match_ids))
        db.execute(
            update(VideoDetectionEvent)
            .where(or_(*video_ev_conditions))
            .values(
                embedding_id=None,
                reid_match_id=None,
                animal_identity_id=None,
                animal_code=None,
            )
        )

        for match in matches:
            db.delete(match)
        if matches:
            db.flush()
        for emb in embeddings:
            db.delete(emb)
        reid_records_deleted = len(matches) + len(embeddings)
        db.flush()

        # Evaluate linked uploaded image detections: delete ONLY if exclusively owned by this
        # deleted identity and unreferenced by operational Sighting/Alert records.
        candidate_source_image_keys: list[str] = []
        for det_id in linked_det_ids:
            det = db.get(AnimalDetection, det_id)
            if det is None:
                continue
            remaining_det_embs = int(
                db.execute(
                    select(func.count(AnimalEmbedding.id)).where(
                        AnimalEmbedding.detection_id == det_id
                    )
                ).scalar_one()
                or 0
            )
            remaining_det_matches = int(
                db.execute(
                    select(func.count(ReidMatch.id)).where(ReidMatch.detection_id == det_id)
                ).scalar_one()
                or 0
            )
            operational_reason = _find_detection_linked_operational_reason(db, det)
            if remaining_det_embs == 0 and remaining_det_matches == 0 and operational_reason is None:
                if det.image_object_key:
                    candidate_source_image_keys.append(det.image_object_key)
                db.execute(
                    update(VideoDetectionJob)
                    .where(VideoDetectionJob.summary_detection_id == det_id)
                    .values(summary_detection_id=None)
                )
                db.delete(det)
                source_detections_deleted += 1
            else:
                if det.image_object_key and operational_reason:
                    preserved_keys[det.image_object_key] = operational_reason
                if isinstance(det.detections, list):
                    updated_items = []
                    changed = False
                    animal_id_str = str(animal_id)
                    for entry in det.detections:
                        if isinstance(entry, dict) and (
                            str(entry.get("animal_identity_id") or "") == animal_id_str
                            or str(entry.get("reid_match_id") or "") in match_id_strs
                            or str(entry.get("embedding_id") or "") in emb_id_strs
                        ):
                            cleaned = dict(entry)
                            cleaned["reid_match_id"] = None
                            cleaned["embedding_id"] = None
                            cleaned["crop_object_key"] = None
                            cleaned["animal_identity_id"] = None
                            cleaned["animal_code"] = None
                            cleaned["reid_decision"] = None
                            cleaned["reid_review_status"] = None
                            updated_items.append(cleaned)
                            changed = True
                        else:
                            updated_items.append(entry)
                    if changed:
                        det.detections = updated_items

        db.delete(identity)
        db.flush()

        # Evaluate storage references AFTER staging all DB deletions so shared media is never deleted.
        for key in [*candidate_source_image_keys, *candidate_crop_keys]:
            if not key or key in preserved_keys:
                continue
            shared_reason = find_storage_key_reference_reason(db, key)
            if shared_reason:
                preserved_keys[key] = shared_reason
            else:
                keys_to_delete.append(key)

        db.commit()
    except Exception:
        db.rollback()
        raise

    storage_outcome = execute_post_commit_storage_cleanup(
        storage,
        settings,
        keys_to_delete,
        preserved_keys=preserved_keys,
        context_type="animal_identity",
        context_id=str(animal_id),
    )
    preserved_reason = next(iter(preserved_keys.values()), None)

    logger.info(
        "Permanently deleted animal identity code=%s id=%s actor=%s reid_deleted=%d source_det_deleted=%d storage_cleaned=%d preserved=%d failed=%d",
        animal_code,
        animal_id,
        principal.audit_label,
        reid_records_deleted,
        source_detections_deleted,
        storage_outcome.cleaned_count,
        storage_outcome.preserved_count,
        storage_outcome.failed_count,
    )
    return AnimalIdentityPermanentDeleteResult(
        id=animal_id,
        status="deleted",
        animal_code=animal_code,
        species=species,
        records_deleted=1 + source_detections_deleted,
        source_detections_deleted=source_detections_deleted,
        reid_records_deleted=reid_records_deleted,
        storage_objects_cleaned=storage_outcome.cleaned_count,
        storage_objects_preserved=storage_outcome.preserved_count,
        storage_cleanup_failed=storage_outcome.failed_count,
        storage_preserved_reason=preserved_reason,
        deleted_at=now,
        deleted_by=principal.audit_label,
    )
