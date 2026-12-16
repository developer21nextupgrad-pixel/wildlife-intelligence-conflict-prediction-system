from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import (
    AlertLifecycleStatusLiteral,
    AlertResponseStatusLiteral,
    AlertSourceTypeLiteral,
    LatitudeFloat,
    LongitudeFloat,
    NonEmptyStr,
    NotificationChannelLiteral,
    SeverityLiteral,
    SpeciesLiteral,
)


class AlertCreate(BaseModel):
    title: NonEmptyStr = Field(..., max_length=240)
    message: NonEmptyStr = Field(..., max_length=5000)
    severity: SeverityLiteral
    species: SpeciesLiteral
    affected_village: NonEmptyStr = Field(..., max_length=160)
    village_id: UUID | None = None
    district: NonEmptyStr = Field(default="Bandipur Division", max_length=120)
    forest_range: str | None = Field(default=None, max_length=120)
    latitude: LatitudeFloat
    longitude: LongitudeFloat
    alert_time: str | None = Field(default=None, max_length=120)
    triggered_at: datetime | None = None
    acknowledged: bool = False
    acknowledged_by: str | None = Field(default=None, max_length=160)
    acknowledged_at: datetime | None = None
    assigned_officer: str | None = Field(default=None, max_length=160)
    response_status: AlertResponseStatusLiteral = "Pending Dispatch"
    risk_reason: str | None = Field(default=None, max_length=2000)


class AlertUpdate(BaseModel):
    title: NonEmptyStr | None = Field(default=None, max_length=240)
    message: NonEmptyStr | None = Field(default=None, max_length=5000)
    severity: SeverityLiteral | None = None
    species: SpeciesLiteral | None = None
    affected_village: NonEmptyStr | None = Field(default=None, max_length=160)
    village_id: UUID | None = None
    district: NonEmptyStr | None = Field(default=None, max_length=120)
    forest_range: str | None = Field(default=None, max_length=120)
    latitude: LatitudeFloat | None = None
    longitude: LongitudeFloat | None = None
    alert_time: str | None = Field(default=None, max_length=120)
    triggered_at: datetime | None = None
    acknowledged: bool | None = None
    acknowledged_by: str | None = Field(default=None, max_length=160)
    acknowledged_at: datetime | None = None
    assigned_officer: str | None = Field(default=None, max_length=160)
    response_status: AlertResponseStatusLiteral | None = None
    risk_reason: str | None = Field(default=None, max_length=2000)


class AlertRecommendationItem(BaseModel):
    action_key: str
    category: str
    title: str
    description: str
    priority: Literal["Critical", "High", "Medium", "Low"]
    advisory_only: bool = True
    auto_dispatched: bool = False
    evidence_basis: str | None = None


class AlertResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    message: str
    severity: str
    species: str
    affected_village: str
    village_id: UUID | None = None
    district: str
    forest_range: str | None = None
    latitude: float
    longitude: float
    alert_time: str
    triggered_at: datetime
    acknowledged: bool
    acknowledged_by: str | None = None
    acknowledged_at: datetime | None = None
    assigned_officer: str | None = None
    assigned_officer_id: UUID | None = None
    assigned_at: datetime | None = None
    assigned_by: str | None = None
    response_status: str
    lifecycle_status: str = "New"
    source_type: str = "manual"
    sighting_id: UUID | None = None
    animal_identity_id: UUID | None = None
    animal_detection_id: UUID | None = None
    alert_rule_id: UUID | None = None
    risk_zone_id: UUID | None = None
    prediction_zone_ref: str | None = None
    risk_score: float | None = None
    is_heuristic_score: bool = True
    forecast_horizon_hours: int | None = None
    prediction_timestamp: datetime | None = None
    scoring_version: str | None = None
    supporting_evidence_json: dict[str, Any] | None = None
    recommended_actions_json: list[dict[str, Any]] | None = None
    dedup_key: str | None = None
    resolved_at: datetime | None = None
    resolved_by: str | None = None
    resolution_notes: str | None = None
    updated_by: str | None = None
    image_url: str | None = None
    risk_reason: str | None = None
    is_demo: bool
    created_at: datetime
    updated_at: datetime


class AlertAuditLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    alert_id: UUID
    action: str
    from_status: str | None = None
    to_status: str | None = None
    actor_name: str
    actor_role: str | None = None
    acted_by_user_id: UUID | None = None
    note: str | None = None
    metadata_json: dict[str, Any] | None = None
    created_at: datetime


class AlertDeliveryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    alert_id: UUID
    officer_id: UUID | None = None
    recipient_user_id: UUID | None = None
    officer_name: str
    channel: str
    provider_name: str | None = None
    routing_basis: str
    distance_km: float | None = None
    status: str
    attempt_number: int
    dedup_key: str | None = None
    error_code: str | None = None
    detail: str | None = None
    read_at: datetime | None = None
    attempted_at: datetime
    # Night Watch Part 2 additive tracking fields
    provider_message_id: str | None = None
    provider_status: str | None = None
    failure_category: str | None = None
    escalation_level: int = 0
    retry_count: int = 0
    max_retries: int = 3
    next_retry_at: datetime | None = None
    sent_at: datetime | None = None
    delivered_at: datetime | None = None
    dead_lettered_at: datetime | None = None
    template_name: str | None = None
    updated_at: datetime | None = None


class NotificationChannelStatusItem(BaseModel):
    channel: NotificationChannelLiteral
    enabled: bool
    configured: bool
    status: Literal["ready", "disabled", "configuration_required"]
    provider_name: str
    detail: str


class AlertDetailResponse(BaseModel):
    alert: AlertResponse
    allowed_transitions: list[AlertLifecycleStatusLiteral] = Field(default_factory=list)
    recommendations: list[AlertRecommendationItem] = Field(default_factory=list)
    advisory_notice: str
    audit_logs: list[AlertAuditLogResponse] = Field(default_factory=list)
    deliveries: list[AlertDeliveryResponse] = Field(default_factory=list)
    channel_status: list[NotificationChannelStatusItem] = Field(default_factory=list)


class AlertGenerateRequest(BaseModel):
    horizon_hours: int = Field(default=24)
    division: str | None = Field(default=None, max_length=120)
    species: str | None = Field(default=None, max_length=64)
    min_severity: Literal["High", "Critical"] = "High"
    data_mode: Literal["production", "demo"] = "production"
    notify_channels: list[NotificationChannelLiteral] = Field(
        default_factory=lambda: ["in_app"]
    )


class AlertGenerateResponse(BaseModel):
    horizon_hours: int
    prediction_timestamp: datetime | None = None
    scoring_version: str | None = None
    evaluated_zones_count: int = 0
    eligible_zones_count: int = 0
    generated_count: int = 0
    skipped_duplicates_count: int = 0
    prediction_available: bool = True
    advisory_notice: str
    status_message: str
    generated_alerts: list[AlertResponse] = Field(default_factory=list)
    skipped_zone_refs: list[str] = Field(default_factory=list)


class AlertAcknowledgeRequest(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class AlertAssignRequest(BaseModel):
    officer_id: UUID
    note: str | None = Field(default=None, max_length=1000)
    notify_channels: list[NotificationChannelLiteral] = Field(
        default_factory=lambda: ["in_app"]
    )


class AlertTransitionRequest(BaseModel):
    target_status: AlertLifecycleStatusLiteral
    note: str | None = Field(default=None, max_length=1500)
    response_status: AlertResponseStatusLiteral | None = None


class AlertNotifyRequest(BaseModel):
    channels: list[NotificationChannelLiteral] = Field(
        default_factory=lambda: ["in_app"], min_length=1
    )
    officer_ids: list[UUID] | None = None
    force_retry_failed: bool = False


class AlertNotifyResponse(BaseModel):
    alert_id: UUID
    dispatched_count: int
    skipped_duplicates_count: int
    failed_count: int
    unconfigured_count: int
    deliveries: list[AlertDeliveryResponse] = Field(default_factory=list)
    channel_status: list[NotificationChannelStatusItem] = Field(default_factory=list)


class AlertSummaryResponse(BaseModel):
    total: int = 0
    active_count: int = 0
    critical_count: int = 0
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    by_lifecycle_status: dict[str, int] = Field(default_factory=dict)
    by_source_type: dict[str, int] = Field(default_factory=dict)
    prediction_generated_count: int = 0
    unassigned_active_count: int = 0
    unread_in_app_notifications: int = 0
    channel_status: list[NotificationChannelStatusItem] = Field(default_factory=list)


class InAppNotificationItem(BaseModel):
    delivery_id: UUID
    alert_id: UUID
    alert_title: str
    severity: str
    lifecycle_status: str
    species: str
    affected_village: str
    district: str
    recipient_name: str
    status: str
    detail: str | None = None
    read_at: datetime | None = None
    created_at: datetime
