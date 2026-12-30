"""Pydantic v2 request/response schemas for the WICPS Office Security Module."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

SeverityLiteral = Literal["Low", "Medium", "High", "Critical"]
SecurityEventTypeLiteral = Literal[
    "unauthorized_person_detected",
    "restricted_zone_entry",
    "loitering_detected",
    "possible_laptop_removal",
    "camera_disconnected",
    "camera_restored",
    "suspicious_activity",
]
SecurityEventStatusLiteral = Literal["open", "acknowledged", "resolved", "false_positive"]
ReviewActionLiteral = Literal["acknowledge", "resolve", "false_positive", "reopen"]
ZoneTypeLiteral = Literal["entrance", "workstation", "server_room", "storage", "exit", "restricted", "other"]
OverrideModeLiteral = Literal["auto", "armed", "disarmed", "maintenance"]
AlertChannelLiteral = Literal["in_app", "email", "whatsapp"]


class OfficeSecurityCapabilityItem(BaseModel):
    status: str
    available_in_codebase: bool
    model: str
    notes: str


class OfficeSecurityModeStatus(BaseModel):
    effective_mode: str
    monitoring_active: bool
    is_restricted_hours: bool
    is_office_open: bool
    is_holiday: bool
    is_working_day: bool
    override_source: str | None = None
    timezone_name: str
    local_timestamp_iso: str
    reason: str


class OfficeSecurityModuleStatusResponse(BaseModel):
    module: str = "office_security"
    disclaimer: str
    schedule_configured: bool
    mode: OfficeSecurityModeStatus
    capabilities: dict[str, OfficeSecurityCapabilityItem]


class OfficeSecurityDashboardResponse(BaseModel):
    total_cameras: int
    online_cameras: int
    offline_cameras: int
    active_workers: int = 0
    active_incidents: int
    today_events: int
    high_risk_events: int
    alert_delivery_summary: dict[str, int]
    camera_activity: list[dict[str, Any]]
    recent_events: list["OfficeSecurityEventResponse"]
    mode: OfficeSecurityModeStatus
    schedule_summary: dict[str, Any] | None = None
    capabilities: dict[str, OfficeSecurityCapabilityItem]


# ---------------------------------------------------------------------------
# Cameras & Worker Health (Phase 2)
# ---------------------------------------------------------------------------


class OfficeSecurityCameraResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    camera_code: str
    name: str
    office_location: str
    building: str | None = None
    floor_label: str | None = None
    area_label: str | None = None
    linked_cctv_camera_id: uuid.UUID | None = None
    duplicate_stream_warning: bool = False
    worker_running: bool = False
    stream_protocol: str
    masked_stream_hint: str
    has_credentials: bool = False
    has_preview: bool = False
    enabled: bool
    monitoring_desired: bool
    connection_status: str
    worker_status: str
    confidence_threshold: float
    frame_interval_seconds: float
    input_width: int
    detection_cooldown_seconds: int
    reconnect_interval_seconds: int
    last_connected_at: datetime | None = None
    last_heartbeat_at: datetime | None = None
    last_detection_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class OfficeSecurityCameraCreateRequest(BaseModel):
    camera_code: str = Field(..., min_length=2, max_length=64)
    name: str = Field(..., min_length=2, max_length=160)
    office_location: str = Field(..., min_length=2, max_length=200)
    building: str | None = Field(default=None, max_length=120)
    floor_label: str | None = Field(default=None, max_length=64)
    area_label: str | None = Field(default=None, max_length=120)
    stream_url: str = Field(..., min_length=6, max_length=1024)
    username: str | None = Field(default=None, max_length=160)
    password: str | None = Field(default=None, max_length=256)
    enabled: bool = True
    confidence_threshold: float = Field(default=0.45, ge=0.05, le=0.99)
    frame_interval_seconds: float = Field(default=1.0, ge=0.25, le=30.0)
    input_width: int = Field(default=640, ge=240, le=1920)
    detection_cooldown_seconds: int = Field(default=90, ge=5, le=3600)
    reconnect_interval_seconds: int = Field(default=10, ge=2, le=120)


class OfficeSecurityCameraUpdateRequest(BaseModel):
    camera_code: str | None = Field(default=None, min_length=2, max_length=64)
    name: str | None = Field(default=None, min_length=2, max_length=160)
    office_location: str | None = Field(default=None, min_length=2, max_length=200)
    building: str | None = Field(default=None, max_length=120)
    floor_label: str | None = Field(default=None, max_length=64)
    area_label: str | None = Field(default=None, max_length=120)
    stream_url: str | None = Field(default=None, min_length=6, max_length=1024)
    username: str | None = Field(default=None, max_length=160)
    password: str | None = Field(default=None, max_length=256)
    clear_credentials: bool = False
    enabled: bool | None = None
    confidence_threshold: float | None = Field(default=None, ge=0.05, le=0.99)
    frame_interval_seconds: float | None = Field(default=None, ge=0.25, le=30.0)
    input_width: int | None = Field(default=None, ge=240, le=1920)
    detection_cooldown_seconds: int | None = Field(default=None, ge=5, le=3600)
    reconnect_interval_seconds: int | None = Field(default=None, ge=2, le=120)


class LinkCctvCameraRequest(BaseModel):
    cctv_camera_id: uuid.UUID
    camera_code: str | None = Field(default=None, min_length=2, max_length=64)
    name: str | None = Field(default=None, min_length=2, max_length=160)
    office_location: str = Field(..., min_length=2, max_length=200)
    building: str | None = Field(default=None, max_length=120)
    floor_label: str | None = Field(default=None, max_length=64)
    area_label: str | None = Field(default=None, max_length=120)
    enabled: bool = True
    confidence_threshold: float = Field(default=0.45, ge=0.05, le=0.99)
    frame_interval_seconds: float = Field(default=1.0, ge=0.25, le=30.0)
    input_width: int = Field(default=640, ge=240, le=1920)
    detection_cooldown_seconds: int = Field(default=90, ge=5, le=3600)
    reconnect_interval_seconds: int = Field(default=10, ge=2, le=120)


class AvailableCctvCameraItem(BaseModel):
    id: uuid.UUID
    camera_code: str
    name: str
    zone_name: str | None = None
    masked_stream_hint: str
    stream_protocol: str
    connection_status: str
    night_watch_worker_running: bool
    already_linked_office_camera_id: uuid.UUID | None = None
    duplicate_stream_warning: bool


class ConnectionTestResponse(BaseModel):
    reachable: bool
    latency_ms: int
    width: int | None = None
    height: int | None = None
    message: str


class MonitoringActionResponse(BaseModel):
    camera_id: uuid.UUID
    action: Literal["start", "stop"]
    worker_running: bool
    duplicate_stream_warning: bool = False
    connection_status: str
    worker_status: str
    message: str


class WorkerHealthResponse(BaseModel):
    active_workers: int
    max_active_cameras: int
    workers: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Office Schedules & Manual Override (Phase 3)
# ---------------------------------------------------------------------------


class TemporaryExceptionItem(BaseModel):
    start_iso: str = Field(..., min_length=10, max_length=64)
    end_iso: str = Field(..., min_length=10, max_length=64)
    mode: Literal["armed", "disarmed", "maintenance"]
    label: str = Field(default="", max_length=160)


class OfficeSecurityScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    office_location: str | None = None
    opening_time: str
    closing_time: str
    restricted_start_time: str
    restricted_end_time: str
    timezone_name: str
    working_days_json: list[int]
    holidays_json: list[str]
    temporary_exceptions_json: list[dict[str, Any]]
    manual_override_mode: OverrideModeLiteral
    manual_override_until: datetime | None = None
    enabled: bool
    is_default: bool
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class OfficeSecurityScheduleCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    office_location: str | None = Field(default=None, max_length=200)
    opening_time: str = Field(default="10:00", max_length=8)
    closing_time: str = Field(default="22:00", max_length=8)
    restricted_start_time: str = Field(default="22:00", max_length=8)
    restricted_end_time: str = Field(default="06:00", max_length=8)
    timezone_name: str = Field(default="Asia/Kolkata", max_length=64)
    working_days_json: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5])
    holidays_json: list[str] = Field(default_factory=list)
    temporary_exceptions_json: list[TemporaryExceptionItem] = Field(default_factory=list)
    enabled: bool = True
    is_default: bool = False
    notes: str | None = Field(default=None, max_length=500)


class OfficeSecurityScheduleUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    office_location: str | None = Field(default=None, max_length=200)
    opening_time: str | None = Field(default=None, max_length=8)
    closing_time: str | None = Field(default=None, max_length=8)
    restricted_start_time: str | None = Field(default=None, max_length=8)
    restricted_end_time: str | None = Field(default=None, max_length=8)
    timezone_name: str | None = Field(default=None, max_length=64)
    working_days_json: list[int] | None = None
    holidays_json: list[str] | None = None
    temporary_exceptions_json: list[TemporaryExceptionItem] | None = None
    enabled: bool | None = None
    is_default: bool | None = None
    notes: str | None = Field(default=None, max_length=500)


class ScheduleManualOverrideRequest(BaseModel):
    mode: OverrideModeLiteral
    until: datetime | None = None
    notes: str | None = Field(default=None, max_length=320)


class ScheduleEvaluateRequest(BaseModel):
    schedule_id: uuid.UUID | None = None
    timestamp_iso: str | None = Field(default=None, max_length=64)


# ---------------------------------------------------------------------------
# Security Zones (Phase 3)
# ---------------------------------------------------------------------------


class OfficeSecurityZoneResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    camera_id: uuid.UUID
    name: str
    zone_type: ZoneTypeLiteral
    polygon_json: list[list[float]]
    severity: SeverityLiteral
    loitering_threshold_seconds: int
    detect_entry: bool
    detect_exit: bool
    restricted_hours_only: bool
    alert_rules_json: dict[str, Any]
    enabled: bool
    created_at: datetime
    updated_at: datetime


class OfficeSecurityZoneCreateRequest(BaseModel):
    camera_id: uuid.UUID
    name: str = Field(..., min_length=2, max_length=160)
    zone_type: ZoneTypeLiteral = "restricted"
    polygon_json: list[list[float]] = Field(..., min_length=3)
    severity: SeverityLiteral = "High"
    loitering_threshold_seconds: int = Field(default=60, ge=5, le=3600)
    detect_entry: bool = True
    detect_exit: bool = True
    restricted_hours_only: bool = True
    alert_rules_json: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class OfficeSecurityZoneUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    zone_type: ZoneTypeLiteral | None = None
    polygon_json: list[list[float]] | None = Field(default=None, min_length=3)
    severity: SeverityLiteral | None = None
    loitering_threshold_seconds: int | None = Field(default=None, ge=5, le=3600)
    detect_entry: bool | None = None
    detect_exit: bool | None = None
    restricted_hours_only: bool | None = None
    alert_rules_json: dict[str, Any] | None = None
    enabled: bool | None = None


# ---------------------------------------------------------------------------
# Object / Laptop Monitoring (Phase 5)
# ---------------------------------------------------------------------------


class ObjectDetectorCatalogItem(BaseModel):
    backend: str
    class_verified: bool
    available: bool
    description: str


class OfficeSecurityObjectConfigResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    camera_id: uuid.UUID
    zone_id: uuid.UUID
    label: str
    object_type: str
    expected_count: int
    detector_backend: str
    baseline_snapshot_key: str | None = None
    baseline_captured_at: datetime | None = None
    baseline_present_threshold: float
    min_brightness: float
    min_blur_score: float
    confirmation_frames: int
    confirmation_seconds: int
    current_status: str
    last_observed_count: int | None = None
    last_evaluated_at: datetime | None = None
    last_transition_reason: str | None = None
    enabled: bool
    created_at: datetime
    updated_at: datetime


class OfficeSecurityObjectConfigCreateRequest(BaseModel):
    camera_id: uuid.UUID
    zone_id: uuid.UUID
    label: str = Field(..., min_length=2, max_length=160)
    object_type: str = Field(default="laptop", min_length=2, max_length=64)
    expected_count: int = Field(default=1, ge=1, le=50)
    detector_backend: str = Field(default="baseline_diff_heuristic", max_length=64)
    baseline_present_threshold: float = Field(default=0.72, ge=0.1, le=0.99)
    min_brightness: float = Field(default=25.0, ge=0.0, le=255.0)
    min_blur_score: float = Field(default=15.0, ge=0.0, le=5000.0)
    confirmation_frames: int = Field(default=3, ge=1, le=60)
    confirmation_seconds: int = Field(default=15, ge=1, le=600)
    enabled: bool = True


class OfficeSecurityObjectConfigUpdateRequest(BaseModel):
    label: str | None = Field(default=None, min_length=2, max_length=160)
    object_type: str | None = Field(default=None, min_length=2, max_length=64)
    expected_count: int | None = Field(default=None, ge=1, le=50)
    detector_backend: str | None = Field(default=None, max_length=64)
    baseline_present_threshold: float | None = Field(default=None, ge=0.1, le=0.99)
    min_brightness: float | None = Field(default=None, ge=0.0, le=255.0)
    min_blur_score: float | None = Field(default=None, ge=0.0, le=5000.0)
    confirmation_frames: int | None = Field(default=None, ge=1, le=60)
    confirmation_seconds: int | None = Field(default=None, ge=1, le=600)
    enabled: bool | None = None


class CaptureBaselineResponse(BaseModel):
    config_id: uuid.UUID
    captured: bool
    baseline_snapshot_key: str | None = None
    baseline_captured_at: datetime | None = None
    extractor: str
    class_verified: bool
    brightness: float | None = None
    blur_score: float | None = None
    message: str


# ---------------------------------------------------------------------------
# Events, Alerts & Evidence (Phase 6)
# ---------------------------------------------------------------------------


class OfficeSecurityAlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: uuid.UUID
    channel: AlertChannelLiteral
    recipient_masked: str
    delivery_status: str
    retry_count: int
    max_retries: int
    next_retry_at: datetime | None = None
    sent_at: datetime | None = None
    provider_message_id: str | None = None
    error_code: str | None = None
    error_detail: str | None = None
    created_at: datetime
    updated_at: datetime


class OfficeSecurityEvidenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    event_id: uuid.UUID | None = None
    camera_id: uuid.UUID | None = None
    evidence_type: Literal["snapshot", "baseline", "video_clip"]
    content_type: str
    size_bytes: int
    duration_seconds: float | None = None
    sha256_checksum: str | None = None
    retention_expires_at: datetime | None = None
    captured_at: datetime
    download_count: int
    last_downloaded_by: str | None = None
    last_downloaded_at: datetime | None = None


class OfficeSecurityEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    camera_id: uuid.UUID | None = None
    zone_id: uuid.UUID | None = None
    object_config_id: uuid.UUID | None = None
    event_type: SecurityEventTypeLiteral
    severity: SeverityLiteral
    confidence: float | None = None
    event_timestamp: datetime
    track_id: int | None = None
    entry_time: datetime | None = None
    duration_seconds: float | None = None
    summary: str
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    snapshot_object_key: str | None = None
    video_clip_object_key: str | None = None
    status: SecurityEventStatusLiteral
    assigned_reviewer_user_id: uuid.UUID | None = None
    assigned_reviewer_name: str | None = None
    review_notes: str | None = None
    acknowledged_at: datetime | None = None
    resolved_at: datetime | None = None
    updated_by_name: str | None = None
    created_at: datetime
    updated_at: datetime


class OfficeSecurityEventDetailResponse(OfficeSecurityEventResponse):
    alerts: list[OfficeSecurityAlertResponse] = Field(default_factory=list)
    evidence: list[OfficeSecurityEvidenceResponse] = Field(default_factory=list)


class OfficeSecurityEventReviewRequest(BaseModel):
    action: ReviewActionLiteral
    review_notes: str | None = Field(default=None, max_length=2000)


class AlertRetrySweepResponse(BaseModel):
    processed: int
    sent: int
    failed: int
    skipped: int


class EvidenceRetentionCleanupResponse(BaseModel):
    deleted_records: int
    deleted_blobs: int
    storage_errors: int


class OfficeSecuritySettingsResponse(BaseModel):
    retention_days: int
    enabled_channels: list[AlertChannelLiteral]
    email_recipients: list[str]
    default_person_confidence: float
    default_loitering_seconds: int
    default_cooldown_seconds: int
    object_detector_backend: str
    updated_at: datetime | None = None


class OfficeSecuritySettingsUpdateRequest(BaseModel):
    retention_days: int = Field(default=30, ge=1, le=365)
    enabled_channels: list[AlertChannelLiteral] = Field(default_factory=lambda: ["in_app"])
    email_recipients: list[str] = Field(default_factory=list)
    default_person_confidence: float = Field(default=0.45, ge=0.05, le=0.99)
    default_loitering_seconds: int = Field(default=60, ge=5, le=3600)
    default_cooldown_seconds: int = Field(default=90, ge=5, le=3600)


class OfficeSecurityListResponse(BaseModel):
    total: int
    items: list[Any]


OfficeSecurityDashboardResponse.model_rebuild()
