"""Pure-Python unit tests for WICPS spatial, movement trajectory, HMM/Viterbi, DBSCAN, KDE, and conflict scoring.

Runnable directly with Python stdlib `unittest` (zero database or third-party dependencies):
    python3 -m unittest backend/tests/test_spatial_algorithms_unit.py
"""

from datetime import datetime, timedelta, timezone
import math
import pathlib
import sys
import unittest

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.spatial_algorithms import (  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
