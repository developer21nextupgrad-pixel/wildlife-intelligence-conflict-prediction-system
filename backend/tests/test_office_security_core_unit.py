"""Pure-Python unit tests for Office Security core domain rules (zero external deps)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from zoneinfo import ZoneInfo

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.office_security_core import (
    ObjectMonitorState,
    ObjectObservationInput,
    OfficeScheduleConfig,
    ZonePresenceTracker,
    bbox_anchor_point,
    bbox_iou,
    compute_office_event_dedup_key,
    compute_retry_backoff_seconds,
    evaluate_object_monitoring_state,
    evaluate_office_schedule,
    get_office_capability_matrix,
    normalize_zone_polygon,
    point_in_normalized_polygon,
    rect_to_polygon,
    redact_sensitive_text,
    should_suppress_by_cooldown,
    validate_office_schedule_config,
)


class OfficeSecurityScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ist = ZoneInfo("Asia/Kolkata")
        self.cfg = OfficeScheduleConfig(
            opening_time="10:00",
            closing_time="22:00",
            restricted_start_time="22:00",
            restricted_end_time="06:00",
            timezone_name="Asia/Kolkata",
            working_days=(0, 1, 2, 3, 4, 5),  # Mon..Sat
            holidays=("2026-01-26",),
        )

    def test_valid_schedule_passes_validation(self) -> None:
        validate_office_schedule_config(self.cfg)

    def test_invalid_schedule_raises(self) -> None:
        bad = OfficeScheduleConfig(opening_time="25:00")
        with self.assertRaises(ValueError):
            validate_office_schedule_config(bad)

        bad_day = OfficeScheduleConfig(working_days=(7,))
        with self.assertRaises(ValueError):
            validate_office_schedule_config(bad_day)

        bad_holiday = OfficeScheduleConfig(holidays=("26-01-2026",))
        with self.assertRaises(ValueError):
            validate_office_schedule_config(bad_holiday)

    def test_open_business_hours_disarmed(self) -> None:
        # Monday 14:30 IST
        ts = datetime(2026, 12, 28, 14, 30, tzinfo=self.ist).astimezone(timezone.utc)
        res = evaluate_office_schedule(self.cfg, ts)
        self.assertEqual(res.effective_mode, "open_business_hours")
        self.assertFalse(res.monitoring_active)
        self.assertTrue(res.is_office_open)

    def test_overnight_restricted_hours_crossing_midnight(self) -> None:
        # Monday 23:15 IST
        late = datetime(2026, 12, 28, 23, 15, tzinfo=self.ist).astimezone(timezone.utc)
        res_late = evaluate_office_schedule(self.cfg, late)
        self.assertEqual(res_late.effective_mode, "armed_restricted")
        self.assertTrue(res_late.monitoring_active)
        self.assertTrue(res_late.is_restricted_hours)

        # Tuesday 03:45 IST (after midnight, before 06:00)
        early = datetime(2026, 12, 29, 3, 45, tzinfo=self.ist).astimezone(timezone.utc)
        res_early = evaluate_office_schedule(self.cfg, early)
        self.assertEqual(res_early.effective_mode, "armed_restricted")
        self.assertTrue(res_early.monitoring_active)
        self.assertTrue(res_early.is_restricted_hours)

        # Tuesday 06:00 IST (exclusive end of restricted window, before 10:00 open)
        morning = datetime(2026, 12, 29, 6, 0, tzinfo=self.ist).astimezone(timezone.utc)
        res_morning = evaluate_office_schedule(self.cfg, morning)
        self.assertEqual(res_morning.effective_mode, "after_hours_closed")
        self.assertTrue(res_morning.monitoring_active)
        self.assertFalse(res_morning.is_restricted_hours)

    def test_holiday_and_non_working_day_are_armed(self) -> None:
        # Holiday Monday 12:00 IST
        holiday_ts = datetime(2026, 1, 26, 12, 0, tzinfo=self.ist).astimezone(timezone.utc)
        res_hol = evaluate_office_schedule(self.cfg, holiday_ts)
        self.assertTrue(res_hol.is_holiday)
        self.assertTrue(res_hol.monitoring_active)
        self.assertEqual(res_hol.override_source, "holiday")

        # Sunday 12:00 IST
        sunday_ts = datetime(2026, 12, 27, 12, 0, tzinfo=self.ist).astimezone(timezone.utc)
        res_sun = evaluate_office_schedule(self.cfg, sunday_ts)
        self.assertFalse(res_sun.is_working_day)
        self.assertTrue(res_sun.monitoring_active)

    def test_manual_override_and_temporary_exception_precedence(self) -> None:
        ts = datetime(2026, 12, 28, 23, 30, tzinfo=self.ist).astimezone(timezone.utc)
        cfg_exc = OfficeScheduleConfig(
            temporary_exceptions=(
                {
                    "start_iso": "2026-12-28T22:00:00+05:30",
                    "end_iso": "2026-12-29T01:00:00+05:30",
                    "mode": "maintenance",
                    "reason": "Scheduled IT work",
                },
            ),
        )
        res_exc = evaluate_office_schedule(cfg_exc, ts)
        self.assertEqual(res_exc.effective_mode, "maintenance")
        self.assertFalse(res_exc.monitoring_active)
        self.assertEqual(res_exc.override_source, "temporary_exception")

        # Manual override beats exception while unexpired
        cfg_man = OfficeScheduleConfig(
            manual_override_mode="disarmed",
            manual_override_until_iso="2026-12-29T00:00:00+05:30",
            temporary_exceptions=cfg_exc.temporary_exceptions,
        )
        res_man = evaluate_office_schedule(cfg_man, ts)
        self.assertEqual(res_man.effective_mode, "disarmed")
        self.assertEqual(res_man.override_source, "manual_override")

        # Expired manual override falls back cleanly
        after = datetime(2026, 12, 29, 0, 15, tzinfo=self.ist).astimezone(timezone.utc)
        res_after = evaluate_office_schedule(cfg_man, after)
        self.assertEqual(res_after.effective_mode, "maintenance")
        self.assertEqual(res_after.override_source, "temporary_exception")


class OfficeSecurityGeometryAndLoiteringTests(unittest.TestCase):
    def test_polygon_validation_and_point_in_polygon(self) -> None:
        poly = normalize_zone_polygon(rect_to_polygon(0.2, 0.2, 0.4, 0.5))
        self.assertTrue(point_in_normalized_polygon(0.3, 0.4, poly))
        self.assertTrue(point_in_normalized_polygon(0.2, 0.2, poly))  # boundary vertex inclusive
        self.assertFalse(point_in_normalized_polygon(0.1, 0.1, poly))

        with self.assertRaises(ValueError):
            normalize_zone_polygon([[0.1, 0.1], [1.2, 0.2], [0.5, 0.5]])

    def test_bbox_anchor_and_iou(self) -> None:
        person = {"xmin": 0.2, "ymin": 0.2, "width": 0.2, "height": 0.5}
        ax, ay = bbox_anchor_point(person)
        self.assertAlmostEqual(ax, 0.3, places=6)
        self.assertAlmostEqual(ay, 0.7, places=6)
        self.assertAlmostEqual(bbox_iou(person, person), 1.0, places=5)
        self.assertAlmostEqual(
            bbox_iou(person, {"xmin": 0.8, "ymin": 0.8, "width": 0.1, "height": 0.1}),
            0.0,
            places=5,
        )

    def test_loitering_and_exit_grace_without_duplicates(self) -> None:
        tracker = ZonePresenceTracker(exit_grace_seconds=5.0)
        t0 = datetime(2026, 12, 28, 23, 0, 0, tzinfo=timezone.utc)

        ev1 = tracker.observe(
            camera_id="cam-1",
            zone_id="zone-1",
            active_track_ids={7},
            now_utc=t0,
            loitering_threshold_seconds=30.0,
        )
        self.assertEqual([e.transition for e in ev1], ["entry"])

        # Brief dropped frame (2s) must NOT exit or reset dwell timer
        ev_drop = tracker.observe(
            camera_id="cam-1",
            zone_id="zone-1",
            active_track_ids=set(),
            now_utc=t0 + timedelta(seconds=2),
            loitering_threshold_seconds=30.0,
        )
        self.assertEqual(ev_drop, [])

        # Reappears at 31s -> triggers loitering ONCE
        ev_loiter = tracker.observe(
            camera_id="cam-1",
            zone_id="zone-1",
            active_track_ids={7},
            now_utc=t0 + timedelta(seconds=31),
            loitering_threshold_seconds=30.0,
        )
        self.assertEqual([e.transition for e in ev_loiter], ["loitering"])
        self.assertGreaterEqual(ev_loiter[0].dwell_seconds, 30.0)

        # Staying longer must NOT emit duplicate loitering
        ev_repeat = tracker.observe(
            camera_id="cam-1",
            zone_id="zone-1",
            active_track_ids={7},
            now_utc=t0 + timedelta(seconds=60),
            loitering_threshold_seconds=30.0,
        )
        self.assertEqual(ev_repeat, [])

        # Absent past grace period -> emits exit
        ev_exit = tracker.observe(
            camera_id="cam-1",
            zone_id="zone-1",
            active_track_ids=set(),
            now_utc=t0 + timedelta(seconds=66),
            loitering_threshold_seconds=30.0,
        )
        self.assertEqual([e.transition for e in ev_exit], ["exit"])


class OfficeSecurityObjectMonitoringAndHelpersTests(unittest.TestCase):
    def test_laptop_occlusion_and_poor_visibility_prevent_false_removal(self) -> None:
        state = ObjectMonitorState(config_id="cfg-1", expected_count=1)
        t0 = datetime(2026, 12, 28, 23, 0, 0, tzinfo=timezone.utc)

        r0 = evaluate_object_monitoring_state(
            state,
            ObjectObservationInput(observed_at=t0, detected_count=None, similarity_to_baseline=0.92),
        )
        self.assertEqual(r0.new_status, "baseline_present")
        self.assertFalse(r0.emit_possible_removal)

        # Dark frame -> poor_visibility, never emits removal
        r_dark = evaluate_object_monitoring_state(
            state,
            ObjectObservationInput(
                observed_at=t0 + timedelta(seconds=5),
                detected_count=0,
                frame_brightness=10.0,
            ),
        )
        self.assertEqual(r_dark.new_status, "poor_visibility")
        self.assertFalse(r_dark.emit_possible_removal)

        # Person standing over desk -> occluded (never declares theft from person alone)
        r_occ = evaluate_object_monitoring_state(
            state,
            ObjectObservationInput(
                observed_at=t0 + timedelta(seconds=10),
                detected_count=0,
                frame_brightness=120.0,
                frame_blur_score=80.0,
                person_overlaps_zone=True,
            ),
        )
        self.assertEqual(r_occ.new_status, "occluded")
        self.assertFalse(r_occ.emit_possible_removal)

        # Clear view missing frame 1..2 -> pending confirmation
        r1 = evaluate_object_monitoring_state(
            state,
            ObjectObservationInput(
                observed_at=t0 + timedelta(seconds=20),
                detected_count=0,
                frame_brightness=120.0,
                frame_blur_score=80.0,
                confirmation_frames=3,
                confirmation_seconds=15.0,
            ),
        )
        self.assertEqual(r1.new_status, "missing_pending_confirmation")
        self.assertFalse(r1.emit_possible_removal)

        r2 = evaluate_object_monitoring_state(
            state,
            ObjectObservationInput(
                observed_at=t0 + timedelta(seconds=28),
                detected_count=0,
                frame_brightness=120.0,
                frame_blur_score=80.0,
                confirmation_frames=3,
                confirmation_seconds=15.0,
            ),
        )
        self.assertEqual(r2.new_status, "missing_pending_confirmation")
        self.assertFalse(r2.emit_possible_removal)

        # Frame 3 after >=15s elapsed -> emits possible_laptop_removal ONCE
        r3 = evaluate_object_monitoring_state(
            state,
            ObjectObservationInput(
                observed_at=t0 + timedelta(seconds=36),
                detected_count=0,
                frame_brightness=120.0,
                frame_blur_score=80.0,
                confirmation_frames=3,
                confirmation_seconds=15.0,
            ),
        )
        self.assertEqual(r3.new_status, "possible_removal")
        self.assertTrue(r3.emit_possible_removal)

        # Subsequent frame does NOT duplicate alert
        r4 = evaluate_object_monitoring_state(
            state,
            ObjectObservationInput(
                observed_at=t0 + timedelta(seconds=42),
                detected_count=0,
                frame_brightness=120.0,
                frame_blur_score=80.0,
                confirmation_frames=3,
                confirmation_seconds=15.0,
            ),
        )
        self.assertEqual(r4.new_status, "possible_removal")
        self.assertFalse(r4.emit_possible_removal)

    def test_dedup_cooldown_redaction_and_capability_matrix(self) -> None:
        t0 = datetime(2026, 12, 28, 23, 0, 0, tzinfo=timezone.utc)
        k1 = compute_office_event_dedup_key(
            camera_id="cam-1", event_type="unauthorized_person_detected", track_id=4, event_timestamp=t0
        )
        k2 = compute_office_event_dedup_key(
            camera_id="cam-1",
            event_type="unauthorized_person_detected",
            track_id=4,
            event_timestamp=t0 + timedelta(seconds=30),
        )
        self.assertEqual(k1, k2)
        self.assertTrue(should_suppress_by_cooldown(last_event_at=t0, now_utc=t0 + timedelta(seconds=30), cooldown_seconds=90))
        self.assertFalse(should_suppress_by_cooldown(last_event_at=t0, now_utc=t0 + timedelta(seconds=120), cooldown_seconds=90))

        self.assertEqual(compute_retry_backoff_seconds(0), 30)
        self.assertEqual(compute_retry_backoff_seconds(3), 240)
        self.assertEqual(compute_retry_backoff_seconds(20, max_seconds=600), 600)

        sanitized = redact_sensitive_text("connect failed rtsp://admin:SuperSecret!@10.0.0.5:554/ch1 token=abc123")
        self.assertNotIn("SuperSecret!", sanitized)
        self.assertNotIn("abc123", sanitized)
        self.assertIn("[REDACTED]", sanitized)

        caps = get_office_capability_matrix()
        self.assertEqual(caps["laptop_object_monitoring"]["status"], "adapter_required_for_class_detection")


class OfficeSecurityObjectDetectorUnitTests(unittest.TestCase):
    def test_grid_similarity_and_blur_brightness_math(self) -> None:
        from app.services.office_security_object_detector import (
            BaselineDiffWorkstationAnalyzer,
            compute_blur_and_brightness_from_grid,
            compute_grid_similarity,
            get_object_detector_catalog,
        )

        sim_same = compute_grid_similarity([100.0, 100.0], [100.0, 100.0])
        sim_opp = compute_grid_similarity([0.0, 0.0], [255.0, 255.0])
        self.assertIsNotNone(sim_same)
        self.assertIsNotNone(sim_opp)
        self.assertAlmostEqual(sim_same, 1.0, places=4)
        self.assertAlmostEqual(sim_opp, 0.0, places=4)
        self.assertIsNone(compute_grid_similarity([1.0], [1.0, 2.0]))
        self.assertIsNone(compute_grid_similarity([], []))

        flat = [120.0] * 16
        mean_b, sharp_flat = compute_blur_and_brightness_from_grid(flat, 4, 4)
        self.assertAlmostEqual(mean_b, 120.0, places=2)
        self.assertAlmostEqual(sharp_flat, 0.0, places=2)

        checker = [0.0 if (r + c) % 2 == 0 else 255.0 for r in range(4) for c in range(4)]
        _, sharp_checker = compute_blur_and_brightness_from_grid(checker, 4, 4)
        self.assertGreaterEqual(sharp_checker, sharp_flat)

        # In pure stdlib env without Pillow/cv2, analyzer degrades gracefully & stays class_verified=False
        analyzer = BaselineDiffWorkstationAnalyzer()
        sample = analyzer.analyze_zone_crop(b"", baseline_features=None, object_type="laptop")
        self.assertFalse(sample.class_verified)
        self.assertEqual(sample.backend, "baseline_diff_heuristic")

        catalog = get_object_detector_catalog()
        self.assertTrue(len(catalog) >= 1)
        self.assertEqual(catalog[0]["backend"], "baseline_diff_heuristic")
        self.assertFalse(catalog[0]["class_verified"])


if __name__ == "__main__":
    unittest.main()

