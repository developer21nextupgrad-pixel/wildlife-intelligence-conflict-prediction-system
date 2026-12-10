from __future__ import annotations

from datetime import datetime
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from pydantic import AfterValidator
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import AuthenticatedPrincipal, require_roles
from app.schemas.conflict_prediction import (
    ConflictForecastResponse,
    PatrolRecommendationActionRequest,
    PatrolRecommendationActionResponse,
    PatrolRecommendationsPageResponse,
    RiskZoneDetailResponse,
    RiskZonesPageResponse,
)
from app.services.conflict_prediction_service import (
    generate_conflict_forecast,
    get_predicted_risk_zone_detail,
    list_patrol_recommendations,
    list_predicted_risk_zones,
    record_patrol_recommendation_action,
)
from app.services.spatial_algorithms import validate_horizon_hours

logger = logging.getLogger("wicps.conflict_prediction")
router = APIRouter(prefix="/conflict-prediction", tags=["Conflict Prediction"])

# Pydantic v2 validates Literal[24, 48, 72] without string-to-int coercion, causing URL query
# strings like ?horizon_hours=24 to fail with HTTP 422. Parsing as `int` first and checking
# membership via AfterValidator coerces valid integer query strings while strictly rejecting
# anything other than 24, 48, or 72.
HorizonHoursQuery = Annotated[
    int,
    AfterValidator(validate_horizon_hours),
    Query(description="Forecast horizon in hours (24, 48, or 72)."),
]


@router.get(
    "/forecast",
    response_model=ConflictForecastResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_conflict_forecast(
    response: Response,
    horizon_hours: HorizonHoursQuery = 24,
    division: str | None = Query(default=None),
    district: str | None = Query(default=None),
    species: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    min_risk_score: float = Query(default=0.0, ge=0.0, le=100.0),
    include_overlays: bool = Query(default=True),
    data_mode: Literal["production", "demo"] = Query(
        default="production",
        description="Data scope: 'production' (verified real-world records only) or isolated 'demo' sandbox.",
    ),
    db: Session = Depends(get_db),
) -> ConflictForecastResponse:
    """Returns explainable 24h / 48h / 72h conflict risk forecast from verified WICPS data."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    payload = generate_conflict_forecast(
        db,
        horizon_hours=horizon_hours,
        division=division or district,
        species=species,
        date_from=date_from,
        date_to=date_to,
        min_risk_score=min_risk_score,
        include_overlays=include_overlays,
        data_mode=data_mode,
    )
    return ConflictForecastResponse(**payload)


@router.get(
    "/risk-zones",
    response_model=RiskZonesPageResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_conflict_risk_zones(
    response: Response,
    horizon_hours: HorizonHoursQuery = 24,
    division: str | None = Query(default=None),
    district: str | None = Query(default=None),
    species: str | None = Query(default=None),
    risk_category: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    data_mode: Literal["production", "demo"] = Query(default="production"),
    db: Session = Depends(get_db),
) -> RiskZonesPageResponse:
    """Returns paginated predicted conflict risk zones with contributing factor explanations."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    payload = list_predicted_risk_zones(
        db,
        horizon_hours=horizon_hours,
        division=division or district,
        species=species,
        risk_category=risk_category,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
        data_mode=data_mode,
    )
    return RiskZonesPageResponse(**payload)


@router.get(
    "/risk-zones/{zone_id}",
    response_model=RiskZoneDetailResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_conflict_risk_zone_detail(
    response: Response,
    zone_id: str = Path(..., min_length=2, max_length=120),
    horizon_hours: HorizonHoursQuery = 24,
    division: str | None = Query(default=None),
    district: str | None = Query(default=None),
    species: str | None = Query(default=None),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    data_mode: Literal["production", "demo"] = Query(default="production"),
    db: Session = Depends(get_db),
) -> RiskZoneDetailResponse:
    """Returns detailed evidence, nearby villages/incidents, and 24h/48h/72h comparison for one risk zone."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    payload = get_predicted_risk_zone_detail(
        db,
        zone_id=zone_id,
        horizon_hours=horizon_hours,
        division=division or district,
        species=species,
        date_from=date_from,
        date_to=date_to,
        data_mode=data_mode,
    )
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Predicted risk zone not found for the selected filters.",
        )
    return RiskZoneDetailResponse(**payload)


@router.get(
    "/patrol-recommendations",
    response_model=PatrolRecommendationsPageResponse,
    dependencies=[Depends(require_roles("operator"))],
)
def get_conflict_patrol_recommendations(
    response: Response,
    horizon_hours: HorizonHoursQuery = 24,
    division: str | None = Query(default=None),
    district: str | None = Query(default=None),
    species: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    date_from: datetime | None = Query(default=None),
    date_to: datetime | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    data_mode: Literal["production", "demo"] = Query(default="production"),
    db: Session = Depends(get_db),
) -> PatrolRecommendationsPageResponse:
    """Returns advisory patrol recommendations derived from active conflict risk zones."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    payload = list_patrol_recommendations(
        db,
        horizon_hours=horizon_hours,
        division=division or district,
        species=species,
        status_filter=status_filter,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
        data_mode=data_mode,
    )
    return PatrolRecommendationsPageResponse(**payload)


@router.post(
    "/patrol-recommendations/{recommendation_key}/action",
    response_model=PatrolRecommendationActionResponse,
    status_code=status.HTTP_201_CREATED,
)
def act_on_patrol_recommendation(
    payload: PatrolRecommendationActionRequest,
    recommendation_key: str = Path(..., min_length=3, max_length=160),
    principal: AuthenticatedPrincipal = Depends(require_roles("operator")),
    db: Session = Depends(get_db),
) -> PatrolRecommendationActionResponse:
    """Allows authorized officers to acknowledge or dismiss an advisory patrol recommendation.

    Persists an audit trail in `patrol_recommendation_actions` without creating incidents
    or modifying active Patrol records.
    """
    try:
        record = record_patrol_recommendation_action(
            db,
            recommendation_key=recommendation_key,
            zone_id=payload.zone_id,
            zone_name=payload.zone_name,
            horizon_hours=payload.horizon_hours,
            action=payload.action,
            species=payload.species,
            risk_score=payload.risk_score,
            risk_category=payload.risk_category,
            reason=payload.reason,
            notes=payload.notes,
            principal=principal,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    db.commit()
    db.refresh(record)
    logger.info(
        "Officer %s marked patrol recommendation %s as %s (zone=%s horizon=%sh)",
        principal.audit_label,
        record.recommendation_key,
        record.status,
        record.zone_id,
        record.horizon_hours,
    )
    return PatrolRecommendationActionResponse(
        id=record.id,
        recommendation_key=record.recommendation_key,
        zone_id=record.zone_id,
        zone_name=record.zone_name,
        horizon_hours=record.horizon_hours,  # type: ignore[arg-type]
        status=record.status,  # type: ignore[arg-type]
        reason=record.reason,
        notes=record.notes,
        acted_by=record.acted_by,
        acted_at=record.acted_at,
        patrol_table_modified=False,
        incident_table_modified=False,
    )
