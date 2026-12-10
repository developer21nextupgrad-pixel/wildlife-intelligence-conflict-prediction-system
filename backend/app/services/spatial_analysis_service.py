"""Database-aware PostGIS spatial analysis helpers with deterministic SQLite fallbacks.

Uses PostgreSQL/PostGIS (`ST_DWithin`, `ST_Distance`, `ST_ClusterDBSCAN`, GiST indexes)
when running against PostgreSQL, and falls back to `spatial_algorithms` haversine/DBSCAN
when running on SQLite in lightweight test environments.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from geoalchemy2 import Geography
from sqlalchemy import Double, Integer, cast, func, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from app.core.database import is_postgres_backend
from app.models import Incident, Sighting, Village
from app.services.spatial_algorithms import (
    cluster_spatial_points_dbscan,
    haversine_km,
    is_valid_coordinate,
    normalize_dbscan_parameters,
)

# Incident hotspot clustering defaults aligned with WICPS spatial analysis (conflict prediction
# passes eps_km=3.5, min_samples=2). Geometries are stored in EPSG:4326 and projected to EPSG:3857
# (meters) before invoking PostGIS ST_ClusterDBSCAN(geometry, eps double precision, minpoints integer).
DEFAULT_HOTSPOT_DBSCAN_EPS_KM: float = 3.0
DEFAULT_HOTSPOT_DBSCAN_MIN_POINTS: int = 2
METRIC_PROJECTION_SRID: int = 3857


def query_incidents_within_radius(
    db: Session,
    *,
    latitude: float,
    longitude: float,
    radius_km: float,
    species: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = 200,
    data_mode: str = "production",
) -> list[tuple[Incident, float]]:
    """Returns `(Incident, distance_km)` within `radius_km` using PostGIS ST_DWithin on PostgreSQL.

    In default `production` mode, strictly isolates verified non-demo incidents with valid GPS.
    """
    if not is_valid_coordinate(latitude, longitude):
        return []

    is_demo_mode = str(data_mode or "").strip().lower() == "demo"

    if is_postgres_backend(db):
        target_geog = cast(
            func.ST_SetSRID(func.ST_MakePoint(longitude, latitude), 4326), Geography
        )
        inc_geog = cast(Incident.geom, Geography)
        dist_m = func.ST_Distance(inc_geog, target_geog).label("distance_m")
        stmt = (
            select(Incident, dist_m)
            .where(func.ST_DWithin(inc_geog, target_geog, float(radius_km) * 1000.0))
        )
        if is_demo_mode:
            stmt = stmt.where(Incident.is_demo.is_(True))
        else:
            stmt = stmt.where(
                Incident.is_demo.is_(False),
                Incident.verification_status == "VERIFIED",
                Incident.gps_valid.is_(True),
            )
        if species and species != "All":
            stmt = stmt.where(Incident.species.ilike(f"%{species.strip()}%"))
        if date_from is not None:
            stmt = stmt.where(Incident.date_time >= date_from)
        if date_to is not None:
            stmt = stmt.where(Incident.date_time <= date_to)
        stmt = stmt.order_by(dist_m.asc()).limit(limit)
        rows = db.execute(stmt).all()
        return [(inc, round(float(d or 0.0) / 1000.0, 3)) for inc, d in rows]

    stmt = select(Incident)
    if is_demo_mode:
        stmt = stmt.where(Incident.is_demo.is_(True))
    else:
        stmt = stmt.where(
            Incident.is_demo.is_(False),
            Incident.verification_status == "VERIFIED",
            Incident.gps_valid.is_(True),
        )
    if species and species != "All":
        stmt = stmt.where(Incident.species.ilike(f"%{species.strip()}%"))
    if date_from is not None:
        stmt = stmt.where(Incident.date_time >= date_from)
    if date_to is not None:
        stmt = stmt.where(Incident.date_time <= date_to)

    matched: list[tuple[Incident, float]] = []
    for inc in db.execute(stmt).scalars().all():
        if not is_valid_coordinate(inc.latitude, inc.longitude):
            continue
        dist = haversine_km(latitude, longitude, inc.latitude, inc.longitude)
        if dist <= radius_km:
            matched.append((inc, round(dist, 3)))
    matched.sort(key=lambda pair: pair[1])
    return matched[:limit]


def query_sightings_within_radius(
    db: Session,
    *,
    latitude: float,
    longitude: float,
    radius_km: float,
    species: str | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    limit: int = 200,
    data_mode: str = "production",
) -> list[tuple[Sighting, float]]:
    """Returns `(Sighting, distance_km)` within `radius_km` using PostGIS ST_DWithin on PostgreSQL.

    In default `production` mode, strictly isolates verified non-demo sightings with valid GPS.
    """
    if not is_valid_coordinate(latitude, longitude):
        return []

    is_demo_mode = str(data_mode or "").strip().lower() == "demo"

    if is_postgres_backend(db):
        target_geog = cast(
            func.ST_SetSRID(func.ST_MakePoint(longitude, latitude), 4326), Geography
        )
        s_geog = cast(Sighting.geom, Geography)
        dist_m = func.ST_Distance(s_geog, target_geog).label("distance_m")
        stmt = (
            select(Sighting, dist_m)
            .where(func.ST_DWithin(s_geog, target_geog, float(radius_km) * 1000.0))
        )
        if is_demo_mode:
            stmt = stmt.where(Sighting.is_demo.is_(True))
        else:
            stmt = stmt.where(
                Sighting.is_demo.is_(False),
                Sighting.verification_status == "VERIFIED",
                Sighting.gps_valid.is_(True),
            )
        if species and species != "All":
            stmt = stmt.where(Sighting.species.ilike(f"%{species.strip()}%"))
        if date_from is not None:
            stmt = stmt.where(Sighting.timestamp >= date_from)
        if date_to is not None:
            stmt = stmt.where(Sighting.timestamp <= date_to)
        stmt = stmt.order_by(dist_m.asc()).limit(limit)
        rows = db.execute(stmt).all()
        return [(s, round(float(d or 0.0) / 1000.0, 3)) for s, d in rows]

    stmt = select(Sighting)
    if is_demo_mode:
        stmt = stmt.where(Sighting.is_demo.is_(True))
    else:
        stmt = stmt.where(
            Sighting.is_demo.is_(False),
            Sighting.verification_status == "VERIFIED",
            Sighting.gps_valid.is_(True),
        )
    if species and species != "All":
        stmt = stmt.where(Sighting.species.ilike(f"%{species.strip()}%"))
    if date_from is not None:
        stmt = stmt.where(Sighting.timestamp >= date_from)
    if date_to is not None:
        stmt = stmt.where(Sighting.timestamp <= date_to)

    matched: list[tuple[Sighting, float]] = []
    for s in db.execute(stmt).scalars().all():
        if not is_valid_coordinate(s.latitude, s.longitude):
            continue
        dist = haversine_km(latitude, longitude, s.latitude, s.longitude)
        if dist <= radius_km:
            matched.append((s, round(dist, 3)))
    matched.sort(key=lambda pair: pair[1])
    return matched[:limit]


def find_nearest_village_from_list(
    latitude: float,
    longitude: float,
    villages: list[Village],
) -> tuple[Village | None, float | None]:
    """Finds the nearest valid village from an already-loaded batch (avoids N+1 queries)."""
    if not is_valid_coordinate(latitude, longitude) or not villages:
        return None, None
    best_v: Village | None = None
    best_dist: float | None = None
    for v in villages:
        if not is_valid_coordinate(v.latitude, v.longitude):
            continue
        d = haversine_km(latitude, longitude, float(v.latitude), float(v.longitude))
        if best_dist is None or d < best_dist:
            best_dist = d
            best_v = v
    return best_v, (round(best_dist, 3) if best_dist is not None else None)


def build_incident_dbscan_query(
    incident_ids: list[Any],
    *,
    eps_km: float = DEFAULT_HOTSPOT_DBSCAN_EPS_KM,
    min_samples: int = DEFAULT_HOTSPOT_DBSCAN_MIN_POINTS,
) -> Select:
    """Builds the PostGIS ST_ClusterDBSCAN window query for incident hotspot clustering.

    PostGIS signature:
        ST_ClusterDBSCAN(geometry, eps double precision, minpoints integer) OVER ()

    All three arguments are passed positionally to `func.ST_ClusterDBSCAN` (SQLAlchemy
    ignores unknown keyword arguments such as `eps=`/`minpoints=` on `func.*`, which
    previously emitted an invalid 1-argument `ST_ClusterDBSCAN(geometry)` call).
    `Incident.geom` (EPSG:4326 POINT) is projected to EPSG:3857 meters via `ST_Transform`
    so the first argument remains a PostGIS geometry value and is never cast to INTEGER.
    """
    eps_meters, min_points = normalize_dbscan_parameters(
        eps_km=eps_km, min_samples=min_samples
    )
    geom_3857 = func.ST_Transform(Incident.geom, METRIC_PROJECTION_SRID)
    cluster_expr = (
        func.ST_ClusterDBSCAN(
            geom_3857,
            cast(eps_meters, Double),
            cast(min_points, Integer),
        )
        .over()
        .label("cluster_id")
    )
    return select(Incident.id, cluster_expr).where(Incident.id.in_(incident_ids))


def cluster_incident_hotspots(
    db: Session,
    incidents: list[Incident],
    *,
    eps_km: float = DEFAULT_HOTSPOT_DBSCAN_EPS_KM,
    min_samples: int = DEFAULT_HOTSPOT_DBSCAN_MIN_POINTS,
) -> dict[str, int]:
    """Clusters incident locations using PostGIS ST_ClusterDBSCAN on PostgreSQL, else Python DBSCAN."""
    normalize_dbscan_parameters(eps_km=eps_km, min_samples=min_samples)
    valid_incidents = [
        inc for inc in incidents if is_valid_coordinate(inc.latitude, inc.longitude)
    ]
    if not valid_incidents:
        return {}

    if is_postgres_backend(db):
        inc_ids = [inc.id for inc in valid_incidents]
        stmt = build_incident_dbscan_query(
            inc_ids, eps_km=eps_km, min_samples=min_samples
        )
        rows = db.execute(stmt).all()
        return {str(row[0]): (int(row[1]) if row[1] is not None else -1) for row in rows}

    coords = [(float(inc.latitude), float(inc.longitude)) for inc in valid_incidents]
    labels = cluster_spatial_points_dbscan(coords, eps_km=eps_km, min_samples=min_samples)
    return {str(inc.id): int(label) for inc, label in zip(valid_incidents, labels)}


def compute_spatial_extent(points: list[tuple[float, float]]) -> dict[str, Any] | None:
    valid = [(lat, lng) for lat, lng in points if is_valid_coordinate(lat, lng)]
    if not valid:
        return None
    lats = [p[0] for p in valid]
    lngs = [p[1] for p in valid]
    return {
        "min_lat": round(min(lats), 6),
        "max_lat": round(max(lats), 6),
        "min_lng": round(min(lngs), 6),
        "max_lng": round(max(lngs), 6),
        "center_lat": round(sum(lats) / len(lats), 6),
        "center_lng": round(sum(lngs) / len(lngs), 6),
    }
