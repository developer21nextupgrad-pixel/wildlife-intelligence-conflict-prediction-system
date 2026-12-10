"""FastAPI endpoints for WICPS Phase 4: Data Readiness, Bulk Ingestion & Verification Workflow."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models.data_readiness import DataImportBatch, DataImportRow, DataVerificationAuditLog
from app.schemas.common import PaginatedResponse
from app.schemas.data_readiness import (
    DataReadinessSummaryResponse,
    ImportBatchSummaryResponse,
    ImportCommitRequest,
    ImportCommitResponse,
    ImportDatasetLiteral,
    ImportPreviewResponse,
    ImportRollbackRequest,
    ImportRollbackResponse,
    ImportRowPreviewItem,
    VerificationAuditLogItem,
    VerificationDecisionRequest,
    VerificationDecisionResponse,
    VerificationQueueItem,
)
from app.services.data_readiness_service import (
    commit_import_batch,
    compute_data_readiness_summary,
    list_verification_queue,
    preview_bulk_import,
    rollback_import_batch,
    verify_or_reject_record,
)
from app.services.filters import paginate_select

router = APIRouter(prefix="/data-readiness", tags=["Data Readiness & Ingestion"])


INCIDENT_CSV_TEMPLATE = (
    "incident_code,date_time,species,incident_type,severity,latitude,longitude,village,district,"
    "forest_range,human_injury,human_injuries_count,livestock_loss_count,"
    "crop_damage_estimated_acres,crop_type,reported_by,original_source,description\n"
    "UPFD-INC-2026-0001,2026-04-10T06:30:00Z,Elephant,Crop Raiding,High,28.4744,80.6811,"
    "Belrayan Fringe,Dudhwa Division,Belrayan Range,None,0,0,2.5,Sugarcane,"
    "Forest Beat Guard,UP Forest Dept Field Register,"
    "Elephant herd entered sugarcane plots near boundary pillar 14 before dawn.\n"
)

SIGHTING_CSV_TEMPLATE = (
    "sighting_code,timestamp,species,latitude,longitude,location_name,district,forest_range,"
    "observation_source,observer_name,observer_role,herd_size,movement_direction,behavior,"
    "juveniles_present,original_source,observation_details\n"
    "UPFD-SGT-2026-0001,2026-04-10T05:45:00Z,Tiger,28.5120,80.6650,Dudhwa Corridor North,"
    "Dudhwa Division,Dudhwa Range,camera_trap,Range Officer R. Verma,Range Forest Officer,1,"
    "South-East,Moving,false,UP Forest Dept Camera Trap Log,"
    "Adult tiger photographed along fireline trail moving southeast toward river corridor.\n"
)


def _serialize_batch(batch: DataImportBatch) -> ImportBatchSummaryResponse:
    return ImportBatchSummaryResponse(
        id=batch.id,
        batch_code=batch.batch_code,
        dataset_type=batch.dataset_type,  # type: ignore[arg-type]
        original_source=batch.original_source,
        original_filename=batch.original_filename,
        file_format=batch.file_format,  # type: ignore[arg-type]
        file_size_bytes=batch.file_size_bytes,
        file_sha256=batch.file_sha256,
        status=batch.status,  # type: ignore[arg-type]
        total_rows=batch.total_rows,
        valid_rows=batch.valid_rows,
        warning_rows=batch.warning_rows,
        invalid_rows=batch.invalid_rows,
        duplicate_rows=batch.duplicate_rows,
        imported_rows=batch.imported_rows,
        invalid_gps_rows=batch.invalid_gps_rows,
        validation_summary=dict(batch.validation_summary_json or {}),
        submitted_by=batch.submitted_by,
        committed_at=batch.committed_at,
        committed_by=batch.committed_by,
        rolled_back_at=batch.rolled_back_at,
        rolled_back_by=batch.rolled_back_by,
        rollback_reason=batch.rollback_reason,
        notes=batch.notes,
        is_demo=bool(batch.is_demo),
        created_at=batch.created_at,
        updated_at=batch.updated_at,
    )


def _serialize_row(row: DataImportRow) -> ImportRowPreviewItem:
    return ImportRowPreviewItem(
        id=row.id,
        row_number=row.row_number,
        row_status=row.row_status,  # type: ignore[arg-type]
        gps_valid=bool(row.gps_valid),
        gps_flags=list(row.gps_flags_json or []),
        errors=list(row.errors_json or []),
        warnings=list(row.warnings_json or []),
        raw_payload=dict(row.raw_payload_json or {}),
        normalized_payload=dict(row.normalized_payload_json) if row.normalized_payload_json else None,
        duplicate_of_record_id=row.duplicate_of_record_id,
        created_record_id=row.created_record_id,
    )


def _serialize_audit(entry: DataVerificationAuditLog) -> VerificationAuditLogItem:
    return VerificationAuditLogItem(
        id=entry.id,
        record_type=entry.record_type,
        record_id=entry.record_id,
        record_code=entry.record_code,
        action=entry.action,
        previous_status=entry.previous_status,
        new_status=entry.new_status,
        actor_name=entry.actor_name,
        actor_role=entry.actor_role,
        reason=entry.reason,
        metadata=dict(entry.metadata_json) if entry.metadata_json else None,
        created_at=entry.created_at,
    )


@router.get(
    "/summary",
    response_model=DataReadinessSummaryResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_data_readiness_summary(
    db: Session = Depends(get_db),
) -> DataReadinessSummaryResponse:
    """Return authoritative production Data Readiness status, counts, and quality breakdown."""
    summary = compute_data_readiness_summary(db)
    return DataReadinessSummaryResponse.model_validate(summary)


@router.get(
    "/templates/{dataset_type}",
    response_class=PlainTextResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def download_import_template(
    dataset_type: ImportDatasetLiteral,
) -> PlainTextResponse:
    """Download a clean CSV template for bulk incident or wildlife sighting ingestion."""
    content = INCIDENT_CSV_TEMPLATE if dataset_type == "incidents" else SIGHTING_CSV_TEMPLATE
    filename = f"wicps_{dataset_type}_import_template.csv"
    return PlainTextResponse(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post(
    "/imports/preview",
    response_model=ImportPreviewResponse,
    status_code=status.HTTP_201_CREATED,
)
async def preview_data_import(
    file: UploadFile = File(...),
    dataset_type: ImportDatasetLiteral = Form(...),
    original_source: str = Form("UP Forest Dept Bulk Upload"),
    notes: str | None = Form(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> ImportPreviewResponse:
    """Upload a CSV or Excel (.xlsx) dataset for validation, GPS checks, and duplicate preview."""
    settings = get_settings()
    max_bytes = max(1, settings.max_data_import_mb) * 1024 * 1024

    # Stream-bounded read so oversized uploads fail fast without exhausting memory
    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await file.read(256 * 1024)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"Upload exceeds maximum allowed size of {settings.max_data_import_mb} MB.",
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is empty.",
        )

    result = preview_bulk_import(
        db,
        dataset_type=dataset_type,
        filename=file.filename or "upload.csv",
        raw_bytes=raw_bytes,
        original_source=original_source,
        principal=principal,
        notes=notes,
        settings=settings,
    )
    return ImportPreviewResponse(
        batch=_serialize_batch(result["batch"]),
        duplicate_batch_detected=result["duplicate_batch_detected"],
        duplicate_batch_code=result["duplicate_batch_code"],
        can_commit=result["can_commit"],
        commit_notice=result["commit_notice"],
        rows=[_serialize_row(r) for r in result["rows"]],
        rows_truncated=result["rows_truncated"],
    )


@router.post(
    "/imports/{batch_id}/commit",
    response_model=ImportCommitResponse,
)
def commit_data_import_batch(
    batch_id: uuid.UUID,
    payload: ImportCommitRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> ImportCommitResponse:
    """Commit validated rows from a previewed batch into incidents/sightings as PENDING."""
    result = commit_import_batch(
        db,
        batch_id=batch_id,
        include_warning_rows=payload.include_warning_rows,
        notes=payload.notes,
        principal=principal,
    )
    return ImportCommitResponse(
        batch=_serialize_batch(result["batch"]),
        imported_count=result["imported_count"],
        skipped_invalid_count=result["skipped_invalid_count"],
        skipped_duplicate_count=result["skipped_duplicate_count"],
        verification_status_assigned="PENDING",
        created_record_ids=result["created_record_ids"],
        message=result["message"],
    )


@router.post(
    "/imports/{batch_id}/rollback",
    response_model=ImportRollbackResponse,
)
def rollback_data_import_batch(
    batch_id: uuid.UUID,
    payload: ImportRollbackRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    db: Session = Depends(get_db),
) -> ImportRollbackResponse:
    """Roll back unverified records from a committed batch (reviewer/admin only)."""
    result = rollback_import_batch(
        db,
        batch_id=batch_id,
        reason=payload.reason,
        principal=principal,
    )
    return ImportRollbackResponse(
        batch=_serialize_batch(result["batch"]),
        removed_pending_count=result["removed_pending_count"],
        retained_verified_count=result["retained_verified_count"],
        message=result["message"],
    )


@router.get(
    "/imports",
    response_model=PaginatedResponse[ImportBatchSummaryResponse],
    dependencies=[Depends(require_roles("operator"))],
)
def list_import_batches(
    dataset_type: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedResponse[ImportBatchSummaryResponse]:
    """List historical data import batches with validation summary metrics."""
    stmt = select(DataImportBatch).where(DataImportBatch.is_demo.is_(False))
    if dataset_type and dataset_type not in {"All", ""}:
        stmt = stmt.where(DataImportBatch.dataset_type == dataset_type)
    if status_filter and status_filter not in {"All", ""}:
        stmt = stmt.where(DataImportBatch.status == status_filter)
    stmt = stmt.order_by(desc(DataImportBatch.created_at))

    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[ImportBatchSummaryResponse](
        items=[_serialize_batch(item) for item in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )


@router.get(
    "/imports/{batch_id}",
    response_model=ImportPreviewResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_import_batch_detail(
    batch_id: uuid.UUID,
    row_status: str | None = Query(default=None),
    limit: int = Query(default=250, ge=1, le=1000),
    db: Session = Depends(get_db),
) -> ImportPreviewResponse:
    """Return batch metadata and row-level validation/GPS report for an import batch."""
    batch = db.get(DataImportBatch, batch_id)
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Import batch not found."
        )
    stmt = select(DataImportRow).where(DataImportRow.batch_id == batch.id)
    if row_status and row_status not in {"All", ""}:
        stmt = stmt.where(DataImportRow.row_status == row_status)
    rows = list(db.scalars(stmt.order_by(DataImportRow.row_number.asc()).limit(limit + 1)).all())
    truncated = len(rows) > limit
    summary_meta = dict(batch.validation_summary_json or {})
    dup_detected = bool(summary_meta.get("duplicate_file_detected", False))
    dup_code = summary_meta.get("duplicate_batch_code")
    can_commit = (
        batch.status == "preview"
        and not dup_detected
        and (batch.valid_rows + batch.warning_rows) > 0
    )
    notice = (
        f"Batch status: {batch.status}. Imported: {batch.imported_rows}, "
        f"Invalid: {batch.invalid_rows}, Duplicates: {batch.duplicate_rows}."
    )
    return ImportPreviewResponse(
        batch=_serialize_batch(batch),
        duplicate_batch_detected=dup_detected,
        duplicate_batch_code=dup_code,
        can_commit=can_commit,
        commit_notice=notice,
        rows=[_serialize_row(r) for r in rows[:limit]],
        rows_truncated=truncated,
    )


@router.get(
    "/verification-queue",
    response_model=PaginatedResponse[VerificationQueueItem],
    dependencies=[Depends(require_roles("operator"))],
)
def get_verification_queue(
    record_type: str | None = Query(default=None),
    verification_status: str | None = Query(default="PENDING"),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedResponse[VerificationQueueItem]:
    """List real-world (non-demo) incident and sighting submissions awaiting or past review."""
    res = list_verification_queue(
        db,
        record_type=record_type,
        verification_status=verification_status,
        search=search,
        page=page,
        page_size=page_size,
    )
    return PaginatedResponse[VerificationQueueItem](
        items=[VerificationQueueItem.model_validate(item) for item in res["items"]],
        total=res["total"],
        page=res["page"],
        page_size=res["page_size"],
        total_pages=res["total_pages"],
    )


@router.post(
    "/verification/{record_type}/{record_id}",
    response_model=VerificationDecisionResponse,
)
def decide_record_verification(
    record_type: str,
    record_id: uuid.UUID,
    payload: VerificationDecisionRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    db: Session = Depends(get_db),
) -> VerificationDecisionResponse:
    """Verify or reject a PENDING real-world record (authorized reviewer/admin only)."""
    result = verify_or_reject_record(
        db,
        record_type=record_type,
        record_id=record_id,
        decision=payload.decision,
        reason=payload.reason,
        principal=principal,
    )
    return VerificationDecisionResponse.model_validate(result)


@router.get(
    "/audit-logs",
    response_model=PaginatedResponse[VerificationAuditLogItem],
    dependencies=[Depends(require_roles("operator"))],
)
def list_verification_audit_logs(
    record_type: str | None = Query(default=None),
    action: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> PaginatedResponse[VerificationAuditLogItem]:
    """Return immutable verification, import, and rollback audit history."""
    stmt = select(DataVerificationAuditLog)
    if record_type and record_type not in {"All", ""}:
        stmt = stmt.where(DataVerificationAuditLog.record_type == record_type)
    if action and action not in {"All", ""}:
        stmt = stmt.where(DataVerificationAuditLog.action == action)
    stmt = stmt.order_by(desc(DataVerificationAuditLog.created_at))

    items, total, current_page, current_size, total_pages = paginate_select(
        db, stmt, page, page_size
    )
    return PaginatedResponse[VerificationAuditLogItem](
        items=[_serialize_audit(item) for item in items],
        total=total,
        page=current_page,
        page_size=current_size,
        total_pages=total_pages,
    )
