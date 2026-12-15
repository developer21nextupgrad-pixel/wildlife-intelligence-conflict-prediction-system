"""Video job lifecycle, cancellation, heartbeat, and worker lease columns.

Revision ID: 0015_video_job_lifecycle
Revises: 0014_hotspot_prediction_engine
Create Date: 2026-12-15 02:20:00

Schema changes (strictly additive, non-destructive):
1. Adds cancellation and worker reliability columns to ``video_detection_jobs``:
   - ``cancellation_requested_at`` (nullable timestamp)
   - ``cancelled_at`` (nullable timestamp)
   - ``cancellation_reason`` (nullable string)
   - ``last_heartbeat_at`` (nullable timestamp)
   - ``last_progress_at`` (nullable timestamp)
   - ``worker_id`` (nullable string)
   - ``execution_attempt`` (non-null integer defaulting to 1)
2. Adds composite index ``ix_video_det_jobs_status_heartbeat`` on ``(status, last_heartbeat_at)``
   for efficient watchdog stale-job scans.

Safety guarantees:
- Does NOT modify, delete, or cancel existing ``processing`` rows during migration.
- Supports PostgreSQL, SQLite, and offline SQL generation cleanly.
- Revision ID length is 24 characters (<= VARCHAR(32) alembic_version limit).
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


revision: str = "0015_video_job_lifecycle"
down_revision: Union[str, Sequence[str], None] = "0014_hotspot_prediction_engine"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE_NAME = "video_detection_jobs"
HEARTBEAT_INDEX_NAME = "ix_video_det_jobs_status_heartbeat"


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
    inspector: sa.Inspector | None, table_name: str, *, offline_default: bool = True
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
    cols = {col["name"] for col in inspector.get_columns(table_name)}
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


def upgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)

    if not _has_table(inspector, TABLE_NAME, offline_default=True):
        return

    columns_to_add: list[tuple[str, sa.Column]] = [
        (
            "cancellation_requested_at",
            sa.Column("cancellation_requested_at", sa.DateTime(timezone=True), nullable=True),
        ),
        (
            "cancelled_at",
            sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        ),
        (
            "cancellation_reason",
            sa.Column("cancellation_reason", sa.String(length=255), nullable=True),
        ),
        (
            "last_heartbeat_at",
            sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True),
        ),
        (
            "last_progress_at",
            sa.Column("last_progress_at", sa.DateTime(timezone=True), nullable=True),
        ),
        (
            "worker_id",
            sa.Column("worker_id", sa.String(length=128), nullable=True),
        ),
        (
            "execution_attempt",
            sa.Column(
                "execution_attempt",
                sa.Integer(),
                nullable=False,
                server_default=sa.text("1"),
            ),
        ),
    ]

    for col_name, col_def in columns_to_add:
        if not _has_column(inspector, TABLE_NAME, col_name, offline_default=False):
            op.add_column(TABLE_NAME, col_def)

    if not _has_index(inspector, TABLE_NAME, HEARTBEAT_INDEX_NAME, offline_default=False):
        op.create_index(
            HEARTBEAT_INDEX_NAME,
            TABLE_NAME,
            ["status", "last_heartbeat_at"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = _get_inspector(bind)

    if not _has_table(inspector, TABLE_NAME, offline_default=True):
        return

    if _has_index(inspector, TABLE_NAME, HEARTBEAT_INDEX_NAME, offline_default=True):
        op.drop_index(HEARTBEAT_INDEX_NAME, table_name=TABLE_NAME)

    cols_to_drop = [
        "execution_attempt",
        "worker_id",
        "last_progress_at",
        "last_heartbeat_at",
        "cancellation_reason",
        "cancelled_at",
        "cancellation_requested_at",
    ]
    existing_cols = [
        col for col in cols_to_drop if _has_column(inspector, TABLE_NAME, col, offline_default=True)
    ]
    if existing_cols:
        with op.batch_alter_table(TABLE_NAME) as batch_op:
            for col in existing_cols:
                batch_op.drop_column(col)
