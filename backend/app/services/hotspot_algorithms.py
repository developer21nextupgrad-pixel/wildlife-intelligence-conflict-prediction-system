"""Pure-Python geospatial grid, clustering, risk scoring, forecasting, and temporal validation.

Architecture principles:
- Strictly free of SQLAlchemy / database dependencies so both production services and
  deterministic unit tests share one authoritative implementation.
- Reuses existing WICPS spatial primitives from ``app.services.spatial_algorithms``
  (coordinate validation, haversine distance, DBSCAN, Gaussian KDE, exponential decay).
- Explicitly separates:
  1. Observed historical hotspot detection (``historical_hotspot_score`` / ``historical_hotspot_level``)
  2. Future-risk prediction (``predicted_risk_score`` / ``risk_category``), using EWMA
     time-series rate forecasting ONLY when longitudinal data sufficiency criteria are met,
     and otherwise clearly labeling outputs as ``baseline_risk_estimate``.
- Enforces strict zero-leakage temporal validation (training strictly ``< cutoff_time``,
  evaluation strictly ``>= cutoff_time``) with Precision, Recall, F1, FPR, Spatial Hit Rate,
  and Prediction Accuracy Index (PAI). Never fabricates accuracy when data is insufficient.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
from typing import Any, Literal, Mapping, Sequence

from app.services.spatial_algorithms import (
    cluster_spatial_points_dbscan,
    compute_gaussian_kde_intensity,
    ensure_utc,
    exponential_time_decay,
    haversine_km,
    is_valid_coordinate,
)

HOTSPOT_SCORING_VERSION = "wicps-hotspot-engine-v2.0"

KM_PER_DEG_LAT = 111.32
DEFAULT_REFERENCE_LAT_DEG = 27.0  # Approximate Uttar Pradesh central latitude

# Initial engineering assumptions ONLY — NOT scientifically validated weights.
# Designed to be calibrated against historical Forest Department conflict outcomes once
# longitudinal verified datasets are accumulated.
DEFAULT_HOTSPOT_WEIGHTS: dict[str, float] = {
    "historical_incident_frequency": 0.26,
    "recent_incident_activity": 0.22,
    "sighting_density": 0.16,
    "spatial_proximity_clustering": 0.14,
    "temporal_recurrence": 0.12,
    "settlement_proximity": 0.10,
}

WEIGHTS_ASSUMPTION_NOTICE = (
    "Scoring weights are configurable initial engineering assumptions (normalized to sum to 1.0), "
    "not scientifically calibrated coefficients. Recalibrate weights against longitudinal "
    "verified conflict records using temporal validation before operational threshold changes."
)

# Minimum longitudinal history required before enabling EWMA time-series forecasting
MIN_FORECAST_VERIFIED_INCIDENTS = 12
MIN_FORECAST_SPAN_DAYS = 42.0
MIN_FORECAST_ACTIVE_WEEKS = 6

RiskCategoryUpper = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
GridType = Literal["hex", "square"]
ForecastMode = Literal["time_series_forecast", "baseline_risk_estimate", "insufficient_data"]


@dataclass(frozen=True)
class HotspotEvent:
    """Normalized, coordinate-validated spatial-temporal event input."""

    event_id: str
    event_type: Literal["incident", "sighting"]
    timestamp: datetime
    latitude: float
    longitude: float
    species: str
    severity: str | None = None
    district: str | None = None
    forest_range: str | None = None
    beat: str | None = None
    location_name: str | None = None
    dedup_key: str | None = None


@dataclass(frozen=True)
class SettlementPoint:
    """Normalized village/settlement coordinate for proximity calculations."""

    settlement_id: str
    name: str
    latitude: float
    longitude: float
    district: str | None = None
    forest_range: str | None = None
    forest_distance_km: float | None = None


@dataclass(frozen=True)
class GridSpec:
    """Continuous metric grid specification anchored to a single reference latitude."""

    grid_type: GridType = "hex"
    cell_size_km: float = 3.0
    ref_lat_deg: float = DEFAULT_REFERENCE_LAT_DEG

    def __post_init__(self) -> None:
        if self.grid_type not in ("hex", "square"):
            raise ValueError("grid_type must be 'hex' or 'square'.")
        if not math.isfinite(self.cell_size_km) or self.cell_size_km <= 0.0:
            raise ValueError("cell_size_km must be a finite positive number.")
        if not math.isfinite(self.ref_lat_deg) or abs(self.ref_lat_deg) >= 85.0:
            raise ValueError("ref_lat_deg must be within (-85, 85) degrees.")

    @property
    def km_per_deg_lng(self) -> float:
        return KM_PER_DEG_LAT * max(0.087, math.cos(math.radians(self.ref_lat_deg)))

    @property
    def cell_area_sq_km(self) -> float:
        if self.grid_type == "hex":
            # Pointy-top hexagon with flat-to-flat width == cell_size_km:
            # outer radius R = cell_size_km / sqrt(3), area = (3*sqrt(3)/2) * R^2 = (sqrt(3)/2) * W^2
            return round((math.sqrt(3.0) / 2.0) * (self.cell_size_km ** 2), 4)
        return round(self.cell_size_km ** 2, 4)


@dataclass(frozen=True)
class GridCell:
    """One deterministic spatial grid cell with WGS84 EPSG:4326 centroid and closed polygon."""

    cell_key: str
    grid_type: GridType
    coord_a: int  # axial q (hex) or col (square)
    coord_b: int  # axial r (hex) or row (square)
    center_lat: float
    center_lng: float
    polygon_lat_lng: tuple[tuple[float, float], ...]  # closed ring [lat, lng]
    area_sq_km: float


def classify_hotspot_risk(score: float) -> RiskCategoryUpper:
    """Maps normalized 0-100 risk score into consistent uppercase LOW/MEDIUM/HIGH/CRITICAL."""
    clamped = max(0.0, min(100.0, float(score)))
    if clamped >= 75.0:
        return "CRITICAL"
    if clamped >= 50.0:
        return "HIGH"
    if clamped >= 25.0:
        return "MEDIUM"
    return "LOW"


def normalize_hotspot_weights(
    custom_weights: Mapping[str, float] | None = None,
) -> dict[str, float]:
    """Validates and normalizes configurable risk-scoring weights to sum to 1.0."""
    weights = dict(DEFAULT_HOTSPOT_WEIGHTS)
    if custom_weights:
        unknown = set(custom_weights.keys()) - set(DEFAULT_HOTSPOT_WEIGHTS.keys())
        if unknown:
            raise ValueError(
                f"Unknown hotspot scoring weight key(s): {', '.join(sorted(unknown))}."
            )
        for key, raw_val in custom_weights.items():
            if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)):
                raise ValueError(f"Weight '{key}' must be a finite non-negative number.")
            val = float(raw_val)
            if not math.isfinite(val) or val < 0.0:
                raise ValueError(f"Weight '{key}' must be finite and >= 0.")
            weights[key] = val

    total = sum(weights.values())
    if total <= 0.0:
        raise ValueError("At least one hotspot scoring weight must be positive.")

    return {k: round(v / total, 6) for k, v in weights.items()}


def infer_reference_latitude(points: Sequence[tuple[float, float]]) -> float:
    """Deterministically derives a rounded projection reference latitude for a region."""
    valid_lats = [lat for lat, lng in points if is_valid_coordinate(lat, lng)]
    if not valid_lats:
        return DEFAULT_REFERENCE_LAT_DEG
    mean_lat = sum(valid_lats) / len(valid_lats)
    rounded = round(mean_lat * 2.0) / 2.0
    return max(-80.0, min(80.0, rounded))


def _clamp_lat(lat: float) -> float:
    return round(max(-90.0, min(90.0, lat)), 6)


def _clamp_lng(lng: float) -> float:
    return round(max(-180.0, min(180.0, lng)), 6)


def _cube_round(qf: float, rf: float) -> tuple[int, int]:
    sf = -qf - rf
    rq = round(qf)
    rr = round(rf)
    rs = round(sf)

    q_diff = abs(rq - qf)
    r_diff = abs(rr - rf)
    s_diff = abs(rs - sf)

    if q_diff > r_diff and q_diff > s_diff:
        rq = -rr - rs
    elif r_diff > s_diff:
        rr = -rq - rs
    return int(rq), int(rr)


def build_grid_cell_from_indices(coord_a: int, coord_b: int, spec: GridSpec) -> GridCell:
    """Constructs exact WGS84 centroid and closed polygon ring for a hex or square cell."""
    km_per_lng = spec.km_per_deg_lng

    if spec.grid_type == "hex":
        radius_km = spec.cell_size_km / math.sqrt(3.0)
        cx_km = radius_km * math.sqrt(3.0) * (coord_a + coord_b / 2.0)
        cy_km = radius_km * 1.5 * coord_b
        ring: list[tuple[float, float]] = []
        for idx in range(6):
            angle_rad = math.radians(60.0 * idx + 30.0)
            vx_km = cx_km + radius_km * math.cos(angle_rad)
            vy_km = cy_km + radius_km * math.sin(angle_rad)
            ring.append((_clamp_lat(vy_km / KM_PER_DEG_LAT), _clamp_lng(vx_km / km_per_lng)))
        ring.append(ring[0])
        return GridCell(
            cell_key=f"HEX:{coord_a}:{coord_b}",
            grid_type="hex",
            coord_a=coord_a,
            coord_b=coord_b,
            center_lat=_clamp_lat(cy_km / KM_PER_DEG_LAT),
            center_lng=_clamp_lng(cx_km / km_per_lng),
            polygon_lat_lng=tuple(ring),
            area_sq_km=spec.cell_area_sq_km,
        )

    # Square grid cell
    x_min_km = coord_a * spec.cell_size_km
    x_max_km = (coord_a + 1) * spec.cell_size_km
    y_min_km = coord_b * spec.cell_size_km
    y_max_km = (coord_b + 1) * spec.cell_size_km
    cx_km = (x_min_km + x_max_km) * 0.5
    cy_km = (y_min_km + y_max_km) * 0.5

    lat_min = _clamp_lat(y_min_km / KM_PER_DEG_LAT)
    lat_max = _clamp_lat(y_max_km / KM_PER_DEG_LAT)
    lng_min = _clamp_lng(x_min_km / km_per_lng)
    lng_max = _clamp_lng(x_max_km / km_per_lng)
    ring = [
        (lat_min, lng_min),
        (lat_max, lng_min),
        (lat_max, lng_max),
        (lat_min, lng_max),
        (lat_min, lng_min),
    ]
    return GridCell(
        cell_key=f"SQ:{coord_a}:{coord_b}",
        grid_type="square",
        coord_a=coord_a,
        coord_b=coord_b,
        center_lat=_clamp_lat(cy_km / KM_PER_DEG_LAT),
        center_lng=_clamp_lng(cx_km / km_per_lng),
        polygon_lat_lng=tuple(ring),
        area_sq_km=spec.cell_area_sq_km,
    )


def assign_point_to_grid_cell(lat: float, lng: float, spec: GridSpec) -> GridCell:
    """Assigns a validated WGS84 coordinate to its exact containing hex or square cell."""
    if not is_valid_coordinate(lat, lng):
        raise ValueError(f"Invalid WGS84 coordinate: ({lat}, {lng}).")

    x_km = float(lng) * spec.km_per_deg_lng
    y_km = float(lat) * KM_PER_DEG_LAT

    if spec.grid_type == "hex":
        radius_km = spec.cell_size_km / math.sqrt(3.0)
        q_f = ((math.sqrt(3.0) / 3.0) * x_km - (1.0 / 3.0) * y_km) / radius_km
        r_f = ((2.0 / 3.0) * y_km) / radius_km
        q, r = _cube_round(q_f, r_f)
        return build_grid_cell_from_indices(q, r, spec)

    col = math.floor(x_km / spec.cell_size_km)
    row = math.floor(y_km / spec.cell_size_km)
    return build_grid_cell_from_indices(col, row, spec)


def neighbor_cell_indices(cell: GridCell) -> list[tuple[int, int]]:
    """Returns 1-ring adjacent cell index pairs (6 for hex, 8 for square)."""
    a, b = cell.coord_a, cell.coord_b
    if cell.grid_type == "hex":
        return [
            (a + 1, b),
            (a + 1, b - 1),
            (a, b - 1),
            (a - 1, b),
            (a - 1, b + 1),
            (a, b + 1),
        ]
    return [
        (a + da, b + db)
        for da in (-1, 0, 1)
        for db in (-1, 0, 1)
        if not (da == 0 and db == 0)
    ]


def polygon_lat_lng_to_geojson_ring(
    polygon_lat_lng: Sequence[Sequence[float]],
) -> list[list[float]]:
    """Converts internal [lat, lng] ring to RFC 7946 GeoJSON [lng, lat] closed ring."""
    ring = [[round(float(pt[1]), 6), round(float(pt[0]), 6)] for pt in polygon_lat_lng]
    if ring and ring[0] != ring[-1]:
        ring.append(ring[0])
    return ring


def validate_and_preprocess_events(
    raw_events: Sequence[Mapping[str, Any]],
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> tuple[list[HotspotEvent], dict[str, int]]:
    """Validates coordinates and timestamps, filters to analysis window, and deduplicates."""
    start_utc = ensure_utc(window_start)
    end_utc = ensure_utc(window_end)

    invalid_coords = 0
    invalid_timestamps = 0
    out_of_window = 0
    duplicates = 0
    seen_keys: set[str] = set()
    cleaned: list[HotspotEvent] = []

    for idx, raw in enumerate(raw_events):
        lat = raw.get("latitude")
        lng = raw.get("longitude")
        if not is_valid_coordinate(lat, lng):
            invalid_coords += 1
            continue

        ts = ensure_utc(raw.get("timestamp"))
        if ts is None:
            invalid_timestamps += 1
            continue

        if start_utc is not None and ts < start_utc:
            out_of_window += 1
            continue
        if end_utc is not None and ts > end_utc:
            out_of_window += 1
            continue

        ev_type_raw = str(raw.get("event_type") or "incident").strip().lower()
        ev_type: Literal["incident", "sighting"] = (
            "sighting" if ev_type_raw == "sighting" else "incident"
        )
        species = str(raw.get("species") or "Unclassified").strip() or "Unclassified"
        lat_f = float(lat)
        lng_f = float(lng)

        explicit_key = raw.get("dedup_key")
        if explicit_key and str(explicit_key).strip():
            sig = f"k:{str(explicit_key).strip()}"
        else:
            bucket_30m = int(ts.timestamp() // 1800)
            sig = f"s:{ev_type}:{species.lower()}:{lat_f:.4f}:{lng_f:.4f}:{bucket_30m}"

        if sig in seen_keys:
            duplicates += 1
            continue
        seen_keys.add(sig)

        cleaned.append(
            HotspotEvent(
                event_id=str(raw.get("event_id") or f"evt-{idx}"),
                event_type=ev_type,
                timestamp=ts,
                latitude=lat_f,
                longitude=lng_f,
                species=species,
                severity=str(raw.get("severity")).strip() if raw.get("severity") else None,
                district=str(raw.get("district")).strip() if raw.get("district") else None,
                forest_range=(
                    str(raw.get("forest_range")).strip() if raw.get("forest_range") else None
                ),
                beat=str(raw.get("beat")).strip() if raw.get("beat") else None,
                location_name=(
                    str(raw.get("location_name")).strip() if raw.get("location_name") else None
                ),
                dedup_key=str(explicit_key).strip() if explicit_key else None,
            )
        )

    # Deterministic ordering: timestamp ascending, then event_id
    cleaned.sort(key=lambda e: (e.timestamp, e.event_id))

    stats = {
        "input_total": len(raw_events),
        "valid_retained": len(cleaned),
        "invalid_coordinates_rejected": invalid_coords,
        "invalid_timestamps_rejected": invalid_timestamps,
        "out_of_window_excluded": out_of_window,
        "duplicates_removed": duplicates,
    }
    return cleaned, stats


def assess_forecast_data_sufficiency(
    incidents: Sequence[HotspotEvent],
) -> dict[str, Any]:
    """Determines whether longitudinal incident history supports time-series forecasting."""
    count = len(incidents)
    if count == 0:
        return {
            "can_forecast_time_series": False,
            "forecast_mode": "insufficient_data",
            "incident_count": 0,
            "span_days": 0.0,
            "active_weeks": 0,
            "requirements_met": False,
            "missing_requirements": [
                f"At least {MIN_FORECAST_VERIFIED_INCIDENTS} verified georeferenced incidents (found 0).",
                f"At least {int(MIN_FORECAST_SPAN_DAYS)} calendar days of historical span (found 0 days).",
                f"At least {MIN_FORECAST_ACTIVE_WEEKS} distinct active weeks of observations (found 0 weeks).",
            ],
        }

    timestamps = [e.timestamp for e in incidents]
    min_ts = min(timestamps)
    max_ts = max(timestamps)
    span_days = round((max_ts - min_ts).total_seconds() / 86400.0, 2)
    active_weeks = len({(ts.isocalendar().year, ts.isocalendar().week) for ts in timestamps})

    missing: list[str] = []
    if count < MIN_FORECAST_VERIFIED_INCIDENTS:
        missing.append(
            f"At least {MIN_FORECAST_VERIFIED_INCIDENTS} verified incidents required for time-series forecasting (found {count})."
        )
    if span_days < MIN_FORECAST_SPAN_DAYS:
        missing.append(
            f"At least {int(MIN_FORECAST_SPAN_DAYS)} days of historical incident span required (found {span_days:.1f} days)."
        )
    if active_weeks < MIN_FORECAST_ACTIVE_WEEKS:
        missing.append(
            f"At least {MIN_FORECAST_ACTIVE_WEEKS} distinct active weeks required for trend estimation (found {active_weeks})."
        )

    can_forecast = len(missing) == 0
    return {
        "can_forecast_time_series": can_forecast,
        "forecast_mode": "time_series_forecast" if can_forecast else "baseline_risk_estimate",
        "incident_count": count,
        "span_days": span_days,
        "active_weeks": active_weeks,
        "requirements_met": can_forecast,
        "missing_requirements": missing,
    }


def _forecast_cell_ewma_incidents(
    cell_incident_timestamps: Sequence[datetime],
    *,
    analysis_start: datetime,
    reference_time: datetime,
    forecast_horizon_days: int,
    alpha: float = 0.35,
) -> dict[str, float]:
    """Damped EWMA weekly incident-rate forecaster strictly using historical timestamps < reference_time."""
    total_days = max(7.0, (reference_time - analysis_start).total_seconds() / 86400.0)
    num_weeks = max(1, min(104, int(math.ceil(total_days / 7.0))))

    weekly_counts = [0.0] * num_weeks
    for ts in cell_incident_timestamps:
        age_days = (reference_time - ts).total_seconds() / 86400.0
        if age_days < 0.0:
            continue
        week_from_end = int(age_days // 7.0)
        if 0 <= week_from_end < num_weeks:
            weekly_counts[num_weeks - 1 - week_from_end] += 1.0

    ewma = weekly_counts[0]
    for count in weekly_counts[1:]:
        ewma = alpha * count + (1.0 - alpha) * ewma

    # Recent vs prior window damped trend (bounded to avoid unstable extrapolation)
    recent_slice = weekly_counts[-min(4, num_weeks) :]
    prior_slice = weekly_counts[:-min(4, num_weeks)]
    recent_mean = sum(recent_slice) / len(recent_slice)
    prior_mean = (sum(prior_slice) / len(prior_slice)) if prior_slice else recent_mean
    damped_trend = max(-0.5 * ewma, min(0.75 * max(ewma, 0.25), 0.35 * (recent_mean - prior_mean)))

    projected_weekly_rate = max(0.0, ewma + damped_trend)
    expected_horizon_incidents = projected_weekly_rate * (float(forecast_horizon_days) / 7.0)
    return {
        "ewma_weekly_rate": round(ewma, 4),
        "projected_weekly_rate": round(projected_weekly_rate, 4),
        "expected_incidents": round(expected_horizon_incidents, 3),
    }


def _most_common_non_empty(values: Sequence[str | None]) -> str | None:
    counts: dict[str, int] = {}
    for v in values:
        if v and v.strip():
            clean = v.strip()
            counts[clean] = counts.get(clean, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]


def compute_hotspot_grid_analysis(
    events: Sequence[HotspotEvent],
    *,
    settlements: Sequence[SettlementPoint] = (),
    reference_time: datetime | None = None,
    lookback_days: int = 365,
    recent_window_days: int = 30,
    forecast_horizon_days: int = 14,
    grid_type: GridType = "hex",
    cell_size_km: float = 3.0,
    cluster_eps_km: float = 3.5,
    cluster_min_samples: int = 2,
    weights: Mapping[str, float] | None = None,
    precomputed_incident_clusters: Mapping[str, int] | None = None,
    ref_lat_deg: float | None = None,
) -> dict[str, Any]:
    """Runs end-to-end spatial gridding, clustering, historical detection, and future-risk scoring.

    Strictly separates:
    - ``historical_hotspot_score`` / ``historical_hotspot_level``: observed past intensity
    - ``predicted_risk_score`` / ``risk_category``: future-risk forecast (when sufficient
      longitudinal history exists) or clearly labeled ``baseline_risk_estimate``.
    """
    now = ensure_utc(reference_time) or datetime.now(timezone.utc)
    analysis_start = now - timedelta(days=max(1, int(lookback_days)))
    recent_cutoff = now - timedelta(days=max(1, int(recent_window_days)))
    norm_weights = normalize_hotspot_weights(weights)

    # Filter strictly within [analysis_start, now] (prevents accidental future leakage)
    scoped_events = [
        e
        for e in events
        if is_valid_coordinate(e.latitude, e.longitude)
        and analysis_start <= e.timestamp <= now
    ]
    scoped_incidents = [e for e in scoped_events if e.event_type == "incident"]
    scoped_sightings = [e for e in scoped_events if e.event_type == "sighting"]
    valid_settlements = [
        s for s in settlements if is_valid_coordinate(s.latitude, s.longitude)
    ]

    sufficiency = assess_forecast_data_sufficiency(scoped_incidents)
    effective_ref_lat = (
        float(ref_lat_deg)
        if ref_lat_deg is not None
        else infer_reference_latitude([(e.latitude, e.longitude) for e in scoped_events])
    )
    spec = GridSpec(
        grid_type=grid_type,
        cell_size_km=float(cell_size_km),
        ref_lat_deg=effective_ref_lat,
    )

    if not scoped_events:
        return {
            "scoring_version": HOTSPOT_SCORING_VERSION,
            "grid_spec": {
                "grid_type": spec.grid_type,
                "cell_size_km": spec.cell_size_km,
                "cell_area_sq_km": spec.cell_area_sq_km,
                "ref_lat_deg": spec.ref_lat_deg,
                "crs": "EPSG:4326",
            },
            "analysis_start_at": analysis_start,
            "analysis_end_at": now,
            "reference_time": now,
            "forecast_mode": "insufficient_data",
            "forecast_sufficiency": sufficiency,
            "weights_used": norm_weights,
            "weights_assumption_notice": WEIGHTS_ASSUMPTION_NOTICE,
            "settlement_data_available": len(valid_settlements) > 0,
            "environmental_data_available": False,
            "hotspots": [],
            "summary": {
                "hotspot_count": 0,
                "critical_count": 0,
                "high_count": 0,
                "medium_count": 0,
                "low_count": 0,
                "incidents_evaluated": 0,
                "sightings_evaluated": 0,
                "clusters_identified": 0,
            },
        }

    # 1. Geographic clustering of incidents (reuse PostGIS ST_ClusterDBSCAN results if provided)
    incident_cluster_by_id: dict[str, int] = {}
    if precomputed_incident_clusters is not None:
        incident_cluster_by_id = {
            str(k): int(v) for k, v in precomputed_incident_clusters.items()
        }
    elif scoped_incidents:
        coords = [(inc.latitude, inc.longitude) for inc in scoped_incidents]
        labels = cluster_spatial_points_dbscan(
            coords, eps_km=cluster_eps_km, min_samples=cluster_min_samples
        )
        incident_cluster_by_id = {
            inc.event_id: int(lbl) for inc, lbl in zip(scoped_incidents, labels)
        }

    distinct_clusters = {cid for cid in incident_cluster_by_id.values() if cid >= 0}

    # 2. Assign every event to its metric grid cell
    cells_by_key: dict[str, GridCell] = {}
    events_by_cell: dict[str, list[HotspotEvent]] = {}
    for ev in scoped_events:
        cell = assign_point_to_grid_cell(ev.latitude, ev.longitude, spec)
        cells_by_key[cell.cell_key] = cell
        events_by_cell.setdefault(cell.cell_key, []).append(ev)

    # Prebuild weighted points for Gaussian KDE spatial density / proximity calculation
    kde_points: list[tuple[float, float, float]] = []
    for inc in scoped_incidents:
        age_hours = max(0.0, (now - inc.timestamp).total_seconds() / 3600.0)
        sev_mult = (
            1.35 if (inc.severity or "").lower() in {"high", "critical"} else 1.0
        )
        kde_points.append(
            (inc.latitude, inc.longitude, sev_mult * exponential_time_decay(age_hours, 24.0 * 45.0))
        )
    for sight in scoped_sightings:
        age_hours = max(0.0, (now - sight.timestamp).total_seconds() / 3600.0)
        kde_points.append(
            (sight.latitude, sight.longitude, 0.55 * exponential_time_decay(age_hours, 24.0 * 21.0))
        )

    # Active temporal buckets across the lookback window (monthly/30-day buckets)
    total_buckets = max(1, int(math.ceil(lookback_days / 30.0)))
    settlement_data_available = len(valid_settlements) > 0

    # Effective weights when settlement dataset is missing (re-normalize active available factors)
    active_weights = dict(norm_weights)
    if not settlement_data_available:
        active_weights["settlement_proximity"] = 0.0
        avail_sum = sum(active_weights.values())
        if avail_sum > 0.0:
            active_weights = {k: round(v / avail_sum, 6) for k, v in active_weights.items()}

    can_forecast_ts = bool(sufficiency["can_forecast_time_series"])
    zone_forecast_mode: Literal["time_series_forecast", "baseline_risk_estimate"] = (
        "time_series_forecast" if can_forecast_ts else "baseline_risk_estimate"
    )

    hotspots: list[dict[str, Any]] = []
    for cell_key in sorted(cells_by_key.keys()):
        cell = cells_by_key[cell_key]
        cell_events = events_by_cell[cell_key]
        cell_incidents = [e for e in cell_events if e.event_type == "incident"]
        cell_sightings = [e for e in cell_events if e.event_type == "sighting"]

        recent_incidents = [e for e in cell_incidents if e.timestamp >= recent_cutoff]
        recent_sightings = [e for e in cell_sightings if e.timestamp >= recent_cutoff]
        severe_incidents = [
            e for e in cell_incidents if (e.severity or "").lower() in {"high", "critical"}
        ]

        # Dominant cluster id among clustered incidents in this cell
        cluster_votes = [
            incident_cluster_by_id[e.event_id]
            for e in cell_incidents
            if incident_cluster_by_id.get(e.event_id, -1) >= 0
        ]
        dominant_cluster_id: int | None = None
        if cluster_votes:
            vote_counts: dict[int, int] = {}
            for cid in cluster_votes:
                vote_counts[cid] = vote_counts.get(cid, 0) + 1
            dominant_cluster_id = max(vote_counts.items(), key=lambda kv: (kv[1], -kv[0]))[0]

        # Spatial density (events / km^2) & Gaussian KDE around cell centroid
        total_events_in_cell = len(cell_incidents) + len(cell_sightings)
        spatial_density = round(
            total_events_in_cell / max(0.01, cell.area_sq_km), 4
        )
        kde_val = compute_gaussian_kde_intensity(
            cell.center_lat,
            cell.center_lng,
            kde_points,
            bandwidth_km=max(1.5, cluster_eps_km),
            min_points=2,
        )

        # Nearest village / settlement proximity
        nearest_settlement: SettlementPoint | None = None
        nearest_dist_km: float | None = None
        if settlement_data_available:
            for s in valid_settlements:
                d_km = haversine_km(cell.center_lat, cell.center_lng, s.latitude, s.longitude)
                if nearest_dist_km is None or d_km < nearest_dist_km:
                    nearest_dist_km = d_km
                    nearest_settlement = s
            if nearest_dist_km is not None:
                nearest_dist_km = round(nearest_dist_km, 3)

        # Temporal recurrence: proportion of 30-day buckets across analysis window with activity
        active_bucket_ids = {
            int(max(0.0, (now - e.timestamp).total_seconds() / 86400.0) // 30.0)
            for e in cell_events
        }
        recurrence_ratio = round(
            min(1.0, len(active_bucket_ids) / float(total_buckets)), 4
        )

        # Normalized factor scores in [0.0, 1.0] (smooth saturating curves -> bounded & interpretable)
        severity_boost = 1.0 + min(0.40, 0.12 * len(severe_incidents))
        hist_freq_norm = 1.0 - math.exp(-0.42 * len(cell_incidents) * severity_boost)

        # Time-decayed recent incident activity inside recent_window_days
        recent_inc_decay = sum(
            exponential_time_decay(
                max(0.0, (now - e.timestamp).total_seconds() / 3600.0),
                half_life_hours=max(24.0, float(recent_window_days) * 12.0),
            )
            for e in recent_incidents
        )
        recent_activity_norm = 1.0 - math.exp(-0.65 * recent_inc_decay)

        # Sighting density (total sightings normalized by cell area + recency emphasis)
        sighting_weighted = len(cell_sightings) * 0.55 + len(recent_sightings) * 0.85
        sighting_norm = 1.0 - math.exp(
            -0.50 * (sighting_weighted / max(1.0, math.sqrt(cell.area_sq_km)))
        )

        # Spatial proximity & clustering (DBSCAN cluster membership + KDE concentration)
        kde_component = (1.0 - math.exp(-0.55 * kde_val)) if kde_val is not None else 0.0
        cluster_bonus = 0.25 if dominant_cluster_id is not None else 0.0
        proximity_cluster_norm = min(1.0, kde_component * 0.85 + cluster_bonus)

        # Temporal recurrence factor
        recurrence_norm = (
            min(1.0, recurrence_ratio * 1.35)
            if len(active_bucket_ids) >= 2
            else (0.20 if len(active_bucket_ids) == 1 else 0.0)
        )

        # Settlement proximity factor (within 10 km contributes progressively)
        if nearest_dist_km is not None:
            settlement_norm = max(0.0, min(1.0, 1.0 - (nearest_dist_km / 10.0)))
        else:
            settlement_norm = 0.0

        # A. HISTORICAL HOTSPOT SCORE (strictly observed historical density/clustering/recurrence)
        historical_score_raw = 100.0 * (
            0.38 * hist_freq_norm
            + 0.24 * proximity_cluster_norm
            + 0.20 * sighting_norm
            + 0.18 * recurrence_norm
        )
        historical_score = round(max(0.0, min(100.0, historical_score_raw)), 1)
        historical_level = classify_hotspot_risk(historical_score)

        # B. FUTURE-RISK PREDICTION SCORE (separated from historical hotspot score)
        expected_incidents: float | None = None
        ts_forecast_info: dict[str, float] | None = None

        factor_norms = {
            "historical_incident_frequency": hist_freq_norm,
            "recent_incident_activity": recent_activity_norm,
            "sighting_density": sighting_norm,
            "spatial_proximity_clustering": proximity_cluster_norm,
            "temporal_recurrence": recurrence_norm,
            "settlement_proximity": settlement_norm,
        }

        if can_forecast_ts:
            ts_forecast_info = _forecast_cell_ewma_incidents(
                [e.timestamp for e in cell_incidents],
                analysis_start=analysis_start,
                reference_time=now,
                forecast_horizon_days=forecast_horizon_days,
            )
            expected_incidents = ts_forecast_info["expected_incidents"]
            ts_rate_norm = 1.0 - math.exp(-0.85 * expected_incidents)
            # Blend EWMA projected rate into recent_incident_activity for forward-looking score
            forward_recent_norm = round(
                0.55 * ts_rate_norm + 0.45 * recent_activity_norm, 6
            )
            factor_norms["recent_incident_activity"] = forward_recent_norm

        factor_contributions = {
            k: round(100.0 * active_weights[k] * factor_norms[k], 2)
            for k in active_weights
        }
        predicted_score_raw = sum(factor_contributions.values())

        # Sighting-only safety cap: sightings without any verified historical conflict incident
        # cannot escalate a cell into CRITICAL (>=75) on their own.
        sighting_only_capped = False
        if len(cell_incidents) == 0 and predicted_score_raw > 58.0:
            predicted_score_raw = 58.0
            sighting_only_capped = True

        predicted_score = round(max(0.0, min(100.0, predicted_score_raw)), 1)
        risk_category = classify_hotspot_risk(predicted_score)

        # Build explainable factor breakdown (ordered by contribution descending)
        factors: list[dict[str, Any]] = [
            {
                "factor_key": "historical_incident_frequency",
                "label": "Historical Incident Frequency",
                "weight": active_weights["historical_incident_frequency"],
                "normalized_value": round(factor_norms["historical_incident_frequency"], 4),
                "contribution_points": factor_contributions["historical_incident_frequency"],
                "data_available": True,
                "raw_value": f"{len(cell_incidents)} incidents ({len(severe_incidents)} high/critical)",
                "explanation": (
                    f"{len(cell_incidents)} verified conflict incident(s) in this "
                    f"{cell.area_sq_km:.2f} km² {cell.grid_type} cell over the {lookback_days}-day window."
                    if cell_incidents
                    else "No historical conflict incidents recorded inside this cell."
                ),
            },
            {
                "factor_key": "recent_incident_activity",
                "label": (
                    "Projected & Recent Incident Activity (EWMA)"
                    if can_forecast_ts
                    else "Recent Incident Activity"
                ),
                "weight": active_weights["recent_incident_activity"],
                "normalized_value": round(factor_norms["recent_incident_activity"], 4),
                "contribution_points": factor_contributions["recent_incident_activity"],
                "data_available": True,
                "raw_value": (
                    f"{len(recent_incidents)} in last {recent_window_days}d; "
                    f"EWMA expected={expected_incidents:.2f} over next {forecast_horizon_days}d"
                    if can_forecast_ts and expected_incidents is not None
                    else f"{len(recent_incidents)} incident(s) in last {recent_window_days} days"
                ),
                "explanation": (
                    f"Time-series EWMA projection estimates {expected_incidents:.2f} expected incident(s) "
                    f"over the next {forecast_horizon_days} days alongside {len(recent_incidents)} recent incident(s)."
                    if can_forecast_ts and expected_incidents is not None
                    else f"Time-decayed activity over the last {recent_window_days} days (baseline risk estimate)."
                ),
            },
            {
                "factor_key": "sighting_density",
                "label": "Wildlife Sighting Density",
                "weight": active_weights["sighting_density"],
                "normalized_value": round(factor_norms["sighting_density"], 4),
                "contribution_points": factor_contributions["sighting_density"],
                "data_available": True,
                "raw_value": f"{len(cell_sightings)} sightings ({len(recent_sightings)} recent)",
                "explanation": (
                    f"{len(cell_sightings)} verified wildlife sighting(s) recorded inside this cell"
                    + (
                        " (capped below CRITICAL because no conflict incidents occurred in this cell)."
                        if sighting_only_capped
                        else "."
                    )
                    if cell_sightings
                    else "No verified sightings recorded inside this cell."
                ),
            },
            {
                "factor_key": "spatial_proximity_clustering",
                "label": "Spatial Proximity & Geographic Clustering",
                "weight": active_weights["spatial_proximity_clustering"],
                "normalized_value": round(factor_norms["spatial_proximity_clustering"], 4),
                "contribution_points": factor_contributions["spatial_proximity_clustering"],
                "data_available": True,
                "raw_value": (
                    f"Cluster #{dominant_cluster_id}, KDE={kde_val:.2f}"
                    if dominant_cluster_id is not None and kde_val is not None
                    else (f"KDE={kde_val:.2f}" if kde_val is not None else "Isolated cell")
                ),
                "explanation": (
                    f"Cell belongs to DBSCAN geographic cluster #{dominant_cluster_id} (eps={cluster_eps_km} km) "
                    "with elevated surrounding incident/sighting density."
                    if dominant_cluster_id is not None
                    else "Spatial kernel density from neighboring verified wildlife events."
                ),
            },
            {
                "factor_key": "temporal_recurrence",
                "label": "Temporal Recurrence",
                "weight": active_weights["temporal_recurrence"],
                "normalized_value": round(factor_norms["temporal_recurrence"], 4),
                "contribution_points": factor_contributions["temporal_recurrence"],
                "data_available": True,
                "raw_value": f"{len(active_bucket_ids)}/{total_buckets} active 30-day periods ({recurrence_ratio:.0%})",
                "explanation": (
                    f"Repeated wildlife activity observed across {len(active_bucket_ids)} distinct 30-day period(s)."
                ),
            },
            {
                "factor_key": "settlement_proximity",
                "label": "Human Settlement / Village Proximity",
                "weight": active_weights["settlement_proximity"],
                "normalized_value": round(factor_norms["settlement_proximity"], 4),
                "contribution_points": factor_contributions["settlement_proximity"],
                "data_available": settlement_data_available,
                "raw_value": (
                    f"{nearest_dist_km:.2f} km to {nearest_settlement.name}"
                    if nearest_settlement and nearest_dist_km is not None
                    else "Village/settlement layer unavailable"
                ),
                "explanation": (
                    f"Centroid is {nearest_dist_km:.2f} km from {nearest_settlement.name}."
                    if nearest_settlement and nearest_dist_km is not None
                    else "No village coordinates available; weight redistributed across available factors."
                ),
            },
            {
                "factor_key": "environmental_weather",
                "label": "Environmental & Weather Layers",
                "weight": 0.0,
                "normalized_value": 0.0,
                "contribution_points": 0.0,
                "data_available": False,
                "raw_value": "Not configured",
                "explanation": (
                    "No validated weather, rainfall, crop-phenology, or forest-boundary polygon layer "
                    "is currently ingested in WICPS; intentionally excluded rather than fabricated."
                ),
            },
        ]
        factors.sort(key=lambda item: item["contribution_points"], reverse=True)

        main_factors = [
            f"{f['label']}: {f['raw_value']}"
            for f in factors
            if f["data_available"] and f["contribution_points"] > 0.0
        ][:3]
        if not main_factors:
            main_factors = ["Low baseline activity within analysis window"]

        species_counts: dict[str, int] = {}
        for e in cell_events:
            species_counts[e.species] = species_counts.get(e.species, 0) + 1
        dominant_species = max(species_counts.items(), key=lambda kv: (kv[1], kv[0]))[0]

        district = _most_common_non_empty([e.district for e in cell_events]) or (
            nearest_settlement.district if nearest_settlement else None
        )
        forest_range = _most_common_non_empty([e.forest_range for e in cell_events]) or (
            nearest_settlement.forest_range if nearest_settlement else None
        )
        beat = _most_common_non_empty(
            [e.beat or e.location_name for e in cell_events]
        )
        last_event_at = max(e.timestamp for e in cell_events)

        code_prefix = "HSP-HEX" if cell.grid_type == "hex" else "HSP-SQ"
        hotspot_code = f"{code_prefix}-{cell.coord_a}_{cell.coord_b}"

        hotspots.append(
            {
                "hotspot_code": hotspot_code,
                "cell_key": cell.cell_key,
                "grid_type": cell.grid_type,
                "cell_size_km": spec.cell_size_km,
                "cluster_id": dominant_cluster_id,
                "district": district,
                "forest_range": forest_range,
                "beat": beat,
                "dominant_species": dominant_species,
                "species_breakdown": species_counts,
                "center_lat": cell.center_lat,
                "center_lng": cell.center_lng,
                "polygon_coordinates": [list(pt) for pt in cell.polygon_lat_lng],
                "area_sq_km": cell.area_sq_km,
                "incident_count": len(cell_incidents),
                "recent_incident_count": len(recent_incidents),
                "severe_incident_count": len(severe_incidents),
                "sighting_count": len(cell_sightings),
                "recent_sighting_count": len(recent_sightings),
                "spatial_density_per_sq_km": spatial_density,
                "historical_hotspot_score": historical_score,
                "historical_hotspot_level": historical_level,
                "predicted_risk_score": predicted_score,
                "risk_category": risk_category,
                "forecast_mode": zone_forecast_mode,
                "forecast_expected_incidents": expected_incidents,
                "temporal_recurrence_ratio": recurrence_ratio,
                "nearest_village_name": nearest_settlement.name if nearest_settlement else None,
                "nearest_village_distance_km": nearest_dist_km,
                "analysis_start_at": analysis_start,
                "analysis_end_at": now,
                "last_event_at": last_event_at,
                "contributing_factors": factors,
                "main_contributing_factors": main_factors,
            }
        )

    hotspots.sort(
        key=lambda z: (z["predicted_risk_score"], z["historical_hotspot_score"], z["cell_key"]),
        reverse=True,
    )

    return {
        "scoring_version": HOTSPOT_SCORING_VERSION,
        "grid_spec": {
            "grid_type": spec.grid_type,
            "cell_size_km": spec.cell_size_km,
            "cell_area_sq_km": spec.cell_area_sq_km,
            "ref_lat_deg": spec.ref_lat_deg,
            "crs": "EPSG:4326",
        },
        "analysis_start_at": analysis_start,
        "analysis_end_at": now,
        "reference_time": now,
        "forecast_mode": zone_forecast_mode,
        "forecast_sufficiency": sufficiency,
        "weights_used": active_weights,
        "weights_assumption_notice": WEIGHTS_ASSUMPTION_NOTICE,
        "settlement_data_available": settlement_data_available,
        "environmental_data_available": False,
        "hotspots": hotspots,
        "summary": {
            "hotspot_count": len(hotspots),
            "critical_count": sum(1 for h in hotspots if h["risk_category"] == "CRITICAL"),
            "high_count": sum(1 for h in hotspots if h["risk_category"] == "HIGH"),
            "medium_count": sum(1 for h in hotspots if h["risk_category"] == "MEDIUM"),
            "low_count": sum(1 for h in hotspots if h["risk_category"] == "LOW"),
            "incidents_evaluated": len(scoped_incidents),
            "sightings_evaluated": len(scoped_sightings),
            "clusters_identified": len(distinct_clusters),
        },
    }


def evaluate_hotspot_temporal_validation(
    events: Sequence[HotspotEvent],
    *,
    settlements: Sequence[SettlementPoint] = (),
    cutoff_time: datetime,
    train_window_days: int = 180,
    eval_window_days: int = 30,
    recent_window_days: int = 30,
    grid_type: GridType = "hex",
    cell_size_km: float = 3.0,
    cluster_eps_km: float = 3.5,
    cluster_min_samples: int = 2,
    alert_threshold_score: float = 50.0,
    weights: Mapping[str, float] | None = None,
    min_train_events: int = 3,
) -> dict[str, Any]:
    """Leak-free temporal + spatial backtest validation of hotspot predictions.

    Data leakage safeguard:
    - Training events are STRICTLY ``train_start <= timestamp < cutoff_time``.
    - Held-out evaluation events are STRICTLY ``cutoff_time <= timestamp < cutoff_time + eval_window_days``.
    - Prediction scoring never sees any event at or after ``cutoff_time``.
    """
    cutoff = ensure_utc(cutoff_time)
    if cutoff is None:
        raise ValueError("cutoff_time must be a valid datetime.")

    train_start = cutoff - timedelta(days=max(7, int(train_window_days)))
    eval_end = cutoff + timedelta(days=max(1, int(eval_window_days)))

    valid_events = [
        e for e in events if is_valid_coordinate(e.latitude, e.longitude)
    ]
    train_events = [
        e for e in valid_events if train_start <= e.timestamp < cutoff
    ]
    eval_incidents = [
        e
        for e in valid_events
        if e.event_type == "incident" and cutoff <= e.timestamp < eval_end
    ]

    # Verify zero temporal leakage explicitly
    max_train_ts = max((e.timestamp for e in train_events), default=None)
    min_eval_ts = min((e.timestamp for e in eval_incidents), default=None)
    if max_train_ts is not None and max_train_ts >= cutoff:
        raise RuntimeError("Temporal leakage detected: training timestamp >= cutoff_time.")
    if min_eval_ts is not None and min_eval_ts < cutoff:
        raise RuntimeError("Temporal leakage detected: evaluation timestamp < cutoff_time.")

    base_meta = {
        "evaluated": False,
        "leakage_free_verified": True,
        "cutoff_time": cutoff,
        "train_window_start": train_start,
        "train_window_end": cutoff,
        "eval_window_start": cutoff,
        "eval_window_end": eval_end,
        "alert_threshold_score": float(alert_threshold_score),
        "train_events_count": len(train_events),
        "eval_incidents_count": len(eval_incidents),
        "forecast_mode_evaluated": None,
        "metrics": {
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "tn": 0,
            "precision": None,
            "recall": None,
            "f1_score": None,
            "false_positive_rate": None,
            "spatial_hit_rate": None,
            "buffer_spatial_hit_rate": None,
            "prediction_accuracy_index": None,
        },
        "reason": None,
    }

    if len(train_events) < min_train_events or len(eval_incidents) == 0:
        reasons: list[str] = []
        if len(train_events) < min_train_events:
            reasons.append(
                f"Only {len(train_events)} historical training event(s) before cutoff (need >= {min_train_events})."
            )
        if len(eval_incidents) == 0:
            reasons.append(
                f"Zero verified incidents occurred in the held-out {eval_window_days}-day evaluation window."
            )
        base_meta["reason"] = " ".join(reasons) + " Evaluation metrics intentionally omitted."
        return base_meta

    # Fix a single shared projection reference latitude strictly from training events
    # so evaluation points never influence grid construction!
    ref_lat = infer_reference_latitude([(e.latitude, e.longitude) for e in train_events])
    spec = GridSpec(grid_type=grid_type, cell_size_km=cell_size_km, ref_lat_deg=ref_lat)

    # Train strictly before cutoff (reference_time = cutoff - 1 microsecond)
    train_ref = cutoff - timedelta(microseconds=1)
    train_result = compute_hotspot_grid_analysis(
        train_events,
        settlements=settlements,
        reference_time=train_ref,
        lookback_days=train_window_days,
        recent_window_days=recent_window_days,
        forecast_horizon_days=eval_window_days,
        grid_type=grid_type,
        cell_size_km=cell_size_km,
        cluster_eps_km=cluster_eps_km,
        cluster_min_samples=cluster_min_samples,
        weights=weights,
        ref_lat_deg=ref_lat,
    )

    predicted_by_cell: dict[str, dict[str, Any]] = {
        h["cell_key"]: h for h in train_result["hotspots"]
    }
    predicted_positive_cells = {
        key
        for key, h in predicted_by_cell.items()
        if h["predicted_risk_score"] >= float(alert_threshold_score)
    }

    # Map held-out future incidents onto the exact same training grid
    actual_positive_cells: set[str] = set()
    eval_incident_cells: list[tuple[HotspotEvent, GridCell]] = []
    for inc in eval_incidents:
        c = assign_point_to_grid_cell(inc.latitude, inc.longitude, spec)
        actual_positive_cells.add(c.cell_key)
        eval_incident_cells.append((inc, c))

    # Build bounded spatial universe: active train cells + 1-ring spatial neighborhood + actual eval cells
    universe_keys: set[str] = set(predicted_by_cell.keys()) | set(actual_positive_cells)
    for h in train_result["hotspots"]:
        parts = h["cell_key"].split(":")
        c_obj = build_grid_cell_from_indices(int(parts[1]), int(parts[2]), spec)
        for na, nb in neighbor_cell_indices(c_obj):
            nc = build_grid_cell_from_indices(na, nb, spec)
            universe_keys.add(nc.cell_key)

    tp = sum(1 for k in universe_keys if k in predicted_positive_cells and k in actual_positive_cells)
    fp = sum(1 for k in universe_keys if k in predicted_positive_cells and k not in actual_positive_cells)
    fn = sum(1 for k in universe_keys if k not in predicted_positive_cells and k in actual_positive_cells)
    tn = sum(1 for k in universe_keys if k not in predicted_positive_cells and k not in actual_positive_cells)

    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None
    f1_score = (
        round((2.0 * precision * recall) / (precision + recall), 4)
        if precision is not None and recall is not None and (precision + recall) > 0.0
        else (0.0 if precision is not None and recall is not None else None)
    )
    fpr = round(fp / (fp + tn), 4) if (fp + tn) > 0 else None

    # Spatial validation metrics: exact cell hit rate, 1-cell buffer hit rate, and PAI
    exact_hits = sum(1 for _inc, c in eval_incident_cells if c.cell_key in predicted_positive_cells)
    spatial_hit_rate = round(exact_hits / len(eval_incident_cells), 4)

    pred_centroids = [
        (predicted_by_cell[k]["center_lat"], predicted_by_cell[k]["center_lng"])
        for k in predicted_positive_cells
    ]
    buffer_hits = 0
    buffer_radius_km = cell_size_km * 1.15
    for inc, c in eval_incident_cells:
        if c.cell_key in predicted_positive_cells:
            buffer_hits += 1
        elif any(
            haversine_km(inc.latitude, inc.longitude, plat, plng) <= buffer_radius_km
            for plat, plng in pred_centroids
        ):
            buffer_hits += 1
    buffer_hit_rate = round(buffer_hits / len(eval_incident_cells), 4)

    area_fraction = (
        len(predicted_positive_cells) / float(len(universe_keys))
        if universe_keys
        else 0.0
    )
    pai = round(spatial_hit_rate / area_fraction, 4) if area_fraction > 0.0 else None

    base_meta.update(
        {
            "evaluated": True,
            "forecast_mode_evaluated": train_result["forecast_mode"],
            "spatial_universe_cells": len(universe_keys),
            "predicted_hotspot_cells": len(predicted_positive_cells),
            "actual_incident_cells": len(actual_positive_cells),
            "metrics": {
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "tn": tn,
                "precision": precision,
                "recall": recall,
                "f1_score": f1_score,
                "false_positive_rate": fpr,
                "spatial_hit_rate": spatial_hit_rate,
                "buffer_spatial_hit_rate": buffer_hit_rate,
                "prediction_accuracy_index": pai,
            },
            "reason": None,
        }
    )
    return base_meta
