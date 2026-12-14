"""SQLAlchemy ORM models for Phase 2 Wildlife Hotspot Prediction Engine.

Persists:
1. ``hotspot_analysis_runs``: Audit-friendly, retry-safe execution records for hotspot
   generation runs (sync or background worker), configuration snapshots, data-source
   availability audits, and temporal validation results.
2. ``hotspot_zones``: Materialized geospatial grid/cluster hotspot cells with PostGIS
   POLYGON geometries (EPSG:4326, GiST indexed), strictly separating observed historical
   hotspot intensity from future-risk estimates/forecasts and explainable factor breakdowns.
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
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import GUID, DemoFlagMixin, PortableGeometry, TimestampMixin


class HotspotAnalysisRun(TimestampMixin, DemoFlagMixin, Base):
    """Tracks each execution of the Wildlife Hotspot Prediction Engine."""

    __tablename__ = "hotspot_analysis_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name="ck_hotspot_runs_status",
        ),
        CheckConstraint(
            "progress_percent >= 0 AND progress_percent <= 100",
            name="ck_hotspot_runs_progress",
        ),
        CheckConstraint(
            "data_mode IN ('production', 'demo')",
            name="ck_hotspot_runs_data_mode",
        ),
        CheckConstraint(
            "grid_type IN ('hex', 'square')",
            name="ck_hotspot_runs_grid_type",
        ),
        CheckConstraint(
            "forecast_mode IN ('time_series_forecast', 'baseline_risk_estimate', 'insufficient_data')",
            name="ck_hotspot_runs_forecast_mode",
        ),
        CheckConstraint("cell_size_km > 0", name="ck_hotspot_runs_cell_size"),
        CheckConstraint("lookback_days >= 1", name="ck_hotspot_runs_lookback_days"),
        CheckConstraint("recent_window_days >= 1", name="ck_hotspot_runs_recent_days"),
        CheckConstraint(
            "forecast_horizon_days >= 1", name="ck_hotspot_runs_forecast_horizon"
        ),
        Index("ix_hotspot_runs_status_created", "status", "created_at"),
        Index("ix_hotspot_runs_current_mode", "is_current", "data_mode"),
        Index(
            "ix_hotspot_runs_idempotency_key",
            "idempotency_key",
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="queued", server_default="queued"
    )
    progress_percent: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    current_stage: Mapped[str] = mapped_column(
        String(64), nullable=False, default="queued", server_default="queued"
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    data_mode: Mapped[str] = mapped_column(
        String(24), nullable=False, default="production", server_default="production"
    )
    grid_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="hex", server_default="hex"
    )
    cell_size_km: Mapped[float] = mapped_column(Float, nullable=False, default=3.0)
    lookback_days: Mapped[int] = mapped_column(Integer, nullable=False, default=365)
    recent_window_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    forecast_horizon_days: Mapped[int] = mapped_column(Integer, nullable=False, default=14)
    cluster_eps_km: Mapped[float] = mapped_column(Float, nullable=False, default=3.5)
    cluster_min_samples: Mapped[int] = mapped_column(Integer, nullable=False, default=2)

    district_filter: Mapped[str | None] = mapped_column(String(120), nullable=True)
    forest_range_filter: Mapped[str | None] = mapped_column(String(120), nullable=True)
    beat_filter: Mapped[str | None] = mapped_column(String(120), nullable=True)
    species_filter: Mapped[str | None] = mapped_column(String(120), nullable=True)

    analysis_start_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    analysis_end_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    reference_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    forecast_mode: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="insufficient_data",
        server_default="insufficient_data",
    )
    scoring_version: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="wicps-hotspot-engine-v2.0",
        server_default="wicps-hotspot-engine-v2.0",
    )
    weights_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    input_summary_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    validation_metrics_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True
    )

    hotspot_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    critical_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    high_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    medium_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    low_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )

    processing_duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    triggered_by: Mapped[str] = mapped_column(
        String(160), nullable=False, default="system"
    )
    triggered_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(),
        ForeignKey(
            "users.id",
            ondelete="SET NULL",
            name="fk_hotspot_runs_triggered_by_user_id",
        ),
        nullable=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class HotspotZone(TimestampMixin, DemoFlagMixin, Base):
    """Persisted spatial grid/cluster hotspot zone generated by a HotspotAnalysisRun."""

    __tablename__ = "hotspot_zones"
    __table_args__ = (
        CheckConstraint(
            "center_lat >= -90.0 AND center_lat <= 90.0",
            name="ck_hotspot_zones_lat",
        ),
        CheckConstraint(
            "center_lng >= -180.0 AND center_lng <= 180.0",
            name="ck_hotspot_zones_lng",
        ),
        CheckConstraint(
            "historical_hotspot_score >= 0.0 AND historical_hotspot_score <= 100.0",
            name="ck_hotspot_zones_hist_score",
        ),
        CheckConstraint(
            "predicted_risk_score >= 0.0 AND predicted_risk_score <= 100.0",
            name="ck_hotspot_zones_pred_score",
        ),
        CheckConstraint(
            "historical_hotspot_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="ck_hotspot_zones_hist_level",
        ),
        CheckConstraint(
            "risk_category IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
            name="ck_hotspot_zones_risk_category",
        ),
        CheckConstraint(
            "forecast_mode IN ('time_series_forecast', 'baseline_risk_estimate')",
            name="ck_hotspot_zones_forecast_mode",
        ),
        CheckConstraint("incident_count >= 0", name="ck_hotspot_zones_inc_count"),
        CheckConstraint("sighting_count >= 0", name="ck_hotspot_zones_sight_count"),
        Index("ix_hotspot_zones_run_score", "run_id", "predicted_risk_score"),
        Index("ix_hotspot_zones_run_category", "run_id", "risk_category"),
        Index("ix_hotspot_zones_run_admin", "run_id", "district", "forest_range"),
        Index("ix_hotspot_zones_run_cell", "run_id", "cell_key", unique=True),
        Index("ix_hotspot_zones_geom", "geom", postgresql_using="gist"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        GUID(),
        ForeignKey(
            "hotspot_analysis_runs.id",
            ondelete="CASCADE",
            name="fk_hotspot_zones_run_id",
        ),
        nullable=False,
        index=True,
    )
    hotspot_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    cell_key: Mapped[str] = mapped_column(String(80), nullable=False)
    grid_type: Mapped[str] = mapped_column(String(16), nullable=False, default="hex")
    cell_size_km: Mapped[float] = mapped_column(Float, nullable=False, default=3.0)
    cluster_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    district: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    forest_range: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    beat: Mapped[str | None] = mapped_column(String(160), nullable=True, index=True)
    dominant_species: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    species_breakdown_json: Mapped[dict[str, int]] = mapped_column(
        JSON, nullable=False, default=dict
    )

    center_lat: Mapped[float] = mapped_column(Float, nullable=False)
    center_lng: Mapped[float] = mapped_column(Float, nullable=False)
    polygon_coordinates: Mapped[list[list[float]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    geom: Mapped[object] = mapped_column(
        PortableGeometry(geometry_type="POLYGON", srid=4326),
        nullable=False,
    )
    area_sq_km: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    incident_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recent_incident_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    severe_incident_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    sighting_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    recent_sighting_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    spatial_density_per_sq_km: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )

    # Explicit separation: observed historical hotspot intensity vs. future-risk estimate/forecast
    historical_hotspot_score: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    historical_hotspot_level: Mapped[str] = mapped_column(
        String(16), nullable=False, default="LOW"
    )
    predicted_risk_score: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )
    risk_category: Mapped[str] = mapped_column(
        String(16), nullable=False, default="LOW"
    )
    forecast_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, default="baseline_risk_estimate"
    )
    forecast_expected_incidents: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )
    temporal_recurrence_ratio: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0
    )

    nearest_village_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    nearest_village_distance_km: Mapped[float | None] = mapped_column(
        Float, nullable=True
    )

    analysis_start_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    analysis_end_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    last_event_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    contributing_factors_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    main_contributing_factors_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
