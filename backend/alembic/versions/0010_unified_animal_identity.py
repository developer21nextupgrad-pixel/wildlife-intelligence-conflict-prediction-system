"""Unified Animal Identity across Image, Uploaded Video, and Live CCTV detections.

Revision ID: 0010_unified_animal_identity
Revises: 0009_live_cctv_monitoring
Create Date: 2026-04-12 00:00:00.000000
"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

from app.models.base import GUID

revision: str = "0010_unified_animal_identity"
down_revision: Union[str, None] = "0009_live_cctv_monitoring"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OFFLINE_EXISTING_TABLES: frozenset[str] = frozenset(
    {
        "animal_identities",
        "animal_embeddings",
        "reid_matches",
        "identity_review_logs",
        "video_detection_events",
        "cctv_detection_events",
    }
)


def _is_offline_mode() -> bool:
    try:
        return bool(context.is_offline_mode())
    except (NameError, AttributeError):
        return False


def _get_inspector(bind) -> sa.Inspector | None:
    if _is_offline_mode():
        return None
    return sa.inspect(bind)


def _has_column(inspector: sa.Inspector | None, table: str, column: str) -> bool:
    if inspector is None:
        return False
    return any(col["name"] == column for col in inspector.get_columns(table))


def _has_index(inspector: sa.Inspector | None, table: str, index_name: str) -> bool:
    if inspector is None:
        return False
    return any(idx["name"] == index_name for idx in inspector.get_indexes(table))


def upgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)
    existing_tables = (
        set(_OFFLINE_EXISTING_TABLES)
        if inspector is None
        else set(inspector.get_table_names())
    )

    # 1. animal_identities: add merged_into_identity_id for auditable duplicate merges
    if "animal_identities" in existing_tables:
        with op.batch_alter_table("animal_identities") as batch_op:
            if not _has_column(inspector, "animal_identities", "merged_into_identity_id"):
                batch_op.add_column(
                    sa.Column("merged_into_identity_id", GUID(), nullable=True)
                )
                batch_op.create_foreign_key(
                    "fk_animal_identities_merged_into",
                    "animal_identities",
                    ["merged_into_identity_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
        inspector = _get_inspector(bind)
        if not _has_index(inspector, "animal_identities", "ix_animal_identities_merged_into"):
            op.create_index(
                "ix_animal_identities_merged_into",
                "animal_identities",
                ["merged_into_identity_id"],
            )

    # 2. animal_embeddings: make detection_id nullable & add multi-source + dedup metadata
    if "animal_embeddings" in existing_tables:
        with op.batch_alter_table("animal_embeddings") as batch_op:
            batch_op.alter_column(
                "detection_id",
                existing_type=GUID(),
                nullable=True,
            )
            if not _has_column(inspector, "animal_embeddings", "source_type"):
                batch_op.add_column(
                    sa.Column(
                        "source_type",
                        sa.String(length=24),
                        nullable=False,
                        server_default="image",
                    )
                )
            if not _has_column(inspector, "animal_embeddings", "video_job_id"):
                batch_op.add_column(sa.Column("video_job_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_animal_embeddings_video_job",
                    "video_detection_jobs",
                    ["video_job_id"],
                    ["id"],
                    ondelete="CASCADE",
                )
            if not _has_column(inspector, "animal_embeddings", "video_event_id"):
                batch_op.add_column(sa.Column("video_event_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_animal_embeddings_video_event",
                    "video_detection_events",
                    ["video_event_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "animal_embeddings", "cctv_camera_id"):
                batch_op.add_column(sa.Column("cctv_camera_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_animal_embeddings_cctv_camera",
                    "cctv_cameras",
                    ["cctv_camera_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "animal_embeddings", "cctv_event_id"):
                batch_op.add_column(sa.Column("cctv_event_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_animal_embeddings_cctv_event",
                    "cctv_detection_events",
                    ["cctv_event_id"],
                    ["id"],
                    ondelete="CASCADE",
                )
            if not _has_column(inspector, "animal_embeddings", "track_id"):
                batch_op.add_column(sa.Column("track_id", sa.Integer(), nullable=True))
            if not _has_column(inspector, "animal_embeddings", "observed_at"):
                batch_op.add_column(
                    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True)
                )
            if not _has_column(inspector, "animal_embeddings", "location_name"):
                batch_op.add_column(
                    sa.Column("location_name", sa.String(length=200), nullable=True)
                )
            if not _has_column(inspector, "animal_embeddings", "latitude"):
                batch_op.add_column(sa.Column("latitude", sa.Float(), nullable=True))
            if not _has_column(inspector, "animal_embeddings", "longitude"):
                batch_op.add_column(sa.Column("longitude", sa.Float(), nullable=True))
            if not _has_column(inspector, "animal_embeddings", "source_dedup_key"):
                batch_op.add_column(
                    sa.Column("source_dedup_key", sa.String(length=160), nullable=True)
                )

        inspector = _get_inspector(bind)
        if not _has_index(inspector, "animal_embeddings", "ix_animal_embeddings_source_dedup_key"):
            op.create_index(
                "ix_animal_embeddings_source_dedup_key",
                "animal_embeddings",
                ["source_dedup_key"],
                unique=True,
            )
        if not _has_index(inspector, "animal_embeddings", "ix_animal_embeddings_source_obs"):
            op.create_index(
                "ix_animal_embeddings_source_obs",
                "animal_embeddings",
                ["source_type", "observed_at"],
            )
        if not _has_index(inspector, "animal_embeddings", "ix_animal_embeddings_video_job"):
            op.create_index(
                "ix_animal_embeddings_video_job",
                "animal_embeddings",
                ["video_job_id"],
            )
        if not _has_index(inspector, "animal_embeddings", "ix_animal_embeddings_cctv_event"):
            op.create_index(
                "ix_animal_embeddings_cctv_event",
                "animal_embeddings",
                ["cctv_event_id"],
            )
        if not _has_index(inspector, "animal_embeddings", "ix_animal_embeddings_identity_obs"):
            op.create_index(
                "ix_animal_embeddings_identity_obs",
                "animal_embeddings",
                ["animal_identity_id", "observed_at"],
            )

    # 3. reid_matches: make detection_id nullable & add multi-source + dedup metadata
    if "reid_matches" in existing_tables:
        with op.batch_alter_table("reid_matches") as batch_op:
            batch_op.alter_column(
                "detection_id",
                existing_type=GUID(),
                nullable=True,
            )
            if not _has_column(inspector, "reid_matches", "source_type"):
                batch_op.add_column(
                    sa.Column(
                        "source_type",
                        sa.String(length=24),
                        nullable=False,
                        server_default="image",
                    )
                )
            if not _has_column(inspector, "reid_matches", "video_job_id"):
                batch_op.add_column(sa.Column("video_job_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_reid_matches_video_job",
                    "video_detection_jobs",
                    ["video_job_id"],
                    ["id"],
                    ondelete="CASCADE",
                )
            if not _has_column(inspector, "reid_matches", "video_event_id"):
                batch_op.add_column(sa.Column("video_event_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_reid_matches_video_event",
                    "video_detection_events",
                    ["video_event_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "reid_matches", "cctv_camera_id"):
                batch_op.add_column(sa.Column("cctv_camera_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_reid_matches_cctv_camera",
                    "cctv_cameras",
                    ["cctv_camera_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "reid_matches", "cctv_event_id"):
                batch_op.add_column(sa.Column("cctv_event_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_reid_matches_cctv_event",
                    "cctv_detection_events",
                    ["cctv_event_id"],
                    ["id"],
                    ondelete="CASCADE",
                )
            if not _has_column(inspector, "reid_matches", "track_id"):
                batch_op.add_column(sa.Column("track_id", sa.Integer(), nullable=True))
            if not _has_column(inspector, "reid_matches", "observed_at"):
                batch_op.add_column(
                    sa.Column("observed_at", sa.DateTime(timezone=True), nullable=True)
                )
            if not _has_column(inspector, "reid_matches", "location_name"):
                batch_op.add_column(
                    sa.Column("location_name", sa.String(length=200), nullable=True)
                )
            if not _has_column(inspector, "reid_matches", "source_dedup_key"):
                batch_op.add_column(
                    sa.Column("source_dedup_key", sa.String(length=160), nullable=True)
                )

        inspector = _get_inspector(bind)
        if not _has_index(inspector, "reid_matches", "ix_reid_matches_source_dedup_key"):
            op.create_index(
                "ix_reid_matches_source_dedup_key",
                "reid_matches",
                ["source_dedup_key"],
                unique=True,
            )
        if not _has_index(inspector, "reid_matches", "ix_reid_matches_source_type"):
            op.create_index(
                "ix_reid_matches_source_type",
                "reid_matches",
                ["source_type"],
            )
        if not _has_index(inspector, "reid_matches", "ix_reid_matches_video_job"):
            op.create_index(
                "ix_reid_matches_video_job",
                "reid_matches",
                ["video_job_id"],
            )
        if not _has_index(inspector, "reid_matches", "ix_reid_matches_cctv_event"):
            op.create_index(
                "ix_reid_matches_cctv_event",
                "reid_matches",
                ["cctv_event_id"],
            )

    # 4. identity_review_logs: allow match_id=NULL for direct identity merge audit entries
    if "identity_review_logs" in existing_tables:
        with op.batch_alter_table("identity_review_logs") as batch_op:
            batch_op.alter_column(
                "match_id",
                existing_type=GUID(),
                nullable=True,
            )

    # 5. video_detection_events: link each timestamped video event to permanent Animal Identity
    if "video_detection_events" in existing_tables:
        with op.batch_alter_table("video_detection_events") as batch_op:
            if not _has_column(inspector, "video_detection_events", "animal_identity_id"):
                batch_op.add_column(sa.Column("animal_identity_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_video_det_events_identity",
                    "animal_identities",
                    ["animal_identity_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "video_detection_events", "animal_code"):
                batch_op.add_column(
                    sa.Column("animal_code", sa.String(length=32), nullable=True)
                )
            if not _has_column(inspector, "video_detection_events", "reid_match_id"):
                batch_op.add_column(sa.Column("reid_match_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_video_det_events_reid_match",
                    "reid_matches",
                    ["reid_match_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "video_detection_events", "embedding_id"):
                batch_op.add_column(sa.Column("embedding_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_video_det_events_embedding",
                    "animal_embeddings",
                    ["embedding_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "video_detection_events", "reid_decision"):
                batch_op.add_column(
                    sa.Column("reid_decision", sa.String(length=32), nullable=True)
                )
            if not _has_column(inspector, "video_detection_events", "reid_similarity_score"):
                batch_op.add_column(
                    sa.Column("reid_similarity_score", sa.Float(), nullable=True)
                )

        inspector = _get_inspector(bind)
        if not _has_index(inspector, "video_detection_events", "ix_video_det_events_identity"):
            op.create_index(
                "ix_video_det_events_identity",
                "video_detection_events",
                ["animal_identity_id"],
            )
        if not _has_index(inspector, "video_detection_events", "ix_video_det_events_animal_code"):
            op.create_index(
                "ix_video_det_events_animal_code",
                "video_detection_events",
                ["animal_code"],
            )

    # 6. cctv_detection_events: link each live CCTV event to permanent Animal Identity
    if "cctv_detection_events" in existing_tables:
        with op.batch_alter_table("cctv_detection_events") as batch_op:
            if not _has_column(inspector, "cctv_detection_events", "animal_identity_id"):
                batch_op.add_column(sa.Column("animal_identity_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_cctv_events_identity",
                    "animal_identities",
                    ["animal_identity_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "cctv_detection_events", "animal_code"):
                batch_op.add_column(
                    sa.Column("animal_code", sa.String(length=32), nullable=True)
                )
            if not _has_column(inspector, "cctv_detection_events", "reid_match_id"):
                batch_op.add_column(sa.Column("reid_match_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_cctv_events_reid_match",
                    "reid_matches",
                    ["reid_match_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "cctv_detection_events", "embedding_id"):
                batch_op.add_column(sa.Column("embedding_id", GUID(), nullable=True))
                batch_op.create_foreign_key(
                    "fk_cctv_events_embedding",
                    "animal_embeddings",
                    ["embedding_id"],
                    ["id"],
                    ondelete="SET NULL",
                )
            if not _has_column(inspector, "cctv_detection_events", "reid_decision"):
                batch_op.add_column(
                    sa.Column("reid_decision", sa.String(length=32), nullable=True)
                )
            if not _has_column(inspector, "cctv_detection_events", "reid_similarity_score"):
                batch_op.add_column(
                    sa.Column("reid_similarity_score", sa.Float(), nullable=True)
                )

        inspector = _get_inspector(bind)
        if not _has_index(inspector, "cctv_detection_events", "ix_cctv_events_identity"):
            op.create_index(
                "ix_cctv_events_identity",
                "cctv_detection_events",
                ["animal_identity_id"],
            )
        if not _has_index(inspector, "cctv_detection_events", "ix_cctv_events_animal_code"):
            op.create_index(
                "ix_cctv_events_animal_code",
                "cctv_detection_events",
                ["animal_code"],
            )


def downgrade() -> None:
    # Reverse additive indexes and columns safely
    op.drop_index("ix_cctv_events_animal_code", table_name="cctv_detection_events")
    op.drop_index("ix_cctv_events_identity", table_name="cctv_detection_events")
    with op.batch_alter_table("cctv_detection_events") as batch_op:
        batch_op.drop_column("reid_similarity_score")
        batch_op.drop_column("reid_decision")
        batch_op.drop_column("embedding_id")
        batch_op.drop_column("reid_match_id")
        batch_op.drop_column("animal_code")
        batch_op.drop_column("animal_identity_id")

    op.drop_index("ix_video_det_events_animal_code", table_name="video_detection_events")
    op.drop_index("ix_video_det_events_identity", table_name="video_detection_events")
    with op.batch_alter_table("video_detection_events") as batch_op:
        batch_op.drop_column("reid_similarity_score")
        batch_op.drop_column("reid_decision")
        batch_op.drop_column("embedding_id")
        batch_op.drop_column("reid_match_id")
        batch_op.drop_column("animal_code")
        batch_op.drop_column("animal_identity_id")

    with op.batch_alter_table("identity_review_logs") as batch_op:
        batch_op.alter_column("match_id", existing_type=GUID(), nullable=False)

    op.drop_index("ix_reid_matches_cctv_event", table_name="reid_matches")
    op.drop_index("ix_reid_matches_video_job", table_name="reid_matches")
    op.drop_index("ix_reid_matches_source_type", table_name="reid_matches")
    op.drop_index("ix_reid_matches_source_dedup_key", table_name="reid_matches")
    with op.batch_alter_table("reid_matches") as batch_op:
        batch_op.drop_column("source_dedup_key")
        batch_op.drop_column("location_name")
        batch_op.drop_column("observed_at")
        batch_op.drop_column("track_id")
        batch_op.drop_column("cctv_event_id")
        batch_op.drop_column("cctv_camera_id")
        batch_op.drop_column("video_event_id")
        batch_op.drop_column("video_job_id")
        batch_op.drop_column("source_type")
        batch_op.alter_column("detection_id", existing_type=GUID(), nullable=False)

    op.drop_index("ix_animal_embeddings_identity_obs", table_name="animal_embeddings")
    op.drop_index("ix_animal_embeddings_cctv_event", table_name="animal_embeddings")
    op.drop_index("ix_animal_embeddings_video_job", table_name="animal_embeddings")
    op.drop_index("ix_animal_embeddings_source_obs", table_name="animal_embeddings")
    op.drop_index("ix_animal_embeddings_source_dedup_key", table_name="animal_embeddings")
    with op.batch_alter_table("animal_embeddings") as batch_op:
        batch_op.drop_column("source_dedup_key")
        batch_op.drop_column("longitude")
        batch_op.drop_column("latitude")
        batch_op.drop_column("location_name")
        batch_op.drop_column("observed_at")
        batch_op.drop_column("track_id")
        batch_op.drop_column("cctv_event_id")
        batch_op.drop_column("cctv_camera_id")
        batch_op.drop_column("video_event_id")
        batch_op.drop_column("video_job_id")
        batch_op.drop_column("source_type")
        batch_op.alter_column("detection_id", existing_type=GUID(), nullable=False)

    op.drop_index("ix_animal_identities_merged_into", table_name="animal_identities")
    with op.batch_alter_table("animal_identities") as batch_op:
        batch_op.drop_column("merged_into_identity_id")
