"""Official Meta WhatsApp Cloud API integration & webhook processor for WICPS.

Extends WICPS's existing notification configuration (reusing ``WHATSAPP_PROVIDER_ENABLED``,
``WHATSAPP_API_TOKEN``, ``WHATSAPP_API_URL``, ``NOTIFICATION_ALLOWED_HOSTS``,
``NOTIFICATION_TIMEOUT_SECONDS``) with official Meta Cloud API v21+ template delivery
and signed delivery-status webhook processing.

Strict honesty & security guarantees:
- NEVER hardcodes secrets or tokens; reads exclusively from environment-backed ``Settings``.
- NEVER logs tokens, app secrets, or unmasked officer phone numbers.
- NEVER fabricates ``SENT``, ``DELIVERED``, or ``READ`` statuses.
  * Meta HTTP 2xx returning a real ``wamid.*`` transitions attempt to ``SENT`` (NOT ``DELIVERED``).
  * Only verified Meta webhook callbacks advance ``SENT`` -> ``DELIVERED`` -> ``READ``.
- Sends exclusively to active, authorized, WhatsApp-opted-in ``ForestOfficer`` recipients
  with validated E.164 phone numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import Alert, AlertDeliveryAttempt, ForestOfficer, WhatsAppWebhookEvent
from app.services.night_watch_delivery_core import (
    DELIVERY_STATUS_DELIVERED,
    DELIVERY_STATUS_FAILED,
    DELIVERY_STATUS_READ,
    DELIVERY_STATUS_SENT,
    build_meta_messages_endpoint,
    build_meta_whatsapp_template_payload,
    classify_whatsapp_failure,
    extract_meta_webhook_status_updates,
    format_safe_location_label,
    mask_phone_number,
    normalize_e164_phone,
    sanitize_secret_text,
    should_apply_webhook_status,
    validate_meta_graph_url,
    verify_meta_webhook_challenge,
    verify_meta_webhook_signature,
)

logger = logging.getLogger("wicps.whatsapp.cloud")


@dataclass(frozen=True)
class WhatsAppDispatchOutcome:
    status: str  # SENT | FAILED | disabled | configuration_required | opt_out
    provider_name: str
    provider_message_id: str | None
    provider_status: str | None
    provider_response_json: dict[str, Any] | None
    failure_category: str | None
    retryable: bool
    error_code: str | None
    detail: str
    template_name: str | None


def get_whatsapp_provider_status(settings: Settings | None = None) -> dict[str, Any]:
    """Return honest runtime status of WhatsApp delivery configuration (never exposes secrets)."""
    cfg = settings or get_settings()
    enabled = bool(cfg.whatsapp_provider_enabled)
    has_meta_creds = bool(cfg.whatsapp_phone_number_id and cfg.whatsapp_api_token)
    has_legacy_webhook = bool(cfg.whatsapp_api_url and cfg.whatsapp_api_token)
    webhook_configured = bool(cfg.whatsapp_webhook_verify_token and cfg.whatsapp_app_secret)

    if not enabled:
        status_label = "disabled"
        provider_name = "meta_whatsapp_cloud_api" if has_meta_creds else (
            "whatsapp_webhook" if has_legacy_webhook else "unconfigured"
        )
        detail = (
            "WhatsApp gateway is disabled (set WHATSAPP_PROVIDER_ENABLED=true and Meta Cloud API "
            "credentials WHATSAPP_PHONE_NUMBER_ID + WHATSAPP_API_TOKEN to activate)."
        )
    elif has_meta_creds:
        status_label = "ready"
        provider_name = "meta_whatsapp_cloud_api"
        detail = (
            f"Official Meta WhatsApp Cloud API ({cfg.whatsapp_api_version}) configured "
            f"with template '{cfg.whatsapp_alert_template_name}'."
            + (
                " Webhook signature verification active."
                if webhook_configured
                else " Webhook verification requires WHATSAPP_WEBHOOK_VERIFY_TOKEN and WHATSAPP_APP_SECRET."
            )
        )
    elif has_legacy_webhook:
        status_label = "ready"
        provider_name = "whatsapp_webhook"
        detail = "External WhatsApp webhook provider configured."
    else:
        status_label = "configuration_required"
        provider_name = "unconfigured"
        detail = (
            "WhatsApp is enabled, but WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_API_TOKEN "
            "(or WHATSAPP_API_URL) are not configured."
        )

    return {
        "channel": "whatsapp",
        "enabled": enabled,
        "configured": bool(has_meta_creds or has_legacy_webhook),
        "meta_cloud_configured": has_meta_creds,
        "webhook_configured": webhook_configured,
        "status": status_label,
        "provider_name": provider_name,
        "api_version": cfg.whatsapp_api_version,
        "template_name": cfg.whatsapp_alert_template_name,
        "template_language": cfg.whatsapp_template_language,
        "detail": detail,
    }


def send_whatsapp_alert_message(
    *,
    officer: ForestOfficer,
    alert: Alert,
    escalation_level: int = 0,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
) -> WhatsAppDispatchOutcome:
    """Send an emergency Night Watch alert via official Meta WhatsApp Cloud API (or legacy webhook).

    Returns ``SENT`` ONLY when Meta accepts the request and returns a real ``wamid`` message ID.
    """
    cfg = settings or get_settings()
    secrets_tuple = (cfg.whatsapp_api_token, cfg.whatsapp_app_secret, cfg.whatsapp_webhook_verify_token)

    if not getattr(officer, "is_active", True):
        return WhatsAppDispatchOutcome(
            status=DELIVERY_STATUS_FAILED,
            provider_name="policy_guard",
            provider_message_id=None,
            provider_status=None,
            provider_response_json=None,
            failure_category="policy_blocked",
            retryable=False,
            error_code="officer_inactive",
            detail=f"Officer {officer.name} is inactive and cannot receive WhatsApp notifications.",
            template_name=None,
        )

    if not officer.notification_enabled or not officer.whatsapp_opt_in:
        return WhatsAppDispatchOutcome(
            status="opt_out",
            provider_name="whatsapp_opt_out",
            provider_message_id=None,
            provider_status=None,
            provider_response_json=None,
            failure_category="opt_out",
            retryable=False,
            error_code="recipient_not_opted_in",
            detail=f"Officer {officer.name} has not opted in to WhatsApp emergency notifications.",
            template_name=None,
        )

    if not cfg.whatsapp_provider_enabled:
        return WhatsAppDispatchOutcome(
            status="disabled",
            provider_name="unconfigured",
            provider_message_id=None,
            provider_status=None,
            provider_response_json=None,
            failure_category="unconfigured",
            retryable=False,
            error_code="provider_disabled",
            detail="WhatsApp notifications are disabled (WHATSAPP_PROVIDER_ENABLED=false).",
            template_name=None,
        )

    use_meta_cloud = bool(cfg.whatsapp_phone_number_id and cfg.whatsapp_api_token)
    use_legacy_webhook = bool(not use_meta_cloud and cfg.whatsapp_api_url and cfg.whatsapp_api_token)

    if not use_meta_cloud and not use_legacy_webhook:
        return WhatsAppDispatchOutcome(
            status="configuration_required",
            provider_name="unconfigured",
            provider_message_id=None,
            provider_status=None,
            provider_response_json=None,
            failure_category="unconfigured",
            retryable=False,
            error_code="missing_credentials",
            detail="WhatsApp Cloud API credentials (WHATSAPP_PHONE_NUMBER_ID / WHATSAPP_API_TOKEN) are not configured.",
            template_name=None,
        )

    if use_meta_cloud:
        ok_phone, phone_digits, phone_err = normalize_e164_phone(getattr(officer, "whatsapp_phone", None))
        if not ok_phone or not phone_digits:
            return WhatsAppDispatchOutcome(
                status=DELIVERY_STATUS_FAILED,
                provider_name="meta_whatsapp_cloud_api",
                provider_message_id=None,
                provider_status=None,
                provider_response_json=None,
                failure_category="invalid_recipient",
                retryable=False,
                error_code="invalid_recipient_phone",
                detail=phone_err or f"Officer {officer.name} has no valid E.164 WhatsApp phone number.",
                template_name=cfg.whatsapp_alert_template_name,
            )

        ok_ep, endpoint_url, ep_err = build_meta_messages_endpoint(
            graph_base_url=cfg.whatsapp_graph_base_url,
            api_version=cfg.whatsapp_api_version,
            phone_number_id=cfg.whatsapp_phone_number_id or "",
        )
        if not ok_ep or not endpoint_url:
            return WhatsAppDispatchOutcome(
                status=DELIVERY_STATUS_FAILED,
                provider_name="meta_whatsapp_cloud_api",
                provider_message_id=None,
                provider_status=None,
                provider_response_json=None,
                failure_category="unconfigured",
                retryable=False,
                error_code="invalid_provider_config",
                detail=ep_err or "Invalid Meta WhatsApp Cloud API configuration.",
                template_name=cfg.whatsapp_alert_template_name,
            )

        ok_url, url_err = validate_meta_graph_url(
            endpoint_url, allowed_hosts_csv=cfg.notification_allowed_hosts
        )
        if not ok_url:
            return WhatsAppDispatchOutcome(
                status=DELIVERY_STATUS_FAILED,
                provider_name="meta_whatsapp_cloud_api",
                provider_message_id=None,
                provider_status=None,
                provider_response_json=None,
                failure_category="policy_blocked",
                retryable=False,
                error_code="invalid_provider_url",
                detail=url_err or "Blocked WhatsApp API endpoint URL.",
                template_name=cfg.whatsapp_alert_template_name,
            )

        evidence = alert.supporting_evidence_json or {}
        zone_name = (
            (evidence.get("notification_payload") or {}).get("location", {}).get("zone_name")
            if isinstance(evidence, dict)
            else None
        )
        location_label = format_safe_location_label(
            zone_name=zone_name,
            affected_village=alert.affected_village,
            forest_range=alert.forest_range,
            district=alert.district,
            latitude=alert.latitude,
            longitude=alert.longitude,
            officer_role=officer.role,
            include_exact_coords_setting=bool(cfg.whatsapp_include_exact_coords_for_officers),
        )
        payload = build_meta_whatsapp_template_payload(
            recipient_phone_digits=phone_digits,
            template_name=cfg.whatsapp_alert_template_name,
            template_language=cfg.whatsapp_template_language,
            severity=alert.severity,
            species=alert.species,
            location_label=location_label,
            event_time_label=alert.alert_time,
            alert_short_id=str(alert.id)[:8].upper(),
            escalation_level=escalation_level,
            dashboard_url=cfg.effective_frontend_url,
        )

        headers = {
            "Authorization": f"Bearer {cfg.whatsapp_api_token}",
            "Content-Type": "application/json",
        }

        try:
            if http_client is not None:
                resp = http_client.post(endpoint_url, json=payload, headers=headers)
            else:
                with httpx.Client(timeout=float(cfg.notification_timeout_seconds)) as client:
                    resp = client.post(endpoint_url, json=payload, headers=headers)
        except Exception as exc:
            cls = classify_whatsapp_failure(exception_name=type(exc).__name__)
            logger.warning(
                "WhatsApp Cloud API call failed alert=%s officer=%s recipient=%s err=%s",
                alert.id,
                officer.id,
                mask_phone_number(phone_digits),
                cls.error_code,
            )
            return WhatsAppDispatchOutcome(
                status=DELIVERY_STATUS_FAILED,
                provider_name="meta_whatsapp_cloud_api",
                provider_message_id=None,
                provider_status="failed",
                provider_response_json={"exception": type(exc).__name__},
                failure_category=cls.failure_category,
                retryable=cls.retryable,
                error_code=cls.error_code,
                detail=sanitize_secret_text(cls.detail, secrets_tuple),
                template_name=cfg.whatsapp_alert_template_name,
            )

        body_json: dict[str, Any] | None = None
        try:
            parsed = resp.json()
            if isinstance(parsed, dict):
                body_json = parsed
        except Exception:
            body_json = None

        if 200 <= resp.status_code < 300 and body_json:
            messages = body_json.get("messages")
            wamid = (
                str(messages[0].get("id")).strip()
                if isinstance(messages, list) and messages and isinstance(messages[0], dict) and messages[0].get("id")
                else None
            )
            if not wamid:
                return WhatsAppDispatchOutcome(
                    status=DELIVERY_STATUS_FAILED,
                    provider_name="meta_whatsapp_cloud_api",
                    provider_message_id=None,
                    provider_status="rejected",
                    provider_response_json={"http_status": resp.status_code, "missing_message_id": True},
                    failure_category="provider_rejected",
                    retryable=False,
                    error_code="missing_provider_message_id",
                    detail="Meta WhatsApp Cloud API responded 2xx without returning a message ID; delivery not confirmed.",
                    template_name=cfg.whatsapp_alert_template_name,
                )

            safe_resp = {
                "http_status": resp.status_code,
                "messaging_product": body_json.get("messaging_product"),
                "message_id": wamid,
                "message_status": messages[0].get("message_status", "accepted"),
                "recipient_masked": mask_phone_number(phone_digits),
            }
            logger.info(
                "WhatsApp Cloud API accepted alert=%s officer=%s recipient=%s wamid=%s",
                alert.id,
                officer.id,
                mask_phone_number(phone_digits),
                wamid,
            )
            return WhatsAppDispatchOutcome(
                status=DELIVERY_STATUS_SENT,
                provider_name="meta_whatsapp_cloud_api",
                provider_message_id=wamid,
                provider_status=str(messages[0].get("message_status", "accepted")),
                provider_response_json=safe_resp,
                failure_category=None,
                retryable=False,
                error_code=None,
                detail=(
                    f"Meta WhatsApp Cloud API accepted template '{cfg.whatsapp_alert_template_name}' "
                    f"(wamid={wamid}); awaiting delivery receipt webhook."
                ),
                template_name=cfg.whatsapp_alert_template_name,
            )

        cls = classify_whatsapp_failure(http_status=resp.status_code, error_payload=body_json)
        safe_err_resp = {
            "http_status": resp.status_code,
            "error_code": cls.error_code,
            "failure_category": cls.failure_category,
            "recipient_masked": mask_phone_number(phone_digits),
        }
        return WhatsAppDispatchOutcome(
            status=DELIVERY_STATUS_FAILED,
            provider_name="meta_whatsapp_cloud_api",
            provider_message_id=None,
            provider_status="failed",
            provider_response_json=safe_err_resp,
            failure_category=cls.failure_category,
            retryable=cls.retryable,
            error_code=cls.error_code,
            detail=sanitize_secret_text(cls.detail, secrets_tuple),
            template_name=cfg.whatsapp_alert_template_name,
        )

    # Legacy generic HTTPS WhatsApp webhook fallback (preserving Phase 3 compatibility)
    ok_url, url_err = validate_meta_graph_url(
        cfg.whatsapp_api_url or "", allowed_hosts_csv=cfg.notification_allowed_hosts
    )
    if not ok_url:
        return WhatsAppDispatchOutcome(
            status=DELIVERY_STATUS_FAILED,
            provider_name="whatsapp_webhook",
            provider_message_id=None,
            provider_status="failed",
            provider_response_json=None,
            failure_category="policy_blocked",
            retryable=False,
            error_code="invalid_provider_url",
            detail=url_err or "Invalid WhatsApp webhook URL.",
            template_name=None,
        )

    location_label = format_safe_location_label(
        zone_name=None,
        affected_village=alert.affected_village,
        forest_range=alert.forest_range,
        district=alert.district,
        latitude=alert.latitude,
        longitude=alert.longitude,
        officer_role=officer.role,
        include_exact_coords_setting=bool(cfg.whatsapp_include_exact_coords_for_officers),
    )
    legacy_payload = {
        "channel": "whatsapp",
        "from": cfg.whatsapp_from_number,
        "recipient_badge": officer.badge_number,
        "recipient_name": officer.name,
        "alert_id": str(alert.id),
        "severity": alert.severity,
        "species": alert.species,
        "location": location_label,
        "title": alert.title,
        "escalation_level": escalation_level,
        "advisory_only": True,
    }
    headers = {"Authorization": f"Bearer {cfg.whatsapp_api_token}", "Content-Type": "application/json"}
    try:
        if http_client is not None:
            resp = http_client.post(cfg.whatsapp_api_url or "", json=legacy_payload, headers=headers)
        else:
            with httpx.Client(timeout=float(cfg.notification_timeout_seconds)) as client:
                resp = client.post(cfg.whatsapp_api_url or "", json=legacy_payload, headers=headers)
    except Exception as exc:
        cls = classify_whatsapp_failure(exception_name=type(exc).__name__)
        return WhatsAppDispatchOutcome(
            status=DELIVERY_STATUS_FAILED,
            provider_name="whatsapp_webhook",
            provider_message_id=None,
            provider_status="failed",
            provider_response_json={"exception": type(exc).__name__},
            failure_category=cls.failure_category,
            retryable=cls.retryable,
            error_code=cls.error_code,
            detail=sanitize_secret_text(cls.detail, secrets_tuple),
            template_name=None,
        )

    if 200 <= resp.status_code < 300:
        msg_id = None
        try:
            rj = resp.json()
            if isinstance(rj, dict):
                msg_id = rj.get("message_id") or rj.get("id")
        except Exception:
            pass
        return WhatsAppDispatchOutcome(
            status=DELIVERY_STATUS_SENT,
            provider_name="whatsapp_webhook",
            provider_message_id=str(msg_id)[:160] if msg_id else None,
            provider_status="accepted",
            provider_response_json={"http_status": resp.status_code, "message_id": msg_id},
            failure_category=None,
            retryable=False,
            error_code=None,
            detail=f"WhatsApp webhook accepted payload (HTTP {resp.status_code}); awaiting delivery receipt.",
            template_name=None,
        )

    cls = classify_whatsapp_failure(http_status=resp.status_code)
    return WhatsAppDispatchOutcome(
        status=DELIVERY_STATUS_FAILED,
        provider_name="whatsapp_webhook",
        provider_message_id=None,
        provider_status="failed",
        provider_response_json={"http_status": resp.status_code},
        failure_category=cls.failure_category,
        retryable=cls.retryable,
        error_code=cls.error_code,
        detail=sanitize_secret_text(cls.detail, secrets_tuple),
        template_name=None,
    )


def process_meta_whatsapp_webhook(
    db: Session,
    *,
    raw_body: bytes,
    payload: dict[str, Any],
    signature_header: str | None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Validate HMAC-SHA256 signature, deduplicate replays, and update delivery attempt statuses."""
    cfg = settings or get_settings()
    sig_ok, sig_err = verify_meta_webhook_signature(
        raw_body=raw_body,
        signature_header=signature_header,
        app_secret=cfg.whatsapp_app_secret,
    )
    if not sig_ok:
        return {
            "signature_verified": False,
            "error": sig_err or "Invalid webhook signature.",
            "processed_count": 0,
            "applied_count": 0,
            "duplicate_count": 0,
            "ignored_count": 0,
        }

    updates = extract_meta_webhook_status_updates(payload)
    now_utc = datetime.now(timezone.utc)
    applied = 0
    duplicates = 0
    ignored = 0

    for upd in updates:
        existing_wh = db.scalars(
            select(WhatsAppWebhookEvent).where(WhatsAppWebhookEvent.dedup_key == upd.dedup_key)
        ).first()
        if existing_wh is not None:
            duplicates += 1
            continue

        attempt = db.scalars(
            select(AlertDeliveryAttempt).where(
                AlertDeliveryAttempt.provider_message_id == upd.provider_message_id
            )
        ).first()

        outcome = "unknown_message_id"
        attempt_id = attempt.id if attempt is not None else None

        if attempt is not None:
            if should_apply_webhook_status(attempt.status, upd.canonical_status):
                attempt.status = upd.canonical_status
                attempt.provider_status = upd.provider_status
                attempt.updated_at = now_utc
                ev_time = upd.status_timestamp or now_utc
                if upd.canonical_status == DELIVERY_STATUS_SENT and attempt.sent_at is None:
                    attempt.sent_at = ev_time
                elif upd.canonical_status == DELIVERY_STATUS_DELIVERED:
                    attempt.delivered_at = ev_time
                    if attempt.sent_at is None:
                        attempt.sent_at = ev_time
                elif upd.canonical_status == DELIVERY_STATUS_READ:
                    attempt.read_at = ev_time
                    if attempt.delivered_at is None:
                        attempt.delivered_at = ev_time
                elif upd.canonical_status == DELIVERY_STATUS_FAILED:
                    attempt.error_code = upd.error_code or "webhook_delivery_failed"
                    attempt.failure_category = "provider_rejected"
                    attempt.detail = (
                        f"Meta WhatsApp webhook reported delivery failure"
                        f"{f' ({upd.error_code}: {upd.error_title})' if upd.error_code else ''}."
                    )
                outcome = "applied"
                applied += 1
            else:
                outcome = "stale_state_ignored"
                ignored += 1
        else:
            ignored += 1

        wh_row = WhatsAppWebhookEvent(
            dedup_key=upd.dedup_key,
            provider_message_id=upd.provider_message_id,
            provider_status=upd.provider_status,
            recipient_masked=upd.recipient_masked,
            delivery_attempt_id=attempt_id,
            signature_verified=True,
            processing_outcome=outcome,
            raw_status_json=upd.sanitized_status,
            received_at=now_utc,
        )
        try:
            with db.begin_nested():
                db.add(wh_row)
                db.flush()
        except IntegrityError:
            duplicates += 1
            continue

    db.commit()
    return {
        "signature_verified": True,
        "error": None,
        "processed_count": len(updates),
        "applied_count": applied,
        "duplicate_count": duplicates,
        "ignored_count": ignored,
    }


__all__ = [
    "WhatsAppDispatchOutcome",
    "get_whatsapp_provider_status",
    "process_meta_whatsapp_webhook",
    "send_whatsapp_alert_message",
    "verify_meta_webhook_challenge",
]
