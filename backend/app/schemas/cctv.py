from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field


class CctvCameraCreate(BaseModel):
    camera_code: str = Field(..., min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_\-\.]+$")
    name: str = Field(..., min_length=2, max_length=160)
    location_name: str = Field(..., min_length=2, max_length=200)
    forest_range: str = Field(..., min_length=2, max_length=120)
    district: str = Field(default="Bandipur Division", min_length=2, max_length=120)
    village_id: uuid.UUID | None = None
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)

    # Write-only stream config (encrypted at rest; NEVER returned in responses)
    rtsp_url: str = Field(..., min_length=8, max_length=1024)
    stream_username: str | None = Field(default=None, max_length=160)
    stream_password: str | None = Field(default=None, max_length=256)

    enabled: bool = True
    confidence_threshold: float = Field(default=0.45, ge=0.05, le=0.99)
    frame_interval_seconds: float = Field(default=1.5, ge=0.25, le=30.0)
    input_width: int = Field(default=640, ge=240, le=1920)
    detection_cooldown_seconds: int = Field(default=45, ge=5, le=3600)
    reconnect_interval_seconds: int = Field(default=10, ge=2, le=120)
    country_code: str | None = Field(default="IND", max_length=8)


class CctvCameraUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    location_name: str | None = Field(default=None, min_length=2, max_length=200)
    forest_range: str | None = Field(default=None, min_length=2, max_length=120)
    district: str | None = Field(default=None, min_length=2, max_length=120)
    village_id: uuid.UUID | None = None
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)

    # Optional write-only stream/credential rotation (leave omitted/blank to keep existing)
    rtsp_url: str | None = Field(default=None, min_length=8, max_length=1024)
    stream_username: str | None = Field(default=None, max_length=160)
    stream_password: str | None = Field(default=None, max_length=256)
    clear_credentials: bool = False

    enabled: bool | None = None
    confidence_threshold: float | None = Field(default=None, ge=0.05, le=0.99)
    frame_interval_seconds: float | None = Field(default=None, ge=0.25, le=30.0)
    input_width: int | None = Field(default=None, ge=240, le=1920)
    detection_cooldown_seconds: int | None = Field(default=None, ge=5, le=3600)
    reconnect_interval_seconds: int | None = Field(default=None, ge=2, le=120)
    country_code: str | None = Field(default=None, max_length=8)


class CctvCameraResponse(BaseModel):
    """Browser-safe CCTV camera DTO: NEVER exposes raw RTSP URLs, hosts, usernames, or passwords."""

    id: uuid.UUID
    camera_code: str
    name: str
    location_name: str
    forest_range: str
    district: str
    village_id: uuid.UUID | None = None
    latitude: float
    longitude: float

    stream_protocol: str
    masked_stream_hint: str
    has_credentials: bool

    enabled: bool
    monitoring_desired: bool
    connection_status: Literal["offline", "connecting", "online", "reconnecting", "error"] | str
    worker_status: Literal["stopped", "starting", "running", "reconnecting", "error"] | str
    worker_alive: bool = False

    confidence_threshold: float
    frame_interval_seconds: float
    input_width: int
    detection_cooldown_seconds: int
    reconnect_interval_seconds: int
    country_code: str | None = None

    last_connected_at: datetime | None = None
    last_heartbeat_at: datetime | None = None
    last_detection_at: datetime | None = None
    last_detected_species: str | None = None
    total_detections_count: int = 0
    active_tracks_count: int = 0
    frames_processed: int = 0
    frames_dropped: int = 0
    reconnect_attempts: int = 0
    last_error: str | None = None

    preview_url: str
    stream_url: str
    created_at: datetime
    updated_at: datetime


class CctvCameraListResponse(BaseModel):
    items: list[CctvCameraResponse]
    total: int
    active_workers: int
    max_active_cameras: int
    worker_mode: str


class CctvDetectionEventResponse(BaseModel):
    id: uuid.UUID
    cctv_camera_id: uuid.UUID
    camera_code: str | None = None
    camera_name: str | None = None
    track_id: int
    category: str
    species_label: str
    common_name: str | None = None
    scientific_name: str | None = None
    detector_confidence: float
    species_confidence: float
    classification_confidence: float | None = None
    taxonomic_rank: str | None = None
    classification_status: str | None = None
    taxonomy_id: str | None = None
    taxonomic_hierarchy: dict[str, Any] | None = None
    original_prediction: str | None = None
    uncertainty_reason: str | None = None
    needs_review: bool = False
    bbox: dict[str, Any] = Field(default_factory=dict)
    detected_at: datetime
    latitude: float
    longitude: float
    location_name: str
    forest_range: str
    village_id: uuid.UUID | None = None
    snapshot_url: str | None = None
    crop_image_url: str | None = None
    generated_sighting_id: uuid.UUID | None = None
    generated_alert_ids: list[str] = Field(default_factory=list)
    alert_triggered: bool = False
    animal_identity_id: uuid.UUID | None = None
    animal_code: str | None = None
    reid_match_id: uuid.UUID | None = None
    embedding_id: uuid.UUID | None = None
    reid_decision: str | None = None
    reid_similarity_score: float | None = None
    created_at: datetime


class CctvDetectionEventListResponse(BaseModel):
    items: list[CctvDetectionEventResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


class CctvConnectionTestResponse(BaseModel):
    camera_id: uuid.UUID
    reachable: bool
    latency_ms: int
    width: int | None = None
    height: int | None = None
    message: str


class CctvWorkerHealthResponse(BaseModel):
    worker_mode: str
    active_workers: int
    max_active_cameras: int
    workers: list[dict[str, Any]] = Field(default_factory=list)
