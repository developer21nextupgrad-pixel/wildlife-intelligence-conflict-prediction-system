"""Pydantic request/response schemas for WICPS Night Watch & Smart Emergency Alert System (Part 1)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.night_watch_core import parse_hhmm_time, validate_timezone_name

NightWatchScopeLiteral = Literal["global", "forest_range", "risk_zone"]
NightWatchDayTypeLiteral = Literal["all", "weekday", "weekend", "custom"]
NightWatchOverrideModeLiteral = Literal["force_active", "force_inactive", "custom_window"]
NightWatchRiskCategoryLiteral = Literal["Low", "Medium", "High", "Critical"]


class ScheduleOverrideItem(BaseModel):
    mode: NightWatchOverrideModeLiteral = "custom_window"
    reason: str = Field(..., min_length=2, max_length=255)
    enabled: bool = True
    date: str | None = Field(
        default=None,
        description="Holiday or special-duty date in YYYY-MM-DD (evaluated in schedule timezone).",
    )
    start_at: datetime | None = Field(
        default=None,
        description="Temporary override start timestamp (ISO-8601 timezone-aware).",
    )
    end_at: datetime | None = Field(
        default=None,
        description="Temporary override end timestamp (ISO-8601 timezone-aware).",
    )
    start_time: str | None = Field(default=None, description="Custom window start HH:MM.")
    end_time: str | None = Field(default=None, description="Custom window end HH:MM.")

    @field_validator("start_time", "end_time")
    @classmethod
    def _validate_hhmm(cls, value: str | None) -> str | None:
        if value is not None:
            parse_hhmm_time(value)
        return value


class NightWatchScheduleCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    scope_type: NightWatchScopeLiteral = "global"
    forest_range: str | None = Field(default=None, max_length=120)
    risk_zone_id: UUID | None = None
    start_time: str = Field(default="23:00", max_length=8)
    end_time: str = Field(default="06:00", max_length=8)
    timezone_name: str = Field(default="Asia/Kolkata", max_length=64)
    day_type: NightWatchDayTypeLiteral = "all"
    days_of_week: list[int] | None = Field(
        default=None,
        description="0=Monday .. 6=Sunday (required when day_type='custom').",
    )
    enabled: bool = True
    priority: int = Field(default=100, ge=0, le=1000)
    overrides: list[ScheduleOverrideItem] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)

    @field_validator("start_time", "end_time")
    @classmethod
    def _check_time(cls, value: str) -> str:
        parse_hhmm_time(value)
        return value.strip()

    @field_validator("timezone_name")
    @classmethod
    def _check_tz(cls, value: str) -> str:
        validate_timezone_name(value)
        return value.strip()

    @field_validator("days_of_week")
    @classmethod
    def _check_days(cls, value: list[int] | None) -> list[int] | None:
        if value is None:
            return None
        cleaned = sorted({int(d) for d in value})
        if any(d < 0 or d > 6 for d in cleaned):
            raise ValueError("days_of_week values must be integers between 0 (Mon) and 6 (Sun).")
        return cleaned


class NightWatchScheduleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    start_time: str | None = Field(default=None, max_length=8)
    end_time: str | None = Field(default=None, max_length=8)
    timezone_name: str | None = Field(default=None, max_length=64)
    day_type: NightWatchDayTypeLiteral | None = None
    days_of_week: list[int] | None = None
    enabled: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=1000)
    overrides: list[ScheduleOverrideItem] | None = None
    notes: str | None = Field(default=None, max_length=2000)
    audit_note: str | None = Field(default=None, max_length=500)

    @field_validator("start_time", "end_time")
    @classmethod
    def _check_time(cls, value: str | None) -> str | None:
        if value is not None:
            parse_hhmm_time(value)
            return value.strip()
        return value

    @field_validator("timezone_name")
    @classmethod
    def _check_tz(cls, value: str | None) -> str | None:
        if value is not None:
            validate_timezone_name(value)
            return value.strip()
        return value


class NightWatchScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    scope_type: str
    forest_range: str | None = None
    risk_zone_id: UUID | None = None
    start_time: str
    end_time: str
    timezone_name: str
    day_type: str
    days_of_week_json: list[int] | None = None
    enabled: bool
    priority: int
    overrides_json: list[dict[str, Any]] = Field(default_factory=list)
    notes: str | None = None
    created_by: str | None = None
    updated_by: str | None = None
    created_at: datetime
    updated_at: datetime


class NightWatchScheduleAuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    schedule_id: UUID
    action: str
    actor_name: str
    actor_role: str | None = None
    acted_by_user_id: UUID | None = None
    before_json: dict[str, Any] | None = None
    after_json: dict[str, Any] | None = None
    note: str | None = None
    created_at: datetime


class NightWatchZoneConfigUpdate(BaseModel):
    monitoring_enabled: bool | None = None
    is_restricted: bool | None = None
    severity_override: NightWatchRiskCategoryLiteral | None = None
    clear_severity_override: bool = False
    min_confidence_threshold: float | None = Field(default=None, ge=0.05, le=0.99)
    cooldown_minutes: int | None = Field(default=None, ge=1, le=1440)
    critical_bypass_cooldown: bool | None = None
    proximity_buffer_km: float | None = Field(default=None, ge=0.0, le=50.0)
    assigned_officer_ids: list[UUID] | None = None
    enabled_event_categories: list[str] | None = None
    notes: str | None = Field(default=None, max_length=2000)


class NightWatchZoneItem(BaseModel):
    risk_zone_id: UUID
    name: str
    district: str
    forest_range: str
    village_id: UUID | None = None
    risk_level: str
    risk_score: int
    dominant_species: str
    center_lat: float
    center_lng: float
    monitoring_enabled: bool = True
    is_restricted: bool = True
    severity_override: str | None = None
    min_confidence_threshold: float = 0.45
    cooldown_minutes: int = 30
    critical_bypass_cooldown: bool = True
    proximity_buffer_km: float = 1.0
    assigned_officer_ids: list[str] = Field(default_factory=list)
    enabled_event_categories: list[str] | None = None
    notes: str | None = None
    active_schedule_name: str | None = None
    active_schedule_window: str | None = None
    updated_by: str | None = None
    updated_at: datetime | None = None


class NightWatchEventIngestRequest(BaseModel):
    """Extensible event ingestion payload supporting native WICPS sources and future adapters.

    Note: timestamp & coordinates are intentionally optional at the Pydantic layer so incomplete
    events can still be persisted and logged with an explicit rejection reason rather than
    silently discarded.
    """

    source_type: str = Field(..., min_length=2, max_length=48)
    source_id: str | None = Field(default=None, max_length=160)
    detection_id: str | None = Field(default=None, max_length=160)
    camera_id: UUID | None = None
    cctv_camera_id: UUID | None = None
    animal_identity_id: UUID | None = None
    risk_zone_id: UUID | None = None
    event_category: str = Field(..., min_length=2, max_length=48)
    species: str | None = Field(default=None, max_length=120)
    event_timestamp: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None
    forest_range: str | None = Field(default=None, max_length=120)
    district: str | None = Field(default=None, max_length=120)
    confidence_score: float | None = None
    track_id: int | None = None
    is_verified_source: bool = False
    evidence_ref: str | None = Field(default=None, max_length=512)
    evidence_json: dict[str, Any] | None = None
    idempotency_key: str | None = Field(default=None, max_length=200)
    async_processing: bool = False


class NightWatchEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    source_type: str
    source_id: str | None = None
    detection_id: str | None = None
    camera_id: UUID | None = None
    cctv_camera_id: UUID | None = None
    animal_identity_id: UUID | None = None
    risk_zone_id: UUID | None = None
    village_id: UUID | None = None
    alert_id: UUID | None = None
    schedule_id: UUID | None = None
    event_category: str
    species: str | None = None
    event_timestamp: datetime | None = None
    processed_at: datetime | None = None
    latitude: float | None = None
    longitude: float | None = None
    forest_range: str | None = None
    district: str | None = None
    confidence_score: float | None = None
    evidence_ref: str | None = None
    evidence_json: dict[str, Any] | None = None
    processing_status: str
    rejection_reason: str | None = None
    suppression_reason: str | None = None
    schedule_matched: bool
    schedule_reason: str | None = None
    event_fingerprint: str | None = None
    idempotency_key: str | None = None
    risk_score: float | None = None
    risk_category: str | None = None
    scoring_version: str | None = None
    risk_factors_json: list[dict[str, Any]] | None = None
    decision_explanation: str | None = None
    notification_ready: bool
    notification_payload_json: dict[str, Any] | None = None
    retry_count: int
    max_retries: int
    next_retry_at: datetime | None = None
    last_error: str | None = None
    task_id: str | None = None
    created_at: datetime
    updated_at: datetime


class NightWatchStatusResponse(BaseModel):
    module: str = "WICPS Night Watch & Smart Emergency Alert System (Part 1 & Part 2)"
    enabled: bool
    currently_active: bool
    evaluated_at_utc: datetime
    default_window: str
    default_timezone: str
    active_schedule_name: str | None = None
    active_schedule_reason: str
    configured_schedules_count: int
    monitored_zones_count: int
    background_executor_mode: str
    celery_broker_configured: bool
    whatsapp_delivery_phase: str = "Part 2 Active"
    whatsapp_provider_status: dict[str, Any] | None = None
    detection_capabilities: dict[str, dict[str, Any]]


class NightWatchDashboardResponse(BaseModel):
    generated_at_utc: datetime
    window_hours: int
    currently_active: bool
    active_schedule_summary: str
    total_events: int
    alerts_created_count: int
    suppressed_duplicate_count: int
    suppressed_cooldown_count: int
    outside_schedule_count: int
    rejected_events_count: int
    failed_events_count: int
    notification_ready_count: int
    events_by_risk_category: dict[str, int]
    events_by_category: dict[str, int]
    active_night_watch_alerts_count: int
    unacknowledged_alerts_count: int = 0
    escalated_alerts_count: int = 0
    failed_deliveries_count: int = 0
    sent_whatsapp_count: int = 0
    whatsapp_provider_status: dict[str, Any] | None = None
    monitored_zones_count: int
    recent_events: list[NightWatchEventResponse] = Field(default_factory=list)


class NightWatchRecoveryResponse(BaseModel):
    scanned: int
    retried: int
    dead_lettered: int
    succeeded: int


# ---------------------------------------------------------------------------
# Night Watch Part 2 — Escalation Policies, Officer Actions & Notifications
# ---------------------------------------------------------------------------

NightWatchChannelLiteral = Literal["in_app", "whatsapp", "sms"]


class NightWatchEscalationPolicyCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=160)
    scope_type: NightWatchScopeLiteral = "global"
    forest_range: str | None = Field(default=None, max_length=120)
    risk_zone_id: UUID | None = None
    min_severity: NightWatchRiskCategoryLiteral = "Medium"
    enabled: bool = True
    ack_timeout_minutes: int = Field(default=10, ge=1, le=240)
    max_escalation_levels: int = Field(default=2, ge=1, le=3)
    retry_interval_minutes: int = Field(default=5, ge=1, le=120)
    max_notification_retries: int = Field(default=3, ge=0, le=10)
    critical_immediate_dispatch: bool = True
    critical_notify_supervisor: bool = False
    channels: list[NightWatchChannelLiteral] = Field(default_factory=lambda: ["in_app", "whatsapp"])
    primary_officer_id: UUID | None = None
    backup_officer_id: UUID | None = None
    supervisor_officer_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)


class NightWatchEscalationPolicyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    min_severity: NightWatchRiskCategoryLiteral | None = None
    enabled: bool | None = None
    ack_timeout_minutes: int | None = Field(default=None, ge=1, le=240)
    max_escalation_levels: int | None = Field(default=None, ge=1, le=3)
    retry_interval_minutes: int | None = Field(default=None, ge=1, le=120)
    max_notification_retries: int | None = Field(default=None, ge=0, le=10)
    critical_immediate_dispatch: bool | None = None
    critical_notify_supervisor: bool | None = None
    channels: list[NightWatchChannelLiteral] | None = None
    primary_officer_id: UUID | None = None
    backup_officer_id: UUID | None = None
    supervisor_officer_id: UUID | None = None
    notes: str | None = Field(default=None, max_length=2000)


class NightWatchEscalationPolicyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    scope_type: str
    forest_range: str | None = None
    risk_zone_id: UUID | None = None
    min_severity: str
    enabled: bool
    ack_timeout_minutes: int
    max_escalation_levels: int
    retry_interval_minutes: int
    max_notification_retries: int
    critical_immediate_dispatch: bool
    critical_notify_supervisor: bool
    channels_json: list[str] = Field(default_factory=list)
    primary_officer_id: UUID | None = None
    backup_officer_id: UUID | None = None
    supervisor_officer_id: UUID | None = None
    notes: str | None = None
    created_by: str | None = None
    updated_by: str | None = None
    created_at: datetime
    updated_at: datetime


class NightWatchEscalationEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    alert_id: UUID
    policy_id: UUID | None = None
    escalation_level: int
    event_type: str
    target_officer_id: UUID | None = None
    target_officer_name: str | None = None
    previous_officer_id: UUID | None = None
    previous_status: str | None = None
    new_status: str | None = None
    actor_name: str
    actor_role: str | None = None
    acted_by_user_id: UUID | None = None
    reason: str | None = None
    idempotency_key: str | None = None
    metadata_json: dict[str, Any] | None = None
    created_at: datetime


class NightWatchAlertActionRequest(BaseModel):
    remarks: str | None = Field(default=None, max_length=1500)
    target_officer_id: UUID | None = None
    notify_channels: list[NightWatchChannelLiteral] | None = None


class NightWatchOfficerContactUpdate(BaseModel):
    whatsapp_phone: str | None = Field(default=None, max_length=32)
    whatsapp_opt_in: bool | None = None
    sms_opt_in: bool | None = None
    notification_enabled: bool | None = None
    on_duty: bool | None = None
    is_active: bool | None = None


class NightWatchNotificationStatusResponse(BaseModel):
    generated_at_utc: datetime
    whatsapp: dict[str, Any]
    channels: list[dict[str, Any]]
    totals_by_status: dict[str, int] = Field(default_factory=dict)
    retrying_queue_count: int = 0
    dead_letter_count: int = 0


class NightWatchRetrySweepResponse(BaseModel):
    scanned: int
    sent: int
    retrying: int
    dead_lettered: int
    cancelled: int


class NightWatchEscalationSweepResponse(BaseModel):
    scanned: int
    escalated: int
    waiting: int
    max_level_reached: int
    skipped_inactive_officers: int


class WhatsAppWebhookResultResponse(BaseModel):
    signature_verified: bool
    processed_count: int
    applied_count: int
    duplicate_count: int
    ignored_count: int
