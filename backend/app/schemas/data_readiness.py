"""Pydantic v2 schemas for WICPS Phase 4: Data Readiness, Bulk Ingestion & Verification Workflow."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field


VerificationStatusLiteral = Literal["PENDING", "VERIFIED", "REJECTED"]
ReadinessStatusLiteral = Literal[
    "INSUFFICIENT DATA",
    "DATA COLLECTION IN PROGRESS",
    "DATA VALIDATION REQUIRED",
    "READY FOR ANALYSIS",
]
ImportDatasetLiteral = Literal["incidents", "sightings"]
ImportFileFormatLiteral = Literal["csv", "xlsx", "manual_bulk"]
ImportBatchStatusLiteral = Literal["preview", "committed", "rolled_back", "failed"]
ImportRowStatusLiteral = Literal[
    "valid", "warning", "invalid", "duplicate", "imported", "rolled_back"
]


class DataQualityFactor(BaseModel):
    key: str
    label: str
    score: float = Field(ge=0.0, le=100.0)
    weight: float = Field(ge=0.0, le=1.0)
    weighted_points: float
    detail: str


class ReadinessRequirementCheck(BaseModel):
    key: str
    label: str
    met: bool
    current_value: str
    required_value: str
    explanation: str


class DataSourceCoverageItem(BaseModel):
    source_name: str
    record_type: Literal["incidents", "sightings"]
    total_records: int
    verified_records: int
    pending_records: int
    rejected_records: int
    latest_timestamp: datetime | None = None


class SyntheticIsolationSummary(BaseModel):
    demo_incidents_count: int = 0
    demo_sightings_count: int = 0
    demo_alerts_count: int = 0
    demo_mixed_in_production: bool = False
    isolation_policy: str


class DataReadinessSummaryResponse(BaseModel):
    readiness_status: ReadinessStatusLiteral
    is_ready_for_production_analysis: bool
    status_explanation: str
    blocking_reasons: list[str] = Field(default_factory=list)
    data_quality_score: float = Field(ge=0.0, le=100.0)
    data_quality_methodology: str
    quality_factors: list[DataQualityFactor] = Field(default_factory=list)
    requirements: list[ReadinessRequirementCheck] = Field(default_factory=list)

    # Core real-world (non-demo) counts
    total_incidents: int = 0
    verified_incidents: int = 0
    pending_incidents: int = 0
    rejected_incidents: int = 0

    total_sightings: int = 0
    verified_sightings: int = 0
    pending_sightings: int = 0
    rejected_sightings: int = 0

    valid_gps_observations: int = 0
    invalid_gps_observations: int = 0
    gps_anomaly_flagged_count: int = 0

    divisions_covered: list[str] = Field(default_factory=list)
    species_covered: list[str] = Field(default_factory=list)
    source_coverage: list[DataSourceCoverageItem] = Field(default_factory=list)
    latest_data_update: datetime | None = None
    evaluated_at: datetime

    # Explicit isolation summary (never mixed into production counts above)
    synthetic_isolation: SyntheticIsolationSummary


class ImportRowPreviewItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    row_number: int
    row_status: ImportRowStatusLiteral
    gps_valid: bool
    gps_flags: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    raw_payload: dict[str, Any] = Field(default_factory=dict)
    normalized_payload: dict[str, Any] | None = None
    duplicate_of_record_id: str | None = None
    created_record_id: uuid.UUID | None = None


class ImportBatchSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    batch_code: str
    dataset_type: ImportDatasetLiteral
    original_source: str
    original_filename: str
    file_format: ImportFileFormatLiteral
    file_size_bytes: int
    file_sha256: str
    status: ImportBatchStatusLiteral
    total_rows: int
    valid_rows: int
    warning_rows: int
    invalid_rows: int
    duplicate_rows: int
    imported_rows: int
    invalid_gps_rows: int
    validation_summary: dict[str, Any] = Field(default_factory=dict)
    submitted_by: str
    committed_at: datetime | None = None
    committed_by: str | None = None
    rolled_back_at: datetime | None = None
    rolled_back_by: str | None = None
    rollback_reason: str | None = None
    notes: str | None = None
    is_demo: bool = False
    created_at: datetime
    updated_at: datetime


class ImportPreviewResponse(BaseModel):
    batch: ImportBatchSummaryResponse
    duplicate_batch_detected: bool = False
    duplicate_batch_code: str | None = None
    can_commit: bool = False
    commit_notice: str
    rows: list[ImportRowPreviewItem] = Field(default_factory=list)
    rows_truncated: bool = False


class ImportCommitRequest(BaseModel):
    include_warning_rows: bool = True
    notes: str | None = Field(default=None, max_length=1000)


class ImportCommitResponse(BaseModel):
    batch: ImportBatchSummaryResponse
    imported_count: int
    skipped_invalid_count: int
    skipped_duplicate_count: int
    verification_status_assigned: Literal["PENDING"] = "PENDING"
    created_record_ids: list[uuid.UUID] = Field(default_factory=list)
    message: str


class ImportRollbackRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class ImportRollbackResponse(BaseModel):
    batch: ImportBatchSummaryResponse
    removed_pending_count: int
    retained_verified_count: int
    message: str


class VerificationQueueItem(BaseModel):
    record_type: Literal["incident", "sighting"]
    record_id: uuid.UUID
    record_code: str
    species: str
    event_timestamp: datetime
    location_label: str
    district: str
    forest_range: str
    latitude: float
    longitude: float
    gps_valid: bool
    verification_status: VerificationStatusLiteral
    original_source: str
    import_batch_id: uuid.UUID | None = None
    submitted_by: str | None = None
    submitted_at: datetime | None = None
    verified_by: str | None = None
    verified_at: datetime | None = None
    rejection_reason: str | None = None
    validation_issues: list[str] = Field(default_factory=list)
    raw_record: dict[str, Any] | None = None
    summary_text: str
    is_demo: bool = False


class VerificationDecisionRequest(BaseModel):
    decision: Literal["VERIFIED", "REJECTED"]
    reason: str | None = Field(default=None, max_length=1000)


class VerificationDecisionResponse(BaseModel):
    record_type: Literal["incident", "sighting"]
    record_id: uuid.UUID
    record_code: str
    previous_status: VerificationStatusLiteral
    new_status: VerificationStatusLiteral
    verified_by: str
    verified_at: datetime
    rejection_reason: str | None = None
    audit_log_id: uuid.UUID


class VerificationAuditLogItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    record_type: str
    record_id: uuid.UUID
    record_code: str | None = None
    action: str
    previous_status: str | None = None
    new_status: str | None = None
    actor_name: str
    actor_role: str | None = None
    reason: str | None = None
    metadata: dict[str, Any] | None = None
    created_at: datetime
