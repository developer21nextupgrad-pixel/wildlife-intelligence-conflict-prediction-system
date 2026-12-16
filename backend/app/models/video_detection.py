from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.base import GUID, TimestampMixin, utc_now


class VideoDetectionJob(TimestampMixin, Base):
    """Stores metadata, processing lifecycle, tracking summaries, and object storage references
    for uploaded wildlife video animal detection jobs.

    Large raw and annotated video binaries are stored in ObjectStorageBackend (S3/Tigris in
    production, local filesystem in dev) — never inside PostgreSQL.
    """

    __tablename__ = "video_detection_jobs"
    __table_args__ = (
        CheckConstraint("file_size_bytes >= 0", name="ck_video_det_jobs_file_size"),
        CheckConstraint("duration_seconds >= 0", name="ck_video_det_jobs_duration"),
        CheckConstraint("source_fps >= 0", name="ck_video_det_jobs_source_fps"),
        CheckConstraint("width >= 0", name="ck_video_det_jobs_width"),
        CheckConstraint("height >= 0", name="ck_video_det_jobs_height"),
        CheckConstraint("total_frames >= 0", name="ck_video_det_jobs_total_frames"),
        CheckConstraint("sample_fps > 0", name="ck_video_det_jobs_sample_fps"),
        CheckConstraint("sampled_frames_count >= 0", name="ck_video_det_jobs_sampled_frames"),
        CheckConstraint("frames_processed >= 0", name="ck_video_det_jobs_frames_processed"),
        CheckConstraint(
            "progress_percent >= 0 AND progress_percent <= 100",
            name="ck_video_det_jobs_progress",
        ),
        CheckConstraint("total_detection_events >= 0", name="ck_video_det_jobs_det_events"),
        CheckConstraint("unique_tracks_count >= 0", name="ck_video_det_jobs_unique_tracks"),
        CheckConstraint("unique_animals_count >= 0", name="ck_video_det_jobs_unique_animals"),
        CheckConstraint("processing_duration_ms >= 0", name="ck_video_det_jobs_proc_ms"),
        CheckConstraint("execution_attempt >= 1", name="ck_video_det_jobs_exec_attempt"),
        Index("ix_video_det_jobs_status_created", "status", "created_at"),
        Index("ix_video_det_jobs_status_heartbeat", "status", "last_heartbeat_at"),
        Index("ix_video_det_jobs_deleted_created", "is_deleted", "created_at"),
        Index("ix_video_det_jobs_uploaded_by", "uploaded_by_user_id"),
        Index("ix_video_det_jobs_camera_id", "camera_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(64), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Object storage keys (S3/Tigris in production, filesystem in dev)
    source_video_object_key: Mapped[str] = mapped_column(String(512), nullable=False)
    processed_video_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    processed_content_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    processed_file_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    thumbnail_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # Extracted video metadata
    duration_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    source_fps: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    width: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    height: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_frames: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Sampling & background processing progress
    sample_fps: Mapped[float] = mapped_column(Float, nullable=False, default=2.0)
    sampled_frames_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    frames_processed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued")
    progress_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_stage: Mapped[str] = mapped_column(String(64), nullable=False, default="queued")
    error_message: Mapped[str | None] = mapped_column(String(512), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_progress_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    execution_attempt: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    processing_duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Aggregated detection & ByteTrack tracking results
    total_detection_events: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unique_tracks_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unique_animals_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    primary_species: Mapped[str | None] = mapped_column(String(160), nullable=True)
    primary_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    primary_taxonomic_rank: Mapped[str | None] = mapped_column(String(32), nullable=True)
    primary_classification_status: Mapped[str | None] = mapped_column(String(48), nullable=True)
    primary_taxonomy_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    primary_hierarchy: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    species_summary: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    tracks_summary: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    # Model & tracker provenance
    detector_model: Mapped[str] = mapped_column(
        String(160), nullable=False, default="MegaDetector v5a (md_v5a.0.1)"
    )
    classifier_model: Mapped[str] = mapped_column(
        String(160), nullable=False, default="Google SpeciesNet v4.0.3a (always_crop)"
    )
    tracker_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="ByteTrack (IoU + Motion)"
    )

    # Spatial/operational context reusing existing WICPS relationships
    country_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    admin1_region: Mapped[str | None] = mapped_column(String(64), nullable=True)
    camera_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("cameras.id", ondelete="SET NULL"), nullable=True
    )
    village_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("villages.id", ondelete="SET NULL"), nullable=True
    )
    summary_detection_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("animal_detections.id", ondelete="SET NULL"), nullable=True
    )
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    location_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(128), nullable=True, unique=True, index=True
    )

    # Ownership & soft-delete audit trail
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    deletion_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    events: Mapped[list["VideoDetectionEvent"]] = relationship(
        "VideoDetectionEvent",
        back_populates="job",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class VideoDetectionEvent(Base):
    """Timestamp-wise animal detection events associated with a stable ByteTrack track_id."""

    __tablename__ = "video_detection_events"
    __table_args__ = (
        CheckConstraint("frame_index >= 0", name="ck_video_det_events_frame_idx"),
        CheckConstraint("timestamp_seconds >= 0", name="ck_video_det_events_timestamp"),
        CheckConstraint("track_id >= 1", name="ck_video_det_events_track_id"),
        Index("ix_video_det_events_job_ts", "job_id", "timestamp_seconds"),
        Index("ix_video_det_events_job_track", "job_id", "track_id"),
        Index("ix_video_det_events_job_species", "job_id", "species_label"),
        Index("ix_video_det_events_identity", "animal_identity_id"),
        Index("ix_video_det_events_animal_code", "animal_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("video_detection_jobs.id", ondelete="CASCADE"), nullable=False
    )
    track_id: Mapped[int] = mapped_column(Integer, nullable=False)
    frame_index: Mapped[int] = mapped_column(Integer, nullable=False)
    timestamp_seconds: Mapped[float] = mapped_column(Float, nullable=False)

    category: Mapped[str] = mapped_column(String(32), nullable=False, default="animal")
    species_label: Mapped[str] = mapped_column(String(160), nullable=False)
    common_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    scientific_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    detector_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    species_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    classification_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    taxonomic_rank: Mapped[str | None] = mapped_column(String(32), nullable=True)
    classification_status: Mapped[str | None] = mapped_column(String(48), nullable=True)
    taxonomy_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    taxonomic_hierarchy: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    original_prediction: Mapped[str | None] = mapped_column(String(160), nullable=True)
    uncertainty_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bbox: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_track_first_seen: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    animal_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("animal_identities.id", ondelete="SET NULL"), nullable=True
    )
    animal_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reid_match_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey(
            "reid_matches.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_video_det_events_reid_match",
        ),
        nullable=True,
    )
    embedding_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey(
            "animal_embeddings.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_video_det_events_embedding",
        ),
        nullable=True,
    )
    reid_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reid_similarity_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    job: Mapped[VideoDetectionJob] = relationship("VideoDetectionJob", back_populates="events")
