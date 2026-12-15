"""Explainable Human-Wildlife Conflict Prediction Engine (24h / 48h / 72h) & Patrol Recommendations.

Design principles:
- Uses ONLY real persisted WICPS data: Incidents, Sightings, AnimalEmbeddings/ReidMatches,
  Villages, and RiskZones.
- Explicitly separates heuristic baseline risk scores (0-100) from calibrated probabilities
  (`is_heuristic_score=True`, `calibrated_probability=None`). Never displays fabricated accuracy.
- Reports missing weather/environmental inputs transparently (`weather_data_available=False`).
- Deduplicates overlapping sightings/incidents so duplicate triggers never inflate risk.
- Weights provisional/unconfirmed observations strictly lower than confirmed observations.
- Advisory patrol recommendations NEVER auto-dispatch patrols, NEVER modify `patrols`, and
  NEVER create confirmed `incidents`. Officer acknowledge/dismiss actions are persisted in
  `patrol_recommendation_actions`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import AuthenticatedPrincipal
from app.models import (
    AnimalEmbedding,
    AnimalIdentity,
    Incident,
    PatrolRecommendationAction,
    ReidMatch,
    RiskZone,
    Sighting,
    Village,
)
from app.services.animal_movement_service import (
    CONFIRMED_IDENTITY_STATUSES,
    CONFIRMED_REVIEW_STATUSES,
    REJECTED_REVIEW_STATUSES,
)
from app.services.filters import apply_division_filter
from app.services.spatial_algorithms import (
    HORIZON_PROFILES,
    SCORING_VERSION,
    compute_gaussian_kde_intensity,
    compute_temporal_activity_modifier,
    deduplicate_conflict_signals,
    ensure_utc,
    exponential_time_decay,
    grid_cell_indices,
    grid_cell_polygon,
    haversine_km,
    is_valid_coordinate,
    normalize_and_filter_signal_timestamp,
    resolve_forecast_time_bounds,
    score_conflict_risk_zone,
)
from app.services.data_readiness_service import compute_data_readiness_summary
from app.services.spatial_analysis_service import (
    cluster_incident_hotspots,
    find_nearest_village_from_list,
)

CALIBRATION_NOTE = (
    "Explainable multi-factor heuristic risk score (0-100) grounded in WICPS historical incidents, "
    "confirmed & provisional wildlife sightings, village proximity, and empirical time patterns. "
    "Not a calibrated statistical probability; supervised probability calibration requires longitudinal "
    "labeled conflict outcome datasets."
)

WEATHER_NOTE = (
    "No validated weather or environmental telemetry source is configured in WICPS; "
    "weather modifiers are intentionally omitted rather than fabricated."
)

PATROL_ADVISORY_NOTICE = (
    "Advisory patrol recommendation only. Never auto-dispatches officers, never modifies Patrol "
    "assignments, and never creates confirmed wildlife incidents. Authorized forest officers may "
    "acknowledge or dismiss recommendations with audit logging."
)


def _normalize_horizon(horizon_hours: int) -> int:
    if horizon_hours not in (24, 48, 72):
        raise ValueError("Forecast horizon must be 24, 48, or 72 hours.")
    return horizon_hours


def _make_recommendation_key(zone_id: str, horizon_hours: int, reference_time: datetime) -> str:
    """Stable key per zone + horizon + UTC calendar date so officer reviews persist cleanly."""
    day_bucket = ensure_utc(reference_time).strftime("%Y-%m-%d")
    digest = hashlib.sha256(f"{zone_id}|{horizon_hours}|{day_bucket}".encode("utf-8")).hexdigest()[:12]
    return f"PREC-{horizon_hours}H-{day_bucket.replace('-', '')}-{digest.upper()}"


def _load_conflict_inputs(
    db: Session,
    *,
    division: str | None = None,
    species: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    reference_time: datetime | None = None,
    data_mode: str = "production",
) -> dict[str, Any]:
    """Batch-loads WICPS records with strict verified-only production & demo isolation.

    - `data_mode == "production"` (default): ONLY `is_demo=False`, `verification_status='VERIFIED'`,
      and `gps_valid=True` incidents & sightings are eligible. Synthetic/demo and unverified/rejected
      records are strictly excluded and counted transparently.
    - `data_mode == "demo"`: Isolated sandbox using ONLY `is_demo=True` synthetic records so demo
      data is never mixed with production intelligence.
    """
    now, effective_upper = resolve_forecast_time_bounds(
        reference_time=reference_time,
        date_to=date_to,
    )
    df_utc = ensure_utc(date_from)
    normalized_mode = "demo" if str(data_mode or "").strip().lower() == "demo" else "production"
    is_demo_mode = normalized_mode == "demo"

    # Count excluded records transparently
    excluded_unverified_count = 0
    excluded_synthetic_count = 0
    excluded_missing_timestamp_count = 0
    excluded_future_timestamp_count = 0
    if not is_demo_mode:
        excluded_unverified_count = int(
            (
                db.execute(
                    select(func.count())
                    .select_from(Incident)
                    .where(
                        Incident.is_demo.is_(False),
                        Incident.verification_status != "VERIFIED",
                    )
                ).scalar_one()
                or 0
            )
            + (
                db.execute(
                    select(func.count())
                    .select_from(Sighting)
                    .where(
                        Sighting.is_demo.is_(False),
                        Sighting.verification_status != "VERIFIED",
                    )
                ).scalar_one()
                or 0
            )
        )
        excluded_synthetic_count = int(
            (
                db.execute(
                    select(func.count()).select_from(Incident).where(Incident.is_demo.is_(True))
                ).scalar_one()
                or 0
            )
            + (
                db.execute(
                    select(func.count()).select_from(Sighting).where(Sighting.is_demo.is_(True))
                ).scalar_one()
                or 0
            )
        )

    # 1. Historical incidents (default bounded window: last 365 days unless explicitly filtered)
    inc_base_stmt = select(Incident).where(Incident.is_demo.is_(is_demo_mode))
    if not is_demo_mode:
        inc_base_stmt = inc_base_stmt.where(
            Incident.verification_status == "VERIFIED",
            Incident.gps_valid.is_(True),
        )
    inc_base_stmt = apply_division_filter(
        inc_base_stmt, division, [Incident.district, Incident.forest_range, Incident.village]
    )
    if species and species != "All":
        inc_base_stmt = inc_base_stmt.where(Incident.species.ilike(f"%{species.strip()}%"))

    excluded_missing_timestamp_count += int(
        db.execute(
            select(func.count()).select_from(
                inc_base_stmt.where(Incident.date_time.is_(None)).subquery()
            )
        ).scalar_one()
        or 0
    )
    excluded_future_timestamp_count += int(
        db.execute(
            select(func.count()).select_from(
                inc_base_stmt.where(
                    Incident.date_time.is_not(None),
                    Incident.date_time > now,
                ).subquery()
            )
        ).scalar_one()
        or 0
    )

    inc_stmt = inc_base_stmt.where(
        Incident.date_time.is_not(None),
        Incident.date_time <= effective_upper,
    )
    if df_utc is not None:
        inc_stmt = inc_stmt.where(Incident.date_time >= df_utc)
    else:
        inc_stmt = inc_stmt.where(Incident.date_time >= now - timedelta(days=365))
    incidents = list(
        db.execute(
            inc_stmt.order_by(Incident.date_time.desc(), Incident.incident_code.asc()).limit(1000)
        )
        .scalars()
        .all()
    )

    # 2. Field sightings (default bounded window: last 90 days unless explicitly filtered)
    s_base_stmt = select(Sighting).where(Sighting.is_demo.is_(is_demo_mode))
    if not is_demo_mode:
        s_base_stmt = s_base_stmt.where(
            Sighting.verification_status == "VERIFIED",
            Sighting.gps_valid.is_(True),
        )
    s_base_stmt = apply_division_filter(
        s_base_stmt, division, [Sighting.district, Sighting.forest_range, Sighting.location_name]
    )
    if species and species != "All":
        s_base_stmt = s_base_stmt.where(Sighting.species.ilike(f"%{species.strip()}%"))

    excluded_missing_timestamp_count += int(
        db.execute(
            select(func.count()).select_from(
                s_base_stmt.where(Sighting.timestamp.is_(None)).subquery()
            )
        ).scalar_one()
        or 0
    )
    excluded_future_timestamp_count += int(
        db.execute(
            select(func.count()).select_from(
                s_base_stmt.where(
                    Sighting.timestamp.is_not(None),
                    Sighting.timestamp > now,
                ).subquery()
            )
        ).scalar_one()
        or 0
    )

    s_stmt = s_base_stmt.where(
        Sighting.timestamp.is_not(None),
        Sighting.timestamp <= effective_upper,
    )
    if df_utc is not None:
        s_stmt = s_stmt.where(Sighting.timestamp >= df_utc)
    else:
        s_stmt = s_stmt.where(Sighting.timestamp >= now - timedelta(days=90))
    sightings = list(db.execute(s_stmt.order_by(Sighting.timestamp.desc()).limit(1000)).scalars().all())

    # 3. Unified animal embeddings (confirmed observations only in production mode)
    embeddings: list[AnimalEmbedding] = []
    if not is_demo_mode:
        emb_base_stmt = select(AnimalEmbedding).where(
            AnimalEmbedding.latitude.is_not(None),
            AnimalEmbedding.longitude.is_not(None),
        )
        if species and species != "All":
            emb_base_stmt = emb_base_stmt.where(AnimalEmbedding.species.ilike(f"%{species.strip()}%"))

        excluded_missing_timestamp_count += int(
            db.execute(
                select(func.count()).select_from(
                    emb_base_stmt.where(AnimalEmbedding.observed_at.is_(None)).subquery()
                )
            ).scalar_one()
            or 0
        )
        excluded_future_timestamp_count += int(
            db.execute(
                select(func.count()).select_from(
                    emb_base_stmt.where(
                        AnimalEmbedding.observed_at.is_not(None),
                        AnimalEmbedding.observed_at > now,
                    ).subquery()
                )
            ).scalar_one()
            or 0
        )

        emb_stmt = emb_base_stmt.where(
            AnimalEmbedding.observed_at.is_not(None),
            AnimalEmbedding.observed_at <= effective_upper,
        )
        if df_utc is not None:
            emb_stmt = emb_stmt.where(AnimalEmbedding.observed_at >= df_utc)
        else:
            emb_stmt = emb_stmt.where(AnimalEmbedding.observed_at >= now - timedelta(days=60))
        embeddings = list(db.execute(emb_stmt.order_by(AnimalEmbedding.observed_at.desc()).limit(600)).scalars().all())

    # Batch-load identities and ReidMatches for embeddings
    ident_ids = {e.animal_identity_id for e in embeddings if e.animal_identity_id}
    ident_ids.update({s.animal_identity_id for s in sightings if s.animal_identity_id})
    ident_map: dict[Any, AnimalIdentity] = {}
    if ident_ids:
        for ident in db.execute(select(AnimalIdentity).where(AnimalIdentity.id.in_(list(ident_ids)))).scalars().all():
            ident_map[ident.id] = ident

    emb_ids = [e.id for e in embeddings]
    match_by_emb_id: dict[Any, ReidMatch] = {}
    if emb_ids:
        for m in db.execute(select(ReidMatch).where(ReidMatch.embedding_id.in_(emb_ids))).scalars().all():
            if m.embedding_id and m.embedding_id not in match_by_emb_id:
                match_by_emb_id[m.embedding_id] = m

    # 4. Villages & Registered Risk Zones
    v_stmt = select(Village).where(Village.is_demo.is_(is_demo_mode))
    v_stmt = apply_division_filter(
        v_stmt, division, [Village.district, Village.forest_range, Village.name, Village.assigned_rrt]
    )
    villages = list(db.execute(v_stmt).scalars().all())

    rz_stmt = select(RiskZone).where(RiskZone.is_demo.is_(is_demo_mode))
    rz_stmt = apply_division_filter(
        rz_stmt, division, [RiskZone.district, RiskZone.forest_range, RiskZone.name]
    )
    if species and species != "All":
        rz_stmt = rz_stmt.where(RiskZone.dominant_species.ilike(f"%{species.strip()}%"))
    registered_zones = list(db.execute(rz_stmt).scalars().all())

    # Build normalized, deduplicated signals
    raw_signals: list[dict[str, Any]] = []
    eligible_incidents: list[Incident] = []
    eligible_sightings_count = 0

    for inc in incidents:
        if not is_valid_coordinate(inc.latitude, inc.longitude):
            continue
        inc_dt, ts_err = normalize_and_filter_signal_timestamp(
            inc.date_time, upper_bound=effective_upper
        )
        if inc_dt is None:
            if ts_err == "missing_timestamp":
                excluded_missing_timestamp_count += 1
            elif ts_err == "future_timestamp":
                raw_inc_utc = ensure_utc(inc.date_time)
                if raw_inc_utc is not None and raw_inc_utc > now:
                    excluded_future_timestamp_count += 1
            continue
        eligible_incidents.append(inc)
        raw_signals.append(
            {
                "id": str(inc.id),
                "code": inc.incident_code,
                "signal_type": "incident",
                "incident_type": inc.incident_type,
                "species": inc.species,
                "latitude": float(inc.latitude),
                "longitude": float(inc.longitude),
                "timestamp": inc_dt,
                "severity": inc.severity,
                "district": inc.district,
                "forest_range": inc.forest_range,
                "location_name": inc.village,
                "content_fingerprint": inc.content_fingerprint,
                "dedup_key": None,
            }
        )

    for s in sightings:
        if not is_valid_coordinate(s.latitude, s.longitude):
            continue
        s_dt, ts_err = normalize_and_filter_signal_timestamp(
            s.timestamp, upper_bound=effective_upper
        )
        if s_dt is None:
            if ts_err == "missing_timestamp":
                excluded_missing_timestamp_count += 1
            elif ts_err == "future_timestamp":
                raw_s_utc = ensure_utc(s.timestamp)
                if raw_s_utc is not None and raw_s_utc > now:
                    excluded_future_timestamp_count += 1
            continue
        eligible_sightings_count += 1
        ident = ident_map.get(s.animal_identity_id) if s.animal_identity_id else None
        is_confirmed = (
            (not is_demo_mode and s.verification_status == "VERIFIED")
            or bool(s.verified_by_forest_guard)
            or (
                ident is not None
                and (ident.verification_status or "").strip().lower() in CONFIRMED_IDENTITY_STATUSES
            )
        )
        sighting_dedup_key = s.external_ref_key or (
            f"fp:sgt:{s.content_fingerprint.strip()}"
            if getattr(s, "content_fingerprint", None) and str(s.content_fingerprint).strip()
            else None
        )
        raw_signals.append(
            {
                "id": str(s.id),
                "code": s.sighting_code,
                "animal_code": ident.animal_code if ident else None,
                "signal_type": "confirmed_sighting" if is_confirmed else "provisional_sighting",
                "species": s.species,
                "latitude": float(s.latitude),
                "longitude": float(s.longitude),
                "timestamp": s_dt,
                "severity": "Verified" if is_confirmed else "Provisional",
                "district": s.district,
                "forest_range": s.forest_range,
                "location_name": s.location_name,
                "dedup_key": sighting_dedup_key,
            }
        )

    for emb in embeddings:
        if not is_valid_coordinate(emb.latitude, emb.longitude):
            continue
        if division and division not in ("All", "All Divisions", "All Ranges"):
            div_lower = division.strip().lower()
            loc_str = (emb.location_name or "").lower()
            nearest_v, nearest_d = find_nearest_village_from_list(
                float(emb.latitude), float(emb.longitude), villages
            )
            in_div = div_lower in loc_str or (nearest_v is not None and nearest_d is not None and nearest_d <= 25.0)
            if not in_div:
                continue

        m = match_by_emb_id.get(emb.id)
        ident = ident_map.get(emb.animal_identity_id) if emb.animal_identity_id else None
        rev = (m.review_status or "").strip().lower() if m else ""
        if rev in REJECTED_REVIEW_STATUSES:
            continue
        is_confirmed = (rev in CONFIRMED_REVIEW_STATUSES) or (
            m is None and ident is not None and (ident.verification_status or "").strip().lower() in CONFIRMED_IDENTITY_STATUSES
        )
        # In production mode, only include confirmed animal embeddings
        if not is_demo_mode and not is_confirmed:
            continue
        obs_dt, ts_err = normalize_and_filter_signal_timestamp(
            emb.observed_at, upper_bound=effective_upper
        )
        if obs_dt is None:
            if ts_err == "missing_timestamp":
                excluded_missing_timestamp_count += 1
            elif ts_err == "future_timestamp":
                raw_obs_utc = ensure_utc(emb.observed_at)
                if raw_obs_utc is not None and raw_obs_utc > now:
                    excluded_future_timestamp_count += 1
            continue
        raw_signals.append(
            {
                "id": f"emb:{emb.id}",
                "code": ident.animal_code if ident else None,
                "animal_code": ident.animal_code if ident else None,
                "signal_type": "confirmed_sighting" if is_confirmed else "provisional_sighting",
                "species": emb.species or (ident.species if ident else "Wildlife"),
                "latitude": float(emb.latitude),
                "longitude": float(emb.longitude),
                "timestamp": obs_dt,
                "severity": "Confirmed Re-ID" if is_confirmed else "Provisional Re-ID",
                "district": None,
                "forest_range": None,
                "location_name": emb.location_name,
                "dedup_key": emb.source_dedup_key or None,
            }
        )

    deduped_signals, dedup_dropped = deduplicate_conflict_signals(raw_signals)
    incident_clusters = cluster_incident_hotspots(db, eligible_incidents, eps_km=3.5, min_samples=2)

    return {
        "now": now,
        "effective_upper": effective_upper,
        "data_mode": normalized_mode,
        "signals": deduped_signals,
        "dedup_dropped": dedup_dropped,
        "villages": villages,
        "registered_zones": registered_zones,
        "incident_clusters": incident_clusters,
        "verified_incidents_used": len(eligible_incidents) if not is_demo_mode else 0,
        "verified_sightings_used": eligible_sightings_count if not is_demo_mode else 0,
        "excluded_unverified_count": excluded_unverified_count,
        "excluded_synthetic_count": excluded_synthetic_count,
        "excluded_missing_timestamp_count": excluded_missing_timestamp_count,
        "excluded_future_timestamp_count": excluded_future_timestamp_count,
    }


def _evaluate_candidate_zone(
    *,
    zone_id: str,
    zone_name: str,
    zone_source: str,
    area_precision_note: str,
    center_lat: float,
    center_lng: float,
    polygon_coordinates: list[list[float]],
    district: str | None,
    forest_range: str | None,
    fallback_species: str | None,
    horizon_hours: int,
    reference_time: datetime,
    signals: list[dict[str, Any]],
    villages: list[Village],
) -> tuple[dict[str, Any], dict[str, list[dict[str, Any]]], set[str]]:
    """Scores one candidate zone for a specific forecast horizon (24h/48h/72h)."""
    profile = HORIZON_PROFILES[horizon_hours]
    radius_km = profile["radius_km"]
    ref_utc = ensure_utc(reference_time)
    assert ref_utc is not None

    zone_incidents: list[dict[str, Any]] = []
    zone_confirmed: list[dict[str, Any]] = []
    zone_provisional: list[dict[str, Any]] = []
    covered_signal_ids: set[str] = set()

    incident_decay_sum = 0.0
    severe_inc_count = 0
    confirmed_decay_sum = 0.0
    provisional_decay_sum = 0.0
    kde_weighted_points: list[tuple[float, float, float]] = []
    species_counts: dict[str, int] = {}
    all_timestamps: list[datetime] = []

    for sig in signals:
        dist_km = haversine_km(center_lat, center_lng, sig["latitude"], sig["longitude"])
        if dist_km > radius_km:
            continue
        sig_ts, _ts_err = normalize_and_filter_signal_timestamp(
            sig.get("timestamp"), upper_bound=ref_utc
        )
        if sig_ts is None:
            # Never turn missing or future (> reference_time) records into recent evidence
            continue
        age_hours = (ref_utc - sig_ts).total_seconds() / 3600.0
        sp = sig["species"] or "Unknown"
        all_timestamps.append(sig_ts)
        if sig.get("id") is not None:
            covered_signal_ids.add(str(sig["id"]))

        if sig["signal_type"] == "incident":
            w_t = exponential_time_decay(age_hours, profile["incident_half_life_hours"])
            # Spatial proximity attenuation inside radius
            w_s = max(0.25, 1.0 - (dist_km / (radius_km * 1.35)))
            incident_decay_sum += w_t * w_s
            if (sig.get("severity") or "").lower() in {"high", "critical"}:
                severe_inc_count += 1
            species_counts[sp] = species_counts.get(sp, 0) + 2
            kde_weighted_points.append((sig["latitude"], sig["longitude"], w_t * 1.2))
            zone_incidents.append({**sig, "timestamp": sig_ts, "distance_km": round(dist_km, 2)})
        elif sig["signal_type"] == "confirmed_sighting":
            w_t = exponential_time_decay(age_hours, profile["sighting_half_life_hours"])
            w_s = max(0.25, 1.0 - (dist_km / (radius_km * 1.35)))
            confirmed_decay_sum += w_t * w_s
            species_counts[sp] = species_counts.get(sp, 0) + 2
            kde_weighted_points.append((sig["latitude"], sig["longitude"], w_t))
            zone_confirmed.append({**sig, "timestamp": sig_ts, "distance_km": round(dist_km, 2)})
        else:
            w_t = exponential_time_decay(age_hours, profile["sighting_half_life_hours"])
            w_s = max(0.20, 1.0 - (dist_km / (radius_km * 1.35)))
            provisional_decay_sum += w_t * w_s
            species_counts[sp] = species_counts.get(sp, 0) + 1
            zone_provisional.append({**sig, "timestamp": sig_ts, "distance_km": round(dist_km, 2)})

    nearest_v, nearest_dist_km = find_nearest_village_from_list(center_lat, center_lng, villages)
    nearby_villages = [
        {
            "id": str(v.id),
            "name": v.name,
            "district": v.district,
            "forest_range": v.forest_range,
            "distance_km": round(haversine_km(center_lat, center_lng, float(v.latitude), float(v.longitude)), 2),
            "risk_level": v.risk_level,
        }
        for v in villages
        if is_valid_coordinate(v.latitude, v.longitude)
        and haversine_km(center_lat, center_lng, float(v.latitude), float(v.longitude)) <= radius_km + 3.0
    ]
    nearby_villages.sort(key=lambda item: item["distance_km"])

    dominant_species = (
        max(species_counts.items(), key=lambda kv: (kv[1], kv[0]))[0]
        if species_counts
        else fallback_species
    )
    kde_intensity = compute_gaussian_kde_intensity(
        center_lat, center_lng, kde_weighted_points, bandwidth_km=3.5, min_points=3
    )
    temporal_activity = compute_temporal_activity_modifier(
        all_timestamps, reference_time, horizon_hours=horizon_hours, min_records=6
    )

    scored = score_conflict_risk_zone(
        horizon_hours=horizon_hours,
        incident_decay_sum=incident_decay_sum,
        incident_count=len(zone_incidents),
        severe_incident_count=severe_inc_count,
        confirmed_sighting_decay_sum=confirmed_decay_sum,
        confirmed_sighting_count=len(zone_confirmed),
        provisional_sighting_decay_sum=provisional_decay_sum,
        provisional_sighting_count=len(zone_provisional),
        nearest_village_distance_km=nearest_dist_km,
        nearest_village_name=nearest_v.name if nearest_v else None,
        dominant_species=dominant_species,
        temporal_activity=temporal_activity,
        kde_intensity=kde_intensity,
    )

    freshness = max(all_timestamps) if all_timestamps else None
    recent_incident_codes = [
        str(x["code"])
        for x in sorted(zone_incidents, key=lambda i: i["timestamp"], reverse=True)[:5]
        if x.get("code")
    ]
    recent_animal_codes = list(
        dict.fromkeys(
            str(x["animal_code"])
            for x in sorted(zone_confirmed + zone_provisional, key=lambda i: i["timestamp"], reverse=True)
            if x.get("animal_code")
        )
    )[:6]

    zone_payload = {
        "zone_id": zone_id,
        "zone_name": zone_name,
        "zone_source": zone_source,
        "area_precision_note": area_precision_note,
        "district": district or (nearest_v.district if nearest_v else None),
        "forest_range": forest_range or (nearest_v.forest_range if nearest_v else None),
        "dominant_species": dominant_species,
        "species_breakdown": species_counts,
        "horizon_hours": horizon_hours,
        "risk_score": scored["risk_score"],
        "risk_category": scored["risk_category"],
        "is_heuristic_score": True,
        "calibrated_probability": None,
        "provisional_only_capped": bool(scored.get("provisional_only_capped", False)),
        "center_lat": round(center_lat, 6),
        "center_lng": round(center_lng, 6),
        "polygon_coordinates": polygon_coordinates,
        "contributing_factors": scored["contributing_factors"],
        "supporting_evidence": {
            "historical_incidents_count": len(zone_incidents),
            "severe_incidents_count": severe_inc_count,
            "confirmed_sightings_count": len(zone_confirmed),
            "provisional_sightings_count": len(zone_provisional),
            "nearby_villages_count": len(nearby_villages),
            "nearest_village_name": nearest_v.name if nearest_v else None,
            "nearest_village_distance_km": nearest_dist_km,
            "kde_intensity": kde_intensity,
            "recent_incident_codes": recent_incident_codes,
            "recent_animal_codes": recent_animal_codes,
        },
        "data_freshness": freshness,
        "prediction_timestamp": reference_time,
        "scoring_version": SCORING_VERSION,
    }
    evidence_detail = {
        "incidents": sorted(zone_incidents, key=lambda i: i["timestamp"], reverse=True)[:15],
        "confirmed_sightings": sorted(zone_confirmed, key=lambda i: i["timestamp"], reverse=True)[:15],
        "provisional_sightings": sorted(zone_provisional, key=lambda i: i["timestamp"], reverse=True)[:15],
        "villages": nearby_villages[:10],
    }
    return zone_payload, evidence_detail, covered_signal_ids


def _build_candidate_zones(
    inputs: dict[str, Any],
    *,
    horizon_hours: int,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, list[dict[str, Any]]]]]:
    """Builds candidate zones from registered RiskZones plus broad spatial grid cells for unmapped clusters."""
    now: datetime = inputs["now"]
    signals: list[dict[str, Any]] = inputs["signals"]
    villages: list[Village] = inputs["villages"]
    registered_zones: list[RiskZone] = inputs["registered_zones"]

    evaluated_zones: list[dict[str, Any]] = []
    evidence_by_zone_id: dict[str, dict[str, list[dict[str, Any]]]] = {}
    covered_signal_ids: set[str] = set()

    # 1. Evaluate registered RiskZones that have at least one real supporting signal within radius
    for rz in registered_zones:
        if not is_valid_coordinate(rz.center_lat, rz.center_lng):
            continue
        poly = rz.polygon_coordinates if isinstance(rz.polygon_coordinates, list) and len(rz.polygon_coordinates) >= 3 else grid_cell_polygon(
            *grid_cell_indices(float(rz.center_lat), float(rz.center_lng))
        )
        zone_id = f"rz:{rz.id}"
        z_payload, z_ev, zone_covered_ids = _evaluate_candidate_zone(
            zone_id=zone_id,
            zone_name=rz.name,
            zone_source="registered_risk_zone",
            area_precision_note="Broad registered forest conflict risk zone boundary (area-level estimate).",
            center_lat=float(rz.center_lat),
            center_lng=float(rz.center_lng),
            polygon_coordinates=poly,
            district=rz.district,
            forest_range=rz.forest_range,
            fallback_species=rz.dominant_species,
            horizon_hours=horizon_hours,
            reference_time=now,
            signals=signals,
            villages=villages,
        )
        total_ev = (
            z_payload["supporting_evidence"]["historical_incidents_count"]
            + z_payload["supporting_evidence"]["confirmed_sightings_count"]
            + z_payload["supporting_evidence"]["provisional_sightings_count"]
        )
        if total_ev == 0:
            continue
        # Track every signal covered by the registered zone independently of the 15-item display cap
        covered_signal_ids.update(zone_covered_ids)
        evaluated_zones.append(z_payload)
        evidence_by_zone_id[zone_id] = z_ev

    # 2. Aggregate remaining uncovered real signals into broad ~3.3 km spatial grid cells
    uncovered_by_cell: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for sig in signals:
        if str(sig["id"]) in covered_signal_ids:
            continue
        cell = grid_cell_indices(sig["latitude"], sig["longitude"], cell_size_deg=0.03)
        uncovered_by_cell.setdefault(cell, []).append(sig)

    for (lat_idx, lng_idx), cell_signals in uncovered_by_cell.items():
        avg_lat = sum(s["latitude"] for s in cell_signals) / len(cell_signals)
        avg_lng = sum(s["longitude"] for s in cell_signals) / len(cell_signals)
        poly = grid_cell_polygon(lat_idx, lng_idx, cell_size_deg=0.03)
        nearest_v, _ = find_nearest_village_from_list(avg_lat, avg_lng, villages)
        sample_loc = next((s.get("location_name") for s in cell_signals if s.get("location_name")), None)
        zone_label = (
            f"{sample_loc} Sector (Grid {lat_idx}:{lng_idx})"
            if sample_loc
            else (
                f"Near {nearest_v.name} (Grid {lat_idx}:{lng_idx})"
                if nearest_v
                else f"Broad Risk Grid {lat_idx}:{lng_idx}"
            )
        )
        zone_id = f"grid:{lat_idx}_{lng_idx}"
        z_payload, z_ev, _grid_covered_ids = _evaluate_candidate_zone(
            zone_id=zone_id,
            zone_name=zone_label,
            zone_source="spatial_grid_estimate",
            area_precision_note="Broad ~3.3 km spatial grid estimate (no exact micro-boundary inferred).",
            center_lat=avg_lat,
            center_lng=avg_lng,
            polygon_coordinates=poly,
            district=next((s.get("district") for s in cell_signals if s.get("district")), None),
            forest_range=next((s.get("forest_range") for s in cell_signals if s.get("forest_range")), None),
            fallback_species=cell_signals[0].get("species"),
            horizon_hours=horizon_hours,
            reference_time=now,
            signals=signals,
            villages=villages,
        )
        evaluated_zones.append(z_payload)
        evidence_by_zone_id[zone_id] = z_ev

    evaluated_zones.sort(key=lambda z: (z["risk_score"], z["zone_name"]), reverse=True)
    return evaluated_zones, evidence_by_zone_id


def generate_conflict_forecast(
    db: Session,
    *,
    horizon_hours: int = 24,
    division: str | None = None,
    species: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    min_risk_score: float = 0.0,
    include_overlays: bool = True,
    reference_time: datetime | None = None,
    data_mode: str = "production",
) -> dict[str, Any]:
    """Generates an explainable conflict risk forecast for 24h, 48h, or 72h with readiness gating."""
    horizon = _normalize_horizon(horizon_hours)
    normalized_mode = "demo" if str(data_mode or "").strip().lower() == "demo" else "production"
    readiness = compute_data_readiness_summary(db)

    inputs = _load_conflict_inputs(
        db,
        division=division,
        species=species,
        date_from=date_from,
        date_to=date_to,
        reference_time=reference_time,
        data_mode=normalized_mode,
    )
    now: datetime = inputs["now"]
    signals: list[dict[str, Any]] = inputs["signals"]

    zones, _ = _build_candidate_zones(inputs, horizon_hours=horizon)
    filtered_zones = [z for z in zones if z["risk_score"] >= float(min_risk_score)]

    is_prod_ready = bool(readiness["is_ready_for_production_analysis"])
    is_demo = normalized_mode == "demo"
    alerts_suppressed = is_demo or (not is_prod_ready)

    if is_demo:
        warning_message = (
            "SYNTHETIC / DEMO SANDBOX MODE: This forecast uses isolated synthetic demo records only. "
            "It does not represent real Forest Department wildlife intelligence and cannot trigger real alerts or patrols."
        )
    elif not is_prod_ready:
        warning_message = (
            f"Data Readiness Gate ({readiness['readiness_status']}): {readiness['status_explanation']} "
            "High/Critical automated alert generation is suppressed until verified real-world data requirements are met."
        )
    else:
        warning_message = None

    overlays: list[dict[str, Any]] = []
    if include_overlays:
        for sig in signals[:250]:
            layer = (
                "historical_incident"
                if sig["signal_type"] == "incident"
                else (
                    "confirmed_sighting"
                    if sig["signal_type"] == "confirmed_sighting"
                    else "provisional_sighting"
                )
            )
            overlays.append(
                {
                    "id": sig["id"],
                    "layer": layer,
                    "species": sig["species"],
                    "latitude": round(sig["latitude"], 6),
                    "longitude": round(sig["longitude"], 6),
                    "timestamp": sig["timestamp"],
                    "label": sig.get("code") or sig["species"],
                    "severity_or_status": sig.get("severity"),
                    "location_name": sig.get("location_name"),
                }
            )

    freshness = max((s["timestamp"] for s in signals), default=None)
    inc_total = sum(1 for s in signals if s["signal_type"] == "incident")
    conf_total = sum(1 for s in signals if s["signal_type"] == "confirmed_sighting")
    prov_total = sum(1 for s in signals if s["signal_type"] == "provisional_sighting")

    empty_reason = None
    if not filtered_zones:
        if not signals:
            if not is_demo and (inputs["excluded_unverified_count"] > 0 or inputs["excluded_synthetic_count"] > 0):
                empty_reason = (
                    "No verified real-world incidents or wildlife sightings with valid GPS match the selected filters. "
                    f"({inputs['excluded_unverified_count']} unverified/rejected real record(s) and "
                    f"{inputs['excluded_synthetic_count']} synthetic/demo record(s) were strictly excluded.) "
                    "No predicted risk zones or confidence values were fabricated."
                )
            else:
                empty_reason = (
                    "No eligible verified incidents or wildlife observations with valid coordinates match the "
                    "selected filters. No predicted risk zones were fabricated."
                )
        else:
            empty_reason = (
                f"No risk zones met the minimum score threshold ({min_risk_score}) for the {horizon}h horizon."
            )

    return {
        "horizon_hours": horizon,
        "prediction_timestamp": now,
        "scoring_version": SCORING_VERSION,
        "is_heuristic_score": True,
        "calibrated_probability_available": False,
        "calibration_note": CALIBRATION_NOTE,
        "weather_data_available": False,
        "weather_note": WEATHER_NOTE,
        "data_freshness": freshness,
        "empty_state_reason": empty_reason,
        "data_readiness": {
            "data_mode": normalized_mode,
            "readiness_status": readiness["readiness_status"],
            "is_production_ready": is_prod_ready,
            "is_synthetic_demo": is_demo,
            "data_quality_score": float(readiness.get("data_quality_score") or 0.0),
            "verified_incidents_used": inputs["verified_incidents_used"],
            "verified_sightings_used": inputs["verified_sightings_used"],
            "excluded_unverified_count": inputs["excluded_unverified_count"],
            "excluded_synthetic_count": inputs["excluded_synthetic_count"],
            "excluded_missing_timestamp_count": inputs["excluded_missing_timestamp_count"],
            "excluded_future_timestamp_count": inputs["excluded_future_timestamp_count"],
            "warning_message": warning_message,
            "blocking_reasons": list(readiness.get("blocking_reasons") or []),
            "high_critical_alerts_suppressed": alerts_suppressed,
        },
        "summary": {
            "total_zones": len(filtered_zones),
            "critical_zones": sum(1 for z in filtered_zones if z["risk_category"] == "Critical"),
            "high_zones": sum(1 for z in filtered_zones if z["risk_category"] == "High"),
            "medium_zones": sum(1 for z in filtered_zones if z["risk_category"] == "Medium"),
            "low_zones": sum(1 for z in filtered_zones if z["risk_category"] == "Low"),
            "total_incidents_evaluated": inc_total,
            "total_confirmed_sightings_evaluated": conf_total,
            "total_provisional_sightings_evaluated": prov_total,
            "deduplicated_signals_count": inputs["dedup_dropped"],
        },
        "risk_zones": filtered_zones,
        "overlays": overlays,
    }


def list_predicted_risk_zones(
    db: Session,
    *,
    horizon_hours: int = 24,
    division: str | None = None,
    species: str | None = None,
    risk_category: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 25,
    reference_time: datetime | None = None,
    data_mode: str = "production",
) -> dict[str, Any]:
    forecast = generate_conflict_forecast(
        db,
        horizon_hours=horizon_hours,
        division=division,
        species=species,
        date_from=date_from,
        date_to=date_to,
        include_overlays=False,
        reference_time=reference_time,
        data_mode=data_mode,
    )
    zones = forecast["risk_zones"]
    if risk_category and risk_category != "All":
        cat_l = risk_category.strip().lower()
        zones = [z for z in zones if z["risk_category"].lower() == cat_l]

    total = len(zones)
    start_idx = (page - 1) * page_size
    return {
        "horizon_hours": forecast["horizon_hours"],
        "prediction_timestamp": forecast["prediction_timestamp"],
        "scoring_version": SCORING_VERSION,
        "is_heuristic_score": True,
        "weather_data_available": False,
        "items": zones[start_idx : start_idx + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    }


def get_predicted_risk_zone_detail(
    db: Session,
    *,
    zone_id: str,
    horizon_hours: int = 24,
    division: str | None = None,
    species: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    reference_time: datetime | None = None,
    data_mode: str = "production",
) -> dict[str, Any] | None:
    horizon = _normalize_horizon(horizon_hours)
    inputs = _load_conflict_inputs(
        db,
        division=division,
        species=species,
        date_from=date_from,
        date_to=date_to,
        reference_time=reference_time,
        data_mode=data_mode,
    )
    zones, evidence_map = _build_candidate_zones(inputs, horizon_hours=horizon)
    target = next((z for z in zones if z["zone_id"] == zone_id), None)
    if target is None:
        return None

    # Compare the same zone across 24h / 48h / 72h horizons for explainability
    comparison: list[dict[str, Any]] = []
    for h in (24, 48, 72):
        if h == horizon:
            comparison.append(
                {
                    "horizon_hours": h,
                    "risk_score": target["risk_score"],
                    "risk_category": target["risk_category"],
                }
            )
        else:
            other_zones, _ = _build_candidate_zones(inputs, horizon_hours=h)
            match_z = next((z for z in other_zones if z["zone_id"] == zone_id), None)
            comparison.append(
                {
                    "horizon_hours": h,
                    "risk_score": match_z["risk_score"] if match_z else 0.0,
                    "risk_category": match_z["risk_category"] if match_z else "Low",
                }
            )

    ev = evidence_map.get(zone_id, {})
    return {
        "zone": target,
        "nearby_incidents": ev.get("incidents", []),
        "nearby_confirmed_sightings": ev.get("confirmed_sightings", []),
        "nearby_provisional_sightings": ev.get("provisional_sightings", []),
        "nearby_villages": ev.get("villages", []),
        "horizon_comparison": comparison,
        "weather_data_available": False,
        "weather_note": WEATHER_NOTE,
    }


def list_patrol_recommendations(
    db: Session,
    *,
    horizon_hours: int = 24,
    division: str | None = None,
    species: str | None = None,
    status_filter: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = 1,
    page_size: int = 25,
    reference_time: datetime | None = None,
    data_mode: str = "production",
) -> dict[str, Any]:
    """Generates advisory patrol recommendations from scored risk zones joined with persisted officer actions."""
    horizon = _normalize_horizon(horizon_hours)
    forecast = generate_conflict_forecast(
        db,
        horizon_hours=horizon,
        division=division,
        species=species,
        date_from=date_from,
        date_to=date_to,
        min_risk_score=25.0,  # Medium, High, Critical zones warrant advisory patrol awareness
        include_overlays=False,
        reference_time=reference_time,
        data_mode=data_mode,
    )
    now: datetime = forecast["prediction_timestamp"]
    zones = forecast["risk_zones"]

    rec_keys = [_make_recommendation_key(z["zone_id"], horizon, now) for z in zones]
    actions_by_key: dict[str, list[PatrolRecommendationAction]] = {}
    if rec_keys:
        rows = (
            db.execute(
                select(PatrolRecommendationAction)
                .where(PatrolRecommendationAction.recommendation_key.in_(rec_keys))
                .order_by(PatrolRecommendationAction.acted_at.desc())
            )
            .scalars()
            .all()
        )
        for row in rows:
            actions_by_key.setdefault(row.recommendation_key, []).append(row)

    recommendations: list[dict[str, Any]] = []
    for z, rec_key in zip(zones, rec_keys):
        ev = z["supporting_evidence"]
        top_factor = z["contributing_factors"][0] if z["contributing_factors"] else None
        rationale_parts = [
            f"{z['risk_category']} {horizon}h risk score ({z['risk_score']}/100) for {z['dominant_species'] or 'wildlife'}."
        ]
        if ev["historical_incidents_count"] > 0:
            rationale_parts.append(f"{ev['historical_incidents_count']} historical incident(s)")
        if ev["confirmed_sightings_count"] > 0:
            rationale_parts.append(f"{ev['confirmed_sightings_count']} confirmed sighting(s)")
        if ev["provisional_sightings_count"] > 0:
            rationale_parts.append(f"{ev['provisional_sightings_count']} provisional sighting(s)")
        if ev["nearest_village_name"] and ev["nearest_village_distance_km"] is not None:
            rationale_parts.append(
                f"{ev['nearest_village_distance_km']:.1f} km from {ev['nearest_village_name']}"
            )
        if top_factor and top_factor.get("label"):
            rationale_parts.append(f"Primary driver: {top_factor['label']}.")

        history_rows = actions_by_key.get(rec_key, [])
        latest_action = history_rows[0] if history_rows else None
        rec_status = latest_action.status if latest_action else "pending"

        if status_filter and status_filter != "All" and rec_status != status_filter.strip().lower():
            continue

        window_label = (
            "Next 24h (Priority Dawn/Dusk & Night Watch)"
            if horizon == 24
            else ("Next 48h (Corridor & Perimeter Patrol)" if horizon == 48 else "Next 72h (Preventive Beat Coverage)")
        )

        recommendations.append(
            {
                "recommendation_key": rec_key,
                "zone_id": z["zone_id"],
                "zone_name": z["zone_name"],
                "district": z["district"],
                "forest_range": z["forest_range"],
                "horizon_hours": horizon,
                "priority": z["risk_category"],
                "risk_score": z["risk_score"],
                "risk_category": z["risk_category"],
                "dominant_species": z["dominant_species"],
                "center_lat": z["center_lat"],
                "center_lng": z["center_lng"],
                "recommended_window": window_label,
                "rationale": " ".join(rationale_parts),
                "supporting_evidence": ev,
                "advisory_notice": PATROL_ADVISORY_NOTICE,
                "status": rec_status,
                "acted_by": latest_action.acted_by if latest_action else None,
                "acted_at": ensure_utc(latest_action.acted_at) if latest_action else None,
                "action_reason": latest_action.reason if latest_action else None,
                "action_notes": latest_action.notes if latest_action else None,
                "action_history": [
                    {
                        "id": a.id,
                        "status": a.status,
                        "reason": a.reason,
                        "notes": a.notes,
                        "acted_by": a.acted_by,
                        "acted_at": ensure_utc(a.acted_at),
                    }
                    for a in history_rows
                ],
            }
        )

    total = len(recommendations)
    start_idx = (page - 1) * page_size
    return {
        "horizon_hours": horizon,
        "prediction_timestamp": now,
        "scoring_version": SCORING_VERSION,
        "advisory_notice": PATROL_ADVISORY_NOTICE,
        "items": recommendations[start_idx : start_idx + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    }


def record_patrol_recommendation_action(
    db: Session,
    *,
    recommendation_key: str,
    zone_id: str,
    zone_name: str,
    horizon_hours: int,
    action: str,
    species: str | None,
    risk_score: float,
    risk_category: str,
    reason: str | None,
    notes: str | None,
    principal: AuthenticatedPrincipal,
) -> PatrolRecommendationAction:
    """Persists an officer acknowledge or dismiss action without mutating Patrol or Incident tables."""
    horizon = _normalize_horizon(horizon_hours)
    normalized_action = action.strip().lower()
    if normalized_action == "acknowledge":
        status_value = "acknowledged"
    elif normalized_action == "dismiss":
        status_value = "dismissed"
    else:
        raise ValueError("Unsupported action. Expected 'acknowledge' or 'dismiss'.")

    clean_key = recommendation_key.strip()
    if not clean_key or len(clean_key) > 160:
        raise ValueError("Invalid recommendation_key.")

    record = PatrolRecommendationAction(
        recommendation_key=clean_key,
        zone_id=zone_id.strip()[:120],
        zone_name=zone_name.strip()[:200],
        horizon_hours=horizon,
        species=species.strip()[:120] if species else None,
        risk_score=max(0.0, min(100.0, float(risk_score))),
        risk_category=risk_category,
        status=status_value,
        reason=reason.strip()[:500] if reason and reason.strip() else None,
        notes=notes.strip()[:1000] if notes and notes.strip() else None,
        acted_by=principal.audit_label,
        acted_by_user_id=principal.user_id,
        acted_at=datetime.now(timezone.utc),
    )
    db.add(record)
    db.flush()
    return record
