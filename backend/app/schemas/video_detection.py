from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field

from app.schemas.detection import BoundingBoxResponse


class VideoSpeciesSummaryItem(BaseModel):
    species_label: str
    common_name: str | None = None
    scientific_name: str | None = None
    taxonomic_rank: str | None = None
    classification_status: str | None = None
    taxonomy_id: str | None = None
    taxonomic_hierarchy: dict[str, Any] | None = None
    unique_count: int = Field(..., ge=0)
    total_appearances: int = Field(..., ge=0)
    avg_confidence: float = Field(..., ge=0.0, le=1.0)
    max_confidence: float = Field(..., ge=0.0, le=1.0)
    first_seen_seconds: float = Field(..., ge=0.0)
    last_seen_seconds: float = Field(..., ge=0.0)
    track_ids: list[int] = Field(default_factory=list)


class VideoTrackSummaryItem(BaseModel):
    track_id: int = Field(..., ge=1)
    category: Literal["animal", "human", "vehicle"] = "animal"
    species_label: str
    common_name: str | None = None
    scientific_name: str | None = None
    taxonomic_rank: str | None = None
    classification_status: str | None = None
    taxonomy_id: str | None = None
    taxonomic_hierarchy: dict[str, Any] | None = None
    original_prediction: str | None = None
    uncertainty_reason: str | None = None
    detector_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    classification_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    raw_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    calibrated_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    confidence_tier: str | None = None
    supporting_frames_count: int | None = Field(default=None, ge=0)
    first_seen_seconds: float = Field(..., ge=0.0)
    last_seen_seconds: float = Field(..., ge=0.0)
    duration_seconds: float = Field(..., ge=0.0)
    frame_count: int = Field(..., ge=1)
    avg_confidence: float = Field(..., ge=0.0, le=1.0)
    max_confidence: float = Field(..., ge=0.0, le=1.0)
    needs_review: bool = False
    best_frame_index: int = Field(..., ge=0)
    best_timestamp_seconds: float = Field(..., ge=0.0)
    animal_identity_id: str | None = None
    animal_code: str | None = None
    reid_match_id: str | None = None
    embedding_id: str | None = None
    reid_decision: str | None = None
    reid_review_status: str | None = None
    reid_similarity_score: float | None = None
    crop_image_url: str | None = None


class VideoDetectionEventResponse(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    track_id: int = Field(..., ge=1)
    frame_index: int = Field(..., ge=0)
    timestamp_seconds: float = Field(..., ge=0.0)
    category: Literal["animal", "human", "vehicle"] = "animal"
    species_label: str
    common_name: str | None = None
    scientific_name: str | None = None
    detector_confidence: float = Field(..., ge=0.0, le=1.0)
    species_confidence: float = Field(..., ge=0.0, le=1.0)
    classification_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    taxonomic_rank: str | None = None
    classification_status: str | None = None
    taxonomy_id: str | None = None
    taxonomic_hierarchy: dict[str, Any] | None = None
    original_prediction: str | None = None
    uncertainty_reason: str | None = None
    needs_review: bool = False
    bbox: BoundingBoxResponse
    is_track_first_seen: bool = False
    animal_identity_id: uuid.UUID | None = None
    animal_code: str | None = None
    reid_match_id: uuid.UUID | None = None
    embedding_id: uuid.UUID | None = None
    reid_decision: str | None = None
    reid_similarity_score: float | None = None


VideoJobStatusLiteral = Literal[
    "queued",
    "processing",
    "cancel_requested",
    "cancelled",
    "completed",
    "failed",
]


class VideoDetectionStatusResponse(BaseModel):
    id: uuid.UUID
    status: VideoJobStatusLiteral
    progress_percent: int = Field(..., ge=0, le=100)
    current_stage: str
    frames_processed: int = Field(..., ge=0)
    sampled_frames_count: int = Field(..., ge=0)
    unique_tracks_count: int = Field(..., ge=0)
    unique_animals_count: int = Field(..., ge=0)
    total_detection_events: int = Field(..., ge=0)
    processing_duration_ms: int = Field(..., ge=0)
    processed_video_ready: bool = False
    processed_video_url: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    cancellation_requested_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancellation_reason: str | None = None
    last_heartbeat_at: datetime | None = None
    last_progress_at: datetime | None = None
    worker_id: str | None = None
    execution_attempt: int = Field(default=1, ge=1)
    can_cancel: bool = False
    can_retry: bool = False
    updated_at: datetime


class VideoDetectionJobResponse(BaseModel):
    id: uuid.UUID
    source_filename: str
    content_type: str
    file_size_bytes: int
    storage_backend: str

    source_video_url: str
    processed_video_ready: bool = False
    processed_video_url: str | None = None
    processed_content_type: str | None = None
    processed_file_size_bytes: int | None = None
    thumbnail_url: str | None = None

    duration_seconds: float
    source_fps: float
    width: int
    height: int
    total_frames: int

    sample_fps: float
    sampled_frames_count: int
    frames_processed: int
    status: VideoJobStatusLiteral
    progress_percent: int
    current_stage: str
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    cancellation_requested_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancellation_reason: str | None = None
    last_heartbeat_at: datetime | None = None
    last_progress_at: datetime | None = None
    worker_id: str | None = None
    execution_attempt: int = Field(default=1, ge=1)
    processing_duration_ms: int

    total_detection_events: int
    unique_tracks_count: int
    unique_animals_count: int
    primary_species: str | None = None
    primary_confidence: float | None = None
    primary_taxonomic_rank: str | None = None
    primary_classification_status: str | None = None
    primary_taxonomy_id: str | None = None
    primary_hierarchy: dict[str, Any] | None = None
    species_summary: list[VideoSpeciesSummaryItem] = Field(default_factory=list)
    tracks_summary: list[VideoTrackSummaryItem] = Field(default_factory=list)
    events: list[VideoDetectionEventResponse] = Field(default_factory=list)

    detector_model: str
    classifier_model: str
    tracker_name: str

    country_code: str | None = None
    admin1_region: str | None = None
    camera_id: uuid.UUID | None = None
    village_id: uuid.UUID | None = None
    captured_at: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None
    location_name: str | None = None
    idempotency_key: str | None = None

    uploaded_by_user_id: uuid.UUID | None = None
    can_cancel: bool = False
    can_retry: bool = False
    can_delete: bool = False
    is_deleted: bool = False
    created_at: datetime
    updated_at: datetime


class VideoJobCancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=255)


class VideoJobCancelResponse(BaseModel):
    id: uuid.UUID
    status: VideoJobStatusLiteral
    current_stage: str
    progress_percent: int = Field(..., ge=0, le=100)
    cancellation_requested_at: datetime | None = None
    cancelled_at: datetime | None = None
    cancellation_reason: str | None = None
    execution_attempt: int = Field(default=1, ge=1)
    worker_termination_pending: bool = False
    message: str


class VideoDetectionJobListResponse(BaseModel):
    items: list[VideoDetectionJobResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class VideoDetectionEventListResponse(BaseModel):
    job_id: uuid.UUID
    items: list[VideoDetectionEventResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class VideoDetectionDeleteResponse(BaseModel):
    status: Literal["archived", "deleted"] = "archived"
    id: uuid.UUID
    source_filename: str
    deleted_at: datetime
    deleted_by: str
    storage_objects_cleaned: int = 0
    storage_objects_preserved: int = 0
    storage_cleanup_failed: int = 0
    events_deleted: int = 0
    reid_records_deleted: int = 0
