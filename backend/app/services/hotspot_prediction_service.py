"""Database-backed Wildlife Hotspot Prediction Engine & Background Job Service.

Reuses existing WICPS infrastructure:
- ``app.core.database.SessionLocal`` and ``is_postgres_backend``
- ``app.services.spatial.make_polygon_geom``
- ``app.services.spatial_analysis_service.cluster_incident_hotspots`` (PostGIS ST_ClusterDBSCAN on PostgreSQL)
- ``app.services.data_readiness_service.compute_data_readiness_summary``
- ``app.services.hotspot_algorithms`` for pure metric hex/square gridding, explainable
  scoring, EWMA vs baseline separation, and zero-leakage temporal validation.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
import threading
import time
from typing import Any, Mapping
import uuid

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import SessionLocal, is_postgres_backend
from app.core.security import AuthenticatedPrincipal
from app.models import HotspotAnalysisRun, HotspotZone, Incident, Sighting, Village
from app.schemas.common import GeoJSONFeature, GeoJSONGeometry
from app.services.data_readiness_service import compute_data_readiness_summary
from app.services.filters import paginate_select
from app.services.hotspot_algorithms import (
    HOTSPOT_SCORING_VERSION,
    WEIGHTS_ASSUMPTION_NOTICE,
    HotspotEvent,
    SettlementPoint,
    compute_hotspot_grid_analysis,
    evaluate_hotspot_temporal_validation,
    normalize_hotspot_weights,
    polygon_lat_lng_to_geojson_ring,
    validate_and_preprocess_events,
)
from app.services.spatial import make_polygon_geom
from app.services.spatial_algorithms import ensure_utc, is_valid_coordinate
from app.services.spatial_analysis_service import cluster_incident_hotspots

logger = logging.getLogger("wicps.hotspot_prediction")

MISSING_DATASETS_AUDIT: list[str] = [
    "Forest boundary polygons (dedicated forest_boundaries GIS layer not present in schema).",
    "Human infrastructure GIS layers (roads, railways, canals, waterholes not present in schema).",
    "Weather and environmental telemetry (rainfall, temperature, NDVI, crop phenology not configured).",
    "Dedicated forest beat boundary polygons (beat filtering falls back to forest_range / village / location text).",
]

HISTORICAL_VS_FUTURE_SEPARATION_NOTE = (
    "Historical hotspot detection (historical_hotspot_score) reflects strictly observed past "
    "density, clustering, and recurrence over the analysis window. Future-risk estimation "
    "(predicted_risk_score) uses damped EWMA time-series rate projection only when longitudinal "
    "history criteria (>=12 verified incidents across >=42 days and >=6 active weeks) are met; "
    "otherwise it is explicitly labeled 'baseline_risk_estimate'."
)


def default_weights_from_settings(settings: Settings) -> dict[str, float]:
    return normalize_hotspot_weights(
        {
            "historical_incident_frequency": settings.hotspot_weight_historical_frequency,
            "recent_incident_activity": settings.hotspot_weight_recent_activity,
            "sighting_density": settings.hotspot_weight_sighting_density,
            "spatial_proximity_clustering": settings.hotspot_weight_spatial_proximity,
            "temporal_recurrence": settings.hotspot_weight_temporal_recurrence,
            "settlement_proximity": settings.hotspot_weight_settlement_proximity,
        }
    )


def _extract_beat_from_raw(raw_json: Any, fallback: str | None = None) -> str | None:
    if isinstance(raw_json, Mapping):
        for key in ("beat", "forest_beat", "beat_name"):
            val = raw_json.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return fallback.strip() if fallback and fallback.strip() else None


def _load_scoped_db_inputs(
    db: Session,
    *,
    data_mode: str,
    window_start: datetime,
    window_end: datetime,
    district: str | None = None,
    forest_range: str | None = None,
    beat: str | None = None,
    species: str | None = None,
    max_records_per_table: int = 5000,
) -> dict[str, Any]:
    """Queries bounded, database-filtered records without loading entire historical tables."""
    is_demo_mode = str(data_mode or "").strip().lower() == "demo"

    # 1. Incidents bounded by date window, verification status, valid coordinates, and admin filters
    inc_stmt = select(Incident).where(
        Incident.is_demo.is_(is_demo_mode),
        Incident.date_time >= window_start,
        Incident.date_time <= window_end,
        Incident.latitude >= -90.0,
        Incident.latitude <= 90.0,
        Incident.longitude >= -180.0,
        Incident.longitude <= 180.0,
    )
    if not is_demo_mode:
        inc_stmt = inc_stmt.where(
            Incident.verification_status == "VERIFIED",
            Incident.gps_valid.is_(True),
        )
    if district and district != "All":
        inc_stmt = inc_stmt.where(Incident.district.ilike(f"%{district.strip()}%"))
    if forest_range and forest_range != "All":
        inc_stmt = inc_stmt.where(Incident.forest_range.ilike(f"%{forest_range.strip()}%"))
    if beat and beat != "All":
        b_q = f"%{beat.strip()}%"
        inc_stmt = inc_stmt.where(
            or_(
                Incident.village.ilike(b_q),
                Incident.forest_range.ilike(b_q),
            )
        )
    if species and species != "All":
        inc_stmt = inc_stmt.where(Incident.species.ilike(f"%{species.strip()}%"))

    incidents = list(
        db.execute(
            inc_stmt.order_by(Incident.date_time.desc()).limit(max_records_per_table)
        )
        .scalars()
        .all()
    )

    # 2. Sightings bounded by date window, verification status, and admin filters
    sight_stmt = select(Sighting).where(
        Sighting.is_demo.is_(is_demo_mode),
        Sighting.timestamp >= window_start,
        Sighting.timestamp <= window_end,
        Sighting.latitude >= -90.0,
        Sighting.latitude <= 90.0,
        Sighting.longitude >= -180.0,
        Sighting.longitude <= 180.0,
    )
    if not is_demo_mode:
        sight_stmt = sight_stmt.where(
            Sighting.verification_status == "VERIFIED",
            Sighting.gps_valid.is_(True),
        )
    if district and district != "All":
        sight_stmt = sight_stmt.where(Sighting.district.ilike(f"%{district.strip()}%"))
    if forest_range and forest_range != "All":
        sight_stmt = sight_stmt.where(
            Sighting.forest_range.ilike(f"%{forest_range.strip()}%")
        )
    if beat and beat != "All":
        b_q = f"%{beat.strip()}%"
        sight_stmt = sight_stmt.where(
            or_(
                Sighting.location_name.ilike(b_q),
                Sighting.forest_range.ilike(b_q),
            )
        )
    if species and species != "All":
        sight_stmt = sight_stmt.where(Sighting.species.ilike(f"%{species.strip()}%"))

    sightings = list(
        db.execute(
            sight_stmt.order_by(Sighting.timestamp.desc()).limit(max_records_per_table)
        )
        .scalars()
        .all()
    )

    # 3. Villages / human settlements (bounded)
    v_stmt = select(Village).where(Village.is_demo.is_(is_demo_mode))
    if district and district != "All":
        v_stmt = v_stmt.where(Village.district.ilike(f"%{district.strip()}%"))
    if forest_range and forest_range != "All":
        v_stmt = v_stmt.where(Village.forest_range.ilike(f"%{forest_range.strip()}%"))
    villages = list(db.execute(v_stmt.limit(2000)).scalars().all())

    raw_events: list[dict[str, Any]] = []
    for inc in incidents:
        raw_events.append(
            {
                "event_id": str(inc.id),
                "event_type": "incident",
                "timestamp": inc.date_time,
                "latitude": inc.latitude,
                "longitude": inc.longitude,
                "species": inc.species,
                "severity": inc.severity,
                "district": inc.district,
                "forest_range": inc.forest_range,
                "beat": _extract_beat_from_raw(inc.raw_record_json, inc.village),
                "location_name": inc.village,
                "dedup_key": f"inc:{inc.incident_code}",
            }
        )

    for sight in sightings:
        raw_events.append(
            {
                "event_id": str(sight.id),
                "event_type": "sighting",
                "timestamp": sight.timestamp,
                "latitude": sight.latitude,
                "longitude": sight.longitude,
                "species": sight.species,
                "severity": "Verified" if sight.verified_by_forest_guard else "Observed",
                "district": sight.district,
                "forest_range": sight.forest_range,
                "beat": _extract_beat_from_raw(sight.raw_record_json, sight.location_name),
                "location_name": sight.location_name,
                "dedup_key": sight.external_ref_key or f"sight:{sight.sighting_code}",
            }
        )

    settlements = [
        SettlementPoint(
            settlement_id=str(v.id),
            name=v.name,
            latitude=float(v.latitude),
            longitude=float(v.longitude),
            district=v.district,
            forest_range=v.forest_range,
            forest_distance_km=float(v.forest_distance_km)
            if v.forest_distance_km is not None
            else None,
        )
        for v in villages
        if is_valid_coordinate(v.latitude, v.longitude)
    ]

    return {
        "incidents": incidents,
        "sightings": sightings,
        "villages": villages,
        "raw_events": raw_events,
        "settlements": settlements,
    }


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(item) for item in obj]
    return obj


def create_hotspot_analysis_run(
    db: Session,
    *,
    principal: AuthenticatedPrincipal,
    settings: Settings | None = None,
    data_mode: str = "production",
    grid_type: str | None = None,
    cell_size_km: float | None = None,
    lookback_days: int | None = None,
    recent_window_days: int | None = None,
    forecast_horizon_days: int | None = None,
    cluster_eps_km: float | None = None,
    cluster_min_samples: int | None = None,
    district: str | None = None,
    forest_range: str | None = None,
    beat: str | None = None,
    species: str | None = None,
    reference_time: datetime | None = None,
    weights: Mapping[str, float] | None = None,
    idempotency_key: str | None = None,
) -> tuple[HotspotAnalysisRun, bool]:
    """Creates a persisted HotspotAnalysisRun safely (idempotent on ``idempotency_key``).

    Returns ``(run, should_execute)``. If an existing non-failed run matches
    ``idempotency_key``, returns ``(existing_run, False)`` so retries never duplicate work.
    """
    cfg = settings or get_settings()
    norm_mode = "demo" if str(data_mode or "").strip().lower() == "demo" else "production"
    eff_grid = (grid_type or cfg.hotspot_default_grid_type or "hex").strip().lower()
    if eff_grid not in ("hex", "square"):
        raise ValueError("grid_type must be 'hex' or 'square'.")

    eff_cell_km = float(cell_size_km if cell_size_km is not None else cfg.hotspot_default_cell_size_km)
    eff_lookback = int(lookback_days if lookback_days is not None else cfg.hotspot_default_lookback_days)
    eff_recent = int(
        recent_window_days if recent_window_days is not None else cfg.hotspot_default_recent_window_days
    )
    eff_horizon = int(
        forecast_horizon_days
        if forecast_horizon_days is not None
        else cfg.hotspot_default_forecast_horizon_days
    )
    eff_eps = float(cluster_eps_km if cluster_eps_km is not None else cfg.hotspot_default_cluster_eps_km)
    eff_min_samples = int(
        cluster_min_samples
        if cluster_min_samples is not None
        else cfg.hotspot_default_cluster_min_samples
    )

    eff_weights = (
        normalize_hotspot_weights(weights)
        if weights is not None
        else default_weights_from_settings(cfg)
    )
    ref_dt = ensure_utc(reference_time) or datetime.now(timezone.utc)
    start_dt = ref_dt - timedelta(days=eff_lookback)

    clean_idem = idempotency_key.strip()[:128] if idempotency_key and idempotency_key.strip() else None
    if clean_idem:
        existing = db.execute(
            select(HotspotAnalysisRun).where(
                HotspotAnalysisRun.idempotency_key == clean_idem
            )
        ).scalar_one_or_none()
        if existing is not None:
            if existing.status in {"queued", "running", "completed"}:
                return existing, False
            # Previously failed run -> reset cleanly for safe retry
            existing.status = "queued"
            existing.progress_percent = 0
            existing.current_stage = "queued_retry"
            existing.error_message = None
            existing.completed_at = None
            existing.started_at = None
            db.flush()
            return existing, True

    run = HotspotAnalysisRun(
        idempotency_key=clean_idem,
        status="queued",
        progress_percent=0,
        current_stage="queued",
        data_mode=norm_mode,
        grid_type=eff_grid,
        cell_size_km=eff_cell_km,
        lookback_days=eff_lookback,
        recent_window_days=eff_recent,
        forecast_horizon_days=eff_horizon,
        cluster_eps_km=eff_eps,
        cluster_min_samples=eff_min_samples,
        district_filter=district,
        forest_range_filter=forest_range,
        beat_filter=beat,
        species_filter=species,
        analysis_start_at=start_dt,
        analysis_end_at=ref_dt,
        reference_time=ref_dt,
        forecast_mode="insufficient_data",
        scoring_version=HOTSPOT_SCORING_VERSION,
        weights_json={
            "values": eff_weights,
            "calibrated": False,
            "assumption_notice": WEIGHTS_ASSUMPTION_NOTICE,
        },
        input_summary_json={},
        validation_metrics_json=None,
        is_demo=(norm_mode == "demo"),
        triggered_by=principal.audit_label,
        triggered_by_user_id=principal.user_id,
    )
    db.add(run)
    db.flush()
    return run, True


def execute_hotspot_analysis_run(
    db: Session,
    run_id: uuid.UUID,
    *,
    run_temporal_validation: bool = True,
) -> HotspotAnalysisRun:
    """Executes one HotspotAnalysisRun inside the provided Session and persists zones atomically."""
    started_perf = time.perf_counter()
    run = db.get(HotspotAnalysisRun, run_id)
    if run is None:
        raise ValueError(f"HotspotAnalysisRun {run_id} not found.")

    try:
        run.status = "running"
        run.progress_percent = 10
        run.current_stage = "loading_spatial_inputs"
        run.error_message = None
        run.started_at = datetime.now(timezone.utc)
        db.flush()

        readiness = compute_data_readiness_summary(db)
        loaded = _load_scoped_db_inputs(
            db,
            data_mode=run.data_mode,
            window_start=run.analysis_start_at,
            window_end=run.analysis_end_at,
            district=run.district_filter,
            forest_range=run.forest_range_filter,
            beat=run.beat_filter,
            species=run.species_filter,
        )

        run.progress_percent = 35
        run.current_stage = "validating_and_clustering"
        db.flush()

        events, preprocess_stats = validate_and_preprocess_events(
            loaded["raw_events"],
            window_start=run.analysis_start_at,
            window_end=run.analysis_end_at,
        )

        # Reuse database-side PostGIS ST_ClusterDBSCAN on PostgreSQL (or haversine DBSCAN on SQLite)
        incident_clusters = cluster_incident_hotspots(
            db,
            loaded["incidents"],
            eps_km=run.cluster_eps_km,
            min_samples=run.cluster_min_samples,
        )

        run.progress_percent = 60
        run.current_stage = "scoring_spatial_grid"
        db.flush()

        raw_weights = (
            run.weights_json.get("values")
            if isinstance(run.weights_json, dict) and "values" in run.weights_json
            else None
        )
        analysis = compute_hotspot_grid_analysis(
            events,
            settlements=loaded["settlements"],
            reference_time=run.reference_time,
            lookback_days=run.lookback_days,
            recent_window_days=run.recent_window_days,
            forecast_horizon_days=run.forecast_horizon_days,
            grid_type=run.grid_type,  # type: ignore[arg-type]
            cell_size_km=run.cell_size_km,
            cluster_eps_km=run.cluster_eps_km,
            cluster_min_samples=run.cluster_min_samples,
            weights=raw_weights,
            precomputed_incident_clusters=incident_clusters,
        )

        # Optional leak-free temporal validation on historical cutoff (reference_time - forecast_horizon_days)
        validation_summary: dict[str, Any] | None = None
        if run_temporal_validation:
            run.progress_percent = 80
            run.current_stage = "temporal_validation"
            db.flush()
            val_eval_days = max(7, min(30, run.forecast_horizon_days))
            val_cutoff = run.reference_time - timedelta(days=val_eval_days)
            val_train_days = max(14, run.lookback_days - val_eval_days)
            validation_summary = _json_safe(
                evaluate_hotspot_temporal_validation(
                    events,
                    settlements=loaded["settlements"],
                    cutoff_time=val_cutoff,
                    train_window_days=val_train_days,
                    eval_window_days=val_eval_days,
                    recent_window_days=run.recent_window_days,
                    grid_type=run.grid_type,  # type: ignore[arg-type]
                    cell_size_km=run.cell_size_km,
                    cluster_eps_km=run.cluster_eps_km,
                    cluster_min_samples=run.cluster_min_samples,
                    weights=raw_weights,
                )
            )

        # Clear any partial zones if retrying an earlier failed run
        db.execute(delete(HotspotZone).where(HotspotZone.run_id == run.id))

        is_pg = is_postgres_backend(db)
        is_demo = run.data_mode == "demo"
        for z in analysis["hotspots"]:
            poly_coords = z["polygon_coordinates"]
            zone_row = HotspotZone(
                run_id=run.id,
                hotspot_code=z["hotspot_code"],
                cell_key=z["cell_key"],
                grid_type=z["grid_type"],
                cell_size_km=z["cell_size_km"],
                cluster_id=z["cluster_id"],
                district=z["district"],
                forest_range=z["forest_range"],
                beat=z["beat"],
                dominant_species=z["dominant_species"],
                species_breakdown_json=z["species_breakdown"],
                center_lat=z["center_lat"],
                center_lng=z["center_lng"],
                polygon_coordinates=poly_coords,
                geom=make_polygon_geom(poly_coords, is_postgres=is_pg),
                area_sq_km=z["area_sq_km"],
                incident_count=z["incident_count"],
                recent_incident_count=z["recent_incident_count"],
                severe_incident_count=z["severe_incident_count"],
                sighting_count=z["sighting_count"],
                recent_sighting_count=z["recent_sighting_count"],
                spatial_density_per_sq_km=z["spatial_density_per_sq_km"],
                historical_hotspot_score=z["historical_hotspot_score"],
                historical_hotspot_level=z["historical_hotspot_level"],
                predicted_risk_score=z["predicted_risk_score"],
                risk_category=z["risk_category"],
                forecast_mode=z["forecast_mode"],
                forecast_expected_incidents=z["forecast_expected_incidents"],
                temporal_recurrence_ratio=z["temporal_recurrence_ratio"],
                nearest_village_name=z["nearest_village_name"],
                nearest_village_distance_km=z["nearest_village_distance_km"],
                analysis_start_at=z["analysis_start_at"],
                analysis_end_at=z["analysis_end_at"],
                last_event_at=z["last_event_at"],
                contributing_factors_json=z["contributing_factors"],
                main_contributing_factors_json=z["main_contributing_factors"],
                is_demo=is_demo,
            )
            db.add(zone_row)

        # Mark only this run as current for its data_mode (only when no narrow ad-hoc filter,
        # or always update latest completed run for that mode when completed)
        db.execute(
            update(HotspotAnalysisRun)
            .where(
                HotspotAnalysisRun.data_mode == run.data_mode,
                HotspotAnalysisRun.is_current.is_(True),
                HotspotAnalysisRun.id != run.id,
            )
            .values(is_current=False)
        )

        duration_ms = max(1, int(round((time.perf_counter() - started_perf) * 1000)))
        summary = analysis["summary"]
        available_inputs = [
            f"incidents ({summary['incidents_evaluated']} verified records)",
            f"sightings ({summary['sightings_evaluated']} verified records)",
        ]
        if loaded["settlements"]:
            available_inputs.append(
                f"villages/settlements ({len(loaded['settlements'])} mapped points)"
            )
        missing_inputs = list(MISSING_DATASETS_AUDIT)
        if not loaded["settlements"]:
            missing_inputs.insert(
                0, "Human settlement/village coordinates (0 mapped villages matched filter)."
            )

        run.forecast_mode = analysis["forecast_mode"]
        run.weights_json = {
            "values": analysis["weights_used"],
            "calibrated": False,
            "assumption_notice": WEIGHTS_ASSUMPTION_NOTICE,
        }
        run.input_summary_json = _json_safe(
            {
                "preprocessing": preprocess_stats,
                "grid_spec": analysis["grid_spec"],
                "forecast_sufficiency": analysis["forecast_sufficiency"],
                "clusters_identified": summary["clusters_identified"],
                "available_inputs": available_inputs,
                "missing_inputs": missing_inputs,
                "data_readiness_status": readiness.get("readiness_status"),
                "is_production_ready": bool(readiness.get("is_ready_for_production_analysis")),
                "separation_note": HISTORICAL_VS_FUTURE_SEPARATION_NOTE,
            }
        )
        run.validation_metrics_json = validation_summary
        run.hotspot_count = summary["hotspot_count"]
        run.critical_count = summary["critical_count"]
        run.high_count = summary["high_count"]
        run.medium_count = summary["medium_count"]
        run.low_count = summary["low_count"]
        run.processing_duration_ms = duration_ms
        run.is_current = True
        run.status = "completed"
        run.progress_percent = 100
        run.current_stage = "completed"
        run.error_message = None
        run.completed_at = datetime.now(timezone.utc)
        db.flush()

        logger.info(
            "Hotspot analysis run=%s completed mode=%s grid=%s(%.1fkm) hotspots=%d "
            "(critical=%d high=%d) forecast_mode=%s duration_ms=%d",
            run.id,
            run.data_mode,
            run.grid_type,
            run.cell_size_km,
            run.hotspot_count,
            run.critical_count,
            run.high_count,
            run.forecast_mode,
            duration_ms,
        )
        return run

    except Exception as exc:
        logger.exception("Hotspot analysis run=%s failed: %s", run_id, exc)
        duration_ms = max(1, int(round((time.perf_counter() - started_perf) * 1000)))
        run.status = "failed"
        run.current_stage = "failed"
        run.error_message = f"{type(exc).__name__}: {str(exc)}"[:500]
        run.processing_duration_ms = duration_ms
        run.completed_at = datetime.now(timezone.utc)
        db.flush()
        return run


def process_hotspot_run_in_background(
    run_id: uuid.UUID,
    *,
    session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
    run_temporal_validation: bool = True,
) -> None:
    """Background worker entrypoint using an isolated DB session per run."""
    with session_factory() as db:
        try:
            execute_hotspot_analysis_run(
                db, run_id, run_temporal_validation=run_temporal_validation
            )
            db.commit()
        except Exception:
            db.rollback()
            logger.exception("Unhandled error committing hotspot run=%s", run_id)


class HotspotWorkerManager:
    """Bounded thread pool for non-blocking geospatial hotspot computation."""

    def __init__(self, max_workers: int = 1) -> None:
        self._max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None

    def _get_executor(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers,
                    thread_name_prefix="wicps-hotspot-worker",
                )
            return self._executor

    def submit_run(
        self,
        run_id: uuid.UUID,
        *,
        session_factory: sessionmaker[Session] | Callable[[], Session] = SessionLocal,
        run_temporal_validation: bool = True,
    ) -> Future:
        return self._get_executor().submit(
            process_hotspot_run_in_background,
            run_id,
            session_factory=session_factory,
            run_temporal_validation=run_temporal_validation,
        )

    def shutdown(self, wait: bool = False) -> None:
        with self._lock:
            if self._executor is not None:
                self._executor.shutdown(wait=wait)
                self._executor = None


_hotspot_worker_lock = threading.Lock()
_default_hotspot_worker: HotspotWorkerManager | None = None


def get_hotspot_worker_manager(settings: Settings | None = None) -> HotspotWorkerManager:
    global _default_hotspot_worker
    with _hotspot_worker_lock:
        if _default_hotspot_worker is None:
            cfg = settings or get_settings()
            _default_hotspot_worker = HotspotWorkerManager(
                max_workers=cfg.hotspot_max_workers
            )
        return _default_hotspot_worker


def get_active_hotspot_run(
    db: Session,
    *,
    run_id: uuid.UUID | None = None,
    data_mode: str = "production",
) -> HotspotAnalysisRun | None:
    if run_id is not None:
        return db.get(HotspotAnalysisRun, run_id)
    norm_mode = "demo" if str(data_mode or "").strip().lower() == "demo" else "production"
    stmt = (
        select(HotspotAnalysisRun)
        .where(
            HotspotAnalysisRun.data_mode == norm_mode,
            HotspotAnalysisRun.status == "completed",
        )
        .order_by(
            HotspotAnalysisRun.is_current.desc(),
            HotspotAnalysisRun.completed_at.desc(),
            HotspotAnalysisRun.created_at.desc(),
        )
        .limit(1)
    )
    return db.execute(stmt).scalar_one_or_none()


def query_hotspot_zones(
    db: Session,
    *,
    run_id: uuid.UUID | None = None,
    data_mode: str = "production",
    district: str | None = None,
    forest_range: str | None = None,
    beat: str | None = None,
    species: str | None = None,
    risk_category: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[HotspotAnalysisRun | None, list[HotspotZone], int, int, int, int]:
    """Queries persisted HotspotZone records with SQL filtering and pagination."""
    run = get_active_hotspot_run(db, run_id=run_id, data_mode=data_mode)
    if run is None:
        return None, [], 0, page, page_size, 1

    stmt = select(HotspotZone).where(HotspotZone.run_id == run.id)
    if district and district != "All":
        stmt = stmt.where(HotspotZone.district.ilike(f"%{district.strip()}%"))
    if forest_range and forest_range != "All":
        stmt = stmt.where(HotspotZone.forest_range.ilike(f"%{forest_range.strip()}%"))
    if beat and beat != "All":
        b_q = f"%{beat.strip()}%"
        stmt = stmt.where(
            or_(
                HotspotZone.beat.ilike(b_q),
                HotspotZone.forest_range.ilike(b_q),
                HotspotZone.nearest_village_name.ilike(b_q),
            )
        )
    if species and species != "All":
        stmt = stmt.where(HotspotZone.dominant_species.ilike(f"%{species.strip()}%"))
    if risk_category and risk_category != "All":
        stmt = stmt.where(HotspotZone.risk_category == risk_category.strip().upper())

    df_utc = ensure_utc(date_from)
    dt_utc = ensure_utc(date_to)
    if df_utc is not None:
        stmt = stmt.where(HotspotZone.analysis_end_at >= df_utc)
    if dt_utc is not None:
        stmt = stmt.where(HotspotZone.analysis_start_at <= dt_utc)

    stmt = stmt.order_by(
        HotspotZone.predicted_risk_score.desc(),
        HotspotZone.historical_hotspot_score.desc(),
        HotspotZone.hotspot_code.asc(),
    )
    items, total, cur_page, cur_size, total_pages = paginate_select(db, stmt, page, page_size)
    return run, items, total, cur_page, cur_size, total_pages


def hotspot_zone_to_geojson(zone: HotspotZone) -> GeoJSONFeature:
    """Serializes a persisted HotspotZone into an RFC 7946 EPSG:4326 GeoJSON Polygon Feature.

    Exposes only fields backed by the actual persisted implementation.
    """
    ring = polygon_lat_lng_to_geojson_ring(zone.polygon_coordinates or [])
    return GeoJSONFeature(
        id=f"hotspot:{zone.id}",
        geometry=GeoJSONGeometry(
            type="Polygon",
            coordinates=[ring],
        ),
        properties={
            "layer": "hotspots",
            "hotspot_id": str(zone.id),
            "hotspot_code": zone.hotspot_code,
            "run_id": str(zone.run_id),
            "grid_type": zone.grid_type,
            "cell_size_km": zone.cell_size_km,
            "cluster_id": zone.cluster_id,
            "district": zone.district,
            "forest_range": zone.forest_range,
            "beat": zone.beat,
            "dominant_species": zone.dominant_species,
            "risk_category": zone.risk_category,
            "risk_score": zone.predicted_risk_score,
            "historical_hotspot_score": zone.historical_hotspot_score,
            "historical_hotspot_level": zone.historical_hotspot_level,
            "forecast_mode": zone.forecast_mode,
            "incident_count": zone.incident_count,
            "recent_incident_count": zone.recent_incident_count,
            "sighting_count": zone.sighting_count,
            "spatial_density_per_sq_km": zone.spatial_density_per_sq_km,
            "area_sq_km": zone.area_sq_km,
            "analysis_period": {
                "start": zone.analysis_start_at.isoformat(),
                "end": zone.analysis_end_at.isoformat(),
            },
            "main_contributing_factors": list(zone.main_contributing_factors_json or []),
            "last_updated": zone.updated_at.isoformat(),
            "is_demo": zone.is_demo,
        },
    )


def run_temporal_backtest_from_db(
    db: Session,
    *,
    cutoff_time: datetime,
    train_window_days: int = 180,
    eval_window_days: int = 30,
    recent_window_days: int = 30,
    grid_type: str = "hex",
    cell_size_km: float = 3.0,
    cluster_eps_km: float = 3.5,
    cluster_min_samples: int = 2,
    alert_threshold_score: float = 50.0,
    district: str | None = None,
    forest_range: str | None = None,
    species: str | None = None,
    data_mode: str = "production",
    weights: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Loads bounded historical records and executes leak-free temporal+spatial validation."""
    cutoff_utc = ensure_utc(cutoff_time)
    if cutoff_utc is None:
        raise ValueError("cutoff_time is required.")
    window_start = cutoff_utc - timedelta(days=max(14, int(train_window_days)))
    window_end = cutoff_utc + timedelta(days=max(1, int(eval_window_days)))

    loaded = _load_scoped_db_inputs(
        db,
        data_mode=data_mode,
        window_start=window_start,
        window_end=window_end,
        district=district,
        forest_range=forest_range,
        species=species,
    )
    events, _stats = validate_and_preprocess_events(
        loaded["raw_events"],
        window_start=window_start,
        window_end=window_end,
    )
    return evaluate_hotspot_temporal_validation(
        events,
        settlements=loaded["settlements"],
        cutoff_time=cutoff_utc,
        train_window_days=train_window_days,
        eval_window_days=eval_window_days,
        recent_window_days=recent_window_days,
        grid_type=grid_type,  # type: ignore[arg-type]
        cell_size_km=cell_size_km,
        cluster_eps_km=cluster_eps_km,
        cluster_min_samples=cluster_min_samples,
        alert_threshold_score=alert_threshold_score,
        weights=weights,
    )
