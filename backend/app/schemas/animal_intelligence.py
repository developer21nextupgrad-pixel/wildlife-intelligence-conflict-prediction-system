from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import NonEmptyStr, SeverityLiteral


class UnifiedDetectionHistoryItem(BaseModel):
    id: str
    source_type: Literal["image", "video", "cctv"] = "image"
    observed_at: datetime
    species: str
    confidence: float | None = None
    location_name: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    camera_name: str | None = None
    video_filename: str | None = None
    track_id: int | None = None
    video_timestamp_seconds: float | None = None
    detection_id: uuid.UUID | None = None
    video_job_id: uuid.UUID | None = None
    video_event_id: uuid.UUID | None = None
    cctv_camera_id: uuid.UUID | None = None
    cctv_event_id: uuid.UUID | None = None
    reid_match_id: uuid.UUID | None = None
    reid_decision: str | None = None
    review_status: str | None = None
    similarity_score: float | None = None
    crop_image_url: str | None = None
    source_media_url: str | None = None
    thumbnail_url: str | None = None


class TaxonReferenceItem(BaseModel):
    taxonomy_id: str
    scientific_name: str
    common_name: str
    taxonomic_rank: str
    hierarchy: dict[str, str | None] = Field(default_factory=dict)
    species_family: str | None = None
    aliases: list[str] = Field(default_factory=list)


class TaxonReferenceListResponse(BaseModel):
    items: list[TaxonReferenceItem]
    total: int


class AnimalIdentitySummaryResponse(BaseModel):
    id: uuid.UUID
    animal_code: str
    species: str
    species_family: str | None = None
    scientific_name: str | None = None
    taxonomic_rank: str | None = None
    taxonomy_id: str | None = None
    taxonomic_hierarchy: dict[str, Any] | None = None
    species_prefix: str
    status: str
    verification_status: str
    merged_into_identity_id: uuid.UUID | None = None
    primary_crop_url: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    total_sightings: int
    reference_image_count: int
    detection_sources: list[str] = Field(default_factory=list)
    source_counts: dict[str, int] = Field(default_factory=dict)
    total_detection_events: int = 0
    last_location: str | None = None
    notes: str | None = None
    can_delete: bool = False
    created_at: datetime
    updated_at: datetime


class AnimalEmbeddingImageResponse(BaseModel):
    id: uuid.UUID
    source_type: str = "image"
    detection_id: uuid.UUID | None = None
    video_job_id: uuid.UUID | None = None
    video_event_id: uuid.UUID | None = None
    cctv_camera_id: uuid.UUID | None = None
    cctv_event_id: uuid.UUID | None = None
    track_id: int | None = None
    observed_at: datetime | None = None
    location_name: str | None = None
    detection_item_index: int
    animal_identity_id: uuid.UUID | None = None
    crop_image_url: str
    source_image_url: str | None = None
    species: str
    model_name: str
    model_version: str
    embedding_dim: int
    crop_width: int
    crop_height: int
    blur_score: float
    quality_passed: bool
    is_reference: bool
    created_at: datetime


class IdentityReviewLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    match_id: uuid.UUID | None = None
    animal_identity_id: uuid.UUID | None = None
    previous_animal_id: uuid.UUID | None = None
    action: str
    reviewed_by: str
    reviewed_at: datetime
    reason: str | None = None


class ReidMatchResponse(BaseModel):
    id: uuid.UUID
    source_type: str = "image"
    detection_id: uuid.UUID | None = None
    video_job_id: uuid.UUID | None = None
    video_event_id: uuid.UUID | None = None
    cctv_camera_id: uuid.UUID | None = None
    cctv_event_id: uuid.UUID | None = None
    track_id: int | None = None
    observed_at: datetime | None = None
    location_name: str | None = None
    embedding_id: uuid.UUID
    detection_item_index: int
    species: str
    matched_animal_id: uuid.UUID | None = None
    matched_animal_code: str | None = None
    suggested_animal_id: uuid.UUID | None = None
    suggested_animal_code: str | None = None
    similarity_score: float | None = None
    decision: str
    review_status: str
    review_reason: str | None = None
    top_candidates: list[dict[str, Any]] = Field(default_factory=list)
    crop_image_url: str
    source_image_url: str | None = None
    model_version: str
    thresholds_snapshot: dict[str, Any] = Field(default_factory=dict)
    can_delete: bool = False
    created_at: datetime
    updated_at: datetime


class AnimalIdentityDetailResponse(AnimalIdentitySummaryResponse):
    images: list[AnimalEmbeddingImageResponse] = Field(default_factory=list)
    matches: list[ReidMatchResponse] = Field(default_factory=list)
    review_logs: list[IdentityReviewLogResponse] = Field(default_factory=list)
    detection_history: list[UnifiedDetectionHistoryItem] = Field(default_factory=list)
    merged_from_codes: list[str] = Field(default_factory=list)


class ReidReviewRequest(BaseModel):
    action: Literal["confirm", "reject", "mark_needs_review", "reassign"]
    reviewed_by: str | None = Field(default=None, max_length=160)
    reason: str | None = Field(default=None, max_length=2000)
    target_animal_identity_id: uuid.UUID | None = None
    create_new_identity: bool = False


class AnimalMergeRequest(BaseModel):
    source_animal_id: uuid.UUID
    target_animal_id: uuid.UUID
    reason: str | None = Field(default=None, max_length=2000)


class AnimalMergeResponse(BaseModel):
    source_animal_id: uuid.UUID
    source_animal_code: str
    target_animal_id: uuid.UUID
    target_animal_code: str
    reassigned_counts: dict[str, int] = Field(default_factory=dict)
    merged_at: datetime


class AlertRuleCreate(BaseModel):
    name: NonEmptyStr = Field(..., max_length=160)
    species_filter: str | None = Field(default=None, max_length=160)
    risk_level: SeverityLiteral = "High"
    village_id: uuid.UUID | None = None
    zone_name: str | None = Field(default=None, max_length=160)
    min_repeat_count: int = Field(default=1, ge=1, le=50)
    time_window_minutes: int = Field(default=120, ge=1, le=10080)
    min_species_confidence: float = Field(default=0.50, ge=0.0, le=1.0)
    enabled: bool = True
    auto_notify_officer: bool = True
    auto_dispatch_iot_boundary: bool = False
    description: str | None = Field(default=None, max_length=2000)


class AlertRuleUpdate(BaseModel):
    name: NonEmptyStr | None = Field(default=None, max_length=160)
    species_filter: str | None = Field(default=None, max_length=160)
    risk_level: SeverityLiteral | None = None
    village_id: uuid.UUID | None = None
    zone_name: str | None = Field(default=None, max_length=160)
    min_repeat_count: int | None = Field(default=None, ge=1, le=50)
    time_window_minutes: int | None = Field(default=None, ge=1, le=10080)
    min_species_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    enabled: bool | None = None
    auto_notify_officer: bool | None = None
    auto_dispatch_iot_boundary: bool | None = None
    description: str | None = Field(default=None, max_length=2000)


class AlertRuleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    species_filter: str | None = None
    risk_level: str
    village_id: uuid.UUID | None = None
    zone_name: str | None = None
    min_repeat_count: int
    time_window_minutes: int
    min_species_confidence: float
    enabled: bool
    auto_notify_officer: bool
    auto_dispatch_iot_boundary: bool
    description: str | None = None
    created_at: datetime
    updated_at: datetime


class ForestOfficerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    badge_number: str
    role: str
    forest_range: str
    district: str
    latitude: float | None = None
    longitude: float | None = None
    whatsapp_opt_in: bool
    sms_opt_in: bool
    contact_channel: str
    duty_status: str
    on_duty: bool
    notification_enabled: bool
    is_active: bool = True
    has_whatsapp_phone: bool = False
    whatsapp_phone_masked: str | None = None
    created_at: datetime
    updated_at: datetime


class AlertDeliveryAttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    alert_id: uuid.UUID
    officer_id: uuid.UUID | None = None
    officer_name: str
    channel: str
    routing_basis: str
    distance_km: float | None = None
    status: str
    attempt_number: int
    detail: str | None = None
    attempted_at: datetime


class IotDevTestCreate(BaseModel):
    camera_id: uuid.UUID | None = None
    device_code: NonEmptyStr = Field(..., max_length=64)
    species: NonEmptyStr = Field(..., max_length=160)
    animal_identity_id: uuid.UUID | None = None
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    risk_level: SeverityLiteral = "High"
    alert_id: uuid.UUID | None = None


class IotAckRequest(BaseModel):
    acknowledged_by: str | None = Field(default=None, max_length=160)
    ack_note: str | None = Field(default=None, max_length=1000)


class IotEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    alert_id: uuid.UUID | None = None
    camera_id: uuid.UUID | None = None
    device_code: str
    animal_identity_id: uuid.UUID | None = None
    species: str
    confidence: float
    risk_level: str
    event_type: str
    is_dev_test: bool
    payload_json: dict[str, Any]
    delivery_status: str
    retry_count: int
    acknowledged_at: datetime | None = None
    acknowledged_by: str | None = None
    ack_note: str | None = None
    created_at: datetime
    updated_at: datetime


class AnimalHistoryClearRequest(BaseModel):
    history_item_ids: list[uuid.UUID] = Field(default_factory=list, max_length=500)
    clear_all: bool = False
    source_type: Literal["image", "video", "cctv"] | None = None
    reason: str | None = Field(default=None, max_length=255)


class AnimalHistoryDeleteResponse(BaseModel):
    status: Literal["deleted"] = "deleted"
    animal_id: uuid.UUID
    animal_code: str
    history_item_id: uuid.UUID
    preserved_identity: bool = True
    identity_removed: bool = False
    remaining_history_count: int = 0
    updated_reference_image_count: int = 0
    updated_total_sightings: int = 0
    storage_objects_cleaned: int = 0
    storage_objects_preserved: int = 0
    storage_cleanup_failed: int = 0
    deleted_at: datetime
    deleted_by: str


class AnimalHistoryClearResponse(BaseModel):
    status: Literal["cleared"] = "cleared"
    animal_id: uuid.UUID
    animal_code: str
    cleared_count: int = 0
    skipped_unauthorized_count: int = 0
    preserved_identity: bool = True
    identity_removed: bool = False
    remaining_history_count: int = 0
    updated_reference_image_count: int = 0
    updated_total_sightings: int = 0
    storage_objects_cleaned: int = 0
    storage_objects_preserved: int = 0
    storage_cleanup_failed: int = 0
    deleted_at: datetime
    deleted_by: str


class ReidMatchDeleteResponse(BaseModel):
    status: Literal["deleted", "already_deleted"] = "deleted"
    id: uuid.UUID
    source_type: str = "image"
    species: str = ""
    deleted_source_detection: bool = False
    records_deleted: int = 0
    reid_records_deleted: int = 0
    affected_identity_ids: list[uuid.UUID] = Field(default_factory=list)
    removed_identity_ids: list[uuid.UUID] = Field(default_factory=list)
    preserved_identity: bool = True
    identity_removed: bool = False
    storage_objects_cleaned: int = 0
    storage_objects_preserved: int = 0
    storage_cleanup_failed: int = 0
    storage_preserved_reason: str | None = None
    deleted_at: datetime
    deleted_by: str


class AnimalIdentityDeleteResponse(BaseModel):
    status: Literal["deleted", "already_deleted"] = "deleted"
    id: uuid.UUID
    animal_code: str = ""
    species: str = ""
    records_deleted: int = 0
    source_detections_deleted: int = 0
    reid_records_deleted: int = 0
    storage_objects_cleaned: int = 0
    storage_objects_preserved: int = 0
    storage_cleanup_failed: int = 0
    storage_preserved_reason: str | None = None
    deleted_at: datetime
    deleted_by: str
