"""WICPS Phase 4: Data Readiness, Bulk Ingestion Batches, Row Validation & Verification Audit models.

Design guarantees:
- Original source values are preserved verbatim in `data_import_rows.raw_payload_json` without silent mutation.
- Every verification decision (`PENDING -> VERIFIED / REJECTED`), batch commit, and batch rollback is logged
  in `data_verification_audit_logs` with actor attribution.
- Synthetic/demo data is explicitly flagged via `is_demo=True` and strictly isolated from production scoring.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.base import GUID, DemoFlagMixin, TimestampMixin, utc_now


class DataImportBatch(TimestampMixin, DemoFlagMixin, Base):
    """Tracks every CSV/Excel bulk ingestion preview, commit, or rollback."""

    __tablename__ = "data_import_batches"
    __table_args__ = (
        CheckConstraint(
            "dataset_type IN ('incidents', 'sightings')",
            name="ck_data_import_batches_dataset",
        ),
        CheckConstraint(
            "file_format IN ('csv', 'xlsx', 'manual_bulk')",
            name="ck_data_import_batches_format",
        ),
        CheckConstraint(
            "status IN ('preview', 'committed', 'rolled_back', 'failed')",
            name="ck_data_import_batches_status",
        ),
        CheckConstraint("total_rows >= 0", name="ck_data_import_batches_total"),
        CheckConstraint("valid_rows >= 0", name="ck_data_import_batches_valid"),
        CheckConstraint("invalid_rows >= 0", name="ck_data_import_batches_invalid"),
        CheckConstraint("duplicate_rows >= 0", name="ck_data_import_batches_dup"),
        CheckConstraint("imported_rows >= 0", name="ck_data_import_batches_imported"),
        Index("ix_data_import_batches_dataset_status", "dataset_type", "status"),
        Index("ix_data_import_batches_file_sha256", "file_sha256"),
        Index("ix_data_import_batches_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    batch_code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    dataset_type: Mapped[str] = mapped_column(String(24), nullable=False)
    original_source: Mapped[str] = mapped_column(String(200), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(16), nullable=False, default="csv")
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="preview")
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    valid_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    warning_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invalid_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    duplicate_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    imported_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    invalid_gps_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    validation_summary_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    submitted_by: Mapped[str] = mapped_column(String(160), nullable=False)
    submitted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    committed_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    rolled_back_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rolled_back_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    rollback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)


class DataImportRow(Base):
    """Preserves each raw uploaded row verbatim alongside its validation & GPS audit outcome."""

    __tablename__ = "data_import_rows"
    __table_args__ = (
        CheckConstraint("row_number >= 1", name="ck_data_import_rows_row_num"),
        CheckConstraint(
            "row_status IN ('valid', 'warning', 'invalid', 'duplicate', 'imported', 'rolled_back')",
            name="ck_data_import_rows_status",
        ),
        Index("ix_data_import_rows_batch_row", "batch_id", "row_number"),
        Index("ix_data_import_rows_batch_status", "batch_id", "row_status"),
        Index("ix_data_import_rows_fingerprint", "content_fingerprint"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    batch_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("data_import_batches.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    row_status: Mapped[str] = mapped_column(String(24), nullable=False, default="valid")
    gps_valid: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    gps_flags_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    errors_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    warnings_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    raw_payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    normalized_payload_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    content_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    duplicate_of_record_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_record_id: Mapped[uuid.UUID | None] = mapped_column(GUID(), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class DataVerificationAuditLog(Base):
    """Immutable audit log for PENDING -> VERIFIED / REJECTED decisions and batch governance."""

    __tablename__ = "data_verification_audit_logs"
    __table_args__ = (
        CheckConstraint(
            "record_type IN ('incident', 'sighting', 'import_batch')",
            name="ck_data_verif_audit_record_type",
        ),
        Index("ix_data_verif_audit_record", "record_type", "record_id"),
        Index("ix_data_verif_audit_created", "created_at"),
        Index("ix_data_verif_audit_actor", "acted_by_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(GUID(), primary_key=True, default=uuid.uuid4)
    record_type: Mapped[str] = mapped_column(String(24), nullable=False)
    record_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False)
    record_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    action: Mapped[str] = mapped_column(String(48), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_name: Mapped[str] = mapped_column(String(160), nullable=False)
    actor_role: Mapped[str | None] = mapped_column(String(48), nullable=True)
    acted_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
