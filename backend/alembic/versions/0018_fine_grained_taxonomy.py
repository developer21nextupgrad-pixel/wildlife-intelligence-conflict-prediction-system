"""Universal fine-grained taxonomic identification & confidence separation schema.

Revision ID: 0018_fine_grained_taxonomy
Revises: 0017_nw_notify_escalation
Create Date: 2026-12-15 23:15:00

Strictly additive, reversible migration adding taxonomic hierarchy, rank, status,
separated classification confidence, original prediction, and uncertainty reason columns
across image detections, video detection jobs/events, CCTV detection events, and
unified animal identities.

Safety guarantees:
- Does NOT drop, rename, or mutate existing tables or records.
- Compatible with PostgreSQL/PostGIS, SQLite (via batch_alter_table), and Alembic offline SQL mode.
- Revision ID length is 26 characters (<= VARCHAR(32) alembic_version limit).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0018_fine_grained_taxonomy"
down_revision: Union[str, Sequence[str], None] = "0017_nw_notify_escalation"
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


def _has_column(
    inspector: sa.Inspector | None,
    table_name: str,
    column_name: str,
    *,
    offline_default: bool = False,
) -> bool:
    if inspector is None:
        return offline_default
    cols = {c["name"] for c in inspector.get_columns(table_name)}
    return column_name in cols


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

    # 1. Extend animal_detections with primary taxonomic classification metadata
    if _has_table(inspector, "animal_detections", offline_default=True):
        with op.batch_alter_table("animal_detections") as batch_op:
            if not _has_column(inspector, "animal_detections", "primary_taxonomic_rank", offline_default=False):
                batch_op.add_column(sa.Column("primary_taxonomic_rank", sa.String(length=32), nullable=True))
            if not _has_column(inspector, "animal_detections", "primary_classification_status", offline_default=False):
                batch_op.add_column(sa.Column("primary_classification_status", sa.String(length=48), nullable=True))
            if not _has_column(inspector, "animal_detections", "primary_taxonomy_id", offline_default=False):
                batch_op.add_column(sa.Column("primary_taxonomy_id", sa.String(length=80), nullable=True))
            if not _has_column(inspector, "animal_detections", "primary_hierarchy", offline_default=False):
                batch_op.add_column(sa.Column("primary_hierarchy", json_t, nullable=True))
        if not _has_index(inspector, "animal_detections", "ix_animal_detections_primary_taxonomy_id", offline_default=False):
            op.create_index("ix_animal_detections_primary_taxonomy_id", "animal_detections", ["primary_taxonomy_id"])

    # 2. Extend video_detection_jobs with primary taxonomic metadata
    if _has_table(inspector, "video_detection_jobs", offline_default=True):
        with op.batch_alter_table("video_detection_jobs") as batch_op:
            if not _has_column(inspector, "video_detection_jobs", "primary_taxonomic_rank", offline_default=False):
                batch_op.add_column(sa.Column("primary_taxonomic_rank", sa.String(length=32), nullable=True))
            if not _has_column(inspector, "video_detection_jobs", "primary_classification_status", offline_default=False):
                batch_op.add_column(sa.Column("primary_classification_status", sa.String(length=48), nullable=True))
            if not _has_column(inspector, "video_detection_jobs", "primary_taxonomy_id", offline_default=False):
                batch_op.add_column(sa.Column("primary_taxonomy_id", sa.String(length=80), nullable=True))
            if not _has_column(inspector, "video_detection_jobs", "primary_hierarchy", offline_default=False):
                batch_op.add_column(sa.Column("primary_hierarchy", json_t, nullable=True))

    # 3. Extend video_detection_events with separated confidence & full taxonomy metadata
    if _has_table(inspector, "video_detection_events", offline_default=True):
        with op.batch_alter_table("video_detection_events") as batch_op:
            if not _has_column(inspector, "video_detection_events", "classification_confidence", offline_default=False):
                batch_op.add_column(sa.Column("classification_confidence", sa.Float(), nullable=True))
            if not _has_column(inspector, "video_detection_events", "taxonomic_rank", offline_default=False):
                batch_op.add_column(sa.Column("taxonomic_rank", sa.String(length=32), nullable=True))
            if not _has_column(inspector, "video_detection_events", "classification_status", offline_default=False):
                batch_op.add_column(sa.Column("classification_status", sa.String(length=48), nullable=True))
            if not _has_column(inspector, "video_detection_events", "taxonomy_id", offline_default=False):
                batch_op.add_column(sa.Column("taxonomy_id", sa.String(length=80), nullable=True))
            if not _has_column(inspector, "video_detection_events", "taxonomic_hierarchy", offline_default=False):
                batch_op.add_column(sa.Column("taxonomic_hierarchy", json_t, nullable=True))
            if not _has_column(inspector, "video_detection_events", "original_prediction", offline_default=False):
                batch_op.add_column(sa.Column("original_prediction", sa.String(length=160), nullable=True))
            if not _has_column(inspector, "video_detection_events", "uncertainty_reason", offline_default=False):
                batch_op.add_column(sa.Column("uncertainty_reason", sa.String(length=120), nullable=True))

    # 4. Extend cctv_detection_events with separated confidence & full taxonomy metadata
    if _has_table(inspector, "cctv_detection_events", offline_default=True):
        with op.batch_alter_table("cctv_detection_events") as batch_op:
            if not _has_column(inspector, "cctv_detection_events", "classification_confidence", offline_default=False):
                batch_op.add_column(sa.Column("classification_confidence", sa.Float(), nullable=True))
            if not _has_column(inspector, "cctv_detection_events", "taxonomic_rank", offline_default=False):
                batch_op.add_column(sa.Column("taxonomic_rank", sa.String(length=32), nullable=True))
            if not _has_column(inspector, "cctv_detection_events", "classification_status", offline_default=False):
                batch_op.add_column(sa.Column("classification_status", sa.String(length=48), nullable=True))
            if not _has_column(inspector, "cctv_detection_events", "taxonomy_id", offline_default=False):
                batch_op.add_column(sa.Column("taxonomy_id", sa.String(length=80), nullable=True))
            if not _has_column(inspector, "cctv_detection_events", "taxonomic_hierarchy", offline_default=False):
                batch_op.add_column(sa.Column("taxonomic_hierarchy", json_t, nullable=True))
            if not _has_column(inspector, "cctv_detection_events", "original_prediction", offline_default=False):
                batch_op.add_column(sa.Column("original_prediction", sa.String(length=160), nullable=True))
            if not _has_column(inspector, "cctv_detection_events", "uncertainty_reason", offline_default=False):
                batch_op.add_column(sa.Column("uncertainty_reason", sa.String(length=120), nullable=True))

    # 5. Extend animal_identities with universal taxonomy metadata
    if _has_table(inspector, "animal_identities", offline_default=True):
        with op.batch_alter_table("animal_identities") as batch_op:
            if not _has_column(inspector, "animal_identities", "taxonomic_rank", offline_default=False):
                batch_op.add_column(sa.Column("taxonomic_rank", sa.String(length=32), nullable=True))
            if not _has_column(inspector, "animal_identities", "taxonomy_id", offline_default=False):
                batch_op.add_column(sa.Column("taxonomy_id", sa.String(length=80), nullable=True))
            if not _has_column(inspector, "animal_identities", "taxonomic_hierarchy", offline_default=False):
                batch_op.add_column(sa.Column("taxonomic_hierarchy", json_t, nullable=True))
        if not _has_index(inspector, "animal_identities", "ix_animal_identities_taxonomy_id", offline_default=False):
            op.create_index("ix_animal_identities_taxonomy_id", "animal_identities", ["taxonomy_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)

    if _has_table(inspector, "animal_identities", offline_default=True):
        if _has_index(inspector, "animal_identities", "ix_animal_identities_taxonomy_id", offline_default=True):
            op.drop_index("ix_animal_identities_taxonomy_id", table_name="animal_identities")
        with op.batch_alter_table("animal_identities") as batch_op:
            for col in ("taxonomic_hierarchy", "taxonomy_id", "taxonomic_rank"):
                if _has_column(inspector, "animal_identities", col, offline_default=True):
                    batch_op.drop_column(col)

    if _has_table(inspector, "cctv_detection_events", offline_default=True):
        with op.batch_alter_table("cctv_detection_events") as batch_op:
            for col in (
                "uncertainty_reason",
                "original_prediction",
                "taxonomic_hierarchy",
                "taxonomy_id",
                "classification_status",
                "taxonomic_rank",
                "classification_confidence",
            ):
                if _has_column(inspector, "cctv_detection_events", col, offline_default=True):
                    batch_op.drop_column(col)

    if _has_table(inspector, "video_detection_events", offline_default=True):
        with op.batch_alter_table("video_detection_events") as batch_op:
            for col in (
                "uncertainty_reason",
                "original_prediction",
                "taxonomic_hierarchy",
                "taxonomy_id",
                "classification_status",
                "taxonomic_rank",
                "classification_confidence",
            ):
                if _has_column(inspector, "video_detection_events", col, offline_default=True):
                    batch_op.drop_column(col)

    if _has_table(inspector, "video_detection_jobs", offline_default=True):
        with op.batch_alter_table("video_detection_jobs") as batch_op:
            for col in (
                "primary_hierarchy",
                "primary_taxonomy_id",
                "primary_classification_status",
                "primary_taxonomic_rank",
            ):
                if _has_column(inspector, "video_detection_jobs", col, offline_default=True):
                    batch_op.drop_column(col)

    if _has_table(inspector, "animal_detections", offline_default=True):
        if _has_index(inspector, "animal_detections", "ix_animal_detections_primary_taxonomy_id", offline_default=True):
            op.drop_index("ix_animal_detections_primary_taxonomy_id", table_name="animal_detections")
        with op.batch_alter_table("animal_detections") as batch_op:
            for col in (
                "primary_hierarchy",
                "primary_taxonomy_id",
                "primary_classification_status",
                "primary_taxonomic_rank",
            ):
                if _has_column(inspector, "animal_detections", col, offline_default=True):
                    batch_op.drop_column(col)
