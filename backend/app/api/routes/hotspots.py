"""FastAPI routes for the Phase 2 Wildlife Hotspot Prediction Engine.

Endpoints (mounted at ``/api/v1/hotspots``):
- ``POST /runs``: Generate a new hotspot analysis & prediction run (sync or background worker, retry-safe via ``idempotency_key``). Requires ``reviewer``+ role.
- ``GET /runs``: List historical hotspot prediction runs (paginated). Requires ``operator``+ role.
- ``GET /runs/{run_id}``: Check prediction-generation status, progress, data audit, and temporal validation results. Requires ``operator``+ role.
- ``POST /runs/{run_id}/retry``: Safely retry a failed prediction run. Requires ``reviewer``+ role.
- ``GET /zones``: Retrieve current (or run-specific) hotspot zones with district/range/beat/species/risk/date filtering and pagination. Requires ``operator``+ role.
- ``GET /zones/geojson``: Retrieve frontend-compatible RFC 7946 EPSG:4326 GeoJSON FeatureCollection of hotspot zones. Requires ``operator``+ role.
- ``GET /zones/{hotspot_id}``: Retrieve individual hotspot zone details. Requires ``operator``+ role.
- ``GET /zones/{hotspot_id}/explanation``: Retrieve full explainable risk-score factor breakdown, weights & assumptions, and historical vs. future-risk separation. Requires ``operator``+ role.
- ``POST /validate``: Run leak-free temporal + spatial backtest validation on persisted records. Requires ``operator``+ role.
"""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import AuthenticatedPrincipal, require_roles
from app.models import HotspotAnalysisRun, HotspotZone
from app.schemas.common import GeoJSONFeatureCollection
from app.schemas.hotspot import (
    HotspotAnalysisPeriod,
    HotspotExplanationResponse,
    HotspotFactorExplanation,
    HotspotRunCreateRequest,
    HotspotRunResponse,
    HotspotRunsPageResponse,
    HotspotTemporalValidationRequest,
    HotspotTemporalValidationResponse,
    HotspotZoneDetailResponse,
    HotspotZoneResponse,
    HotspotZonesPageResponse,
)
from app.services.filters import paginate_select
from app.services.hotspot_algorithms import (
    HOTSPOT_SCORING_VERSION,
    WEIGHTS_ASSUMPTION_NOTICE,
)
from app.services.hotspot_prediction_service import (
    HISTORICAL_VS_FUTURE_SEPARATION_NOTE,
    HotspotWorkerManager,
    create_hotspot_analysis_run,
    execute_hotspot_analysis_run,
    get_hotspot_worker_manager,
    hotspot_zone_to_geojson,
    query_hotspot_zones,
    run_temporal_backtest_from_db,
)

logger = logging.getLogger("wicps.hotspots.api")
router = APIRouter(prefix="/hotspots", tags=["Wildlife Hotspot Prediction"])


def _get_worker_dep(settings: Settings = Depends(get_settings)) -> HotspotWorkerManager:
    return get_hotspot_worker_manager(settings)


def _serialize_run(run: HotspotAnalysisRun) -> HotspotRunResponse:
    return HotspotRunResponse(
        id=run.id,
        idempotency_key=run.idempotency_key,
        status=run.status,  # type: ignore[arg-type]
        progress_percent=run.progress_percent,
        current_stage=run.current_stage,
        error_message=run.error_message,
        data_mode=run.data_mode,  # type: ignore[arg-type]
        grid_type=run.grid_type,  # type: ignore[arg-type]
        cell_size_km=run.cell_size_km,
        lookback_days=run.lookback_days,
        recent_window_days=run.recent_window_days,
        forecast_horizon_days=run.forecast_horizon_days,
        cluster_eps_km=run.cluster_eps_km,
        cluster_min_samples=run.cluster_min_samples,
        district_filter=run.district_filter,
        forest_range_filter=run.forest_range_filter,
        beat_filter=run.beat_filter,
        species_filter=run.species_filter,
        analysis_start_at=run.analysis_start_at,
        analysis_end_at=run.analysis_end_at,
        reference_time=run.reference_time,
        forecast_mode=run.forecast_mode,  # type: ignore[arg-type]
        scoring_version=run.scoring_version,
        weights=dict(run.weights_json or {}),
        input_summary=dict(run.input_summary_json or {}),
        validation_metrics=run.validation_metrics_json,
        hotspot_count=run.hotspot_count,
        critical_count=run.critical_count,
        high_count=run.high_count,
        medium_count=run.medium_count,
        low_count=run.low_count,
        processing_duration_ms=run.processing_duration_ms,
        is_current=run.is_current,
        triggered_by=run.triggered_by,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def _serialize_zone(zone: HotspotZone) -> HotspotZoneResponse:
    return HotspotZoneResponse(
        id=zone.id,
        run_id=zone.run_id,
        hotspot_code=zone.hotspot_code,
        cell_key=zone.cell_key,
        grid_type=zone.grid_type,  # type: ignore[arg-type]
        cell_size_km=zone.cell_size_km,
        cluster_id=zone.cluster_id,
        district=zone.district,
        forest_range=zone.forest_range,
        beat=zone.beat,
        dominant_species=zone.dominant_species,
        species_breakdown=dict(zone.species_breakdown_json or {}),
        center_lat=zone.center_lat,
        center_lng=zone.center_lng,
        polygon_coordinates=list(zone.polygon_coordinates or []),
        area_sq_km=zone.area_sq_km,
        incident_count=zone.incident_count,
        recent_incident_count=zone.recent_incident_count,
        severe_incident_count=zone.severe_incident_count,
        sighting_count=zone.sighting_count,
        recent_sighting_count=zone.recent_sighting_count,
        spatial_density_per_sq_km=zone.spatial_density_per_sq_km,
        historical_hotspot_score=zone.historical_hotspot_score,
        historical_hotspot_level=zone.historical_hotspot_level,  # type: ignore[arg-type]
        predicted_risk_score=zone.predicted_risk_score,
        risk_category=zone.risk_category,  # type: ignore[arg-type]
        forecast_mode=zone.forecast_mode,  # type: ignore[arg-type]
        forecast_expected_incidents=zone.forecast_expected_incidents,
        temporal_recurrence_ratio=zone.temporal_recurrence_ratio,
        nearest_village_name=zone.nearest_village_name,
        nearest_village_distance_km=zone.nearest_village_distance_km,
        analysis_period=HotspotAnalysisPeriod(
            start=zone.analysis_start_at,
            end=zone.analysis_end_at,
        ),
        main_contributing_factors=list(zone.main_contributing_factors_json or []),
        last_event_at=zone.last_event_at,
        last_updated=zone.updated_at,
        is_demo=zone.is_demo,
    )


@router.post(
    "/runs",
    response_model=HotspotRunResponse,
    status_code=status.HTTP_201_CREATED,
)
def trigger_hotspot_analysis_run(
    payload: HotspotRunCreateRequest,
    response: Response,
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    settings: Settings = Depends(get_settings),
    worker: HotspotWorkerManager = Depends(_get_worker_dep),
    db: Session = Depends(get_db),
) -> HotspotRunResponse:
    """Generates a new Wildlife Hotspot Prediction analysis run (sync or background job)."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    weights_dict = payload.weights.model_dump() if payload.weights is not None else None

    try:
        run, should_execute = create_hotspot_analysis_run(
            db,
            principal=principal,
            settings=settings,
            data_mode=payload.data_mode,
            grid_type=payload.grid_type,
            cell_size_km=payload.cell_size_km,
            lookback_days=payload.lookback_days,
            recent_window_days=payload.recent_window_days,
            forecast_horizon_days=payload.forecast_horizon_days,
            cluster_eps_km=payload.cluster_eps_km,
            cluster_min_samples=payload.cluster_min_samples,
            district=payload.district,
            forest_range=payload.forest_range,
            beat=payload.beat,
            species=payload.species,
            reference_time=payload.reference_time,
            weights=weights_dict,
            idempotency_key=payload.idempotency_key,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    if not should_execute:
        response.status_code = status.HTTP_200_OK
        return _serialize_run(run)

    if payload.async_execution:
        db.commit()
        db.refresh(run)
        worker.submit_run(
            run.id,
            run_temporal_validation=payload.run_temporal_validation,
        )
        response.status_code = status.HTTP_202_ACCEPTED
        logger.info(
            "Queued async hotspot analysis run=%s by %s (mode=%s grid=%s)",
            run.id,
            principal.audit_label,
            run.data_mode,
            run.grid_type,
        )
        return _serialize_run(run)

    execute_hotspot_analysis_run(
        db,
        run.id,
        run_temporal_validation=payload.run_temporal_validation,
    )
    db.commit()
    db.refresh(run)
    return _serialize_run(run)


@router.get(
    "/runs",
    response_model=HotspotRunsPageResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def list_hotspot_runs(
    response: Response,
    data_mode: Literal["production", "demo"] | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> HotspotRunsPageResponse:
    """Lists recent hotspot analysis runs with status and summary metadata."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    stmt = select(HotspotAnalysisRun)
    if data_mode is not None:
        stmt = stmt.where(HotspotAnalysisRun.data_mode == data_mode)
    if status_filter and status_filter != "All":
        stmt = stmt.where(HotspotAnalysisRun.status == status_filter.strip().lower())
    stmt = stmt.order_by(HotspotAnalysisRun.created_at.desc())
    items, total, cur_page, cur_size, total_pages = paginate_select(db, stmt, page, page_size)
    return HotspotRunsPageResponse(
        items=[_serialize_run(r) for r in items],
        total=total,
        page=cur_page,
        page_size=cur_size,
        total_pages=total_pages,
    )


@router.get(
    "/runs/{run_id}",
    response_model=HotspotRunResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_hotspot_run_status(
    response: Response,
    run_id: uuid.UUID = Path(...),
    db: Session = Depends(get_db),
) -> HotspotRunResponse:
    """Returns prediction-generation status, progress, data audit, and validation metrics."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    run = db.get(HotspotAnalysisRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Hotspot analysis run not found.",
        )
    return _serialize_run(run)


@router.post(
    "/runs/{run_id}/retry",
    response_model=HotspotRunResponse,
)
def retry_failed_hotspot_run(
    response: Response,
    run_id: uuid.UUID = Path(...),
    async_execution: bool = Query(default=False),
    run_temporal_validation: bool = Query(default=True),
    principal: AuthenticatedPrincipal = Depends(require_roles("reviewer")),
    worker: HotspotWorkerManager = Depends(_get_worker_dep),
    db: Session = Depends(get_db),
) -> HotspotRunResponse:
    """Safely retries a failed hotspot analysis run without duplicating records."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    run = db.get(HotspotAnalysisRun, run_id)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Hotspot analysis run not found.",
        )
    if run.status != "failed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only failed hotspot runs can be retried (current status: '{run.status}').",
        )

    run.status = "queued"
    run.progress_percent = 0
    run.current_stage = "queued_retry"
    run.error_message = None
    run.started_at = None
    run.completed_at = None
    run.triggered_by = principal.audit_label
    run.triggered_by_user_id = principal.user_id

    if async_execution:
        db.commit()
        db.refresh(run)
        worker.submit_run(run.id, run_temporal_validation=run_temporal_validation)
        response.status_code = status.HTTP_202_ACCEPTED
        return _serialize_run(run)

    execute_hotspot_analysis_run(db, run.id, run_temporal_validation=run_temporal_validation)
    db.commit()
    db.refresh(run)
    return _serialize_run(run)


@router.get(
    "/zones",
    response_model=HotspotZonesPageResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def list_hotspot_zones(
    response: Response,
    run_id: uuid.UUID | None = Query(default=None),
    data_mode: Literal["production", "demo"] = Query(default="production"),
    district: str | None = Query(default=None),
    forest_range: str | None = Query(default=None, alias="range"),
    forest_range_alt: str | None = Query(default=None, alias="forest_range"),
    beat: str | None = Query(default=None),
    species: str | None = Query(default=None),
    risk_category: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> HotspotZonesPageResponse:
    """Retrieves current or run-specific hotspot zones filtered by district, range, beat, and date."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    eff_range = forest_range or forest_range_alt
    if risk_category and risk_category != "All":
        if risk_category.strip().upper() not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="risk_category must be one of LOW, MEDIUM, HIGH, CRITICAL.",
            )

    run, items, total, cur_page, cur_size, total_pages = query_hotspot_zones(
        db,
        run_id=run_id,
        data_mode=data_mode,
        district=district,
        forest_range=eff_range,
        beat=beat,
        species=species,
        risk_category=risk_category,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
    return HotspotZonesPageResponse(
        run_id=run.id if run else None,
        run_status=run.status if run else None,  # type: ignore[arg-type]
        forecast_mode=run.forecast_mode if run else None,  # type: ignore[arg-type]
        scoring_version=run.scoring_version if run else HOTSPOT_SCORING_VERSION,
        crs="EPSG:4326",
        items=[_serialize_zone(z) for z in items],
        total=total,
        page=cur_page,
        page_size=cur_size,
        total_pages=total_pages,
    )


@router.get(
    "/zones/geojson",
    response_model=GeoJSONFeatureCollection,
    dependencies=[Depends(require_roles("operator"))],
)
def get_hotspot_zones_geojson(
    response: Response,
    run_id: uuid.UUID | None = Query(default=None),
    data_mode: Literal["production", "demo"] = Query(default="production"),
    district: str | None = Query(default=None),
    forest_range: str | None = Query(default=None, alias="range"),
    forest_range_alt: str | None = Query(default=None, alias="forest_range"),
    beat: str | None = Query(default=None),
    species: str | None = Query(default=None),
    risk_category: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    db: Session = Depends(get_db),
) -> GeoJSONFeatureCollection:
    """Returns frontend-compatible EPSG:4326 GeoJSON FeatureCollection for active hotspot zones."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    eff_range = forest_range or forest_range_alt
    if risk_category and risk_category != "All":
        if risk_category.strip().upper() not in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="risk_category must be one of LOW, MEDIUM, HIGH, CRITICAL.",
            )

    _run, items, _total, _p, _ps, _tp = query_hotspot_zones(
        db,
        run_id=run_id,
        data_mode=data_mode,
        district=district,
        forest_range=eff_range,
        beat=beat,
        species=species,
        risk_category=risk_category,
        date_from=date_from,
        date_to=date_to,
        page=1,
        page_size=limit,
    )
    features = [hotspot_zone_to_geojson(z) for z in items]
    return GeoJSONFeatureCollection(crs="EPSG:4326", count=len(features), features=features)


@router.get(
    "/zones/{hotspot_id}",
    response_model=HotspotZoneDetailResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_hotspot_zone_detail(
    response: Response,
    hotspot_id: uuid.UUID = Path(...),
    db: Session = Depends(get_db),
) -> HotspotZoneDetailResponse:
    """Retrieves full geospatial and scoring details for a single persisted hotspot zone."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    zone = db.get(HotspotZone, hotspot_id)
    if zone is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Hotspot zone not found.",
        )
    run = db.get(HotspotAnalysisRun, zone.run_id)
    base = _serialize_zone(zone)
    factors = [
        HotspotFactorExplanation(**f)
        for f in (zone.contributing_factors_json or [])
        if isinstance(f, dict)
    ]
    return HotspotZoneDetailResponse(
        **base.model_dump(),
        contributing_factors=factors,
        scoring_version=run.scoring_version if run else HOTSPOT_SCORING_VERSION,
        weights_assumption_notice=(
            (run.weights_json or {}).get("assumption_notice")
            if run and isinstance(run.weights_json, dict)
            else None
        )
        or WEIGHTS_ASSUMPTION_NOTICE,
        crs="EPSG:4326",
    )


@router.get(
    "/zones/{hotspot_id}/explanation",
    response_model=HotspotExplanationResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_hotspot_zone_explanation(
    response: Response,
    hotspot_id: uuid.UUID = Path(...),
    db: Session = Depends(get_db),
) -> HotspotExplanationResponse:
    """Retrieves explainable risk-score factor breakdown, weights, and missing-input audit."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    zone = db.get(HotspotZone, hotspot_id)
    if zone is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Hotspot zone not found.",
        )
    run = db.get(HotspotAnalysisRun, zone.run_id)
    weights_used = (
        dict((run.weights_json or {}).get("values") or {})
        if run and isinstance(run.weights_json, dict)
        else {}
    )
    missing_inputs = (
        list((run.input_summary_json or {}).get("missing_inputs") or [])
        if run and isinstance(run.input_summary_json, dict)
        else []
    )
    factors = [
        HotspotFactorExplanation(**f)
        for f in (zone.contributing_factors_json or [])
        if isinstance(f, dict)
    ]
    return HotspotExplanationResponse(
        hotspot_id=zone.id,
        hotspot_code=zone.hotspot_code,
        run_id=zone.run_id,
        scoring_version=run.scoring_version if run else HOTSPOT_SCORING_VERSION,
        weights_assumption_notice=WEIGHTS_ASSUMPTION_NOTICE,
        weights_used=weights_used,
        historical_hotspot_score=zone.historical_hotspot_score,
        historical_hotspot_level=zone.historical_hotspot_level,  # type: ignore[arg-type]
        predicted_risk_score=zone.predicted_risk_score,
        risk_category=zone.risk_category,  # type: ignore[arg-type]
        forecast_mode=zone.forecast_mode,  # type: ignore[arg-type]
        forecast_expected_incidents=zone.forecast_expected_incidents,
        separation_note=HISTORICAL_VS_FUTURE_SEPARATION_NOTE,
        analysis_period=HotspotAnalysisPeriod(
            start=zone.analysis_start_at,
            end=zone.analysis_end_at,
        ),
        contributing_factors=factors,
        main_contributing_factors=list(zone.main_contributing_factors_json or []),
        missing_inputs=missing_inputs,
        last_updated=zone.updated_at,
    )


@router.post(
    "/validate",
    response_model=HotspotTemporalValidationResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def validate_hotspot_predictions_temporally(
    payload: HotspotTemporalValidationRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> HotspotTemporalValidationResponse:
    """Runs leak-free temporal + spatial backtesting over persisted verified records."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    weights_dict = payload.weights.model_dump() if payload.weights is not None else None
    try:
        result = run_temporal_backtest_from_db(
            db,
            cutoff_time=payload.cutoff_time,
            train_window_days=payload.train_window_days,
            eval_window_days=payload.eval_window_days,
            recent_window_days=payload.recent_window_days,
            grid_type=payload.grid_type,
            cell_size_km=payload.cell_size_km,
            cluster_eps_km=payload.cluster_eps_km,
            cluster_min_samples=payload.cluster_min_samples,
            alert_threshold_score=payload.alert_threshold_score,
            district=payload.district,
            forest_range=payload.forest_range,
            species=payload.species,
            data_mode=payload.data_mode,
            weights=weights_dict,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    return HotspotTemporalValidationResponse(**result)
