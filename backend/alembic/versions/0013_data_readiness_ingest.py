"""Phase 4: Data Readiness, Bulk Ingestion Pipeline, and Verification Workflow schema.

Revision ID: 0013_data_readiness_ingest
Revises: 0012_alert_decision_engine
Create Date: 2026-12-10 03:30:00

Schema changes:
1. Creates `data_import_batches` (tracks CSV/XLSX bulk imports, SHA-256 duplicate batch guard, counts, rollback).
2. Creates `data_import_rows` (preserves raw uploaded rows verbatim alongside row-level validation & GPS audit outcomes).
3. Creates `data_verification_audit_logs` (immutable audit trail for PENDING -> VERIFIED / REJECTED & batch actions).
4. Extends `incidents` and `sightings` additively with provenance, GPS validation, raw payload, fingerprint, and
   verification workflow columns without modifying or deleting any existing production data.

NOTE: Revision ID length is 26 characters (<= VARCHAR(32) limit in production `alembic_version`).
All UUID / foreign-key columns use `GUID()` to match PostgreSQL native `UUID` on `users.id` and `data_import_batches.id`.
"""

from __future__ import annotations

import inspect
from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

from app.models.base import GUID


revision: str = "0013_data_readiness_ingest"
down_revision: Union[str, Sequence[str], None] = "0012_alert_decision_engine"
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


def _has_check_constraint(
    inspector: sa.Inspector | None,
    table_name: str,
    constraint_name: str,
    *,
    offline_default: bool = False,
) -> bool:
    if inspector is None:
        return offline_default
    if not _has_table(inspector, table_name):
        return False
    return any(
        ck.get("name") == constraint_name
        for ck in inspector.get_check_constraints(table_name)
    )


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
    """Add columns preserving native PostgreSQL DDL while supporting SQLite FK constraints."""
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

    # 1. Create `data_import_batches`
    if not _has_table(inspector, "data_import_batches", offline_default=False):
        op.create_table(
            "data_import_batches",
            sa.Column("id", GUID(), primary_key=True, nullable=False),
            sa.Column("batch_code", sa.String(length=64), nullable=False),
            sa.Column("dataset_type", sa.String(length=24), nullable=False),
            sa.Column("original_source", sa.String(length=200), nullable=False),
            sa.Column("original_filename", sa.String(length=255), nullable=False),
            sa.Column("file_format", sa.String(length=16), nullable=False, server_default="csv"),
            sa.Column("file_size_bytes", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("file_sha256", sa.String(length=64), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="preview"),
            sa.Column("total_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("valid_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("warning_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("invalid_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("duplicate_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("imported_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("invalid_gps_rows", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("validation_summary_json", sa.JSON(), nullable=False),
            sa.Column("submitted_by", sa.String(length=160), nullable=False),
            sa.Column(
                "submitted_by_user_id",
                GUID(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("committed_by", sa.String(length=160), nullable=True),
            sa.Column("rolled_back_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("rolled_back_by", sa.String(length=160), nullable=True),
            sa.Column("rollback_reason", sa.Text(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.text("false")),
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
                "dataset_type IN ('incidents', 'sightings')",
                name="ck_data_import_batches_dataset",
            ),
            sa.CheckConstraint(
                "file_format IN ('csv', 'xlsx', 'manual_bulk')",
                name="ck_data_import_batches_format",
            ),
            sa.CheckConstraint(
                "status IN ('preview', 'committed', 'rolled_back', 'failed')",
                name="ck_data_import_batches_status",
            ),
            sa.CheckConstraint("total_rows >= 0", name="ck_data_import_batches_total_nonneg"),
            sa.CheckConstraint("imported_rows >= 0", name="ck_data_import_batches_imported_nonneg"),
        )
        op.create_index("ix_data_import_batches_batch_code", "data_import_batches", ["batch_code"], unique=True)
        op.create_index(
            "ix_data_import_batches_dataset_status",
            "data_import_batches",
            ["dataset_type", "status"],
        )
        op.create_index("ix_data_import_batches_file_sha256", "data_import_batches", ["file_sha256"])
        op.create_index("ix_data_import_batches_created_at", "data_import_batches", ["created_at"])
        op.create_index("ix_data_import_batches_is_demo", "data_import_batches", ["is_demo"])
        op.create_index(
            "ix_data_import_batches_submitted_by_user_id",
            "data_import_batches",
            ["submitted_by_user_id"],
        )

    # 2. Create `data_import_rows`
    inspector = _get_inspector(bind)
    if not _has_table(inspector, "data_import_rows", offline_default=False):
        op.create_table(
            "data_import_rows",
            sa.Column("id", GUID(), primary_key=True, nullable=False),
            sa.Column(
                "batch_id",
                GUID(),
                sa.ForeignKey("data_import_batches.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("row_number", sa.Integer(), nullable=False),
            sa.Column("row_status", sa.String(length=24), nullable=False, server_default="valid"),
            sa.Column("gps_valid", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("gps_flags_json", sa.JSON(), nullable=False),
            sa.Column("errors_json", sa.JSON(), nullable=False),
            sa.Column("warnings_json", sa.JSON(), nullable=False),
            sa.Column("raw_payload_json", sa.JSON(), nullable=False),
            sa.Column("normalized_payload_json", sa.JSON(), nullable=True),
            sa.Column("content_fingerprint", sa.String(length=64), nullable=True),
            sa.Column("duplicate_of_record_id", sa.String(length=64), nullable=True),
            sa.Column("created_record_id", GUID(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint("row_number >= 1", name="ck_data_import_rows_row_num"),
            sa.CheckConstraint(
                "row_status IN ('valid', 'warning', 'invalid', 'duplicate', 'imported', 'rolled_back')",
                name="ck_data_import_rows_status",
            ),
        )
        op.create_index("ix_data_import_rows_batch_id", "data_import_rows", ["batch_id"])
        op.create_index("ix_data_import_rows_batch_row", "data_import_rows", ["batch_id", "row_number"])
        op.create_index(
            "ix_data_import_rows_batch_status", "data_import_rows", ["batch_id", "row_status"]
        )
        op.create_index("ix_data_import_rows_fingerprint", "data_import_rows", ["content_fingerprint"])
        op.create_index("ix_data_import_rows_created_record_id", "data_import_rows", ["created_record_id"])

    # 3. Create `data_verification_audit_logs`
    inspector = _get_inspector(bind)
    if not _has_table(inspector, "data_verification_audit_logs", offline_default=False):
        op.create_table(
            "data_verification_audit_logs",
            sa.Column("id", GUID(), primary_key=True, nullable=False),
            sa.Column("record_type", sa.String(length=24), nullable=False),
            sa.Column("record_id", GUID(), nullable=False),
            sa.Column("record_code", sa.String(length=80), nullable=True),
            sa.Column("action", sa.String(length=48), nullable=False),
            sa.Column("previous_status", sa.String(length=32), nullable=True),
            sa.Column("new_status", sa.String(length=32), nullable=True),
            sa.Column("actor_name", sa.String(length=160), nullable=False),
            sa.Column("actor_role", sa.String(length=48), nullable=True),
            sa.Column(
                "acted_by_user_id",
                GUID(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("reason", sa.Text(), nullable=True),
            sa.Column("metadata_json", sa.JSON(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint(
                "record_type IN ('incident', 'sighting', 'import_batch')",
                name="ck_data_verif_audit_record_type",
            ),
        )
        op.create_index(
            "ix_data_verif_audit_record",
            "data_verification_audit_logs",
            ["record_type", "record_id"],
        )
        op.create_index(
            "ix_data_verif_audit_created",
            "data_verification_audit_logs",
            ["created_at"],
        )
        op.create_index(
            "ix_data_verif_audit_actor",
            "data_verification_audit_logs",
            ["acted_by_user_id"],
        )

    # 4. Extend `incidents` additively
    inspector = _get_inspector(bind)
    if _has_table(inspector, "incidents", offline_default=True):
        incident_cols: list[tuple[str, sa.Column]] = [
            (
                "verification_status",
                sa.Column(
                    "verification_status",
                    sa.String(length=24),
                    nullable=False,
                    server_default="PENDING",
                ),
            ),
            ("verified_by", sa.Column("verified_by", sa.String(length=160), nullable=True)),
            (
                "verified_by_user_id",
                sa.Column(
                    "verified_by_user_id",
                    GUID(),
                    sa.ForeignKey("users.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            ("verified_at", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True)),
            ("rejection_reason", sa.Column("rejection_reason", sa.Text(), nullable=True)),
            (
                "original_source",
                sa.Column(
                    "original_source",
                    sa.String(length=200),
                    nullable=False,
                    server_default="manual_entry",
                ),
            ),
            (
                "import_batch_id",
                sa.Column(
                    "import_batch_id",
                    GUID(),
                    sa.ForeignKey("data_import_batches.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            ("submitted_at", sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True)),
            ("submitted_by", sa.Column("submitted_by", sa.String(length=160), nullable=True)),
            (
                "submitted_by_user_id",
                sa.Column(
                    "submitted_by_user_id",
                    GUID(),
                    sa.ForeignKey("users.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            (
                "gps_valid",
                sa.Column("gps_valid", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            ),
            ("validation_issues_json", sa.Column("validation_issues_json", sa.JSON(), nullable=True)),
            ("raw_record_json", sa.Column("raw_record_json", sa.JSON(), nullable=True)),
            ("content_fingerprint", sa.Column("content_fingerprint", sa.String(length=64), nullable=True)),
        ]
        _add_columns_compat(inspector, "incidents", incident_cols, is_sqlite=is_sqlite)

        inspector = _get_inspector(bind)
        for idx_name, cols in (
            ("ix_incidents_verification_status", ["verification_status"]),
            ("ix_incidents_import_batch_id", ["import_batch_id"]),
            ("ix_incidents_content_fingerprint", ["content_fingerprint"]),
        ):
            if not _has_index(inspector, "incidents", idx_name):
                op.create_index(idx_name, "incidents", cols, unique=False)

        if not _has_check_constraint(inspector, "incidents", "ck_incidents_verification_status"):
            if bind.dialect.name != "sqlite":
                op.create_check_constraint(
                    "ck_incidents_verification_status",
                    "incidents",
                    "verification_status IN ('PENDING', 'VERIFIED', 'REJECTED')",
                )

        # Safe non-destructive backfill: mark demo seeds explicitly as synthetic source,
        # never auto-verify historical or demo records, and flag any invalid legacy GPS coordinates.
        op.execute(
            sa.text(
                """
                UPDATE incidents
                SET original_source = 'synthetic_demo_seed'
                WHERE is_demo = true AND original_source = 'manual_entry'
                """
            )
        )
        op.execute(
            sa.text(
                """
                UPDATE incidents
                SET submitted_at = created_at,
                    submitted_by = reported_by
                WHERE submitted_at IS NULL
                """
            )
        )
        op.execute(
            sa.text(
                """
                UPDATE incidents
                SET gps_valid = false
                WHERE latitude IS NULL
                   OR longitude IS NULL
                   OR latitude < -90 OR latitude > 90
                   OR longitude < -180 OR longitude > 180
                   OR (ABS(latitude) < 0.000001 AND ABS(longitude) < 0.000001)
                """
            )
        )

    # 5. Extend `sightings` additively
    inspector = _get_inspector(bind)
    if _has_table(inspector, "sightings", offline_default=True):
        sighting_cols: list[tuple[str, sa.Column]] = [
            (
                "verification_status",
                sa.Column(
                    "verification_status",
                    sa.String(length=24),
                    nullable=False,
                    server_default="PENDING",
                ),
            ),
            ("verified_by", sa.Column("verified_by", sa.String(length=160), nullable=True)),
            (
                "verified_by_user_id",
                sa.Column(
                    "verified_by_user_id",
                    GUID(),
                    sa.ForeignKey("users.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            ("verified_at", sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True)),
            ("rejection_reason", sa.Column("rejection_reason", sa.Text(), nullable=True)),
            (
                "original_source",
                sa.Column(
                    "original_source",
                    sa.String(length=200),
                    nullable=False,
                    server_default="manual_entry",
                ),
            ),
            (
                "observation_source",
                sa.Column(
                    "observation_source",
                    sa.String(length=80),
                    nullable=False,
                    server_default="field_patrol",
                ),
            ),
            (
                "import_batch_id",
                sa.Column(
                    "import_batch_id",
                    GUID(),
                    sa.ForeignKey("data_import_batches.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            ("submitted_at", sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True)),
            ("submitted_by", sa.Column("submitted_by", sa.String(length=160), nullable=True)),
            (
                "submitted_by_user_id",
                sa.Column(
                    "submitted_by_user_id",
                    GUID(),
                    sa.ForeignKey("users.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            ),
            (
                "gps_valid",
                sa.Column("gps_valid", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            ),
            ("validation_issues_json", sa.Column("validation_issues_json", sa.JSON(), nullable=True)),
            ("raw_record_json", sa.Column("raw_record_json", sa.JSON(), nullable=True)),
            ("content_fingerprint", sa.Column("content_fingerprint", sa.String(length=64), nullable=True)),
        ]
        _add_columns_compat(inspector, "sightings", sighting_cols, is_sqlite=is_sqlite)

        inspector = _get_inspector(bind)
        for idx_name, cols in (
            ("ix_sightings_verification_status", ["verification_status"]),
            ("ix_sightings_import_batch_id", ["import_batch_id"]),
            ("ix_sightings_content_fingerprint", ["content_fingerprint"]),
        ):
            if not _has_index(inspector, "sightings", idx_name):
                op.create_index(idx_name, "sightings", cols, unique=False)

        if not _has_check_constraint(inspector, "sightings", "ck_sightings_verification_status"):
            if bind.dialect.name != "sqlite":
                op.create_check_constraint(
                    "ck_sightings_verification_status",
                    "sightings",
                    "verification_status IN ('PENDING', 'VERIFIED', 'REJECTED')",
                )

        op.execute(
            sa.text(
                """
                UPDATE sightings
                SET original_source = 'synthetic_demo_seed'
                WHERE is_demo = true AND original_source = 'manual_entry'
                """
            )
        )
        op.execute(
            sa.text(
                """
                UPDATE sightings
                SET submitted_at = created_at,
                    submitted_by = observer_name
                WHERE submitted_at IS NULL
                """
            )
        )
        op.execute(
            sa.text(
                """
                UPDATE sightings
                SET gps_valid = false
                WHERE latitude IS NULL
                   OR longitude IS NULL
                   OR latitude < -90 OR latitude > 90
                   OR longitude < -180 OR longitude > 180
                   OR (ABS(latitude) < 0.000001 AND ABS(longitude) < 0.000001)
                """
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"
    inspector = _get_inspector(bind)

    if _has_table(inspector, "sightings", offline_default=True):
        if bind.dialect.name != "sqlite" and _has_check_constraint(
            inspector, "sightings", "ck_sightings_verification_status", offline_default=True
        ):
            op.drop_constraint("ck_sightings_verification_status", "sightings", type_="check")
        for idx_name in (
            "ix_sightings_content_fingerprint",
            "ix_sightings_import_batch_id",
            "ix_sightings_verification_status",
        ):
            if _has_index(inspector, "sightings", idx_name, offline_default=True):
                op.drop_index(idx_name, table_name="sightings")
        _drop_columns_compat(
            inspector,
            "sightings",
            (
                "content_fingerprint",
                "raw_record_json",
                "validation_issues_json",
                "gps_valid",
                "submitted_by_user_id",
                "submitted_by",
                "submitted_at",
                "import_batch_id",
                "observation_source",
                "original_source",
                "rejection_reason",
                "verified_at",
                "verified_by_user_id",
                "verified_by",
                "verification_status",
            ),
            is_sqlite=is_sqlite,
        )

    inspector = _get_inspector(bind)
    if _has_table(inspector, "incidents", offline_default=True):
        if bind.dialect.name != "sqlite" and _has_check_constraint(
            inspector, "incidents", "ck_incidents_verification_status", offline_default=True
        ):
            op.drop_constraint("ck_incidents_verification_status", "incidents", type_="check")
        for idx_name in (
            "ix_incidents_content_fingerprint",
            "ix_incidents_import_batch_id",
            "ix_incidents_verification_status",
        ):
            if _has_index(inspector, "incidents", idx_name, offline_default=True):
                op.drop_index(idx_name, table_name="incidents")
        _drop_columns_compat(
            inspector,
            "incidents",
            (
                "content_fingerprint",
                "raw_record_json",
                "validation_issues_json",
                "gps_valid",
                "submitted_by_user_id",
                "submitted_by",
                "submitted_at",
                "import_batch_id",
                "original_source",
                "rejection_reason",
                "verified_at",
                "verified_by_user_id",
                "verified_by",
                "verification_status",
            ),
            is_sqlite=is_sqlite,
        )

    inspector = _get_inspector(bind)
    if _has_table(inspector, "data_verification_audit_logs", offline_default=True):
        for idx_name in (
            "ix_data_verif_audit_actor",
            "ix_data_verif_audit_created",
            "ix_data_verif_audit_record",
        ):
            if _has_index(inspector, "data_verification_audit_logs", idx_name, offline_default=True):
                op.drop_index(idx_name, table_name="data_verification_audit_logs")
        op.drop_table("data_verification_audit_logs")

    inspector = _get_inspector(bind)
    if _has_table(inspector, "data_import_rows", offline_default=True):
        for idx_name in (
            "ix_data_import_rows_created_record_id",
            "ix_data_import_rows_fingerprint",
            "ix_data_import_rows_batch_status",
            "ix_data_import_rows_batch_row",
            "ix_data_import_rows_batch_id",
        ):
            if _has_index(inspector, "data_import_rows", idx_name, offline_default=True):
                op.drop_index(idx_name, table_name="data_import_rows")
        op.drop_table("data_import_rows")

    inspector = _get_inspector(bind)
    if _has_table(inspector, "data_import_batches", offline_default=True):
        for idx_name in (
            "ix_data_import_batches_submitted_by_user_id",
            "ix_data_import_batches_is_demo",
            "ix_data_import_batches_created_at",
            "ix_data_import_batches_file_sha256",
            "ix_data_import_batches_dataset_status",
            "ix_data_import_batches_batch_code",
        ):
            if _has_index(inspector, "data_import_batches", idx_name, offline_default=True):
                op.drop_index(idx_name, table_name="data_import_batches")
        op.drop_table("data_import_batches")
