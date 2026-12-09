"""Add patrol recommendation audit actions and movement/conflict spatial-temporal indexes.

Revision ID: 0011_movement_and_conflict_prediction
Revises: 0010_unified_animal_identity
Create Date: 2026-04-20
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0011_movement_and_conflict_prediction"
down_revision = "0010_unified_animal_identity"
branch_labels = None
depends_on = None


def _has_table(bind, table_name: str) -> bool:
    return table_name in inspect(bind).get_table_names()


def _has_index(bind, table_name: str, index_name: str) -> bool:
    if not _has_table(bind, table_name):
        return False
    return any(idx.get("name") == index_name for idx in inspect(bind).get_indexes(table_name))


def _is_postgres(bind) -> bool:
    return bind.dialect.name == "postgresql"


def upgrade() -> None:
    bind = op.get_bind()

    if not _has_table(bind, "patrol_recommendation_actions"):
        op.create_table(
            "patrol_recommendation_actions",
            sa.Column("id", sa.String(length=36), primary_key=True, nullable=False),
            sa.Column("recommendation_key", sa.String(length=160), nullable=False),
            sa.Column("zone_id", sa.String(length=120), nullable=False),
            sa.Column("zone_name", sa.String(length=200), nullable=False),
            sa.Column("horizon_hours", sa.Integer(), nullable=False),
            sa.Column("species", sa.String(length=120), nullable=True),
            sa.Column("risk_score", sa.Float(), nullable=False, server_default="0"),
            sa.Column("risk_category", sa.String(length=24), nullable=False, server_default="Low"),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("reason", sa.String(length=500), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("acted_by", sa.String(length=160), nullable=False),
            sa.Column(
                "acted_by_user_id",
                sa.String(length=36),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "acted_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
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
                "horizon_hours IN (24, 48, 72)",
                name="ck_patrol_rec_actions_horizon",
            ),
            sa.CheckConstraint(
                "status IN ('acknowledged', 'dismissed')",
                name="ck_patrol_rec_actions_status",
            ),
            sa.CheckConstraint(
                "risk_score >= 0 AND risk_score <= 100",
                name="ck_patrol_rec_actions_risk_score",
            ),
        )

    if not _has_index(bind, "patrol_recommendation_actions", "ix_patrol_rec_actions_key_acted"):
        op.create_index(
            "ix_patrol_rec_actions_key_acted",
            "patrol_recommendation_actions",
            ["recommendation_key", "acted_at"],
        )
    if not _has_index(bind, "patrol_recommendation_actions", "ix_patrol_rec_actions_zone_horizon"):
        op.create_index(
            "ix_patrol_rec_actions_zone_horizon",
            "patrol_recommendation_actions",
            ["zone_id", "horizon_hours"],
        )
    if not _has_index(bind, "patrol_recommendation_actions", "ix_patrol_rec_actions_status"):
        op.create_index(
            "ix_patrol_rec_actions_status",
            "patrol_recommendation_actions",
            ["status"],
        )

    # Additive temporal & identity lookup indexes (backward-compatible, idempotent)
    if _has_table(bind, "animal_embeddings") and not _has_index(
        bind, "animal_embeddings", "ix_animal_embeddings_identity_observed"
    ):
        op.create_index(
            "ix_animal_embeddings_identity_observed",
            "animal_embeddings",
            ["animal_identity_id", "observed_at"],
        )

    if _has_table(bind, "reid_matches"):
        if not _has_index(bind, "reid_matches", "ix_reid_matches_matched_review"):
            op.create_index(
                "ix_reid_matches_matched_review",
                "reid_matches",
                ["matched_animal_id", "review_status"],
            )
        if not _has_index(bind, "reid_matches", "ix_reid_matches_suggested_review"):
            op.create_index(
                "ix_reid_matches_suggested_review",
                "reid_matches",
                ["suggested_animal_id", "review_status"],
            )

    if _has_table(bind, "sightings") and not _has_index(
        bind, "sightings", "ix_sightings_identity_timestamp"
    ):
        op.create_index(
            "ix_sightings_identity_timestamp",
            "sightings",
            ["animal_identity_id", "timestamp"],
        )

    if _has_table(bind, "incidents") and not _has_index(
        bind, "incidents", "ix_incidents_species_datetime"
    ):
        op.create_index(
            "ix_incidents_species_datetime",
            "incidents",
            ["species", "date_time"],
        )

    # PostgreSQL / PostGIS expression GiST index on animal_embeddings coordinates
    if _is_postgres(bind) and _has_table(bind, "animal_embeddings"):
        op.execute(
            sa.text(
                """
                CREATE INDEX IF NOT EXISTS ix_animal_embeddings_point_gist
                ON animal_embeddings
                USING GIST (ST_SetSRID(ST_MakePoint(longitude, latitude), 4326))
                WHERE latitude IS NOT NULL AND longitude IS NOT NULL
                """
            )
        )


def downgrade() -> None:
    bind = op.get_bind()

    if _is_postgres(bind):
        op.execute(sa.text("DROP INDEX IF EXISTS ix_animal_embeddings_point_gist"))

    for table_name, index_name in [
        ("incidents", "ix_incidents_species_datetime"),
        ("sightings", "ix_sightings_identity_timestamp"),
        ("reid_matches", "ix_reid_matches_suggested_review"),
        ("reid_matches", "ix_reid_matches_matched_review"),
        ("animal_embeddings", "ix_animal_embeddings_identity_observed"),
        ("patrol_recommendation_actions", "ix_patrol_rec_actions_status"),
        ("patrol_recommendation_actions", "ix_patrol_rec_actions_zone_horizon"),
        ("patrol_recommendation_actions", "ix_patrol_rec_actions_key_acted"),
    ]:
        if _has_index(bind, table_name, index_name):
            op.drop_index(index_name, table_name=table_name)

    if _has_table(bind, "patrol_recommendation_actions"):
        op.drop_table("patrol_recommendation_actions")
