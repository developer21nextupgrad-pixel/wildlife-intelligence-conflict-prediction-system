"""Pure-Python stdlib core logic for WICPS Night Watch Part 2:
- Official Meta WhatsApp Cloud API phone validation, template payload building,
  role-based GPS coordinate redaction, webhook signature verification & parsing.
- Provider-honest notification delivery state machine (PENDING/PROCESSING/SENT/
  DELIVERED/READ/RETRYING/FAILED/CANCELLED), failure classification, and bounded
  exponential backoff retry scheduling.
- Intelligent Escalation Engine policy matching, timeout evaluation, inactive-officer
  skipping, stop-on-acknowledgement, and concurrency-safe idempotency keys.

Zero third-party dependencies so every invariant can be deterministically unit-tested.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import ipaddress
import re
from typing import Any
from urllib.parse import urlparse


# ---------------------------------------------------------------------------
# Provider-Honest Delivery States (SENT != DELIVERED != READ)
# ---------------------------------------------------------------------------

DELIVERY_STATUS_PENDING = "PENDING"
DELIVERY_STATUS_PROCESSING = "PROCESSING"
DELIVERY_STATUS_SENT = "SENT"
DELIVERY_STATUS_DELIVERED = "DELIVERED"
DELIVERY_STATUS_READ = "READ"
DELIVERY_STATUS_RETRYING = "RETRYING"
DELIVERY_STATUS_FAILED = "FAILED"
DELIVERY_STATUS_CANCELLED = "CANCELLED"

ALL_DELIVERY_STATUSES: frozenset[str] = frozenset(
    {
        DELIVERY_STATUS_PENDING,
        DELIVERY_STATUS_PROCESSING,
        DELIVERY_STATUS_SENT,
        DELIVERY_STATUS_DELIVERED,
        DELIVERY_STATUS_READ,
        DELIVERY_STATUS_RETRYING,
        DELIVERY_STATUS_FAILED,
        DELIVERY_STATUS_CANCELLED,
    }
)

# Monotonic progression rank for Meta WhatsApp status webhooks
_WEBHOOK_STATUS_RANK: dict[str, int] = {
    DELIVERY_STATUS_PENDING: 0,
    DELIVERY_STATUS_PROCESSING: 1,
    DELIVERY_STATUS_RETRYING: 1,
    DELIVERY_STATUS_SENT: 2,
    DELIVERY_STATUS_DELIVERED: 3,
    DELIVERY_STATUS_READ: 4,
}

# Meta Cloud API status string -> WICPS canonical delivery status
_META_STATUS_MAP: dict[str, str] = {
    "sent": DELIVERY_STATUS_SENT,
    "delivered": DELIVERY_STATUS_DELIVERED,
    "read": DELIVERY_STATUS_READ,
    "failed": DELIVERY_STATUS_FAILED,
}

# Roles allowed to receive exact coordinates in WhatsApp messages IF explicitly enabled
COORDINATE_AUTHORIZED_OFFICER_ROLES: frozenset[str] = frozenset(
    {
        "range forest officer",
        "deputy conservator",
        "conservator",
        "assistant conservator",
        "rrt commander",
        "rrt lead",
        "rapid response",
        "supervisor",
        "admin",
        "division administrator",
    }
)

SEVERITY_RANK: dict[str, int] = {
    "Low": 1,
    "Medium": 2,
    "Moderate": 2,
    "High": 3,
    "Critical": 4,
}

_E164_RE = re.compile(r"^\+?[1-9]\d{7,14}$")
_API_VERSION_RE = re.compile(r"^v\d+\.\d+$")
_PHONE_ID_RE = re.compile(r"^\d{6,32}$")


# ---------------------------------------------------------------------------
# Phone Validation, Masking & Safe Redaction
# ---------------------------------------------------------------------------


def normalize_e164_phone(raw_phone: str | None) -> tuple[bool, str | None, str | None]:
    """Validate an E.164 phone number and return ``(ok, meta_digits, error_reason)``.

    Meta WhatsApp Cloud API expects numeric country-code + subscriber number without leading ``+``
    (e.g., ``+919876543210`` -> ``919876543210``).
    """
    if not raw_phone or not isinstance(raw_phone, str):
        return False, None, "Recipient WhatsApp phone number is missing."
    cleaned = re.sub(r"[\s\-()]+", "", raw_phone.strip())
    if not _E164_RE.match(cleaned):
        return (
            False,
            None,
            "Phone number must be valid E.164 format (8-15 digits with country code, e.g. +919876543210).",
        )
    digits = cleaned[1:] if cleaned.startswith("+") else cleaned
    return True, digits, None


def mask_phone_number(raw_phone: str | None) -> str | None:
    """Return a privacy-safe masked representation (e.g., '******3210') for logs & API responses."""
    if not raw_phone:
        return None
    digits = re.sub(r"\D+", "", str(raw_phone))
    if len(digits) < 4:
        return "****"
    return f"{'*' * max(4, len(digits) - 4)}{digits[-4:]}"


def sanitize_secret_text(text: str | None, secrets_to_redact: tuple[str | None, ...] = ()) -> str:
    """Ensure bearer tokens or app secrets never leak into logs, details, or audit tables."""
    if not text:
        return ""
    out = str(text)
    for secret in secrets_to_redact:
        if secret and len(secret) >= 6:
            out = out.replace(secret, "[REDACTED]")
    out = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._\-~+/=]+", r"\1[REDACTED]", out)
    out = re.sub(r"(?i)(access_token=)[^&\s]+", r"\1[REDACTED]", out)
    return out[:1000]


def validate_meta_graph_url(
    raw_url: str,
    *,
    allowed_hosts_csv: str = "",
) -> tuple[bool, str | None]:
    """SSRF-safe validation for outbound Meta Graph API / notification URLs (HTTPS only)."""
    try:
        parsed = urlparse(raw_url)
    except Exception:
        return False, "Invalid WhatsApp API URL."
    if parsed.scheme != "https":
        return False, "WhatsApp Cloud API URL must use HTTPS."
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {
        "localhost",
        "127.0.0.1",
        "::1",
        "0.0.0.0",
        "169.254.169.254",
        "metadata.google.internal",
    }:
        return False, "Blocked loopback or metadata host for WhatsApp Cloud API."
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_reserved:
            return False, "Private or loopback IP addresses are disallowed for WhatsApp Cloud API."
    except ValueError:
        pass
    allowed = {h.strip().lower() for h in (allowed_hosts_csv or "").split(",") if h.strip()}
    if allowed and host not in allowed:
        return False, f"Provider host '{host}' is not in NOTIFICATION_ALLOWED_HOSTS."
    return True, None


def build_meta_messages_endpoint(
    *,
    graph_base_url: str,
    api_version: str,
    phone_number_id: str,
) -> tuple[bool, str | None, str | None]:
    """Construct the official Meta WhatsApp Cloud API messages URL safely."""
    version = (api_version or "v21.0").strip()
    if not _API_VERSION_RE.match(version):
        return False, None, "Invalid WHATSAPP_API_VERSION (expected format like 'v21.0')."
    pid = (phone_number_id or "").strip()
    if not _PHONE_ID_RE.match(pid):
        return False, None, "Invalid WHATSAPP_PHONE_NUMBER_ID (expected numeric Meta phone number ID)."
    base = (graph_base_url or "https://graph.facebook.com").strip().rstrip("/")
    return True, f"{base}/{version}/{pid}/messages", None


# ---------------------------------------------------------------------------
# Role-Based Coordinate Redaction & Meta Template Payload Builder
# ---------------------------------------------------------------------------


def is_officer_authorized_for_exact_coords(
    officer_role: str | None,
    *,
    include_exact_coords_setting: bool = False,
) -> bool:
    """Never include exact wildlife GPS coordinates unless explicitly enabled AND role is authorized."""
    if not include_exact_coords_setting:
        return False
    norm_role = (officer_role or "").strip().lower()
    if not norm_role:
        return False
    return any(allowed in norm_role for allowed in COORDINATE_AUTHORIZED_OFFICER_ROLES)


def format_safe_location_label(
    *,
    zone_name: str | None,
    affected_village: str | None,
    forest_range: str | None,
    district: str | None,
    latitude: float | None = None,
    longitude: float | None = None,
    officer_role: str | None = None,
    include_exact_coords_setting: bool = False,
) -> str:
    """Format alert location for WhatsApp templates with strict coordinate redaction by default."""
    parts = [p.strip() for p in (zone_name, affected_village, forest_range, district) if p and p.strip()]
    dedup_parts: list[str] = []
    for p in parts:
        if p not in dedup_parts:
            dedup_parts.append(p)
    label = ", ".join(dedup_parts[:3]) if dedup_parts else "Restricted Night Watch Zone"
    if (
        latitude is not None
        and longitude is not None
        and is_officer_authorized_for_exact_coords(
            officer_role, include_exact_coords_setting=include_exact_coords_setting
        )
    ):
        label = f"{label} ({latitude:.4f}, {longitude:.4f})"
    return label[:160]


def build_meta_whatsapp_template_payload(
    *,
    recipient_phone_digits: str,
    template_name: str,
    template_language: str,
    severity: str,
    species: str,
    location_label: str,
    event_time_label: str,
    alert_short_id: str,
    escalation_level: int = 0,
    dashboard_url: str | None = None,
) -> dict[str, Any]:
    """Build an official Meta WhatsApp Cloud API approved template message payload.

    Template body parameters (ordered):
      1. Severity + Escalation tag (e.g. 'CRITICAL' or 'CRITICAL (Escalation L1)')
      2. Species / Event Category
      3. Safe Location Label (coordinate-redacted unless explicitly authorized)
      4. Event Timestamp
      5. Alert Reference + WICPS Console Link / Action Instruction
    """
    sev_label = (severity or "HIGH").upper()
    if escalation_level > 0:
        sev_label = f"{sev_label} (Escalation L{escalation_level})"

    action_ref = f"Ref #{alert_short_id}"
    if dashboard_url and dashboard_url.startswith(("https://", "http://")):
        action_ref = f"{action_ref} | Console: {dashboard_url}"

    body_params = [
        {"type": "text", "text": sev_label[:80]},
        {"type": "text", "text": (species or "Wildlife Activity")[:80]},
        {"type": "text", "text": location_label[:160]},
        {"type": "text", "text": (event_time_label or "Now")[:64]},
        {"type": "text", "text": action_ref[:180]},
    ]

    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": recipient_phone_digits,
        "type": "template",
        "template": {
            "name": (template_name or "wicps_night_watch_alert").strip(),
            "language": {"code": (template_language or "en_US").strip()},
            "components": [
                {
                    "type": "body",
                    "parameters": body_params,
                }
            ],
        },
    }


# ---------------------------------------------------------------------------
# Meta Webhook Verification, Signature Validation & Status Parsing
# ---------------------------------------------------------------------------


def verify_meta_webhook_challenge(
    *,
    hub_mode: str | None,
    hub_verify_token: str | None,
    hub_challenge: str | None,
    expected_verify_token: str | None,
) -> tuple[bool, str | None, str | None]:
    """Verify Meta webhook GET challenge using constant-time token comparison."""
    if not expected_verify_token:
        return False, None, "WhatsApp webhook verify token is not configured."
    if (hub_mode or "").strip() != "subscribe":
        return False, None, "Invalid hub.mode (expected 'subscribe')."
    if not hub_verify_token or not hmac.compare_digest(
        hub_verify_token.strip(), expected_verify_token.strip()
    ):
        return False, None, "Invalid hub.verify_token."
    if not hub_challenge:
        return False, None, "Missing hub.challenge."
    return True, hub_challenge, None


def compute_meta_signature(raw_body: bytes, app_secret: str) -> str:
    digest = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_meta_webhook_signature(
    *,
    raw_body: bytes,
    signature_header: str | None,
    app_secret: str | None,
) -> tuple[bool, str | None]:
    """Verify Meta ``X-Hub-Signature-256`` header using constant-time HMAC-SHA256 comparison."""
    if not app_secret:
        return False, "WHATSAPP_APP_SECRET is not configured; refusing unverified webhook."
    if not signature_header or not signature_header.startswith("sha256="):
        return False, "Missing or malformed X-Hub-Signature-256 header."
    expected = compute_meta_signature(raw_body, app_secret)
    if not hmac.compare_digest(signature_header.strip().lower(), expected.lower()):
        return False, "Invalid X-Hub-Signature-256 signature."
    return True, None


@dataclass(frozen=True)
class ParsedWhatsAppStatusUpdate:
    dedup_key: str
    provider_message_id: str
    provider_status: str
    canonical_status: str
    recipient_masked: str | None
    status_timestamp: datetime | None
    error_code: str | None
    error_title: str | None
    sanitized_status: dict[str, Any]


def extract_meta_webhook_status_updates(payload: Any) -> list[ParsedWhatsAppStatusUpdate]:
    """Extract normalized delivery status callbacks from Meta WhatsApp Cloud API webhook JSON."""
    if not isinstance(payload, dict):
        return []
    updates: list[ParsedWhatsAppStatusUpdate] = []
    entries = payload.get("entry")
    if not isinstance(entries, list):
        return updates

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        changes = entry.get("changes")
        if not isinstance(changes, list):
            continue
        for change in changes:
            if not isinstance(change, dict):
                continue
            value = change.get("value")
            if not isinstance(value, dict):
                continue
            statuses = value.get("statuses")
            if not isinstance(statuses, list):
                continue
            for st in statuses:
                if not isinstance(st, dict):
                    continue
                msg_id = str(st.get("id") or "").strip()
                raw_status = str(st.get("status") or "").strip().lower()
                if not msg_id or raw_status not in _META_STATUS_MAP:
                    continue
                canonical = _META_STATUS_MAP[raw_status]
                raw_ts = str(st.get("timestamp") or "").strip()
                parsed_ts: datetime | None = None
                if raw_ts.isdigit():
                    try:
                        parsed_ts = datetime.fromtimestamp(int(raw_ts), tz=timezone.utc)
                    except (OverflowError, OSError, ValueError):
                        parsed_ts = None

                error_code: str | None = None
                error_title: str | None = None
                errors = st.get("errors")
                if isinstance(errors, list) and errors and isinstance(errors[0], dict):
                    first_err = errors[0]
                    if first_err.get("code") is not None:
                        error_code = str(first_err.get("code"))[:64]
                    if first_err.get("title"):
                        error_title = str(first_err.get("title"))[:240]

                recipient_masked = mask_phone_number(st.get("recipient_id"))
                dedup_src = f"{msg_id}|{raw_status}|{raw_ts}|{error_code or ''}"
                dedup_key = f"wa-wh:{hashlib.sha256(dedup_src.encode('utf-8')).hexdigest()[:40]}"

                sanitized = {
                    "id": msg_id,
                    "status": raw_status,
                    "timestamp": raw_ts or None,
                    "recipient_masked": recipient_masked,
                    "error_code": error_code,
                    "error_title": error_title,
                }
                updates.append(
                    ParsedWhatsAppStatusUpdate(
                        dedup_key=dedup_key,
                        provider_message_id=msg_id,
                        provider_status=raw_status,
                        canonical_status=canonical,
                        recipient_masked=recipient_masked,
                        status_timestamp=parsed_ts,
                        error_code=error_code,
                        error_title=error_title,
                        sanitized_status=sanitized,
                    )
                )
    return updates


def should_apply_webhook_status(current_status: str | None, incoming_canonical: str) -> bool:
    """Enforce monotonic status progression so stale/out-of-order webhooks never downgrade states."""
    curr = (current_status or "").strip().upper()
    inc = (incoming_canonical or "").strip().upper()
    if inc not in ALL_DELIVERY_STATUSES:
        return False
    if curr == DELIVERY_STATUS_CANCELLED:
        return False
    if curr == inc:
        return False
    if inc == DELIVERY_STATUS_FAILED:
        # Do not overwrite already-delivered or read confirmation with a late failure webhook
        return curr not in {DELIVERY_STATUS_DELIVERED, DELIVERY_STATUS_READ}
    curr_rank = _WEBHOOK_STATUS_RANK.get(curr, -1)
    inc_rank = _WEBHOOK_STATUS_RANK.get(inc, -1)
    return inc_rank > curr_rank


# ---------------------------------------------------------------------------
# Failure Classification & Exponential Backoff Retry Policy
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProviderFailureClassification:
    failure_category: str
    retryable: bool
    error_code: str
    detail: str


def classify_whatsapp_failure(
    *,
    http_status: int | None = None,
    error_payload: dict[str, Any] | None = None,
    exception_name: str | None = None,
) -> ProviderFailureClassification:
    """Classify Meta WhatsApp Cloud API errors into retryable vs permanent categories."""
    meta_err = error_payload.get("error") if isinstance(error_payload, dict) else None
    meta_code = meta_err.get("code") if isinstance(meta_err, dict) else None
    meta_msg = str(meta_err.get("message") or "").strip()[:240] if isinstance(meta_err, dict) else ""

    if exception_name:
        lower_exc = exception_name.lower()
        if "timeout" in lower_exc:
            return ProviderFailureClassification(
                failure_category="timeout",
                retryable=True,
                error_code="provider_timeout",
                detail=f"WhatsApp provider request timed out ({exception_name}).",
            )
        return ProviderFailureClassification(
            failure_category="network_error",
            retryable=True,
            error_code="provider_network_error",
            detail=f"WhatsApp provider network error ({exception_name}).",
        )

    if http_status in {401, 403} or meta_code in {190, 10, 200}:
        return ProviderFailureClassification(
            failure_category="auth_error",
            retryable=False,
            error_code=f"meta_auth_{meta_code or http_status}",
            detail=f"WhatsApp authentication/permission rejected (HTTP {http_status}).",
        )

    if http_status == 429 or meta_code in {4, 80007, 130429, 131048, 131056}:
        return ProviderFailureClassification(
            failure_category="rate_limited",
            retryable=True,
            error_code=f"meta_rate_limit_{meta_code or 429}",
            detail="WhatsApp Cloud API rate limit reached; scheduled for exponential backoff retry.",
        )

    if meta_code in {131026, 131030, 131021, 131047}:
        return ProviderFailureClassification(
            failure_category="invalid_recipient",
            retryable=False,
            error_code=f"meta_recipient_{meta_code}",
            detail=f"WhatsApp recipient rejected by provider (code {meta_code}).",
        )

    if meta_code in {132000, 132001, 132005, 132012, 132015}:
        return ProviderFailureClassification(
            failure_category="template_error",
            retryable=False,
            error_code=f"meta_template_{meta_code}",
            detail=f"WhatsApp template rejected by provider (code {meta_code}).",
        )

    if http_status is not None and 500 <= http_status <= 599:
        return ProviderFailureClassification(
            failure_category="provider_server_error",
            retryable=True,
            error_code=f"provider_http_{http_status}",
            detail=f"WhatsApp provider transient server error (HTTP {http_status}).",
        )

    if http_status is not None and 400 <= http_status < 500:
        suffix = f" ({meta_msg})" if meta_msg else ""
        return ProviderFailureClassification(
            failure_category="provider_rejected",
            retryable=False,
            error_code=f"provider_http_{http_status}",
            detail=f"WhatsApp provider rejected request with HTTP {http_status}{suffix}."[:300],
        )

    return ProviderFailureClassification(
        failure_category="unknown_error",
        retryable=True,
        error_code="provider_unknown_error",
        detail="Unexpected WhatsApp delivery error.",
    )


@dataclass(frozen=True)
class RetryDecision:
    next_status: str
    next_retry_at: datetime | None
    is_dead_letter: bool
    delay_seconds: int | None


def compute_retry_schedule(
    *,
    current_retry_count: int,
    max_retries: int,
    base_delay_seconds: int,
    retryable: bool,
    now_utc: datetime,
) -> RetryDecision:
    """Compute bounded exponential backoff retry schedule or terminal FAILED / dead-letter state."""
    ref = now_utc.astimezone(timezone.utc) if now_utc.tzinfo else now_utc.replace(tzinfo=timezone.utc)
    if not retryable or max_retries <= 0 or current_retry_count >= max_retries:
        return RetryDecision(
            next_status=DELIVERY_STATUS_FAILED,
            next_retry_at=None,
            is_dead_letter=True,
            delay_seconds=None,
        )
    base = max(5, int(base_delay_seconds))
    delay = min(3600, base * (2 ** max(0, int(current_retry_count))))
    return RetryDecision(
        next_status=DELIVERY_STATUS_RETRYING,
        next_retry_at=ref + timedelta(seconds=delay),
        is_dead_letter=False,
        delay_seconds=delay,
    )


# ---------------------------------------------------------------------------
# Intelligent Escalation Engine Pure Logic
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EscalationOfficerCandidate:
    officer_id: str
    name: str
    role: str
    forest_range: str
    is_active: bool
    on_duty: bool
    notification_enabled: bool
    whatsapp_opt_in: bool
    whatsapp_phone: str | None


@dataclass(frozen=True)
class EscalationPolicySpec:
    policy_id: str | None
    name: str
    scope_type: str  # "risk_zone" | "forest_range" | "global"
    forest_range: str | None
    risk_zone_id: str | None
    min_severity: str
    enabled: bool
    ack_timeout_minutes: int
    max_escalation_levels: int
    retry_interval_minutes: int
    max_notification_retries: int
    critical_immediate_dispatch: bool
    critical_notify_supervisor: bool
    channels: tuple[str, ...]
    primary_officer_id: str | None
    backup_officer_id: str | None
    supervisor_officer_id: str | None


def select_matching_escalation_policy(
    policies: list[EscalationPolicySpec],
    *,
    risk_zone_id: str | None,
    forest_range: str | None,
    severity: str,
) -> EscalationPolicySpec | None:
    """Resolve the highest-specificity enabled policy matching scope and severity threshold.

    Precedence: risk_zone > forest_range > global.
    """
    alert_rank = SEVERITY_RANK.get((severity or "High").strip(), 3)
    norm_range = (forest_range or "").strip().lower()
    norm_zone = str(risk_zone_id) if risk_zone_id else None

    candidates: list[tuple[int, int, EscalationPolicySpec]] = []
    for p in policies:
        if not p.enabled:
            continue
        min_rank = SEVERITY_RANK.get((p.min_severity or "Medium").strip(), 2)
        if alert_rank < min_rank:
            continue

        if p.scope_type == "risk_zone":
            if norm_zone and p.risk_zone_id and str(p.risk_zone_id) == norm_zone:
                candidates.append((3, min_rank, p))
        elif p.scope_type == "forest_range":
            if norm_range and p.forest_range and p.forest_range.strip().lower() == norm_range:
                candidates.append((2, min_rank, p))
        elif p.scope_type == "global":
            candidates.append((1, min_rank, p))

    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return candidates[0][2]


def is_officer_eligible_for_escalation(
    officer: EscalationOfficerCandidate | None,
    *,
    alert_forest_range: str | None = None,
) -> tuple[bool, str | None]:
    """Validate that an officer is active, authorized, notification-enabled, and on duty."""
    if officer is None:
        return False, "Officer record not found."
    if not officer.is_active:
        return False, f"Officer {officer.name} is inactive."
    if not officer.notification_enabled:
        return False, f"Officer {officer.name} has notifications disabled."
    if not officer.on_duty:
        return False, f"Officer {officer.name} is currently off duty."
    if alert_forest_range and officer.forest_range:
        # Supervisors/division-wide roles may cross ranges; range-scoped beat officers match range
        role_l = officer.role.lower()
        is_supervisor = any(
            kw in role_l for kw in ("conservator", "division", "supervisor", "admin", "rrt")
        )
        if not is_supervisor and officer.forest_range.strip().lower() != alert_forest_range.strip().lower():
            return (
                False,
                f"Officer {officer.name} is assigned to '{officer.forest_range}', not '{alert_forest_range}'.",
            )
    return True, None


@dataclass(frozen=True)
class EscalationEvaluationDecision:
    action: str  # "stop_acknowledged" | "wait" | "escalate" | "max_level_reached" | "noop"
    next_level: int | None = None
    target_officer: EscalationOfficerCandidate | None = None
    skipped_officers: list[dict[str, str]] = field(default_factory=list)
    idempotency_key: str | None = None
    reason: str = ""


def evaluate_alert_escalation_step(
    *,
    alert_id: str,
    alert_lifecycle_status: str,
    alert_acknowledged: bool,
    alert_forest_range: str | None,
    current_escalation_level: int,
    last_activity_at: datetime,
    now_utc: datetime,
    policy: EscalationPolicySpec | None,
    officers_by_id: dict[str, EscalationOfficerCandidate],
    fallback_officers: list[EscalationOfficerCandidate] | None = None,
) -> EscalationEvaluationDecision:
    """Deterministically decide whether an unacknowledged alert should escalate now."""
    norm_status = (alert_lifecycle_status or "New").strip()
    if alert_acknowledged or norm_status in {"Acknowledged", "In Progress", "Resolved", "Dismissed"}:
        return EscalationEvaluationDecision(
            action="stop_acknowledged",
            reason=f"Escalation stopped because alert is already '{norm_status}' (acknowledged={alert_acknowledged}).",
        )

    if policy is None or not policy.enabled:
        return EscalationEvaluationDecision(
            action="noop",
            reason="No enabled escalation policy applies to this alert.",
        )

    if current_escalation_level >= policy.max_escalation_levels:
        return EscalationEvaluationDecision(
            action="max_level_reached",
            reason=f"Alert already reached max escalation level ({policy.max_escalation_levels}).",
        )

    ref_last = (
        last_activity_at.astimezone(timezone.utc)
        if last_activity_at.tzinfo
        else last_activity_at.replace(tzinfo=timezone.utc)
    )
    ref_now = now_utc.astimezone(timezone.utc) if now_utc.tzinfo else now_utc.replace(tzinfo=timezone.utc)
    elapsed_minutes = (ref_now - ref_last).total_seconds() / 60.0
    if elapsed_minutes < float(policy.ack_timeout_minutes):
        remaining = max(0.0, float(policy.ack_timeout_minutes) - elapsed_minutes)
        return EscalationEvaluationDecision(
            action="wait",
            reason=f"Acknowledgement timeout ({policy.ack_timeout_minutes}m) not elapsed ({remaining:.1f}m remaining).",
        )

    # Ordered escalation chain:
    # Level 1 -> backup_officer_id, Level 2 -> supervisor_officer_id, Level 3+ -> fallback on-duty officers
    chain_ids: list[tuple[int, str | None]] = [
        (1, policy.backup_officer_id),
        (2, policy.supervisor_officer_id),
    ]
    skipped: list[dict[str, str]] = []
    already_seen: set[str] = set()
    if policy.primary_officer_id:
        already_seen.add(policy.primary_officer_id)

    for lvl, oid in chain_ids:
        if lvl <= current_escalation_level or lvl > policy.max_escalation_levels:
            continue
        if not oid:
            continue
        already_seen.add(oid)
        cand = officers_by_id.get(oid)
        ok, skip_reason = is_officer_eligible_for_escalation(
            cand, alert_forest_range=alert_forest_range
        )
        if ok and cand is not None:
            return EscalationEvaluationDecision(
                action="escalate",
                next_level=lvl,
                target_officer=cand,
                skipped_officers=skipped,
                idempotency_key=f"nw-esc:{alert_id}:lvl:{lvl}",
                reason=(
                    f"Unacknowledged for {elapsed_minutes:.1f}m (>= {policy.ack_timeout_minutes}m); "
                    f"escalating to Level {lvl} officer {cand.name} ({cand.role})."
                ),
            )
        skipped.append(
            {
                "officer_id": oid,
                "level": str(lvl),
                "reason": skip_reason or "Ineligible officer.",
            }
        )

    # Try ranked fallback eligible officers if configured chain slots were empty/inactive
    next_lvl = current_escalation_level + 1
    if next_lvl <= policy.max_escalation_levels and fallback_officers:
        for cand in fallback_officers:
            if cand.officer_id in already_seen:
                continue
            ok, skip_reason = is_officer_eligible_for_escalation(
                cand, alert_forest_range=alert_forest_range
            )
            if ok:
                return EscalationEvaluationDecision(
                    action="escalate",
                    next_level=next_lvl,
                    target_officer=cand,
                    skipped_officers=skipped,
                    idempotency_key=f"nw-esc:{alert_id}:lvl:{next_lvl}",
                    reason=(
                        f"Unacknowledged for {elapsed_minutes:.1f}m; configured escalation target unavailable, "
                        f"escalating to fallback on-duty officer {cand.name} ({cand.role}) at Level {next_lvl}."
                    ),
                )
            skipped.append(
                {
                    "officer_id": cand.officer_id,
                    "level": str(next_lvl),
                    "reason": skip_reason or "Ineligible fallback officer.",
                }
            )

    return EscalationEvaluationDecision(
        action="max_level_reached",
        skipped_officers=skipped,
        reason="No eligible active on-duty escalation target remaining within policy limits.",
    )
