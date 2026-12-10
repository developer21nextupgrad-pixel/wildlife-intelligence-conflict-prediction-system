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
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import GUID, DemoFlagMixin, PortableGeometry, TimestampMixin, utc_now


class Alert(TimestampMixin, DemoFlagMixin, Base):
    __tablename__ = "alerts"
    __table_args__ = (
        CheckConstraint("latitude >= -90.0 AND latitude <= 90.0", name="ck_alerts_latitude"),
        CheckConstraint("longitude >= -180.0 AND longitude <= 180.0", name="ck_alerts_longitude"),
        CheckConstraint(
            "risk_score IS NULL OR (risk_score >= 0.0 AND risk_score <= 100.0)",
            name="ck_alerts_risk_score_range",
        ),
        CheckConstraint(
            "forecast_horizon_hours IS NULL OR forecast_horizon_hours IN (24, 48, 72)",
            name="ck_alerts_forecast_horizon",
        ),
        Index("ix_alerts_district_ack", "district", "acknowledged"),
        Index("ix_alerts_severity", "severity"),
        Index("ix_alerts_lifecycle_status", "lifecycle_status"),
        Index("ix_alerts_dedup_lifecycle", "dedup_key", "lifecycle_status"),
        Index("ix_alerts_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    species: Mapped[str] = mapped_column(String(64), nullable=False)
    affected_village: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    village_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("villages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    district: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    forest_range: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    geom: Mapped[object] = mapped_column(
        PortableGeometry(geometry_type="POINT", srid=4326),
        nullable=False,
    )
    alert_time: Mapped[str] = mapped_column(String(120), nullable=False)
    triggered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    acknowledged_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_officer: Mapped[str | None] = mapped_column(String(160), nullable=True)
    response_status: Mapped[str] = mapped_column(
        String(48), nullable=False, default="Pending Dispatch"
    )

    # Phase 2/3 additive intelligence links
    sighting_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("sightings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    animal_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("animal_identities.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
        index=True,
    )
    animal_detection_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("animal_detections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    alert_rule_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("alert_rules.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
        index=True,
    )
    image_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    risk_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    external_ref_key: Mapped[str | None] = mapped_column(
        String(160), nullable=True, unique=True, index=True
    )

    # Phase 3 Alert & Decision Engine lifecycle, prediction linkage & audit metadata
    lifecycle_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="New", server_default="New"
    )
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="manual", server_default="manual", index=True
    )
    risk_zone_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("risk_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    prediction_zone_ref: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    risk_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_heuristic_score: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    forecast_horizon_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    prediction_timestamp: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    scoring_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    supporting_evidence_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    recommended_actions_json: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSON, nullable=True
    )
    dedup_key: Mapped[str | None] = mapped_column(String(180), nullable=True, index=True)
    assigned_officer_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("forest_officers.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
        index=True,
    )
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assigned_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    resolution_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(160), nullable=True)


class AlertAuditLog(Base):
    __tablename__ = "alert_audit_logs"
    __table_args__ = (
        Index("ix_alert_audit_logs_alert_created", "alert_id", "created_at"),
        Index("ix_alert_audit_logs_actor", "acted_by_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    alert_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("alerts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(160), nullable=False)
    actor_role: Mapped[str | None] = mapped_column(String(48), nullable=True)
    acted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
