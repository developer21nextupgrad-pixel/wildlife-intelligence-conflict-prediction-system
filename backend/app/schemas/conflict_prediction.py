from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field


# ==============================================================================
# Individual Animal Movement Intelligence Schemas
# ==============================================================================


class MovementObservationItem(BaseModel):
    observation_id: str
    animal_id: str | None = None
    animal_code: str | None = None
    species: str | None = None
    source_type: str
    confidence_category: Literal["confirmed", "provisional", "rejected"]
    review_status: str | None = None
    observed_at: datetime
    latitude: float | None = None
    longitude: float | None = None
    has_valid_coordinates: bool = False
    location_name: str | None = None
    confidence_score: float | None = None
    similarity_score: float | None = None
    reid_decision: str | None = None
    reid_match_id: str | None = None
    camera_name: str | None = None
    video_filename: str | None = None
    track_id: int | None = None
    crop_image_url: str | None = None
    source_media_url: str | None = None
    source_record_id: str | None = None


class MovementTrajectorySegmentResponse(BaseModel):
    from_observation_id: str
    to_observation_id: str
    from_observed_at: datetime
    to_observed_at: datetime
    from_lat: float
    from_lng: float
    to_lat: float
    to_lng: float
    distance_km: float
    elapsed_hours: float
    apparent_displacement_kmh: float | None = None
    label: str
    flags: list[str] = Field(default_factory=list)


class MovementHmmStateStep(BaseModel):
    from_observation_id: str
    to_observation_id: str
    state: str
    distance_km: float
    elapsed_hours: float


class MovementHmmSummaryResponse(BaseModel):
    evaluated: bool
    advisory_only: bool = True
    affects_identity_verification: bool = False
    min_transitions_required: int = 5
    valid_transitions_available: int = 0
    dominant_state: str | None = None
    states: list[MovementHmmStateStep] = Field(default_factory=list)
    note: str


class MovementTimelinePage(BaseModel):
    items: list[MovementObservationItem] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    total_pages: int


class SpatialExtentResponse(BaseModel):
    min_lat: float
    max_lat: float
    min_lng: float
    max_lng: float
    center_lat: float
    center_lng: float


class IndividualAnimalMovementResponse(BaseModel):
    animal_id: str
    animal_code: str
    species: str
    scientific_name: str | None = None
    verification_status: str
    status: str
    profile_image_url: str | None = None
    first_seen_at: datetime | None = None
    last_seen_at: datetime | None = None
    confirmed_observations_count: int = 0
    confirmed_mapped_count: int = 0
    provisional_observations_count: int = 0
    provisional_mapped_count: int = 0
    rejected_or_uncertain_excluded_count: int = 0
    invalid_coordinates_excluded_count: int = 0
    deduplicated_events_count: int = 0
    source_counts: dict[str, int] = Field(default_factory=dict)
    sources: list[str] = Field(default_factory=list)
    route_label: str
    insufficient_observations: bool = True
    total_inferred_displacement_km: float = 0.0
    last_confirmed_observation: MovementObservationItem | None = None
    last_provisional_observation: MovementObservationItem | None = None
    confirmed_points: list[MovementObservationItem] = Field(default_factory=list)
    provisional_points: list[MovementObservationItem] = Field(default_factory=list)
    trajectory_segments: list[MovementTrajectorySegmentResponse] = Field(default_factory=list)
    flagged_anomalies: list[dict[str, Any]] = Field(default_factory=list)
    movement_state_estimate: MovementHmmSummaryResponse
    spatial_extent: SpatialExtentResponse | None = None
    timeline: MovementTimelinePage


class MovementObservationsPageResponse(BaseModel):
    items: list[MovementObservationItem] = Field(default_factory=list)
    total: int
    confirmed_total: int = 0
    provisional_total: int = 0
    deduplicated_count: int = 0
    page: int
    page_size: int
    total_pages: int


# ==============================================================================
# Explainable Human-Wildlife Conflict Prediction Schemas
# ==============================================================================


class ContributingFactorResponse(BaseModel):
    factor_key: str
    label: str
    weight: float
    contribution_points: float
    raw_value: str
    explanation: str


class SupportingEvidenceSummary(BaseModel):
    historical_incidents_count: int = 0
    severe_incidents_count: int = 0
    confirmed_sightings_count: int = 0
    provisional_sightings_count: int = 0
    nearby_villages_count: int = 0
    nearest_village_name: str | None = None
    nearest_village_distance_km: float | None = None
    kde_intensity: float | None = None
    recent_incident_codes: list[str] = Field(default_factory=list)
    recent_animal_codes: list[str] = Field(default_factory=list)


class PredictedRiskZoneResponse(BaseModel):
    zone_id: str
    zone_name: str
    zone_source: Literal["registered_risk_zone", "spatial_grid_estimate"]
    area_precision_note: str
    district: str | None = None
    forest_range: str | None = None
    dominant_species: str | None = None
    species_breakdown: dict[str, int] = Field(default_factory=dict)
    horizon_hours: Literal[24, 48, 72]
    risk_score: float = Field(ge=0.0, le=100.0)
    risk_category: Literal["Low", "Medium", "High", "Critical"]
    is_heuristic_score: bool = True
    calibrated_probability: float | None = None
    provisional_only_capped: bool = False
    center_lat: float
    center_lng: float
    polygon_coordinates: list[list[float]] = Field(default_factory=list)
    contributing_factors: list[ContributingFactorResponse] = Field(default_factory=list)
    supporting_evidence: SupportingEvidenceSummary
    data_freshness: datetime | None = None
    prediction_timestamp: datetime
    scoring_version: str


class ForecastOverlayPoint(BaseModel):
    id: str
    layer: Literal["historical_incident", "confirmed_sighting", "provisional_sighting"]
    species: str
    latitude: float
    longitude: float
    timestamp: datetime
    label: str
    severity_or_status: str | None = None
    location_name: str | None = None


class ConflictForecastSummary(BaseModel):
    total_zones: int = 0
    critical_zones: int = 0
    high_zones: int = 0
    medium_zones: int = 0
    low_zones: int = 0
    total_incidents_evaluated: int = 0
    total_confirmed_sightings_evaluated: int = 0
    total_provisional_sightings_evaluated: int = 0
    deduplicated_signals_count: int = 0


class ForecastDataReadinessInfo(BaseModel):
    data_mode: Literal["production", "demo"] = "production"
    readiness_status: str = "INSUFFICIENT DATA"
    is_production_ready: bool = False
    is_synthetic_demo: bool = False
    data_quality_score: float = 0.0
    verified_incidents_used: int = 0
    verified_sightings_used: int = 0
    excluded_unverified_count: int = 0
    excluded_synthetic_count: int = 0
    excluded_missing_timestamp_count: int = 0
    excluded_future_timestamp_count: int = 0
    warning_message: str | None = None
    blocking_reasons: list[str] = Field(default_factory=list)
    high_critical_alerts_suppressed: bool = False


class ConflictForecastResponse(BaseModel):
    horizon_hours: Literal[24, 48, 72]
    prediction_timestamp: datetime
    scoring_version: str
    is_heuristic_score: bool = True
    calibrated_probability_available: bool = False
    calibration_note: str
    weather_data_available: bool = False
    weather_note: str
    data_freshness: datetime | None = None
    empty_state_reason: str | None = None
    data_readiness: ForecastDataReadinessInfo | None = None
    summary: ConflictForecastSummary
    risk_zones: list[PredictedRiskZoneResponse] = Field(default_factory=list)
    overlays: list[ForecastOverlayPoint] = Field(default_factory=list)


class RiskZonesPageResponse(BaseModel):
    horizon_hours: Literal[24, 48, 72]
    prediction_timestamp: datetime
    scoring_version: str
    is_heuristic_score: bool = True
    weather_data_available: bool = False
    items: list[PredictedRiskZoneResponse] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    total_pages: int


class RiskZoneDetailResponse(BaseModel):
    zone: PredictedRiskZoneResponse
    nearby_incidents: list[dict[str, Any]] = Field(default_factory=list)
    nearby_confirmed_sightings: list[dict[str, Any]] = Field(default_factory=list)
    nearby_provisional_sightings: list[dict[str, Any]] = Field(default_factory=list)
    nearby_villages: list[dict[str, Any]] = Field(default_factory=list)
    horizon_comparison: list[dict[str, Any]] = Field(default_factory=list)
    weather_data_available: bool = False
    weather_note: str


class PatrolRecommendationAuditEntry(BaseModel):
    id: uuid.UUID
    status: Literal["acknowledged", "dismissed"]
    reason: str | None = None
    notes: str | None = None
    acted_by: str
    acted_at: datetime


class PatrolRecommendationItem(BaseModel):
    recommendation_key: str
    zone_id: str
    zone_name: str
    district: str | None = None
    forest_range: str | None = None
    horizon_hours: Literal[24, 48, 72]
    priority: Literal["Critical", "High", "Medium", "Low"]
    risk_score: float
    risk_category: Literal["Low", "Medium", "High", "Critical"]
    dominant_species: str | None = None
    center_lat: float
    center_lng: float
    recommended_window: str
    rationale: str
    supporting_evidence: SupportingEvidenceSummary
    advisory_notice: str
    status: Literal["pending", "acknowledged", "dismissed"] = "pending"
    acted_by: str | None = None
    acted_at: datetime | None = None
    action_reason: str | None = None
    action_notes: str | None = None
    action_history: list[PatrolRecommendationAuditEntry] = Field(default_factory=list)


class PatrolRecommendationsPageResponse(BaseModel):
    horizon_hours: Literal[24, 48, 72]
    prediction_timestamp: datetime
    scoring_version: str
    advisory_notice: str
    items: list[PatrolRecommendationItem] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    total_pages: int


class PatrolRecommendationActionRequest(BaseModel):
    action: Literal["acknowledge", "dismiss"]
    zone_id: str = Field(min_length=1, max_length=120)
    zone_name: str = Field(min_length=1, max_length=200)
    horizon_hours: Literal[24, 48, 72] = 24
    species: str | None = Field(default=None, max_length=120)
    risk_score: float = Field(default=0.0, ge=0.0, le=100.0)
    risk_category: Literal["Low", "Medium", "High", "Critical"] = "Medium"
    reason: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=1000)


class PatrolRecommendationActionResponse(BaseModel):
    id: uuid.UUID
    recommendation_key: str
    zone_id: str
    zone_name: str
    horizon_hours: Literal[24, 48, 72]
    status: Literal["acknowledged", "dismissed"]
    reason: str | None = None
    notes: str | None = None
    acted_by: str
    acted_at: datetime
    patrol_table_modified: bool = False
    incident_table_modified: bool = False
