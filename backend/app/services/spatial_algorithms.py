"""Pure-Python spatial, trajectory, HMM/Viterbi, DBSCAN, KDE, and explainable risk algorithms.

Kept strictly free of database/SQLAlchemy dependencies so:
1. Production services (animal_movement_service, conflict_prediction_service) reuse one
   authoritative mathematical implementation alongside PostGIS spatial filters.
2. Deterministic unit tests can verify every spatial/temporal calculation directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from typing import Any, Mapping, Sequence


SCORING_VERSION = "wicps-explainable-baseline-v1.0"
INFERRED_ROUTE_LABEL = "Inferred displacement between observations (not verified GPS tracking)"
ALLOWED_HORIZON_HOURS: tuple[int, ...] = (24, 48, 72)


def validate_horizon_hours(value: int) -> int:
    """Validate that a parsed forecast horizon integer is strictly 24, 48, or 72."""
    if isinstance(value, bool) or value not in ALLOWED_HORIZON_HOURS:
        raise ValueError("Input should be 24, 48 or 72")
    return value

# Default configurable scoring weights (sum to 100 max raw points before calibration/clamping)
DEFAULT_RISK_WEIGHTS: dict[str, float] = {
    "historical_incidents": 30.0,
    "recent_confirmed_sightings": 26.0,
    "provisional_sightings": 8.0,  # Strictly lower than confirmed sightings
    "settlement_proximity": 16.0,
    "species_conflict_profile": 10.0,
    "temporal_activity_pattern": 10.0,
}

# Evidence-backed relative conflict potential modifier per species (0.25..1.0)
SPECIES_CONFLICT_PROFILE: dict[str, float] = {
    "asian elephant": 1.00,
    "bengal tiger": 0.95,
    "indian leopard": 0.90,
    "sloth bear": 0.80,
    "wild boar": 0.65,
    "gaur": 0.60,
    "indian wolf": 0.70,
    "striped hyena": 0.55,
    "nilgai": 0.45,
}

# Horizon-specific time decay half-lives (hours) and lookahead expansion factors
HORIZON_PROFILES: dict[int, dict[str, float]] = {
    24: {
        "sighting_half_life_hours": 36.0,
        "incident_half_life_hours": 24.0 * 21.0,
        "recent_emphasis": 1.12,
        "historical_emphasis": 0.90,
        "radius_km": 4.0,
    },
    48: {
        "sighting_half_life_hours": 64.0,
        "incident_half_life_hours": 24.0 * 35.0,
        "recent_emphasis": 1.00,
        "historical_emphasis": 1.00,
        "radius_km": 5.0,
    },
    72: {
        "sighting_half_life_hours": 96.0,
        "incident_half_life_hours": 24.0 * 55.0,
        "recent_emphasis": 0.88,
        "historical_emphasis": 1.10,
        "radius_km": 6.0,
    },
}


def ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def resolve_forecast_time_bounds(
    *,
    reference_time: datetime | None = None,
    date_to: datetime | None = None,
) -> tuple[datetime, datetime]:
    """Resolve `(reference_utc, effective_upper_utc)` with strict upper-bound clamping.

    Guarantees that `effective_upper_utc <= reference_utc`:
    - When `date_to` is omitted, defaults to `reference_utc`.
    - When `date_to` exceeds `reference_utc`, clamps to `reference_utc` so future
      events can never leak into a historical or anchored forecast.
    """
    ref_utc = ensure_utc(reference_time) or datetime.now(timezone.utc)
    dt_utc = ensure_utc(date_to)
    if dt_utc is None or dt_utc > ref_utc:
        return ref_utc, ref_utc
    return ref_utc, dt_utc


def normalize_and_filter_signal_timestamp(
    raw_timestamp: datetime | None,
    *,
    upper_bound: datetime,
) -> tuple[datetime | None, str | None]:
    """Normalize a signal timestamp to UTC and reject missing or future timestamps.

    Returns:
        `(utc_timestamp, None)` when eligible (`utc_timestamp <= upper_bound_utc`),
        `(None, "missing_timestamp")` when `raw_timestamp is None`, or
        `(None, "future_timestamp")` when `utc_timestamp > upper_bound_utc`.
    """
    ts_utc = ensure_utc(raw_timestamp)
    if ts_utc is None:
        return None, "missing_timestamp"
    upper_utc = ensure_utc(upper_bound)
    assert upper_utc is not None
    if ts_utc > upper_utc:
        return None, "future_timestamp"
    return ts_utc, None


def is_valid_coordinate(latitude: float | None, longitude: float | None) -> bool:
    """Rejects missing, non-finite, out-of-range, and (0, 0) placeholder coordinates."""
    if latitude is None or longitude is None:
        return False
    try:
        lat = float(latitude)
        lng = float(longitude)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return False
    if lat < -90.0 or lat > 90.0 or lng < -180.0 or lng > 180.0:
        return False
    if abs(lat) < 1e-6 and abs(lng) < 1e-6:
        return False
    return True


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in kilometers."""
    r_km = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    )
    return 2.0 * r_km * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def classify_risk_category(score: float) -> str:
    """Maps normalized 0-100 risk score into Low / Medium / High / Critical."""
    clamped = max(0.0, min(100.0, float(score)))
    if clamped >= 75.0:
        return "Critical"
    if clamped >= 50.0:
        return "High"
    if clamped >= 25.0:
        return "Medium"
    return "Low"


def exponential_time_decay(age_hours: float, half_life_hours: float) -> float:
    """Smooth exponential decay weight in (0, 1]."""
    if half_life_hours <= 0:
        return 1.0
    safe_age = max(0.0, float(age_hours))
    return float(0.5 ** (safe_age / float(half_life_hours)))


@dataclass(frozen=True)
class ObservationPoint:
    observation_id: str
    observed_at: datetime
    latitude: float | None
    longitude: float | None
    source_type: str
    confidence_category: str  # confirmed | provisional | rejected
    source_record_id: str | None = None
    source_dedup_key: str | None = None
    location_name: str | None = None
    species: str | None = None
    confidence_score: float | None = None
    similarity_score: float | None = None
    review_status: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TrajectorySegment:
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
    apparent_displacement_kmh: float | None
    label: str
    flags: tuple[str, ...] = ()


def deduplicate_observations(
    observations: Sequence[ObservationPoint],
) -> tuple[list[ObservationPoint], int]:
    """Deterministically deduplicates repeated observations without mutating input.

    Deduplication key precedence:
    1. Explicit `source_dedup_key` when present.
    2. `(source_type, source_record_id, utc_timestamp_second, rounded_lat_4dp, rounded_lng_4dp)`.
    """
    seen: set[str] = set()
    unique: list[ObservationPoint] = []
    duplicates = 0

    # Deterministic order prior to deduplication: timestamp ascending, then observation_id
    ordered = sorted(
        observations,
        key=lambda o: (
            ensure_utc(o.observed_at) or datetime.min.replace(tzinfo=timezone.utc),
            o.observation_id,
        ),
    )

    for obs in ordered:
        obs_dt = ensure_utc(obs.observed_at)
        ts_key = obs_dt.strftime("%Y-%m-%dT%H:%M:%S") if obs_dt else "none"
        lat_key = f"{obs.latitude:.4f}" if is_valid_coordinate(obs.latitude, obs.longitude) else "invalid"
        lng_key = f"{obs.longitude:.4f}" if is_valid_coordinate(obs.latitude, obs.longitude) else "invalid"

        if obs.source_dedup_key and obs.source_dedup_key.strip():
            dedup_sig = f"key:{obs.source_dedup_key.strip()}"
        elif obs.source_record_id:
            dedup_sig = f"rec:{obs.source_type}:{obs.source_record_id}:{ts_key}:{lat_key}:{lng_key}"
        else:
            dedup_sig = f"raw:{obs.source_type}:{ts_key}:{lat_key}:{lng_key}"

        if dedup_sig in seen:
            duplicates += 1
            continue
        seen.add(dedup_sig)
        unique.append(obs)

    return unique, duplicates


def build_inferred_trajectory(
    confirmed_observations: Sequence[ObservationPoint],
    *,
    max_plausible_speed_kmh: float = 45.0,
    large_jump_km: float = 35.0,
    min_elapsed_hours_for_rate: float = 0.05,
) -> dict[str, Any]:
    """Constructs an honest inferred displacement trajectory from CONFIRMED observations only.

    - Rejects invalid coordinates.
    - Deduplicates repeated observations.
    - Never fabricates intermediate points or exact travel paths.
    - Marks `insufficient_observations=True` when fewer than 2 valid confirmed points exist.
    - Flags suspicious timestamps, duplicate timestamps, large spatial jumps, and implausible speeds.
    """
    deduped, duplicate_count = deduplicate_observations(confirmed_observations)

    valid_points: list[ObservationPoint] = []
    invalid_coord_count = 0
    for obs in deduped:
        if obs.confidence_category != "confirmed":
            continue
        if not is_valid_coordinate(obs.latitude, obs.longitude):
            invalid_coord_count += 1
            continue
        valid_points.append(obs)

    valid_points.sort(
        key=lambda o: (
            ensure_utc(o.observed_at) or datetime.min.replace(tzinfo=timezone.utc),
            o.observation_id,
        )
    )

    if len(valid_points) < 2:
        return {
            "route_label": INFERRED_ROUTE_LABEL,
            "insufficient_observations": True,
            "valid_confirmed_count": len(valid_points),
            "invalid_coordinate_count": invalid_coord_count,
            "deduplicated_count": duplicate_count,
            "total_inferred_displacement_km": 0.0,
            "segments": [],
            "flagged_anomalies": [],
            "ordered_observations": valid_points,
        }

    segments: list[TrajectorySegment] = []
    anomalies: list[dict[str, Any]] = []
    total_km = 0.0

    for idx in range(1, len(valid_points)):
        prev_obs = valid_points[idx - 1]
        curr_obs = valid_points[idx]
        prev_dt = ensure_utc(prev_obs.observed_at)
        curr_dt = ensure_utc(curr_obs.observed_at)
        assert prev_dt is not None and curr_dt is not None
        assert prev_obs.latitude is not None and prev_obs.longitude is not None
        assert curr_obs.latitude is not None and curr_obs.longitude is not None

        dist_km = haversine_km(
            prev_obs.latitude,
            prev_obs.longitude,
            curr_obs.latitude,
            curr_obs.longitude,
        )
        elapsed_hours = (curr_dt - prev_dt).total_seconds() / 3600.0
        flags: list[str] = []

        if elapsed_hours < 0:
            flags.append("suspicious_timestamp")
        elif elapsed_hours == 0:
            if dist_km > 0.2:
                flags.append("duplicate_timestamp_spatial_conflict")
            else:
                flags.append("duplicate_timestamp")

        if dist_km >= large_jump_km:
            flags.append("large_spatial_jump")

        apparent_rate: float | None = None
        if elapsed_hours >= min_elapsed_hours_for_rate:
            raw_rate = dist_km / elapsed_hours
            if raw_rate > max_plausible_speed_kmh:
                flags.append("implausible_displacement_rate")
                apparent_rate = None
            else:
                apparent_rate = round(raw_rate, 2)
        elif dist_km > 0.5 and elapsed_hours > 0:
            flags.append("short_interval_rate_omitted")

        total_km += dist_km
        seg = TrajectorySegment(
            from_observation_id=prev_obs.observation_id,
            to_observation_id=curr_obs.observation_id,
            from_observed_at=prev_dt,
            to_observed_at=curr_dt,
            from_lat=round(float(prev_obs.latitude), 6),
            from_lng=round(float(prev_obs.longitude), 6),
            to_lat=round(float(curr_obs.latitude), 6),
            to_lng=round(float(curr_obs.longitude), 6),
            distance_km=round(dist_km, 3),
            elapsed_hours=round(max(0.0, elapsed_hours), 3),
            apparent_displacement_kmh=apparent_rate,
            label=INFERRED_ROUTE_LABEL,
            flags=tuple(flags),
        )
        segments.append(seg)

        if flags:
            anomalies.append(
                {
                    "from_observation_id": prev_obs.observation_id,
                    "to_observation_id": curr_obs.observation_id,
                    "distance_km": seg.distance_km,
                    "elapsed_hours": seg.elapsed_hours,
                    "flags": flags,
                }
            )

    return {
        "route_label": INFERRED_ROUTE_LABEL,
        "insufficient_observations": False,
        "valid_confirmed_count": len(valid_points),
        "invalid_coordinate_count": invalid_coord_count,
        "deduplicated_count": duplicate_count,
        "total_inferred_displacement_km": round(total_km, 3),
        "segments": segments,
        "flagged_anomalies": anomalies,
        "ordered_observations": valid_points,
    }


def estimate_movement_states_hmm(
    segments: Sequence[TrajectorySegment],
    *,
    min_transitions: int = 5,
) -> dict[str, Any]:
    """Advisory 3-state Hidden Markov Model decoded via log-space Viterbi.

    Evaluated ONLY when at least `min_transitions` mathematically meaningful confirmed
    transitions exist. Strictly separate from identity verification (never modifies
    Re-ID decisions or auto-confirms identities).
    """
    valid_segments = [
        seg
        for seg in segments
        if seg.elapsed_hours > 0
        and "implausible_displacement_rate" not in seg.flags
        and "suspicious_timestamp" not in seg.flags
    ]
    if len(valid_segments) < min_transitions:
        return {
            "evaluated": False,
            "advisory_only": True,
            "affects_identity_verification": False,
            "min_transitions_required": min_transitions,
            "valid_transitions_available": len(valid_segments),
            "dominant_state": None,
            "states": [],
            "note": (
                f"Requires at least {min_transitions} valid confirmed movement transitions "
                f"(currently {len(valid_segments)}). Movement state estimation omitted."
            ),
        }

    # 3 discrete hidden states: resident_foraging, corridor_transit, wide_ranging
    state_names = ("resident_foraging", "corridor_transit", "wide_ranging")
    init_probs = (0.50, 0.35, 0.15)
    transition_matrix = (
        (0.70, 0.25, 0.05),
        (0.25, 0.55, 0.20),
        (0.10, 0.35, 0.55),
    )

    # Discretize each transition into 3 step-distance emission buckets:
    # 0 = local (<1.5 km), 1 = moderate (1.5-6.0 km), 2 = long (>6.0 km)
    emission_matrix = (
        (0.75, 0.20, 0.05),  # resident_foraging
        (0.20, 0.60, 0.20),  # corridor_transit
        (0.05, 0.25, 0.70),  # wide_ranging
    )

    obs_bins: list[int] = []
    for seg in valid_segments:
        if seg.distance_km < 1.5:
            obs_bins.append(0)
        elif seg.distance_km <= 6.0:
            obs_bins.append(1)
        else:
            obs_bins.append(2)

    n_states = len(state_names)
    n_obs = len(obs_bins)
    dp: list[list[float]] = [[-math.inf] * n_states for _ in range(n_obs)]
    backptr: list[list[int]] = [[0] * n_states for _ in range(n_obs)]

    for s in range(n_states):
        dp[0][s] = math.log(init_probs[s]) + math.log(emission_matrix[s][obs_bins[0]])

    for t in range(1, n_obs):
        em_bin = obs_bins[t]
        for curr_s in range(n_states):
            best_score = -math.inf
            best_prev = 0
            em_log = math.log(emission_matrix[curr_s][em_bin])
            for prev_s in range(n_states):
                cand = dp[t - 1][prev_s] + math.log(transition_matrix[prev_s][curr_s]) + em_log
                if cand > best_score:
                    best_score = cand
                    best_prev = prev_s
            dp[t][curr_s] = best_score
            backptr[t][curr_s] = best_prev

    last_state = max(range(n_states), key=lambda s: dp[n_obs - 1][s])
    path = [0] * n_obs
    path[n_obs - 1] = last_state
    for t in range(n_obs - 2, -1, -1):
        path[t] = backptr[t + 1][path[t + 1]]

    decoded_states = []
    counts: dict[str, int] = {}
    for seg, state_idx in zip(valid_segments, path):
        st_name = state_names[state_idx]
        counts[st_name] = counts.get(st_name, 0) + 1
        decoded_states.append(
            {
                "from_observation_id": seg.from_observation_id,
                "to_observation_id": seg.to_observation_id,
                "state": st_name,
                "distance_km": seg.distance_km,
                "elapsed_hours": seg.elapsed_hours,
            }
        )

    dominant_state = max(counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
    return {
        "evaluated": True,
        "advisory_only": True,
        "affects_identity_verification": False,
        "min_transitions_required": min_transitions,
        "valid_transitions_available": len(valid_segments),
        "dominant_state": dominant_state,
        "states": decoded_states,
        "note": (
            "Advisory Viterbi movement-state estimate derived strictly from confirmed "
            "observation displacements. Does not imply verified GPS tracking or alter identity verification."
        ),
    }


def normalize_dbscan_parameters(
    *,
    eps_km: float = 3.0,
    min_samples: int = 2,
) -> tuple[float, int]:
    """Validates and converts kilometer-based DBSCAN thresholds to PostGIS (eps_meters, minpoints).

    PostGIS `ST_ClusterDBSCAN(geometry, eps double precision, minpoints integer)` expects
    a positive double-precision distance in the geometry's units (meters in EPSG:3857)
    and a positive integer `minpoints`.
    """
    if isinstance(eps_km, bool) or not isinstance(eps_km, (int, float)) or not math.isfinite(float(eps_km)):
        raise ValueError("eps_km must be a finite positive number.")
    eps_meters = float(eps_km) * 1000.0
    if eps_meters <= 0.0:
        raise ValueError("eps_km must be positive.")

    if isinstance(min_samples, bool) or not isinstance(min_samples, int):
        raise ValueError("min_samples must be an integer >= 1.")
    if min_samples < 1:
        raise ValueError("min_samples must be at least 1.")

    return eps_meters, int(min_samples)


def cluster_spatial_points_dbscan(
    points: Sequence[tuple[float, float]],
    *,
    eps_km: float = 3.0,
    min_samples: int = 2,
) -> list[int]:
    """Deterministic haversine DBSCAN returning cluster labels (-1 = noise)."""
    normalize_dbscan_parameters(eps_km=eps_km, min_samples=min_samples)
    n = len(points)
    if n == 0:
        return []
    labels = [-2] * n  # -2 = unvisited, -1 = noise

    def region_query(idx: int) -> list[int]:
        lat_i, lng_i = points[idx]
        neighbors: list[int] = []
        for j in range(n):
            if haversine_km(lat_i, lng_i, points[j][0], points[j][1]) <= eps_km:
                neighbors.append(j)
        return neighbors

    cluster_id = 0
    for i in range(n):
        if labels[i] != -2:
            continue
        neighbors = region_query(i)
        if len(neighbors) < min_samples:
            labels[i] = -1
            continue

        labels[i] = cluster_id
        queue = list(neighbors)
        q_idx = 0
        while q_idx < len(queue):
            curr = queue[q_idx]
            q_idx += 1
            if labels[curr] == -1:
                labels[curr] = cluster_id
            if labels[curr] != -2:
                continue
            labels[curr] = cluster_id
            curr_neighbors = region_query(curr)
            if len(curr_neighbors) >= min_samples:
                for nb in curr_neighbors:
                    if nb not in queue:
                        queue.append(nb)
        cluster_id += 1

    return labels


def grid_cell_indices(lat: float, lng: float, cell_size_deg: float = 0.03) -> tuple[int, int]:
    """Broad spatial grid bin (~3.3 km at Indian latitudes)."""
    return (math.floor(lat / cell_size_deg), math.floor(lng / cell_size_deg))


def grid_cell_polygon(
    lat_idx: int,
    lng_idx: int,
    cell_size_deg: float = 0.03,
) -> list[list[float]]:
    """Returns a closed [lat, lng] polygon representing a broad grid estimate cell."""
    lat_min = round(lat_idx * cell_size_deg, 6)
    lat_max = round((lat_idx + 1) * cell_size_deg, 6)
    lng_min = round(lng_idx * cell_size_deg, 6)
    lng_max = round((lng_idx + 1) * cell_size_deg, 6)
    return [
        [lat_min, lng_min],
        [lat_max, lng_min],
        [lat_max, lng_max],
        [lat_min, lng_max],
        [lat_min, lng_min],
    ]


def compute_gaussian_kde_intensity(
    target_lat: float,
    target_lng: float,
    weighted_points: Sequence[tuple[float, float, float]],
    *,
    bandwidth_km: float = 3.5,
    min_points: int = 3,
) -> float | None:
    """Gaussian Kernel Density Estimation intensity around a target location.

    Returns None when data volume is below `min_points` so callers explicitly know
    KDE was not applied on sparse data.
    """
    if len(weighted_points) < min_points or bandwidth_km <= 0:
        return None
    two_bw_sq = 2.0 * (bandwidth_km ** 2)
    intensity = 0.0
    for lat, lng, weight in weighted_points:
        if weight <= 0 or not is_valid_coordinate(lat, lng):
            continue
        dist_km = haversine_km(target_lat, target_lng, lat, lng)
        intensity += weight * math.exp(-(dist_km ** 2) / two_bw_sq)
    return round(intensity, 4)


def compute_temporal_activity_modifier(
    event_timestamps: Sequence[datetime],
    reference_time: datetime,
    *,
    horizon_hours: int = 24,
    min_records: int = 6,
) -> dict[str, Any]:
    """Extracts time-of-day and seasonal activity signal strictly from real records.

    - Time-of-day pattern evaluated only when >= `min_records` timestamps exist.
    - Seasonal pattern evaluated only when records span >= 60 distinct calendar days.
    """
    ref = ensure_utc(reference_time) or datetime.now(timezone.utc)
    valid_dts = [ensure_utc(dt) for dt in event_timestamps if dt is not None]
    valid_dts = [dt for dt in valid_dts if dt is not None]

    if len(valid_dts) < min_records:
        return {
            "normalized_score": 0.0,
            "diurnal_evaluated": False,
            "seasonal_evaluated": False,
            "peak_window": None,
            "explanation": (
                f"Insufficient historical timestamps ({len(valid_dts)}/{min_records}) "
                "to estimate time-of-day or seasonal activity patterns."
            ),
        }

    # 4 diurnal buckets: Night (21-04), Dawn (05-08), Day (09-16), Dusk (17-20)
    def bucket(hr: int) -> str:
        if hr >= 21 or hr <= 4:
            return "night_21_04"
        if 5 <= hr <= 8:
            return "dawn_05_08"
        if 9 <= hr <= 16:
            return "day_09_16"
        return "dusk_17_20"

    bucket_counts: dict[str, int] = {}
    for dt in valid_dts:
        b = bucket(dt.hour)
        bucket_counts[b] = bucket_counts.get(b, 0) + 1

    peak_bucket, peak_count = max(bucket_counts.items(), key=lambda kv: kv[1])
    peak_share = peak_count / len(valid_dts)
    # Uniform baseline across 4 buckets is 0.25; concentration above 0.25 indicates patterned activity
    diurnal_strength = max(0.0, min(1.0, (peak_share - 0.25) / 0.50))

    # Seasonal check only when historical span >= 60 days
    min_dt = min(valid_dts)
    max_dt = max(valid_dts)
    span_days = (max_dt - min_dt).total_seconds() / 86400.0
    seasonal_evaluated = span_days >= 60.0 and len(valid_dts) >= 12
    seasonal_strength = 0.0
    if seasonal_evaluated:
        ref_month = ref.month
        nearby_months = {((ref_month - 2) % 12) + 1, ref_month, (ref_month % 12) + 1}
        seasonal_matches = sum(1 for dt in valid_dts if dt.month in nearby_months)
        seasonal_share = seasonal_matches / len(valid_dts)
        # Uniform 3-of-12 months share is 0.25
        seasonal_strength = max(0.0, min(1.0, (seasonal_share - 0.25) / 0.50))

    # Longer horizons blend slightly more seasonal weight if available
    if seasonal_evaluated:
        s_w = 0.30 if horizon_hours == 24 else 0.40 if horizon_hours == 48 else 0.50
        combined = (1.0 - s_w) * diurnal_strength + s_w * seasonal_strength
    else:
        combined = diurnal_strength

    explanation = (
        f"Peak historical activity in {peak_bucket.replace('_', ' ')} "
        f"({peak_count}/{len(valid_dts)} events)."
    )
    if seasonal_evaluated:
        explanation += f" Multi-month seasonal alignment included ({int(span_days)}d span)."
    else:
        explanation += " Seasonal weight omitted (historical span < 60 days)."

    return {
        "normalized_score": round(max(0.0, min(1.0, combined)), 4),
        "diurnal_evaluated": True,
        "seasonal_evaluated": seasonal_evaluated,
        "peak_window": peak_bucket,
        "explanation": explanation,
    }


INCIDENT_DEDUP_RADIUS_KM = 0.15
INCIDENT_DEDUP_WINDOW_SECONDS = 900.0  # 15 minutes


def _record_merged_traceability(canonical: dict[str, Any], duplicate: Mapping[str, Any]) -> None:
    """Preserve dropped duplicate source identifiers on the kept canonical signal."""
    dup_id = duplicate.get("id")
    if dup_id is not None and str(dup_id).strip():
        dup_id_str = str(dup_id).strip()
        canon_id_str = str(canonical.get("id") or "").strip()
        if dup_id_str != canon_id_str:
            merged_ids = canonical.setdefault("merged_duplicate_ids", [])
            if dup_id_str not in merged_ids:
                merged_ids.append(dup_id_str)

    dup_code = duplicate.get("code")
    if dup_code is not None and str(dup_code).strip():
        dup_code_str = str(dup_code).strip()
        canon_code_str = str(canonical.get("code") or "").strip()
        if dup_code_str != canon_code_str:
            merged_codes = canonical.setdefault("merged_duplicate_codes", [])
            if dup_code_str not in merged_codes:
                merged_codes.append(dup_code_str)


def _incident_primary_sort_key(sig: Mapping[str, Any]) -> tuple[Any, ...]:
    """Deterministic key for selecting the canonical primary record in a duplicate incident group.

    Order of preference (completely independent of input ordering):
    1. Record carrying a persisted `content_fingerprint` (canonical ingested provenance)
       over un-fingerprinted manual duplicates.
    2. Record carrying an explicit `dedup_key`.
    3. Earliest valid UTC timestamp (original occurrence time).
    4. Lexicographically smallest non-empty incident `code`, then `id`, then coordinates.
    """
    fp = str(sig.get("content_fingerprint") or "").strip()
    explicit_key = str(sig.get("dedup_key") or "").strip()
    has_fp = 0 if fp else 1
    has_explicit = 0 if explicit_key else 1

    dt = ensure_utc(sig.get("timestamp"))
    ts_sort = (0, dt.timestamp()) if dt is not None else (1, math.inf)

    code = str(sig.get("code") or "").strip()
    code_sort = (0, code.lower(), code) if code else (1, "", "")

    sig_id = str(sig.get("id") or "").strip()
    id_sort = (0, sig_id) if sig_id else (1, "")

    lat = sig.get("latitude")
    lng = sig.get("longitude")
    coord_sort = (float(lat), float(lng)) if is_valid_coordinate(lat, lng) else (math.inf, math.inf)

    return (has_fp, has_explicit, ts_sort, code_sort, id_sort, coord_sort)


def _deduplicate_incident_signals(
    incident_signals: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Order-independent two-phase incident deduplication with deterministic primary selection.

    Phase 1: Merge exact duplicates sharing `dedup_key`, `content_fingerprint`, or `code`.
    Phase 2: Evaluate all incidents within identical `(species, incident_type)` buckets using
             distance <= `INCIDENT_DEDUP_RADIUS_KM` (150 m) and timestamp difference <=
             `INCIDENT_DEDUP_WINDOW_SECONDS` (15 min), uniting matching groups transitively
             via Disjoint Set Union (Union-Find) so results are invariant to input order.
    """
    n = len(incident_signals)
    if n == 0:
        return [], 0

    copies = [dict(raw) for raw in incident_signals]
    for item in copies:
        if isinstance(item.get("merged_duplicate_ids"), list):
            item["merged_duplicate_ids"] = list(item["merged_duplicate_ids"])
        if isinstance(item.get("merged_duplicate_codes"), list):
            item["merged_duplicate_codes"] = list(item["merged_duplicate_codes"])

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    # Phase 1: Exact identity / content_fingerprint / incident_code merges
    key_owner: dict[str, int] = {}
    for idx, sig in enumerate(copies):
        explicit_raw = sig.get("dedup_key")
        explicit_sig = f"k:{str(explicit_raw).strip()}" if (explicit_raw and str(explicit_raw).strip()) else None
        fp_raw = sig.get("content_fingerprint")
        fp_sig = f"fp:inc:{str(fp_raw).strip()}" if (fp_raw and str(fp_raw).strip()) else None
        code_raw = sig.get("code")
        code_sig = f"code:inc:{str(code_raw).strip().lower()}" if (code_raw and str(code_raw).strip()) else None

        for candidate_key in (explicit_sig, fp_sig, code_sig):
            if not candidate_key:
                continue
            prev = key_owner.get(candidate_key)
            if prev is None:
                key_owner[candidate_key] = idx
            else:
                union(prev, idx)

    # Phase 2: Spatio-temporal + attribute matching across all incidents in matching (species, incident_type)
    buckets: dict[tuple[str, str], list[tuple[float, float, float, int]]] = {}
    for idx, sig in enumerate(copies):
        dt = ensure_utc(sig.get("timestamp"))
        lat = sig.get("latitude")
        lng = sig.get("longitude")
        if dt is None or not is_valid_coordinate(lat, lng):
            continue
        sp = str(sig.get("species") or "unknown").strip().lower()
        inc_type = str(sig.get("incident_type") or "").strip().lower()
        buckets.setdefault((sp, inc_type), []).append((dt.timestamp(), float(lat), float(lng), idx))

    for members in buckets.values():
        if len(members) < 2:
            continue
        # Sort chronologically so sliding time-window scan is exact and O(k log k)
        members.sort(key=lambda entry: (entry[0], entry[1], entry[2], entry[3]))
        m_len = len(members)
        for i in range(m_len):
            ts_i, lat_i, lng_i, idx_i = members[i]
            for j in range(i + 1, m_len):
                ts_j, lat_j, lng_j, idx_j = members[j]
                if (ts_j - ts_i) > INCIDENT_DEDUP_WINDOW_SECONDS:
                    break
                if find(idx_i) == find(idx_j):
                    continue
                if haversine_km(lat_i, lng_i, lat_j, lng_j) <= INCIDENT_DEDUP_RADIUS_KM:
                    union(idx_i, idx_j)

    # Collect connected components and choose one deterministic primary per group
    components: dict[int, list[dict[str, Any]]] = {}
    for idx, sig in enumerate(copies):
        components.setdefault(find(idx), []).append(sig)

    kept_incidents: list[dict[str, Any]] = []
    dropped = 0
    for group in components.values():
        group.sort(key=_incident_primary_sort_key)
        canonical = group[0]
        for dup in group[1:]:
            dropped += 1
            _record_merged_traceability(canonical, dup)
        kept_incidents.append(canonical)

    # Deterministic output order (newest primary first, tie-broken by primary sort key)
    def _output_sort_key(sig: Mapping[str, Any]) -> tuple[Any, ...]:
        dt = ensure_utc(sig.get("timestamp"))
        neg_ts = -dt.timestamp() if dt is not None else math.inf
        return (neg_ts, _incident_primary_sort_key(sig))

    kept_incidents.sort(key=_output_sort_key)
    return kept_incidents, dropped


def deduplicate_conflict_signals(
    signals: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Deduplicates repeated sightings/incidents so duplicate triggers never inflate risk.

    - For `incident` signals (order-independent, two-phase):
      1. Merges exact duplicates sharing `dedup_key`, persisted `content_fingerprint`,
         or identical `code`.
      2. Evaluates remaining/all incidents within identical `(species, incident_type)` groups
         using coordinates within 150 m (`INCIDENT_DEDUP_RADIUS_KM`) and timestamps within
         15 minutes (`INCIDENT_DEDUP_WINDOW_SECONDS`), uniting matching groups transitively.
      3. Deterministically selects one primary record per group (preferring persisted
         `content_fingerprint`, earliest UTC timestamp, and smallest incident code) regardless
         of input ordering. Distinct nearby incidents (different type, different species,
         >150 m apart, or >15 min apart) are preserved separately.
    - For non-incident signals (sightings/embeddings):
      Uses explicit `dedup_key` if available, else
      `(signal_type, species_lower, rounded_lat_3dp, rounded_lng_3dp, 30min_time_bucket)`.
    - Preserves dropped source record traceability (`merged_duplicate_ids` and
      `merged_duplicate_codes`) on the kept canonical signal without mutating inputs.
    """
    incident_inputs: list[Mapping[str, Any]] = []
    other_inputs: list[Mapping[str, Any]] = []

    for raw in signals:
        st = str(raw.get("signal_type") or "unknown").strip().lower()
        if st == "incident":
            incident_inputs.append(raw)
        else:
            other_inputs.append(raw)

    kept_incidents, dropped = _deduplicate_incident_signals(incident_inputs)

    seen: dict[str, dict[str, Any]] = {}
    kept_others: list[dict[str, Any]] = []
    for idx, raw in enumerate(other_inputs):
        sig = dict(raw)
        if isinstance(sig.get("merged_duplicate_ids"), list):
            sig["merged_duplicate_ids"] = list(sig["merged_duplicate_ids"])
        if isinstance(sig.get("merged_duplicate_codes"), list):
            sig["merged_duplicate_codes"] = list(sig["merged_duplicate_codes"])
        st = str(sig.get("signal_type") or "unknown").strip().lower()
        sp = str(sig.get("species") or "unknown").strip().lower()
        explicit_key = sig.get("dedup_key")
        explicit_sig = f"k:{str(explicit_key).strip()}" if (explicit_key and str(explicit_key).strip()) else None

        if explicit_sig:
            key = explicit_sig
        else:
            dt = ensure_utc(sig.get("timestamp"))
            if dt is None:
                # Never collapse distinct records that lack timestamps into a shared epoch bucket
                key = f"s:{st}:{sp}:missing_ts:{sig.get('id') or idx}"
            else:
                bucket_30m = int(dt.timestamp() // 1800)
                lat = sig.get("latitude")
                lng = sig.get("longitude")
                lat_s = f"{float(lat):.3f}" if is_valid_coordinate(lat, lng) else "na"
                lng_s = f"{float(lng):.3f}" if is_valid_coordinate(lat, lng) else "na"
                key = f"s:{st}:{sp}:{lat_s}:{lng_s}:{bucket_30m}"

        if key in seen:
            dropped += 1
            _record_merged_traceability(seen[key], sig)
            continue
        seen[key] = sig
        kept_others.append(sig)

    return kept_incidents + kept_others, dropped


def score_conflict_risk_zone(
    *,
    horizon_hours: int,
    incident_decay_sum: float,
    incident_count: int,
    severe_incident_count: int,
    confirmed_sighting_decay_sum: float,
    confirmed_sighting_count: int,
    provisional_sighting_decay_sum: float,
    provisional_sighting_count: int,
    nearest_village_distance_km: float | None,
    nearest_village_name: str | None,
    dominant_species: str | None,
    temporal_activity: Mapping[str, Any],
    kde_intensity: float | None = None,
    weights: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Computes an explainable 0-100 baseline heuristic risk score and factor breakdown.

    Guardrails:
    - Explicitly returns `is_heuristic_score=True` and `calibrated_probability=None`.
    - Provisional sightings carry strictly lower weight than confirmed sightings and alone
      cannot push a zone into Critical (>=75).
    - No evidence (0 incidents, 0 confirmed, 0 provisional) always returns score 0.0 (Low).
    """
    if horizon_hours not in HORIZON_PROFILES:
        raise ValueError(f"Unsupported forecast horizon: {horizon_hours}. Expected 24, 48, or 72.")

    w = dict(DEFAULT_RISK_WEIGHTS)
    if weights:
        w.update(weights)

    profile = HORIZON_PROFILES[horizon_hours]

    if incident_count == 0 and confirmed_sighting_count == 0 and provisional_sighting_count == 0:
        return {
            "risk_score": 0.0,
            "risk_category": "Low",
            "is_heuristic_score": True,
            "calibrated_probability": None,
            "scoring_version": SCORING_VERSION,
            "contributing_factors": [],
        }

    # 1. Historical incident density (saturating curve so extreme clusters stay bounded)
    severity_boost = 1.0 + min(0.35, severe_incident_count * 0.12)
    incident_norm = 1.0 - math.exp(-0.55 * incident_decay_sum * severity_boost * profile["historical_emphasis"])
    incident_pts = round(w["historical_incidents"] * incident_norm, 2)

    # 2. Recent confirmed sightings (blended with KDE concentration when sample volume supports it)
    kde_bonus = 0.0
    if kde_intensity is not None and confirmed_sighting_count > 0:
        kde_bonus = min(0.25, 0.12 * math.log1p(kde_intensity))
    confirmed_norm = min(
        1.0,
        (1.0 - math.exp(-0.75 * confirmed_sighting_decay_sum * profile["recent_emphasis"])) + kde_bonus,
    )
    confirmed_pts = round(w["recent_confirmed_sightings"] * confirmed_norm, 2)

    # 3. Provisional sightings (strictly lower weight and capped influence)
    provisional_norm = 1.0 - math.exp(-0.45 * provisional_sighting_decay_sum * profile["recent_emphasis"])
    provisional_pts = round(w["provisional_sightings"] * provisional_norm, 2)

    # 4. Settlement / village proximity (within 10 km contributes progressively)
    if nearest_village_distance_km is not None and math.isfinite(nearest_village_distance_km):
        prox_norm = max(0.0, min(1.0, 1.0 - (nearest_village_distance_km / 10.0)))
    else:
        prox_norm = 0.0
    prox_pts = round(w["settlement_proximity"] * prox_norm, 2)

    # 5. Species historical conflict profile
    sp_key = (dominant_species or "").strip().lower()
    sp_norm = SPECIES_CONFLICT_PROFILE.get(sp_key, 0.45 if sp_key else 0.0)
    species_pts = round(w["species_conflict_profile"] * sp_norm, 2)

    # 6. Temporal activity pattern (only when real historical timestamps support it)
    temporal_norm = float(temporal_activity.get("normalized_score") or 0.0)
    temporal_pts = round(w["temporal_activity_pattern"] * max(0.0, min(1.0, temporal_norm)), 2)

    raw_total = incident_pts + confirmed_pts + provisional_pts + prox_pts + species_pts + temporal_pts

    # Provisional-only safety cap: unconfirmed sightings alone cannot trigger High/Critical escalation
    provisional_only_capped = False
    if incident_count == 0 and confirmed_sighting_count == 0 and provisional_sighting_count > 0:
        if raw_total > 42.0:
            raw_total = 42.0
            provisional_only_capped = True

    final_score = round(max(0.0, min(100.0, raw_total)), 1)
    category = classify_risk_category(final_score)

    factors = [
        {
            "factor_key": "historical_incidents",
            "label": "Historical Conflict Incidents",
            "weight": w["historical_incidents"],
            "contribution_points": incident_pts,
            "raw_value": f"{incident_count} incidents ({severe_incident_count} high/critical)",
            "explanation": (
                f"Time-decayed incident intensity ({incident_decay_sum:.2f}) over {horizon_hours}h horizon."
                if incident_count > 0
                else "No historical incidents recorded in this zone."
            ),
        },
        {
            "factor_key": "recent_confirmed_sightings",
            "label": "Recent Confirmed Sightings & Detections",
            "weight": w["recent_confirmed_sightings"],
            "contribution_points": confirmed_pts,
            "raw_value": f"{confirmed_sighting_count} confirmed observations",
            "explanation": (
                f"Time-decayed confirmed observations ({confirmed_sighting_decay_sum:.2f})"
                + (f", KDE intensity {kde_intensity:.2f}." if kde_intensity is not None else ".")
                if confirmed_sighting_count > 0
                else "No recent confirmed wildlife observations in this zone."
            ),
        },
        {
            "factor_key": "provisional_sightings",
            "label": "Provisional / Unconfirmed Sightings (Lower Weight)",
            "weight": w["provisional_sightings"],
            "contribution_points": provisional_pts,
            "raw_value": f"{provisional_sighting_count} provisional observations",
            "explanation": (
                "Weighted strictly lower than confirmed detections"
                + (" (capped because no confirmed sightings or incidents exist)." if provisional_only_capped else ".")
                if provisional_sighting_count > 0
                else "No provisional observations contributing to this zone."
            ),
        },
        {
            "factor_key": "settlement_proximity",
            "label": "Proximity to Villages / Settlements",
            "weight": w["settlement_proximity"],
            "contribution_points": prox_pts,
            "raw_value": (
                f"{nearest_village_distance_km:.2f} km to {nearest_village_name or 'nearest village'}"
                if nearest_village_distance_km is not None
                else "No mapped village within range"
            ),
            "explanation": (
                f"Closer proximity to {nearest_village_name or 'settlements'} increases human-wildlife encounter potential."
                if nearest_village_distance_km is not None
                else "No village coordinates available for proximity weighting."
            ),
        },
        {
            "factor_key": "species_conflict_profile",
            "label": "Species Conflict Profile",
            "weight": w["species_conflict_profile"],
            "contribution_points": species_pts,
            "raw_value": dominant_species or "Unclassified",
            "explanation": (
                f"Baseline conflict potential weight ({sp_norm:.2f}) for {dominant_species}."
                if dominant_species
                else "No dominant species recorded."
            ),
        },
        {
            "factor_key": "temporal_activity_pattern",
            "label": "Historical Time-of-Day / Seasonal Pattern",
            "weight": w["temporal_activity_pattern"],
            "contribution_points": temporal_pts,
            "raw_value": str(temporal_activity.get("peak_window") or "insufficient_data"),
            "explanation": str(temporal_activity.get("explanation") or ""),
        },
    ]

    factors.sort(key=lambda item: item["contribution_points"], reverse=True)

    return {
        "risk_score": final_score,
        "risk_category": category,
        "is_heuristic_score": True,
        "calibrated_probability": None,
        "scoring_version": SCORING_VERSION,
        "provisional_only_capped": provisional_only_capped,
        "contributing_factors": factors,
    }
