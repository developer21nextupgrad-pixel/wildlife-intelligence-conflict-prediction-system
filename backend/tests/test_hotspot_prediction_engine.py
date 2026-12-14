"""Comprehensive test suite for WICPS Phase 2 — Wildlife Hotspot Prediction Engine.

Covers:
1. Coordinate validation & event preprocessing (invalid coords, NaN/inf, (0,0), timestamps, dedup).
2. Metric hexagonal & square spatial grid generation (EPSG:4326 closed polygons, exact areas, neighbors).
3. Incident aggregation, DBSCAN geographic clustering, and spatial density calculations.
4. Explainable risk scoring, configurable weight normalization, classification thresholds,
   sighting-only safety cap, and graceful missing-data handling.
5. Explicit separation of observed historical hotspot detection vs. future-risk forecasting
   (EWMA time-series forecast vs. baseline_risk_estimate).
6. Empty dataset handling without fabricating zones or metrics.
7. Leak-free temporal + spatial backtest validation (Precision, Recall, F1, FPR, Spatial Hit Rate,
   Buffer Spatial Hit Rate, PAI) with explicit zero-leakage invariance proof.
8. Prediction determinism & reproducibility.
9. FastAPI authentication (401) & RBAC (operator vs. reviewer/admin 403/201/202).
10. End-to-end DB + API workflow: verified-only vs. unverified/demo isolation, retry-safe
    idempotency_key, district/range/beat/species/risk/date filters, RFC 7946 GeoJSON output,
    additive /api/v1/gis/features?layer=hotspots integration, zone detail & explanation, and /validate.
11. Async background execution via HotspotWorkerManager and safe retry of failed runs.
12. Alembic migration 0014_hotspot_prediction_engine upgrade, idempotency, and non-destructive downgrade.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import math
from pathlib import Path
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.api.routes.hotspots import _get_worker_dep
from app.core.database import get_db
from app.main import create_application
from app.models import HotspotAnalysisRun, HotspotZone, Incident, Sighting, Village
from app.services.hotspot_algorithms import (
    DEFAULT_HOTSPOT_WEIGHTS,
    GridSpec,
    HotspotEvent,
    SettlementPoint,
    assign_point_to_grid_cell,
    classify_hotspot_risk,
    compute_hotspot_grid_analysis,
    evaluate_hotspot_temporal_validation,
    neighbor_cell_indices,
    normalize_hotspot_weights,
    polygon_lat_lng_to_geojson_ring,
    validate_and_preprocess_events,
)
from app.services.hotspot_prediction_service import process_hotspot_run_in_background
from app.services.spatial import make_point_geom
from tests.conftest import auth_headers, make_test_settings


# ---------------------------------------------------------------------------
# Pure Geospatial, Scoring, Forecasting & Validation Unit Tests
# ---------------------------------------------------------------------------


def test_coordinate_validation_and_preprocessing() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    window_start = now - timedelta(days=90)

    raw_events = [
        # Valid incident
        {
            "event_id": "inc-1",
            "event_type": "incident",
            "timestamp": now - timedelta(days=5),
            "latitude": 28.5012,
            "longitude": 80.7014,
            "species": "Tiger",
            "severity": "High",
            "district": "Lakhimpur Kheri",
            "forest_range": "Dudhwa Range",
            "beat": "Sathiana Beat",
        },
        # Exact duplicate by spatial+species+30m bucket -> should be deduplicated
        {
            "event_id": "inc-1-dup",
            "event_type": "incident",
            "timestamp": now - timedelta(days=5),
            "latitude": 28.5012,
            "longitude": 80.7014,
            "species": "Tiger",
            "severity": "High",
        },
        # Invalid coordinates: None, out-of-range, NaN, inf, Null Island (0, 0)
        {
            "event_id": "bad-none",
            "event_type": "incident",
            "timestamp": now - timedelta(days=2),
            "latitude": None,
            "longitude": 80.70,
            "species": "Tiger",
        },
        {
            "event_id": "bad-range",
            "event_type": "incident",
            "timestamp": now - timedelta(days=2),
            "latitude": 95.0,
            "longitude": 80.70,
            "species": "Tiger",
        },
        {
            "event_id": "bad-nan",
            "event_type": "sighting",
            "timestamp": now - timedelta(days=2),
            "latitude": float("nan"),
            "longitude": 80.70,
            "species": "Leopard",
        },
        {
            "event_id": "bad-inf",
            "event_type": "sighting",
            "timestamp": now - timedelta(days=2),
            "latitude": 28.5,
            "longitude": float("inf"),
            "species": "Leopard",
        },
        {
            "event_id": "bad-zero",
            "event_type": "incident",
            "timestamp": now - timedelta(days=2),
            "latitude": 0.0,
            "longitude": 0.0,
            "species": "Elephant",
        },
        # Missing timestamp
        {
            "event_id": "bad-ts",
            "event_type": "incident",
            "timestamp": None,
            "latitude": 28.51,
            "longitude": 80.71,
            "species": "Elephant",
        },
        # Outside lookback window (too old) and future beyond window_end
        {
            "event_id": "too-old",
            "event_type": "incident",
            "timestamp": now - timedelta(days=120),
            "latitude": 28.52,
            "longitude": 80.72,
            "species": "Tiger",
        },
        {
            "event_id": "future-evt",
            "event_type": "incident",
            "timestamp": now + timedelta(days=2),
            "latitude": 28.52,
            "longitude": 80.72,
            "species": "Tiger",
        },
        # Valid sighting with explicit dedup_key
        {
            "event_id": "sight-1",
            "event_type": "sighting",
            "timestamp": now - timedelta(days=1),
            "latitude": 28.5050,
            "longitude": 80.7050,
            "species": "Leopard",
            "dedup_key": "ext-sight-001",
        },
        {
            "event_id": "sight-1-dup",
            "event_type": "sighting",
            "timestamp": now - timedelta(hours=12),
            "latitude": 28.5550,
            "longitude": 80.7550,
            "species": "Leopard",
            "dedup_key": "ext-sight-001",
        },
    ]

    cleaned, stats = validate_and_preprocess_events(
        raw_events,
        window_start=window_start,
        window_end=now,
    )

    assert len(cleaned) == 2
    assert [e.event_id for e in cleaned] == ["inc-1", "sight-1"]
    assert stats["input_total"] == len(raw_events)
    assert stats["valid_retained"] == 2
    assert stats["invalid_coordinates_rejected"] == 5
    assert stats["invalid_timestamps_rejected"] == 1
    assert stats["out_of_window_excluded"] == 2
    assert stats["duplicates_removed"] == 2


def test_hex_and_square_spatial_grid_generation() -> None:
    lat, lng = 28.5025, 80.6981

    hex_spec = GridSpec(grid_type="hex", cell_size_km=3.0, ref_lat_deg=28.5)
    hex_cell = assign_point_to_grid_cell(lat, lng, hex_spec)
    assert hex_cell.cell_key.startswith("HEX:")
    assert len(hex_cell.polygon_lat_lng) == 7  # 6 vertices + closing vertex
    assert hex_cell.polygon_lat_lng[0] == hex_cell.polygon_lat_lng[-1]
    assert math.isclose(
        hex_cell.area_sq_km,
        round((math.sqrt(3.0) / 2.0) * 9.0, 4),
        rel_tol=1e-4,
    )
    assert len(neighbor_cell_indices(hex_cell)) == 6
    # Deterministic re-assignment of cell centroid maps back to exact same cell
    assert (
        assign_point_to_grid_cell(hex_cell.center_lat, hex_cell.center_lng, hex_spec).cell_key
        == hex_cell.cell_key
    )

    sq_spec = GridSpec(grid_type="square", cell_size_km=2.5, ref_lat_deg=28.5)
    sq_cell = assign_point_to_grid_cell(lat, lng, sq_spec)
    assert sq_cell.cell_key.startswith("SQ:")
    assert len(sq_cell.polygon_lat_lng) == 5  # 4 corners + closing corner
    assert sq_cell.polygon_lat_lng[0] == sq_cell.polygon_lat_lng[-1]
    assert math.isclose(sq_cell.area_sq_km, 6.25, rel_tol=1e-4)
    assert len(neighbor_cell_indices(sq_cell)) == 8
    assert (
        assign_point_to_grid_cell(sq_cell.center_lat, sq_cell.center_lng, sq_spec).cell_key
        == sq_cell.cell_key
    )

    # RFC 7946 GeoJSON conversion outputs [lng, lat] closed rings
    geojson_ring = polygon_lat_lng_to_geojson_ring(hex_cell.polygon_lat_lng)
    assert len(geojson_ring) == 7
    assert geojson_ring[0] == geojson_ring[-1]
    assert math.isclose(geojson_ring[0][0], hex_cell.polygon_lat_lng[0][1], abs_tol=1e-6)
    assert math.isclose(geojson_ring[0][1], hex_cell.polygon_lat_lng[0][0], abs_tol=1e-6)

    with pytest.raises(ValueError):
        assign_point_to_grid_cell(0.0, 0.0, hex_spec)
    with pytest.raises(ValueError):
        GridSpec(grid_type="hex", cell_size_km=-1.0)


def test_incident_aggregation_clustering_and_density() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    events = [
        # Dense cluster A (4 incidents + 2 sightings within ~500m)
        HotspotEvent("i1", "incident", now - timedelta(days=2), 28.5000, 80.7000, "Tiger", "Critical", "Lakhimpur Kheri", "Dudhwa Range", "Sathiana Beat"),
        HotspotEvent("i2", "incident", now - timedelta(days=10), 28.5015, 80.7010, "Tiger", "High", "Lakhimpur Kheri", "Dudhwa Range", "Sathiana Beat"),
        HotspotEvent("i3", "incident", now - timedelta(days=40), 28.5020, 80.7018, "Tiger", "High", "Lakhimpur Kheri", "Dudhwa Range", "Sathiana Beat"),
        HotspotEvent("i4", "incident", now - timedelta(days=75), 28.5008, 80.7005, "Tiger", "Medium", "Lakhimpur Kheri", "Dudhwa Range", "Sathiana Beat"),
        HotspotEvent("s1", "sighting", now - timedelta(days=1), 28.5012, 80.7011, "Tiger", "Verified", "Lakhimpur Kheri", "Dudhwa Range", "Sathiana Beat"),
        HotspotEvent("s2", "sighting", now - timedelta(days=6), 28.5010, 80.7009, "Leopard", "Verified", "Lakhimpur Kheri", "Dudhwa Range", "Sathiana Beat"),
        # Isolated remote incident ~55 km away (noise point in DBSCAN)
        HotspotEvent("i5", "incident", now - timedelta(days=50), 29.0000, 80.7000, "Leopard", "Low", "Pilibhit", "Mala Range", "Mala Beat"),
    ]
    settlements = [
        SettlementPoint("v1", "Sathiana Village", 28.5030, 80.7030, "Lakhimpur Kheri", "Dudhwa Range", 0.5),
    ]

    result = compute_hotspot_grid_analysis(
        events,
        settlements=settlements,
        reference_time=now,
        lookback_days=180,
        recent_window_days=30,
        grid_type="hex",
        cell_size_km=3.0,
        cluster_eps_km=3.5,
        cluster_min_samples=2,
    )

    assert result["summary"]["incidents_evaluated"] == 5
    assert result["summary"]["sightings_evaluated"] == 2
    assert result["summary"]["clusters_identified"] == 1
    assert len(result["hotspots"]) == 2

    top_zone = result["hotspots"][0]
    remote_zone = result["hotspots"][1]
    assert top_zone["incident_count"] == 4
    assert top_zone["recent_incident_count"] == 2
    assert top_zone["sighting_count"] == 2
    assert top_zone["cluster_id"] == 0
    assert top_zone["dominant_species"] == "Tiger"
    assert top_zone["nearest_village_name"] == "Sathiana Village"
    assert top_zone["spatial_density_per_sq_km"] == round(6 / top_zone["area_sq_km"], 4)
    assert top_zone["predicted_risk_score"] > remote_zone["predicted_risk_score"]
    assert remote_zone["cluster_id"] is None


def test_risk_scoring_weights_classification_and_missing_data() -> None:
    # Consistent uppercase risk categories
    assert classify_hotspot_risk(0.0) == "LOW"
    assert classify_hotspot_risk(24.9) == "LOW"
    assert classify_hotspot_risk(25.0) == "MEDIUM"
    assert classify_hotspot_risk(49.9) == "MEDIUM"
    assert classify_hotspot_risk(50.0) == "HIGH"
    assert classify_hotspot_risk(74.9) == "HIGH"
    assert classify_hotspot_risk(75.0) == "CRITICAL"
    assert classify_hotspot_risk(100.0) == "CRITICAL"

    # Weight normalization and validation
    default_norm = normalize_hotspot_weights(None)
    assert math.isclose(sum(default_norm.values()), 1.0, abs_tol=1e-4)
    assert set(default_norm.keys()) == set(DEFAULT_HOTSPOT_WEIGHTS.keys())

    custom_norm = normalize_hotspot_weights(
        {
            "historical_incident_frequency": 2.0,
            "recent_incident_activity": 2.0,
            "sighting_density": 0.0,
            "spatial_proximity_clustering": 0.0,
            "temporal_recurrence": 0.0,
            "settlement_proximity": 0.0,
        }
    )
    assert math.isclose(custom_norm["historical_incident_frequency"], 0.5, abs_tol=1e-5)
    assert math.isclose(custom_norm["recent_incident_activity"], 0.5, abs_tol=1e-5)

    with pytest.raises(ValueError, match="Unknown"):
        normalize_hotspot_weights({"bogus_factor": 1.0})
    with pytest.raises(ValueError, match=">= 0"):
        normalize_hotspot_weights({"sighting_density": -0.5})
    with pytest.raises(ValueError, match="positive"):
        normalize_hotspot_weights({k: 0.0 for k in DEFAULT_HOTSPOT_WEIGHTS})

    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    # Sighting-only cell with many sightings + NO villages (missing settlement data)
    sightings_only = [
        HotspotEvent(
            f"s-{i}",
            "sighting",
            now - timedelta(days=i * 3),
            28.5005 + (i % 3) * 0.0002,
            80.7005 + (i % 3) * 0.0002,
            "Elephant",
            "Verified",
        )
        for i in range(12)
    ]

    result = compute_hotspot_grid_analysis(
        sightings_only,
        settlements=(),  # missing village layer
        reference_time=now,
        lookback_days=180,
        recent_window_days=30,
    )

    assert result["settlement_data_available"] is False
    assert result["environmental_data_available"] is False
    # Settlement weight redistributed -> active weights still sum to ~1.0 with settlement=0
    assert result["weights_used"]["settlement_proximity"] == 0.0
    assert math.isclose(sum(result["weights_used"].values()), 1.0, abs_tol=1e-3)

    zone = result["hotspots"][0]
    # Sighting-only safety cap prevents CRITICAL escalation without verified conflict incidents
    assert zone["predicted_risk_score"] <= 58.0
    assert zone["risk_category"] != "CRITICAL"

    factors_by_key = {f["factor_key"]: f for f in zone["contributing_factors"]}
    assert factors_by_key["settlement_proximity"]["data_available"] is False
    assert factors_by_key["environmental_weather"]["data_available"] is False
    assert factors_by_key["environmental_weather"]["contribution_points"] == 0.0


def test_historical_vs_future_prediction_separation_and_sufficiency() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    settlements = [SettlementPoint("v1", "Kishanpur", 28.4005, 80.5005)]

    # Case A: Sparse history (4 incidents over 10 days) -> must stay baseline_risk_estimate
    sparse_events = [
        HotspotEvent(f"sp-{i}", "incident", now - timedelta(days=i * 3), 28.4000, 80.5000, "Tiger", "High")
        for i in range(4)
    ]
    sparse_res = compute_hotspot_grid_analysis(
        sparse_events,
        settlements=settlements,
        reference_time=now,
        lookback_days=180,
    )
    assert sparse_res["forecast_mode"] == "baseline_risk_estimate"
    assert sparse_res["forecast_sufficiency"]["can_forecast_time_series"] is False
    assert len(sparse_res["forecast_sufficiency"]["missing_requirements"]) >= 2
    assert sparse_res["hotspots"][0]["forecast_mode"] == "baseline_risk_estimate"
    assert sparse_res["hotspots"][0]["forecast_expected_incidents"] is None

    # Case B: Longitudinal history (16 incidents spanning 112 days across >= 10 active weeks)
    # Cell 1: accelerating recent activity; Cell 2: old historical activity that stopped 60+ days ago
    longitudinal_events: list[HotspotEvent] = []
    # Accelerating cell (10 incidents spread over 100 days, heavy in recent 20 days)
    accel_days = [110, 95, 80, 65, 50, 35, 18, 12, 6, 2]
    for idx, d in enumerate(accel_days):
        longitudinal_events.append(
            HotspotEvent(f"acc-{idx}", "incident", now - timedelta(days=d), 28.4000, 80.5000, "Tiger", "High")
        )
    # Dormant historical cell (6 incidents all 70-115 days ago, 0 recent)
    dormant_days = [115, 108, 100, 92, 84, 76]
    for idx, d in enumerate(dormant_days):
        longitudinal_events.append(
            HotspotEvent(f"dor-{idx}", "incident", now - timedelta(days=d), 28.6000, 80.8000, "Leopard", "High")
        )

    ts_res = compute_hotspot_grid_analysis(
        longitudinal_events,
        settlements=settlements,
        reference_time=now,
        lookback_days=180,
        recent_window_days=30,
        forecast_horizon_days=14,
    )
    assert ts_res["forecast_mode"] == "time_series_forecast"
    assert ts_res["forecast_sufficiency"]["can_forecast_time_series"] is True
    assert ts_res["forecast_sufficiency"]["missing_requirements"] == []

    by_species = {z["dominant_species"]: z for z in ts_res["hotspots"]}
    active_zone = by_species["Tiger"]
    dormant_zone = by_species["Leopard"]

    assert active_zone["forecast_mode"] == "time_series_forecast"
    assert active_zone["forecast_expected_incidents"] is not None
    assert active_zone["forecast_expected_incidents"] > 0.0
    # Historical hotspot score and future predicted risk score are computed independently
    assert dormant_zone["historical_hotspot_score"] > 0.0
    assert dormant_zone["predicted_risk_score"] < dormant_zone["historical_hotspot_score"]
    assert active_zone["predicted_risk_score"] > dormant_zone["predicted_risk_score"]


def test_empty_dataset_handling() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    result = compute_hotspot_grid_analysis(
        [],
        settlements=[],
        reference_time=now,
        lookback_days=180,
    )
    assert result["forecast_mode"] == "insufficient_data"
    assert result["hotspots"] == []
    assert result["summary"]["hotspot_count"] == 0
    assert result["summary"]["incidents_evaluated"] == 0
    assert result["summary"]["clusters_identified"] == 0
    assert len(result["forecast_sufficiency"]["missing_requirements"]) == 3


def test_temporal_validation_and_zero_data_leakage() -> None:
    cutoff = datetime(2026, 5, 1, 0, 0, tzinfo=timezone.utc)
    settlements = [SettlementPoint("v1", "Dudhwa Edge", 28.5010, 80.7010)]

    # Build strong training history STRICTLY before cutoff in Cell A (hot) and weak history in Cell B (cool)
    train_events: list[HotspotEvent] = []
    for idx, d in enumerate([120, 100, 80, 60, 45, 25, 14, 7, 2]):
        train_events.append(
            HotspotEvent(f"tr-a-{idx}", "incident", cutoff - timedelta(days=d), 28.5005, 80.7005, "Tiger", "Critical")
        )
    train_events.append(
        HotspotEvent("tr-b-0", "incident", cutoff - timedelta(days=110), 28.7500, 80.9500, "Leopard", "Low")
    )

    # Held-out future evaluation incidents STRICTLY >= cutoff
    eval_events_base = [
        HotspotEvent("ev-1", "incident", cutoff + timedelta(days=3), 28.5008, 80.7008, "Tiger", "High"),
        HotspotEvent("ev-2", "incident", cutoff + timedelta(days=12), 28.5004, 80.7002, "Tiger", "High"),
    ]

    val_base = evaluate_hotspot_temporal_validation(
        train_events + eval_events_base,
        settlements=settlements,
        cutoff_time=cutoff,
        train_window_days=180,
        eval_window_days=30,
        alert_threshold_score=50.0,
    )
    assert val_base["evaluated"] is True
    assert val_base["leakage_free_verified"] is True
    assert val_base["train_events_count"] == len(train_events)
    assert val_base["eval_incidents_count"] == 2
    assert val_base["metrics"]["tp"] == 1
    assert val_base["metrics"]["fp"] == 0
    assert val_base["metrics"]["fn"] == 0
    assert val_base["metrics"]["precision"] == 1.0
    assert val_base["metrics"]["recall"] == 1.0
    assert val_base["metrics"]["f1_score"] == 1.0
    assert val_base["metrics"]["spatial_hit_rate"] == 1.0
    assert val_base["metrics"]["buffer_spatial_hit_rate"] == 1.0
    assert val_base["metrics"]["prediction_accuracy_index"] is not None
    assert val_base["metrics"]["prediction_accuracy_index"] > 1.0

    # Zero-leakage proof: adding 25 severe incidents AFTER cutoff at a completely different
    # location must NOT change the predicted_hotspot_cells derived from pre-cutoff training data!
    injected_future_shock = [
        HotspotEvent(
            f"future-shock-{i}",
            "incident",
            cutoff + timedelta(days=1 + (i % 10)),
            28.7500,
            80.9500,
            "Tiger",
            "Critical",
        )
        for i in range(25)
    ]
    val_mutated = evaluate_hotspot_temporal_validation(
        train_events + eval_events_base + injected_future_shock,
        settlements=settlements,
        cutoff_time=cutoff,
        train_window_days=180,
        eval_window_days=30,
        alert_threshold_score=50.0,
    )
    assert val_mutated["train_events_count"] == val_base["train_events_count"]
    assert val_mutated["predicted_hotspot_cells"] == val_base["predicted_hotspot_cells"]
    assert val_mutated["metrics"]["tp"] == 1
    assert val_mutated["metrics"]["fn"] == 1  # Cell B was NOT leaked into pre-cutoff predictions

    # Insufficient data must return evaluated=False and NEVER fabricate metrics
    val_empty = evaluate_hotspot_temporal_validation(
        train_events[:1],
        cutoff_time=cutoff,
        train_window_days=180,
        eval_window_days=30,
    )
    assert val_empty["evaluated"] is False
    assert val_empty["metrics"]["precision"] is None
    assert val_empty["metrics"]["recall"] is None
    assert val_empty["metrics"]["spatial_hit_rate"] is None
    assert val_empty["reason"] is not None


def test_prediction_reproducibility() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    events = [
        HotspotEvent(f"rep-{i}", "incident", now - timedelta(days=i * 7 + 1), 28.50 + (i % 3) * 0.04, 80.70 + (i % 2) * 0.04, "Tiger" if i % 2 == 0 else "Leopard", "High")
        for i in range(14)
    ]
    settlements = [SettlementPoint("v1", "Palia", 28.52, 80.71)]

    run_a = compute_hotspot_grid_analysis(events, settlements=settlements, reference_time=now, grid_type="hex", cell_size_km=3.0)
    run_b = compute_hotspot_grid_analysis(list(reversed(events)), settlements=settlements, reference_time=now, grid_type="hex", cell_size_km=3.0)

    assert run_a["forecast_mode"] == run_b["forecast_mode"]
    assert run_a["summary"] == run_b["summary"]
    assert [
        (z["hotspot_code"], z["predicted_risk_score"], z["historical_hotspot_score"], z["risk_category"])
        for z in run_a["hotspots"]
    ] == [
        (z["hotspot_code"], z["predicted_risk_score"], z["historical_hotspot_score"], z["risk_category"])
        for z in run_b["hotspots"]
    ]


# ---------------------------------------------------------------------------
# FastAPI, RBAC, Database, GeoJSON, Async Worker & Alembic Integration Tests
# ---------------------------------------------------------------------------


def _seed_verified_and_unverified_records(db_session: Session, now: datetime) -> None:
    """Seeds realistic verified records plus unverified/demo records to test strict isolation."""
    v1 = Village(
        name="Sathiana Forest Village",
        district="Lakhimpur Kheri",
        forest_range="Dudhwa Range",
        population=1800,
        households=340,
        forest_distance_km=0.8,
        latitude=28.5018,
        longitude=80.7018,
        geom=make_point_geom(28.5018, 80.7018, is_postgres=False),
        risk_level="High",
        risk_score=74,
        assigned_rrt="Dudhwa RRT Alpha",
        emergency_contact="+91-5871-220100",
        is_demo=False,
    )
    v2 = Village(
        name="Mala Canal Village",
        district="Pilibhit",
        forest_range="Mala Range",
        population=1200,
        households=220,
        forest_distance_km=1.4,
        latitude=28.7210,
        longitude=80.1210,
        geom=make_point_geom(28.7210, 80.1210, is_postgres=False),
        risk_level="Moderate",
        risk_score=45,
        assigned_rrt="Pilibhit RRT Beta",
        emergency_contact="+91-5882-250100",
        is_demo=False,
    )
    db_session.add_all([v1, v2])
    db_session.flush()

    # 14 verified incidents across 95 days in Dudhwa Range (enables time_series_forecast)
    dudhwa_days = [95, 85, 76, 68, 60, 52, 44, 36, 28, 20, 14, 9, 4, 1]
    for idx, d in enumerate(dudhwa_days):
        lat = 28.5005 + (idx % 3) * 0.0008
        lng = 80.7005 + (idx % 3) * 0.0008
        db_session.add(
            Incident(
                incident_code=f"INC-VER-DUD-{idx:03d}",
                species="Tiger",
                date_time=now - timedelta(days=d),
                latitude=lat,
                longitude=lng,
                geom=make_point_geom(lat, lng, is_postgres=False),
                village_id=v1.id,
                village="Sathiana Forest Village",
                district="Lakhimpur Kheri",
                forest_range="Dudhwa Range",
                incident_type="Livestock Predation",
                severity="Critical" if idx >= 10 else "High",
                description="Verified conflict report near Sathiana fringe.",
                reported_by="Forest Guard A",
                verification_status="VERIFIED",
                gps_valid=True,
                raw_record_json={"beat": "Sathiana Beat"},
                is_demo=False,
            )
        )

    # 2 verified incidents in Pilibhit / Mala Range (distinct district/species/beat)
    for idx, d in enumerate([35, 5]):
        lat = 28.7200 + idx * 0.0005
        lng = 80.1200 + idx * 0.0005
        db_session.add(
            Incident(
                incident_code=f"INC-VER-PIL-{idx:03d}",
                species="Leopard",
                date_time=now - timedelta(days=d),
                latitude=lat,
                longitude=lng,
                geom=make_point_geom(lat, lng, is_postgres=False),
                village_id=v2.id,
                village="Mala Canal Village",
                district="Pilibhit",
                forest_range="Mala Range",
                incident_type="Crop Raiding",
                severity="Medium",
                description="Verified conflict report near Mala canal.",
                reported_by="Forest Guard B",
                verification_status="VERIFIED",
                gps_valid=True,
                raw_record_json={"beat": "Mala North Beat"},
                is_demo=False,
            )
        )

    # 1 unverified PENDING incident in a distant district -> MUST be excluded in production mode
    db_session.add(
        Incident(
            incident_code="INC-UNVER-001",
            species="Elephant",
            date_time=now - timedelta(days=2),
            latitude=27.9000,
            longitude=81.4000,
            geom=make_point_geom(27.9000, 81.4000, is_postgres=False),
            village="Unverified Fringe",
            district="Bahraich",
            forest_range="Katarniaghat Range",
            incident_type="Crop Raiding",
            severity="Critical",
            description="Pending unverified report.",
            reported_by="Citizen Portal",
            verification_status="PENDING",
            gps_valid=True,
            is_demo=False,
        )
    )

    # 1 demo incident -> MUST be excluded in production mode
    db_session.add(
        Incident(
            incident_code="INC-DEMO-001",
            species="Elephant",
            date_time=now - timedelta(days=2),
            latitude=26.9000,
            longitude=82.2000,
            geom=make_point_geom(26.9000, 82.2000, is_postgres=False),
            village="Demo Village",
            district="Demo Division",
            forest_range="Demo Range",
            incident_type="Crop Raiding",
            severity="Critical",
            description="Synthetic demo record.",
            reported_by="Demo Seed",
            verification_status="VERIFIED",
            gps_valid=True,
            is_demo=True,
        )
    )

    # 2 verified sightings in Dudhwa Range
    for idx, d in enumerate([8, 2]):
        db_session.add(
            Sighting(
                sighting_code=f"SGT-VER-DUD-{idx:03d}",
                species="Tiger",
                timestamp=now - timedelta(days=d),
                latitude=28.5010,
                longitude=80.7010,
                geom=make_point_geom(28.5010, 80.7010, is_postgres=False),
                location_name="Sathiana Watchtower",
                district="Lakhimpur Kheri",
                forest_range="Dudhwa Range",
                observation_details="Adult tiger observed moving along grassland edge.",
                observer_name="Watcher Ram",
                observer_role="Beat Guard",
                verified_by_forest_guard=True,
                verification_status="VERIFIED",
                gps_valid=True,
                raw_record_json={"beat": "Sathiana Beat"},
                is_demo=False,
            )
        )

    db_session.commit()


def test_api_authentication_and_rbac(
    anon_client: TestClient,
    operator_client: TestClient,
    reviewer_client: TestClient,
) -> None:
    fake_id = str(uuid.uuid4())
    # Unauthenticated requests -> 401
    assert anon_client.post("/api/v1/hotspots/runs", json={}).status_code == 401
    assert anon_client.get("/api/v1/hotspots/runs").status_code == 401
    assert anon_client.get(f"/api/v1/hotspots/runs/{fake_id}").status_code == 401
    assert anon_client.post(f"/api/v1/hotspots/runs/{fake_id}/retry").status_code == 401
    assert anon_client.get("/api/v1/hotspots/zones").status_code == 401
    assert anon_client.get("/api/v1/hotspots/zones/geojson").status_code == 401
    assert anon_client.get(f"/api/v1/hotspots/zones/{fake_id}").status_code == 401
    assert anon_client.get(f"/api/v1/hotspots/zones/{fake_id}/explanation").status_code == 401
    assert (
        anon_client.post(
            "/api/v1/hotspots/validate",
            json={"cutoff_time": datetime.now(timezone.utc).isoformat()},
        ).status_code
        == 401
    )

    # Operator role cannot trigger or retry prediction runs (requires reviewer+),
    # but CAN read runs, zones, GeoJSON, and run temporal validation
    assert operator_client.post("/api/v1/hotspots/runs", json={}).status_code == 403
    assert operator_client.post(f"/api/v1/hotspots/runs/{fake_id}/retry").status_code == 403
    assert operator_client.get("/api/v1/hotspots/runs").status_code == 200
    assert operator_client.get("/api/v1/hotspots/zones").status_code == 200
    assert operator_client.get("/api/v1/hotspots/zones/geojson").status_code == 200
    assert (
        operator_client.post(
            "/api/v1/hotspots/validate",
            json={"cutoff_time": datetime.now(timezone.utc).isoformat()},
        ).status_code
        == 200
    )

    # Reviewer role can trigger runs (empty dataset returns completed run with insufficient_data)
    res = reviewer_client.post("/api/v1/hotspots/runs", json={"grid_type": "hex"})
    assert res.status_code == 201
    body = res.json()
    assert body["status"] == "completed"
    assert body["forecast_mode"] == "insufficient_data"
    assert body["hotspot_count"] == 0


def test_end_to_end_hotspot_run_filters_geojson_explanation_and_idempotency(
    db_session: Session,
    client: TestClient,
    operator_client: TestClient,
) -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    _seed_verified_and_unverified_records(db_session, now)

    payload = {
        "data_mode": "production",
        "grid_type": "hex",
        "cell_size_km": 3.0,
        "lookback_days": 180,
        "recent_window_days": 30,
        "forecast_horizon_days": 14,
        "reference_time": now.isoformat(),
        "run_temporal_validation": True,
        "idempotency_key": "run-upfd-2026-06-15-v1",
    }

    # 1. Trigger sync hotspot generation run
    create_res = client.post("/api/v1/hotspots/runs", json=payload)
    assert create_res.status_code == 201
    run_data = create_res.json()
    run_id = run_data["id"]

    assert run_data["status"] == "completed"
    assert run_data["progress_percent"] == 100
    assert run_data["is_current"] is True
    assert run_data["forecast_mode"] == "time_series_forecast"
    # Strictly excluded PENDING (Bahraich) and DEMO (Demo Division) records -> only 2 cells (Dudhwa + Pilibhit)
    assert run_data["hotspot_count"] == 2
    assert run_data["weights"]["calibrated"] is False
    assert "missing_inputs" in run_data["input_summary"]
    assert run_data["validation_metrics"] is not None
    assert run_data["validation_metrics"]["leakage_free_verified"] is True

    # 2. Retry with identical idempotency_key -> returns 200 OK with exact same run_id (no duplicate work)
    dup_res = client.post("/api/v1/hotspots/runs", json=payload)
    assert dup_res.status_code == 200
    assert dup_res.json()["id"] == run_id

    # 3. Check run status & run listing
    status_res = operator_client.get(f"/api/v1/hotspots/runs/{run_id}")
    assert status_res.status_code == 200
    assert status_res.json()["hotspot_count"] == 2

    runs_list = operator_client.get("/api/v1/hotspots/runs?data_mode=production&status=completed")
    assert runs_list.status_code == 200
    assert runs_list.json()["total"] == 1

    # 4. Query zones with district, range, beat, species, risk_category, and date filters
    all_zones = operator_client.get("/api/v1/hotspots/zones").json()
    assert all_zones["total"] == 2
    assert all_zones["crs"] == "EPSG:4326"
    districts_found = {z["district"] for z in all_zones["items"]}
    assert districts_found == {"Lakhimpur Kheri", "Pilibhit"}
    assert "Bahraich" not in districts_found
    assert "Demo Division" not in districts_found

    dudhwa_filtered = operator_client.get(
        "/api/v1/hotspots/zones",
        params={
            "district": "Lakhimpur",
            "range": "Dudhwa",
            "beat": "Sathiana",
            "species": "Tiger",
            "date_from": (now - timedelta(days=30)).isoformat(),
            "date_to": now.isoformat(),
        },
    )
    assert dudhwa_filtered.status_code == 200
    dudhwa_items = dudhwa_filtered.json()["items"]
    assert len(dudhwa_items) == 1
    top_zone = dudhwa_items[0]
    assert top_zone["district"] == "Lakhimpur Kheri"
    assert top_zone["forest_range"] == "Dudhwa Range"
    assert top_zone["beat"] == "Sathiana Beat"
    assert top_zone["incident_count"] == 14
    assert top_zone["sighting_count"] == 2
    assert top_zone["risk_category"] in {"HIGH", "CRITICAL"}

    # Invalid risk category -> 422
    assert (
        operator_client.get("/api/v1/hotspots/zones?risk_category=EXTREME").status_code == 422
    )

    # 5. GeoJSON FeatureCollection output + additive /api/v1/gis/features?layer=hotspots
    gj_res = operator_client.get("/api/v1/hotspots/zones/geojson?district=Lakhimpur")
    assert gj_res.status_code == 200
    gj = gj_res.json()
    assert gj["type"] == "FeatureCollection"
    assert gj["crs"] == "EPSG:4326"
    assert gj["count"] == 1
    feat = gj["features"][0]
    assert feat["geometry"]["type"] == "Polygon"
    ring = feat["geometry"]["coordinates"][0]
    assert len(ring) == 7  # closed hex ring
    assert ring[0] == ring[-1]
    assert feat["properties"]["hotspot_code"] == top_zone["hotspot_code"]
    assert feat["properties"]["risk_category"] == top_zone["risk_category"]
    assert feat["properties"]["risk_score"] == top_zone["predicted_risk_score"]
    assert feat["properties"]["historical_hotspot_score"] == top_zone["historical_hotspot_score"]
    assert "main_contributing_factors" in feat["properties"]
    assert "analysis_period" in feat["properties"]

    gis_res = operator_client.get("/api/v1/gis/features?layer=hotspots&district=Lakhimpur")
    assert gis_res.status_code == 200
    gis_body = gis_res.json()
    assert gis_body["count"] == 1
    assert gis_body["features"][0]["properties"]["layer"] == "hotspots"

    # 6. Zone detail & risk-score explanation endpoints
    zone_id = top_zone["id"]
    detail_res = operator_client.get(f"/api/v1/hotspots/zones/{zone_id}")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["id"] == zone_id
    assert len(detail["contributing_factors"]) == 7

    exp_res = operator_client.get(f"/api/v1/hotspots/zones/{zone_id}/explanation")
    assert exp_res.status_code == 200
    exp = exp_res.json()
    assert exp["hotspot_id"] == zone_id
    assert exp["historical_hotspot_score"] == top_zone["historical_hotspot_score"]
    assert exp["predicted_risk_score"] == top_zone["predicted_risk_score"]
    assert len(exp["contributing_factors"]) == 7
    assert len(exp["missing_inputs"]) >= 4
    assert "initial engineering assumptions" in exp["weights_assumption_notice"].lower()

    # 7. Standalone leak-free temporal validation endpoint
    val_res = operator_client.post(
        "/api/v1/hotspots/validate",
        json={
            "cutoff_time": (now - timedelta(days=15)).isoformat(),
            "train_window_days": 120,
            "eval_window_days": 20,
            "grid_type": "hex",
            "cell_size_km": 3.0,
            "alert_threshold_score": 50.0,
        },
    )
    assert val_res.status_code == 200
    val_body = val_res.json()
    assert val_body["evaluated"] is True
    assert val_body["leakage_free_verified"] is True
    assert val_body["eval_incidents_count"] >= 3
    assert val_body["metrics"]["spatial_hit_rate"] is not None


def test_async_background_worker_and_failed_run_retry(
    db_session: Session,
    test_engine,
) -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    _seed_verified_and_unverified_records(db_session, now)

    TestingSessionLocal = sessionmaker(
        bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False
    )

    class _ImmediateHotspotWorker:
        def __init__(self) -> None:
            self.submitted_ids: list[uuid.UUID] = []

        def submit_run(self, run_id: uuid.UUID, *, run_temporal_validation: bool = True):
            self.submitted_ids.append(run_id)
            process_hotspot_run_in_background(
                run_id,
                session_factory=TestingSessionLocal,
                run_temporal_validation=run_temporal_validation,
            )

    fake_worker = _ImmediateHotspotWorker()
    settings = make_test_settings()
    app = create_application(settings)

    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[_get_worker_dep] = lambda: fake_worker

    with TestClient(app) as tc:
        tc.headers.update(auth_headers(settings, role="reviewer"))

        # Async execution returns 202 Accepted and completes via worker
        async_res = tc.post(
            "/api/v1/hotspots/runs",
            json={
                "grid_type": "square",
                "cell_size_km": 4.0,
                "reference_time": now.isoformat(),
                "async_execution": True,
            },
        )
        assert async_res.status_code == 202
        run_id = async_res.json()["id"]
        assert len(fake_worker.submitted_ids) == 1

        # Fresh session sees completed run and persisted square hotspot zones
        db_session.expire_all()
        status_res = tc.get(f"/api/v1/hotspots/runs/{run_id}")
        assert status_res.status_code == 200
        assert status_res.json()["status"] == "completed"
        assert status_res.json()["hotspot_count"] == 2

        # Retrying a completed run returns 409 Conflict
        assert tc.post(f"/api/v1/hotspots/runs/{run_id}/retry").status_code == 409

        # Mark run as failed, then verify retry cleanly recovers without duplicate runs
        run_row = db_session.get(HotspotAnalysisRun, uuid.UUID(run_id))
        assert run_row is not None
        run_row.status = "failed"
        run_row.error_message = "Simulated transient error"
        db_session.commit()

        retry_res = tc.post(f"/api/v1/hotspots/runs/{run_id}/retry")
        assert retry_res.status_code == 200
        assert retry_res.json()["status"] == "completed"
        assert retry_res.json()["error_message"] is None
        assert retry_res.json()["hotspot_count"] == 2

        # Verify no duplicate hotspot_zones were left behind after retry
        zones_count = (
            db_session.query(HotspotZone)
            .filter(HotspotZone.run_id == uuid.UUID(run_id))
            .count()
        )
        assert zones_count == 2

    app.dependency_overrides.clear()


def test_alembic_migration_0014_upgrade_and_downgrade(tmp_path: Path) -> None:
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0014_hotspot_prediction_engine.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0014", migration_path)
    assert spec is not None and spec.loader is not None
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)

    assert mig.revision == "0014_hotspot_prediction_engine"
    assert len(mig.revision) <= 32
    assert mig.down_revision == "0013_data_readiness_ingest"

    db_file = tmp_path / "migration_0014_test.db"
    engine = create_engine(f"sqlite:///{db_file}", future=True)

    with engine.begin() as conn:
        # Simulate pre-existing production tables (users + existing operational data)
        conn.execute(text("CREATE TABLE users (id VARCHAR(36) PRIMARY KEY, email VARCHAR(255))"))
        conn.execute(text("CREATE TABLE existing_ops (id INTEGER PRIMARY KEY, label VARCHAR(64))"))
        conn.execute(text("INSERT INTO existing_ops (id, label) VALUES (1, 'preserved')"))

        mc = MigrationContext.configure(conn)
        with Operations.context(mc):
            mig.upgrade()
            # Re-running upgrade must be safely idempotent
            mig.upgrade()

    insp = inspect(engine)
    tables = set(insp.get_table_names())
    assert "hotspot_analysis_runs" in tables
    assert "hotspot_zones" in tables
    assert "existing_ops" in tables

    zone_indexes = {idx["name"] for idx in insp.get_indexes("hotspot_zones")}
    assert "ix_hotspot_zones_run_cell" in zone_indexes
    assert "ix_hotspot_zones_run_score" in zone_indexes
    assert "ix_hotspot_zones_run_admin" in zone_indexes

    with engine.begin() as conn:
        mc = MigrationContext.configure(conn)
        with Operations.context(mc):
            mig.downgrade()
        # Existing operational data must remain completely untouched
        preserved = conn.execute(text("SELECT label FROM existing_ops WHERE id = 1")).scalar_one()
        assert preserved == "preserved"

    insp_after = inspect(engine)
    tables_after = set(insp_after.get_table_names())
    assert "hotspot_analysis_runs" not in tables_after
    assert "hotspot_zones" not in tables_after
    assert "existing_ops" in tables_after
    engine.dispose()
