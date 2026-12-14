"""Pydantic v2 request and response schemas for the Wildlife Hotspot Prediction Engine."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


RiskCategoryUpper = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
GridTypeLiteral = Literal["hex", "square"]
RunStatusLiteral = Literal["queued", "running", "completed", "failed"]
ForecastModeLiteral = Literal[
    "time_series_forecast", "baseline_risk_estimate", "insufficient_data"
]


class HotspotWeightsInput(BaseModel):
    """Optional custom scoring weights (normalized to sum to 1.0)."""

    historical_incident_frequency: float = Field(default=0.26, ge=0.0, le=100.0)
    recent_incident_activity: float = Field(default=0.22, ge=0.0, le=100.0)
    sighting_density: float = Field(default=0.16, ge=0.0, le=100.0)
    spatial_proximity_clustering: float = Field(default=0.14, ge=0.0, le=100.0)
    temporal_recurrence: float = Field(default=0.12, ge=0.0, le=100.0)
    settlement_proximity: float = Field(default=0.10, ge=0.0, le=100.0)


class HotspotRunCreateRequest(BaseModel):
    """Trigger parameters for generating a Wildlife Hotspot Prediction run."""

    data_mode: Literal["production", "demo"] = "production"
    grid_type: GridTypeLiteral | None = None
    cell_size_km: float | None = Field(default=None, ge=0.5, le=25.0)
    lookback_days: int | None = Field(default=None, ge=7, le=1825)
    recent_window_days: int | None = Field(default=None, ge=1, le=180)
    forecast_horizon_days: int | None = Field(default=None, ge=1, le=90)
    cluster_eps_km: float | None = Field(default=None, ge=0.5, le=25.0)
    cluster_min_samples: int | None = Field(default=None, ge=2, le=50)
    district: str | None = Field(default=None, max_length=120)
    forest_range: str | None = Field(default=None, max_length=120)
    beat: str | None = Field(default=None, max_length=120)
    species: str | None = Field(default=None, max_length=120)
    reference_time: datetime | None = None
    weights: HotspotWeightsInput | None = None
    run_temporal_validation: bool = True
    async_execution: bool = False
    idempotency_key: str | None = Field(default=None, min_length=3, max_length=128)

    @field_validator("district", "forest_range", "beat", "species", "idempotency_key", mode="before")
    @classmethod
    def _strip_optional(cls, v: Any) -> Any:
        if isinstance(v, str):
            s = v.strip()
            return s or None
        return v


class HotspotFactorExplanation(BaseModel):
    factor_key: str
    label: str
    weight: float
    normalized_value: float
    contribution_points: float
    data_available: bool
    raw_value: str
    explanation: str


class HotspotAnalysisPeriod(BaseModel):
    start: datetime
    end: datetime


class HotspotZoneResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    hotspot_code: str
    cell_key: str
    grid_type: GridTypeLiteral
    cell_size_km: float
    cluster_id: int | None = None
    district: str | None = None
    forest_range: str | None = None
    beat: str | None = None
    dominant_species: str | None = None
    species_breakdown: dict[str, int] = Field(default_factory=dict)
    center_lat: float
    center_lng: float
    polygon_coordinates: list[list[float]] = Field(default_factory=list)
    area_sq_km: float
    incident_count: int = 0
    recent_incident_count: int = 0
    severe_incident_count: int = 0
    sighting_count: int = 0
    recent_sighting_count: int = 0
    spatial_density_per_sq_km: float = 0.0
    historical_hotspot_score: float = Field(ge=0.0, le=100.0)
    historical_hotspot_level: RiskCategoryUpper
    predicted_risk_score: float = Field(ge=0.0, le=100.0)
    risk_category: RiskCategoryUpper
    forecast_mode: Literal["time_series_forecast", "baseline_risk_estimate"]
    forecast_expected_incidents: float | None = None
    temporal_recurrence_ratio: float = 0.0
    nearest_village_name: str | None = None
    nearest_village_distance_km: float | None = None
    analysis_period: HotspotAnalysisPeriod
    main_contributing_factors: list[str] = Field(default_factory=list)
    last_event_at: datetime | None = None
    last_updated: datetime
    is_demo: bool = False


class HotspotZoneDetailResponse(HotspotZoneResponse):
    contributing_factors: list[HotspotFactorExplanation] = Field(default_factory=list)
    scoring_version: str
    weights_assumption_notice: str
    crs: str = "EPSG:4326"


class HotspotExplanationResponse(BaseModel):
    hotspot_id: uuid.UUID
    hotspot_code: str
    run_id: uuid.UUID
    scoring_version: str
    weights_assumption_notice: str
    weights_used: dict[str, float] = Field(default_factory=dict)
    historical_hotspot_score: float
    historical_hotspot_level: RiskCategoryUpper
    predicted_risk_score: float
    risk_category: RiskCategoryUpper
    forecast_mode: Literal["time_series_forecast", "baseline_risk_estimate"]
    forecast_expected_incidents: float | None = None
    separation_note: str
    analysis_period: HotspotAnalysisPeriod
    contributing_factors: list[HotspotFactorExplanation] = Field(default_factory=list)
    main_contributing_factors: list[str] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    last_updated: datetime


class HotspotRunResponse(BaseModel):
    id: uuid.UUID
    idempotency_key: str | None = None
    status: RunStatusLiteral
    progress_percent: int = Field(ge=0, le=100)
    current_stage: str
    error_message: str | None = None
    data_mode: Literal["production", "demo"]
    grid_type: GridTypeLiteral
    cell_size_km: float
    lookback_days: int
    recent_window_days: int
    forecast_horizon_days: int
    cluster_eps_km: float
    cluster_min_samples: int
    district_filter: str | None = None
    forest_range_filter: str | None = None
    beat_filter: str | None = None
    species_filter: str | None = None
    analysis_start_at: datetime
    analysis_end_at: datetime
    reference_time: datetime
    forecast_mode: ForecastModeLiteral
    scoring_version: str
    weights: dict[str, Any] = Field(default_factory=dict)
    input_summary: dict[str, Any] = Field(default_factory=dict)
    validation_metrics: dict[str, Any] | None = None
    hotspot_count: int = 0
    critical_count: int = 0
    high_count: int = 0
    medium_count: int = 0
    low_count: int = 0
    processing_duration_ms: int | None = None
    is_current: bool = False
    triggered_by: str
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class HotspotZonesPageResponse(BaseModel):
    run_id: uuid.UUID | None = None
    run_status: RunStatusLiteral | None = None
    forecast_mode: ForecastModeLiteral | None = None
    scoring_version: str
    crs: str = "EPSG:4326"
    items: list[HotspotZoneResponse] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    total_pages: int


class HotspotRunsPageResponse(BaseModel):
    items: list[HotspotRunResponse] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    total_pages: int


class HotspotTemporalValidationRequest(BaseModel):
    """Parameters for leak-free temporal + spatial backtest validation."""

    cutoff_time: datetime
    train_window_days: int = Field(default=180, ge=14, le=1825)
    eval_window_days: int = Field(default=30, ge=1, le=365)
    recent_window_days: int = Field(default=30, ge=1, le=180)
    grid_type: GridTypeLiteral = "hex"
    cell_size_km: float = Field(default=3.0, ge=0.5, le=25.0)
    cluster_eps_km: float = Field(default=3.5, ge=0.5, le=25.0)
    cluster_min_samples: int = Field(default=2, ge=2, le=50)
    alert_threshold_score: float = Field(default=50.0, ge=0.0, le=100.0)
    district: str | None = Field(default=None, max_length=120)
    forest_range: str | None = Field(default=None, max_length=120)
    species: str | None = Field(default=None, max_length=120)
    data_mode: Literal["production", "demo"] = "production"
    weights: HotspotWeightsInput | None = None


class HotspotValidationMetricsDetail(BaseModel):
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0
    precision: float | None = None
    recall: float | None = None
    f1_score: float | None = None
    false_positive_rate: float | None = None
    spatial_hit_rate: float | None = None
    buffer_spatial_hit_rate: float | None = None
    prediction_accuracy_index: float | None = None


class HotspotTemporalValidationResponse(BaseModel):
    evaluated: bool
    leakage_free_verified: bool = True
    cutoff_time: datetime
    train_window_start: datetime
    train_window_end: datetime
    eval_window_start: datetime
    eval_window_end: datetime
    alert_threshold_score: float
    train_events_count: int = 0
    eval_incidents_count: int = 0
    forecast_mode_evaluated: ForecastModeLiteral | None = None
    spatial_universe_cells: int | None = None
    predicted_hotspot_cells: int | None = None
    actual_incident_cells: int | None = None
    metrics: HotspotValidationMetricsDetail
    reason: str | None = None
