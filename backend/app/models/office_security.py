"""WICPS Office Security Module — SQLAlchemy ORM Models.

Completely independent domain tables for Office Security & Intrusion Detection.
Optionally links to existing ``cctv_cameras`` (reusing Night Watch RTSP streams
without altering Night Watch or Wildlife Detection tables) and ``users``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import GUID, TimestampMixin, utc_now
from app.models.night_watch import PortableJSONB


class OfficeSecurityCamera(TimestampMixin, Base):
    """Office camera metadata, optional reference to ``cctv_cameras``, and RTSP config."""

    __tablename__ = "office_security_cameras"
    __table_args__ = (
        CheckConstraint(
            "confidence_threshold >= 0.05 AND confidence_threshold <= 0.99",
            name="ck_offsec_cameras_conf",
        ),
        CheckConstraint(
            "frame_interval_seconds >= 0.25 AND frame_interval_seconds <= 30.0",
            name="ck_offsec_cameras_interval",
        ),
        CheckConstraint("input_width >= 240 AND input_width <= 1920", name="ck_offsec_cameras_width"),
        Index("ix_offsec_cameras_location_status", "office_location", "connection_status"),
        Index("ix_offsec_cameras_enabled_desired", "enabled", "monitoring_desired"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    camera_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    office_location: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    building: Mapped[str | None] = mapped_column(String(120), nullable=True)
    floor_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    area_label: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Optional link to an existing Night Watch / Live CCTV camera (reusing its encrypted stream config)
    linked_cctv_camera_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("cctv_cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Standalone encrypted RTSP config (never returned to browsers)
    stream_url_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    stream_username_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    stream_password_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    stream_protocol: Mapped[str] = mapped_column(String(16), nullable=False, default="rtsp", server_default="rtsp")
    masked_stream_hint: Mapped[str] = mapped_column(String(255), nullable=False, default="rtsp://[protected-camera]:554/stream")

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"), index=True)
    monitoring_desired: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    connection_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline", server_default="offline", index=True
    )  # offline | connecting | online | reconnecting | error
    worker_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="stopped", server_default="stopped"
    )

    confidence_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.45, server_default=text("0.45"))
    frame_interval_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default=text("1.0"))
    input_width: Mapped[int] = mapped_column(Integer, nullable=False, default=640, server_default=text("640"))
    detection_cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=90, server_default=text("90"))
    reconnect_interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=10, server_default=text("10"))

    last_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_detection_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latest_preview_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class OfficeSecuritySchedule(TimestampMixin, Base):
    """Office working hours, overnight restricted hours, holidays, exceptions, and overrides."""

    __tablename__ = "office_security_schedules"
    __table_args__ = (
        CheckConstraint(
            "manual_override_mode IN ('auto', 'armed', 'disarmed', 'maintenance')",
            name="ck_offsec_schedules_override_mode",
        ),
        Index("ix_offsec_schedules_enabled", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    office_location: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    opening_time: Mapped[str] = mapped_column(String(8), nullable=False, default="10:00", server_default="10:00")
    closing_time: Mapped[str] = mapped_column(String(8), nullable=False, default="22:00", server_default="22:00")
    restricted_start_time: Mapped[str] = mapped_column(String(8), nullable=False, default="22:00", server_default="22:00")
    restricted_end_time: Mapped[str] = mapped_column(String(8), nullable=False, default="06:00", server_default="06:00")
    timezone_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Kolkata", server_default="Asia/Kolkata"
    )
    working_days_json: Mapped[list[int]] = mapped_column(
        PortableJSONB(), nullable=False, default=lambda: [0, 1, 2, 3, 4, 5]
    )
    holidays_json: Mapped[list[str]] = mapped_column(PortableJSONB(), nullable=False, default=list)
    temporary_exceptions_json: Mapped[list[dict[str, Any]]] = mapped_column(
        PortableJSONB(), nullable=False, default=list
    )
    manual_override_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="auto", server_default="auto"
    )
    manual_override_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class SecurityZone(TimestampMixin, Base):
    """Camera-specific normalized polygon zone with severity and loitering rules."""

    __tablename__ = "office_security_zones"
    __table_args__ = (
        CheckConstraint(
            "zone_type IN ('entrance', 'workstation', 'server_room', 'storage', 'exit', 'restricted', 'other')",
            name="ck_offsec_zones_type",
        ),
        CheckConstraint(
            "severity IN ('Low', 'Medium', 'High', 'Critical')",
            name="ck_offsec_zones_severity",
        ),
        CheckConstraint(
            "loitering_threshold_seconds >= 5 AND loitering_threshold_seconds <= 3600",
            name="ck_offsec_zones_loiter",
        ),
        Index("ix_offsec_zones_camera_enabled", "camera_id", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    camera_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("office_security_cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    zone_type: Mapped[str] = mapped_column(String(32), nullable=False, default="restricted", server_default="restricted")
    polygon_json: Mapped[list[list[float]]] = mapped_column(PortableJSONB(), nullable=False, default=list)
    severity: Mapped[str] = mapped_column(String(24), nullable=False, default="High", server_default="High")
    loitering_threshold_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default=text("60")
    )
    detect_entry: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    detect_exit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    restricted_hours_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    alert_rules_json: Mapped[dict[str, Any]] = mapped_column(PortableJSONB(), nullable=False, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"), index=True)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class ObjectMonitoringConfiguration(TimestampMixin, Base):
    """Workstation baseline & occlusion-aware object monitoring configuration."""

    __tablename__ = "office_security_object_configs"
    __table_args__ = (
        CheckConstraint("expected_count >= 1 AND expected_count <= 50", name="ck_offsec_obj_expected"),
        CheckConstraint(
            "confirmation_frames >= 1 AND confirmation_frames <= 60",
            name="ck_offsec_obj_frames",
        ),
        CheckConstraint(
            "confirmation_seconds >= 1 AND confirmation_seconds <= 600",
            name="ck_offsec_obj_seconds",
        ),
        Index("ix_offsec_obj_camera_enabled", "camera_id", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    camera_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("office_security_cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    zone_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("office_security_zones.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    object_type: Mapped[str] = mapped_column(String(64), nullable=False, default="laptop", server_default="laptop")
    expected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    detector_backend: Mapped[str] = mapped_column(
        String(64), nullable=False, default="baseline_diff_heuristic", server_default="baseline_diff_heuristic"
    )
    baseline_snapshot_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    baseline_metadata_json: Mapped[dict[str, Any]] = mapped_column(PortableJSONB(), nullable=False, default=dict)
    baseline_captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    baseline_present_threshold: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.72, server_default=text("0.72")
    )
    min_brightness: Mapped[float] = mapped_column(Float, nullable=False, default=25.0, server_default=text("25.0"))
    min_blur_score: Mapped[float] = mapped_column(Float, nullable=False, default=15.0, server_default=text("15.0"))
    confirmation_frames: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default=text("3"))
    confirmation_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=15, server_default=text("15"))
    current_status: Mapped[str] = mapped_column(
        String(48), nullable=False, default="uninitialized", server_default="uninitialized"
    )
    last_observed_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_evaluated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_transition_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))


class SecurityEvent(TimestampMixin, Base):
    """Standardized Office Security event with review workflow and evidence references."""

    __tablename__ = "office_security_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ("
            "'unauthorized_person_detected', 'restricted_zone_entry', 'loitering_detected', "
            "'possible_laptop_removal', 'camera_disconnected', 'camera_restored', 'suspicious_activity'"
            ")",
            name="ck_offsec_events_type",
        ),
        CheckConstraint(
            "severity IN ('Low', 'Medium', 'High', 'Critical')",
            name="ck_offsec_events_severity",
        ),
        CheckConstraint(
            "status IN ('open', 'acknowledged', 'resolved', 'false_positive')",
            name="ck_offsec_events_status",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)",
            name="ck_offsec_events_conf",
        ),
        Index("ix_offsec_events_camera_ts", "camera_id", "event_timestamp"),
        Index("ix_offsec_events_type_status_ts", "event_type", "status", "event_timestamp"),
        Index("ix_offsec_events_severity_ts", "severity", "event_timestamp"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    camera_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("office_security_cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )
    zone_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("office_security_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    object_config_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("office_security_object_configs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(24), nullable=False, default="High", server_default="High")
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    event_timestamp: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    track_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entry_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    summary: Mapped[str] = mapped_column(String(320), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(PortableJSONB(), nullable=False, default=dict)
    dedup_key: Mapped[str] = mapped_column(String(180), nullable=False, unique=True, index=True)

    snapshot_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    video_clip_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)

    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="open", server_default="open", index=True
    )
    assigned_reviewer_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assigned_reviewer_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    review_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by_name: Mapped[str | None] = mapped_column(String(160), nullable=True)


class SecurityAlert(TimestampMixin, Base):
    """Notification delivery record per channel with retry tracking."""

    __tablename__ = "office_security_alerts"
    __table_args__ = (
        CheckConstraint(
            "channel IN ('in_app', 'email', 'whatsapp')",
            name="ck_offsec_alerts_channel",
        ),
        CheckConstraint(
            "delivery_status IN ('pending', 'sent', 'delivered', 'failed', 'skipped')",
            name="ck_offsec_alerts_status",
        ),
        CheckConstraint("retry_count >= 0", name="ck_offsec_alerts_retry"),
        Index("ix_offsec_alerts_status_retry", "delivery_status", "next_retry_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("office_security_events.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    recipient_masked: Mapped[str] = mapped_column(String(160), nullable=False)
    delivery_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", server_default="pending", index=True
    )
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default=text("3"))
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_summary_json: Mapped[dict[str, Any]] = mapped_column(PortableJSONB(), nullable=False, default=dict)


class SecurityEvidence(TimestampMixin, Base):
    """Evidence metadata record stored in ObjectStorageBackend (no binary blobs in DB)."""

    __tablename__ = "office_security_evidence"
    __table_args__ = (
        CheckConstraint(
            "evidence_type IN ('snapshot', 'baseline', 'video_clip')",
            name="ck_offsec_evidence_type",
        ),
        Index("ix_offsec_evidence_event_type", "event_id", "evidence_type"),
        Index("ix_offsec_evidence_retention", "retention_expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("office_security_events.id", ondelete="CASCADE"), nullable=True, index=True
    )
    camera_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("office_security_cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )
    evidence_type: Mapped[str] = mapped_column(String(32), nullable=False)
    object_key: Mapped[str] = mapped_column(String(512), nullable=False, unique=True)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    sha256_checksum: Mapped[str | None] = mapped_column(String(64), nullable=True)
    retention_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    download_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    last_downloaded_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    last_downloaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OfficeSecuritySetting(TimestampMixin, Base):
    """Module-level singleton settings for Office Security channels, retention, and defaults."""

    __tablename__ = "office_security_settings"

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    settings_key: Mapped[str] = mapped_column(
        String(64), nullable=False, unique=True, default="default", server_default="default"
    )
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30, server_default=text("30"))
    enabled_channels_json: Mapped[list[str]] = mapped_column(
        PortableJSONB(), nullable=False, default=lambda: ["in_app"]
    )
    email_recipients_json: Mapped[list[str]] = mapped_column(PortableJSONB(), nullable=False, default=list)
    default_person_confidence: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.45, server_default=text("0.45")
    )
    default_loitering_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=60, server_default=text("60")
    )
    default_cooldown_seconds: Mapped[int] = mapped_column(
        Integer, nullable=False, default=90, server_default=text("90")
    )
    object_detector_backend: Mapped[str] = mapped_column(
        String(64), nullable=False, default="baseline_diff_heuristic", server_default="baseline_diff_heuristic"
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
