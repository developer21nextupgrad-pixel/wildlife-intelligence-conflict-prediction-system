"""Multi-channel notification dispatch and retry engine for Office Security.

Reuses WICPS's existing ``SmtpEmailService`` (with secret redaction and TLS) and
``whatsapp_cloud_service`` runtime configuration status without modifying Night Watch
delivery tables or hardcoding any credentials, phone numbers, or emails.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import html
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.office_security import (
    OfficeSecurityCamera,
    OfficeSecuritySetting,
    SecurityAlert,
    SecurityEvent,
)
from app.services.email_service import SmtpEmailService, get_email_service
from app.services.office_security_core import (
    compute_retry_backoff_seconds,
    redact_sensitive_text,
)
from app.services.whatsapp_cloud_service import get_whatsapp_provider_status

logger = logging.getLogger("wicps.office_security.notifications")


def mask_email_address(email: str) -> str:
    clean = (email or "").strip()
    if "@" not in clean:
        return "***"
    local, domain = clean.split("@", 1)
    prefix = local[:2] if len(local) >= 2 else local[:1]
    return f"{prefix}***@{domain}"


def get_office_notification_channel_status(
    settings: Settings | None = None,
    *,
    email_service: SmtpEmailService | None = None,
) -> dict[str, Any]:
    cfg = settings or get_settings()
    mailer = email_service or get_email_service(cfg)
    smtp_err = mailer.get_configuration_error()
    wa_status = get_whatsapp_provider_status(cfg)
    return {
        "in_app": {
            "channel": "in_app",
            "enabled": True,
            "configured": True,
            "status": "ready",
            "detail": "Persisted directly in office_security_alerts and displayed in the Security Events tab.",
        },
        "email": {
            "channel": "email",
            "enabled": smtp_err is None,
            "configured": smtp_err is None,
            "status": "ready" if smtp_err is None else "configuration_required",
            "detail": (
                "SMTP email delivery configured via environment variables."
                if smtp_err is None
                else redact_sensitive_text(smtp_err)
            ),
        },
        "whatsapp": {
            "channel": "whatsapp",
            "enabled": bool(wa_status.get("enabled")),
            "configured": bool(wa_status.get("configured")),
            "status": str(wa_status.get("status") or "disabled"),
            "detail": str(wa_status.get("detail") or ""),
        },
    }


def _render_alert_content(
    event: SecurityEvent,
    camera: OfficeSecurityCamera | None,
) -> tuple[str, str, str]:
    cam_name = camera.name if camera else "Unknown Camera"
    location = camera.office_location if camera else "Unassigned Office Location"
    ev_label = event.event_type.replace("_", " ").title()
    ts_str = event.event_timestamp.isoformat() if event.event_timestamp else ""
    subject = f"[WICPS Office Security] {event.severity}: {ev_label} — {cam_name}"

    plain = (
        f"Office Security Alert ({event.severity})\n"
        f"Event: {ev_label}\n"
        f"Camera: {cam_name}\n"
        f"Location: {location}\n"
        f"Timestamp: {ts_str}\n"
        f"Summary: {event.summary}\n"
        f"Event ID: {event.id}\n"
        "Please review in the WICPS Office Security Events & Evidence Center."
    )
    html_body = (
        "<div style='font-family:sans-serif;background:#0f172a;color:#e2e8f0;padding:20px;border-radius:12px;'>"
        f"<h2 style='margin:0 0 12px 0;color:#ffffff;'>Office Security Alert — {html.escape(event.severity)}</h2>"
        f"<p><strong>Event:</strong> {html.escape(ev_label)}</p>"
        f"<p><strong>Camera:</strong> {html.escape(cam_name)} ({html.escape(location)})</p>"
        f"<p><strong>Time:</strong> {html.escape(ts_str)}</p>"
        f"<p><strong>Summary:</strong> {html.escape(event.summary)}</p>"
        f"<p style='font-size:12px;color:#94a3b8;'>Event ID: {html.escape(str(event.id))}</p>"
        "</div>"
    )
    return subject, plain, html_body


def dispatch_security_event_alerts(
    db: Session,
    *,
    event: SecurityEvent,
    camera: OfficeSecurityCamera | None,
    settings: Settings | None = None,
    email_service: SmtpEmailService | None = None,
) -> list[SecurityAlert]:
    """Create and dispatch configured alerts (in_app, email, whatsapp) for a SecurityEvent."""
    cfg = settings or get_settings()
    mailer = email_service or get_email_service(cfg)
    mod_settings = db.execute(
        select(OfficeSecuritySetting).where(OfficeSecuritySetting.settings_key == "default")
    ).scalar_one_or_none()

    enabled_channels = list(mod_settings.enabled_channels_json) if mod_settings else ["in_app"]
    email_recipients = list(mod_settings.email_recipients_json) if mod_settings else []
    now = datetime.now(timezone.utc)
    subject, plain_text, html_body = _render_alert_content(event, camera)

    summary_payload = {
        "event_type": event.event_type,
        "severity": event.severity,
        "camera_name": camera.name if camera else None,
        "location": camera.office_location if camera else None,
        "timestamp": event.event_timestamp.isoformat() if event.event_timestamp else None,
        "has_snapshot": bool(event.snapshot_object_key),
        "has_video_clip": bool(event.video_clip_object_key),
    }

    created: list[SecurityAlert] = []

    if "in_app" in enabled_channels:
        alert = SecurityAlert(
            event_id=event.id,
            channel="in_app",
            recipient_masked="office_security_team",
            delivery_status="delivered",
            sent_at=now,
            payload_summary_json=summary_payload,
        )
        db.add(alert)
        created.append(alert)

    if "email" in enabled_channels:
        if not email_recipients:
            alert = SecurityAlert(
                event_id=event.id,
                channel="email",
                recipient_masked="unconfigured",
                delivery_status="skipped",
                error_code="no_recipients",
                error_detail="No email recipients configured in Office Security Settings.",
                payload_summary_json=summary_payload,
            )
            db.add(alert)
            created.append(alert)
        else:
            for recipient in email_recipients:
                res = mailer.send_security_alert_email(
                    to_email=recipient,
                    subject=subject,
                    plain_text=plain_text,
                    html_body=html_body,
                )
                alert = SecurityAlert(
                    event_id=event.id,
                    channel="email",
                    recipient_masked=mask_email_address(recipient),
                    delivery_status="sent" if res.sent else "failed",
                    sent_at=now if res.sent else None,
                    retry_count=0 if res.sent else 1,
                    next_retry_at=(
                        None
                        if res.sent
                        else now + timedelta(seconds=compute_retry_backoff_seconds(0))
                    ),
                    error_code=None if res.sent else (res.error_code or "smtp_error"),
                    error_detail=None if res.sent else redact_sensitive_text(res.reason),
                    payload_summary_json={**summary_payload, "recipient_ref": recipient},
                )
                db.add(alert)
                created.append(alert)

    if "whatsapp" in enabled_channels:
        wa_status = get_whatsapp_provider_status(cfg)
        if not wa_status.get("enabled") or not wa_status.get("configured"):
            alert = SecurityAlert(
                event_id=event.id,
                channel="whatsapp",
                recipient_masked="whatsapp_unconfigured",
                delivery_status="skipped",
                error_code=str(wa_status.get("status") or "disabled"),
                error_detail=redact_sensitive_text(str(wa_status.get("detail") or "")),
                payload_summary_json=summary_payload,
            )
            db.add(alert)
            created.append(alert)
        else:
            # Office Security WhatsApp template mapping requires operator-assigned opted-in numbers;
            # never hardcode phone numbers or pretend delivery occurred.
            alert = SecurityAlert(
                event_id=event.id,
                channel="whatsapp",
                recipient_masked="office_whatsapp_opt_in_required",
                delivery_status="skipped",
                error_code="office_recipients_not_configured",
                error_detail=(
                    "Meta WhatsApp Cloud API is configured globally, but dedicated Office Security "
                    "opted-in recipient numbers are not linked yet. No message was sent."
                ),
                payload_summary_json=summary_payload,
            )
            db.add(alert)
            created.append(alert)

    db.flush()
    return created


def retry_security_alert(
    db: Session,
    alert: SecurityAlert,
    *,
    settings: Settings | None = None,
    email_service: SmtpEmailService | None = None,
) -> SecurityAlert:
    """Retry a single failed/pending Office Security alert with safe error redaction."""
    cfg = settings or get_settings()
    mailer = email_service or get_email_service(cfg)
    now = datetime.now(timezone.utc)

    if alert.channel != "email":
        alert.error_detail = (
            alert.error_detail or f"Manual retry is currently implemented for email (channel={alert.channel})."
        )
        db.flush()
        return alert

    recipient = (alert.payload_summary_json or {}).get("recipient_ref")
    if not recipient:
        alert.delivery_status = "skipped"
        alert.error_code = "missing_recipient_ref"
        alert.error_detail = "Original recipient reference is unavailable for retry."
        db.flush()
        return alert

    event = db.execute(select(SecurityEvent).where(SecurityEvent.id == alert.event_id)).scalar_one_or_none()
    if event is None:
        alert.delivery_status = "skipped"
        alert.error_code = "event_not_found"
        db.flush()
        return alert

    camera = (
        db.execute(select(OfficeSecurityCamera).where(OfficeSecurityCamera.id == event.camera_id)).scalar_one_or_none()
        if event.camera_id
        else None
    )
    subject, plain_text, html_body = _render_alert_content(event, camera)
    res = mailer.send_security_alert_email(
        to_email=str(recipient),
        subject=subject,
        plain_text=plain_text,
        html_body=html_body,
    )
    if res.sent:
        alert.delivery_status = "sent"
        alert.sent_at = now
        alert.next_retry_at = None
        alert.error_code = None
        alert.error_detail = None
    else:
        alert.retry_count = int(alert.retry_count or 0) + 1
        alert.delivery_status = "failed"
        alert.error_code = res.error_code or "smtp_error"
        alert.error_detail = redact_sensitive_text(res.reason)
        if alert.retry_count < int(alert.max_retries or 3):
            alert.next_retry_at = now + timedelta(
                seconds=compute_retry_backoff_seconds(alert.retry_count)
            )
        else:
            alert.next_retry_at = None
    db.flush()
    return alert


def process_due_security_alert_retries(
    db: Session,
    *,
    settings: Settings | None = None,
    email_service: SmtpEmailService | None = None,
) -> dict[str, int]:
    now = datetime.now(timezone.utc)
    due = list(
        db.execute(
            select(SecurityAlert).where(
                SecurityAlert.delivery_status == "failed",
                SecurityAlert.next_retry_at.is_not(None),
                SecurityAlert.next_retry_at <= now,
            )
        )
        .scalars()
        .all()
    )
    sent_count = 0
    failed_count = 0
    skipped_count = 0
    for alert in due:
        updated = retry_security_alert(db, alert, settings=settings, email_service=email_service)
        if updated.delivery_status == "sent":
            sent_count += 1
        elif updated.delivery_status == "failed":
            failed_count += 1
        else:
            skipped_count += 1
    db.commit()
    return {
        "processed": len(due),
        "sent": sent_count,
        "failed": failed_count,
        "skipped": skipped_count,
    }
