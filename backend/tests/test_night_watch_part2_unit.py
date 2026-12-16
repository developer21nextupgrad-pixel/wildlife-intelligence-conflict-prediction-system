"""Stdlib-only unit test suite for WICPS Night Watch Part 2 pure delivery & escalation core.

Runs with zero third-party dependencies:
    python3 -m unittest -v backend/tests/test_night_watch_part2_unit.py
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.night_watch_delivery_core import (  # noqa: E402
    DELIVERY_STATUS_DELIVERED,
    DELIVERY_STATUS_FAILED,
    DELIVERY_STATUS_READ,
    DELIVERY_STATUS_RETRYING,
    DELIVERY_STATUS_SENT,
    EscalationOfficerCandidate,
    EscalationPolicySpec,
    build_meta_messages_endpoint,
    build_meta_whatsapp_template_payload,
    classify_whatsapp_failure,
    compute_meta_signature,
    compute_retry_schedule,
    evaluate_alert_escalation_step,
    extract_meta_webhook_status_updates,
    format_safe_location_label,
    is_officer_authorized_for_exact_coords,
    mask_phone_number,
    normalize_e164_phone,
    sanitize_secret_text,
    select_matching_escalation_policy,
    should_apply_webhook_status,
    validate_meta_graph_url,
    verify_meta_webhook_challenge,
    verify_meta_webhook_signature,
)

UTC = timezone.utc


class TestPhoneSecurityAndPayload(unittest.TestCase):
    def test_e164_normalization_and_masking(self) -> None:
        ok, digits, err = normalize_e164_phone("+91 98450-12345")
        self.assertTrue(ok)
        self.assertEqual(digits, "919845012345")
        self.assertIsNone(err)

        bad_ok, bad_digits, bad_err = normalize_e164_phone("123")
        self.assertFalse(bad_ok)
        self.assertIsNone(bad_digits)
        self.assertIsNotNone(bad_err)

        masked = mask_phone_number("+919845012345")
        self.assertIsNotNone(masked)
        self.assertNotIn("9845012", masked or "")
        self.assertTrue((masked or "").endswith("2345"))

    def test_secret_sanitization_redacts_tokens(self) -> None:
        secret = "EAABsbCS1234567890supersecret"
        raw = f"Authorization: Bearer {secret} failed with token={secret}"
        sanitized = sanitize_secret_text(raw, (secret,))
        self.assertNotIn(secret, sanitized)
        self.assertIn("[REDACTED]", sanitized)

    def test_meta_graph_url_ssrf_guard(self) -> None:
        ok, err = validate_meta_graph_url("https://graph.facebook.com")
        self.assertTrue(ok)
        self.assertIsNone(err)

        bad_http, _ = validate_meta_graph_url("http://graph.facebook.com")
        self.assertFalse(bad_http)

        bad_host, _ = validate_meta_graph_url("https://169.254.169.254/latest/meta-data")
        self.assertFalse(bad_host)

        ep_ok, endpoint, ep_err = build_meta_messages_endpoint(
            graph_base_url="https://graph.facebook.com",
            api_version="v21.0",
            phone_number_id="123456789012345",
        )
        self.assertTrue(ep_ok)
        self.assertIsNone(ep_err)
        self.assertEqual(endpoint, "https://graph.facebook.com/v21.0/123456789012345/messages")

    def test_coordinate_redaction_and_template_payload(self) -> None:
        self.assertTrue(
            is_officer_authorized_for_exact_coords(
                "Range Forest Officer", include_exact_coords_setting=True
            )
        )
        self.assertFalse(
            is_officer_authorized_for_exact_coords(
                "Range Forest Officer", include_exact_coords_setting=False
            )
        )
        redacted_label = format_safe_location_label(
            zone_name="Maddur Corridor",
            affected_village="Maddur Settlement",
            forest_range="Maddur Range",
            district="Bandipur Division",
            latitude=11.6712,
            longitude=76.6291,
            officer_role="Range Forest Officer",
            include_exact_coords_setting=False,
        )
        self.assertNotIn("11.6712", redacted_label)
        self.assertIn("Maddur Corridor", redacted_label)

        exact_label = format_safe_location_label(
            zone_name="Maddur Corridor",
            affected_village="Maddur Settlement",
            forest_range="Maddur Range",
            district="Bandipur Division",
            latitude=11.6712,
            longitude=76.6291,
            officer_role="Range Forest Officer",
            include_exact_coords_setting=True,
        )
        self.assertIn("11.6712", exact_label)

        payload = build_meta_whatsapp_template_payload(
            recipient_phone_digits="919845012345",
            template_name="wicps_night_watch_alert",
            template_language="en_US",
            severity="Critical",
            species="Tiger",
            location_label=redacted_label,
            event_time_label="2026-06-01 23:30 IST",
            alert_short_id="ABCD1234",
            escalation_level=1,
            dashboard_url="https://wicps.example.org/night-watch",
        )
        self.assertEqual(payload["messaging_product"], "whatsapp")
        self.assertEqual(payload["type"], "template")
        self.assertEqual(payload["to"], "919845012345")
        params = payload["template"]["components"][0]["parameters"]
        self.assertIn("CRITICAL (Escalation L1)", params[0]["text"])
        self.assertEqual(params[1]["text"], "Tiger")


class TestMetaWebhookVerificationAndMonotonicStatus(unittest.TestCase):
    def test_webhook_challenge_and_hmac_signature(self) -> None:
        ok, chal, err = verify_meta_webhook_challenge(
            hub_mode="subscribe",
            hub_verify_token="verify-secret-xyz",
            hub_challenge="987654",
            expected_verify_token="verify-secret-xyz",
        )
        self.assertTrue(ok)
        self.assertEqual(chal, "987654")
        self.assertIsNone(err)

        bad_ok, _, _ = verify_meta_webhook_challenge(
            hub_mode="subscribe",
            hub_verify_token="wrong",
            hub_challenge="987654",
            expected_verify_token="verify-secret-xyz",
        )
        self.assertFalse(bad_ok)

        body = b'{"object":"whatsapp_business_account","entry":[]}'
        sig = compute_meta_signature(body, "app-secret-123")
        sig_ok, sig_err = verify_meta_webhook_signature(
            raw_body=body,
            signature_header=sig,
            app_secret="app-secret-123",
        )
        self.assertTrue(sig_ok)
        self.assertIsNone(sig_err)

        tampered_ok, _ = verify_meta_webhook_signature(
            raw_body=body + b" ",
            signature_header=sig,
            app_secret="app-secret-123",
        )
        self.assertFalse(tampered_ok)

        missing_secret_ok, _ = verify_meta_webhook_signature(
            raw_body=body,
            signature_header=sig,
            app_secret=None,
        )
        self.assertFalse(missing_secret_ok)

    def test_extract_webhook_updates_and_monotonic_progression(self) -> None:
        payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "statuses": [
                                    {
                                        "id": "wamid.HBgMOTE5ODQ1MDEyMzQ1",
                                        "status": "delivered",
                                        "timestamp": "1717284600",
                                        "recipient_id": "919845012345",
                                    },
                                    {
                                        "id": "wamid.HBgMOTE5ODQ1MDEyMzQ1",
                                        "status": "read",
                                        "timestamp": "1717284660",
                                        "recipient_id": "919845012345",
                                    },
                                ]
                            },
                        }
                    ]
                }
            ],
        }
        updates = extract_meta_webhook_status_updates(payload)
        self.assertEqual(len(updates), 2)
        self.assertEqual(updates[0].canonical_status, DELIVERY_STATUS_DELIVERED)
        self.assertEqual(updates[1].canonical_status, DELIVERY_STATUS_READ)
        self.assertNotEqual(updates[0].dedup_key, updates[1].dedup_key)
        # Ensure raw phone is masked in extracted status
        self.assertNotIn("9845012", updates[0].recipient_masked or "")

        # Monotonic transitions: SENT -> DELIVERED -> READ allowed; downgrades blocked
        self.assertTrue(should_apply_webhook_status(DELIVERY_STATUS_SENT, DELIVERY_STATUS_DELIVERED))
        self.assertTrue(should_apply_webhook_status(DELIVERY_STATUS_DELIVERED, DELIVERY_STATUS_READ))
        self.assertFalse(should_apply_webhook_status(DELIVERY_STATUS_DELIVERED, DELIVERY_STATUS_SENT))
        self.assertFalse(should_apply_webhook_status(DELIVERY_STATUS_READ, DELIVERY_STATUS_DELIVERED))
        self.assertFalse(should_apply_webhook_status(DELIVERY_STATUS_READ, DELIVERY_STATUS_FAILED))


class TestFailureClassificationAndBackoff(unittest.TestCase):
    def test_retryable_vs_permanent_classification_and_backoff(self) -> None:
        rate_limit = classify_whatsapp_failure(
            http_status=429, error_payload={"error": {"code": 130429, "message": "Rate limited"}}
        )
        self.assertTrue(rate_limit.retryable)

        auth_err = classify_whatsapp_failure(
            http_status=401, error_payload={"error": {"code": 190, "message": "Invalid OAuth token"}}
        )
        self.assertFalse(auth_err.retryable)

        template_err = classify_whatsapp_failure(
            http_status=400, error_payload={"error": {"code": 132001, "message": "Template does not exist"}}
        )
        self.assertFalse(template_err.retryable)

        now = datetime(2026, 6, 1, 23, 30, tzinfo=UTC)
        r0 = compute_retry_schedule(
            current_retry_count=0,
            max_retries=3,
            base_delay_seconds=30,
            retryable=True,
            now_utc=now,
        )
        self.assertEqual(r0.next_status, DELIVERY_STATUS_RETRYING)
        self.assertEqual(r0.delay_seconds, 30)
        self.assertFalse(r0.is_dead_letter)

        r1 = compute_retry_schedule(
            current_retry_count=1,
            max_retries=3,
            base_delay_seconds=30,
            retryable=True,
            now_utc=now,
        )
        self.assertEqual(r1.delay_seconds, 60)

        exhausted = compute_retry_schedule(
            current_retry_count=3,
            max_retries=3,
            base_delay_seconds=30,
            retryable=True,
            now_utc=now,
        )
        self.assertEqual(exhausted.next_status, DELIVERY_STATUS_FAILED)
        self.assertTrue(exhausted.is_dead_letter)
        self.assertIsNone(exhausted.next_retry_at)

        permanent = compute_retry_schedule(
            current_retry_count=0,
            max_retries=3,
            base_delay_seconds=30,
            retryable=False,
            now_utc=now,
        )
        self.assertEqual(permanent.next_status, DELIVERY_STATUS_FAILED)
        self.assertTrue(permanent.is_dead_letter)


class TestEscalationEnginePureLogic(unittest.TestCase):
    def setUp(self) -> None:
        self.primary = EscalationOfficerCandidate(
            officer_id="off-primary",
            name="Arjun Nair",
            role="Range Forest Officer",
            forest_range="Maddur Range",
            is_active=True,
            on_duty=True,
            notification_enabled=True,
            whatsapp_opt_in=True,
            whatsapp_phone="+919845011111",
        )
        self.backup_inactive = EscalationOfficerCandidate(
            officer_id="off-backup-off",
            name="Inactive Guard",
            role="Beat Guard",
            forest_range="Maddur Range",
            is_active=False,
            on_duty=False,
            notification_enabled=True,
            whatsapp_opt_in=True,
            whatsapp_phone="+919845022222",
        )
        self.supervisor = EscalationOfficerCandidate(
            officer_id="off-sup",
            name="Dr. Menon",
            role="Divisional Forest Officer",
            forest_range="Bandipur Core",
            is_active=True,
            on_duty=True,
            notification_enabled=True,
            whatsapp_opt_in=True,
            whatsapp_phone="+919845033333",
        )
        self.policy = EscalationPolicySpec(
            policy_id="pol-1",
            name="Maddur Policy",
            scope_type="forest_range",
            forest_range="Maddur Range",
            risk_zone_id=None,
            min_severity="High",
            enabled=True,
            ack_timeout_minutes=10,
            max_escalation_levels=3,
            retry_interval_minutes=2,
            max_notification_retries=3,
            critical_immediate_dispatch=True,
            critical_notify_supervisor=True,
            channels=("in_app", "whatsapp"),
            primary_officer_id="off-primary",
            backup_officer_id="off-backup-off",
            supervisor_officer_id="off-sup",
        )

    def test_policy_specificity_precedence(self) -> None:
        global_p = EscalationPolicySpec(
            **{**self.policy.__dict__, "policy_id": "p-global", "scope_type": "global", "forest_range": None}
        )
        zone_p = EscalationPolicySpec(
            **{
                **self.policy.__dict__,
                "policy_id": "p-zone",
                "scope_type": "risk_zone",
                "risk_zone_id": "zone-99",
            }
        )
        chosen = select_matching_escalation_policy(
            [global_p, self.policy, zone_p],
            risk_zone_id="zone-99",
            forest_range="Maddur Range",
            severity="Critical",
        )
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen.policy_id, "p-zone")

    def test_skips_inactive_backup_and_escalates_to_supervisor(self) -> None:
        triggered = datetime(2026, 6, 1, 23, 0, tzinfo=UTC)
        now = triggered + timedelta(minutes=12)
        decision = evaluate_alert_escalation_step(
            alert_id="alert-1",
            alert_lifecycle_status="New",
            alert_acknowledged=False,
            alert_forest_range="Maddur Range",
            current_escalation_level=0,
            last_activity_at=triggered,
            now_utc=now,
            policy=self.policy,
            officers_by_id={
                self.primary.officer_id: self.primary,
                self.backup_inactive.officer_id: self.backup_inactive,
                self.supervisor.officer_id: self.supervisor,
            },
        )
        self.assertEqual(decision.action, "escalate")
        self.assertEqual(decision.next_level, 2)
        self.assertIsNotNone(decision.target_officer)
        self.assertEqual(decision.target_officer.officer_id, "off-sup")
        self.assertEqual(len(decision.skipped_officers), 1)
        self.assertEqual(decision.idempotency_key, "nw-esc:alert-1:lvl:2")

    def test_stops_escalation_once_acknowledged_and_respects_timeout_and_max_level(self) -> None:
        triggered = datetime(2026, 6, 1, 23, 0, tzinfo=UTC)
        officers = {
            self.primary.officer_id: self.primary,
            self.supervisor.officer_id: self.supervisor,
        }
        # Before timeout -> wait
        early = evaluate_alert_escalation_step(
            alert_id="alert-2",
            alert_lifecycle_status="New",
            alert_acknowledged=False,
            alert_forest_range="Maddur Range",
            current_escalation_level=0,
            last_activity_at=triggered,
            now_utc=triggered + timedelta(minutes=5),
            policy=self.policy,
            officers_by_id=officers,
        )
        self.assertEqual(early.action, "wait")

        # After acknowledgement -> stop
        acked = evaluate_alert_escalation_step(
            alert_id="alert-2",
            alert_lifecycle_status="Acknowledged",
            alert_acknowledged=True,
            alert_forest_range="Maddur Range",
            current_escalation_level=0,
            last_activity_at=triggered,
            now_utc=triggered + timedelta(minutes=30),
            policy=self.policy,
            officers_by_id=officers,
        )
        self.assertEqual(acked.action, "stop_acknowledged")

        # At max level -> max_level_reached
        maxed = evaluate_alert_escalation_step(
            alert_id="alert-2",
            alert_lifecycle_status="New",
            alert_acknowledged=False,
            alert_forest_range="Maddur Range",
            current_escalation_level=3,
            last_activity_at=triggered,
            now_utc=triggered + timedelta(minutes=30),
            policy=self.policy,
            officers_by_id=officers,
        )
        self.assertEqual(maxed.action, "max_level_reached")


if __name__ == "__main__":
    unittest.main()
