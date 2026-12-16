"""Stdlib-only unit test suite for WICPS Night Watch Core Engine (Part 1).

Executes cleanly via ``python3 -m unittest -v backend/tests/test_night_watch_core_unit.py``
with zero external dependencies, verifying all scheduling, midnight crossing, timezone,
override, spatial polygon/proximity, validation, explainable heuristic risk scoring,
fingerprinting, deduplication, cooldown, critical-bypass, and thread-safety invariants.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from zoneinfo import ZoneInfo

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.night_watch_core import (  # noqa: E402
    EVENT_CATEGORY_CAMERA_OFFLINE,
    EVENT_CATEGORY_CAMERA_TAMPERING,
    EVENT_CATEGORY_ELEPHANT,
    EVENT_CATEGORY_FIRE,
    EVENT_CATEGORY_HUMAN_ENTRY,
    EVENT_CATEGORY_LEOPARD,
    EVENT_CATEGORY_OTHER_WILDLIFE,
    EVENT_CATEGORY_SMOKE,
    EVENT_CATEGORY_TIGER,
    EVENT_CATEGORY_VEHICLE,
    NIGHT_WATCH_SCORING_VERSION,
    PROC_STATUS_ALERT_CREATED,
    PROC_STATUS_SUPPRESSED_COOLDOWN,
    PROC_STATUS_SUPPRESSED_DUPLICATE,
    RISK_CATEGORY_CRITICAL,
    RISK_CATEGORY_HIGH,
    RISK_CATEGORY_LOW,
    RISK_CATEGORY_MEDIUM,
    RecentAlertSnapshot,
    RiskAssessmentInput,
    ScheduleDefinition,
    assess_night_watch_risk,
    compute_event_fingerprint,
    distance_to_polygon_km,
    evaluate_dedup_and_cooldown,
    evaluate_night_watch_schedule,
    get_detection_capability_matrix,
    normalize_event_category,
    point_in_polygon,
    validate_night_watch_event_input,
)

IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc


class TestNightWatchScheduler(unittest.TestCase):
    def test_default_schedule_midnight_crossing_and_exact_boundaries(self) -> None:
        # 22:59:59 IST -> inactive
        res_before = evaluate_night_watch_schedule(datetime(2026, 4, 15, 22, 59, 59, tzinfo=IST))
        self.assertFalse(res_before.is_active)

        # 23:00:00 IST -> ACTIVE (inclusive start)
        res_start = evaluate_night_watch_schedule(datetime(2026, 4, 15, 23, 0, 0, tzinfo=IST))
        self.assertTrue(res_start.is_active)
        self.assertEqual(res_start.shift_date, "2026-04-15")

        # 00:00:00 IST -> ACTIVE (belongs to previous day's night shift)
        res_midnight = evaluate_night_watch_schedule(datetime(2026, 4, 16, 0, 0, 0, tzinfo=IST))
        self.assertTrue(res_midnight.is_active)
        self.assertEqual(res_midnight.shift_date, "2026-04-15")

        # 02:30:00 IST -> ACTIVE
        res_late = evaluate_night_watch_schedule(datetime(2026, 4, 16, 2, 30, 0, tzinfo=IST))
        self.assertTrue(res_late.is_active)

        # 05:59:59 IST -> ACTIVE
        res_end_minus_1 = evaluate_night_watch_schedule(datetime(2026, 4, 16, 5, 59, 59, tzinfo=IST))
        self.assertTrue(res_end_minus_1.is_active)

        # 06:00:00 IST -> INACTIVE (exclusive end)
        res_end = evaluate_night_watch_schedule(datetime(2026, 4, 16, 6, 0, 0, tzinfo=IST))
        self.assertFalse(res_end.is_active)

        # 14:15:00 IST -> INACTIVE
        res_day = evaluate_night_watch_schedule(datetime(2026, 4, 16, 14, 15, 0, tzinfo=IST))
        self.assertFalse(res_day.is_active)

    def test_utc_to_ist_timezone_conversion_and_delayed_processing_invariance(self) -> None:
        # 17:30 UTC == 23:00 IST -> ACTIVE
        res_start_utc = evaluate_night_watch_schedule(datetime(2026, 4, 15, 17, 30, 0, tzinfo=UTC))
        self.assertTrue(res_start_utc.is_active)

        # 20:30 UTC == 02:00 IST (next day) -> ACTIVE regardless of when evaluated
        res_2am_ist = evaluate_night_watch_schedule(datetime(2026, 4, 15, 20, 30, 0, tzinfo=UTC))
        self.assertTrue(res_2am_ist.is_active)
        self.assertIn("T02:00:00+05:30", res_2am_ist.event_local_iso)

        # 00:30 UTC == 06:00 IST -> INACTIVE (exclusive end)
        res_6am_ist = evaluate_night_watch_schedule(datetime(2026, 4, 16, 0, 30, 0, tzinfo=UTC))
        self.assertFalse(res_6am_ist.is_active)

        # Naive timestamp must raise ValueError (never silently assume server local tz)
        with self.assertRaises(ValueError):
            evaluate_night_watch_schedule(datetime(2026, 4, 16, 2, 0, 0))

    def test_weekday_weekend_shift_date_crossing_midnight(self) -> None:
        # 2026-04-17 is Friday; 2026-04-18 is Saturday
        weekday_only = ScheduleDefinition(
            schedule_id="sched-wkday",
            name="Weekday Night Watch",
            scope_type="global",
            start_time="23:00",
            end_time="06:00",
            timezone_name="Asia/Kolkata",
            day_type="weekday",
            enabled=True,
        )
        # Saturday 02:00 IST is part of Friday's night shift -> MUST match weekday schedule!
        sat_2am = datetime(2026, 4, 18, 2, 0, 0, tzinfo=IST)
        res_sat_2am = evaluate_night_watch_schedule(sat_2am, schedules=[weekday_only])
        self.assertTrue(res_sat_2am.is_active)
        self.assertEqual(res_sat_2am.shift_date, "2026-04-17")

        # Saturday 23:30 IST starts Saturday's weekend shift -> MUST NOT match weekday schedule!
        sat_2330 = datetime(2026, 4, 18, 23, 30, 0, tzinfo=IST)
        res_sat_2330 = evaluate_night_watch_schedule(sat_2330, schedules=[weekday_only])
        self.assertFalse(res_sat_2330.is_active)

    def test_scope_precedence_zone_overrides_range_overrides_global(self) -> None:
        global_sched = ScheduleDefinition(
            schedule_id="g1",
            name="Global 23-06",
            scope_type="global",
            start_time="23:00",
            end_time="06:00",
            timezone_name="Asia/Kolkata",
            enabled=True,
        )
        range_sched = ScheduleDefinition(
            schedule_id="r1",
            name="Gundlupet 21-07",
            scope_type="forest_range",
            forest_range="Gundlupet",
            start_time="21:00",
            end_time="07:00",
            timezone_name="Asia/Kolkata",
            enabled=True,
        )
        zone_disabled = ScheduleDefinition(
            schedule_id="z1",
            name="Zone Maintenance Pause",
            scope_type="risk_zone",
            risk_zone_id="zone-123",
            start_time="21:00",
            end_time="07:00",
            timezone_name="Asia/Kolkata",
            enabled=False,
        )

        # At 21:30 IST: global is inactive, Gundlupet range is active, zone-123 is disabled
        ts_2130 = datetime(2026, 4, 15, 21, 30, 0, tzinfo=IST)
        res_other_range = evaluate_night_watch_schedule(
            ts_2130, schedules=[global_sched, range_sched, zone_disabled], forest_range="Hediyala"
        )
        self.assertFalse(res_other_range.is_active)
        self.assertEqual(res_other_range.matched_schedule_id, "g1")

        res_range = evaluate_night_watch_schedule(
            ts_2130, schedules=[global_sched, range_sched, zone_disabled], forest_range="Gundlupet"
        )
        self.assertTrue(res_range.is_active)
        self.assertEqual(res_range.matched_schedule_id, "r1")

        res_zone = evaluate_night_watch_schedule(
            ts_2130,
            schedules=[global_sched, range_sched, zone_disabled],
            forest_range="Gundlupet",
            risk_zone_id="zone-123",
        )
        self.assertFalse(res_zone.is_active)
        self.assertEqual(res_zone.matched_schedule_id, "z1")

    def test_temporary_and_holiday_schedule_overrides(self) -> None:
        sched = ScheduleDefinition(
            schedule_id="g-ov",
            name="Global With Overrides",
            scope_type="global",
            start_time="23:00",
            end_time="06:00",
            timezone_name="Asia/Kolkata",
            enabled=True,
            overrides=(
                {
                    "mode": "force_active",
                    "reason": "Daytime tiger tracking operation",
                    "start_at": "2026-04-20T12:00:00+05:30",
                    "end_at": "2026-04-20T16:00:00+05:30",
                    "enabled": True,
                },
                {
                    "mode": "force_inactive",
                    "reason": "Scheduled maintenance window",
                    "date": "2026-04-25",
                    "enabled": True,
                },
                {
                    "mode": "custom_window",
                    "reason": "Festival early evening monitoring",
                    "date": "2026-05-01",
                    "start_time": "19:00",
                    "end_time": "07:00",
                    "enabled": True,
                },
            ),
        )

        # Force-active during daytime window
        res_force_on = evaluate_night_watch_schedule(
            datetime(2026, 4, 20, 14, 0, 0, tzinfo=IST), schedules=[sched]
        )
        self.assertTrue(res_force_on.is_active)
        self.assertTrue(res_force_on.override_applied)

        # Force-inactive on maintenance holiday during normal night hours
        res_force_off = evaluate_night_watch_schedule(
            datetime(2026, 4, 25, 23, 30, 0, tzinfo=IST), schedules=[sched]
        )
        self.assertFalse(res_force_off.is_active)
        self.assertTrue(res_force_off.override_applied)

        # Custom window on 2026-05-01: active at 19:30, inactive at 18:30
        res_custom_in = evaluate_night_watch_schedule(
            datetime(2026, 5, 1, 19, 30, 0, tzinfo=IST), schedules=[sched]
        )
        self.assertTrue(res_custom_in.is_active)
        self.assertTrue(res_custom_in.override_applied)

        res_custom_out = evaluate_night_watch_schedule(
            datetime(2026, 5, 1, 18, 30, 0, tzinfo=IST), schedules=[sched]
        )
        self.assertFalse(res_custom_out.is_active)
        self.assertTrue(res_custom_out.override_applied)


class TestSpatialAndValidation(unittest.TestCase):
    def test_point_in_polygon_and_proximity_buffer(self) -> None:
        # Bandipur corridor polygon [[lat, lng], ...]
        poly = [
            [11.65, 76.60],
            [11.65, 76.68],
            [11.72, 76.68],
            [11.72, 76.60],
            [11.65, 76.60],
        ]
        self.assertTrue(point_in_polygon(11.68, 76.64, poly))
        self.assertEqual(distance_to_polygon_km(11.68, 76.64, poly), 0.0)

        # Point directly on polygon edge -> inside
        self.assertTrue(point_in_polygon(11.65, 76.64, poly))

        # Point ~0.55 km north of north edge (0.005 deg lat ~= 0.555 km)
        dist_near = distance_to_polygon_km(11.725, 76.64, poly)
        self.assertFalse(point_in_polygon(11.725, 76.64, poly))
        self.assertGreater(dist_near, 0.4)
        self.assertLess(dist_near, 0.7)

        # Point ~11 km away -> outside 1km buffer
        dist_far = distance_to_polygon_km(11.82, 76.64, poly)
        self.assertGreater(dist_far, 10.0)

    def test_event_validation_rejections_and_capability_honesty(self) -> None:
        now = datetime(2026, 4, 16, 2, 0, 0, tzinfo=IST)

        # Valid live CCTV elephant detection
        ok = validate_night_watch_event_input(
            source_type="live_cctv",
            event_category=EVENT_CATEGORY_ELEPHANT,
            event_timestamp=now,
            latitude=11.68,
            longitude=76.64,
            confidence_score=0.86,
            now_utc=now,
        )
        self.assertTrue(ok.is_valid)

        # Reject missing timestamp
        r_no_ts = validate_night_watch_event_input(
            source_type="live_cctv",
            event_category=EVENT_CATEGORY_ELEPHANT,
            event_timestamp=None,
            latitude=11.68,
            longitude=76.64,
            confidence_score=0.86,
            now_utc=now,
        )
        self.assertFalse(r_no_ts.is_valid)
        self.assertEqual(r_no_ts.rejection_code, "missing_timestamp")

        # Reject naive timestamp
        r_naive = validate_night_watch_event_input(
            source_type="live_cctv",
            event_category=EVENT_CATEGORY_ELEPHANT,
            event_timestamp=datetime(2026, 4, 16, 2, 0, 0),
            latitude=11.68,
            longitude=76.64,
            confidence_score=0.86,
            now_utc=now,
        )
        self.assertFalse(r_naive.is_valid)
        self.assertEqual(r_naive.rejection_code, "naive_timestamp")

        # Reject future timestamp (>15m skew)
        r_future = validate_night_watch_event_input(
            source_type="live_cctv",
            event_category=EVENT_CATEGORY_ELEPHANT,
            event_timestamp=now + timedelta(minutes=30),
            latitude=11.68,
            longitude=76.64,
            confidence_score=0.86,
            now_utc=now,
        )
        self.assertFalse(r_future.is_valid)
        self.assertEqual(r_future.rejection_code, "future_timestamp")

        # Reject null-island (0.0, 0.0) and out-of-range coordinates
        r_zero = validate_night_watch_event_input(
            source_type="live_cctv",
            event_category=EVENT_CATEGORY_ELEPHANT,
            event_timestamp=now,
            latitude=0.0,
            longitude=0.0,
            confidence_score=0.86,
            now_utc=now,
        )
        self.assertFalse(r_zero.is_valid)
        self.assertEqual(r_zero.rejection_code, "null_island_coordinates")

        r_oob = validate_night_watch_event_input(
            source_type="live_cctv",
            event_category=EVENT_CATEGORY_ELEPHANT,
            event_timestamp=now,
            latitude=120.5,
            longitude=76.64,
            confidence_score=0.86,
            now_utc=now,
        )
        self.assertFalse(r_oob.is_valid)
        self.assertEqual(r_oob.rejection_code, "out_of_range_coordinates")

        # Reject below confidence threshold
        r_low_conf = validate_night_watch_event_input(
            source_type="live_cctv",
            event_category=EVENT_CATEGORY_ELEPHANT,
            event_timestamp=now,
            latitude=11.68,
            longitude=76.64,
            confidence_score=0.31,
            min_confidence_threshold=0.50,
            now_utc=now,
        )
        self.assertFalse(r_low_conf.is_valid)
        self.assertEqual(r_low_conf.rejection_code, "below_confidence_threshold")

        # Reject fabricated native vision fire/smoke/tampering detections
        for ext_cat in (EVENT_CATEGORY_FIRE, EVENT_CATEGORY_SMOKE, EVENT_CATEGORY_CAMERA_TAMPERING):
            r_native_fab = validate_night_watch_event_input(
                source_type="live_cctv",
                event_category=ext_cat,
                event_timestamp=now,
                latitude=11.68,
                longitude=76.64,
                confidence_score=0.90,
                now_utc=now,
            )
            self.assertFalse(r_native_fab.is_valid)
            self.assertEqual(r_native_fab.rejection_code, "unsupported_native_capability")

            # Same category MUST be accepted via extensible external_adapter
            r_ext_ok = validate_night_watch_event_input(
                source_type="external_adapter",
                event_category=ext_cat,
                event_timestamp=now,
                latitude=11.68,
                longitude=76.64,
                confidence_score=0.85,
                now_utc=now,
            )
            self.assertTrue(r_ext_ok.is_valid)

        # Verify honest capability matrix
        matrix = get_detection_capability_matrix()
        self.assertTrue(matrix[EVENT_CATEGORY_ELEPHANT]["native_model_supported"])
        self.assertTrue(matrix[EVENT_CATEGORY_HUMAN_ENTRY]["native_model_supported"])
        self.assertTrue(matrix[EVENT_CATEGORY_VEHICLE]["native_model_supported"])
        self.assertTrue(matrix[EVENT_CATEGORY_CAMERA_OFFLINE]["native_model_supported"])
        self.assertFalse(matrix[EVENT_CATEGORY_FIRE]["native_model_supported"])
        self.assertTrue(matrix[EVENT_CATEGORY_FIRE]["adapter_extensible"])
        self.assertFalse(matrix[EVENT_CATEGORY_SMOKE]["native_model_supported"])
        self.assertFalse(matrix[EVENT_CATEGORY_CAMERA_TAMPERING]["native_model_supported"])

    def test_category_normalization(self) -> None:
        self.assertEqual(normalize_event_category(species="Asian Elephant"), EVENT_CATEGORY_ELEPHANT)
        self.assertEqual(normalize_event_category(species="Bengal Tiger"), EVENT_CATEGORY_TIGER)
        self.assertEqual(normalize_event_category(species="Indian Leopard"), EVENT_CATEGORY_LEOPARD)
        self.assertEqual(normalize_event_category(detector_category="human"), EVENT_CATEGORY_HUMAN_ENTRY)
        self.assertEqual(normalize_event_category(detector_category="vehicle"), EVENT_CATEGORY_VEHICLE)


class TestRiskScoringAndDeduplication(unittest.TestCase):
    def test_explainable_heuristic_risk_levels_and_safeguards(self) -> None:
        # 1. Critical: High-confidence Tiger 0.3 km from populated village inside restricted zone
        crit = assess_night_watch_risk(
            RiskAssessmentInput(
                event_category=EVENT_CATEGORY_TIGER,
                species="Tiger",
                confidence_score=0.92,
                source_type="live_cctv",
                is_verified_source=False,
                nearest_village_name="Mangala",
                nearest_village_distance_km=0.3,
                village_population=850,
                solar_fence_breached=True,
                zone_name="Mangala Corridor",
                zone_risk_level="Critical",
                zone_is_restricted=True,
                inside_zone_polygon=True,
                historical_incidents_count=4,
                severe_incidents_count=2,
                livestock_loss_incidents_count=2,
                recent_sightings_24h=2,
                repeated_movement_count=2,
                prediction_risk_score=84.0,
            )
        )
        self.assertEqual(crit.risk_category, RISK_CATEGORY_CRITICAL)
        self.assertGreaterEqual(crit.risk_score, 75.0)
        self.assertEqual(crit.scoring_version, NIGHT_WATCH_SCORING_VERSION)
        self.assertTrue(crit.is_heuristic_score)
        self.assertIsNone(crit.calibrated_probability)
        self.assertTrue(crit.unverified_detection)
        self.assertFalse(crit.confirmed_incident)
        self.assertTrue(crit.requires_alert)
        self.assertGreaterEqual(len(crit.risk_factors), 7)

        # 2. High: Leopard 1.2 km from village in high-risk zone
        high = assess_night_watch_risk(
            RiskAssessmentInput(
                event_category=EVENT_CATEGORY_LEOPARD,
                species="Leopard",
                confidence_score=0.80,
                source_type="live_cctv",
                nearest_village_name="Maddur",
                nearest_village_distance_km=1.2,
                zone_name="Maddur Buffer",
                zone_risk_level="High",
                zone_is_restricted=True,
                inside_zone_polygon=True,
                historical_incidents_count=1,
            )
        )
        self.assertEqual(high.risk_category, RISK_CATEGORY_HIGH)
        self.assertTrue(high.requires_alert)

        # 3. Medium: Camera offline inside restricted zone
        med = assess_night_watch_risk(
            RiskAssessmentInput(
                event_category=EVENT_CATEGORY_CAMERA_OFFLINE,
                confidence_score=None,
                source_type="camera_monitoring",
                is_verified_source=True,
                nearest_village_name="Kaniyanpura",
                nearest_village_distance_km=2.5,
                zone_name="Perimeter South",
                zone_risk_level="Medium",
                zone_is_restricted=True,
                inside_zone_polygon=True,
            )
        )
        self.assertEqual(med.risk_category, RISK_CATEGORY_MEDIUM)
        self.assertTrue(med.requires_alert)

        # 4. Low: Routine non-dangerous wildlife far from villages, outside restricted zone
        low = assess_night_watch_risk(
            RiskAssessmentInput(
                event_category=EVENT_CATEGORY_OTHER_WILDLIFE,
                species="Spotted Deer",
                confidence_score=0.55,
                source_type="live_cctv",
                nearest_village_name="Far Hamlet",
                nearest_village_distance_km=9.5,
                zone_is_restricted=False,
                inside_zone_polygon=False,
            )
        )
        self.assertEqual(low.risk_category, RISK_CATEGORY_LOW)
        self.assertFalse(low.requires_alert)

    def test_fingerprint_dedup_cooldown_and_critical_bypass(self) -> None:
        ts0 = datetime(2026, 4, 16, 1, 10, 0, tzinfo=IST)
        ts_plus_2m = ts0 + timedelta(minutes=2)
        ts_plus_12m = ts0 + timedelta(minutes=12)

        fp1 = compute_event_fingerprint(
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            event_timestamp=ts0,
            risk_zone_id="zone-A",
            animal_identity_id="ind-1",
            bucket_minutes=10,
        )
        fp1_same_bucket = compute_event_fingerprint(
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            event_timestamp=ts_plus_2m,
            risk_zone_id="zone-A",
            animal_identity_id="ind-1",
            bucket_minutes=10,
        )
        fp1_next_bucket = compute_event_fingerprint(
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            event_timestamp=ts_plus_12m,
            risk_zone_id="zone-A",
            animal_identity_id="ind-1",
            bucket_minutes=10,
        )
        fp_other_individual = compute_event_fingerprint(
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            event_timestamp=ts_plus_12m,
            risk_zone_id="zone-A",
            animal_identity_id="ind-2",
            bucket_minutes=10,
        )
        self.assertEqual(fp1, fp1_same_bucket)
        self.assertNotEqual(fp1, fp1_next_bucket)
        self.assertNotEqual(fp1_next_bucket, fp_other_individual)

        existing_high = RecentAlertSnapshot(
            alert_id="alert-1",
            severity=RISK_CATEGORY_HIGH,
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            event_fingerprint=fp1,
            animal_identity_id="ind-1",
            triggered_at=ts0,
            lifecycle_status="New",
        )

        # 1. Exact duplicate fingerprint -> SUPPRESSED_DUPLICATE (even if Critical!)
        d_dup = evaluate_dedup_and_cooldown(
            event_fingerprint=fp1_same_bucket,
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            risk_category=RISK_CATEGORY_CRITICAL,
            event_timestamp=ts_plus_2m,
            animal_identity_id="ind-1",
            recent_alerts=[existing_high],
            cooldown_minutes=30,
        )
        self.assertFalse(d_dup.should_create_alert)
        self.assertEqual(d_dup.processing_status, PROC_STATUS_SUPPRESSED_DUPLICATE)

        # 2. Same severity within 30m cooldown -> SUPPRESSED_COOLDOWN
        d_cool = evaluate_dedup_and_cooldown(
            event_fingerprint=fp1_next_bucket,
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            risk_category=RISK_CATEGORY_HIGH,
            event_timestamp=ts_plus_12m,
            animal_identity_id="ind-1",
            recent_alerts=[existing_high],
            cooldown_minutes=30,
        )
        self.assertFalse(d_cool.should_create_alert)
        self.assertEqual(d_cool.processing_status, PROC_STATUS_SUPPRESSED_COOLDOWN)

        # 3. Critical event escalation (High -> Critical) within cooldown -> BYPASSES cooldown!
        d_bypass_esc = evaluate_dedup_and_cooldown(
            event_fingerprint=fp1_next_bucket,
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            risk_category=RISK_CATEGORY_CRITICAL,
            event_timestamp=ts_plus_12m,
            animal_identity_id="ind-1",
            recent_alerts=[existing_high],
            cooldown_minutes=30,
            critical_bypass_cooldown=True,
        )
        self.assertTrue(d_bypass_esc.should_create_alert)
        self.assertEqual(d_bypass_esc.processing_status, PROC_STATUS_ALERT_CREATED)
        self.assertTrue(d_bypass_esc.critical_bypass_applied)

        # 4. Critical event for a NEW distinct animal individual during Critical cooldown -> BYPASSES!
        existing_crit = RecentAlertSnapshot(
            alert_id="alert-2",
            severity=RISK_CATEGORY_CRITICAL,
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            event_fingerprint=fp1,
            animal_identity_id="ind-1",
            triggered_at=ts0,
            lifecycle_status="New",
        )
        d_bypass_ind = evaluate_dedup_and_cooldown(
            event_fingerprint=fp_other_individual,
            event_category=EVENT_CATEGORY_ELEPHANT,
            species="Elephant",
            risk_category=RISK_CATEGORY_CRITICAL,
            event_timestamp=ts_plus_12m,
            animal_identity_id="ind-2",
            recent_alerts=[existing_crit],
            cooldown_minutes=30,
            critical_bypass_cooldown=True,
        )
        self.assertTrue(d_bypass_ind.should_create_alert)
        self.assertTrue(d_bypass_ind.critical_bypass_applied)

        # 5. Concurrent fingerprint stability across 16 threads
        def _worker(_idx: int) -> str:
            return compute_event_fingerprint(
                event_category=EVENT_CATEGORY_TIGER,
                species="Tiger",
                event_timestamp=ts0,
                risk_zone_id="zone-A",
                camera_id="cam-9",
                bucket_minutes=10,
            )

        with ThreadPoolExecutor(max_workers=16) as pool:
            hashes = list(pool.map(_worker, range(64)))
        self.assertEqual(len(set(hashes)), 1)


if __name__ == "__main__":
    unittest.main()
