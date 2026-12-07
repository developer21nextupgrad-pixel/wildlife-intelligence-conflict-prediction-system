"""Add video_detection_jobs and video_detection_events tables for Phase 1 uploaded video detection

Revision ID: 0008_video_animal_detections
Revises: 0007_auth_reset_and_det_archive
Create Date: 2026-12-06 23:20:00

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0008_video_animal_detections"
down_revision: Union[str, Sequence[str], None] = "0007_auth_reset_and_det_archive"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    uuid_type = postgresql.UUID(as_uuid=True) if is_pg else sa.CHAR(36)
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()
    json_arr_default = sa.text("'[]'::jsonb") if is_pg else "[]"
    json_obj_default = sa.text("'{}'::jsonb") if is_pg else "{}"

    op.create_table(
        "video_detection_jobs",
        sa.Column("id", uuid_type, nullable=False),
        sa.Column("source_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=64), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source_video_object_key", sa.String(length=512), nullable=False),
        sa.Column("processed_video_object_key", sa.String(length=512), nullable=True),
        sa.Column("processed_content_type", sa.String(length=64), nullable=True),
        sa.Column("processed_file_size_bytes", sa.Integer(), nullable=True),
        sa.Column("thumbnail_object_key", sa.String(length=512), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("source_fps", sa.Float(), nullable=False, server_default="0"),
        sa.Column("width", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("height", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_frames", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sample_fps", sa.Float(), nullable=False, server_default="2"),
        sa.Column("sampled_frames_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("frames_processed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("progress_percent", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("current_stage", sa.String(length=64), nullable=False, server_default="queued"),
        sa.Column("error_message", sa.String(length=512), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processing_duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_detection_events", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unique_tracks_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unique_animals_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("primary_species", sa.String(length=160), nullable=True),
        sa.Column("primary_confidence", sa.Float(), nullable=True),
        sa.Column("species_summary", json_type, nullable=False, server_default=json_arr_default),
        sa.Column("tracks_summary", json_type, nullable=False, server_default=json_arr_default),
        sa.Column(
            "detector_model",
            sa.String(length=160),
            nullable=False,
            server_default="MegaDetector v5a (md_v5a.0.1)",
        ),
        sa.Column(
            "classifier_model",
            sa.String(length=160),
            nullable=False,
            server_default="Google SpeciesNet v4.0.3a (always_crop)",
        ),
        sa.Column(
            "tracker_name",
            sa.String(length=64),
            nullable=False,
            server_default="ByteTrack (IoU + Motion)",
        ),
        sa.Column("country_code", sa.String(length=16), nullable=True),
        sa.Column("admin1_region", sa.String(length=64), nullable=True),
        sa.Column("camera_id", uuid_type, nullable=True),
        sa.Column("village_id", uuid_type, nullable=True),
        sa.Column("summary_detection_id", uuid_type, nullable=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latitude", sa.Float(), nullable=True),
        sa.Column("longitude", sa.Float(), nullable=True),
        sa.Column("location_name", sa.String(length=200), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("uploaded_by_user_id", uuid_type, nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.String(length=160), nullable=True),
        sa.Column("deletion_reason", sa.String(length=255), nullable=True),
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
        sa.CheckConstraint("file_size_bytes >= 0", name="ck_video_det_jobs_file_size"),
        sa.CheckConstraint("duration_seconds >= 0", name="ck_video_det_jobs_duration"),
        sa.CheckConstraint("source_fps >= 0", name="ck_video_det_jobs_source_fps"),
        sa.CheckConstraint("width >= 0", name="ck_video_det_jobs_width"),
        sa.CheckConstraint("height >= 0", name="ck_video_det_jobs_height"),
        sa.CheckConstraint("total_frames >= 0", name="ck_video_det_jobs_total_frames"),
        sa.CheckConstraint("sample_fps > 0", name="ck_video_det_jobs_sample_fps"),
        sa.CheckConstraint("sampled_frames_count >= 0", name="ck_video_det_jobs_sampled_frames"),
        sa.CheckConstraint("frames_processed >= 0", name="ck_video_det_jobs_frames_processed"),
        sa.CheckConstraint(
            "progress_percent >= 0 AND progress_percent <= 100",
            name="ck_video_det_jobs_progress",
        ),
        sa.CheckConstraint("total_detection_events >= 0", name="ck_video_det_jobs_det_events"),
        sa.CheckConstraint("unique_tracks_count >= 0", name="ck_video_det_jobs_unique_tracks"),
        sa.CheckConstraint("unique_animals_count >= 0", name="ck_video_det_jobs_unique_animals"),
        sa.CheckConstraint("processing_duration_ms >= 0", name="ck_video_det_jobs_proc_ms"),
        sa.ForeignKeyConstraint(["camera_id"], ["cameras.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["village_id"], ["villages.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["summary_detection_id"], ["animal_detections.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["uploaded_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_video_det_jobs_status_created",
        "video_detection_jobs",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_video_det_jobs_deleted_created",
        "video_detection_jobs",
        ["is_deleted", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_video_det_jobs_uploaded_by",
        "video_detection_jobs",
        ["uploaded_by_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_video_det_jobs_camera_id",
        "video_detection_jobs",
        ["camera_id"],
        unique=False,
    )
    op.create_index(
        "ix_video_det_jobs_idempotency_key",
        "video_detection_jobs",
        ["idempotency_key"],
        unique=True,
    )

    op.create_table(
        "video_detection_events",
        sa.Column("id", uuid_type, nullable=False),
        sa.Column("job_id", uuid_type, nullable=False),
        sa.Column("track_id", sa.Integer(), nullable=False),
        sa.Column("frame_index", sa.Integer(), nullable=False),
        sa.Column("timestamp_seconds", sa.Float(), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False, server_default="animal"),
        sa.Column("species_label", sa.String(length=160), nullable=False),
        sa.Column("common_name", sa.String(length=160), nullable=True),
        sa.Column("scientific_name", sa.String(length=160), nullable=True),
        sa.Column("detector_confidence", sa.Float(), nullable=False),
        sa.Column("species_confidence", sa.Float(), nullable=False),
        sa.Column("needs_review", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("bbox", json_type, nullable=False, server_default=json_obj_default),
        sa.Column(
            "is_track_first_seen", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("frame_index >= 0", name="ck_video_det_events_frame_idx"),
        sa.CheckConstraint("timestamp_seconds >= 0", name="ck_video_det_events_timestamp"),
        sa.CheckConstraint("track_id >= 1", name="ck_video_det_events_track_id"),
        sa.ForeignKeyConstraint(["job_id"], ["video_detection_jobs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_video_det_events_job_ts",
        "video_detection_events",
        ["job_id", "timestamp_seconds"],
        unique=False,
    )
    op.create_index(
        "ix_video_det_events_job_track",
        "video_detection_events",
        ["job_id", "track_id"],
        unique=False,
    )
    op.create_index(
        "ix_video_det_events_job_species",
        "video_detection_events",
        ["job_id", "species_label"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_video_det_events_job_species", table_name="video_detection_events")
    op.drop_index("ix_video_det_events_job_track", table_name="video_detection_events")
    op.drop_index("ix_video_det_events_job_ts", table_name="video_detection_events")
    op.drop_table("video_detection_events")

    op.drop_index("ix_video_det_jobs_idempotency_key", table_name="video_detection_jobs")
    op.drop_index("ix_video_det_jobs_camera_id", table_name="video_detection_jobs")
    op.drop_index("ix_video_det_jobs_uploaded_by", table_name="video_detection_jobs")
    op.drop_index("ix_video_det_jobs_deleted_created", table_name="video_detection_jobs")
    op.drop_index("ix_video_det_jobs_status_created", table_name="video_detection_jobs")
    op.drop_table("video_detection_jobs")
