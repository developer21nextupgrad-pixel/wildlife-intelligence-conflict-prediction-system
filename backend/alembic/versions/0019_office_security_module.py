"""Office Security & Intrusion Detection Module — Foundation Schema.

Revision ID: 0019_office_security_module
Revises: 0018_fine_grained_taxonomy
Create Date: 2026-12-30 02:15:00

Strictly additive, reversible migration creating 8 independent Office Security tables:
1. ``office_security_cameras``
2. ``office_security_schedules``
3. ``office_security_zones``
4. ``office_security_object_configs``
5. ``office_security_events``
6. ``office_security_alerts``
7. ``office_security_evidence``
8. ``office_security_settings``

Safety guarantees:
- Does NOT drop, rename, or mutate any existing WICPS/Night Watch/Wildlife tables or data.
- Compatible with PostgreSQL/PostGIS (native UUID, JSONB), SQLite, and Alembic offline SQL mode.
- Revision ID length is 27 characters (<= VARCHAR(32) alembic_version limit).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.models.base import GUID

revision: str = "0019_office_security_module"
down_revision: Union[str, Sequence[str], None] = "0018_fine_grained_taxonomy"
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


def _json_type(is_pg: bool):
    return postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()


def _ts_columns() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    ]


def upgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)
    is_pg = _is_postgres(bind)
    json_t = _json_type(is_pg)

    # 1. office_security_cameras
    if not _has_table(inspector, "office_security_cameras", offline_default=False):
        op.create_table(
            "office_security_cameras",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("camera_code", sa.String(length=64), nullable=False),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("office_location", sa.String(length=200), nullable=False),
            sa.Column("building", sa.String(length=120), nullable=True),
            sa.Column("floor_label", sa.String(length=64), nullable=True),
            sa.Column("area_label", sa.String(length=120), nullable=True),
            sa.Column("linked_cctv_camera_id", GUID(), nullable=True),
            sa.Column("stream_url_encrypted", sa.Text(), nullable=True),
            sa.Column("stream_username_encrypted", sa.Text(), nullable=True),
            sa.Column("stream_password_encrypted", sa.Text(), nullable=True),
            sa.Column("stream_protocol", sa.String(length=16), nullable=False, server_default="rtsp"),
            sa.Column(
                "masked_stream_hint",
                sa.String(length=255),
                nullable=False,
                server_default="rtsp://[protected-camera]:554/stream",
            ),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("monitoring_desired", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("connection_status", sa.String(length=32), nullable=False, server_default="offline"),
            sa.Column("worker_status", sa.String(length=32), nullable=False, server_default="stopped"),
            sa.Column("confidence_threshold", sa.Float(), nullable=False, server_default=sa.text("0.45")),
            sa.Column("frame_interval_seconds", sa.Float(), nullable=False, server_default=sa.text("1.0")),
            sa.Column("input_width", sa.Integer(), nullable=False, server_default=sa.text("640")),
            sa.Column("detection_cooldown_seconds", sa.Integer(), nullable=False, server_default=sa.text("90")),
            sa.Column("reconnect_interval_seconds", sa.Integer(), nullable=False, server_default=sa.text("10")),
            sa.Column("last_connected_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_detection_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("latest_preview_object_key", sa.String(length=512), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_by_user_id", GUID(), nullable=True),
            *_ts_columns(),
            sa.ForeignKeyConstraint(["linked_cctv_camera_id"], ["cctv_cameras.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("camera_code", name="uq_offsec_cameras_code"),
            sa.CheckConstraint(
                "confidence_threshold >= 0.05 AND confidence_threshold <= 0.99",
                name="ck_offsec_cameras_conf",
            ),
            sa.CheckConstraint(
                "frame_interval_seconds >= 0.25 AND frame_interval_seconds <= 30.0",
                name="ck_offsec_cameras_interval",
            ),
            sa.CheckConstraint("input_width >= 240 AND input_width <= 1920", name="ck_offsec_cameras_width"),
        )
        op.create_index("ix_offsec_cameras_camera_code", "office_security_cameras", ["camera_code"], unique=True)
        op.create_index("ix_offsec_cameras_office_location", "office_security_cameras", ["office_location"])
        op.create_index(
            "ix_offsec_cameras_location_status",
            "office_security_cameras",
            ["office_location", "connection_status"],
        )
        op.create_index(
            "ix_offsec_cameras_enabled_desired",
            "office_security_cameras",
            ["enabled", "monitoring_desired"],
        )
        op.create_index("ix_offsec_cameras_linked_cctv", "office_security_cameras", ["linked_cctv_camera_id"])
        op.create_index("ix_offsec_cameras_enabled", "office_security_cameras", ["enabled"])
        op.create_index("ix_offsec_cameras_connection_status", "office_security_cameras", ["connection_status"])

    # 2. office_security_schedules
    if not _has_table(inspector, "office_security_schedules", offline_default=False):
        op.create_table(
            "office_security_schedules",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("office_location", sa.String(length=200), nullable=True),
            sa.Column("opening_time", sa.String(length=8), nullable=False, server_default="10:00"),
            sa.Column("closing_time", sa.String(length=8), nullable=False, server_default="22:00"),
            sa.Column("restricted_start_time", sa.String(length=8), nullable=False, server_default="22:00"),
            sa.Column("restricted_end_time", sa.String(length=8), nullable=False, server_default="06:00"),
            sa.Column("timezone_name", sa.String(length=64), nullable=False, server_default="Asia/Kolkata"),
            sa.Column("working_days_json", json_t, nullable=False),
            sa.Column("holidays_json", json_t, nullable=False),
            sa.Column("temporary_exceptions_json", json_t, nullable=False),
            sa.Column("manual_override_mode", sa.String(length=24), nullable=False, server_default="auto"),
            sa.Column("manual_override_until", sa.DateTime(timezone=True), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("updated_by_user_id", GUID(), nullable=True),
            *_ts_columns(),
            sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "manual_override_mode IN ('auto', 'armed', 'disarmed', 'maintenance')",
                name="ck_offsec_schedules_override_mode",
            ),
        )
        op.create_index("ix_offsec_schedules_enabled", "office_security_schedules", ["enabled"])
        op.create_index("ix_offsec_schedules_location", "office_security_schedules", ["office_location"])

    # 3. office_security_zones
    if not _has_table(inspector, "office_security_zones", offline_default=False):
        op.create_table(
            "office_security_zones",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("camera_id", GUID(), nullable=False),
            sa.Column("name", sa.String(length=160), nullable=False),
            sa.Column("zone_type", sa.String(length=32), nullable=False, server_default="restricted"),
            sa.Column("polygon_json", json_t, nullable=False),
            sa.Column("severity", sa.String(length=24), nullable=False, server_default="High"),
            sa.Column("loitering_threshold_seconds", sa.Integer(), nullable=False, server_default=sa.text("60")),
            sa.Column("detect_entry", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("detect_exit", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("restricted_hours_only", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("alert_rules_json", json_t, nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("updated_by_user_id", GUID(), nullable=True),
            *_ts_columns(),
            sa.ForeignKeyConstraint(["camera_id"], ["office_security_cameras.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint(
                "zone_type IN ('entrance', 'workstation', 'server_room', 'storage', 'exit', 'restricted', 'other')",
                name="ck_offsec_zones_type",
            ),
            sa.CheckConstraint(
                "severity IN ('Low', 'Medium', 'High', 'Critical')",
                name="ck_offsec_zones_severity",
            ),
            sa.CheckConstraint(
                "loitering_threshold_seconds >= 5 AND loitering_threshold_seconds <= 3600",
                name="ck_offsec_zones_loiter",
            ),
        )
        op.create_index("ix_offsec_zones_camera_enabled", "office_security_zones", ["camera_id", "enabled"])
        op.create_index("ix_offsec_zones_camera_id", "office_security_zones", ["camera_id"])
        op.create_index("ix_offsec_zones_enabled", "office_security_zones", ["enabled"])

    # 4. office_security_object_configs
    if not _has_table(inspector, "office_security_object_configs", offline_default=False):
        op.create_table(
            "office_security_object_configs",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("camera_id", GUID(), nullable=False),
            sa.Column("zone_id", GUID(), nullable=False),
            sa.Column("label", sa.String(length=160), nullable=False),
            sa.Column("object_type", sa.String(length=64), nullable=False, server_default="laptop"),
            sa.Column("expected_count", sa.Integer(), nullable=False, server_default=sa.text("1")),
            sa.Column(
                "detector_backend",
                sa.String(length=64),
                nullable=False,
                server_default="baseline_diff_heuristic",
            ),
            sa.Column("baseline_snapshot_key", sa.String(length=512), nullable=True),
            sa.Column("baseline_metadata_json", json_t, nullable=False),
            sa.Column("baseline_captured_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("baseline_present_threshold", sa.Float(), nullable=False, server_default=sa.text("0.72")),
            sa.Column("min_brightness", sa.Float(), nullable=False, server_default=sa.text("25.0")),
            sa.Column("min_blur_score", sa.Float(), nullable=False, server_default=sa.text("15.0")),
            sa.Column("confirmation_frames", sa.Integer(), nullable=False, server_default=sa.text("3")),
            sa.Column("confirmation_seconds", sa.Integer(), nullable=False, server_default=sa.text("15")),
            sa.Column("current_status", sa.String(length=48), nullable=False, server_default="uninitialized"),
            sa.Column("last_observed_count", sa.Integer(), nullable=True),
            sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_transition_reason", sa.Text(), nullable=True),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            *_ts_columns(),
            sa.ForeignKeyConstraint(["camera_id"], ["office_security_cameras.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["zone_id"], ["office_security_zones.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint("expected_count >= 1 AND expected_count <= 50", name="ck_offsec_obj_expected"),
            sa.CheckConstraint("confirmation_frames >= 1 AND confirmation_frames <= 60", name="ck_offsec_obj_frames"),
            sa.CheckConstraint(
                "confirmation_seconds >= 1 AND confirmation_seconds <= 600",
                name="ck_offsec_obj_seconds",
            ),
        )
        op.create_index("ix_offsec_obj_camera_enabled", "office_security_object_configs", ["camera_id", "enabled"])
        op.create_index("ix_offsec_obj_zone_id", "office_security_object_configs", ["zone_id"])

    # 5. office_security_events
    if not _has_table(inspector, "office_security_events", offline_default=False):
        op.create_table(
            "office_security_events",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("camera_id", GUID(), nullable=True),
            sa.Column("zone_id", GUID(), nullable=True),
            sa.Column("object_config_id", GUID(), nullable=True),
            sa.Column("event_type", sa.String(length=64), nullable=False),
            sa.Column("severity", sa.String(length=24), nullable=False, server_default="High"),
            sa.Column("confidence", sa.Float(), nullable=True),
            sa.Column("event_timestamp", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("track_id", sa.Integer(), nullable=True),
            sa.Column("entry_time", sa.DateTime(timezone=True), nullable=True),
            sa.Column("duration_seconds", sa.Float(), nullable=True),
            sa.Column("summary", sa.String(length=320), nullable=False),
            sa.Column("metadata_json", json_t, nullable=False),
            sa.Column("dedup_key", sa.String(length=180), nullable=False),
            sa.Column("snapshot_object_key", sa.String(length=512), nullable=True),
            sa.Column("video_clip_object_key", sa.String(length=512), nullable=True),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="open"),
            sa.Column("assigned_reviewer_user_id", GUID(), nullable=True),
            sa.Column("assigned_reviewer_name", sa.String(length=160), nullable=True),
            sa.Column("review_notes", sa.Text(), nullable=True),
            sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("updated_by_name", sa.String(length=160), nullable=True),
            *_ts_columns(),
            sa.ForeignKeyConstraint(["camera_id"], ["office_security_cameras.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["zone_id"], ["office_security_zones.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["object_config_id"], ["office_security_object_configs.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["assigned_reviewer_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("dedup_key", name="uq_offsec_events_dedup_key"),
            sa.CheckConstraint(
                "event_type IN ("
                "'unauthorized_person_detected', 'restricted_zone_entry', 'loitering_detected', "
                "'possible_laptop_removal', 'camera_disconnected', 'camera_restored', 'suspicious_activity'"
                ")",
                name="ck_offsec_events_type",
            ),
            sa.CheckConstraint(
                "severity IN ('Low', 'Medium', 'High', 'Critical')",
                name="ck_offsec_events_severity",
            ),
            sa.CheckConstraint(
                "status IN ('open', 'acknowledged', 'resolved', 'false_positive')",
                name="ck_offsec_events_status",
            ),
            sa.CheckConstraint(
                "confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)",
                name="ck_offsec_events_conf",
            ),
        )
        op.create_index("ix_offsec_events_camera_ts", "office_security_events", ["camera_id", "event_timestamp"])
        op.create_index(
            "ix_offsec_events_type_status_ts",
            "office_security_events",
            ["event_type", "status", "event_timestamp"],
        )
        op.create_index("ix_offsec_events_severity_ts", "office_security_events", ["severity", "event_timestamp"])
        op.create_index("ix_offsec_events_status", "office_security_events", ["status"])
        op.create_index("ix_offsec_events_event_timestamp", "office_security_events", ["event_timestamp"])

    # 6. office_security_alerts
    if not _has_table(inspector, "office_security_alerts", offline_default=False):
        op.create_table(
            "office_security_alerts",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("event_id", GUID(), nullable=False),
            sa.Column("channel", sa.String(length=32), nullable=False),
            sa.Column("recipient_masked", sa.String(length=160), nullable=False),
            sa.Column("delivery_status", sa.String(length=32), nullable=False, server_default="pending"),
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("max_retries", sa.Integer(), nullable=False, server_default=sa.text("3")),
            sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("provider_message_id", sa.String(length=160), nullable=True),
            sa.Column("error_code", sa.String(length=120), nullable=True),
            sa.Column("error_detail", sa.Text(), nullable=True),
            sa.Column("payload_summary_json", json_t, nullable=False),
            *_ts_columns(),
            sa.ForeignKeyConstraint(["event_id"], ["office_security_events.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.CheckConstraint("channel IN ('in_app', 'email', 'whatsapp')", name="ck_offsec_alerts_channel"),
            sa.CheckConstraint(
                "delivery_status IN ('pending', 'sent', 'delivered', 'failed', 'skipped')",
                name="ck_offsec_alerts_status",
            ),
            sa.CheckConstraint("retry_count >= 0", name="ck_offsec_alerts_retry"),
        )
        op.create_index("ix_offsec_alerts_event_id", "office_security_alerts", ["event_id"])
        op.create_index("ix_offsec_alerts_status_retry", "office_security_alerts", ["delivery_status", "next_retry_at"])

    # 7. office_security_evidence
    if not _has_table(inspector, "office_security_evidence", offline_default=False):
        op.create_table(
            "office_security_evidence",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("event_id", GUID(), nullable=True),
            sa.Column("camera_id", GUID(), nullable=True),
            sa.Column("evidence_type", sa.String(length=32), nullable=False),
            sa.Column("object_key", sa.String(length=512), nullable=False),
            sa.Column("content_type", sa.String(length=100), nullable=False),
            sa.Column("size_bytes", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("duration_seconds", sa.Float(), nullable=True),
            sa.Column("sha256_checksum", sa.String(length=64), nullable=True),
            sa.Column("retention_expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("download_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("last_downloaded_by", sa.String(length=160), nullable=True),
            sa.Column("last_downloaded_at", sa.DateTime(timezone=True), nullable=True),
            *_ts_columns(),
            sa.ForeignKeyConstraint(["event_id"], ["office_security_events.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["camera_id"], ["office_security_cameras.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("object_key", name="uq_offsec_evidence_object_key"),
            sa.CheckConstraint(
                "evidence_type IN ('snapshot', 'baseline', 'video_clip')",
                name="ck_offsec_evidence_type",
            ),
        )
        op.create_index("ix_offsec_evidence_event_type", "office_security_evidence", ["event_id", "evidence_type"])
        op.create_index("ix_offsec_evidence_retention", "office_security_evidence", ["retention_expires_at"])

    # 8. office_security_settings
    if not _has_table(inspector, "office_security_settings", offline_default=False):
        op.create_table(
            "office_security_settings",
            sa.Column("id", GUID(), nullable=False),
            sa.Column("settings_key", sa.String(length=64), nullable=False, server_default="default"),
            sa.Column("retention_days", sa.Integer(), nullable=False, server_default=sa.text("30")),
            sa.Column("enabled_channels_json", json_t, nullable=False),
            sa.Column("email_recipients_json", json_t, nullable=False),
            sa.Column("default_person_confidence", sa.Float(), nullable=False, server_default=sa.text("0.45")),
            sa.Column("default_loitering_seconds", sa.Integer(), nullable=False, server_default=sa.text("60")),
            sa.Column("default_cooldown_seconds", sa.Integer(), nullable=False, server_default=sa.text("90")),
            sa.Column(
                "object_detector_backend",
                sa.String(length=64),
                nullable=False,
                server_default="baseline_diff_heuristic",
            ),
            sa.Column("updated_by_user_id", GUID(), nullable=True),
            *_ts_columns(),
            sa.ForeignKeyConstraint(["updated_by_user_id"], ["users.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("settings_key", name="uq_offsec_settings_key"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)

    for table_name in (
        "office_security_settings",
        "office_security_evidence",
        "office_security_alerts",
        "office_security_events",
        "office_security_object_configs",
        "office_security_zones",
        "office_security_schedules",
        "office_security_cameras",
    ):
        if _has_table(inspector, table_name, offline_default=True):
            op.drop_table(table_name)
