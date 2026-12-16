from datetime import datetime, timezone
import logging
from pathlib import Path
import re
import tempfile
import uuid

from fastapi import (
    APIRouter,
    Body,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal, get_db
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models.video_detection import VideoDetectionEvent, VideoDetectionJob
from app.schemas.detection import BoundingBoxResponse
from app.schemas.video_detection import (
    VideoDetectionDeleteResponse,
    VideoDetectionEventListResponse,
    VideoDetectionEventResponse,
    VideoDetectionJobListResponse,
    VideoDetectionJobResponse,
    VideoDetectionStatusResponse,
    VideoJobCancelRequest,
    VideoJobCancelResponse,
    VideoSpeciesSummaryItem,
    VideoTrackSummaryItem,
)
from app.services.animal_detection import AnimalDetectionPipeline, get_animal_detection_pipeline
from app.services.filters import paginate_select
from app.services.media_cleanup import (
    ActiveVideoJobConflictError,
    MediaCleanupPermissionError,
    delete_video_detection_job_permanently,
    ensure_video_job_not_running,
    execute_post_commit_storage_cleanup,
    find_storage_key_reference_reason,
)
from app.services.storage import ObjectStorageBackend, get_storage_backend
from app.services.video_detection import (
    SUPPORTED_VIDEO_DETECTION_EXTENSIONS,
    UnsupportedVideoFormatError,
    VideoDetectionWorkerManager,
    VideoValidationError,
    get_video_worker_manager,
    validate_and_probe_video_file,
)
from app.services.video_job_lifecycle import (
    STATUS_CANCELLED,
    STATUS_CANCEL_REQUESTED,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_PROCESSING,
    STATUS_QUEUED,
    can_cancel_status,
    can_retry_status,
)
from app.services.wildlife_intelligence import resolve_detection_context

logger = logging.getLogger("wicps.video_detections")

router = APIRouter(prefix="/detections/videos", tags=["Video Animal Detection"])

_RANGE_HEADER_RE = re.compile(r"^bytes=(\d*)-(\d*)$")


def _get_pipeline_dep(
    settings: Settings = Depends(get_settings),
) -> AnimalDetectionPipeline:
    return get_animal_detection_pipeline(settings)


def _get_worker_dep(
    settings: Settings = Depends(get_settings),
) -> VideoDetectionWorkerManager:
    return get_video_worker_manager(settings)


def _parse_optional_uuid(raw: str | None, field_name: str) -> uuid.UUID | None:
    if raw is None or not raw.strip():
        return None
    try:
        return uuid.UUID(raw.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid UUID for '{field_name}': {raw}",
        ) from exc


def _can_delete_job(
    record: VideoDetectionJob, principal: AuthenticatedPrincipal | None
) -> bool:
    if principal is None:
        return False
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return True
    return principal.user_id is not None and record.uploaded_by_user_id == principal.user_id


def _can_manage_job(
    record: VideoDetectionJob, principal: AuthenticatedPrincipal | None
) -> bool:
    """Owner, reviewer, or admin can cancel/retry a video job. Legacy ownerless rows allow operators."""
    if principal is None:
        return False
    effective = principal.effective_roles
    if "admin" in effective or "reviewer" in effective:
        return True
    if record.uploaded_by_user_id is None:
        return True
    return principal.user_id is not None and record.uploaded_by_user_id == principal.user_id


def _can_cancel_job(
    record: VideoDetectionJob, principal: AuthenticatedPrincipal | None
) -> bool:
    return _can_manage_job(record, principal) and can_cancel_status(record.status)


def _can_retry_job(
    record: VideoDetectionJob,
    principal: AuthenticatedPrincipal | None,
    settings: Settings,
) -> bool:
    if not _can_manage_job(record, principal):
        return False
    if not can_retry_status(record.status):
        return False
    max_attempts = 1 + max(0, int(settings.video_job_max_retries))
    return int(record.execution_attempt or 1) < max_attempts


def _event_to_response(ev: VideoDetectionEvent) -> VideoDetectionEventResponse:
    bbox = BoundingBoxResponse.model_validate(ev.bbox or {})
    return VideoDetectionEventResponse(
        id=ev.id,
        job_id=ev.job_id,
        track_id=ev.track_id,
        frame_index=ev.frame_index,
        timestamp_seconds=ev.timestamp_seconds,
        category=ev.category,  # type: ignore[arg-type]
        species_label=ev.species_label,
        common_name=ev.common_name,
        scientific_name=ev.scientific_name,
        detector_confidence=ev.detector_confidence,
        species_confidence=ev.species_confidence,
        classification_confidence=getattr(ev, "classification_confidence", None),
        taxonomic_rank=getattr(ev, "taxonomic_rank", None),
        classification_status=getattr(ev, "classification_status", None),
        taxonomy_id=getattr(ev, "taxonomy_id", None),
        taxonomic_hierarchy=getattr(ev, "taxonomic_hierarchy", None),
        original_prediction=getattr(ev, "original_prediction", None),
        uncertainty_reason=getattr(ev, "uncertainty_reason", None),
        needs_review=ev.needs_review,
        bbox=bbox,
        is_track_first_seen=ev.is_track_first_seen,
        animal_identity_id=ev.animal_identity_id,
        animal_code=ev.animal_code,
        reid_match_id=ev.reid_match_id,
        embedding_id=ev.embedding_id,
        reid_decision=ev.reid_decision,
        reid_similarity_score=ev.reid_similarity_score,
    )


def _job_to_response(
    record: VideoDetectionJob,
    *,
    settings: Settings,
    storage_backend_name: str,
    principal: AuthenticatedPrincipal | None = None,
    events: list[VideoDetectionEvent] | None = None,
) -> VideoDetectionJobResponse:
    prefix = settings.api_v1_prefix.rstrip("/")
    source_video_url = f"{prefix}/detections/videos/{record.id}/video?variant=source"
    processed_ready = bool(record.processed_video_object_key and record.status == "completed")
    processed_video_url = (
        f"{prefix}/detections/videos/{record.id}/video?variant=processed"
        if processed_ready
        else None
    )
    thumbnail_url = (
        f"{prefix}/detections/videos/{record.id}/thumbnail"
        if record.thumbnail_object_key
        else None
    )

    species_items = [
        VideoSpeciesSummaryItem.model_validate(item) for item in (record.species_summary or [])
    ]
    track_items = [
        VideoTrackSummaryItem.model_validate(item) for item in (record.tracks_summary or [])
    ]
    event_items = [_event_to_response(ev) for ev in (events or [])]

    return VideoDetectionJobResponse(
        id=record.id,
        source_filename=record.source_filename,
        content_type=record.content_type,
        file_size_bytes=record.file_size_bytes,
        storage_backend=storage_backend_name,
        source_video_url=source_video_url,
        processed_video_ready=processed_ready,
        processed_video_url=processed_video_url,
        processed_content_type=record.processed_content_type,
        processed_file_size_bytes=record.processed_file_size_bytes,
        thumbnail_url=thumbnail_url,
        duration_seconds=record.duration_seconds,
        source_fps=record.source_fps,
        width=record.width,
        height=record.height,
        total_frames=record.total_frames,
        sample_fps=record.sample_fps,
        sampled_frames_count=record.sampled_frames_count,
        frames_processed=record.frames_processed,
        status=record.status,  # type: ignore[arg-type]
        progress_percent=record.progress_percent,
        current_stage=record.current_stage,
        error_message=record.error_message,
        started_at=record.started_at,
        completed_at=record.completed_at,
        cancellation_requested_at=record.cancellation_requested_at,
        cancelled_at=record.cancelled_at,
        cancellation_reason=record.cancellation_reason,
        last_heartbeat_at=record.last_heartbeat_at,
        last_progress_at=record.last_progress_at,
        worker_id=record.worker_id,
        execution_attempt=int(record.execution_attempt or 1),
        processing_duration_ms=record.processing_duration_ms,
        total_detection_events=record.total_detection_events,
        unique_tracks_count=record.unique_tracks_count,
        unique_animals_count=record.unique_animals_count,
        primary_species=record.primary_species,
        primary_confidence=record.primary_confidence,
        primary_taxonomic_rank=getattr(record, "primary_taxonomic_rank", None),
        primary_classification_status=getattr(record, "primary_classification_status", None),
        primary_taxonomy_id=getattr(record, "primary_taxonomy_id", None),
        primary_hierarchy=getattr(record, "primary_hierarchy", None),
        species_summary=species_items,
        tracks_summary=track_items,
        events=event_items,
        detector_model=record.detector_model,
        classifier_model=record.classifier_model,
        tracker_name=record.tracker_name,
        country_code=record.country_code,
        admin1_region=record.admin1_region,
        camera_id=record.camera_id,
        village_id=record.village_id,
        captured_at=record.captured_at,
        latitude=record.latitude,
        longitude=record.longitude,
        location_name=record.location_name,
        idempotency_key=record.idempotency_key,
        uploaded_by_user_id=record.uploaded_by_user_id,
        can_cancel=_can_cancel_job(record, principal),
        can_retry=_can_retry_job(record, principal, settings),
        can_delete=_can_delete_job(record, principal),
        is_deleted=record.is_deleted,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


async def _stream_upload_to_tempfile(
    upload: UploadFile,
    dest_path: Path,
    max_bytes: int,
) -> int:
    """Streams an uploaded video directly to disk in 1 MB chunks with strict byte limit."""
    total = 0
    chunk_size = 1024 * 1024
    with dest_path.open("wb") as handle:
        while True:
            chunk = await upload.read(chunk_size)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Video exceeds maximum allowed upload size ({max_bytes // (1024 * 1024)} MB).",
                )
            handle.write(chunk)
    return total


def _session_factory_from_db(db: Session):
    """Creates a thread-safe session factory bound to the same SQLAlchemy engine as the request DB."""
    bind = db.get_bind()
    if bind is None:
        return SessionLocal
    return sessionmaker(bind=bind, autocommit=False, autoflush=False, expire_on_commit=False)


@router.post(
    "/upload",
    response_model=VideoDetectionJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_video_for_detection(
    response: Response,
    file: UploadFile = File(...),
    sample_fps: float | None = Form(default=None),
    country_code: str | None = Form(default=None),
    admin1_region: str | None = Form(default=None),
    camera_id: str | None = Form(default=None),
    village_id: str | None = Form(default=None),
    latitude: float | None = Form(default=None),
    longitude: float | None = Form(default=None),
    location_name: str | None = Form(default=None),
    captured_at: datetime | None = Form(default=None),
    idempotency_key: str | None = Form(default=None),
    idempotency_header: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
    pipeline: AnimalDetectionPipeline = Depends(_get_pipeline_dep),
    worker: VideoDetectionWorkerManager = Depends(_get_worker_dep),
) -> VideoDetectionJobResponse:
    eff_idem_raw = (idempotency_key or idempotency_header or "").strip()
    eff_idem_key = eff_idem_raw[:128] if eff_idem_raw else None
    if eff_idem_key:
        existing = db.execute(
            select(VideoDetectionJob).where(
                VideoDetectionJob.idempotency_key == eff_idem_key,
                VideoDetectionJob.is_deleted.is_(False),
            )
        ).scalar_one_or_none()
        if existing is not None:
            response.status_code = status.HTTP_200_OK
            return _job_to_response(
                existing,
                settings=settings,
                storage_backend_name=storage.backend_name,
                principal=principal,
            )

    effective_sample_fps = (
        float(sample_fps) if sample_fps is not None else settings.video_detection_default_sample_fps
    )
    if effective_sample_fps <= 0.1 or effective_sample_fps > settings.video_detection_max_sample_fps:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"sample_fps must be between 0.2 and {settings.video_detection_max_sample_fps} fps."
            ),
        )

    if (latitude is None) != (longitude is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Both latitude and longitude must be provided together.",
        )
    if latitude is not None and not (-90.0 <= latitude <= 90.0):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="latitude must be between -90 and 90.",
        )
    if longitude is not None and not (-180.0 <= longitude <= 180.0):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="longitude must be between -180 and 180.",
        )

    parsed_camera_id = _parse_optional_uuid(camera_id, "camera_id")
    parsed_village_id = _parse_optional_uuid(village_id, "village_id")

    try:
        location_ctx = resolve_detection_context(
            db,
            camera_id=parsed_camera_id,
            village_id=parsed_village_id,
            latitude=latitude,
            longitude=longitude,
            location_name=location_name,
        )
    except ValueError as exc:
        msg = str(exc)
        err_status = (
            status.HTTP_404_NOT_FOUND
            if "does not exist" in msg
            else status.HTTP_422_UNPROCESSABLE_ENTITY
        )
        raise HTTPException(status_code=err_status, detail=msg) from exc

    clean_filename = Path(file.filename or "upload.mp4").name
    ext = Path(clean_filename).suffix.lower()
    if ext not in SUPPORTED_VIDEO_DETECTION_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported video format '{ext or 'none'}'. Supported formats: MP4, MOV, AVI.",
        )

    job_id = uuid.uuid4()
    observed_at = captured_at or datetime.now(timezone.utc)
    if observed_at.tzinfo is None:
        observed_at = observed_at.replace(tzinfo=timezone.utc)

    effective_country = (
        country_code.strip().upper()
        if country_code is not None and country_code.strip()
        else settings.speciesnet_default_country
    )
    effective_admin1 = (
        admin1_region.strip().upper()
        if admin1_region is not None and admin1_region.strip()
        else settings.speciesnet_default_admin1_region
    )

    with tempfile.TemporaryDirectory(prefix="wicps_vid_upload_") as tmp_dir_str:
        local_tmp = Path(tmp_dir_str) / f"upload{ext}"
        await _stream_upload_to_tempfile(
            file,
            local_tmp,
            max_bytes=settings.video_detection_max_upload_mb * 1024 * 1024,
        )

        try:
            meta = validate_and_probe_video_file(
                local_tmp,
                clean_filename,
                sample_fps=effective_sample_fps,
                max_upload_mb=settings.video_detection_max_upload_mb,
                max_duration_seconds=settings.video_detection_max_duration_seconds,
                max_sampled_frames=settings.video_detection_max_sampled_frames,
            )
        except UnsupportedVideoFormatError as exc:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=str(exc),
            ) from exc
        except VideoValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc

        date_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        source_object_key = storage.put_file(
            f"video-detections/{date_prefix}/{job_id}_source{meta.extension}",
            local_tmp,
            content_type=meta.content_type,
        )

    job = VideoDetectionJob(
        id=job_id,
        source_filename=meta.filename,
        content_type=meta.content_type,
        file_size_bytes=meta.file_size_bytes,
        source_video_object_key=source_object_key,
        duration_seconds=meta.duration_seconds,
        source_fps=meta.source_fps,
        width=meta.width,
        height=meta.height,
        total_frames=meta.total_frames,
        sample_fps=round(effective_sample_fps, 2),
        sampled_frames_count=meta.sampled_frames_count,
        frames_processed=0,
        status="queued",
        progress_percent=0,
        current_stage="queued",
        country_code=effective_country,
        admin1_region=effective_admin1,
        camera_id=location_ctx.camera.id if location_ctx.camera else None,
        village_id=location_ctx.village.id if location_ctx.village else None,
        captured_at=observed_at,
        latitude=location_ctx.latitude,
        longitude=location_ctx.longitude,
        location_name=location_ctx.location_name,
        idempotency_key=eff_idem_key,
        uploaded_by_user_id=principal.user_id,
        detector_model=getattr(pipeline, "detector_model_name", "MegaDetector v5a (md_v5a.0.1)"),
        classifier_model=getattr(
            pipeline, "classifier_model_name", "Google SpeciesNet v4.0.3a (always_crop)"
        ),
        is_deleted=False,
    )

    try:
        db.add(job)
        db.commit()
        db.refresh(job)
    except Exception:
        db.rollback()
        try:
            storage.delete(source_object_key)
        except Exception:
            logger.warning("Cleanup delete failed for source_object_key=%s", source_object_key)
        raise

    # Submit non-blocking background processing job
    worker.submit_job(
        job.id,
        session_factory=_session_factory_from_db(db),
        settings=settings,
        storage=storage,
        pipeline=pipeline,
        expected_attempt=int(job.execution_attempt or 1),
    )

    logger.info(
        "Queued video detection job=%s file=%s duration=%.2fs fps=%.2f res=%dx%d sampled=%d actor=%s",
        job.id,
        job.source_filename,
        job.duration_seconds,
        job.source_fps,
        job.width,
        job.height,
        job.sampled_frames_count,
        principal.audit_label,
    )
    return _job_to_response(
        job,
        settings=settings,
        storage_backend_name=storage.backend_name,
        principal=principal,
    )


@router.get("", response_model=VideoDetectionJobListResponse)
def list_video_detection_jobs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=15, ge=1, le=100),
    job_status: str | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> VideoDetectionJobListResponse:
    stmt = select(VideoDetectionJob).where(VideoDetectionJob.is_deleted.is_(False))
    if job_status and job_status != "All":
        stmt = stmt.where(VideoDetectionJob.status == job_status)
    if search and search.strip():
        q = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                VideoDetectionJob.source_filename.ilike(q),
                VideoDetectionJob.primary_species.ilike(q),
                VideoDetectionJob.location_name.ilike(q),
            )
        )
    stmt = stmt.order_by(VideoDetectionJob.created_at.desc())
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return VideoDetectionJobListResponse(
        items=[
            _job_to_response(
                item,
                settings=settings,
                storage_backend_name=storage.backend_name,
                principal=principal,
            )
            for item in items
        ],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get("/{job_id}", response_model=VideoDetectionJobResponse)
def get_video_detection_job(
    job_id: uuid.UUID,
    include_events: bool = Query(default=True),
    events_limit: int = Query(default=500, ge=1, le=2000),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> VideoDetectionJobResponse:
    job = db.get(VideoDetectionJob, job_id)
    if not job or job.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video detection job not found.",
        )

    events: list[VideoDetectionEvent] = []
    if include_events:
        events = list(
            db.execute(
                select(VideoDetectionEvent)
                .where(VideoDetectionEvent.job_id == job_id)
                .order_by(VideoDetectionEvent.timestamp_seconds.asc(), VideoDetectionEvent.track_id.asc())
                .limit(events_limit)
            )
            .scalars()
            .all()
        )

    return _job_to_response(
        job,
        settings=settings,
        storage_backend_name=storage.backend_name,
        principal=principal,
        events=events,
    )


@router.get("/{job_id}/status", response_model=VideoDetectionStatusResponse)
def get_video_detection_status(
    job_id: uuid.UUID,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> VideoDetectionStatusResponse:
    _ = principal
    job = db.get(VideoDetectionJob, job_id)
    if not job or job.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video detection job not found.",
        )

    prefix = settings.api_v1_prefix.rstrip("/")
    processed_ready = bool(job.processed_video_object_key and job.status == "completed")
    return VideoDetectionStatusResponse(
        id=job.id,
        status=job.status,  # type: ignore[arg-type]
        progress_percent=job.progress_percent,
        current_stage=job.current_stage,
        frames_processed=job.frames_processed,
        sampled_frames_count=job.sampled_frames_count,
        unique_tracks_count=job.unique_tracks_count,
        unique_animals_count=job.unique_animals_count,
        total_detection_events=job.total_detection_events,
        processing_duration_ms=job.processing_duration_ms,
        processed_video_ready=processed_ready,
        processed_video_url=(
            f"{prefix}/detections/videos/{job.id}/video?variant=processed"
            if processed_ready
            else None
        ),
        error_message=job.error_message,
        started_at=job.started_at,
        completed_at=job.completed_at,
        cancellation_requested_at=job.cancellation_requested_at,
        cancelled_at=job.cancelled_at,
        cancellation_reason=job.cancellation_reason,
        last_heartbeat_at=job.last_heartbeat_at,
        last_progress_at=job.last_progress_at,
        worker_id=job.worker_id,
        execution_attempt=int(job.execution_attempt or 1),
        can_cancel=_can_cancel_job(job, principal),
        can_retry=_can_retry_job(job, principal, settings),
        updated_at=job.updated_at,
    )


@router.get("/{job_id}/events", response_model=VideoDetectionEventListResponse)
def list_video_detection_events(
    job_id: uuid.UUID,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    species: str | None = Query(default=None),
    track_id: int | None = Query(default=None, ge=1),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> VideoDetectionEventListResponse:
    _ = principal
    job = db.get(VideoDetectionJob, job_id)
    if not job or job.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video detection job not found.",
        )

    stmt = select(VideoDetectionEvent).where(VideoDetectionEvent.job_id == job_id)
    if species and species.strip() and species != "All":
        stmt = stmt.where(VideoDetectionEvent.species_label.ilike(f"%{species.strip()}%"))
    if track_id is not None:
        stmt = stmt.where(VideoDetectionEvent.track_id == track_id)
    stmt = stmt.order_by(
        VideoDetectionEvent.timestamp_seconds.asc(), VideoDetectionEvent.track_id.asc()
    )
    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return VideoDetectionEventListResponse(
        job_id=job_id,
        items=[_event_to_response(ev) for ev in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get("/{job_id}/video", dependencies=[Depends(require_roles("operator"))])
def stream_video_detection_media(
    job_id: uuid.UUID,
    variant: str = Query(default="processed", pattern="^(processed|source)$"),
    range_header: str | None = Header(default=None, alias="Range"),
    db: Session = Depends(get_db),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> Response:
    """Streams the annotated processed video (or original source video) with HTTP Range support."""
    job = db.get(VideoDetectionJob, job_id)
    if not job or job.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video detection job not found.",
        )

    if variant == "processed":
        object_key = job.processed_video_object_key
        media_type = job.processed_content_type or "video/mp4"
        if not object_key:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Processed annotated video is not ready yet.",
            )
    else:
        object_key = job.source_video_object_key
        media_type = job.content_type or "video/mp4"

    try:
        total_size = storage.get_size(object_key)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored video object could not be located.",
        ) from exc

    if total_size <= 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored video object is empty.",
        )

    if range_header:
        match = _RANGE_HEADER_RE.match(range_header.strip())
        if match:
            raw_start, raw_end = match.groups()
            if raw_start == "" and raw_end == "":
                raise HTTPException(status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE)
            if raw_start == "":
                suffix_len = int(raw_end)
                start = max(0, total_size - suffix_len)
                end = total_size - 1
            else:
                start = int(raw_start)
                # Cap individual range chunk to 4 MB to keep server RAM bounded
                max_chunk_end = min(total_size - 1, start + (4 * 1024 * 1024) - 1)
                end = min(int(raw_end), total_size - 1) if raw_end else max_chunk_end

            if start >= total_size or start > end:
                raise HTTPException(
                    status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
                    headers={"Content-Range": f"bytes */{total_size}"},
                )

            chunk = storage.get_byte_range(object_key, start, end)
            return Response(
                content=chunk,
                status_code=status.HTTP_206_PARTIAL_CONTENT,
                media_type=media_type,
                headers={
                    "Content-Range": f"bytes {start}-{end}/{total_size}",
                    "Accept-Ranges": "bytes",
                    "Content-Length": str(len(chunk)),
                    "Cache-Control": "private, max-age=300",
                },
            )

    payload = storage.get_bytes(object_key)
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Accept-Ranges": "bytes",
            "Content-Length": str(len(payload)),
            "Cache-Control": "private, max-age=300",
        },
    )


@router.get("/{job_id}/thumbnail", dependencies=[Depends(require_roles("operator"))])
def get_video_detection_thumbnail(
    job_id: uuid.UUID,
    db: Session = Depends(get_db),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> Response:
    job = db.get(VideoDetectionJob, job_id)
    if not job or job.is_deleted or not job.thumbnail_object_key:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video detection thumbnail not found.",
        )

    try:
        data = storage.get_bytes(job.thumbnail_object_key)
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored thumbnail could not be located.",
        ) from exc

    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.post(
    "/{job_id}/cancel",
    response_model=VideoJobCancelResponse,
)
def cancel_video_detection_job(
    job_id: uuid.UUID,
    response: Response,
    payload: VideoJobCancelRequest | None = Body(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    worker: VideoDetectionWorkerManager = Depends(_get_worker_dep),
) -> VideoJobCancelResponse:
    job = db.get(VideoDetectionJob, job_id)
    if not job or job.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video detection job not found.",
        )

    if not _can_manage_job(job, principal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions. Only the uploader, a reviewer, or an administrator can cancel this video job.",
        )

    current_status = (job.status or "").strip().lower()
    if current_status == STATUS_COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot cancel a completed video detection job.",
        )
    if current_status == STATUS_FAILED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot cancel a failed video detection job. Use retry to reprocess it.",
        )
    if current_status == STATUS_CANCELLED:
        response.status_code = status.HTTP_200_OK
        return VideoJobCancelResponse(
            id=job.id,
            status=STATUS_CANCELLED,
            current_stage=job.current_stage,
            progress_percent=job.progress_percent,
            cancellation_requested_at=job.cancellation_requested_at,
            cancelled_at=job.cancelled_at,
            cancellation_reason=job.cancellation_reason,
            execution_attempt=int(job.execution_attempt or 1),
            worker_termination_pending=False,
            message="Video detection job is already cancelled.",
        )

    clean_reason = (
        (payload.reason if payload and payload.reason else None)
        or job.cancellation_reason
        or "Cancelled by user"
    ).strip()[:255]
    now_utc = datetime.now(timezone.utc)

    if current_status in {STATUS_QUEUED, STATUS_PROCESSING}:
        transition = db.execute(
            update(VideoDetectionJob)
            .where(
                VideoDetectionJob.id == job.id,
                VideoDetectionJob.status.in_([STATUS_QUEUED, STATUS_PROCESSING]),
                VideoDetectionJob.is_deleted.is_(False),
            )
            .values(
                status=STATUS_CANCEL_REQUESTED,
                current_stage="cancel_requested",
                cancellation_requested_at=now_utc,
                cancellation_reason=clean_reason,
                updated_at=now_utc,
            )
        )
        db.commit()
        db.refresh(job)
        if transition.rowcount == 0:
            re_status = (job.status or "").strip().lower()
            if re_status == STATUS_COMPLETED:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Video detection job completed before cancellation could be applied.",
                )
            if re_status == STATUS_FAILED:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Video detection job failed before cancellation could be applied.",
                )
            if re_status == STATUS_CANCELLED:
                response.status_code = status.HTTP_200_OK
                return VideoJobCancelResponse(
                    id=job.id,
                    status=STATUS_CANCELLED,
                    current_stage=job.current_stage,
                    progress_percent=job.progress_percent,
                    cancellation_requested_at=job.cancellation_requested_at,
                    cancelled_at=job.cancelled_at,
                    cancellation_reason=job.cancellation_reason,
                    execution_attempt=int(job.execution_attempt or 1),
                    worker_termination_pending=False,
                    message="Video detection job is already cancelled.",
                )

    cancel_info = worker.request_cancel(
        job.id,
        reason=clean_reason,
        terminate_timeout_seconds=settings.video_job_cancel_terminate_timeout_seconds,
    )
    handle = cancel_info.get("handle")

    if handle is not None:
        # Wait briefly so quick cancellations confirm 'cancelled' immediately without blocking long
        handle.wait_until_finished(timeout=1.5)
        db.expire_all()
        job = db.get(VideoDetectionJob, job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video detection job not found.")

    post_status = (job.status or "").strip().lower()
    if post_status == STATUS_CANCEL_REQUESTED:
        # Determine whether the job can be safely finalized immediately:
        # 1) Queued job whose Future was cancelled or never started in this worker.
        # 2) Orphaned stuck job (no live worker actively processing it and heartbeat is stale or missing).
        hb = job.last_heartbeat_at
        if hb is not None and hb.tzinfo is None:
            hb = hb.replace(tzinfo=timezone.utc)
        hb_grace = max(30, int(settings.video_job_heartbeat_interval_seconds) * 3)
        heartbeat_is_stale = hb is None or (now_utc - hb).total_seconds() >= hb_grace
        is_orphaned = (
            not cancel_info.get("was_active")
            and not worker.is_job_active(job.id)
            and (
                current_status == STATUS_QUEUED
                or cancel_info.get("cancelled_queued_future")
                or job.worker_id == worker.worker_id
                or heartbeat_is_stale
            )
        )
        if is_orphaned:
            fin = db.execute(
                update(VideoDetectionJob)
                .where(
                    VideoDetectionJob.id == job.id,
                    VideoDetectionJob.status == STATUS_CANCEL_REQUESTED,
                )
                .values(
                    status=STATUS_CANCELLED,
                    current_stage="cancelled",
                    cancelled_at=now_utc,
                    completed_at=now_utc,
                    cancellation_reason=clean_reason,
                    updated_at=now_utc,
                )
            )
            db.commit()
            db.refresh(job)
            if fin.rowcount > 0:
                logger.info(
                    "Finalized immediate cancellation for video job=%s prev_status=%s actor=%s",
                    job.id,
                    current_status,
                    principal.audit_label,
                )

    final_status = (job.status or "").strip().lower()
    if final_status == STATUS_CANCELLED:
        response.status_code = status.HTTP_200_OK
        return VideoJobCancelResponse(
            id=job.id,
            status=STATUS_CANCELLED,
            current_stage=job.current_stage,
            progress_percent=job.progress_percent,
            cancellation_requested_at=job.cancellation_requested_at,
            cancelled_at=job.cancelled_at,
            cancellation_reason=job.cancellation_reason,
            execution_attempt=int(job.execution_attempt or 1),
            worker_termination_pending=False,
            message="Video processing cancelled and stopped cleanly.",
        )

    response.status_code = status.HTTP_202_ACCEPTED
    return VideoJobCancelResponse(
        id=job.id,
        status=STATUS_CANCEL_REQUESTED,
        current_stage=job.current_stage,
        progress_percent=job.progress_percent,
        cancellation_requested_at=job.cancellation_requested_at,
        cancelled_at=job.cancelled_at,
        cancellation_reason=job.cancellation_reason,
        execution_attempt=int(job.execution_attempt or 1),
        worker_termination_pending=True,
        message="Cancellation requested. Stopping active video processing...",
    )


@router.post(
    "/{job_id}/retry",
    response_model=VideoDetectionJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def retry_video_detection_job(
    job_id: uuid.UUID,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
    pipeline: AnimalDetectionPipeline = Depends(_get_pipeline_dep),
    worker: VideoDetectionWorkerManager = Depends(_get_worker_dep),
) -> VideoDetectionJobResponse:
    job = db.get(VideoDetectionJob, job_id)
    if not job or job.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video detection job not found.",
        )
    if not _can_manage_job(job, principal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions. Only the uploader, a reviewer, or an administrator can retry this video job.",
        )

    current_status = (job.status or "").strip().lower()
    if current_status in {STATUS_QUEUED, STATUS_PROCESSING, STATUS_CANCEL_REQUESTED}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Video detection job is already queued, processing, or cancelling.",
        )
    if current_status == STATUS_COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Completed video detection jobs do not need retry.",
        )
    if not can_retry_status(current_status):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Video detection job cannot be retried from status '{current_status}'.",
        )

    old_attempt = int(job.execution_attempt or 1)
    max_attempts = 1 + max(0, int(settings.video_job_max_retries))
    if old_attempt >= max_attempts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Maximum retry limit reached ({settings.video_job_max_retries} retries). "
                "Please re-upload the video or inspect the failure cause."
            ),
        )

    if not storage.exists(job.source_video_object_key):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Original source video is no longer available in storage; please upload again.",
        )

    now_utc = datetime.now(timezone.utc)
    next_attempt = old_attempt + 1
    res = db.execute(
        update(VideoDetectionJob)
        .where(
            VideoDetectionJob.id == job.id,
            VideoDetectionJob.execution_attempt == old_attempt,
            VideoDetectionJob.status.in_([STATUS_FAILED, STATUS_CANCELLED]),
            VideoDetectionJob.is_deleted.is_(False),
        )
        .values(
            status=STATUS_QUEUED,
            progress_percent=0,
            current_stage="queued",
            frames_processed=0,
            error_message=None,
            started_at=None,
            completed_at=None,
            cancellation_requested_at=None,
            cancelled_at=None,
            cancellation_reason=None,
            worker_id=None,
            last_heartbeat_at=None,
            last_progress_at=None,
            processed_video_object_key=None,
            processed_file_size_bytes=None,
            execution_attempt=next_attempt,
            updated_at=now_utc,
        )
    )
    if res.rowcount == 0:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Video detection job was modified concurrently and cannot be retried right now.",
        )
    db.commit()
    db.refresh(job)

    worker.submit_job(
        job.id,
        session_factory=_session_factory_from_db(db),
        settings=settings,
        storage=storage,
        pipeline=pipeline,
        expected_attempt=next_attempt,
    )

    logger.info(
        "Queued retry for video detection job=%s attempt=%d actor=%s",
        job.id,
        next_attempt,
        principal.audit_label,
    )

    return _job_to_response(
        job,
        settings=settings,
        storage_backend_name=storage.backend_name,
        principal=principal,
    )


@router.delete("/{job_id}", response_model=VideoDetectionDeleteResponse)
def delete_video_detection_job(
    job_id: uuid.UUID,
    reason: str | None = Query(default=None, max_length=255),
    permanent: bool = Query(default=False),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    storage: ObjectStorageBackend = Depends(get_storage_backend),
) -> VideoDetectionDeleteResponse:
    job = db.get(VideoDetectionJob, job_id)
    if not job or job.is_deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Video detection job not found.",
        )

    if not _can_delete_job(job, principal):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions. Only the uploader, a reviewer, or an administrator can delete this video detection job.",
        )

    try:
        ensure_video_job_not_running(job)
    except ActiveVideoJobConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    if permanent:
        try:
            res = delete_video_detection_job_permanently(
                db,
                job,
                principal=principal,
                storage=storage,
                settings=settings,
                reason=reason,
            )
        except ActiveVideoJobConflictError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc
        except MediaCleanupPermissionError as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc
        except Exception:
            logger.exception("Failed to permanently delete video detection job id=%s", job_id)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Failed to delete video detection job. Database changes were rolled back.",
            )

        return VideoDetectionDeleteResponse(
            status="deleted",
            id=res.id,
            source_filename=res.source_filename,
            deleted_at=res.deleted_at,
            deleted_by=res.deleted_by,
            storage_objects_cleaned=res.storage_objects_cleaned,
            storage_objects_preserved=res.storage_objects_preserved,
            storage_cleanup_failed=res.storage_cleanup_failed,
            events_deleted=res.events_deleted,
            reid_records_deleted=res.reid_records_deleted,
        )

    now = datetime.now(timezone.utc)
    candidate_keys = [
        k
        for k in (
            job.source_video_object_key,
            job.processed_video_object_key,
            job.thumbnail_object_key,
        )
        if k
    ]
    keys_to_clean: list[str] = []
    preserved_keys: dict[str, str] = {}

    try:
        for key in candidate_keys:
            ref_reason = find_storage_key_reference_reason(
                db,
                key,
                exclude_video_job_id=job.id,
            )
            if ref_reason:
                preserved_keys[key] = ref_reason
            else:
                keys_to_clean.append(key)

        job.is_deleted = True
        job.deleted_at = now
        job.deleted_by = principal.audit_label
        job.deletion_reason = (reason or "Removed from video detection history").strip()[:255]
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to archive video detection job id=%s", job_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to delete video detection job. Database changes were rolled back.",
        )

    cleanup_outcome = execute_post_commit_storage_cleanup(
        storage,
        settings,
        keys_to_clean,
        preserved_keys=preserved_keys,
        context_type="video_detection_archive",
        context_id=str(job_id),
    )

    return VideoDetectionDeleteResponse(
        status="archived",
        id=job.id,
        source_filename=job.source_filename,
        deleted_at=now,
        deleted_by=principal.audit_label,
        storage_objects_cleaned=cleanup_outcome.cleaned_count,
        storage_objects_preserved=cleanup_outcome.preserved_count,
        storage_cleanup_failed=cleanup_outcome.failed_count,
    )
