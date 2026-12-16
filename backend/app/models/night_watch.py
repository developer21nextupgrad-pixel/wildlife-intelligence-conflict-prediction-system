"""WICPS Night Watch & Smart Emergency Alert System — SQLAlchemy ORM Models.

Reuses existing WICPS entities (`alerts`, `alert_audit_logs`, `alert_delivery_attempts`,
`risk_zones`, `forest_officers`, `users`, `cameras`, `cctv_cameras`, `villages`,
`animal_identities`) and adds only the missing Night Watch domain tables:
- ``night_watch_schedules``: Configurable per-range / per-zone / global night windows & overrides.
- ``night_watch_schedule_audit_logs``: Immutable audit history for schedule changes & overrides.
- ``night_watch_zone_configs``: 1:1 Night Watch policy extension over existing ``risk_zones``.
- ``night_watch_event_records``: Validated/rejected/suppressed/alerted Night Watch events + retry queue state.
"""

from __future__ import annotations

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
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.core.database import Base
from app.models.base import GUID, PortableGeometry, TimestampMixin, utc_now


class PortableJSONB(TypeDecorator):
    """Native PostgreSQL JSONB on PostgreSQL; standard JSON on SQLite/other dialects."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect is None:
            return JSONB()
        if dialect.name == "postgresql":
            return dialect.type_descriptor(JSONB())
        return dialect.type_descriptor(JSON())


class NightWatchSchedule(TimestampMixin, Base):
    """Configurable monitoring schedule for global default, forest range, or restricted RiskZone."""

    __tablename__ = "night_watch_schedules"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('global', 'forest_range', 'risk_zone')",
            name="ck_nw_schedules_scope_type",
        ),
        CheckConstraint(
            "day_type IN ('all', 'weekday', 'weekend', 'custom')",
            name="ck_nw_schedules_day_type",
        ),
        CheckConstraint("priority >= 0 AND priority <= 1000", name="ck_nw_schedules_priority"),
        Index("ix_nw_schedules_scope_enabled", "scope_type", "enabled"),
        Index("ix_nw_schedules_range_enabled", "forest_range", "enabled"),
        Index("ix_nw_schedules_zone_enabled", "risk_zone_id", "enabled"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    scope_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="global", server_default="global"
    )
    forest_range: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    risk_zone_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("risk_zones.id", ondelete="CASCADE"), nullable=True, index=True
    )
    start_time: Mapped[str] = mapped_column(
        String(8), nullable=False, default="23:00", server_default="23:00"
    )
    end_time: Mapped[str] = mapped_column(
        String(8), nullable=False, default="06:00", server_default="06:00"
    )
    timezone_name: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Kolkata", server_default="Asia/Kolkata"
    )
    day_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="all", server_default="all"
    )
    days_of_week_json: Mapped[list[int] | None] = mapped_column(PortableJSONB(), nullable=True)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    priority: Mapped[int] = mapped_column(
        Integer, nullable=False, default=100, server_default=text("100")
    )
    overrides_json: Mapped[list[dict[str, Any]]] = mapped_column(
        PortableJSONB(), nullable=False, default=list
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(160), nullable=True)


class NightWatchScheduleAuditLog(Base):
    """Immutable audit log of Night Watch schedule creation, updates, toggles, and overrides."""

    __tablename__ = "night_watch_schedule_audit_logs"
    __table_args__ = (
        Index("ix_nw_sched_audit_schedule_created", "schedule_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    schedule_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("night_watch_schedules.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    actor_name: Mapped[str] = mapped_column(String(160), nullable=False)
    actor_role: Mapped[str | None] = mapped_column(String(48), nullable=True)
    acted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    before_json: Mapped[dict[str, Any] | None] = mapped_column(PortableJSONB(), nullable=True)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(PortableJSONB(), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class NightWatchZoneConfig(TimestampMixin, Base):
    """1:1 Night Watch policy configuration attached to an existing WICPS ``risk_zones`` record."""

    __tablename__ = "night_watch_zone_configs"
    __table_args__ = (
        CheckConstraint(
            "min_confidence_threshold >= 0.05 AND min_confidence_threshold <= 0.99",
            name="ck_nw_zone_cfg_confidence",
        ),
        CheckConstraint(
            "cooldown_minutes >= 1 AND cooldown_minutes <= 1440",
            name="ck_nw_zone_cfg_cooldown",
        ),
        CheckConstraint(
            "proximity_buffer_km >= 0.0 AND proximity_buffer_km <= 50.0",
            name="ck_nw_zone_cfg_buffer",
        ),
        CheckConstraint(
            "severity_override IS NULL OR severity_override IN ('Low', 'Medium', 'High', 'Critical')",
            name="ck_nw_zone_cfg_severity",
        ),
        Index("ix_nw_zone_cfg_enabled_restricted", "monitoring_enabled", "is_restricted"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    risk_zone_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey("risk_zones.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    monitoring_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_restricted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    severity_override: Mapped[str | None] = mapped_column(String(24), nullable=True)
    min_confidence_threshold: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.45, server_default=text("0.45")
    )
    cooldown_minutes: Mapped[int] = mapped_column(
        Integer, nullable=False, default=30, server_default=text("30")
    )
    critical_bypass_cooldown: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    proximity_buffer_km: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default=text("1.0")
    )
    assigned_officer_ids_json: Mapped[list[str]] = mapped_column(
        PortableJSONB(), nullable=False, default=list
    )
    enabled_event_categories_json: Mapped[list[str] | None] = mapped_column(
        PortableJSONB(), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(160), nullable=True)


class NightWatchEventRecord(TimestampMixin, Base):
    """Persisted Night Watch event with validation outcome, explainable risk score,
    deduplication fingerprint, alert linkage, and background task retry metadata.
    """

    __tablename__ = "night_watch_event_records"
    __table_args__ = (
        CheckConstraint(
            "latitude IS NULL OR (latitude >= -90.0 AND latitude <= 90.0)",
            name="ck_nw_events_latitude",
        ),
        CheckConstraint(
            "longitude IS NULL OR (longitude >= -180.0 AND longitude <= 180.0)",
            name="ck_nw_events_longitude",
        ),
        CheckConstraint(
            "confidence_score IS NULL OR (confidence_score >= 0.0 AND confidence_score <= 1.0)",
            name="ck_nw_events_confidence",
        ),
        CheckConstraint(
            "risk_score IS NULL OR (risk_score >= 0.0 AND risk_score <= 100.0)",
            name="ck_nw_events_risk_score",
        ),
        CheckConstraint("retry_count >= 0", name="ck_nw_events_retry_count"),
        Index("ix_nw_events_status_ts", "processing_status", "event_timestamp"),
        Index("ix_nw_events_zone_cat_ts", "risk_zone_id", "event_category", "event_timestamp"),
        Index("ix_nw_events_range_ts", "forest_range", "event_timestamp"),
        Index("ix_nw_events_fingerprint", "event_fingerprint"),
        Index("ix_nw_events_retry_queue", "processing_status", "next_retry_at"),
        Index("ix_nw_events_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)

    # Event provenance & source links
    source_type: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    source_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    detection_id: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    camera_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )
    cctv_camera_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("cctv_cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )
    animal_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("animal_identities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    risk_zone_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("risk_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    village_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("villages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    alert_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("alerts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    schedule_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("night_watch_schedules.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Event attributes (never fabricated if missing — missing fields lead to explicit rejection)
    event_category: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    species: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    event_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    geom: Mapped[object | None] = mapped_column(
        PortableGeometry(geometry_type="POINT", srid=4326),
        nullable=True,
    )
    forest_range: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    district: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    confidence_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence_ref: Mapped[str | None] = mapped_column(String(512), nullable=True)
    evidence_json: Mapped[dict[str, Any] | None] = mapped_column(PortableJSONB(), nullable=True)

    # Validation, schedule, deduplication & lifecycle status
    processing_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued", server_default="queued", index=True
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    suppression_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    schedule_matched: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    schedule_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    event_fingerprint: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(
        String(200), nullable=True, unique=True, index=True
    )

    # Explainable heuristic risk evaluation (never calibrated probability)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_category: Mapped[str | None] = mapped_column(String(24), nullable=True, index=True)
    scoring_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    risk_factors_json: Mapped[list[dict[str, Any]] | None] = mapped_column(
        PortableJSONB(), nullable=True
    )
    decision_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Notification-ready payload (WhatsApp/SMS dispatch deferred to Part 2)
    notification_ready: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    notification_payload_json: Mapped[dict[str, Any] | None] = mapped_column(
        PortableJSONB(), nullable=True
    )

    # Background processing & retry state
    retry_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_retries: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
