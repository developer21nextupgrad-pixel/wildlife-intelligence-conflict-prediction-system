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
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import GUID, DemoFlagMixin, PortableGeometry, TimestampMixin


class Incident(TimestampMixin, DemoFlagMixin, Base):
    __tablename__ = "incidents"
    __table_args__ = (
        CheckConstraint("latitude >= -90.0 AND latitude <= 90.0", name="ck_incidents_latitude"),
        CheckConstraint("longitude >= -180.0 AND longitude <= 180.0", name="ck_incidents_longitude"),
        CheckConstraint("human_injuries_count >= 0", name="ck_incidents_human_injuries"),
        CheckConstraint("livestock_loss_count >= 0", name="ck_incidents_livestock_loss"),
        CheckConstraint("crop_damage_estimated_acres >= 0", name="ck_incidents_crop_damage"),
        CheckConstraint(
            "verification_status IN ('PENDING', 'VERIFIED', 'REJECTED')",
            name="ck_incidents_verification_status",
        ),
        Index("ix_incidents_district_dt", "district", "date_time"),
        Index("ix_incidents_status_severity", "status", "severity"),
        Index("ix_incidents_species", "species"),
        Index("ix_incidents_verification_status", "verification_status"),
        Index("ix_incidents_import_batch_id", "import_batch_id"),
        Index("ix_incidents_content_fingerprint", "content_fingerprint"),
        Index("ix_incidents_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    incident_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    species: Mapped[str] = mapped_column(String(64), nullable=False)
    date_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    geom: Mapped[object] = mapped_column(
        PortableGeometry(geometry_type="POINT", srid=4326),
        nullable=False,
    )
    village_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("villages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    village: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    district: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    forest_range: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    incident_type: Mapped[str] = mapped_column(String(80), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    human_injury: Mapped[str] = mapped_column(String(32), nullable=False, default="None")
    human_injuries_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    livestock_loss_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    crop_damage_estimated_acres: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    crop_type: Mapped[str | None] = mapped_column(String(160), nullable=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    image_url: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="Reported")
    reported_by: Mapped[str] = mapped_column(String(160), nullable=False)
    assigned_officer: Mapped[str | None] = mapped_column(String(160), nullable=True)
    action_taken: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Phase 4: Data Readiness, Provenance, Validation & Verification Workflow
    verification_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", server_default="PENDING"
    )
    verified_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_source: Mapped[str] = mapped_column(
        String(200), nullable=False, default="manual_entry", server_default="manual_entry"
    )
    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("data_import_batches.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    submitted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    gps_valid: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    validation_issues_json: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    raw_record_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    content_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
