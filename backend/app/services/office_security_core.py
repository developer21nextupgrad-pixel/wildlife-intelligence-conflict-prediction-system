"""Pure-Python core domain engine for the WICPS Office Security Module.

Intentionally depends ONLY on the Python standard library (reusing pure-Python
helpers from ``night_watch_core`` without modifying it) so schedule evaluation,
overnight windows, holiday/exception/manual overrides, polygon zones, loitering
dwell timers, deduplication, and occlusion-aware laptop/object monitoring state
machines can be deterministically verified with ``unittest`` without ML or DB
runtimes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time as dt_time, timedelta, timezone
import hashlib
import math
import re
from typing import Any
from zoneinfo import ZoneInfo

from app.services.night_watch_core import (
    SEVERITY_RANK,
    _time_in_window,
    parse_hhmm_time,
    validate_timezone_name,
)

# ---------------------------------------------------------------------------
# Canonical Constants & Taxonomies
# ---------------------------------------------------------------------------

DEFAULT_OFFICE_OPENING_TIME = "10:00"
DEFAULT_OFFICE_CLOSING_TIME = "22:00"
DEFAULT_RESTRICTED_START_TIME = "22:00"
DEFAULT_RESTRICTED_END_TIME = "06:00"
DEFAULT_OFFICE_TIMEZONE = "Asia/Kolkata"
DEFAULT_WORKING_DAYS: tuple[int, ...] = (0, 1, 2, 3, 4, 5)  # Mon..Sat

EVENT_UNAUTHORIZED_PERSON = "unauthorized_person_detected"
EVENT_RESTRICTED_ZONE_ENTRY = "restricted_zone_entry"
EVENT_LOITERING_DETECTED = "loitering_detected"
EVENT_POSSIBLE_LAPTOP_REMOVAL = "possible_laptop_removal"
EVENT_CAMERA_DISCONNECTED = "camera_disconnected"
EVENT_CAMERA_RESTORED = "camera_restored"
EVENT_SUSPICIOUS_ACTIVITY = "suspicious_activity"

ALL_SECURITY_EVENT_TYPES: tuple[str, ...] = (
    EVENT_UNAUTHORIZED_PERSON,
    EVENT_RESTRICTED_ZONE_ENTRY,
    EVENT_LOITERING_DETECTED,
    EVENT_POSSIBLE_LAPTOP_REMOVAL,
    EVENT_CAMERA_DISCONNECTED,
    EVENT_CAMERA_RESTORED,
    EVENT_SUSPICIOUS_ACTIVITY,
)
SECURITY_EVENT_TYPES_SET: frozenset[str] = frozenset(ALL_SECURITY_EVENT_TYPES)

EVENT_STATUS_OPEN = "open"
EVENT_STATUS_ACKNOWLEDGED = "acknowledged"
EVENT_STATUS_RESOLVED = "resolved"
EVENT_STATUS_FALSE_POSITIVE = "false_positive"
ALL_EVENT_STATUSES: tuple[str, ...] = (
    EVENT_STATUS_OPEN,
    EVENT_STATUS_ACKNOWLEDGED,
    EVENT_STATUS_RESOLVED,
    EVENT_STATUS_FALSE_POSITIVE,
)

ALL_SEVERITIES: tuple[str, ...] = ("Low", "Medium", "High", "Critical")

ZONE_TYPES: tuple[str, ...] = (
    "entrance",
    "workstation",
    "server_room",
    "storage",
    "exit",
    "restricted",
    "other",
)

MANUAL_OVERRIDE_MODES: tuple[str, ...] = ("auto", "armed", "disarmed", "maintenance")

ALERT_CHANNELS: tuple[str, ...] = ("in_app", "email", "whatsapp")
DELIVERY_STATUSES: tuple[str, ...] = ("pending", "sent", "delivered", "failed", "skipped")

EVIDENCE_TYPES: tuple[str, ...] = ("snapshot", "baseline", "video_clip")

OBJECT_MONITOR_STATES: tuple[str, ...] = (
    "uninitialized",
    "baseline_present",
    "occluded",
    "poor_visibility",
    "missing_pending_confirmation",
    "possible_removal",
)

OFFICE_SECURITY_DISCLAIMER = (
    "Person detection alone never confirms theft or unauthorized removal. "
    "High-confidence removal alerts require object baseline comparison, visibility checks, "
    "and occlusion-aware multi-frame confirmation."
)

_SECRET_REDACTION_RE = re.compile(
    r"(?i)(rtsp[s]?://[^:\s/]+:)([^@\s/]+)(@)|"
    r"((?:password|passwd|secret|token|api[_-]?key|authorization)\s*[:=]\s*)(['\"]?)([^\s'\",;]+)(\5)"
)


def redact_sensitive_text(raw: str | None) -> str:
    """Strip credentials, RTSP passwords, and token literals from logs or error messages."""
    if not raw:
        return ""
    text = str(raw)
    text = re.sub(r"(?i)(rtsp[s]?://[^:\s/@]+:)([^@\s/]+)(@)", r"\1[REDACTED]\3", text)
    text = re.sub(
        r"(?i)((?:password|passwd|secret|token|api[_-]?key|authorization)\s*[:=]\s*['\"]?)([^\s'\",;]+)",
        r"\1[REDACTED]",
        text,
    )
    return text


def validate_severity(value: str) -> str:
    norm = (value or "").strip().capitalize()
    if norm not in ALL_SEVERITIES:
        raise ValueError(f"Invalid severity '{value}'. Must be one of: {', '.join(ALL_SEVERITIES)}.")
    return norm


def severity_at_least(candidate: str, minimum: str) -> bool:
    return SEVERITY_RANK.get(candidate, 0) >= SEVERITY_RANK.get(minimum, 0)


def validate_event_type(value: str) -> str:
    norm = (value or "").strip().lower()
    if norm not in SECURITY_EVENT_TYPES_SET:
        raise ValueError(
            f"Invalid event_type '{value}'. Must be one of: {', '.join(ALL_SECURITY_EVENT_TYPES)}."
        )
    return norm


def get_office_capability_matrix() -> dict[str, dict[str, Any]]:
    """Honest runtime capability matrix grounded in actual WICPS models & services."""
    return {
        "person_detection": {
            "status": "supported_via_megadetector",
            "available_in_codebase": True,
            "model": "MegaDetector v5a (category='human' via AnimalDetectionPipeline)",
            "notes": (
                "Reuses existing AnimalDetectionPipeline human detections without altering "
                "wildlife CCTV filtering. Requires ML runtime packages and weights in the backend image."
            ),
        },
        "person_tracking": {
            "status": "supported_via_bytetrack",
            "available_in_codebase": True,
            "model": "ByteTrackWildlifeTracker (IoU + velocity EMA + Hungarian fallback)",
            "notes": "Provides stable track IDs per camera for loitering timers and deduplication.",
        },
        "restricted_zones": {
            "status": "native",
            "available_in_codebase": True,
            "model": "Normalized polygon ray-casting (pure Python)",
            "notes": "Supports polygon and rectangular zones with entry/exit and severity rules.",
        },
        "loitering_detection": {
            "status": "native",
            "available_in_codebase": True,
            "model": "Track dwell-time state machine",
            "notes": "Grace-windowed timers prevent resets on single dropped frames or duplicate alerts.",
        },
        "camera_health_monitoring": {
            "status": "native",
            "available_in_codebase": True,
            "model": "RTSP worker lifecycle & heartbeat monitor",
            "notes": "Generates camera_disconnected and camera_restored events.",
        },
        "laptop_object_monitoring": {
            "status": "adapter_required_for_class_detection",
            "available_in_codebase": True,
            "model": "BaselineDiffWorkstationAnalyzer (heuristic) + pluggable OfficeObjectDetector seam",
            "notes": (
                "MegaDetector v5a and SpeciesNet do NOT detect laptops or indoor office assets. "
                "No COCO/YOLO/GroundingDINO weights are bundled in this repo. The built-in analyzer "
                "handles baseline visibility, occlusion, and disappearance confirmation as a heuristic; "
                "attach a COCO/YOLO detector plugin for verified laptop-class detection."
            ),
        },
        "video_clip_evidence": {
            "status": "supported_with_opencv",
            "available_in_codebase": True,
            "model": "Rolling frame ring buffer + OpenCV MP4 writer (snapshot fallback)",
            "notes": "Requires opencv-python-headless at runtime; gracefully falls back to JPEG snapshots.",
        },
    }


# ---------------------------------------------------------------------------
# Office Schedule Evaluation (Overnight Windows, Holidays, Exceptions, Overrides)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TemporaryException:
    start_iso: str
    end_iso: str
    mode: str  # "armed" | "disarmed" | "maintenance"
    reason: str = ""


@dataclass(frozen=True)
class OfficeScheduleConfig:
    schedule_id: str | None = None
    name: str = "Default Office Security Schedule"
    opening_time: str = DEFAULT_OFFICE_OPENING_TIME
    closing_time: str = DEFAULT_OFFICE_CLOSING_TIME
    restricted_start_time: str = DEFAULT_RESTRICTED_START_TIME
    restricted_end_time: str = DEFAULT_RESTRICTED_END_TIME
    timezone_name: str = DEFAULT_OFFICE_TIMEZONE
    working_days: tuple[int, ...] = DEFAULT_WORKING_DAYS  # 0=Mon..6=Sun
    holidays: tuple[str, ...] = ()  # YYYY-MM-DD strings
    temporary_exceptions: tuple[dict[str, Any], ...] = ()
    manual_override_mode: str = "auto"  # "auto" | "armed" | "disarmed" | "maintenance"
    manual_override_until_iso: str | None = None
    enabled: bool = True


@dataclass(frozen=True)
class OfficeScheduleEvaluation:
    effective_mode: str  # "armed_restricted" | "after_hours_closed" | "open_business_hours" | "disarmed" | "maintenance"
    monitoring_active: bool
    is_restricted_hours: bool
    is_office_open: bool
    is_holiday: bool
    is_working_day: bool
    override_source: str | None  # "manual_override" | "temporary_exception" | "holiday" | None
    timezone_name: str
    local_timestamp_iso: str
    reason: str


def _parse_iso_aware(raw: str | datetime | None, tz: ZoneInfo) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=tz)
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt_val = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt_val if dt_val.tzinfo is not None else dt_val.replace(tzinfo=tz)


def validate_office_schedule_config(config: OfficeScheduleConfig) -> None:
    """Raise ValueError if any schedule field is invalid."""
    parse_hhmm_time(config.opening_time)
    parse_hhmm_time(config.closing_time)
    parse_hhmm_time(config.restricted_start_time)
    parse_hhmm_time(config.restricted_end_time)
    validate_timezone_name(config.timezone_name)

    for day in config.working_days:
        if not isinstance(day, int) or day < 0 or day > 6:
            raise ValueError(f"Invalid working day '{day}'. Expected integer 0 (Mon) through 6 (Sun).")

    for h in config.holidays:
        try:
            date.fromisoformat(str(h).strip())
        except ValueError as exc:
            raise ValueError(f"Invalid holiday date '{h}'. Expected YYYY-MM-DD.") from exc

    mode = (config.manual_override_mode or "auto").strip().lower()
    if mode not in MANUAL_OVERRIDE_MODES:
        raise ValueError(
            f"Invalid manual_override_mode '{config.manual_override_mode}'. "
            f"Expected one of: {', '.join(MANUAL_OVERRIDE_MODES)}."
        )


def evaluate_office_schedule(
    config: OfficeScheduleConfig,
    timestamp_utc: datetime,
) -> OfficeScheduleEvaluation:
    """Evaluate office security mode for ``timestamp_utc`` respecting precedence:

    1. Disabled schedule -> ``disarmed`` (monitoring inactive).
    2. Active manual override (if unexpired).
    3. Active temporary exception window (if timestamp falls within [start, end)).
    4. Holiday date -> office closed / restricted monitoring armed all day.
    5. Non-working day -> office closed / monitoring armed.
    6. Overnight restricted hours -> ``armed_restricted``.
    7. Regular opening..closing hours -> ``open_business_hours``.
    8. Remaining non-open hours -> ``after_hours_closed`` (monitoring active).
    """
    tz = validate_timezone_name(config.timezone_name)
    ts_utc = timestamp_utc if timestamp_utc.tzinfo is not None else timestamp_utc.replace(tzinfo=timezone.utc)
    ts_utc = ts_utc.astimezone(timezone.utc)
    local_dt = ts_utc.astimezone(tz)
    local_t = local_dt.time()
    local_date_str = local_dt.date().isoformat()
    local_iso = local_dt.isoformat()

    if not config.enabled:
        return OfficeScheduleEvaluation(
            effective_mode="disarmed",
            monitoring_active=False,
            is_restricted_hours=False,
            is_office_open=False,
            is_holiday=False,
            is_working_day=local_dt.weekday() in set(config.working_days),
            override_source="disabled",
            timezone_name=config.timezone_name,
            local_timestamp_iso=local_iso,
            reason="Office security schedule is disabled.",
        )

    # 1. Manual override (with optional expiry)
    override_mode = (config.manual_override_mode or "auto").strip().lower()
    if override_mode in {"armed", "disarmed", "maintenance"}:
        until_dt = _parse_iso_aware(config.manual_override_until_iso, tz)
        if until_dt is None or ts_utc < until_dt.astimezone(timezone.utc):
            active = override_mode == "armed"
            return OfficeScheduleEvaluation(
                effective_mode="armed_restricted" if active else override_mode,
                monitoring_active=active,
                is_restricted_hours=active,
                is_office_open=False,
                is_holiday=local_date_str in {str(h).strip() for h in config.holidays},
                is_working_day=local_dt.weekday() in set(config.working_days),
                override_source="manual_override",
                timezone_name=config.timezone_name,
                local_timestamp_iso=local_iso,
                reason=f"Manual security override active: {override_mode}.",
            )

    # 2. Temporary exceptions
    for exc in config.temporary_exceptions or ():
        if not isinstance(exc, dict):
            continue
        start_dt = _parse_iso_aware(exc.get("start_iso") or exc.get("start"), tz)
        end_dt = _parse_iso_aware(exc.get("end_iso") or exc.get("end"), tz)
        exc_mode = str(exc.get("mode") or "armed").strip().lower()
        if start_dt is None or end_dt is None or exc_mode not in {"armed", "disarmed", "maintenance"}:
            continue
        if start_dt.astimezone(timezone.utc) <= ts_utc < end_dt.astimezone(timezone.utc):
            active = exc_mode == "armed"
            exc_reason = str(exc.get("reason") or "").strip()
            detail = f" ({exc_reason})" if exc_reason else ""
            return OfficeScheduleEvaluation(
                effective_mode="armed_restricted" if active else exc_mode,
                monitoring_active=active,
                is_restricted_hours=active,
                is_office_open=False,
                is_holiday=local_date_str in {str(h).strip() for h in config.holidays},
                is_working_day=local_dt.weekday() in set(config.working_days),
                override_source="temporary_exception",
                timezone_name=config.timezone_name,
                local_timestamp_iso=local_iso,
                reason=f"Temporary exception active: {exc_mode}{detail}.",
            )

    holiday_set = {str(h).strip() for h in config.holidays if str(h).strip()}
    is_holiday = local_date_str in holiday_set
    is_working_day = local_dt.weekday() in set(config.working_days)

    if is_holiday:
        return OfficeScheduleEvaluation(
            effective_mode="armed_restricted",
            monitoring_active=True,
            is_restricted_hours=True,
            is_office_open=False,
            is_holiday=True,
            is_working_day=is_working_day,
            override_source="holiday",
            timezone_name=config.timezone_name,
            local_timestamp_iso=local_iso,
            reason=f"Holiday ({local_date_str}): office closed and security armed.",
        )

    if not is_working_day:
        return OfficeScheduleEvaluation(
            effective_mode="armed_restricted",
            monitoring_active=True,
            is_restricted_hours=True,
            is_office_open=False,
            is_holiday=False,
            is_working_day=False,
            override_source=None,
            timezone_name=config.timezone_name,
            local_timestamp_iso=local_iso,
            reason="Non-working day: office closed and security armed.",
        )

    open_t = parse_hhmm_time(config.opening_time)
    close_t = parse_hhmm_time(config.closing_time)
    res_start_t = parse_hhmm_time(config.restricted_start_time)
    res_end_t = parse_hhmm_time(config.restricted_end_time)

    in_restricted, _ = _time_in_window(local_t, res_start_t, res_end_t)
    if in_restricted:
        return OfficeScheduleEvaluation(
            effective_mode="armed_restricted",
            monitoring_active=True,
            is_restricted_hours=True,
            is_office_open=False,
            is_holiday=False,
            is_working_day=True,
            override_source=None,
            timezone_name=config.timezone_name,
            local_timestamp_iso=local_iso,
            reason=(
                f"Inside restricted hours ({config.restricted_start_time}-{config.restricted_end_time} "
                f"{config.timezone_name})."
            ),
        )

    in_open, _ = _time_in_window(local_t, open_t, close_t)
    if in_open:
        return OfficeScheduleEvaluation(
            effective_mode="open_business_hours",
            monitoring_active=False,
            is_restricted_hours=False,
            is_office_open=True,
            is_holiday=False,
            is_working_day=True,
            override_source=None,
            timezone_name=config.timezone_name,
            local_timestamp_iso=local_iso,
            reason=(
                f"Inside office working hours ({config.opening_time}-{config.closing_time} "
                f"{config.timezone_name})."
            ),
        )

    return OfficeScheduleEvaluation(
        effective_mode="after_hours_closed",
        monitoring_active=True,
        is_restricted_hours=False,
        is_office_open=False,
        is_holiday=False,
        is_working_day=True,
        override_source=None,
        timezone_name=config.timezone_name,
        local_timestamp_iso=local_iso,
        reason="Outside office working hours (after-hours monitoring active).",
    )


# ---------------------------------------------------------------------------
# Normalized Polygon / Rect Zone Geometry
# ---------------------------------------------------------------------------


def rect_to_polygon(x: float, y: float, width: float, height: float) -> list[list[float]]:
    return [
        [x, y],
        [x + width, y],
        [x + width, y + height],
        [x, y + height],
    ]


def normalize_zone_polygon(points: list[list[float]] | list[tuple[float, float]] | list[dict[str, float]]) -> list[tuple[float, float]]:
    """Validate and normalize a camera-space polygon whose coordinates lie in [0.0, 1.0]."""
    if not isinstance(points, (list, tuple)) or len(points) < 3:
        raise ValueError("Zone polygon must contain at least 3 vertices.")
    normalized: list[tuple[float, float]] = []
    for idx, pt in enumerate(points):
        if isinstance(pt, dict):
            raw_x = pt.get("x")
            raw_y = pt.get("y")
        elif isinstance(pt, (list, tuple)) and len(pt) == 2:
            raw_x, raw_y = pt[0], pt[1]
        else:
            raise ValueError(f"Invalid vertex at index {idx}. Expected [x, y] or {{x, y}}.")
        try:
            x = float(raw_x)
            y = float(raw_y)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Non-numeric vertex coordinate at index {idx}.") from exc
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError(f"Non-finite vertex coordinate at index {idx}.")
        if x < 0.0 or x > 1.0 or y < 0.0 or y > 1.0:
            raise ValueError(
                f"Vertex ({x}, {y}) at index {idx} must be normalized within [0.0, 1.0]."
            )
        normalized.append((round(x, 6), round(y, 6)))
    return normalized


def _point_on_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float, eps: float = 1e-9) -> bool:
    cross = (py - ay) * (bx - ax) - (px - ax) * (by - ay)
    if abs(cross) > eps:
        return False
    dot = (px - ax) * (bx - ax) + (py - ay) * (by - ay)
    if dot < -eps:
        return False
    sq_len = (bx - ax) ** 2 + (by - ay) ** 2
    return dot <= sq_len + eps


def point_in_normalized_polygon(x: float, y: float, polygon: list[tuple[float, float]]) -> bool:
    """Deterministic ray-casting point-in-polygon check (inclusive of edges/vertices)."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    for i in range(n):
        ax, ay = polygon[i]
        bx, by = polygon[(i + 1) % n]
        if _point_on_segment(x, y, ax, ay, bx, by):
            return True
        if (ay > y) != (by > y):
            x_intersect = (bx - ax) * (y - ay) / ((by - ay) or 1e-12) + ax
            if x < x_intersect:
                inside = not inside
    return inside


def bbox_anchor_point(
    bbox: dict[str, Any],
    *,
    mode: str = "bottom_center",
) -> tuple[float, float]:
    xmin = float(bbox.get("xmin", 0.0))
    ymin = float(bbox.get("ymin", 0.0))
    width = float(bbox.get("width", 0.0))
    height = float(bbox.get("height", 0.0))
    if mode == "center":
        return (xmin + width * 0.5, ymin + height * 0.5)
    # Footpoint ("bottom_center") is more accurate for indoor camera perspective
    return (xmin + width * 0.5, ymin + height)


def bbox_iou(box_a: dict[str, Any], box_b: dict[str, Any]) -> float:
    ax1 = float(box_a.get("xmin", 0.0))
    ay1 = float(box_a.get("ymin", 0.0))
    ax2 = ax1 + max(0.0, float(box_a.get("width", 0.0)))
    ay2 = ay1 + max(0.0, float(box_a.get("height", 0.0)))

    bx1 = float(box_b.get("xmin", 0.0))
    by1 = float(box_b.get("ymin", 0.0))
    bx2 = bx1 + max(0.0, float(box_b.get("width", 0.0)))
    by2 = by1 + max(0.0, float(box_b.get("height", 0.0)))

    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    union = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1) + max(0.0, bx2 - bx1) * max(0.0, by2 - by1) - inter
    return float(inter / union) if union > 1e-12 else 0.0


def polygon_bounding_bbox(polygon: list[tuple[float, float]]) -> dict[str, float]:
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    return {"xmin": xmin, "ymin": ymin, "width": xmax - xmin, "height": ymax - ymin}


# ---------------------------------------------------------------------------
# Loitering & Restricted Zone Occupancy State Machine
# ---------------------------------------------------------------------------


@dataclass
class ZonePresenceState:
    camera_id: str
    zone_id: str
    track_id: int
    entered_at: datetime
    last_seen_at: datetime
    entry_event_emitted: bool = False
    loitering_event_emitted: bool = False


@dataclass(frozen=True)
class ZoneTransitionEvent:
    transition: str  # "entry" | "loitering" | "exit"
    camera_id: str
    zone_id: str
    track_id: int
    entered_at: datetime
    event_at: datetime
    dwell_seconds: float


class ZonePresenceTracker:
    """In-memory per-(camera, zone, track) tracker emitting entry, loitering, and exit transitions once."""

    def __init__(self, *, exit_grace_seconds: float = 5.0) -> None:
        self._exit_grace_seconds = max(0.0, float(exit_grace_seconds))
        self._states: dict[tuple[str, str, int], ZonePresenceState] = {}

    @property
    def active_occupancy_count(self) -> int:
        return len(self._states)

    def zone_occupancy_count(self, camera_id: str, zone_id: str) -> int:
        return sum(1 for (c, z, _) in self._states if c == camera_id and z == zone_id)

    def observe(
        self,
        *,
        camera_id: str,
        zone_id: str,
        active_track_ids: set[int],
        now_utc: datetime,
        loitering_threshold_seconds: float = 60.0,
        detect_entry: bool = True,
        detect_exit: bool = True,
    ) -> list[ZoneTransitionEvent]:
        ts = now_utc if now_utc.tzinfo is not None else now_utc.replace(tzinfo=timezone.utc)
        events: list[ZoneTransitionEvent] = []

        for tid in sorted(active_track_ids):
            key = (camera_id, zone_id, int(tid))
            state = self._states.get(key)
            if state is None:
                state = ZonePresenceState(
                    camera_id=camera_id,
                    zone_id=zone_id,
                    track_id=int(tid),
                    entered_at=ts,
                    last_seen_at=ts,
                )
                self._states[key] = state
                if detect_entry:
                    state.entry_event_emitted = True
                    events.append(
                        ZoneTransitionEvent(
                            transition="entry",
                            camera_id=camera_id,
                            zone_id=zone_id,
                            track_id=int(tid),
                            entered_at=ts,
                            event_at=ts,
                            dwell_seconds=0.0,
                        )
                    )
            else:
                state.last_seen_at = ts
                dwell = max(0.0, (ts - state.entered_at).total_seconds())
                if (
                    loitering_threshold_seconds > 0
                    and dwell >= loitering_threshold_seconds
                    and not state.loitering_event_emitted
                ):
                    state.loitering_event_emitted = True
                    events.append(
                        ZoneTransitionEvent(
                            transition="loitering",
                            camera_id=camera_id,
                            zone_id=zone_id,
                            track_id=int(tid),
                            entered_at=state.entered_at,
                            event_at=ts,
                            dwell_seconds=round(dwell, 2),
                        )
                    )

        # Check exits after grace window expires
        stale_keys = [
            key
            for key, st in self._states.items()
            if key[0] == camera_id
            and key[1] == zone_id
            and key[2] not in active_track_ids
            and (ts - st.last_seen_at).total_seconds() >= self._exit_grace_seconds
        ]
        for key in stale_keys:
            st = self._states.pop(key)
            if detect_exit:
                dwell = max(0.0, (st.last_seen_at - st.entered_at).total_seconds())
                events.append(
                    ZoneTransitionEvent(
                        transition="exit",
                        camera_id=st.camera_id,
                        zone_id=st.zone_id,
                        track_id=st.track_id,
                        entered_at=st.entered_at,
                        event_at=ts,
                        dwell_seconds=round(dwell, 2),
                    )
                )

        return events


# ---------------------------------------------------------------------------
# Deduplication & Cooldown Suppression
# ---------------------------------------------------------------------------


def compute_office_event_dedup_key(
    *,
    camera_id: str,
    event_type: str,
    zone_id: str | None = None,
    track_id: int | None = None,
    bucket_seconds: int = 120,
    event_timestamp: datetime | None = None,
) -> str:
    """Deterministic fingerprint for preventing duplicate continuous-incident alerts."""
    ts = event_timestamp or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    bucket_size = max(1, int(bucket_seconds))
    bucket = int(ts.timestamp()) // bucket_size
    parts = [
        str(camera_id).strip().lower(),
        str(event_type).strip().lower(),
        str(zone_id or "global").strip().lower(),
        str(track_id) if track_id is not None else "no_track",
        str(bucket),
    ]
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]
    return f"offsec:{event_type}:{digest}"


def should_suppress_by_cooldown(
    *,
    last_event_at: datetime | None,
    now_utc: datetime,
    cooldown_seconds: int,
) -> bool:
    if last_event_at is None or cooldown_seconds <= 0:
        return False
    prev = last_event_at if last_event_at.tzinfo is not None else last_event_at.replace(tzinfo=timezone.utc)
    now = now_utc if now_utc.tzinfo is not None else now_utc.replace(tzinfo=timezone.utc)
    return (now - prev).total_seconds() < float(cooldown_seconds)


# ---------------------------------------------------------------------------
# Occlusion- & Visibility-Aware Laptop / Object Monitoring State Machine
# ---------------------------------------------------------------------------


@dataclass
class ObjectMonitorState:
    config_id: str
    status: str = "uninitialized"
    expected_count: int = 1
    last_observed_count: int | None = None
    consecutive_missing_frames: int = 0
    missing_since: datetime | None = None
    removal_alert_emitted: bool = False
    last_transition_reason: str = "Not yet evaluated."


@dataclass(frozen=True)
class ObjectObservationInput:
    observed_at: datetime
    detected_count: int | None  # None if detector did not produce a class count
    similarity_to_baseline: float | None = None  # 0..1 similarity for heuristic analyzer
    frame_brightness: float | None = None  # 0..255
    frame_blur_score: float | None = None
    person_overlaps_zone: bool = False
    min_brightness: float = 25.0
    min_blur_score: float = 15.0
    baseline_present_threshold: float = 0.72
    confirmation_frames: int = 3
    confirmation_seconds: float = 15.0


@dataclass(frozen=True)
class ObjectEvaluationResult:
    new_status: str
    emit_possible_removal: bool
    confidence: float
    reason: str


def evaluate_object_monitoring_state(
    state: ObjectMonitorState,
    obs: ObjectObservationInput,
) -> ObjectEvaluationResult:
    """Update workstation object state safely.

    Guarantees:
    - Never declares theft or removal when visibility is poor (dark/blurry).
    - Never increments disappearance timer while a person is occluding the workstation zone.
    - Requires BOTH ``confirmation_frames`` AND ``confirmation_seconds`` before emitting
      ``possible_laptop_removal`` (emitted at most once per disappearance incident).
    """
    ts = obs.observed_at if obs.observed_at.tzinfo is not None else obs.observed_at.replace(tzinfo=timezone.utc)

    # 1. Poor visibility holds prior missing timer without false escalation
    if obs.frame_brightness is not None and obs.frame_brightness < obs.min_brightness:
        state.status = "poor_visibility"
        state.last_transition_reason = (
            f"Frame brightness ({obs.frame_brightness:.1f}) below threshold ({obs.min_brightness:.1f}); "
            "holding state without triggering removal."
        )
        return ObjectEvaluationResult(state.status, False, 0.0, state.last_transition_reason)

    if obs.frame_blur_score is not None and obs.frame_blur_score < obs.min_blur_score:
        state.status = "poor_visibility"
        state.last_transition_reason = (
            f"Frame blur score ({obs.frame_blur_score:.1f}) below threshold ({obs.min_blur_score:.1f}); "
            "holding state without triggering removal."
        )
        return ObjectEvaluationResult(state.status, False, 0.0, state.last_transition_reason)

    # 2. Active person occlusion pauses disappearance evaluation (person != theft!)
    if obs.person_overlaps_zone:
        state.status = "occluded"
        state.last_transition_reason = (
            "Person overlaps workstation monitoring zone; treating absence as temporary occlusion."
        )
        return ObjectEvaluationResult(state.status, False, 0.0, state.last_transition_reason)

    # 3. Determine presence from either explicit class count or baseline similarity
    is_present: bool | None = None
    signal_conf = 0.0
    if obs.detected_count is not None:
        state.last_observed_count = int(obs.detected_count)
        is_present = obs.detected_count >= state.expected_count
        signal_conf = 0.85 if not is_present else 0.90
    elif obs.similarity_to_baseline is not None:
        sim = max(0.0, min(1.0, float(obs.similarity_to_baseline)))
        is_present = sim >= obs.baseline_present_threshold
        signal_conf = round(max(0.15, min(0.75, 1.0 - sim)), 3) if not is_present else round(sim, 3)

    if is_present is None:
        return ObjectEvaluationResult(
            state.status,
            False,
            0.0,
            "No object detection count or baseline similarity available.",
        )

    if is_present:
        state.status = "baseline_present"
        state.consecutive_missing_frames = 0
        state.missing_since = None
        state.removal_alert_emitted = False
        state.last_transition_reason = "Expected baseline presence observed."
        return ObjectEvaluationResult(state.status, False, signal_conf, state.last_transition_reason)

    # 4. Object appears missing under clear visibility with no occlusion
    state.consecutive_missing_frames += 1
    if state.missing_since is None:
        state.missing_since = ts
    missing_seconds = max(0.0, (ts - state.missing_since).total_seconds())

    frames_met = state.consecutive_missing_frames >= max(1, int(obs.confirmation_frames))
    time_met = missing_seconds >= max(0.0, float(obs.confirmation_seconds))

    if frames_met and time_met:
        state.status = "possible_removal"
        should_emit = not state.removal_alert_emitted
        state.removal_alert_emitted = True
        state.last_transition_reason = (
            f"Confirmed absence across {state.consecutive_missing_frames} frames "
            f"({missing_seconds:.1f}s) under clear visibility with no occlusion."
        )
        return ObjectEvaluationResult(state.status, should_emit, signal_conf, state.last_transition_reason)

    state.status = "missing_pending_confirmation"
    state.last_transition_reason = (
        f"Absence detected ({state.consecutive_missing_frames}/{obs.confirmation_frames} frames, "
        f"{missing_seconds:.1f}/{obs.confirmation_seconds:.1f}s); awaiting confirmation."
    )
    return ObjectEvaluationResult(state.status, False, signal_conf, state.last_transition_reason)


# ---------------------------------------------------------------------------
# Notification Retry Policy
# ---------------------------------------------------------------------------


def compute_retry_backoff_seconds(
    retry_count: int,
    *,
    base_seconds: int = 30,
    max_seconds: int = 1800,
) -> int:
    """Exponential retry backoff clamped to ``max_seconds``."""
    exponent = max(0, min(10, int(retry_count)))
    return min(max(1, int(max_seconds)), max(1, int(base_seconds)) * (2**exponent))
