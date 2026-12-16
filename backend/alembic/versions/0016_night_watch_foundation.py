"""Night Watch & Smart Emergency Alert System — Part 1 schema foundation.

Revision ID: 0016_night_watch_foundation
Revises: 0015_video_job_lifecycle
Create Date: 2026-12-15 21:20:00

Strictly additive, non-destructive migration creating:
1. ``night_watch_schedules`` — Per-range, per-zone, and global night monitoring windows + overrides.
2. ``night_watch_schedule_audit_logs`` — Immutable audit trail for schedule edits & overrides.
3. ``night_watch_zone_configs`` — 1:1 Night Watch configuration linked to existing ``risk_zones``.
4. ``night_watch_event_records`` — Validated/rejected/suppressed/alerted Night Watch events + retry queue.

Safety guarantees:
- Does NOT drop, rename, or mutate any existing production tables or records.
- Compatible with PostgreSQL/PostGIS (native UUID, JSONB, PostGIS Point + GIST index),
  SQLite (isolated tests), and Alembic offline SQL generation.
- Revision ID length is 27 characters (<= VARCHAR(32) alembic_version limit).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.models.base import GUID, PortableGeometry


revision: str = "0016_night_watch_foundation"
down_revision: Union[str, Sequence[str], None] = "0015_video_job_lifecycle"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _is_offline_mode() -> bool:
    try:
        return bool(context.is_offline_mode())
    except (NameError, AttributeError):
        return False


def _is_postgres(bind) -> bool:
    if _is_offline_mode():
        dialect = context.get_context().dialect
        return bool(dialect and dialect.name == "postgresql")
    return bool(bind is not None and bind.dialect.name == "postgresql")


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
    indexes = {idx["name"] for idx in inspector.get_indexes(table_name)}
    return index_name in indexes


def _json_type(is_pg: bool):
    return postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()


def upgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)
    is_pg = _is_postgres(bind)
    json_t = _json_type(is_pg)

    # 1. night_watch_schedules
    if not _has_table(inspector, "night_watch_schedules", offline_default=False):
        op.create_table(
            "night_watch_schedules",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column(
                "scope_type",
                sa.String(length=24),
                nullable=False,
                server_default="global",
            ),
            sa.Column("forest_range", sa.String(length=120), nullable=True),
            sa.Column("risk_zone_id", GUID(), nullable=True),
            sa.Column("start_time", sa.String(length=8), nullable=False, server_default="23:00"),
            sa.Column("end_time", sa.String(length=8), nullable=False, server_default="06:00"),
            sa.Column(
                "timezone_name",
                sa.String(length=64),
                nullable=False,
                server_default="Asia/Kolkata",
            ),
            sa.Column("day_type", sa.String(length=24), nullable=False, server_default="all"),
            sa.Column("days_of_week_json", json_t, nullable=True),
            sa.Column(
                "enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column("priority", sa.Integer(), nullable=False, server_default=sa.text("100")),
            sa.Column("overrides_json", json_t, nullable=False),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_by", sa.String(length=160), nullable=True),
            sa.Column("updated_by", sa.String(length=160), nullable=True),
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
                "scope_type IN ('global', 'forest_range', 'risk_zone')",
                name="ck_nw_schedules_scope_type",
            ),
            sa.CheckConstraint(
                "day_type IN ('all', 'weekday', 'weekend', 'custom')",
                name="ck_nw_schedules_day_type",
            ),
            sa.CheckConstraint(
                "priority >= 0 AND priority <= 1000",
                name="ck_nw_schedules_priority",
            ),
            sa.ForeignKeyConstraint(["risk_zone_id"], ["risk_zones.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_nw_schedules_scope_enabled",
            "night_watch_schedules",
            ["scope_type", "enabled"],
            unique=False,
        )
        op.create_index(
            "ix_nw_schedules_range_enabled",
            "night_watch_schedules",
            ["forest_range", "enabled"],
            unique=False,
        )
        op.create_index(
            "ix_nw_schedules_zone_enabled",
            "night_watch_schedules",
            ["risk_zone_id", "enabled"],
            unique=False,
        )

    # 2. night_watch_schedule_audit_logs
    if not _has_table(inspector, "night_watch_schedule_audit_logs", offline_default=False):
        op.create_table(
            "night_watch_schedule_audit_logs",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("schedule_id", GUID(), nullable=False),
            sa.Column("action", sa.String(length=48), nullable=False),
            sa.Column("actor_name", sa.String(length=160), nullable=False),
            sa.Column("actor_role", sa.String(length=48), nullable=True),
            sa.Column("acted_by_user_id", GUID(), nullable=True),
            sa.Column("before_json", json_t, nullable=True),
            sa.Column("after_json", json_t, nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.ForeignKeyConstraint(
                ["schedule_id"], ["night_watch_schedules.id"], ondelete="CASCADE"
            ),
            sa.ForeignKeyConstraint(["acted_by_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_nw_sched_audit_schedule_created",
            "night_watch_schedule_audit_logs",
            ["schedule_id", "created_at"],
            unique=False,
        )

    # 3. night_watch_zone_configs
    if not _has_table(inspector, "night_watch_zone_configs", offline_default=False):
        op.create_table(
            "night_watch_zone_configs",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("risk_zone_id", GUID(), nullable=False),
            sa.Column(
                "monitoring_enabled",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column(
                "is_restricted",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column("severity_override", sa.String(length=24), nullable=True),
            sa.Column(
                "min_confidence_threshold",
                sa.Float(),
                nullable=False,
                server_default=sa.text("0.45"),
            ),
            sa.Column(
                "cooldown_minutes",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("30"),
            ),
            sa.Column(
                "critical_bypass_cooldown",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("true"),
            ),
            sa.Column(
                "proximity_buffer_km",
                sa.Float(),
                nullable=False,
                server_default=sa.text("1.0"),
            ),
            sa.Column("assigned_officer_ids_json", json_t, nullable=False),
            sa.Column("enabled_event_categories_json", json_t, nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("updated_by", sa.String(length=160), nullable=True),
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
                "min_confidence_threshold >= 0.05 AND min_confidence_threshold <= 0.99",
                name="ck_nw_zone_cfg_confidence",
            ),
            sa.CheckConstraint(
                "cooldown_minutes >= 1 AND cooldown_minutes <= 1440",
                name="ck_nw_zone_cfg_cooldown",
            ),
            sa.CheckConstraint(
                "proximity_buffer_km >= 0.0 AND proximity_buffer_km <= 50.0",
                name="ck_nw_zone_cfg_buffer",
            ),
            sa.CheckConstraint(
                "severity_override IS NULL OR severity_override IN ('Low', 'Medium', 'High', 'Critical')",
                name="ck_nw_zone_cfg_severity",
            ),
            sa.ForeignKeyConstraint(["risk_zone_id"], ["risk_zones.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("risk_zone_id", name="uq_nw_zone_configs_risk_zone_id"),
        )
        op.create_index(
            "ix_nw_zone_cfg_enabled_restricted",
            "night_watch_zone_configs",
            ["monitoring_enabled", "is_restricted"],
            unique=False,
        )

    # 4. night_watch_event_records
    if not _has_table(inspector, "night_watch_event_records", offline_default=False):
        op.create_table(
            "night_watch_event_records",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("source_type", sa.String(length=48), nullable=False),
            sa.Column("source_id", sa.String(length=160), nullable=True),
            sa.Column("detection_id", sa.String(length=160), nullable=True),
            sa.Column("camera_id", GUID(), nullable=True),
            sa.Column("cctv_camera_id", GUID(), nullable=True),
            sa.Column("animal_identity_id", GUID(), nullable=True),
            sa.Column("risk_zone_id", GUID(), nullable=True),
            sa.Column("village_id", GUID(), nullable=True),
            sa.Column("alert_id", GUID(), nullable=True),
            sa.Column("schedule_id", GUID(), nullable=True),
            sa.Column("event_category", sa.String(length=48), nullable=False),
            sa.Column("species", sa.String(length=120), nullable=True),
            sa.Column("event_timestamp", sa.DateTime(timezone=True), nullable=True),
            sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column(
                "geom",
                PortableGeometry(geometry_type="POINT", srid=4326),
                nullable=True,
            ),
            sa.Column("forest_range", sa.String(length=120), nullable=True),
            sa.Column("district", sa.String(length=120), nullable=True),
            sa.Column("confidence_score", sa.Float(), nullable=True),
            sa.Column("evidence_ref", sa.String(length=512), nullable=True),
            sa.Column("evidence_json", json_t, nullable=True),
            sa.Column(
                "processing_status",
                sa.String(length=32),
                nullable=False,
                server_default="queued",
            ),
            sa.Column("rejection_reason", sa.Text(), nullable=True),
            sa.Column("suppression_reason", sa.Text(), nullable=True),
            sa.Column(
                "schedule_matched",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("schedule_reason", sa.String(length=255), nullable=True),
            sa.Column("event_fingerprint", sa.String(length=128), nullable=True),
            sa.Column("idempotency_key", sa.String(length=200), nullable=True),
            sa.Column("risk_score", sa.Float(), nullable=True),
            sa.Column("risk_category", sa.String(length=24), nullable=True),
            sa.Column("scoring_version", sa.String(length=64), nullable=True),
            sa.Column("risk_factors_json", json_t, nullable=True),
            sa.Column("decision_explanation", sa.Text(), nullable=True),
            sa.Column(
                "notification_ready",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
            sa.Column("notification_payload_json", json_t, nullable=True),
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("max_retries", sa.Integer(), nullable=False, server_default=sa.text("3")),
            sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("task_id", sa.String(length=128), nullable=True),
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
                "latitude IS NULL OR (latitude >= -90.0 AND latitude <= 90.0)",
                name="ck_nw_events_latitude",
            ),
            sa.CheckConstraint(
                "longitude IS NULL OR (longitude >= -180.0 AND longitude <= 180.0)",
                name="ck_nw_events_longitude",
            ),
            sa.CheckConstraint(
                "confidence_score IS NULL OR (confidence_score >= 0.0 AND confidence_score <= 1.0)",
                name="ck_nw_events_confidence",
            ),
            sa.CheckConstraint(
                "risk_score IS NULL OR (risk_score >= 0.0 AND risk_score <= 100.0)",
                name="ck_nw_events_risk_score",
            ),
            sa.CheckConstraint("retry_count >= 0", name="ck_nw_events_retry_count"),
            sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["cctv_camera_id"], ["cctv_cameras.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(
                ["animal_identity_id"], ["animal_identities.id"], ondelete="SET NULL"
            ),
            sa.ForeignKeyConstraint(["risk_zone_id"], ["risk_zones.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["village_id"], ["villages.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["alert_id"], ["alerts.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(
                ["schedule_id"], ["night_watch_schedules.id"], ondelete="SET NULL"
            ),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("idempotency_key", name="uq_nw_event_records_idempotency_key"),
        )
        op.create_index(
            "ix_nw_events_status_ts",
            "night_watch_event_records",
            ["processing_status", "event_timestamp"],
            unique=False,
        )
        op.create_index(
            "ix_nw_events_zone_cat_ts",
            "night_watch_event_records",
            ["risk_zone_id", "event_category", "event_timestamp"],
            unique=False,
        )
        op.create_index(
            "ix_nw_events_range_ts",
            "night_watch_event_records",
            ["forest_range", "event_timestamp"],
            unique=False,
        )
        op.create_index(
            "ix_nw_events_fingerprint",
            "night_watch_event_records",
            ["event_fingerprint"],
            unique=False,
        )
        op.create_index(
            "ix_nw_events_retry_queue",
            "night_watch_event_records",
            ["processing_status", "next_retry_at"],
            unique=False,
        )
        op.create_index(
            "ix_nw_events_alert_id",
            "night_watch_event_records",
            ["alert_id"],
            unique=False,
        )
        if is_pg:
            op.create_index(
                "ix_nw_events_geom",
                "night_watch_event_records",
                ["geom"],
                unique=False,
                postgresql_using="gist",
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)

    for table_name in (
        "night_watch_event_records",
        "night_watch_zone_configs",
        "night_watch_schedule_audit_logs",
        "night_watch_schedules",
    ):
        if _has_table(inspector, table_name, offline_default=True):
            op.drop_table(table_name)
