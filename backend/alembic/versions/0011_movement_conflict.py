"""Add patrol recommendation audit actions and movement/conflict spatial-temporal indexes.

Revision ID: 0011_movement_conflict
Revises: 0010_unified_animal_identity
Create Date: 2026-04-20
"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy import inspect

from app.models.base import GUID


revision: str = "0011_movement_conflict"
down_revision: Union[str, None] = "0010_unified_animal_identity"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _is_offline_mode() -> bool:
    try:
        return bool(context.is_offline_mode())
    except (NameError, AttributeError):
        return False


def _has_table(bind, table_name: str, *, offline_default: bool = False) -> bool:
    if _is_offline_mode():
        return offline_default
    return table_name in inspect(bind).get_table_names()


def _has_columns(
    bind, table_name: str, columns: Sequence[str], *, offline_default: bool = True
) -> bool:
    if _is_offline_mode():
        return offline_default
    if not _has_table(bind, table_name):
        return False
    existing = {col.get("name") for col in inspect(bind).get_columns(table_name)}
    return all(col in existing for col in columns)


def _has_index(
    bind, table_name: str, index_name: str, *, offline_default: bool = False
) -> bool:
    if _is_offline_mode():
        return offline_default
    if not _has_table(bind, table_name):
        return False
    return any(idx.get("name") == index_name for idx in inspect(bind).get_indexes(table_name))


def _has_index_on_columns(
    bind, table_name: str, columns: Sequence[str], *, offline_default: bool = False
) -> bool:
    if _is_offline_mode():
        return offline_default
    if not _has_table(bind, table_name):
        return False
    target = list(columns)
    return any(
        list(idx.get("column_names") or []) == target
        for idx in inspect(bind).get_indexes(table_name)
    )


def _is_postgres(bind) -> bool:
    return bind.dialect.name == "postgresql"


def _has_postgis(bind) -> bool:
    if not _is_postgres(bind):
        return False
    if _is_offline_mode():
        return True
    row = bind.execute(
        sa.text("SELECT 1 FROM pg_extension WHERE extname = 'postgis'")
    ).first()
    return row is not None


def upgrade() -> None:
    bind = op.get_bind()

    if not _has_table(bind, "patrol_recommendation_actions"):
        op.create_table(
            "patrol_recommendation_actions",
            sa.Column("id", GUID(), primary_key=True, nullable=False),
            sa.Column("recommendation_key", sa.String(length=160), nullable=False),
            sa.Column("zone_id", sa.String(length=120), nullable=False),
            sa.Column("zone_name", sa.String(length=200), nullable=False),
            sa.Column("horizon_hours", sa.Integer(), nullable=False),
            sa.Column("species", sa.String(length=120), nullable=True),
            sa.Column("risk_score", sa.Float(), nullable=False, server_default=sa.text("0")),
            sa.Column("risk_category", sa.String(length=24), nullable=False, server_default="Low"),
            sa.Column("status", sa.String(length=24), nullable=False),
            sa.Column("reason", sa.String(length=500), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("acted_by", sa.String(length=160), nullable=False),
            sa.Column(
                "acted_by_user_id",
                GUID(),
                sa.ForeignKey(
                    "users.id",
                    ondelete="SET NULL",
                    name="fk_patrol_rec_actions_acted_by_user_id",
                ),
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

    # Additive temporal & identity lookup indexes (backward-compatible, idempotent).
    # Skip animal_embeddings(animal_identity_id, observed_at) if already covered by
    # 0010_unified_animal_identity's ix_animal_embeddings_identity_obs.
    if (
        _has_columns(bind, "animal_embeddings", ["animal_identity_id", "observed_at"])
        and not _has_index(bind, "animal_embeddings", "ix_animal_embeddings_identity_observed")
        and not _has_index_on_columns(
            bind,
            "animal_embeddings",
            ["animal_identity_id", "observed_at"],
            offline_default=True,
        )
    ):
        op.create_index(
            "ix_animal_embeddings_identity_observed",
            "animal_embeddings",
            ["animal_identity_id", "observed_at"],
        )

    if _has_table(bind, "reid_matches", offline_default=True):
        if (
            _has_columns(bind, "reid_matches", ["matched_animal_id", "review_status"])
            and not _has_index(bind, "reid_matches", "ix_reid_matches_matched_review")
        ):
            op.create_index(
                "ix_reid_matches_matched_review",
                "reid_matches",
                ["matched_animal_id", "review_status"],
            )
        if (
            _has_columns(bind, "reid_matches", ["suggested_animal_id", "review_status"])
            and not _has_index(bind, "reid_matches", "ix_reid_matches_suggested_review")
        ):
            op.create_index(
                "ix_reid_matches_suggested_review",
                "reid_matches",
                ["suggested_animal_id", "review_status"],
            )

    if (
        _has_columns(bind, "sightings", ["animal_identity_id", "timestamp"])
        and not _has_index(bind, "sightings", "ix_sightings_identity_timestamp")
    ):
        op.create_index(
            "ix_sightings_identity_timestamp",
            "sightings",
            ["animal_identity_id", "timestamp"],
        )

    if (
        _has_columns(bind, "incidents", ["species", "date_time"])
        and not _has_index(bind, "incidents", "ix_incidents_species_datetime")
    ):
        op.create_index(
            "ix_incidents_species_datetime",
            "incidents",
            ["species", "date_time"],
        )

    # PostgreSQL / PostGIS expression GiST index on animal_embeddings coordinates
    if _has_postgis(bind) and _has_columns(
        bind, "animal_embeddings", ["latitude", "longitude"]
    ):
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
        if _has_index(
            bind,
            table_name,
            index_name,
            offline_default=(index_name != "ix_animal_embeddings_identity_observed"),
        ):
            op.drop_index(index_name, table_name=table_name)

    if _has_table(bind, "patrol_recommendation_actions", offline_default=True):
        op.drop_table("patrol_recommendation_actions")
