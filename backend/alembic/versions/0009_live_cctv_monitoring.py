"""Add Phase 2 Real-Time Live CCTV Monitoring tables (cctv_cameras, cctv_detection_events).

Revision ID: 0009_live_cctv_monitoring
Revises: 0008_video_animal_detections
Create Date: 2026-12-06
"""

from typing import Sequence, Union

from alembic import op
import geoalchemy2
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0009_live_cctv_monitoring"
down_revision: Union[str, None] = "0008_video_animal_detections"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    uuid_type = postgresql.UUID(as_uuid=True) if is_pg else sa.CHAR(36)
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()
    json_arr_default = sa.text("'[]'::jsonb") if is_pg else "[]"
    json_obj_default = sa.text("'{}'::jsonb") if is_pg else "{}"
    point_geom_type = (
        geoalchemy2.Geometry(geometry_type="POINT", srid=4326, spatial_index=False)
        if is_pg
        else sa.Text()
    )

    if is_pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS postgis")

    op.create_table(
        "cctv_cameras",
        sa.Column("id", uuid_type, primary_key=True, nullable=False),
        sa.Column("camera_code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("location_name", sa.String(length=200), nullable=False),
        sa.Column("forest_range", sa.String(length=120), nullable=False),
        sa.Column(
            "district",
            sa.String(length=120),
            nullable=False,
            server_default="Bandipur Division",
        ),
        sa.Column(
            "village_id",
            uuid_type,
            sa.ForeignKey("villages.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("geom", point_geom_type, nullable=False),
        sa.Column("stream_url_encrypted", sa.Text(), nullable=False),
        sa.Column("stream_username_encrypted", sa.Text(), nullable=True),
        sa.Column("stream_password_encrypted", sa.Text(), nullable=True),
        sa.Column(
            "stream_protocol",
            sa.String(length=16),
            nullable=False,
            server_default="rtsp",
        ),
        sa.Column("masked_stream_hint", sa.String(length=255), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("monitoring_desired", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "connection_status",
            sa.String(length=32),
            nullable=False,
            server_default="offline",
        ),
        sa.Column(
            "worker_status",
            sa.String(length=32),
            nullable=False,
            server_default="stopped",
        ),
        sa.Column("confidence_threshold", sa.Float(), nullable=False, server_default="0.45"),
        sa.Column("frame_interval_seconds", sa.Float(), nullable=False, server_default="1.5"),
        sa.Column("input_width", sa.Integer(), nullable=False, server_default="640"),
        sa.Column("detection_cooldown_seconds", sa.Integer(), nullable=False, server_default="45"),
        sa.Column("reconnect_interval_seconds", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("country_code", sa.String(length=8), nullable=True, server_default="IND"),
        sa.Column("last_connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_detection_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_detected_species", sa.String(length=120), nullable=True),
        sa.Column("total_detections_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latest_preview_object_key", sa.String(length=512), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_by_user_id",
            uuid_type,
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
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
        sa.CheckConstraint("latitude >= -90.0 AND latitude <= 90.0", name="ck_cctv_cameras_latitude"),
        sa.CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0",
            name="ck_cctv_cameras_longitude",
        ),
        sa.CheckConstraint(
            "confidence_threshold >= 0.05 AND confidence_threshold <= 0.99",
            name="ck_cctv_cameras_conf",
        ),
        sa.CheckConstraint(
            "frame_interval_seconds >= 0.25 AND frame_interval_seconds <= 30.0",
            name="ck_cctv_cameras_interval",
        ),
        sa.CheckConstraint(
            "input_width >= 240 AND input_width <= 1920",
            name="ck_cctv_cameras_width",
        ),
    )
    op.create_index("ix_cctv_cameras_camera_code", "cctv_cameras", ["camera_code"], unique=True)
    op.create_index("ix_cctv_cameras_forest_range", "cctv_cameras", ["forest_range"])
    op.create_index("ix_cctv_cameras_village_id", "cctv_cameras", ["village_id"])
    op.create_index("ix_cctv_cameras_enabled", "cctv_cameras", ["enabled"])
    op.create_index("ix_cctv_cameras_connection_status", "cctv_cameras", ["connection_status"])
    op.create_index(
        "ix_cctv_cameras_enabled_desired",
        "cctv_cameras",
        ["enabled", "monitoring_desired"],
    )
    op.create_index(
        "ix_cctv_cameras_range_status",
        "cctv_cameras",
        ["forest_range", "connection_status"],
    )
    op.create_index("ix_cctv_cameras_created_by_user_id", "cctv_cameras", ["created_by_user_id"])
    if is_pg:
        op.create_index("ix_cctv_cameras_geom", "cctv_cameras", ["geom"], postgresql_using="gist")

    op.create_table(
        "cctv_detection_events",
        sa.Column("id", uuid_type, primary_key=True, nullable=False),
        sa.Column(
            "cctv_camera_id",
            uuid_type,
            sa.ForeignKey("cctv_cameras.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("track_id", sa.Integer(), nullable=False),
        sa.Column("category", sa.String(length=24), nullable=False, server_default="animal"),
        sa.Column("species_label", sa.String(length=160), nullable=False),
        sa.Column("common_name", sa.String(length=160), nullable=True),
        sa.Column("scientific_name", sa.String(length=160), nullable=True),
        sa.Column("detector_confidence", sa.Float(), nullable=False),
        sa.Column("species_confidence", sa.Float(), nullable=False),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("bbox", json_type, nullable=False, server_default=json_obj_default),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("location_name", sa.String(length=200), nullable=False),
        sa.Column("forest_range", sa.String(length=120), nullable=False),
        sa.Column(
            "village_id",
            uuid_type,
            sa.ForeignKey("villages.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("snapshot_object_key", sa.String(length=512), nullable=True),
        sa.Column(
            "generated_sighting_id",
            uuid_type,
            sa.ForeignKey("sightings.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("generated_alert_ids", json_type, nullable=False, server_default=json_arr_default),
        sa.Column("alert_triggered", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("dedup_key", sa.String(length=160), nullable=False),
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
    )
    op.create_index(
        "ix_cctv_detection_events_cctv_camera_id",
        "cctv_detection_events",
        ["cctv_camera_id"],
    )
    op.create_index(
        "ix_cctv_detection_events_species_label",
        "cctv_detection_events",
        ["species_label"],
    )
    op.create_index(
        "ix_cctv_detection_events_detected_at",
        "cctv_detection_events",
        ["detected_at"],
    )
    op.create_index(
        "ix_cctv_detection_events_village_id",
        "cctv_detection_events",
        ["village_id"],
    )
    op.create_index(
        "ix_cctv_detection_events_generated_sighting_id",
        "cctv_detection_events",
        ["generated_sighting_id"],
    )
    op.create_index(
        "ix_cctv_detection_events_alert_triggered",
        "cctv_detection_events",
        ["alert_triggered"],
    )
    op.create_index(
        "ix_cctv_detection_events_dedup_key",
        "cctv_detection_events",
        ["dedup_key"],
    )
    op.create_index(
        "ix_cctv_events_camera_detected",
        "cctv_detection_events",
        ["cctv_camera_id", "detected_at"],
    )
    op.create_index(
        "ix_cctv_events_species_detected",
        "cctv_detection_events",
        ["species_label", "detected_at"],
    )
    op.create_index(
        "ix_cctv_events_camera_track",
        "cctv_detection_events",
        ["cctv_camera_id", "track_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    op.drop_index("ix_cctv_events_camera_track", table_name="cctv_detection_events")
    op.drop_index("ix_cctv_events_species_detected", table_name="cctv_detection_events")
    op.drop_index("ix_cctv_events_camera_detected", table_name="cctv_detection_events")
    op.drop_index("ix_cctv_detection_events_dedup_key", table_name="cctv_detection_events")
    op.drop_index("ix_cctv_detection_events_alert_triggered", table_name="cctv_detection_events")
    op.drop_index(
        "ix_cctv_detection_events_generated_sighting_id",
        table_name="cctv_detection_events",
    )
    op.drop_index("ix_cctv_detection_events_village_id", table_name="cctv_detection_events")
    op.drop_index("ix_cctv_detection_events_detected_at", table_name="cctv_detection_events")
    op.drop_index("ix_cctv_detection_events_species_label", table_name="cctv_detection_events")
    op.drop_index("ix_cctv_detection_events_cctv_camera_id", table_name="cctv_detection_events")
    op.drop_table("cctv_detection_events")

    if is_pg:
        op.drop_index("ix_cctv_cameras_geom", table_name="cctv_cameras")
    op.drop_index("ix_cctv_cameras_created_by_user_id", table_name="cctv_cameras")
    op.drop_index("ix_cctv_cameras_range_status", table_name="cctv_cameras")
    op.drop_index("ix_cctv_cameras_enabled_desired", table_name="cctv_cameras")
    op.drop_index("ix_cctv_cameras_connection_status", table_name="cctv_cameras")
    op.drop_index("ix_cctv_cameras_enabled", table_name="cctv_cameras")
    op.drop_index("ix_cctv_cameras_village_id", table_name="cctv_cameras")
    op.drop_index("ix_cctv_cameras_forest_range", table_name="cctv_cameras")
    op.drop_index("ix_cctv_cameras_camera_code", table_name="cctv_cameras")
    op.drop_table("cctv_cameras")
