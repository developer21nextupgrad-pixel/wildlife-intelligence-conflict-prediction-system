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
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import GUID, PortableGeometry, TimestampMixin


class CctvCamera(TimestampMixin, Base):
    """Phase 2 Live CCTV / IP Camera configuration and operational state.

    RTSP URLs and credentials are stored strictly encrypted at rest and never returned to browsers.
    """

    __tablename__ = "cctv_cameras"
    __table_args__ = (
        CheckConstraint("latitude >= -90.0 AND latitude <= 90.0", name="ck_cctv_cameras_latitude"),
        CheckConstraint("longitude >= -180.0 AND longitude <= 180.0", name="ck_cctv_cameras_longitude"),
        CheckConstraint(
            "confidence_threshold >= 0.05 AND confidence_threshold <= 0.99",
            name="ck_cctv_cameras_conf",
        ),
        CheckConstraint(
            "frame_interval_seconds >= 0.25 AND frame_interval_seconds <= 30.0",
            name="ck_cctv_cameras_interval",
        ),
        CheckConstraint("input_width >= 240 AND input_width <= 1920", name="ck_cctv_cameras_width"),
        Index("ix_cctv_cameras_enabled_desired", "enabled", "monitoring_desired"),
        Index("ix_cctv_cameras_range_status", "forest_range", "connection_status"),
        Index("ix_cctv_cameras_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    camera_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    location_name: Mapped[str] = mapped_column(String(200), nullable=False)
    forest_range: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    district: Mapped[str] = mapped_column(String(120), nullable=False, default="Bandipur Division")
    village_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("villages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    geom: Mapped[object] = mapped_column(
        PortableGeometry(geometry_type="POINT", srid=4326),
        nullable=False,
    )

    # Encrypted stream config (never serialized to client API responses)
    stream_url_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    stream_username_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    stream_password_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    stream_protocol: Mapped[str] = mapped_column(String(16), nullable=False, default="rtsp")
    masked_stream_hint: Mapped[str] = mapped_column(String(255), nullable=False)

    # Monitoring controls & live status
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    monitoring_desired: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    connection_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="offline", index=True
    )  # offline | connecting | online | reconnecting | error
    worker_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="stopped"
    )  # stopped | starting | running | reconnecting | error

    # Configurable real-time detection parameters
    confidence_threshold: Mapped[float] = mapped_column(Float, nullable=False, default=0.45)
    frame_interval_seconds: Mapped[float] = mapped_column(Float, nullable=False, default=1.5)
    input_width: Mapped[int] = mapped_column(Integer, nullable=False, default=640)
    detection_cooldown_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=45)
    reconnect_interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=10)
    country_code: Mapped[str | None] = mapped_column(String(8), nullable=True, default="IND")

    # Operational telemetry & summary counters
    last_connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_detection_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_detected_species: Mapped[str | None] = mapped_column(String(120), nullable=True)
    total_detections_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    latest_preview_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class CctvDetectionEvent(TimestampMixin, Base):
    """Deduplicated real-time wildlife detection event captured from a live CCTV camera stream."""

    __tablename__ = "cctv_detection_events"
    __table_args__ = (
        Index("ix_cctv_events_camera_detected", "cctv_camera_id", "detected_at"),
        Index("ix_cctv_events_species_detected", "species_label", "detected_at"),
        Index("ix_cctv_events_camera_track", "cctv_camera_id", "track_id"),
        Index("ix_cctv_events_identity", "animal_identity_id"),
        Index("ix_cctv_events_animal_code", "animal_code"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    cctv_camera_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("cctv_cameras.id", ondelete="CASCADE"), nullable=False, index=True
    )
    track_id: Mapped[int] = mapped_column(Integer, nullable=False)
    category: Mapped[str] = mapped_column(String(24), nullable=False, default="animal")
    species_label: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    common_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    scientific_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    detector_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    species_confidence: Mapped[float] = mapped_column(Float, nullable=False)
    classification_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    taxonomic_rank: Mapped[str | None] = mapped_column(String(32), nullable=True)
    classification_status: Mapped[str | None] = mapped_column(String(48), nullable=True)
    taxonomy_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    taxonomic_hierarchy: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    original_prediction: Mapped[str | None] = mapped_column(String(160), nullable=True)
    uncertainty_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    needs_review: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bbox: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)

    # Geospatial snapshot from camera at detection time
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    location_name: Mapped[str] = mapped_column(String(200), nullable=False)
    forest_range: Mapped[str] = mapped_column(String(120), nullable=False)
    village_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("villages.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Annotated snapshot and independently extracted animal crop stored in ObjectStorageBackend.
    snapshot_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    crop_object_key: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # Unified Animal Identity & Re-Identification links (shared Animal Registry)
    animal_identity_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("animal_identities.id", ondelete="SET NULL"), nullable=True
    )
    animal_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reid_match_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey(
            "reid_matches.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_cctv_events_reid_match",
        ),
        nullable=True,
    )
    embedding_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey(
            "animal_embeddings.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_cctv_events_embedding",
        ),
        nullable=True,
    )
    reid_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reid_similarity_score: Mapped[float | None] = mapped_column(Float, nullable=True)

    # WICPS Integration links (Sightings & configurable AlertRules; never auto-verified Incidents)
    generated_sighting_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("sightings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    generated_alert_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    alert_triggered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    dedup_key: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
