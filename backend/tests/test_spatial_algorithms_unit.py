"""Pure-Python unit tests for WICPS spatial, movement trajectory, HMM/Viterbi, DBSCAN, KDE, and conflict scoring.

Runnable directly with Python stdlib `unittest` (zero database or third-party dependencies):
    python3 -m unittest backend/tests/test_spatial_algorithms_unit.py
"""

import ast
from datetime import datetime, timedelta, timezone
import itertools
import math
import pathlib
import sys
import unittest

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.spatial_algorithms import (  # noqa: E402
    INCIDENT_DEDUP_RADIUS_KM,
    INCIDENT_DEDUP_WINDOW_SECONDS,
    INFERRED_ROUTE_LABEL,
    ObservationPoint,
    build_inferred_trajectory,
    classify_risk_category,
    cluster_spatial_points_dbscan,
    compute_gaussian_kde_intensity,
    compute_temporal_activity_modifier,
    deduplicate_conflict_signals,
    deduplicate_observations,
    estimate_movement_states_hmm,
    exponential_time_decay,
    is_valid_coordinate,
    normalize_and_filter_signal_timestamp,
    normalize_dbscan_parameters,
    resolve_forecast_time_bounds,
    score_conflict_risk_zone,
    validate_horizon_hours,
)


class SpatialAndMovementAlgorithmsTest(unittest.TestCase):
    def test_coordinate_validation_rejects_invalid_and_null_island(self) -> None:
        self.assertTrue(is_valid_coordinate(28.485, 80.582))
        self.assertFalse(is_valid_coordinate(None, 80.58))
        self.assertFalse(is_valid_coordinate(28.48, None))
        self.assertFalse(is_valid_coordinate(0.0, 0.0))
        self.assertFalse(is_valid_coordinate(95.0, 80.5))
        self.assertFalse(is_valid_coordinate(28.5, 190.0))
        self.assertFalse(is_valid_coordinate(math.nan, 80.5))
        self.assertFalse(is_valid_coordinate(math.inf, 80.5))

    def test_confirmed_chronological_ordering_and_displacement_calculation(self) -> None:
        t0 = datetime(2026, 4, 18, 6, 0, tzinfo=timezone.utc)
        obs = [
            ObservationPoint(
                observation_id="obs-2",
                observed_at=t0 + timedelta(hours=4),
                latitude=28.510,
                longitude=80.600,
                source_type="cctv",
                confidence_category="confirmed",
            ),
            ObservationPoint(
                observation_id="obs-1",
                observed_at=t0,
                latitude=28.480,
                longitude=80.580,
                source_type="image",
                confidence_category="confirmed",
            ),
            ObservationPoint(
                observation_id="obs-3",
                observed_at=t0 + timedelta(hours=10),
                latitude=28.540,
                longitude=80.620,
                source_type="video",
                confidence_category="confirmed",
            ),
        ]
        traj = build_inferred_trajectory(obs)
        self.assertFalse(traj["insufficient_observations"])
        self.assertEqual(traj["route_label"], INFERRED_ROUTE_LABEL)
        self.assertEqual([o.observation_id for o in traj["ordered_observations"]], ["obs-1", "obs-2", "obs-3"])
        self.assertEqual(len(traj["segments"]), 2)
        self.assertGreater(traj["total_inferred_displacement_km"], 6.0)
        self.assertIsNotNone(traj["segments"][0].apparent_displacement_kmh)

    def test_provisional_and_rejected_observations_excluded_from_confirmed_trajectory(self) -> None:
        t0 = datetime(2026, 4, 18, 6, 0, tzinfo=timezone.utc)
        obs = [
            ObservationPoint("c1", t0, 28.48, 80.58, "image", "confirmed"),
            ObservationPoint("p1", t0 + timedelta(hours=2), 28.52, 80.61, "video", "provisional"),
            ObservationPoint("r1", t0 + timedelta(hours=3), 28.55, 80.63, "cctv", "rejected"),
        ]
        traj = build_inferred_trajectory(obs)
        self.assertTrue(traj["insufficient_observations"])
        self.assertEqual(traj["valid_confirmed_count"], 1)
        self.assertEqual(len(traj["segments"]), 0)

    def test_deduplication_and_invalid_coordinate_exclusion(self) -> None:
        t0 = datetime(2026, 4, 18, 6, 0, tzinfo=timezone.utc)
        obs = [
            ObservationPoint("o1", t0, 28.48, 80.58, "cctv", "confirmed", source_dedup_key="cam1-t1"),
            ObservationPoint("o2", t0, 28.48, 80.58, "cctv", "confirmed", source_dedup_key="cam1-t1"),
            ObservationPoint("o3", t0 + timedelta(hours=2), 0.0, 0.0, "image", "confirmed"),
            ObservationPoint("o4", t0 + timedelta(hours=3), 28.50, 80.59, "field", "confirmed"),
        ]
        unique, dup_count = deduplicate_observations(obs)
        self.assertEqual(dup_count, 1)
        self.assertEqual(len(unique), 3)

        traj = build_inferred_trajectory(obs)
        self.assertEqual(traj["deduplicated_count"], 1)
        self.assertEqual(traj["invalid_coordinate_count"], 1)
        self.assertEqual(traj["valid_confirmed_count"], 2)
        self.assertEqual(len(traj["segments"]), 1)

    def test_flags_implausible_jump_and_omits_apparent_speed(self) -> None:
        t0 = datetime(2026, 4, 18, 6, 0, tzinfo=timezone.utc)
        obs = [
            ObservationPoint("o1", t0, 28.48, 80.58, "image", "confirmed"),
            ObservationPoint("o2", t0 + timedelta(minutes=15), 29.40, 81.20, "cctv", "confirmed"),
        ]
        traj = build_inferred_trajectory(obs)
        self.assertEqual(len(traj["segments"]), 1)
        seg = traj["segments"][0]
        self.assertIsNone(seg.apparent_displacement_kmh)
        self.assertIn("large_spatial_jump", seg.flags)
        self.assertIn("implausible_displacement_rate", seg.flags)
        self.assertEqual(len(traj["flagged_anomalies"]), 1)

    def test_hmm_viterbi_requires_minimum_transitions_and_stays_advisory(self) -> None:
        t0 = datetime(2026, 4, 15, 6, 0, tzinfo=timezone.utc)
        sparse = [
            ObservationPoint(f"s{i}", t0 + timedelta(hours=i * 4), 28.48 + i * 0.01, 80.58, "cctv", "confirmed")
            for i in range(3)
        ]
        sparse_hmm = estimate_movement_states_hmm(build_inferred_trajectory(sparse)["segments"])
        self.assertFalse(sparse_hmm["evaluated"])
        self.assertTrue(sparse_hmm["advisory_only"])
        self.assertFalse(sparse_hmm["affects_identity_verification"])

        dense = [
            ObservationPoint(f"d{i}", t0 + timedelta(hours=i * 6), 28.48 + i * 0.03, 80.58 + i * 0.01, "cctv", "confirmed")
            for i in range(7)
        ]
        dense_hmm = estimate_movement_states_hmm(build_inferred_trajectory(dense)["segments"])
        self.assertTrue(dense_hmm["evaluated"])
        self.assertTrue(dense_hmm["advisory_only"])
        self.assertFalse(dense_hmm["affects_identity_verification"])
        self.assertEqual(len(dense_hmm["states"]), 6)
        self.assertIn(dense_hmm["dominant_state"], {"resident_foraging", "corridor_transit", "wide_ranging"})

    def test_dbscan_and_gaussian_kde_behavior(self) -> None:
        pts = [(28.480, 80.580), (28.485, 80.582), (28.488, 80.584), (29.200, 81.500)]
        labels = cluster_spatial_points_dbscan(pts, eps_km=3.0, min_samples=2)
        self.assertEqual(labels[0], labels[1])
        self.assertEqual(labels[1], labels[2])
        self.assertEqual(labels[3], -1)

        self.assertIsNone(compute_gaussian_kde_intensity(28.48, 80.58, [(28.48, 80.58, 1.0)], min_points=3))
        kde = compute_gaussian_kde_intensity(
            28.48, 80.58, [(28.48, 80.58, 1.0), (28.485, 80.582, 0.8), (28.49, 80.585, 0.6)]
        )
        self.assertIsNotNone(kde)
        self.assertGreater(kde, 1.5)


class ExplainableConflictPredictionAlgorithmsTest(unittest.TestCase):
    def test_horizon_calculations_differ_honestly_across_24_48_72h(self) -> None:
        temporal = {"normalized_score": 0.4, "peak_window": "night_21_04", "explanation": "Night activity"}
        scores = {}
        for h in (24, 48, 72):
            res = score_conflict_risk_zone(
                horizon_hours=h,
                incident_decay_sum=2.2,
                incident_count=3,
                severe_incident_count=2,
                confirmed_sighting_decay_sum=1.8,
                confirmed_sighting_count=3,
                provisional_sighting_decay_sum=0.5,
                provisional_sighting_count=1,
                nearest_village_distance_km=1.4,
                nearest_village_name="Dudhwa Buffer Village",
                dominant_species="Asian Elephant",
                temporal_activity=temporal,
                kde_intensity=1.9,
            )
            self.assertTrue(res["is_heuristic_score"])
            self.assertIsNone(res["calibrated_probability"])
            self.assertGreaterEqual(res["risk_score"], 0.0)
            self.assertLessEqual(res["risk_score"], 100.0)
            self.assertGreater(len(res["contributing_factors"]), 0)
            scores[h] = res["risk_score"]
        self.assertNotEqual(scores[24], scores[72])

    def test_provisional_only_weighted_lower_and_capped(self) -> None:
        temporal = {"normalized_score": 0.0, "peak_window": None, "explanation": "Insufficient data"}
        prov_only = score_conflict_risk_zone(
            horizon_hours=24,
            incident_decay_sum=0.0,
            incident_count=0,
            severe_incident_count=0,
            confirmed_sighting_decay_sum=0.0,
            confirmed_sighting_count=0,
            provisional_sighting_decay_sum=5.0,
            provisional_sighting_count=5,
            nearest_village_distance_km=0.5,
            nearest_village_name="Village A",
            dominant_species="Bengal Tiger",
            temporal_activity=temporal,
        )
        confirmed = score_conflict_risk_zone(
            horizon_hours=24,
            incident_decay_sum=2.0,
            incident_count=2,
            severe_incident_count=1,
            confirmed_sighting_decay_sum=3.0,
            confirmed_sighting_count=3,
            provisional_sighting_decay_sum=0.0,
            provisional_sighting_count=0,
            nearest_village_distance_km=0.5,
            nearest_village_name="Village A",
            dominant_species="Bengal Tiger",
            temporal_activity=temporal,
        )
        self.assertLess(prov_only["risk_score"], confirmed["risk_score"])
        self.assertLessEqual(prov_only["risk_score"], 42.0)
        self.assertIn(prov_only["risk_category"], {"Low", "Medium"})

    def test_empty_data_returns_zero_low_risk_and_no_fabricated_factors(self) -> None:
        res = score_conflict_risk_zone(
            horizon_hours=24,
            incident_decay_sum=0.0,
            incident_count=0,
            severe_incident_count=0,
            confirmed_sighting_decay_sum=0.0,
            confirmed_sighting_count=0,
            provisional_sighting_decay_sum=0.0,
            provisional_sighting_count=0,
            nearest_village_distance_km=None,
            nearest_village_name=None,
            dominant_species=None,
            temporal_activity={"normalized_score": 0.0},
        )
        self.assertEqual(res["risk_score"], 0.0)
        self.assertEqual(res["risk_category"], "Low")
        self.assertEqual(res["contributing_factors"], [])

    def test_duplicate_signals_do_not_inflate_risk(self) -> None:
        ts = datetime(2026, 4, 20, 4, 15, tzinfo=timezone.utc)
        signals = [
            {"signal_type": "confirmed_sighting", "species": "Bengal Tiger", "latitude": 28.4812, "longitude": 80.5811, "timestamp": ts},
            {"signal_type": "confirmed_sighting", "species": "Bengal Tiger", "latitude": 28.4813, "longitude": 80.5812, "timestamp": ts + timedelta(minutes=5)},
            {"signal_type": "confirmed_sighting", "species": "Bengal Tiger", "latitude": 28.4812, "longitude": 80.5811, "timestamp": ts + timedelta(minutes=8)},
        ]
        kept, dropped = deduplicate_conflict_signals(signals)
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, 2)

    def test_temporal_activity_omits_seasonal_when_span_short(self) -> None:
        now = datetime(2026, 4, 20, 22, 0, tzinfo=timezone.utc)
        dts = [now - timedelta(days=i) for i in range(8)]
        mod = compute_temporal_activity_modifier(dts, now, horizon_hours=24, min_records=6)
        self.assertTrue(mod["diurnal_evaluated"])
        self.assertFalse(mod["seasonal_evaluated"])
        self.assertGreater(exponential_time_decay(12, 36), exponential_time_decay(72, 36))
        self.assertEqual(classify_risk_category(12), "Low")
        self.assertEqual(classify_risk_category(35), "Medium")
        self.assertEqual(classify_risk_category(65), "High")
        self.assertEqual(classify_risk_category(85), "Critical")

    def test_validate_horizon_hours_accepts_24_48_72_and_rejects_invalid(self) -> None:
        for valid in (24, 48, 72):
            result = validate_horizon_hours(valid)
            self.assertEqual(result, valid)
            self.assertIs(type(result), int)

        for invalid in (0, -24, 12, 36, 96, 120, True, False):
            with self.assertRaises(ValueError):
                validate_horizon_hours(invalid)

    def test_normalize_dbscan_parameters_converts_km_to_meters_and_validates(self) -> None:
        eps_m, min_pts = normalize_dbscan_parameters(eps_km=3.5, min_samples=2)
        self.assertEqual(eps_m, 3500.0)
        self.assertIs(type(eps_m), float)
        self.assertEqual(min_pts, 2)
        self.assertIs(type(min_pts), int)

        eps_m_default, min_pts_default = normalize_dbscan_parameters()
        self.assertEqual(eps_m_default, 3000.0)
        self.assertEqual(min_pts_default, 2)

        for bad_eps in (0, -1.5, math.nan, math.inf, True, False):
            with self.assertRaises(ValueError):
                normalize_dbscan_parameters(eps_km=bad_eps, min_samples=2)

        for bad_min in (0, -2, True, False, 1.5):
            with self.assertRaises(ValueError):
                normalize_dbscan_parameters(eps_km=3.0, min_samples=bad_min)  # type: ignore[arg-type]

    def test_spatial_analysis_st_clusterdbscan_uses_three_positional_args_and_over(self) -> None:
        service_path = BACKEND_DIR / "app" / "services" / "spatial_analysis_service.py"
        tree = ast.parse(service_path.read_text(encoding="utf-8"), filename=str(service_path))

        dbscan_calls: list[ast.Call] = []
        over_parents: list[ast.Call] = []

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "ST_ClusterDBSCAN"
            ):
                dbscan_calls.append(node)
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "over"
                and isinstance(node.func.value, ast.Call)
                and isinstance(node.func.value.func, ast.Attribute)
                and node.func.value.func.attr == "ST_ClusterDBSCAN"
            ):
                over_parents.append(node)

        self.assertEqual(len(dbscan_calls), 1, "Expected exactly one ST_ClusterDBSCAN call")
        self.assertEqual(len(over_parents), 1, "ST_ClusterDBSCAN must be invoked as a window function via .over()")

        call = dbscan_calls[0]
        # SQLAlchemy ignores unknown kwargs on func.*; all 3 PostGIS args must be positional
        self.assertEqual(len(call.args), 3, "ST_ClusterDBSCAN must pass (geom, eps, minpoints) positionally")
        self.assertEqual(len(call.keywords), 0, "ST_ClusterDBSCAN must not pass eps/minpoints as kwargs")

        # First argument must remain a geometry expression, never cast(..., Integer)
        first_arg_src = ast.unparse(call.args[0])
        self.assertNotIn("Integer", first_arg_src)
        self.assertNotIn("cast(", first_arg_src)
        # Second argument casts eps to Double, third casts minpoints to Integer
        self.assertIn("Double", ast.unparse(call.args[1]))
        self.assertIn("Integer", ast.unparse(call.args[2]))


class ConflictPredictionAuditFindingsRegressionTest(unittest.TestCase):
    """Regression coverage for Phase 1 Audit Findings #1-#4."""

    def test_finding1_resolve_forecast_time_bounds_enforces_reference_upper_bound(self) -> None:
        ref = datetime(2026, 3, 15, 12, 0, tzinfo=timezone.utc)

        # Missing date_to defaults strictly to reference_time
        now_utc, upper_utc = resolve_forecast_time_bounds(reference_time=ref, date_to=None)
        self.assertEqual(now_utc, ref)
        self.assertEqual(upper_utc, ref)

        # date_to after reference_time is clamped to reference_time (no future leakage)
        future_date_to = ref + timedelta(days=10)
        now_utc2, upper_utc2 = resolve_forecast_time_bounds(reference_time=ref, date_to=future_date_to)
        self.assertEqual(now_utc2, ref)
        self.assertEqual(upper_utc2, ref)

        # date_to earlier than reference_time is preserved as the tighter upper bound
        earlier_date_to = ref - timedelta(days=3)
        now_utc3, upper_utc3 = resolve_forecast_time_bounds(reference_time=ref, date_to=earlier_date_to)
        self.assertEqual(now_utc3, ref)
        self.assertEqual(upper_utc3, earlier_date_to)

        # Timezone-aware IST (+05:30) inputs convert accurately to UTC before comparison
        ist = timezone(timedelta(hours=5, minutes=30))
        ref_ist = datetime(2026, 3, 15, 17, 30, tzinfo=ist)  # == 12:00 UTC
        date_to_ist_future = datetime(2026, 3, 15, 18, 0, tzinfo=ist)  # == 12:30 UTC (> ref)
        now_utc4, upper_utc4 = resolve_forecast_time_bounds(
            reference_time=ref_ist, date_to=date_to_ist_future
        )
        self.assertEqual(now_utc4, ref)
        self.assertEqual(upper_utc4, ref)

    def test_finding1_and_2_timestamp_normalization_handles_missing_future_naive_and_tz_aware(self) -> None:
        upper = datetime(2026, 3, 15, 10, 0, tzinfo=timezone.utc)
        ist = timezone(timedelta(hours=5, minutes=30))

        # Missing timestamp is explicitly rejected, never fabricated as now
        ts_missing, err_missing = normalize_and_filter_signal_timestamp(None, upper_bound=upper)
        self.assertIsNone(ts_missing)
        self.assertEqual(err_missing, "missing_timestamp")

        # Naive timestamp is treated as UTC
        naive_past = datetime(2026, 3, 15, 9, 0)
        ts_naive, err_naive = normalize_and_filter_signal_timestamp(naive_past, upper_bound=upper)
        self.assertIsNone(err_naive)
        self.assertEqual(ts_naive, datetime(2026, 3, 15, 9, 0, tzinfo=timezone.utc))

        # Exact boundary timestamp == upper_bound is accepted
        ts_exact, err_exact = normalize_and_filter_signal_timestamp(upper, upper_bound=upper)
        self.assertIsNone(err_exact)
        self.assertEqual(ts_exact, upper)

        # IST timestamp whose local clock (15:00) > 10:00 but UTC instant (09:30Z) <= 10:00Z is accepted
        ist_past = datetime(2026, 3, 15, 15, 0, tzinfo=ist)
        ts_ist_past, err_ist_past = normalize_and_filter_signal_timestamp(ist_past, upper_bound=upper)
        self.assertIsNone(err_ist_past)
        self.assertEqual(ts_ist_past, datetime(2026, 3, 15, 9, 30, tzinfo=timezone.utc))

        # IST timestamp whose UTC instant (10:30Z) > 10:00Z is rejected as future_timestamp
        ist_future = datetime(2026, 3, 15, 16, 0, tzinfo=ist)
        ts_ist_future, err_ist_future = normalize_and_filter_signal_timestamp(ist_future, upper_bound=upper)
        self.assertIsNone(ts_ist_future)
        self.assertEqual(err_ist_future, "future_timestamp")

    def test_finding3_incident_dedup_merges_true_duplicates_and_preserves_traceability(self) -> None:
        base_ts = datetime(2026, 4, 20, 4, 0, tzinfo=timezone.utc)
        inc_primary = {
            "id": "inc-id-1",
            "code": "INC-2026-0001",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.48100,
            "longitude": 80.58100,
            "timestamp": base_ts,
            "content_fingerprint": "fp-abc-123",
            "dedup_key": None,
        }
        # Same content_fingerprint despite a distinct incident_code (e.g. re-import)
        inc_dup_fp = {
            "id": "inc-id-2",
            "code": "INC-2026-0002",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.48100,
            "longitude": 80.58100,
            "timestamp": base_ts,
            "content_fingerprint": "fp-abc-123",
            "dedup_key": None,
        }
        # Manual entry without fingerprint, ~35m away and 5 min later, same species & incident_type
        inc_dup_spatiotemporal = {
            "id": "inc-id-3",
            "code": "INC-2026-0003",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.48125,
            "longitude": 80.58120,
            "timestamp": base_ts + timedelta(minutes=5),
            "content_fingerprint": None,
            "dedup_key": None,
        }

        kept, dropped = deduplicate_conflict_signals([inc_primary, inc_dup_fp, inc_dup_spatiotemporal])
        self.assertEqual(len(kept), 1)
        self.assertEqual(dropped, 2)
        self.assertEqual(kept[0]["id"], "inc-id-1")
        self.assertEqual(kept[0]["merged_duplicate_ids"], ["inc-id-2", "inc-id-3"])
        self.assertEqual(kept[0]["merged_duplicate_codes"], ["INC-2026-0002", "INC-2026-0003"])
        # Caller input dicts must not be mutated
        self.assertNotIn("merged_duplicate_ids", inc_primary)

    def test_finding3_incident_dedup_preserves_distinct_nearby_incidents(self) -> None:
        base_ts = datetime(2026, 4, 20, 4, 0, tzinfo=timezone.utc)
        self.assertEqual(INCIDENT_DEDUP_RADIUS_KM, 0.15)
        self.assertEqual(INCIDENT_DEDUP_WINDOW_SECONDS, 900.0)

        signals = [
            {
                "id": "inc-base",
                "code": "INC-BASE",
                "signal_type": "incident",
                "incident_type": "Crop Depredation",
                "species": "Asian Elephant",
                "latitude": 28.4810,
                "longitude": 80.5810,
                "timestamp": base_ts,
                "content_fingerprint": None,
                "dedup_key": None,
            },
            # Different incident_type at identical coords & time -> MUST stay separate
            {
                "id": "inc-diff-type",
                "code": "INC-DIFF-TYPE",
                "signal_type": "incident",
                "incident_type": "Human Injury / Attack",
                "species": "Asian Elephant",
                "latitude": 28.4810,
                "longitude": 80.5810,
                "timestamp": base_ts,
                "content_fingerprint": None,
                "dedup_key": None,
            },
            # Different species at identical coords & time -> MUST stay separate
            {
                "id": "inc-diff-species",
                "code": "INC-DIFF-SP",
                "signal_type": "incident",
                "incident_type": "Crop Depredation",
                "species": "Bengal Tiger",
                "latitude": 28.4810,
                "longitude": 80.5810,
                "timestamp": base_ts,
                "content_fingerprint": None,
                "dedup_key": None,
            },
            # >150 m away (~550 m) at identical time -> MUST stay separate
            {
                "id": "inc-farther",
                "code": "INC-FAR",
                "signal_type": "incident",
                "incident_type": "Crop Depredation",
                "species": "Asian Elephant",
                "latitude": 28.4860,
                "longitude": 80.5810,
                "timestamp": base_ts,
                "content_fingerprint": None,
                "dedup_key": None,
            },
            # >15 min later (2 hours) at identical coords -> MUST stay separate
            {
                "id": "inc-later",
                "code": "INC-LATER",
                "signal_type": "incident",
                "incident_type": "Crop Depredation",
                "species": "Asian Elephant",
                "latitude": 28.4810,
                "longitude": 80.5810,
                "timestamp": base_ts + timedelta(hours=2),
                "content_fingerprint": None,
                "dedup_key": None,
            },
        ]
        kept, dropped = deduplicate_conflict_signals(signals)
        self.assertEqual(dropped, 0)
        self.assertEqual(len(kept), 5)

        # Sightings with missing timestamps must not collide into epoch bucket 0
        s_missing = [
            {"id": "s1", "signal_type": "confirmed_sighting", "species": "Bengal Tiger", "latitude": 28.48, "longitude": 80.58, "timestamp": None},
            {"id": "s2", "signal_type": "confirmed_sighting", "species": "Bengal Tiger", "latitude": 28.48, "longitude": 80.58, "timestamp": None},
        ]
        kept_s, dropped_s = deduplicate_conflict_signals(s_missing)
        self.assertEqual(dropped_s, 0)
        self.assertEqual(len(kept_s), 2)

    def test_findings_1_to_4_conflict_prediction_service_invariants(self) -> None:
        service_path = BACKEND_DIR / "app" / "services" / "conflict_prediction_service.py"
        src = service_path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(service_path))

        funcs = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
        }
        self.assertIn("_load_conflict_inputs", funcs)
        self.assertIn("_evaluate_candidate_zone", funcs)
        self.assertIn("_build_candidate_zones", funcs)

        load_src = ast.unparse(funcs["_load_conflict_inputs"])
        eval_src = ast.unparse(funcs["_evaluate_candidate_zone"])
        build_src = ast.unparse(funcs["_build_candidate_zones"])

        # Finding #1: strict SQL upper bounds on all 3 tables & no future age clamping
        self.assertIn("resolve_forecast_time_bounds", load_src)
        self.assertIn("Incident.date_time <= effective_upper", load_src)
        self.assertIn("Sighting.timestamp <= effective_upper", load_src)
        self.assertIn("AnimalEmbedding.observed_at <= effective_upper", load_src)
        self.assertIn("normalize_and_filter_signal_timestamp", eval_src)
        self.assertNotIn("max(0.0, (ref_utc", eval_src)

        # Finding #2: no silent timestamp fabrication with `now` or `created_at`
        self.assertNotIn("ensure_utc(inc.date_time) or now", load_src)
        self.assertNotIn("ensure_utc(s.timestamp) or now", load_src)
        self.assertNotIn("emb.observed_at or emb.created_at", load_src)
        self.assertIn("Incident.date_time.is_not(None)", load_src)
        self.assertIn("Sighting.timestamp.is_not(None)", load_src)
        self.assertIn("AnimalEmbedding.observed_at.is_not(None)", load_src)

        # Finding #3: incident dedup must not use unique incident_code as dedup_key
        self.assertNotIn("f'inc:{inc.incident_code}'", load_src)
        self.assertNotIn('f"inc:{inc.incident_code}"', load_src)
        self.assertIn("content_fingerprint", load_src)
        self.assertIn("incident_type", load_src)

        # Finding #4: untruncated covered_signal_ids returned by _evaluate_candidate_zone and consumed by _build_candidate_zones
        self.assertIn("covered_signal_ids", eval_src)
        self.assertIn("covered_signal_ids.update(zone_covered_ids)", build_src)
        self.assertNotIn("z_ev['incidents']", build_src)
        self.assertNotIn('z_ev["incidents"]', build_src)

    def test_finding3_incident_dedup_is_independent_of_input_ordering(self) -> None:
        base_ts = datetime(2026, 4, 5, 6, 0, tzinfo=timezone.utc)
        shared_fp = "fp-shared-order"
        inc_1 = {
            "id": "id-1",
            "code": "INC-D1",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.8100,
            "longitude": 80.9100,
            "timestamp": base_ts,
            "content_fingerprint": shared_fp,
            "dedup_key": None,
        }
        inc_2_fp = {
            "id": "id-2",
            "code": "INC-D2",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.8100,
            "longitude": 80.9100,
            "timestamp": base_ts,
            "content_fingerprint": shared_fp,
            "dedup_key": None,
        }
        # Newer un-fingerprinted manual duplicate (arrives FIRST under SQL ORDER BY date_time DESC)
        inc_3_st = {
            "id": "id-3",
            "code": "INC-D3",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.81025,
            "longitude": 80.91020,
            "timestamp": base_ts + timedelta(minutes=5),
            "content_fingerprint": None,
            "dedup_key": None,
        }
        inc_4_type = {
            "id": "id-4",
            "code": "INC-D4",
            "signal_type": "incident",
            "incident_type": "Human Injury / Attack",
            "species": "Asian Elephant",
            "latitude": 28.8100,
            "longitude": 80.9100,
            "timestamp": base_ts,
            "content_fingerprint": None,
            "dedup_key": None,
        }
        inc_5_dist = {
            "id": "id-5",
            "code": "INC-D5",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.8155,
            "longitude": 80.9100,
            "timestamp": base_ts,
            "content_fingerprint": None,
            "dedup_key": None,
        }
        inc_6_time = {
            "id": "id-6",
            "code": "INC-D6",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.8100,
            "longitude": 80.9100,
            "timestamp": base_ts - timedelta(hours=2),
            "content_fingerprint": None,
            "dedup_key": None,
        }

        # Every permutation of the duplicate triple must pick inc_1 as primary with [INC-D2, INC-D3]
        for perm in itertools.permutations([inc_1, inc_2_fp, inc_3_st]):
            kept, dropped = deduplicate_conflict_signals(list(perm))
            self.assertEqual(dropped, 2)
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0]["code"], "INC-D1")
            self.assertEqual(kept[0]["merged_duplicate_ids"], ["id-2", "id-3"])
            self.assertEqual(kept[0]["merged_duplicate_codes"], ["INC-D2", "INC-D3"])

        # Full 6-record scenario in SQL DESC order vs ASC order vs reversed order must be identical
        orderings = [
            [inc_3_st, inc_1, inc_2_fp, inc_4_type, inc_5_dist, inc_6_time],  # SQL date_time DESC
            [inc_6_time, inc_1, inc_2_fp, inc_4_type, inc_5_dist, inc_3_st],  # SQL date_time ASC
            [inc_5_dist, inc_3_st, inc_6_time, inc_2_fp, inc_4_type, inc_1],  # scrambled
        ]
        baseline_kept, baseline_dropped = deduplicate_conflict_signals(orderings[0])
        self.assertEqual(baseline_dropped, 2)
        self.assertEqual(len(baseline_kept), 4)
        for ordering in orderings[1:]:
            kept, dropped = deduplicate_conflict_signals(ordering)
            self.assertEqual(dropped, baseline_dropped)
            self.assertEqual(kept, baseline_kept)
        merged = [item for item in baseline_kept if item.get("merged_duplicate_codes")]
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["code"], "INC-D1")
        self.assertEqual(merged[0]["merged_duplicate_codes"], ["INC-D2", "INC-D3"])

    def test_finding3_incident_dedup_transitive_grouping_across_all_permutations(self) -> None:
        base_ts = datetime(2026, 4, 6, 8, 0, tzinfo=timezone.utc)

        # Case A: Fingerprint + spatio-temporal bridge (C is ~55m from B, ~166m from A; A & B share fp)
        inc_a = {
            "id": "t-a",
            "code": "INC-TA",
            "signal_type": "incident",
            "incident_type": "Livestock Predation",
            "species": "Bengal Tiger",
            "latitude": 28.5000,
            "longitude": 80.5000,
            "timestamp": base_ts,
            "content_fingerprint": "fp-bridge",
            "dedup_key": None,
        }
        inc_b = {
            "id": "t-b",
            "code": "INC-TB",
            "signal_type": "incident",
            "incident_type": "Livestock Predation",
            "species": "Bengal Tiger",
            "latitude": 28.5010,  # ~111 m north of A
            "longitude": 80.5000,
            "timestamp": base_ts + timedelta(minutes=8),
            "content_fingerprint": "fp-bridge",
            "dedup_key": None,
        }
        inc_c = {
            "id": "t-c",
            "code": "INC-TC",
            "signal_type": "incident",
            "incident_type": "Livestock Predation",
            "species": "Bengal Tiger",
            "latitude": 28.5015,  # ~55 m from B (<=150 m), ~166 m from A (>150 m)
            "longitude": 80.5000,
            "timestamp": base_ts + timedelta(minutes=12),
            "content_fingerprint": None,
            "dedup_key": None,
        }
        for perm in itertools.permutations([inc_a, inc_b, inc_c]):
            kept, dropped = deduplicate_conflict_signals(list(perm))
            self.assertEqual(dropped, 2)
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0]["code"], "INC-TA")
            self.assertEqual(kept[0]["merged_duplicate_ids"], ["t-b", "t-c"])
            self.assertEqual(kept[0]["merged_duplicate_codes"], ["INC-TB", "INC-TC"])

        # Case B: Transitive spatio-temporal chain across un-fingerprinted reports (X ~ Y ~ Z)
        inc_x = {
            "id": "c-x",
            "code": "INC-CX",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.6000,
            "longitude": 80.6000,
            "timestamp": base_ts,
            "content_fingerprint": None,
            "dedup_key": None,
        }
        inc_y = {
            "id": "c-y",
            "code": "INC-CY",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.6008,  # ~89 m from X
            "longitude": 80.6000,
            "timestamp": base_ts + timedelta(minutes=6),
            "content_fingerprint": None,
            "dedup_key": None,
        }
        inc_z = {
            "id": "c-z",
            "code": "INC-CZ",
            "signal_type": "incident",
            "incident_type": "Crop Depredation",
            "species": "Asian Elephant",
            "latitude": 28.6016,  # ~89 m from Y, ~178 m from X
            "longitude": 80.6000,
            "timestamp": base_ts + timedelta(minutes=12),
            "content_fingerprint": None,
            "dedup_key": None,
        }
        for perm in itertools.permutations([inc_x, inc_y, inc_z]):
            kept, dropped = deduplicate_conflict_signals(list(perm))
            self.assertEqual(dropped, 2)
            self.assertEqual(len(kept), 1)
            self.assertEqual(kept[0]["code"], "INC-CX")
            self.assertEqual(kept[0]["merged_duplicate_ids"], ["c-y", "c-z"])
            self.assertEqual(kept[0]["merged_duplicate_codes"], ["INC-CY", "INC-CZ"])


if __name__ == "__main__":
    unittest.main()

