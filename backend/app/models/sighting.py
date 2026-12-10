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


class Sighting(TimestampMixin, DemoFlagMixin, Base):
    __tablename__ = "sightings"
    __table_args__ = (
        CheckConstraint("latitude >= -90.0 AND latitude <= 90.0", name="ck_sightings_latitude"),
        CheckConstraint("longitude >= -180.0 AND longitude <= 180.0", name="ck_sightings_longitude"),
        CheckConstraint("herd_size >= 1", name="ck_sightings_herd_size"),
        CheckConstraint(
            "bearing_degrees >= 0 AND bearing_degrees <= 360", name="ck_sightings_bearing"
        ),
        CheckConstraint(
            "verification_status IN ('PENDING', 'VERIFIED', 'REJECTED')",
            name="ck_sightings_verification_status",
        ),
        Index("ix_sightings_district_ts", "district", "timestamp"),
        Index("ix_sightings_species", "species"),
        Index("ix_sightings_verification_status", "verification_status"),
        Index("ix_sightings_import_batch_id", "import_batch_id"),
        Index("ix_sightings_content_fingerprint", "content_fingerprint"),
        Index("ix_sightings_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    sighting_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    species: Mapped[str] = mapped_column(String(64), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    geom: Mapped[object] = mapped_column(
        PortableGeometry(geometry_type="POINT", srid=4326),
        nullable=False,
    )
    location_name: Mapped[str] = mapped_column(String(200), nullable=False)
    district: Mapped[str] = mapped_column(String(120), nullable=False, default="Bandipur Division")
    forest_range: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    herd_size: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    movement_direction: Mapped[str] = mapped_column(String(32), nullable=False, default="Stationary")
    bearing_degrees: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    behavior: Mapped[str] = mapped_column(String(64), nullable=False, default="Foraging")
    juveniles_present: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    observation_details: Mapped[str] = mapped_column(Text, nullable=False)
    observer_name: Mapped[str] = mapped_column(String(160), nullable=False)
    observer_role: Mapped[str] = mapped_column(String(120), nullable=False)
    verified_by_forest_guard: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    photo_url: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # Phase 2/3 additive intelligence links
    animal_detection_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("animal_detections.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
        index=True,
    )
    animal_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey("animal_identities.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
        index=True,
    )
    camera_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("cameras.id", ondelete="SET NULL"), nullable=True, index=True
    )
    village_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("villages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    external_ref_key: Mapped[str | None] = mapped_column(
        String(160), nullable=True, unique=True, index=True
    )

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
    observation_source: Mapped[str] = mapped_column(
        String(80), nullable=False, default="field_patrol", server_default="field_patrol"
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

