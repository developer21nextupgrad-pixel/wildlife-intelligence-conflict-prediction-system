"""Phase 2: Wildlife Hotspot Prediction Engine schema.

Revision ID: 0014_hotspot_prediction_engine
Revises: 0013_data_readiness_ingest
Create Date: 2026-12-13 23:55:00

Schema changes (strictly additive, non-destructive):
1. Creates ``hotspot_analysis_runs`` for retry-safe hotspot generation job tracking,
   configuration/weight snapshots, missing-input audits, and temporal validation metrics.
2. Creates ``hotspot_zones`` for persisted spatial grid/cluster hotspot zones with
   EPSG:4326 POLYGON geometry, PostgreSQL GiST spatial index, and separate historical vs.
   future-risk scores.

NOTE: Revision ID length is 30 characters (<= VARCHAR(32) alembic_version limit).
All UUID / FK columns use ``GUID()`` and spatial columns use ``PortableGeometry`` for
full PostgreSQL/PostGIS and SQLite test compatibility.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

from app.models.base import GUID, PortableGeometry


revision: str = "0014_hotspot_prediction_engine"
down_revision: Union[str, Sequence[str], None] = "0013_data_readiness_ingest"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _is_offline_mode() -> bool:
    try:
        return bool(context.is_offline_mode())
    except (NameError, AttributeError):
        return False


def _get_inspector(bind) -> sa.Inspector | None:
    if _is_offline_mode():
        return None
    return sa.inspect(bind)


def _has_table(
    inspector: sa.Inspector | None, table_name: str, *, offline_default: bool = False
) -> bool:
    if inspector is None:
        return offline_default
    return table_name in set(inspector.get_table_names())


def _has_index(
    inspector: sa.Inspector | None,
    table_name: str,
    index_name: str,
    *,
    offline_default: bool = False,
) -> bool:
    if inspector is None:
        return offline_default
    if not _has_table(inspector, table_name):
        return False
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table_name))


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    inspector = _get_inspector(bind)

    if not _has_table(inspector, "hotspot_analysis_runs", offline_default=False):
        op.create_table(
            "hotspot_analysis_runs",
            sa.Column("id", GUID(), primary_key=True, nullable=False),
            sa.Column("idempotency_key", sa.String(length=128), nullable=True),
            sa.Column(
                "status",
                sa.String(length=24),
                nullable=False,
                server_default="queued",
            ),
            sa.Column(
                "progress_percent",
                sa.Integer(),
                nullable=False,
                server_default="0",
            ),
            sa.Column(
                "current_stage",
                sa.String(length=64),
                nullable=False,
                server_default="queued",
            ),
            sa.Column("error_message", sa.Text(), nullable=True),
            sa.Column(
                "data_mode",
                sa.String(length=24),
                nullable=False,
                server_default="production",
            ),
            sa.Column(
                "grid_type",
                sa.String(length=16),
                nullable=False,
                server_default="hex",
            ),
            sa.Column("cell_size_km", sa.Float(), nullable=False, server_default="3.0"),
            sa.Column("lookback_days", sa.Integer(), nullable=False, server_default="365"),
            sa.Column("recent_window_days", sa.Integer(), nullable=False, server_default="30"),
            sa.Column(
                "forecast_horizon_days", sa.Integer(), nullable=False, server_default="14"
            ),
            sa.Column("cluster_eps_km", sa.Float(), nullable=False, server_default="3.5"),
            sa.Column(
                "cluster_min_samples", sa.Integer(), nullable=False, server_default="2"
            ),
            sa.Column("district_filter", sa.String(length=120), nullable=True),
            sa.Column("forest_range_filter", sa.String(length=120), nullable=True),
            sa.Column("beat_filter", sa.String(length=120), nullable=True),
            sa.Column("species_filter", sa.String(length=120), nullable=True),
            sa.Column("analysis_start_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("analysis_end_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("reference_time", sa.DateTime(timezone=True), nullable=False),
            sa.Column(
                "forecast_mode",
                sa.String(length=32),
                nullable=False,
                server_default="insufficient_data",
            ),
            sa.Column(
                "scoring_version",
                sa.String(length=64),
                nullable=False,
                server_default="wicps-hotspot-engine-v2.0",
            ),
            sa.Column("weights_json", sa.JSON(), nullable=False),
            sa.Column("input_summary_json", sa.JSON(), nullable=False),
            sa.Column("validation_metrics_json", sa.JSON(), nullable=True),
            sa.Column("hotspot_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("critical_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("high_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("medium_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("low_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("processing_duration_ms", sa.Integer(), nullable=True),
            sa.Column(
                "is_current",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("triggered_by", sa.String(length=160), nullable=False),
            sa.Column(
                "triggered_by_user_id",
                GUID(),
                sa.ForeignKey(
                    "users.id",
                    ondelete="SET NULL",
                    name="fk_hotspot_runs_triggered_by_user_id",
                ),
                nullable=True,
            ),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "is_demo",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint(
                "status IN ('queued', 'running', 'completed', 'failed')",
                name="ck_hotspot_runs_status",
            ),
            sa.CheckConstraint(
                "progress_percent >= 0 AND progress_percent <= 100",
                name="ck_hotspot_runs_progress",
            ),
            sa.CheckConstraint(
                "data_mode IN ('production', 'demo')",
                name="ck_hotspot_runs_data_mode",
            ),
            sa.CheckConstraint(
                "grid_type IN ('hex', 'square')",
                name="ck_hotspot_runs_grid_type",
            ),
            sa.CheckConstraint(
                "forecast_mode IN ('time_series_forecast', 'baseline_risk_estimate', 'insufficient_data')",
                name="ck_hotspot_runs_forecast_mode",
            ),
            sa.CheckConstraint("cell_size_km > 0", name="ck_hotspot_runs_cell_size"),
            sa.CheckConstraint("lookback_days >= 1", name="ck_hotspot_runs_lookback_days"),
            sa.CheckConstraint(
                "recent_window_days >= 1", name="ck_hotspot_runs_recent_days"
            ),
            sa.CheckConstraint(
                "forecast_horizon_days >= 1", name="ck_hotspot_runs_forecast_horizon"
            ),
        )
        op.create_index(
            "ix_hotspot_runs_status_created",
            "hotspot_analysis_runs",
            ["status", "created_at"],
        )
        op.create_index(
            "ix_hotspot_runs_current_mode",
            "hotspot_analysis_runs",
            ["is_current", "data_mode"],
        )
        op.create_index(
            "ix_hotspot_runs_idempotency_key",
            "hotspot_analysis_runs",
            ["idempotency_key"],
            unique=True,
        )
        op.create_index(
            "ix_hotspot_analysis_runs_is_demo",
            "hotspot_analysis_runs",
            ["is_demo"],
        )

    if not _has_table(inspector, "hotspot_zones", offline_default=False):
        op.create_table(
            "hotspot_zones",
            sa.Column("id", GUID(), primary_key=True, nullable=False),
            sa.Column(
                "run_id",
                GUID(),
                sa.ForeignKey(
                    "hotspot_analysis_runs.id",
                    ondelete="CASCADE",
                    name="fk_hotspot_zones_run_id",
                ),
                nullable=False,
            ),
            sa.Column("hotspot_code", sa.String(length=64), nullable=False),
            sa.Column("cell_key", sa.String(length=80), nullable=False),
            sa.Column("grid_type", sa.String(length=16), nullable=False, server_default="hex"),
            sa.Column("cell_size_km", sa.Float(), nullable=False, server_default="3.0"),
            sa.Column("cluster_id", sa.Integer(), nullable=True),
            sa.Column("district", sa.String(length=120), nullable=True),
            sa.Column("forest_range", sa.String(length=120), nullable=True),
            sa.Column("beat", sa.String(length=160), nullable=True),
            sa.Column("dominant_species", sa.String(length=80), nullable=True),
            sa.Column("species_breakdown_json", sa.JSON(), nullable=False),
            sa.Column("center_lat", sa.Float(), nullable=False),
            sa.Column("center_lng", sa.Float(), nullable=False),
            sa.Column("polygon_coordinates", sa.JSON(), nullable=False),
            sa.Column(
                "geom",
                PortableGeometry(geometry_type="POLYGON", srid=4326),
                nullable=False,
            ),
            sa.Column("area_sq_km", sa.Float(), nullable=False, server_default="0.0"),
            sa.Column("incident_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "recent_incident_count", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "severe_incident_count", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column("sighting_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column(
                "recent_sighting_count", sa.Integer(), nullable=False, server_default="0"
            ),
            sa.Column(
                "spatial_density_per_sq_km",
                sa.Float(),
                nullable=False,
                server_default="0.0",
            ),
            sa.Column(
                "historical_hotspot_score",
                sa.Float(),
                nullable=False,
                server_default="0.0",
            ),
            sa.Column(
                "historical_hotspot_level",
                sa.String(length=16),
                nullable=False,
                server_default="LOW",
            ),
            sa.Column(
                "predicted_risk_score",
                sa.Float(),
                nullable=False,
                server_default="0.0",
            ),
            sa.Column(
                "risk_category",
                sa.String(length=16),
                nullable=False,
                server_default="LOW",
            ),
            sa.Column(
                "forecast_mode",
                sa.String(length=32),
                nullable=False,
                server_default="baseline_risk_estimate",
            ),
            sa.Column("forecast_expected_incidents", sa.Float(), nullable=True),
            sa.Column(
                "temporal_recurrence_ratio",
                sa.Float(),
                nullable=False,
                server_default="0.0",
            ),
            sa.Column("nearest_village_name", sa.String(length=160), nullable=True),
            sa.Column("nearest_village_distance_km", sa.Float(), nullable=True),
            sa.Column("analysis_start_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("analysis_end_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("contributing_factors_json", sa.JSON(), nullable=False),
            sa.Column("main_contributing_factors_json", sa.JSON(), nullable=False),
            sa.Column(
                "is_demo",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint(
                "center_lat >= -90.0 AND center_lat <= 90.0",
                name="ck_hotspot_zones_lat",
            ),
            sa.CheckConstraint(
                "center_lng >= -180.0 AND center_lng <= 180.0",
                name="ck_hotspot_zones_lng",
            ),
            sa.CheckConstraint(
                "historical_hotspot_score >= 0.0 AND historical_hotspot_score <= 100.0",
                name="ck_hotspot_zones_hist_score",
            ),
            sa.CheckConstraint(
                "predicted_risk_score >= 0.0 AND predicted_risk_score <= 100.0",
                name="ck_hotspot_zones_pred_score",
            ),
            sa.CheckConstraint(
                "historical_hotspot_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
                name="ck_hotspot_zones_hist_level",
            ),
            sa.CheckConstraint(
                "risk_category IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')",
                name="ck_hotspot_zones_risk_category",
            ),
            sa.CheckConstraint(
                "forecast_mode IN ('time_series_forecast', 'baseline_risk_estimate')",
                name="ck_hotspot_zones_forecast_mode",
            ),
            sa.CheckConstraint("incident_count >= 0", name="ck_hotspot_zones_inc_count"),
            sa.CheckConstraint("sighting_count >= 0", name="ck_hotspot_zones_sight_count"),
        )
        op.create_index("ix_hotspot_zones_run_id", "hotspot_zones", ["run_id"])
        op.create_index("ix_hotspot_zones_hotspot_code", "hotspot_zones", ["hotspot_code"])
        op.create_index("ix_hotspot_zones_district", "hotspot_zones", ["district"])
        op.create_index("ix_hotspot_zones_forest_range", "hotspot_zones", ["forest_range"])
        op.create_index("ix_hotspot_zones_beat", "hotspot_zones", ["beat"])
        op.create_index(
            "ix_hotspot_zones_dominant_species", "hotspot_zones", ["dominant_species"]
        )
        op.create_index("ix_hotspot_zones_is_demo", "hotspot_zones", ["is_demo"])
        op.create_index(
            "ix_hotspot_zones_run_score",
            "hotspot_zones",
            ["run_id", "predicted_risk_score"],
        )
        op.create_index(
            "ix_hotspot_zones_run_category",
            "hotspot_zones",
            ["run_id", "risk_category"],
        )
        op.create_index(
            "ix_hotspot_zones_run_admin",
            "hotspot_zones",
            ["run_id", "district", "forest_range"],
        )
        op.create_index(
            "ix_hotspot_zones_run_cell",
            "hotspot_zones",
            ["run_id", "cell_key"],
            unique=True,
        )
        if is_pg:
            op.create_index(
                "ix_hotspot_zones_geom",
                "hotspot_zones",
                ["geom"],
                postgresql_using="gist",
            )
    elif is_pg and not _has_index(inspector, "hotspot_zones", "ix_hotspot_zones_geom"):
        op.create_index(
            "ix_hotspot_zones_geom",
            "hotspot_zones",
            ["geom"],
            postgresql_using="gist",
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)
    if _has_table(inspector, "hotspot_zones", offline_default=True):
        op.drop_table("hotspot_zones")
    if _has_table(inspector, "hotspot_analysis_runs", offline_default=True):
        op.drop_table("hotspot_analysis_runs")
