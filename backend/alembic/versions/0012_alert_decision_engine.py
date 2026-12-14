"""Phase 3: Alert & Decision Engine schema extensions and audit logging.

Revision ID: 0012_alert_decision_engine
Revises: 0011_movement_conflict
Create Date: 2026-12-09 23:35:00
"""

from __future__ import annotations

import inspect
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

from app.models.base import GUID


revision: str = "0012_alert_decision_engine"
down_revision: Union[str, Sequence[str], None] = "0011_movement_conflict"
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
    if not _has_table(inspector, table_name):
        return False
    return any(col["name"] == column_name for col in inspector.get_columns(table_name))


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


def _supports_inline_references() -> bool:
    try:
        return "inline_references" in inspect.signature(op.add_column).parameters
    except (TypeError, ValueError):
        return False


def _add_columns_compat(
    inspector: sa.Inspector | None,
    table_name: str,
    columns: Sequence[tuple[str, sa.Column]],
    *,
    is_sqlite: bool,
) -> None:
    """Add columns preserving native PostgreSQL DDL while supporting SQLite FK constraints.

    - PostgreSQL: uses standard ``op.add_column`` directly (unchanged production behavior).
    - SQLite: non-FK columns use ``op.add_column`` directly; FK-bearing columns use
      ``inline_references=True`` when supported by Alembic (>=1.15), falling back to a
      scoped SQLite-only ``batch_alter_table`` block on Alembic 1.13-1.14.
    """
    missing = [
        (col_name, col_def)
        for col_name, col_def in columns
        if not _has_column(inspector, table_name, col_name)
    ]
    if not missing:
        return

    if not is_sqlite:
        for _col_name, col_def in missing:
            op.add_column(table_name, col_def)
        return

    inline_refs_supported = _supports_inline_references()
    deferred_fk_columns: list[sa.Column] = []

    for _col_name, col_def in missing:
        if not col_def.foreign_keys:
            op.add_column(table_name, col_def)
        elif inline_refs_supported:
            op.add_column(table_name, col_def, inline_references=True)
        else:
            deferred_fk_columns.append(col_def)

    if deferred_fk_columns:
        with op.batch_alter_table(table_name) as batch_op:
            for col_def in deferred_fk_columns:
                plain_col = sa.Column(
                    col_def.name,
                    col_def.type,
                    nullable=col_def.nullable,
                    server_default=col_def.server_default,
                )
                batch_op.add_column(plain_col)
                for fk in col_def.foreign_keys:
                    ref_table, ref_col = fk.target_fullname.rsplit(".", 1)
                    fk_name = fk.name or f"fk_{table_name}_{col_def.name}"
                    batch_op.create_foreign_key(
                        fk_name,
                        ref_table,
                        [col_def.name],
                        [ref_col],
                        ondelete=fk.ondelete,
                    )


def _drop_columns_compat(
    inspector: sa.Inspector | None,
    table_name: str,
    column_names: Sequence[str],
    *,
    is_sqlite: bool,
) -> None:
    """Drop columns using direct ALTER TABLE on PostgreSQL and batch mode only on SQLite."""
    existing = [
        col_name
        for col_name in column_names
        if _has_column(inspector, table_name, col_name, offline_default=True)
    ]
    if not existing:
        return

    if not is_sqlite:
        for col_name in existing:
            op.drop_column(table_name, col_name)
        return

    with op.batch_alter_table(table_name) as batch_op:
        for col_name in existing:
            batch_op.drop_column(col_name)


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    inspector = _get_inspector(bind)

    # 1. Extend existing `alerts` table additively (preserve all existing rows & columns)
    if _has_table(inspector, "alerts"):
        alert_columns: list[tuple[str, sa.Column]] = [
            ("forest_range", sa.Column("forest_range", sa.String(length=120), nullable=True)),
            (
                "lifecycle_status",
                sa.Column(
                    "lifecycle_status",
                    sa.String(length=32),
                    nullable=False,
                    server_default="New",
                ),
            ),
            (
                "source_type",
                sa.Column(
                    "source_type",
                    sa.String(length=32),
                    nullable=False,
                    server_default="manual",
                ),
            ),
            (
                "risk_zone_id",
                sa.Column(
                    "risk_zone_id",
                    GUID(),
                    sa.ForeignKey("risk_zones.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            (
                "prediction_zone_ref",
                sa.Column("prediction_zone_ref", sa.String(length=120), nullable=True),
            ),
            ("risk_score", sa.Column("risk_score", sa.Float(), nullable=True)),
            (
                "is_heuristic_score",
                sa.Column(
                    "is_heuristic_score",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.text("true"),
                ),
            ),
            (
                "forecast_horizon_hours",
                sa.Column("forecast_horizon_hours", sa.Integer(), nullable=True),
            ),
            (
                "prediction_timestamp",
                sa.Column("prediction_timestamp", sa.DateTime(timezone=True), nullable=True),
            ),
            ("scoring_version", sa.Column("scoring_version", sa.String(length=64), nullable=True)),
            (
                "supporting_evidence_json",
                sa.Column("supporting_evidence_json", sa.JSON(), nullable=True),
            ),
            (
                "recommended_actions_json",
                sa.Column("recommended_actions_json", sa.JSON(), nullable=True),
            ),
            ("dedup_key", sa.Column("dedup_key", sa.String(length=180), nullable=True)),
            (
                "assigned_officer_id",
                sa.Column(
                    "assigned_officer_id",
                    GUID(),
                    sa.ForeignKey("forest_officers.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            ("assigned_at", sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True)),
            ("assigned_by", sa.Column("assigned_by", sa.String(length=160), nullable=True)),
            ("resolved_at", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True)),
            ("resolved_by", sa.Column("resolved_by", sa.String(length=160), nullable=True)),
            ("resolution_notes", sa.Column("resolution_notes", sa.Text(), nullable=True)),
            ("updated_by", sa.Column("updated_by", sa.String(length=160), nullable=True)),
        ]
        _add_columns_compat(inspector, "alerts", alert_columns, is_sqlite=is_sqlite)

        inspector = _get_inspector(bind)
        alert_indexes = [
            ("ix_alerts_forest_range", ["forest_range"]),
            ("ix_alerts_lifecycle_status", ["lifecycle_status"]),
            ("ix_alerts_source_type", ["source_type"]),
            ("ix_alerts_risk_zone_id", ["risk_zone_id"]),
            ("ix_alerts_prediction_zone_ref", ["prediction_zone_ref"]),
            ("ix_alerts_dedup_key", ["dedup_key"]),
            ("ix_alerts_dedup_lifecycle", ["dedup_key", "lifecycle_status"]),
            ("ix_alerts_assigned_officer_id", ["assigned_officer_id"]),
        ]
        for idx_name, cols in alert_indexes:
            if not _has_index(inspector, "alerts", idx_name):
                op.create_index(idx_name, "alerts", cols, unique=False)

        # Safe non-destructive backfill for pre-existing alerts
        op.execute(
            sa.text(
                """
                UPDATE alerts
                SET lifecycle_status = CASE
                    WHEN response_status = 'Area Cleared' THEN 'Resolved'
                    WHEN response_status = 'False Alarm' THEN 'Dismissed'
                    WHEN response_status IN ('RRT En Route', 'On Scene') THEN 'In Progress'
                    WHEN assigned_officer IS NOT NULL AND TRIM(assigned_officer) <> '' THEN 'Assigned'
                    WHEN acknowledged = true THEN 'Acknowledged'
                    ELSE 'New'
                END
                WHERE lifecycle_status = 'New'
                """
            )
        )
        op.execute(
            sa.text(
                """
                UPDATE alerts
                SET source_type = 'detection_rule'
                WHERE source_type = 'manual'
                  AND (alert_rule_id IS NOT NULL OR animal_detection_id IS NOT NULL)
                """
            )
        )

    # 2. Extend existing `alert_delivery_attempts` table additively
    inspector = _get_inspector(bind)
    if _has_table(inspector, "alert_delivery_attempts"):
        delivery_columns: list[tuple[str, sa.Column]] = [
            (
                "recipient_user_id",
                sa.Column(
                    "recipient_user_id",
                    GUID(),
                    sa.ForeignKey("users.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            ("provider_name", sa.Column("provider_name", sa.String(length=64), nullable=True)),
            ("dedup_key", sa.Column("dedup_key", sa.String(length=220), nullable=True)),
            ("error_code", sa.Column("error_code", sa.String(length=64), nullable=True)),
            ("read_at", sa.Column("read_at", sa.DateTime(timezone=True), nullable=True)),
        ]
        _add_columns_compat(
            inspector, "alert_delivery_attempts", delivery_columns, is_sqlite=is_sqlite
        )

        inspector = _get_inspector(bind)
        if not _has_index(inspector, "alert_delivery_attempts", "ix_alert_delivery_attempts_dedup_key"):
            op.create_index(
                "ix_alert_delivery_attempts_dedup_key",
                "alert_delivery_attempts",
                ["dedup_key"],
                unique=False,
            )
        if not _has_index(
            inspector, "alert_delivery_attempts", "ix_alert_delivery_attempts_recipient_user_id"
        ):
            op.create_index(
                "ix_alert_delivery_attempts_recipient_user_id",
                "alert_delivery_attempts",
                ["recipient_user_id"],
                unique=False,
            )

    # 3. Create `alert_audit_logs` table for full alert lifecycle accountability
    inspector = _get_inspector(bind)
    if not _has_table(inspector, "alert_audit_logs", offline_default=False):
        op.create_table(
            "alert_audit_logs",
            sa.Column("id", GUID(), primary_key=True, nullable=False),
            sa.Column(
                "alert_id",
                GUID(),
                sa.ForeignKey("alerts.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("action", sa.String(length=48), nullable=False),
            sa.Column("from_status", sa.String(length=32), nullable=True),
            sa.Column("to_status", sa.String(length=32), nullable=True),
            sa.Column("actor_name", sa.String(length=160), nullable=False),
            sa.Column("actor_role", sa.String(length=48), nullable=True),
            sa.Column(
                "acted_by_user_id",
                GUID(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("metadata_json", sa.JSON(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        op.create_index("ix_alert_audit_logs_alert_id", "alert_audit_logs", ["alert_id"])
        op.create_index(
            "ix_alert_audit_logs_alert_created",
            "alert_audit_logs",
            ["alert_id", "created_at"],
        )
        op.create_index("ix_alert_audit_logs_actor", "alert_audit_logs", ["acted_by_user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    inspector = _get_inspector(bind)

    if _has_table(inspector, "alert_audit_logs", offline_default=True):
        for idx_name in (
            "ix_alert_audit_logs_actor",
            "ix_alert_audit_logs_alert_created",
            "ix_alert_audit_logs_alert_id",
        ):
            if _has_index(inspector, "alert_audit_logs", idx_name, offline_default=True):
                op.drop_index(idx_name, table_name="alert_audit_logs")
        op.drop_table("alert_audit_logs")

    inspector = _get_inspector(bind)
    if _has_table(inspector, "alert_delivery_attempts", offline_default=True):
        for idx_name in (
            "ix_alert_delivery_attempts_recipient_user_id",
            "ix_alert_delivery_attempts_dedup_key",
        ):
            if _has_index(inspector, "alert_delivery_attempts", idx_name, offline_default=True):
                op.drop_index(idx_name, table_name="alert_delivery_attempts")
        _drop_columns_compat(
            inspector,
            "alert_delivery_attempts",
            ("read_at", "error_code", "dedup_key", "provider_name", "recipient_user_id"),
            is_sqlite=is_sqlite,
        )

    inspector = _get_inspector(bind)
    if _has_table(inspector, "alerts", offline_default=True):
        for idx_name in (
            "ix_alerts_assigned_officer_id",
            "ix_alerts_dedup_lifecycle",
            "ix_alerts_dedup_key",
            "ix_alerts_prediction_zone_ref",
            "ix_alerts_risk_zone_id",
            "ix_alerts_source_type",
            "ix_alerts_lifecycle_status",
            "ix_alerts_forest_range",
        ):
            if _has_index(inspector, "alerts", idx_name, offline_default=True):
                op.drop_index(idx_name, table_name="alerts")
        _drop_columns_compat(
            inspector,
            "alerts",
            (
                "updated_by",
                "resolution_notes",
                "resolved_by",
                "resolved_at",
                "assigned_by",
                "assigned_at",
                "assigned_officer_id",
                "dedup_key",
                "recommended_actions_json",
                "supporting_evidence_json",
                "scoring_version",
                "prediction_timestamp",
                "forecast_horizon_hours",
                "is_heuristic_score",
                "risk_score",
                "prediction_zone_ref",
                "risk_zone_id",
                "source_type",
                "lifecycle_status",
                "forest_range",
            ),
            is_sqlite=is_sqlite,
        )
