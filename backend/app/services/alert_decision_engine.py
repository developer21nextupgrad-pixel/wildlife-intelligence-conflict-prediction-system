"""WICPS Phase 3: Alert & Decision Engine.

Connects the Explainable Human-Wildlife Conflict Prediction Engine with operational
Alert Lifecycle Management, Explainable Advisory Decision Support, Audit Trails,
and Multi-Channel Notification Delivery (In-App, optional WhatsApp/SMS).

Core safety invariants:
1. Conflict predictions are heuristic risk scores (0-100), NEVER confirmed wildlife
   attacks or calibrated probabilities.
2. Decision recommendations are strictly advisory and NEVER auto-dispatch patrols
   (the `patrols` table is never mutated by this engine) or trigger emergency hardware.
3. External notification channels (WhatsApp/SMS) default to disabled/configuration_required
   unless explicit credentials are configured via environment variables.
"""

from __future__ import annotations

from datetime import datetime, timezone
import ipaddress
import logging
import re
from typing import Any
from urllib.parse import urlparse
import uuid

from fastapi import HTTPException, status
import httpx
from sqlalchemy import and_, desc, func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import is_postgres_backend
from app.core.security import AuthenticatedPrincipal
from app.models import (
    Alert,
    AlertAuditLog,
    AlertDeliveryAttempt,
    ForestOfficer,
    RiskZone,
    UserAccount,
)
from app.services.conflict_prediction_service import (
    CALIBRATION_NOTE,
    generate_conflict_forecast,
)
from app.services.spatial import make_point_geom, resolve_village_id
from app.services.wildlife_intelligence import rank_officers_for_alert

logger = logging.getLogger("wicps.alert_decision_engine")

ALERT_LIFECYCLE_STATES: tuple[str, ...] = (
    "New",
    "Acknowledged",
    "Assigned",
    "In Progress",
    "Resolved",
    "Dismissed",
)

TERMINAL_ALERT_STATES: frozenset[str] = frozenset({"Resolved", "Dismissed"})

ALLOWED_LIFECYCLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "New": ("Acknowledged", "Assigned", "Dismissed"),
    "Acknowledged": ("Assigned", "In Progress", "Resolved", "Dismissed"),
    "Assigned": ("Assigned", "In Progress", "Resolved", "Dismissed"),
    "In Progress": ("Assigned", "Resolved", "Dismissed"),
    "Resolved": (),
    "Dismissed": (),
}

ADVISORY_NOTICE = (
    "Advisory decision support only: risk alerts reflect heuristic conflict risk scores (0-100), "
    "not calibrated probabilities or confirmed wildlife attacks. Forest Department officers must "
    "verify evidence before authorizing patrol dispatch or community communication. "
    "No patrols or emergency hardware are automatically dispatched."
)

SEVERITY_RANK: dict[str, int] = {
    "Critical": 4,
    "High": 3,
    "Medium": 2,
    "Moderate": 2,
    "Low": 1,
}

_VALID_SPECIES: tuple[str, ...] = (
    "Asian Elephant",
    "Bengal Tiger",
    "Indian Leopard",
    "Sloth Bear",
    "Wild Boar",
    "Gaur",
)


def _slugify(value: str | None) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (value or "unknown").strip().lower()).strip("-")
    return cleaned[:64] or "unknown"


def _normalize_species(species: str | None) -> str:
    raw = (species or "").strip()
    for candidate in _VALID_SPECIES:
        if raw.lower() == candidate.lower():
            return candidate
    if "tiger" in raw.lower():
        return "Bengal Tiger"
    if "leopard" in raw.lower():
        return "Indian Leopard"
    if "elephant" in raw.lower():
        return "Asian Elephant"
    if "bear" in raw.lower():
        return "Sloth Bear"
    if "boar" in raw.lower():
        return "Wild Boar"
    if "gaur" in raw.lower():
        return "Gaur"
    return raw or "Asian Elephant"


def infer_lifecycle_status(alert: Alert) -> str:
    current = (getattr(alert, "lifecycle_status", None) or "").strip()
    if current in ALERT_LIFECYCLE_STATES:
        return current
    resp = (alert.response_status or "").strip()
    if resp == "Area Cleared":
        return "Resolved"
    if resp == "False Alarm":
        return "Dismissed"
    if resp in {"RRT En Route", "On Scene"}:
        return "In Progress"
    if (alert.assigned_officer or "").strip():
        return "Assigned"
    if alert.acknowledged:
        return "Acknowledged"
    return "New"


def get_allowed_transitions(current_status: str) -> list[str]:
    return [
        state
        for state in ALLOWED_LIFECYCLE_TRANSITIONS.get(current_status, ())
        if state != current_status
    ]


def validate_lifecycle_transition(current_status: str, target_status: str) -> None:
    if target_status not in ALERT_LIFECYCLE_STATES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid lifecycle status '{target_status}'. Allowed: {', '.join(ALERT_LIFECYCLE_STATES)}.",
        )
    allowed = ALLOWED_LIFECYCLE_TRANSITIONS.get(current_status, ())
    if target_status not in allowed:
        if current_status in TERMINAL_ALERT_STATES:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Alert is in terminal status '{current_status}' and cannot transition to '{target_status}'.",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Invalid alert lifecycle transition from '{current_status}' to '{target_status}'. "
                f"Allowed transitions: {', '.join(allowed) or 'none'}."
            ),
        )


def _sync_legacy_response_status(alert: Alert, target_status: str, explicit_response: str | None = None) -> None:
    if explicit_response:
        alert.response_status = explicit_response
        return
    if target_status == "Resolved":
        alert.response_status = "Area Cleared"
    elif target_status == "Dismissed":
        alert.response_status = "False Alarm"
    elif target_status == "In Progress" and alert.response_status == "Pending Dispatch":
        alert.response_status = "RRT En Route"


def record_alert_audit(
    db: Session,
    *,
    alert: Alert,
    action: str,
    principal: AuthenticatedPrincipal | None,
    actor_fallback: str = "WICPS Alert Decision Engine",
    from_status: str | None = None,
    to_status: str | None = None,
    note: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> AlertAuditLog:
    actor_name = principal.audit_label if principal else actor_fallback
    actor_role = principal.primary_role if principal else "system"
    acted_by_user_id = principal.user_id if principal else None
    entry = AlertAuditLog(
        alert_id=alert.id,
        action=action,
        from_status=from_status,
        to_status=to_status,
        actor_name=actor_name[:160],
        actor_role=actor_role,
        acted_by_user_id=acted_by_user_id,
        note=(note or "").strip() or None,
        metadata_json=metadata,
    )
    db.add(entry)
    return entry


def build_alert_recommendations(
    *,
    severity: str,
    species: str,
    affected_village: str,
    district: str,
    forest_range: str | None = None,
    risk_score: float | None = None,
    forecast_horizon_hours: int | None = None,
    supporting_evidence: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Build deterministic, explainable, strictly advisory recommendations.

    Never mutates patrol records or dispatches automated field/hardware actions.
    """
    ev = supporting_evidence or {}
    incidents_count = int(ev.get("historical_incidents_count", 0) or 0)
    severe_incidents = int(ev.get("severe_incidents_count", 0) or 0)
    confirmed_sightings = int(ev.get("confirmed_sightings_count", 0) or 0)
    provisional_sightings = int(ev.get("provisional_sightings_count", 0) or 0)
    nearby_villages = int(ev.get("nearby_villages_count", 0) or 0)
    nearest_village = str(ev.get("nearest_village_name") or affected_village or "nearby habitation")
    nearest_dist = ev.get("nearest_village_distance_km")
    range_label = forest_range or district or "responsible forest range"
    horizon_label = f"next {forecast_horizon_hours}h" if forecast_horizon_hours else "active window"
    norm_sev = "Medium" if severity == "Moderate" else severity
    priority = norm_sev if norm_sev in ("Critical", "High", "Medium", "Low") else "Medium"

    recommendations: list[dict[str, Any]] = []

    # 1. Verify recent wildlife sightings (especially when provisional or confirmed sightings exist)
    if provisional_sightings > 0 or confirmed_sightings > 0:
        sighting_detail = (
            f"{confirmed_sightings} confirmed and {provisional_sightings} provisional sightings"
            if provisional_sightings > 0
            else f"{confirmed_sightings} confirmed sightings"
        )
        recommendations.append(
            {
                "action_key": "verify_recent_sightings",
                "category": "verification",
                "title": "Verify recent wildlife sightings & camera evidence",
                "description": (
                    f"Review {sighting_detail} involving {species} near {nearest_village} "
                    f"before escalating field intervention. Provisional matches require human confirmation."
                ),
                "priority": "Critical" if priority == "Critical" else "High",
                "advisory_only": True,
                "auto_dispatched": False,
                "evidence_basis": f"Sightings ({sighting_detail})",
            }
        )

    # 2. Coordinate with responsible forest range
    recommendations.append(
        {
            "action_key": "coordinate_forest_range",
            "category": "coordination",
            "title": f"Coordinate with {range_label} range duty office",
            "description": (
                f"Share the {horizon_label} heuristic conflict risk summary "
                f"{f'(score {risk_score:.1f}/100) ' if risk_score is not None else ''}"
                f"with the {range_label} Range Forest Officer to confirm beat staffing and readiness."
            ),
            "priority": priority,
            "advisory_only": True,
            "auto_dispatched": False,
            "evidence_basis": f"Jurisdiction: {district}" + (f" / {forest_range}" if forest_range else ""),
        }
    )

    # 3. Recommend field inspection / patrol coverage (strictly advisory, no auto-dispatch)
    if priority in ("Critical", "High"):
        recommendations.append(
            {
                "action_key": "recommend_field_inspection_and_patrol",
                "category": "patrol_advisory",
                "title": "Recommend targeted field inspection & patrol coverage",
                "description": (
                    f"Advise an authorized supervisor to review patrol coverage along the {nearest_village} "
                    f"buffer corridor for the {horizon_label}. This is an advisory recommendation only; "
                    f"patrol teams must be scheduled manually in Patrol Operations."
                ),
                "priority": priority,
                "advisory_only": True,
                "auto_dispatched": False,
                "evidence_basis": (
                    f"Heuristic risk score {risk_score:.1f}/100"
                    if risk_score is not None
                    else f"Alert severity: {priority}"
                ),
            }
        )

    # 4. Community awareness advisory through authorized channels
    if priority in ("Critical", "High") or nearby_villages > 0:
        dist_note = f" (~{float(nearest_dist):.1f} km from zone center)" if nearest_dist is not None else ""
        recommendations.append(
            {
                "action_key": "inform_nearby_villages",
                "category": "community_advisory",
                "title": "Inform nearby villages through authorized forest channels",
                "description": (
                    f"Prepare precautionary awareness guidance for {nearest_village}{dist_note} "
                    f"via authorized village forest committees and beat guards (avoid dusk/dawn solitary movement). "
                    f"Communicate clearly as precautionary elevated risk, not a confirmed attack."
                ),
                "priority": "Critical" if priority == "Critical" else "High",
                "advisory_only": True,
                "auto_dispatched": False,
                "evidence_basis": f"{max(1, nearby_villages)} nearby settlement(s) evaluated",
            }
        )

    # 5. Review recent conflict incidents when incident history exists
    if incidents_count > 0:
        recommendations.append(
            {
                "action_key": "review_recent_conflict_incidents",
                "category": "incident_review",
                "title": "Review recent conflict incident history in corridor",
                "description": (
                    f"Inspect {incidents_count} historical conflict incident(s) "
                    f"({severe_incidents} high/critical severity) in this zone to identify recurring "
                    f"entry routes, crop windows, or fence vulnerabilities."
                ),
                "priority": "High" if severe_incidents > 0 else "Medium",
                "advisory_only": True,
                "auto_dispatched": False,
                "evidence_basis": f"{incidents_count} incidents ({severe_incidents} severe)",
            }
        )

    return recommendations


def get_notification_channel_status(settings: Settings | None = None) -> list[dict[str, Any]]:
    from app.services.whatsapp_cloud_service import get_whatsapp_provider_status

    cfg = settings or get_settings()
    wa_info = get_whatsapp_provider_status(cfg)

    sms_has_creds = bool(cfg.sms_api_url and cfg.sms_api_token)
    if not cfg.sms_provider_enabled:
        sms_status = "disabled"
        sms_detail = "SMS gateway is disabled (set SMS_PROVIDER_ENABLED=true and provider credentials to activate)."
    elif not sms_has_creds:
        sms_status = "configuration_required"
        sms_detail = "SMS is enabled but SMS_API_URL / SMS_API_TOKEN are not configured."
    else:
        sms_status = "ready"
        sms_detail = "External SMS webhook provider configured."

    return [
        {
            "channel": "in_app",
            "enabled": True,
            "configured": True,
            "status": "ready",
            "provider_name": "wicps_in_app_inbox",
            "detail": "In-app notifications are active and persisted for authorized WICPS officers.",
        },
        {
            "channel": "whatsapp",
            "enabled": bool(wa_info["enabled"]),
            "configured": bool(wa_info["configured"]),
            "status": str(wa_info["status"]),
            "provider_name": str(wa_info["provider_name"]),
            "detail": str(wa_info["detail"]),
        },
        {
            "channel": "sms",
            "enabled": bool(cfg.sms_provider_enabled),
            "configured": sms_has_creds,
            "status": sms_status,
            "provider_name": "sms_webhook" if sms_has_creds else "unconfigured",
            "detail": sms_detail,
        },
    ]


def _validate_external_provider_url(raw_url: str, settings: Settings) -> tuple[bool, str | None]:
    """SSRF-safe validation for outbound provider webhooks (HTTPS only, blocks loopback/private/metadata)."""
    try:
        parsed = urlparse(raw_url)
    except Exception:
        return False, "Invalid provider URL."
    if parsed.scheme != "https":
        return False, "External notification provider URL must use HTTPS."
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "::1", "169.254.169.254", "metadata.google.internal"}:
        return False, "External notification provider host is blocked."
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            return False, "Private or loopback IP addresses are not permitted for external notification providers."
    except ValueError:
        pass
    allowed = {h.strip().lower() for h in (settings.notification_allowed_hosts or "").split(",") if h.strip()}
    if allowed and host not in allowed:
        return False, f"Provider host '{host}' is not in NOTIFICATION_ALLOWED_HOSTS."
    return True, None


def _send_external_webhook(
    *,
    channel: str,
    url: str,
    token: str,
    from_number: str | None,
    officer: ForestOfficer,
    alert: Alert,
    settings: Settings,
) -> tuple[str, str | None, str]:
    ok, err = _validate_external_provider_url(url, settings)
    if not ok:
        return "failed", "invalid_provider_url", err or "Invalid provider URL."

    payload = {
        "channel": channel,
        "from": from_number,
        "recipient_badge": officer.badge_number,
        "recipient_name": officer.name,
        "alert_id": str(alert.id),
        "severity": alert.severity,
        "lifecycle_status": infer_lifecycle_status(alert),
        "title": alert.title,
        "message": alert.message,
        "species": alert.species,
        "affected_village": alert.affected_village,
        "district": alert.district,
        "advisory_only": True,
    }
    try:
        with httpx.Client(timeout=float(settings.notification_timeout_seconds)) as client:
            resp = client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            )
        if 200 <= resp.status_code < 300:
            return "delivered", None, f"{channel.upper()} provider accepted payload (HTTP {resp.status_code})."
        return (
            "failed",
            f"provider_http_{resp.status_code}",
            f"{channel.upper()} provider returned HTTP {resp.status_code}.",
        )
    except Exception as exc:
        logger.warning("External %s notification failed for alert %s: %s", channel, alert.id, exc)
        return "failed", "provider_network_error", f"{channel.upper()} delivery failed: {type(exc).__name__}."


def dispatch_alert_notifications(
    db: Session,
    *,
    alert: Alert,
    channels: list[str],
    principal: AuthenticatedPrincipal | None = None,
    officer_ids: list[uuid.UUID] | None = None,
    force_retry_failed: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Dispatch notifications safely to authorized recipients with per-(alert, recipient, channel) dedup."""
    cfg = settings or get_settings()
    if getattr(alert, "is_demo", False):
        return {
            "alert_id": alert.id,
            "dispatched_count": 0,
            "skipped_duplicates_count": 0,
            "failed_count": 0,
            "unconfigured_count": 0,
            "deliveries": [],
            "channel_status": get_notification_channel_status(cfg),
        }
    unique_channels: list[str] = []
    for ch in channels:
        norm = ch.strip().lower()
        if norm in {"in_app", "whatsapp", "sms"} and norm not in unique_channels:
            unique_channels.append(norm)
    if not unique_channels:
        unique_channels = ["in_app"]

    # Resolve authorized recipients (explicit active officers, assigned officer, or ranked on-duty officers)
    target_officers: list[tuple[ForestOfficer, str, float | None]] = []
    if officer_ids:
        officers = list(
            db.scalars(
                select(ForestOfficer).where(
                    ForestOfficer.id.in_(officer_ids),
                    ForestOfficer.notification_enabled.is_(True),
                )
            ).all()
        )
        for off in officers:
            target_officers.append((off, "explicit_selection", None))
    elif alert.assigned_officer_id:
        assigned = db.get(ForestOfficer, alert.assigned_officer_id)
        if assigned and assigned.notification_enabled:
            target_officers.append((assigned, "assigned_officer", None))
    if not target_officers:
        ranked = rank_officers_for_alert(
            db,
            latitude=alert.latitude,
            longitude=alert.longitude,
            district=alert.district,
            forest_range=alert.forest_range,
        )
        for off, basis, dist in ranked[:3]:
            if off.on_duty and off.notification_enabled:
                target_officers.append((off, basis, dist))

    created_deliveries: list[AlertDeliveryAttempt] = []
    dispatched_count = 0
    skipped_duplicates_count = 0
    failed_count = 0
    unconfigured_count = 0

    # If no ForestOfficer rows exist yet, still deliver an in_app notification to authorized active users
    # (or record a safe no-recipient delivery) without inventing fake officers.
    active_users: list[UserAccount] = []
    if not target_officers and "in_app" in unique_channels:
        active_users = list(
            db.scalars(
                select(UserAccount)
                .where(UserAccount.is_active.is_(True))
                .order_by(UserAccount.created_at.asc())
                .limit(3)
            ).all()
        )

    for channel in unique_channels:
        if target_officers:
            for officer, routing_basis, dist_km in target_officers:
                dedup_key = f"alert:{alert.id}:ch:{channel}:off:{officer.id}"
                existing = db.scalars(
                    select(AlertDeliveryAttempt)
                    .where(AlertDeliveryAttempt.dedup_key == dedup_key)
                    .order_by(desc(AlertDeliveryAttempt.attempt_number))
                ).first()

                if existing is not None:
                    if existing.status in {"delivered", "sent", "queued", "stub_recorded"}:
                        skipped_duplicates_count += 1
                        continue
                    if existing.status == "failed" and not force_retry_failed:
                        skipped_duplicates_count += 1
                        continue
                    if existing.status in {"disabled", "configuration_required", "opt_out"} and not force_retry_failed:
                        skipped_duplicates_count += 1
                        continue

                attempt_num = (existing.attempt_number + 1) if existing is not None else 1
                provider_name = "wicps_in_app_inbox"
                delivery_status = "delivered"
                error_code: str | None = None
                detail = ""

                if channel == "in_app":
                    provider_name = "wicps_in_app_inbox"
                    delivery_status = "delivered"
                    detail = (
                        f"In-app alert notification recorded for {officer.name} ({officer.role}) "
                        f"regarding {alert.severity} risk alert near {alert.affected_village}."
                    )
                    dispatched_count += 1
                elif channel == "whatsapp":
                    if not officer.whatsapp_opt_in:
                        provider_name = "whatsapp_opt_out"
                        delivery_status = "opt_out"
                        error_code = "recipient_not_opted_in"
                        detail = f"Officer {officer.name} has not opted in to WhatsApp notifications."
                    elif not cfg.whatsapp_provider_enabled:
                        provider_name = "unconfigured"
                        delivery_status = "disabled"
                        error_code = "provider_disabled"
                        detail = "WhatsApp notifications are disabled in system configuration."
                        unconfigured_count += 1
                    elif not (cfg.whatsapp_api_url and cfg.whatsapp_api_token):
                        provider_name = "unconfigured"
                        delivery_status = "configuration_required"
                        error_code = "missing_credentials"
                        detail = "WhatsApp provider credentials (WHATSAPP_API_URL / WHATSAPP_API_TOKEN) are not configured."
                        unconfigured_count += 1
                    else:
                        provider_name = "whatsapp_webhook"
                        delivery_status, error_code, detail = _send_external_webhook(
                            channel="whatsapp",
                            url=cfg.whatsapp_api_url,
                            token=cfg.whatsapp_api_token,
                            from_number=cfg.whatsapp_from_number,
                            officer=officer,
                            alert=alert,
                            settings=cfg,
                        )
                        if delivery_status == "delivered":
                            dispatched_count += 1
                        else:
                            failed_count += 1
                elif channel == "sms":
                    if not officer.sms_opt_in:
                        provider_name = "sms_opt_out"
                        delivery_status = "opt_out"
                        error_code = "recipient_not_opted_in"
                        detail = f"Officer {officer.name} has not opted in to SMS notifications."
                    elif not cfg.sms_provider_enabled:
                        provider_name = "unconfigured"
                        delivery_status = "disabled"
                        error_code = "provider_disabled"
                        detail = "SMS notifications are disabled in system configuration."
                        unconfigured_count += 1
                    elif not (cfg.sms_api_url and cfg.sms_api_token):
                        provider_name = "unconfigured"
                        delivery_status = "configuration_required"
                        error_code = "missing_credentials"
                        detail = "SMS provider credentials (SMS_API_URL / SMS_API_TOKEN) are not configured."
                        unconfigured_count += 1
                    else:
                        provider_name = "sms_webhook"
                        delivery_status, error_code, detail = _send_external_webhook(
                            channel="sms",
                            url=cfg.sms_api_url,
                            token=cfg.sms_api_token,
                            from_number=cfg.sms_from_number,
                            officer=officer,
                            alert=alert,
                            settings=cfg,
                        )
                        if delivery_status == "delivered":
                            dispatched_count += 1
                        else:
                            failed_count += 1

                attempt = AlertDeliveryAttempt(
                    alert_id=alert.id,
                    officer_id=officer.id,
                    officer_name=officer.name,
                    channel=channel,
                    provider_name=provider_name,
                    routing_basis=routing_basis,
                    distance_km=dist_km,
                    status=delivery_status,
                    attempt_number=attempt_num,
                    dedup_key=dedup_key,
                    error_code=error_code,
                    detail=detail,
                )
                db.add(attempt)
                created_deliveries.append(attempt)
        elif channel == "in_app" and active_users:
            for user in active_users:
                dedup_key = f"alert:{alert.id}:ch:in_app:usr:{user.id}"
                existing = db.scalars(
                    select(AlertDeliveryAttempt).where(AlertDeliveryAttempt.dedup_key == dedup_key)
                ).first()
                if existing is not None:
                    skipped_duplicates_count += 1
                    continue
                user_label = (
                    getattr(user, "display_name", None)
                    or getattr(user, "full_name", None)
                    or user.username
                )
                attempt = AlertDeliveryAttempt(
                    alert_id=alert.id,
                    officer_id=None,
                    recipient_user_id=user.id,
                    officer_name=user_label,
                    channel="in_app",
                    provider_name="wicps_in_app_inbox",
                    routing_basis="authorized_console_user",
                    distance_km=None,
                    status="delivered",
                    attempt_number=1,
                    dedup_key=dedup_key,
                    detail=f"In-app alert notification recorded for authorized user {user_label}.",
                )
                db.add(attempt)
                created_deliveries.append(attempt)
                dispatched_count += 1
        elif channel in {"whatsapp", "sms"}:
            # Record honest unconfigured/no-recipient state once per alert+channel
            dedup_key = f"alert:{alert.id}:ch:{channel}:none"
            existing = db.scalars(
                select(AlertDeliveryAttempt).where(AlertDeliveryAttempt.dedup_key == dedup_key)
            ).first()
            if existing is not None and not force_retry_failed:
                skipped_duplicates_count += 1
                continue
            enabled = cfg.whatsapp_provider_enabled if channel == "whatsapp" else cfg.sms_provider_enabled
            has_creds = (
                bool(cfg.whatsapp_api_url and cfg.whatsapp_api_token)
                if channel == "whatsapp"
                else bool(cfg.sms_api_url and cfg.sms_api_token)
            )
            delivery_status = "disabled" if not enabled else ("configuration_required" if not has_creds else "no_eligible_recipient")
            if delivery_status in {"disabled", "configuration_required"}:
                unconfigured_count += 1
            attempt = AlertDeliveryAttempt(
                alert_id=alert.id,
                officer_id=None,
                officer_name="No eligible on-duty officer",
                channel=channel,
                provider_name="unconfigured",
                routing_basis="no_eligible_recipient",
                distance_km=None,
                status=delivery_status,
                attempt_number=(existing.attempt_number + 1) if existing else 1,
                dedup_key=dedup_key,
                error_code=delivery_status,
                detail=f"{channel.upper()} delivery not sent ({delivery_status}).",
            )
            db.add(attempt)
            created_deliveries.append(attempt)

    if created_deliveries:
        record_alert_audit(
            db,
            alert=alert,
            action="notification_dispatched",
            principal=principal,
            from_status=infer_lifecycle_status(alert),
            to_status=infer_lifecycle_status(alert),
            note=(
                f"Notification dispatch across {', '.join(unique_channels)}: "
                f"{dispatched_count} delivered, {skipped_duplicates_count} deduplicated, "
                f"{unconfigured_count} disabled/unconfigured, {failed_count} failed."
            ),
            metadata={
                "channels": unique_channels,
                "dispatched_count": dispatched_count,
                "skipped_duplicates_count": skipped_duplicates_count,
                "unconfigured_count": unconfigured_count,
                "failed_count": failed_count,
            },
        )

    db.flush()
    return {
        "alert_id": alert.id,
        "dispatched_count": dispatched_count,
        "skipped_duplicates_count": skipped_duplicates_count,
        "failed_count": failed_count,
        "unconfigured_count": unconfigured_count,
        "deliveries": created_deliveries,
        "channel_status": get_notification_channel_status(cfg),
    }


def _extract_risk_zone_uuid(db: Session, zone_id: str) -> uuid.UUID | None:
    if not zone_id or not zone_id.startswith("rz:"):
        return None
    raw = zone_id[3:].strip()
    try:
        parsed = uuid.UUID(raw)
    except ValueError:
        return None
    return parsed if db.get(RiskZone, parsed) is not None else None


def generate_risk_alerts_from_forecast(
    db: Session,
    *,
    principal: AuthenticatedPrincipal | None,
    horizon_hours: int = 24,
    division: str | None = None,
    species: str | None = None,
    min_severity: str = "High",
    data_mode: str = "production",
    notify_channels: list[str] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Generate operational alerts for eligible High and Critical risk zones from Conflict Prediction.

    - Strictly refuses to generate operational alerts or send notifications in synthetic demo mode.
    - Handles unavailable/empty prediction data safely without fabricating alerts.
    - Deduplicates active (non-Resolved, non-Dismissed) alerts per underlying risk event.
    - Never represents predicted conflict risk as a confirmed wildlife attack.
    - Never auto-dispatches patrol teams.
    """
    if horizon_hours not in (24, 48, 72):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="horizon_hours must be one of 24, 48, or 72.",
        )

    normalized_mode = "demo" if str(data_mode or "").strip().lower() == "demo" else "production"
    if normalized_mode == "demo":
        return {
            "horizon_hours": horizon_hours,
            "prediction_timestamp": datetime.now(timezone.utc),
            "scoring_version": None,
            "evaluated_zones_count": 0,
            "eligible_zones_count": 0,
            "generated_count": 0,
            "skipped_duplicates_count": 0,
            "prediction_available": True,
            "advisory_notice": ADVISORY_NOTICE,
            "status_message": (
                "SYNTHETIC / DEMO MODE BLOCKED: Operational wildlife alerts and notifications "
                "cannot be generated from synthetic demonstration data."
            ),
            "generated_alerts": [],
            "skipped_zone_refs": [],
        }

    min_rank = SEVERITY_RANK.get(min_severity, 3)

    try:
        forecast = generate_conflict_forecast(
            db,
            horizon_hours=horizon_hours,
            division=division,
            species=species,
            include_overlays=False,
            data_mode="production",
        )
    except Exception as exc:
        logger.exception("Conflict forecast unavailable during alert generation: %s", exc)
        return {
            "horizon_hours": horizon_hours,
            "prediction_timestamp": None,
            "scoring_version": None,
            "evaluated_zones_count": 0,
            "eligible_zones_count": 0,
            "generated_count": 0,
            "skipped_duplicates_count": 0,
            "prediction_available": False,
            "advisory_notice": ADVISORY_NOTICE,
            "status_message": "Conflict prediction engine data is currently unavailable. No alerts were generated.",
            "generated_alerts": [],
            "skipped_zone_refs": [],
        }

    zones = forecast.get("risk_zones") or []
    prediction_ts = forecast.get("prediction_timestamp") or datetime.now(timezone.utc)
    scoring_version = forecast.get("scoring_version")

    if not zones:
        reason = forecast.get("empty_state_reason") or "No predicted risk zones available for the selected filters."
        return {
            "horizon_hours": horizon_hours,
            "prediction_timestamp": prediction_ts,
            "scoring_version": scoring_version,
            "evaluated_zones_count": 0,
            "eligible_zones_count": 0,
            "generated_count": 0,
            "skipped_duplicates_count": 0,
            "prediction_available": True,
            "advisory_notice": ADVISORY_NOTICE,
            "status_message": reason,
            "generated_alerts": [],
            "skipped_zone_refs": [],
        }

    readiness_info = forecast.get("data_readiness") or {}
    if readiness_info.get("high_critical_alerts_suppressed") or readiness_info.get("is_synthetic_demo"):
        suppression_msg = (
            readiness_info.get("warning_message")
            or "Production data readiness requirements are not yet satisfied; High/Critical risk alerts are suppressed."
        )
        return {
            "horizon_hours": horizon_hours,
            "prediction_timestamp": prediction_ts,
            "scoring_version": scoring_version,
            "evaluated_zones_count": len(zones),
            "eligible_zones_count": 0,
            "generated_count": 0,
            "skipped_duplicates_count": 0,
            "prediction_available": True,
            "advisory_notice": ADVISORY_NOTICE,
            "status_message": suppression_msg,
            "generated_alerts": [],
            "skipped_zone_refs": [],
        }

    eligible_zones = [
        z for z in zones if SEVERITY_RANK.get(str(z.get("risk_category") or "Low"), 1) >= min_rank
    ]

    generated_alerts: list[Alert] = []
    skipped_zone_refs: list[str] = []
    now = datetime.now(timezone.utc)
    use_postgis = is_postgres_backend(db)
    channels = notify_channels if notify_channels is not None else ["in_app"]

    for zone in eligible_zones:
        zone_ref = str(zone.get("zone_id") or "").strip()
        zone_name = str(zone.get("zone_name") or "Predicted Risk Zone").strip()
        severity = str(zone.get("risk_category") or "High").strip()
        if severity not in {"Critical", "High", "Medium", "Low"}:
            severity = "High"
        risk_score = float(zone.get("risk_score") or 0.0)
        dom_species = _normalize_species(zone.get("dominant_species"))
        zone_district = str(zone.get("district") or division or "Bandipur Division").strip()
        forest_range = (zone.get("forest_range") or "").strip() or None
        evidence = dict(zone.get("supporting_evidence") or {})
        contributing_factors = list(zone.get("contributing_factors") or [])
        nearest_village = str(evidence.get("nearest_village_name") or zone_name).strip()[:160]
        lat = float(zone.get("center_lat"))
        lng = float(zone.get("center_lng"))

        # Deterministic deduplication key per underlying risk zone + species + horizon
        dedup_key = f"pred:{zone_ref}:{horizon_hours}h:{_slugify(dom_species)}"[:180]

        existing_active = db.scalars(
            select(Alert).where(
                and_(
                    Alert.dedup_key == dedup_key,
                    Alert.lifecycle_status.notin_(list(TERMINAL_ALERT_STATES)),
                )
            )
        ).first()

        if existing_active is not None:
            skipped_zone_refs.append(zone_ref)
            continue

        risk_zone_uuid = _extract_risk_zone_uuid(db, zone_ref)
        village_uuid = resolve_village_id(db, None, nearest_village)

        evidence_payload: dict[str, Any] = {
            **evidence,
            "zone_id": zone_ref,
            "zone_name": zone_name,
            "zone_source": zone.get("zone_source"),
            "area_precision_note": zone.get("area_precision_note"),
            "provisional_only_capped": bool(zone.get("provisional_only_capped", False)),
            "is_heuristic_score": True,
            "calibrated_probability": None,
            "calibration_note": CALIBRATION_NOTE,
            "contributing_factors": contributing_factors,
            "data_freshness": (
                zone["data_freshness"].isoformat()
                if isinstance(zone.get("data_freshness"), datetime)
                else zone.get("data_freshness")
            ),
        }

        recommendations = build_alert_recommendations(
            severity=severity,
            species=dom_species,
            affected_village=nearest_village,
            district=zone_district,
            forest_range=forest_range,
            risk_score=risk_score,
            forecast_horizon_hours=horizon_hours,
            supporting_evidence=evidence_payload,
        )

        inc_cnt = int(evidence.get("historical_incidents_count", 0) or 0)
        conf_cnt = int(evidence.get("confirmed_sightings_count", 0) or 0)
        prov_cnt = int(evidence.get("provisional_sightings_count", 0) or 0)
        title = f"Predicted {severity} Conflict Risk ({horizon_hours}h): {dom_species} — {zone_name}"[:240]
        message = (
            f"Advisory predicted conflict risk for {zone_name} ({zone_district}"
            f"{f', {forest_range}' if forest_range else ''}) over the next {horizon_hours} hours. "
            f"Heuristic Risk Score: {risk_score:.1f}/100 ({severity}) — not a calibrated probability "
            f"or confirmed wildlife attack. Supporting evidence: {inc_cnt} historical incident(s), "
            f"{conf_cnt} confirmed sighting(s), {prov_cnt} provisional sighting(s); "
            f"nearest evaluated settlement: {nearest_village}."
        )
        risk_reason = (
            f"Conflict Prediction Engine ({scoring_version or 'heuristic'}) {horizon_hours}h horizon "
            f"heuristic score {risk_score:.1f}/100. {zone.get('area_precision_note') or ''}"
        ).strip()

        alert = Alert(
            title=title,
            message=message,
            severity=severity,
            species=dom_species,
            affected_village=nearest_village,
            village_id=village_uuid,
            district=zone_district,
            forest_range=forest_range,
            latitude=lat,
            longitude=lng,
            geom=make_point_geom(lat, lng, use_postgis),
            alert_time=now.strftime("%Y-%m-%d %H:%M UTC"),
            triggered_at=now,
            acknowledged=False,
            response_status="Pending Dispatch",
            lifecycle_status="New",
            source_type="conflict_prediction",
            risk_zone_id=risk_zone_uuid,
            prediction_zone_ref=zone_ref,
            risk_score=round(risk_score, 2),
            is_heuristic_score=True,
            forecast_horizon_hours=horizon_hours,
            prediction_timestamp=prediction_ts,
            scoring_version=scoring_version,
            supporting_evidence_json=evidence_payload,
            recommended_actions_json=recommendations,
            dedup_key=dedup_key,
            risk_reason=risk_reason,
            updated_by=principal.audit_label if principal else "WICPS Alert Decision Engine",
            is_demo=False,
        )
        db.add(alert)
        db.flush()

        record_alert_audit(
            db,
            alert=alert,
            action="generated_from_prediction",
            principal=principal,
            from_status=None,
            to_status="New",
            note=(
                f"Generated advisory {severity} risk alert from {horizon_hours}h conflict forecast "
                f"(heuristic score {risk_score:.1f}/100, zone {zone_ref})."
            ),
            metadata={
                "zone_ref": zone_ref,
                "risk_score": round(risk_score, 2),
                "horizon_hours": horizon_hours,
                "scoring_version": scoring_version,
            },
        )

        if channels:
            dispatch_alert_notifications(
                db,
                alert=alert,
                channels=channels,
                principal=principal,
                settings=settings,
            )

        generated_alerts.append(alert)

    db.commit()
    for item in generated_alerts:
        db.refresh(item)

    if generated_alerts:
        status_message = (
            f"Generated {len(generated_alerts)} new advisory risk alert(s) for the {horizon_hours}h horizon"
            + (
                f" ({len(skipped_zone_refs)} duplicate active alert(s) skipped)."
                if skipped_zone_refs
                else "."
            )
        )
    elif skipped_zone_refs:
        status_message = (
            f"All {len(skipped_zone_refs)} eligible {min_severity}+ risk zone(s) for the {horizon_hours}h "
            f"horizon already have active alerts. No duplicate alerts were created."
        )
    else:
        status_message = (
            f"Evaluated {len(zones)} risk zone(s) for the {horizon_hours}h horizon; "
            f"none met the {min_severity}+ severity threshold for alert generation."
        )

    return {
        "horizon_hours": horizon_hours,
        "prediction_timestamp": prediction_ts,
        "scoring_version": scoring_version,
        "evaluated_zones_count": len(zones),
        "eligible_zones_count": len(eligible_zones),
        "generated_count": len(generated_alerts),
        "skipped_duplicates_count": len(skipped_zone_refs),
        "prediction_available": True,
        "advisory_notice": ADVISORY_NOTICE,
        "status_message": status_message,
        "generated_alerts": generated_alerts,
        "skipped_zone_refs": skipped_zone_refs,
    }


def acknowledge_alert_lifecycle(
    db: Session,
    *,
    alert: Alert,
    principal: AuthenticatedPrincipal,
    note: str | None = None,
) -> Alert:
    current = infer_lifecycle_status(alert)
    if current == "Acknowledged":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Alert is already acknowledged.",
        )
    validate_lifecycle_transition(current, "Acknowledged")
    now = datetime.now(timezone.utc)
    alert.lifecycle_status = "Acknowledged"
    alert.acknowledged = True
    alert.acknowledged_by = principal.audit_label
    alert.acknowledged_at = now
    alert.updated_by = principal.audit_label

    record_alert_audit(
        db,
        alert=alert,
        action="acknowledged",
        principal=principal,
        from_status=current,
        to_status="Acknowledged",
        note=note or "Alert acknowledged by duty personnel.",
    )
    db.commit()
    db.refresh(alert)
    return alert


def assign_alert_to_officer(
    db: Session,
    *,
    alert: Alert,
    officer_id: uuid.UUID,
    principal: AuthenticatedPrincipal,
    note: str | None = None,
    notify_channels: list[str] | None = None,
    settings: Settings | None = None,
) -> tuple[Alert, dict[str, Any]]:
    officer = db.get(ForestOfficer, officer_id)
    if not officer:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Forest officer not found.",
        )

    current = infer_lifecycle_status(alert)
    validate_lifecycle_transition(current, "Assigned")

    now = datetime.now(timezone.utc)
    previous_officer = alert.assigned_officer
    alert.lifecycle_status = "Assigned"
    alert.assigned_officer_id = officer.id
    alert.assigned_officer = officer.name
    alert.assigned_at = now
    alert.assigned_by = principal.audit_label
    if not alert.acknowledged:
        alert.acknowledged = True
        alert.acknowledged_by = principal.audit_label
        alert.acknowledged_at = now
    if not alert.forest_range and officer.forest_range:
        alert.forest_range = officer.forest_range
    alert.updated_by = principal.audit_label

    action_name = "reassigned" if previous_officer and previous_officer != officer.name else "assigned"
    record_alert_audit(
        db,
        alert=alert,
        action=action_name,
        principal=principal,
        from_status=current,
        to_status="Assigned",
        note=note or f"Assigned alert to {officer.name} ({officer.role}, {officer.forest_range}).",
        metadata={
            "officer_id": str(officer.id),
            "officer_name": officer.name,
            "officer_badge": officer.badge_number,
            "previous_officer": previous_officer,
        },
    )

    dispatch_result = dispatch_alert_notifications(
        db,
        alert=alert,
        channels=notify_channels or ["in_app"],
        principal=principal,
        officer_ids=[officer.id],
        settings=settings,
    )

    db.commit()
    db.refresh(alert)
    return alert, dispatch_result


def transition_alert_lifecycle(
    db: Session,
    *,
    alert: Alert,
    target_status: str,
    principal: AuthenticatedPrincipal,
    note: str | None = None,
    response_status: str | None = None,
) -> Alert:
    current = infer_lifecycle_status(alert)
    if target_status == "Assigned":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Use POST /alerts/{alert_id}/assign with an officer_id to assign an alert.",
        )
    if target_status == "Dismissed" and "reviewer" not in principal.effective_roles:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only reviewers or administrators may dismiss alerts.",
        )

    validate_lifecycle_transition(current, target_status)

    now = datetime.now(timezone.utc)
    alert.lifecycle_status = target_status
    alert.updated_by = principal.audit_label

    if target_status in {"Acknowledged", "In Progress", "Resolved", "Dismissed"} and not alert.acknowledged:
        alert.acknowledged = True
        alert.acknowledged_by = principal.audit_label
        alert.acknowledged_at = now

    if target_status in {"Resolved", "Dismissed"}:
        alert.resolved_at = now
        alert.resolved_by = principal.audit_label
        if note:
            alert.resolution_notes = note.strip()

    _sync_legacy_response_status(alert, target_status, explicit_response=response_status)

    action_map = {
        "Acknowledged": "acknowledged",
        "In Progress": "in_progress",
        "Resolved": "resolved",
        "Dismissed": "dismissed",
    }
    record_alert_audit(
        db,
        alert=alert,
        action=action_map.get(target_status, "status_changed"),
        principal=principal,
        from_status=current,
        to_status=target_status,
        note=note or f"Alert lifecycle moved from {current} to {target_status}.",
        metadata={"response_status": alert.response_status},
    )

    db.commit()
    db.refresh(alert)
    return alert


def get_alert_detail_bundle(
    db: Session,
    *,
    alert: Alert,
    settings: Settings | None = None,
) -> dict[str, Any]:
    current = infer_lifecycle_status(alert)
    recommendations = alert.recommended_actions_json or build_alert_recommendations(
        severity=alert.severity,
        species=alert.species,
        affected_village=alert.affected_village,
        district=alert.district,
        forest_range=alert.forest_range,
        risk_score=alert.risk_score,
        forecast_horizon_hours=alert.forecast_horizon_hours,
        supporting_evidence=alert.supporting_evidence_json,
    )
    audit_logs = list(
        db.scalars(
            select(AlertAuditLog)
            .where(AlertAuditLog.alert_id == alert.id)
            .order_by(desc(AlertAuditLog.created_at))
        ).all()
    )
    deliveries = list(
        db.scalars(
            select(AlertDeliveryAttempt)
            .where(AlertDeliveryAttempt.alert_id == alert.id)
            .order_by(desc(AlertDeliveryAttempt.attempted_at))
        ).all()
    )
    return {
        "alert": alert,
        "allowed_transitions": get_allowed_transitions(current),
        "recommendations": recommendations,
        "advisory_notice": ADVISORY_NOTICE,
        "audit_logs": audit_logs,
        "deliveries": deliveries,
        "channel_status": get_notification_channel_status(settings),
    }


def compute_alert_summary(
    db: Session,
    *,
    division: str | None = None,
    forest_range: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    stmt = select(Alert)
    if division and division != "All Divisions":
        term = f"%{division.strip()}%"
        stmt = stmt.where(Alert.district.ilike(term))
    if forest_range and forest_range != "All":
        stmt = stmt.where(Alert.forest_range.ilike(f"%{forest_range.strip()}%"))

    alerts = list(db.scalars(stmt).all())
    by_lifecycle: dict[str, int] = {state: 0 for state in ALERT_LIFECYCLE_STATES}
    by_source: dict[str, int] = {}
    critical_count = 0
    high_count = 0
    medium_count = 0
    low_count = 0
    active_count = 0
    unassigned_active_count = 0
    prediction_generated_count = 0

    for item in alerts:
        state = infer_lifecycle_status(item)
        by_lifecycle[state] = by_lifecycle.get(state, 0) + 1
        src = item.source_type or "manual"
        by_source[src] = by_source.get(src, 0) + 1
        if src == "conflict_prediction":
            prediction_generated_count += 1
        if state not in TERMINAL_ALERT_STATES:
            active_count += 1
            if not item.assigned_officer_id and not (item.assigned_officer or "").strip():
                unassigned_active_count += 1

        sev = (item.severity or "").strip()
        if sev == "Critical":
            critical_count += 1
        elif sev == "High":
            high_count += 1
        elif sev in {"Medium", "Moderate"}:
            medium_count += 1
        else:
            low_count += 1

    unread_in_app = int(
        db.scalar(
            select(func.count(AlertDeliveryAttempt.id)).where(
                AlertDeliveryAttempt.channel == "in_app",
                AlertDeliveryAttempt.status == "delivered",
                AlertDeliveryAttempt.read_at.is_(None),
            )
        )
        or 0
    )

    return {
        "total": len(alerts),
        "active_count": active_count,
        "critical_count": critical_count,
        "high_count": high_count,
        "medium_count": medium_count,
        "low_count": low_count,
        "by_lifecycle_status": by_lifecycle,
        "by_source_type": by_source,
        "prediction_generated_count": prediction_generated_count,
        "unassigned_active_count": unassigned_active_count,
        "unread_in_app_notifications": unread_in_app,
        "channel_status": get_notification_channel_status(settings),
    }


def create_night_watch_alert(
    db: Session,
    *,
    night_watch_event_id: uuid.UUID,
    event_category: str,
    species: str | None,
    severity: str,
    risk_score: float,
    scoring_version: str,
    event_timestamp: datetime,
    latitude: float,
    longitude: float,
    affected_village: str,
    village_id: uuid.UUID | None,
    district: str,
    forest_range: str | None,
    risk_zone_id: uuid.UUID | None,
    zone_name: str | None,
    animal_identity_id: uuid.UUID | None,
    animal_detection_id: uuid.UUID | None,
    evidence_ref: str | None,
    event_fingerprint: str,
    decision_explanation: str,
    supporting_evidence: dict[str, Any],
    risk_factors: list[dict[str, Any]],
    schedule_context: dict[str, Any],
    assigned_officer_ids: list[str] | None = None,
    principal: AuthenticatedPrincipal | None = None,
    settings: Settings | None = None,
) -> tuple[Alert, bool, dict[str, Any]]:
    """Extend the unified WICPS Alert Decision Engine for Night Watch emergency alerts.

    Guarantees:
    - Idempotent creation keyed on ``nw:{event_fingerprint}`` (never duplicates alerts).
    - Persists into existing ``alerts`` and ``alert_audit_logs`` tables (no parallel engine).
    - Produces a structured, notification-ready payload for Part 2 WhatsApp/SMS/escalation
      WITHOUT dispatching external WhatsApp or SMS messages in Part 1.
    - Advisory recommendations never auto-dispatch patrols or emergency hardware.

    Returns ``(alert, created_new, notification_payload)``.
    """
    dedup_key = f"nw:{event_fingerprint}"[:180]
    ext_key = f"nw:{event_fingerprint}"[:160]

    existing = db.scalars(
        select(Alert).where(
            (Alert.external_ref_key == ext_key) | (Alert.dedup_key == dedup_key)
        )
    ).first()
    if existing is not None:
        existing_payload = (existing.supporting_evidence_json or {}).get("notification_payload") or {}
        return existing, False, existing_payload

    norm_sev = severity if severity in {"Critical", "High", "Medium", "Low"} else "High"
    display_species = (
        _normalize_species(species)
        if species and species.strip()
        else event_category.replace("_", " ").title()[:64]
    )
    resolved_village_id = village_id or resolve_village_id(db, None, affected_village, zone_name)
    ev_ts_utc = (
        event_timestamp.astimezone(timezone.utc)
        if event_timestamp.tzinfo is not None
        else event_timestamp.replace(tzinfo=timezone.utc)
    )

    # Resolve target officers (zone-assigned first, else ranked on-duty officers) for Part 2 payload
    recipient_officers: list[dict[str, Any]] = []
    if assigned_officer_ids:
        valid_uuids: list[uuid.UUID] = []
        for raw_oid in assigned_officer_ids:
            try:
                valid_uuids.append(uuid.UUID(str(raw_oid)))
            except ValueError:
                continue
        if valid_uuids:
            for off in db.scalars(
                select(ForestOfficer).where(
                    ForestOfficer.id.in_(valid_uuids),
                    ForestOfficer.notification_enabled.is_(True),
                )
            ).all():
                recipient_officers.append(
                    {
                        "officer_id": str(off.id),
                        "name": off.name,
                        "badge_number": off.badge_number,
                        "role": off.role,
                        "forest_range": off.forest_range,
                        "routing_basis": "zone_assigned_officer",
                        "whatsapp_opt_in": bool(off.whatsapp_opt_in),
                        "sms_opt_in": bool(off.sms_opt_in),
                    }
                )
    if not recipient_officers:
        ranked = rank_officers_for_alert(
            db,
            latitude=latitude,
            longitude=longitude,
            district=district,
            forest_range=forest_range,
        )
        for off, basis, dist_km in ranked[:3]:
            if off.on_duty and off.notification_enabled:
                recipient_officers.append(
                    {
                        "officer_id": str(off.id),
                        "name": off.name,
                        "badge_number": off.badge_number,
                        "role": off.role,
                        "forest_range": off.forest_range,
                        "routing_basis": basis,
                        "distance_km": round(dist_km, 2) if dist_km is not None else None,
                        "whatsapp_opt_in": bool(off.whatsapp_opt_in),
                        "sms_opt_in": bool(off.sms_opt_in),
                    }
                )

    loc_label = zone_name or affected_village
    cat_readable = event_category.replace("_", " ").title()
    title = f"Night Watch {norm_sev}: {cat_readable} — {loc_label}"[:240]
    message = (
        f"Night Watch alert triggered during restricted monitoring hours for {cat_readable}"
        f"{f' ({display_species})' if species else ''} at {loc_label} "
        f"({district}{f', {forest_range}' if forest_range else ''}). "
        f"Occurred at {ev_ts_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}. "
        f"{decision_explanation}"
    )

    notification_payload: dict[str, Any] = {
        "schema_version": "night_watch_notification_v1",
        "night_watch_event_id": str(night_watch_event_id),
        "severity": norm_sev,
        "priority": SEVERITY_RANK.get(norm_sev, 2),
        "event_category": event_category,
        "species": display_species,
        "risk_score": round(float(risk_score), 2),
        "scoring_version": scoring_version,
        "is_heuristic_score": True,
        "event_timestamp_utc": ev_ts_utc.isoformat(),
        "event_local_iso": schedule_context.get("event_local_iso"),
        "timezone": schedule_context.get("timezone_name"),
        "location": {
            "zone_id": str(risk_zone_id) if risk_zone_id else None,
            "zone_name": zone_name,
            "affected_village": affected_village,
            "district": district,
            "forest_range": forest_range,
            "latitude": round(float(latitude), 6),
            "longitude": round(float(longitude), 6),
        },
        "evidence_ref": evidence_ref,
        "summary": title,
        "explanation": decision_explanation,
        "recipients": recipient_officers,
        "channels_eligible": ["in_app", "whatsapp", "sms"],
        "dispatch_status": "notification_ready_part2_pending",
        "advisory_only": True,
    }

    evidence_payload: dict[str, Any] = {
        **supporting_evidence,
        "night_watch_event_id": str(night_watch_event_id),
        "event_category": event_category,
        "event_fingerprint": event_fingerprint,
        "schedule_context": schedule_context,
        "risk_factors": risk_factors,
        "notification_ready": True,
        "notification_payload": notification_payload,
        "is_heuristic_score": True,
        "calibrated_probability": None,
    }

    recommendations = build_alert_recommendations(
        severity=norm_sev,
        species=display_species,
        affected_village=affected_village,
        district=district,
        forest_range=forest_range,
        risk_score=risk_score,
        supporting_evidence=evidence_payload,
    )

    candidate_image_url = evidence_ref
    if not (
        candidate_image_url
        and (
            candidate_image_url.startswith("/")
            or candidate_image_url.lower().startswith(("http://", "https://"))
        )
    ):
        fallback_snap = supporting_evidence.get("snapshot_url")
        if isinstance(fallback_snap, str) and (
            fallback_snap.startswith("/")
            or fallback_snap.lower().startswith(("http://", "https://"))
        ):
            candidate_image_url = fallback_snap
        else:
            candidate_image_url = None
    resolved_image_url = candidate_image_url[:512] if candidate_image_url else None

    use_postgis = is_postgres_backend(db)
    alert = Alert(
        title=title,
        message=message,
        severity=norm_sev,
        species=display_species[:64],
        affected_village=affected_village[:160],
        village_id=resolved_village_id,
        district=district[:120],
        forest_range=forest_range[:120] if forest_range else None,
        latitude=float(latitude),
        longitude=float(longitude),
        geom=make_point_geom(float(latitude), float(longitude), use_postgis),
        alert_time=ev_ts_utc.strftime("%Y-%m-%d %H:%M UTC"),
        triggered_at=ev_ts_utc,
        acknowledged=False,
        response_status="Pending Dispatch",
        lifecycle_status="New",
        source_type="night_watch",
        risk_zone_id=risk_zone_id,
        animal_identity_id=animal_identity_id,
        animal_detection_id=animal_detection_id,
        image_url=resolved_image_url,
        risk_score=round(float(risk_score), 2),
        is_heuristic_score=True,
        scoring_version=scoring_version,
        supporting_evidence_json=evidence_payload,
        recommended_actions_json=recommendations,
        dedup_key=dedup_key,
        external_ref_key=ext_key,
        risk_reason=decision_explanation,
        updated_by=principal.audit_label if principal else "WICPS Night Watch Engine",
        is_demo=False,
    )
    db.add(alert)
    db.flush()

    notification_payload["alert_id"] = str(alert.id)

    record_alert_audit(
        db,
        alert=alert,
        action="generated_from_night_watch",
        principal=principal,
        actor_fallback="WICPS Night Watch Engine",
        from_status=None,
        to_status="New",
        note=(
            f"Night Watch created {norm_sev} alert for {event_category} "
            f"(heuristic score {risk_score:.1f}/100, schedule='{schedule_context.get('matched_schedule_name')}')."
        ),
        metadata={
            "night_watch_event_id": str(night_watch_event_id),
            "event_category": event_category,
            "event_fingerprint": event_fingerprint,
            "risk_score": round(float(risk_score), 2),
            "scoring_version": scoring_version,
            "notification_ready": True,
        },
    )

    # Update active alert counter on RiskZone if linked
    if risk_zone_id is not None:
        rz = db.get(RiskZone, risk_zone_id)
        if rz is not None:
            rz.active_alert_count = int(rz.active_alert_count or 0) + 1

    # Record in-app inbox entry ONLY (no WhatsApp/SMS dispatch in Part 1)
    dispatch_alert_notifications(
        db,
        alert=alert,
        channels=["in_app"],
        principal=principal,
        settings=settings,
    )

    db.flush()
    return alert, True, notification_payload

