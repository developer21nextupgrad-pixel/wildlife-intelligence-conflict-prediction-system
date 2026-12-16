"""Pure-Python core domain engine for WICPS Night Watch & Smart Emergency Alert System.

Intentionally depends ONLY on the Python standard library so all scheduling, timezone,
midnight-crossing, override precedence, spatial polygon/proximity, validation, explainable
heuristic risk scoring, deduplication fingerprint, cooldown, and critical-bypass invariants
can be deterministically verified via ``unittest`` without ML or database runtimes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time as dt_time, timedelta, timezone
import hashlib
import math
import re
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# Default Night Watch schedule constants
DEFAULT_NIGHT_WATCH_START = "23:00"
DEFAULT_NIGHT_WATCH_END = "06:00"
DEFAULT_NIGHT_WATCH_TIMEZONE = "Asia/Kolkata"
NIGHT_WATCH_SCORING_VERSION = "night_watch_heuristic_v1.0"

NIGHT_WATCH_HEURISTIC_DISCLAIMER = (
    "Heuristic risk assessment (0-100) derived from available WICPS telemetry, spatial zone, "
    "and historical conflict context — NOT a calibrated probability and NOT a confirmed incident. "
    "Unverified detections require officer review before field escalation."
)

# Extensible canonical Night Watch event categories
EVENT_CATEGORY_ELEPHANT = "ELEPHANT_MOVEMENT"
EVENT_CATEGORY_TIGER = "TIGER_MOVEMENT"
EVENT_CATEGORY_LEOPARD = "LEOPARD_MOVEMENT"
EVENT_CATEGORY_OTHER_WILDLIFE = "OTHER_WILDLIFE_MOVEMENT"
EVENT_CATEGORY_HUMAN_ENTRY = "HUMAN_ENTRY"
EVENT_CATEGORY_VEHICLE = "VEHICLE_MOVEMENT"
EVENT_CATEGORY_FIRE = "FIRE_DETECTION"
EVENT_CATEGORY_SMOKE = "SMOKE_DETECTION"
EVENT_CATEGORY_CAMERA_TAMPERING = "CAMERA_TAMPERING"
EVENT_CATEGORY_CAMERA_OFFLINE = "CAMERA_OFFLINE"
EVENT_CATEGORY_UNUSUAL_ACTIVITY = "UNUSUAL_ACTIVITY"
EVENT_CATEGORY_OTHER = "OTHER"

ALL_EVENT_CATEGORIES: frozenset[str] = frozenset(
    {
        EVENT_CATEGORY_ELEPHANT,
        EVENT_CATEGORY_TIGER,
        EVENT_CATEGORY_LEOPARD,
        EVENT_CATEGORY_OTHER_WILDLIFE,
        EVENT_CATEGORY_HUMAN_ENTRY,
        EVENT_CATEGORY_VEHICLE,
        EVENT_CATEGORY_FIRE,
        EVENT_CATEGORY_SMOKE,
        EVENT_CATEGORY_CAMERA_TAMPERING,
        EVENT_CATEGORY_CAMERA_OFFLINE,
        EVENT_CATEGORY_UNUSUAL_ACTIVITY,
        EVENT_CATEGORY_OTHER,
    }
)

# Honest capability declaration grounded in actual WICPS models & services:
# - MegaDetector v5a + Google SpeciesNet v4.0.3a detect animal (species-classified), human, and vehicle.
# - Live CCTV worker monitors RTSP stream connectivity (CAMERA_OFFLINE).
# - Fire, smoke, and visual camera tampering do NOT have native ML models in WICPS yet;
#   they are supported strictly through the extensible external/manual adapter seam.
NATIVE_SUPPORTED_EVENT_CATEGORIES: frozenset[str] = frozenset(
    {
        EVENT_CATEGORY_ELEPHANT,
        EVENT_CATEGORY_TIGER,
        EVENT_CATEGORY_LEOPARD,
        EVENT_CATEGORY_OTHER_WILDLIFE,
        EVENT_CATEGORY_HUMAN_ENTRY,
        EVENT_CATEGORY_VEHICLE,
        EVENT_CATEGORY_CAMERA_OFFLINE,
        EVENT_CATEGORY_UNUSUAL_ACTIVITY,
        EVENT_CATEGORY_OTHER,
    }
)

EXTERNAL_ADAPTER_ONLY_CATEGORIES: frozenset[str] = frozenset(
    {
        EVENT_CATEGORY_FIRE,
        EVENT_CATEGORY_SMOKE,
        EVENT_CATEGORY_CAMERA_TAMPERING,
    }
)

SUPPORTED_EVENT_SOURCES: frozenset[str] = frozenset(
    {
        "live_cctv",
        "video_detection",
        "animal_detection",
        "incident",
        "sighting",
        "camera_monitoring",
        "wildlife_prediction",
        "external_adapter",
    }
)

# Event processing statuses
PROC_STATUS_QUEUED = "queued"
PROC_STATUS_PROCESSING = "processing"
PROC_STATUS_ALERT_CREATED = "alert_created"
PROC_STATUS_SUPPRESSED_DUPLICATE = "suppressed_duplicate"
PROC_STATUS_SUPPRESSED_COOLDOWN = "suppressed_cooldown"
PROC_STATUS_OUTSIDE_SCHEDULE = "outside_schedule"
PROC_STATUS_ZONE_INACTIVE = "zone_inactive"
PROC_STATUS_LOW_RISK_LOGGED = "low_risk_logged"
PROC_STATUS_REJECTED = "rejected"
PROC_STATUS_FAILED = "failed"
PROC_STATUS_DEAD_LETTER = "dead_letter"

RISK_CATEGORY_CRITICAL = "Critical"
RISK_CATEGORY_HIGH = "High"
RISK_CATEGORY_MEDIUM = "Medium"
RISK_CATEGORY_LOW = "Low"

SEVERITY_RANK: dict[str, int] = {
    RISK_CATEGORY_CRITICAL: 4,
    RISK_CATEGORY_HIGH: 3,
    RISK_CATEGORY_MEDIUM: 2,
    "Moderate": 2,
    RISK_CATEGORY_LOW: 1,
}

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm_time(raw: str) -> dt_time:
    """Parse strict 24-hour ``HH:MM`` time string into a ``datetime.time`` object."""
    cleaned = str(raw or "").strip()
    match = _HHMM_RE.match(cleaned)
    if not match:
        raise ValueError(f"Invalid time '{raw}'. Expected 24-hour HH:MM format (00:00-23:59).")
    return dt_time(hour=int(match.group(1)), minute=int(match.group(2)), second=0)


def validate_timezone_name(tz_name: str) -> ZoneInfo:
    """Validate and return an IANA ``ZoneInfo`` instance; never falls back to server local tz."""
    cleaned = str(tz_name or "").strip()
    if not cleaned:
        raise ValueError("Timezone name is required (e.g. 'Asia/Kolkata').")
    try:
        return ZoneInfo(cleaned)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unknown IANA timezone '{cleaned}'.") from exc


def normalize_event_category(
    raw_category: str | None = None,
    *,
    species: str | None = None,
    detector_category: str | None = None,
) -> str:
    """Map raw category / species / MegaDetector label to a canonical NightWatch event category."""
    if raw_category and raw_category.strip():
        cand = raw_category.strip().upper().replace(" ", "_").replace("-", "_")
        if cand in ALL_EVENT_CATEGORIES:
            return cand

    det_cat = (detector_category or "").strip().lower()
    if det_cat in {"human", "person"}:
        return EVENT_CATEGORY_HUMAN_ENTRY
    if det_cat == "vehicle":
        return EVENT_CATEGORY_VEHICLE

    sp = (species or "").strip().lower()
    if "elephant" in sp:
        return EVENT_CATEGORY_ELEPHANT
    if "tiger" in sp:
        return EVENT_CATEGORY_TIGER
    if "leopard" in sp or "panther" in sp:
        return EVENT_CATEGORY_LEOPARD
    if sp in {"human", "person", "homo sapiens"}:
        return EVENT_CATEGORY_HUMAN_ENTRY
    if sp in {"vehicle", "truck", "car", "jeep", "bike", "motorcycle"}:
        return EVENT_CATEGORY_VEHICLE
    if sp:
        return EVENT_CATEGORY_OTHER_WILDLIFE
    return EVENT_CATEGORY_OTHER


def get_detection_capability_matrix() -> dict[str, dict[str, Any]]:
    """Honest capability matrix describing which event categories are natively detected vs adapter-only."""
    matrix: dict[str, dict[str, Any]] = {}
    native_sources: dict[str, str] = {
        EVENT_CATEGORY_ELEPHANT: "MegaDetector v5a + Google SpeciesNet v4.0.3a (live CCTV, video, photo, sightings, incidents)",
        EVENT_CATEGORY_TIGER: "MegaDetector v5a + Google SpeciesNet v4.0.3a (live CCTV, video, photo, sightings, incidents)",
        EVENT_CATEGORY_LEOPARD: "MegaDetector v5a + Google SpeciesNet v4.0.3a (live CCTV, video, photo, sightings, incidents)",
        EVENT_CATEGORY_OTHER_WILDLIFE: "MegaDetector v5a + Google SpeciesNet v4.0.3a (live CCTV, video, photo, sightings, incidents)",
        EVENT_CATEGORY_HUMAN_ENTRY: "MegaDetector v5a 'human' detector class (live CCTV, video, photo)",
        EVENT_CATEGORY_VEHICLE: "MegaDetector v5a 'vehicle' detector class (live CCTV, video, photo)",
        EVENT_CATEGORY_CAMERA_OFFLINE: "Live CCTV worker connection telemetry & camera heartbeat monitoring",
        EVENT_CATEGORY_UNUSUAL_ACTIVITY: "Repeated movement & corridor anomaly aggregation over sightings/detections",
        EVENT_CATEGORY_OTHER: "Manual/incident/external adapter events",
    }
    for cat in sorted(ALL_EVENT_CATEGORIES):
        is_native = cat in NATIVE_SUPPORTED_EVENT_CATEGORIES
        matrix[cat] = {
            "native_model_supported": is_native,
            "adapter_extensible": True,
            "capability_note": (
                native_sources[cat]
                if is_native
                else (
                    "No native ML model exists in WICPS for this category yet; "
                    "accepted only via extensible external_adapter / manual event sources."
                )
            ),
        }
    return matrix


# ---------------------------------------------------------------------------
# Night Watch Scheduler (Event-Timestamp & Timezone-Aware, Midnight-Crossing)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ScheduleDefinition:
    """In-memory representation of a Night Watch schedule (decoupled from SQLAlchemy)."""

    schedule_id: str | None
    name: str
    scope_type: str = "global"  # "global" | "forest_range" | "risk_zone"
    forest_range: str | None = None
    risk_zone_id: str | None = None
    start_time: str = DEFAULT_NIGHT_WATCH_START
    end_time: str = DEFAULT_NIGHT_WATCH_END
    timezone_name: str = DEFAULT_NIGHT_WATCH_TIMEZONE
    day_type: str = "all"  # "all" | "weekday" | "weekend" | "custom"
    days_of_week: tuple[int, ...] | None = None  # 0=Mon .. 6=Sun
    enabled: bool = True
    priority: int = 100
    overrides: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class ScheduleEvaluationResult:
    is_active: bool
    matched_schedule_id: str | None
    matched_schedule_name: str | None
    scope_type: str
    timezone_name: str
    event_local_iso: str
    shift_date: str
    window_start: str
    window_end: str
    override_applied: bool
    reason: str


def _time_in_window(local_t: dt_time, start_t: dt_time, end_t: dt_time) -> tuple[bool, bool]:
    """Check if ``local_t`` falls inside ``[start_t, end_t)`` handling midnight crossings.

    Returns ``(is_inside, belongs_to_previous_day_shift)``.
    Exact boundaries:
      - ``local_t == start_t`` -> INSIDE (inclusive start)
      - ``local_t == end_t``   -> OUTSIDE (exclusive end)
    """
    if start_t == end_t:
        # 24-hour continuous watch window (e.g. 00:00 -> 00:00)
        return True, False
    if start_t > end_t:
        # Crosses midnight, e.g. 23:00 -> 06:00
        if local_t >= start_t:
            return True, False
        if local_t < end_t:
            return True, True
        return False, False
    # Same-day window, e.g. 01:00 -> 05:00
    return (start_t <= local_t < end_t), False


def _day_matches_schedule(shift_weekday: int, day_type: str, days_of_week: tuple[int, ...] | None) -> bool:
    dt_norm = (day_type or "all").strip().lower()
    if dt_norm == "all":
        return True
    if dt_norm == "weekday":
        return shift_weekday in {0, 1, 2, 3, 4}
    if dt_norm == "weekend":
        return shift_weekday in {5, 6}
    if dt_norm == "custom" and days_of_week:
        return shift_weekday in set(days_of_week)
    return True


def _parse_iso_dt_aware(raw: Any, fallback_tz: ZoneInfo) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=fallback_tz)
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt_val = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt_val if dt_val.tzinfo is not None else dt_val.replace(tzinfo=fallback_tz)


def _evaluate_overrides(
    overrides: tuple[dict[str, Any], ...],
    *,
    event_ts_utc: datetime,
    local_dt: datetime,
    shift_date: date,
    tz: ZoneInfo,
) -> dict[str, Any] | None:
    """Return the first matching active override (temporary datetime window or holiday/special date)."""
    local_date_str = local_dt.date().isoformat()
    shift_date_str = shift_date.isoformat()

    for ov in overrides:
        if not isinstance(ov, dict):
            continue
        if ov.get("enabled") is False:
            continue

        # 1. Explicit temporary datetime window override: start_at <= event_ts < end_at
        start_at = _parse_iso_dt_aware(ov.get("start_at"), tz)
        end_at = _parse_iso_dt_aware(ov.get("end_at"), tz)
        if start_at is not None and end_at is not None:
            if start_at.astimezone(timezone.utc) <= event_ts_utc < end_at.astimezone(timezone.utc):
                return ov
            continue

        # 2. Holiday / special-duty date override (matches local_date or midnight-crossing shift_date)
        ov_date = str(ov.get("date") or ov.get("special_date") or "").strip()
        if ov_date and ov_date in {local_date_str, shift_date_str}:
            return ov

    return None


def _schedule_applies_to_target(
    sched: ScheduleDefinition,
    *,
    forest_range: str | None,
    risk_zone_id: str | None,
) -> int | None:
    """Return scope specificity rank (3=zone, 2=range, 1=global) or None if non-matching."""
    scope = (sched.scope_type or "global").strip().lower()
    if scope == "risk_zone":
        if risk_zone_id and sched.risk_zone_id and str(sched.risk_zone_id) == str(risk_zone_id):
            return 3
        return None
    if scope == "forest_range":
        if (
            forest_range
            and sched.forest_range
            and sched.forest_range.strip().lower() == forest_range.strip().lower()
        ):
            return 2
        return None
    if scope == "global":
        return 1
    return None


def evaluate_night_watch_schedule(
    event_timestamp: datetime,
    *,
    schedules: list[ScheduleDefinition] | tuple[ScheduleDefinition, ...] = (),
    forest_range: str | None = None,
    risk_zone_id: str | None = None,
    default_start_time: str = DEFAULT_NIGHT_WATCH_START,
    default_end_time: str = DEFAULT_NIGHT_WATCH_END,
    default_timezone: str = DEFAULT_NIGHT_WATCH_TIMEZONE,
) -> ScheduleEvaluationResult:
    """Evaluate whether ``event_timestamp`` falls within an active Night Watch schedule.

    CRITICAL INVARIANTS:
    - Uses ONLY ``event_timestamp`` (never processing time or server local timezone).
    - Requires timezone-aware ``event_timestamp`` (raises ValueError if naive).
    - Precedence: ``risk_zone`` > ``forest_range`` > ``global`` > built-in default (23:00-06:00 IST).
    - Within the same scope, prefers schedules matching the shift's weekday/weekend and higher priority.
    - Respects explicit disabled schedules (a disabled zone/range schedule disables that scope)
      and temporary/holiday overrides.
    """
    if event_timestamp is None or event_timestamp.tzinfo is None:
        raise ValueError("event_timestamp must be a timezone-aware datetime.")

    event_utc = event_timestamp.astimezone(timezone.utc)

    # Filter schedules matching target scope (zone / range / global)
    candidates: list[tuple[int, ScheduleDefinition]] = []
    for sched in schedules:
        rank = _schedule_applies_to_target(
            sched,
            forest_range=forest_range,
            risk_zone_id=risk_zone_id,
        )
        if rank is not None:
            candidates.append((rank, sched))

    # Determine highest matching scope level (zone overrides range overrides global)
    if candidates:
        max_scope_rank = max(rank for rank, _ in candidates)
        scoped_schedules = [s for rank, s in candidates if rank == max_scope_rank]
    else:
        scoped_schedules = [
            ScheduleDefinition(
                schedule_id=None,
                name="Default Night Watch (23:00-06:00 IST)",
                scope_type="global",
                start_time=default_start_time,
                end_time=default_end_time,
                timezone_name=default_timezone,
                day_type="all",
                enabled=True,
                priority=0,
            )
        ]

    # Sort highest priority first, enabled schedules before disabled when day_types differ
    scoped_schedules.sort(key=lambda s: (int(s.priority), 1 if s.day_type != "all" else 0), reverse=True)

    # First pass: check if any schedule in this winning scope has a matching active override
    for sched in scoped_schedules:
        tz = validate_timezone_name(sched.timezone_name)
        local_dt = event_utc.astimezone(tz)
        start_t = parse_hhmm_time(sched.start_time)
        end_t = parse_hhmm_time(sched.end_time)
        _, prev_day = _time_in_window(local_dt.time(), start_t, end_t)
        shift_date = (local_dt.date() - timedelta(days=1)) if prev_day else local_dt.date()

        override = _evaluate_overrides(
            sched.overrides,
            event_ts_utc=event_utc,
            local_dt=local_dt,
            shift_date=shift_date,
            tz=tz,
        )
        if override is not None:
            mode = str(override.get("mode") or "custom_window").strip().lower()
            ov_reason = str(override.get("reason") or "Temporary/holiday schedule override").strip()
            if mode == "force_inactive":
                return ScheduleEvaluationResult(
                    is_active=False,
                    matched_schedule_id=sched.schedule_id,
                    matched_schedule_name=sched.name,
                    scope_type=sched.scope_type,
                    timezone_name=sched.timezone_name,
                    event_local_iso=local_dt.isoformat(),
                    shift_date=shift_date.isoformat(),
                    window_start=sched.start_time,
                    window_end=sched.end_time,
                    override_applied=True,
                    reason=f"Override disabled monitoring: {ov_reason}",
                )
            if mode == "force_active":
                return ScheduleEvaluationResult(
                    is_active=True,
                    matched_schedule_id=sched.schedule_id,
                    matched_schedule_name=sched.name,
                    scope_type=sched.scope_type,
                    timezone_name=sched.timezone_name,
                    event_local_iso=local_dt.isoformat(),
                    shift_date=shift_date.isoformat(),
                    window_start=str(override.get("start_time") or sched.start_time),
                    window_end=str(override.get("end_time") or sched.end_time),
                    override_applied=True,
                    reason=f"Override force-enabled monitoring: {ov_reason}",
                )
            # custom_window override
            ov_start_str = str(override.get("start_time") or sched.start_time)
            ov_end_str = str(override.get("end_time") or sched.end_time)
            ov_start = parse_hhmm_time(ov_start_str)
            ov_end = parse_hhmm_time(ov_end_str)
            inside, _ = _time_in_window(local_dt.time(), ov_start, ov_end)
            return ScheduleEvaluationResult(
                is_active=inside,
                matched_schedule_id=sched.schedule_id,
                matched_schedule_name=sched.name,
                scope_type=sched.scope_type,
                timezone_name=sched.timezone_name,
                event_local_iso=local_dt.isoformat(),
                shift_date=shift_date.isoformat(),
                window_start=ov_start_str,
                window_end=ov_end_str,
                override_applied=True,
                reason=(
                    f"Within override window {ov_start_str}-{ov_end_str} ({sched.timezone_name}): {ov_reason}"
                    if inside
                    else f"Outside override window {ov_start_str}-{ov_end_str} ({sched.timezone_name}): {ov_reason}"
                ),
            )

    # Second pass: evaluate normal weekday/weekend/all schedules in this winning scope
    first_evaluated: ScheduleEvaluationResult | None = None
    for sched in scoped_schedules:
        tz = validate_timezone_name(sched.timezone_name)
        local_dt = event_utc.astimezone(tz)
        start_t = parse_hhmm_time(sched.start_time)
        end_t = parse_hhmm_time(sched.end_time)
        inside_window, prev_day = _time_in_window(local_dt.time(), start_t, end_t)

        # For midnight-crossing schedules (e.g. 23:00-06:00), 02:00 on Saturday belongs to
        # the Friday night shift so weekday vs weekend rules evaluate consistently across midnight.
        shift_date = (local_dt.date() - timedelta(days=1)) if prev_day else local_dt.date()
        day_matches = _day_matches_schedule(shift_date.weekday(), sched.day_type, sched.days_of_week)

        if not day_matches:
            continue

        if not sched.enabled:
            res = ScheduleEvaluationResult(
                is_active=False,
                matched_schedule_id=sched.schedule_id,
                matched_schedule_name=sched.name,
                scope_type=sched.scope_type,
                timezone_name=sched.timezone_name,
                event_local_iso=local_dt.isoformat(),
                shift_date=shift_date.isoformat(),
                window_start=sched.start_time,
                window_end=sched.end_time,
                override_applied=False,
                reason=f"Schedule '{sched.name}' is disabled for {sched.scope_type}.",
            )
            return res

        if inside_window:
            return ScheduleEvaluationResult(
                is_active=True,
                matched_schedule_id=sched.schedule_id,
                matched_schedule_name=sched.name,
                scope_type=sched.scope_type,
                timezone_name=sched.timezone_name,
                event_local_iso=local_dt.isoformat(),
                shift_date=shift_date.isoformat(),
                window_start=sched.start_time,
                window_end=sched.end_time,
                override_applied=False,
                reason=(
                    f"Event time {local_dt.strftime('%H:%M:%S')} ({sched.timezone_name}) is inside "
                    f"active window {sched.start_time}-{sched.end_time} ({sched.day_type})."
                ),
            )

        if first_evaluated is None:
            first_evaluated = ScheduleEvaluationResult(
                is_active=False,
                matched_schedule_id=sched.schedule_id,
                matched_schedule_name=sched.name,
                scope_type=sched.scope_type,
                timezone_name=sched.timezone_name,
                event_local_iso=local_dt.isoformat(),
                shift_date=shift_date.isoformat(),
                window_start=sched.start_time,
                window_end=sched.end_time,
                override_applied=False,
                reason=(
                    f"Event time {local_dt.strftime('%H:%M:%S')} ({sched.timezone_name}) is outside "
                    f"monitoring window {sched.start_time}-{sched.end_time}."
                ),
            )

    if first_evaluated is not None:
        return first_evaluated

    # Scope had only non-matching day_type schedules (e.g. weekend-only schedule evaluated on Tuesday)
    ref = scoped_schedules[0]
    tz = validate_timezone_name(ref.timezone_name)
    local_dt = event_utc.astimezone(tz)
    return ScheduleEvaluationResult(
        is_active=False,
        matched_schedule_id=ref.schedule_id,
        matched_schedule_name=ref.name,
        scope_type=ref.scope_type,
        timezone_name=ref.timezone_name,
        event_local_iso=local_dt.isoformat(),
        shift_date=local_dt.date().isoformat(),
        window_start=ref.start_time,
        window_end=ref.end_time,
        override_applied=False,
        reason=f"No active schedule applies on {local_dt.strftime('%A')} for scope '{ref.scope_type}'.",
    )


# ---------------------------------------------------------------------------
# Pure-Python Spatial Geometry Helpers (SQLite + Unit Test Parity with PostGIS)
# ---------------------------------------------------------------------------


def haversine_distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    earth_radius_km = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    a = min(1.0, max(0.0, a))
    return earth_radius_km * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def _point_on_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float, eps: float = 1e-9) -> bool:
    cross = (py - ay) * (bx - ax) - (px - ax) * (by - ay)
    if abs(cross) > eps:
        return False
    dot = (px - ax) * (bx - ax) + (py - ay) * (by - ay)
    if dot < -eps:
        return False
    sq_len = (bx - ax) ** 2 + (by - ay) ** 2
    return dot <= sq_len + eps


def point_in_polygon(lat: float, lng: float, polygon_lat_lng: list[list[float]] | tuple[tuple[float, float], ...]) -> bool:
    """Ray-casting point-in-polygon over WICPS ``[[lat, lng], ...]`` ring coordinates."""
    if not polygon_lat_lng or len(polygon_lat_lng) < 3:
        return False
    pts = [(float(pt[0]), float(pt[1])) for pt in polygon_lat_lng if len(pt) >= 2]
    if len(pts) < 3:
        return False
    if pts[0] != pts[-1]:
        pts.append(pts[0])

    inside = False
    for i in range(len(pts) - 1):
        y1, x1 = pts[i]
        y2, x2 = pts[i + 1]
        if _point_on_segment(lng, lat, x1, y1, x2, y2):
            return True
        if (y1 > lat) != (y2 > lat):
            x_intersect = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lng <= x_intersect:
                inside = not inside
    return inside


def distance_to_polygon_km(
    lat: float,
    lng: float,
    polygon_lat_lng: list[list[float]] | tuple[tuple[float, float], ...],
) -> float:
    """Return 0.0 if point is inside polygon, else minimum approximate distance (km) to boundary."""
    if point_in_polygon(lat, lng, polygon_lat_lng):
        return 0.0
    if not polygon_lat_lng:
        return float("inf")

    pts = [(float(pt[0]), float(pt[1])) for pt in polygon_lat_lng if len(pt) >= 2]
    if len(pts) < 2:
        return float("inf")
    if pts[0] != pts[-1]:
        pts.append(pts[0])

    cos_lat = max(0.01, math.cos(math.radians(lat)))
    km_per_deg_lat = 111.132
    km_per_deg_lng = 111.320 * cos_lat

    min_dist = float("inf")
    for i in range(len(pts) - 1):
        lat1, lng1 = pts[i]
        lat2, lng2 = pts[i + 1]
        ax, ay = (lng1 - lng) * km_per_deg_lng, (lat1 - lat) * km_per_deg_lat
        bx, by = (lng2 - lng) * km_per_deg_lng, (lat2 - lat) * km_per_deg_lat
        dx, dy = bx - ax, by - ay
        seg_len_sq = dx * dx + dy * dy
        if seg_len_sq <= 1e-12:
            dist = math.hypot(ax, ay)
        else:
            t = max(0.0, min(1.0, -(ax * dx + ay * dy) / seg_len_sq))
            proj_x, proj_y = ax + t * dx, ay + t * dy
            dist = math.hypot(proj_x, proj_y)
        if dist < min_dist:
            min_dist = dist
    return round(min_dist, 4)


# ---------------------------------------------------------------------------
# Event Validation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EventValidationResult:
    is_valid: bool
    rejection_code: str | None = None
    rejection_reason: str | None = None


def validate_night_watch_event_input(
    *,
    source_type: str | None,
    event_category: str | None,
    event_timestamp: datetime | None,
    latitude: float | None,
    longitude: float | None,
    confidence_score: float | None,
    min_confidence_threshold: float = 0.45,
    now_utc: datetime | None = None,
    max_future_skew_minutes: int = 15,
    require_confidence_for_ai_sources: bool = True,
) -> EventValidationResult:
    """Validate structure, source, timestamp, coordinates, category, and confidence.

    Never fabricates missing fields; returns an explicit rejection reason for audit logging.
    """
    src = (source_type or "").strip().lower()
    if not src or src not in SUPPORTED_EVENT_SOURCES:
        return EventValidationResult(
            is_valid=False,
            rejection_code="invalid_source",
            rejection_reason=f"Unsupported or missing event source_type '{source_type}'.",
        )

    cat = (event_category or "").strip().upper()
    if not cat or cat not in ALL_EVENT_CATEGORIES:
        return EventValidationResult(
            is_valid=False,
            rejection_code="invalid_category",
            rejection_reason=f"Unsupported or missing event_category '{event_category}'.",
        )

    # Native ML sources cannot fabricate unsupported categories (fire/smoke/tampering)
    if (
        cat in EXTERNAL_ADAPTER_ONLY_CATEGORIES
        and src in {"live_cctv", "video_detection", "animal_detection"}
    ):
        return EventValidationResult(
            is_valid=False,
            rejection_code="unsupported_native_capability",
            rejection_reason=(
                f"Event category '{cat}' is not supported by native WICPS vision models "
                f"(source='{src}'). Use 'external_adapter' with a dedicated sensor/model."
            ),
        )

    if event_timestamp is None:
        return EventValidationResult(
            is_valid=False,
            rejection_code="missing_timestamp",
            rejection_reason="Event is missing required occurrence timestamp (event_timestamp).",
        )
    if event_timestamp.tzinfo is None:
        return EventValidationResult(
            is_valid=False,
            rejection_code="naive_timestamp",
            rejection_reason="Event timestamp must be timezone-aware (ISO-8601 with offset or 'Z').",
        )

    ref_now = now_utc or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    if event_timestamp.astimezone(timezone.utc) > ref_now + timedelta(minutes=max_future_skew_minutes):
        return EventValidationResult(
            is_valid=False,
            rejection_code="future_timestamp",
            rejection_reason=(
                f"Event timestamp {event_timestamp.isoformat()} is more than "
                f"{max_future_skew_minutes} minutes in the future."
            ),
        )

    if latitude is None or longitude is None:
        return EventValidationResult(
            is_valid=False,
            rejection_code="missing_coordinates",
            rejection_reason="Event is missing valid geographic coordinates (latitude/longitude).",
        )
    try:
        lat_f = float(latitude)
        lng_f = float(longitude)
    except (TypeError, ValueError):
        return EventValidationResult(
            is_valid=False,
            rejection_code="invalid_coordinates",
            rejection_reason="Event latitude/longitude must be numeric.",
        )

    if not (math.isfinite(lat_f) and math.isfinite(lng_f)):
        return EventValidationResult(
            is_valid=False,
            rejection_code="non_finite_coordinates",
            rejection_reason="Event latitude/longitude must be finite numbers.",
        )
    if lat_f < -90.0 or lat_f > 90.0 or lng_f < -180.0 or lng_f > 180.0:
        return EventValidationResult(
            is_valid=False,
            rejection_code="out_of_range_coordinates",
            rejection_reason=f"Coordinates ({lat_f}, {lng_f}) are outside valid WGS84 bounds.",
        )
    if abs(lat_f) < 1e-9 and abs(lng_f) < 1e-9:
        return EventValidationResult(
            is_valid=False,
            rejection_code="null_island_coordinates",
            rejection_reason="Coordinates (0.0, 0.0) rejected as invalid placeholder GPS.",
        )

    ai_sources = {"live_cctv", "video_detection", "animal_detection"}
    if confidence_score is not None:
        try:
            conf_f = float(confidence_score)
        except (TypeError, ValueError):
            return EventValidationResult(
                is_valid=False,
                rejection_code="invalid_confidence",
                rejection_reason="confidence_score must be a numeric value between 0.0 and 1.0.",
            )
        if not math.isfinite(conf_f) or conf_f < 0.0 or conf_f > 1.0:
            return EventValidationResult(
                is_valid=False,
                rejection_code="out_of_range_confidence",
                rejection_reason=f"confidence_score ({conf_f}) must be within [0.0, 1.0].",
            )
        if src in ai_sources and conf_f < float(min_confidence_threshold):
            return EventValidationResult(
                is_valid=False,
                rejection_code="below_confidence_threshold",
                rejection_reason=(
                    f"Detection confidence {conf_f:.2f} is below zone/system threshold "
                    f"{float(min_confidence_threshold):.2f}."
                ),
            )
    elif require_confidence_for_ai_sources and src in ai_sources:
        return EventValidationResult(
            is_valid=False,
            rejection_code="missing_confidence",
            rejection_reason=f"AI detection source '{src}' requires a valid confidence_score.",
        )

    return EventValidationResult(is_valid=True)


# ---------------------------------------------------------------------------
# Explainable Heuristic Risk Assessment Engine
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RiskAssessmentInput:
    event_category: str
    species: str | None = None
    confidence_score: float | None = None
    source_type: str = "live_cctv"
    is_verified_source: bool = False
    nearest_village_name: str | None = None
    nearest_village_distance_km: float | None = None
    village_population: int | None = None
    solar_fence_breached: bool = False
    zone_name: str | None = None
    zone_risk_level: str | None = None
    zone_risk_score: float | None = None
    zone_is_restricted: bool = False
    zone_severity_override: str | None = None
    inside_zone_polygon: bool = False
    historical_incidents_count: int = 0
    severe_incidents_count: int = 0
    human_injury_incidents_count: int = 0
    livestock_loss_incidents_count: int = 0
    recent_sightings_24h: int = 0
    repeated_movement_count: int = 0
    prediction_risk_score: float | None = None


@dataclass(frozen=True)
class RiskAssessmentResult:
    risk_score: float
    risk_category: str
    scoring_version: str
    is_heuristic_score: bool
    calibrated_probability: None
    unverified_detection: bool
    confirmed_incident: bool
    risk_factors: list[dict[str, Any]]
    supporting_evidence: dict[str, Any]
    decision_explanation: str
    requires_alert: bool


_CATEGORY_HAZARD_WEIGHTS: dict[str, float] = {
    EVENT_CATEGORY_FIRE: 34.0,
    EVENT_CATEGORY_TIGER: 33.0,
    EVENT_CATEGORY_ELEPHANT: 31.0,
    EVENT_CATEGORY_LEOPARD: 29.0,
    EVENT_CATEGORY_SMOKE: 27.0,
    EVENT_CATEGORY_HUMAN_ENTRY: 26.0,
    EVENT_CATEGORY_VEHICLE: 22.0,
    EVENT_CATEGORY_CAMERA_TAMPERING: 22.0,
    EVENT_CATEGORY_CAMERA_OFFLINE: 18.0,
    EVENT_CATEGORY_UNUSUAL_ACTIVITY: 19.0,
    EVENT_CATEGORY_OTHER_WILDLIFE: 14.0,
    EVENT_CATEGORY_OTHER: 12.0,
}

_ZONE_LEVEL_POINTS: dict[str, float] = {
    "critical": 14.0,
    "high": 11.0,
    "medium": 7.0,
    "moderate": 7.0,
    "low": 3.0,
}


def assess_night_watch_risk(inp: RiskAssessmentInput) -> RiskAssessmentResult:
    """Compute an explainable, deterministic heuristic Night Watch risk score (0-100).

    Explicit safeguards:
    - Heuristic score only (`is_heuristic_score=True`, `calibrated_probability=None`).
    - Unverified AI detections are NEVER classified as confirmed incidents.
    - Existing WICPS conflict prediction scores are consumed read-only as a bounded context factor.
    """
    cat = normalize_event_category(inp.event_category, species=inp.species)
    factors: list[dict[str, Any]] = []
    total = 0.0

    # 1. Event category & species hazard (0..34)
    cat_pts = _CATEGORY_HAZARD_WEIGHTS.get(cat, 14.0)
    sp_lower = (inp.species or "").strip().lower()
    if cat == EVENT_CATEGORY_OTHER_WILDLIFE and any(k in sp_lower for k in ("bear", "gaur")):
        cat_pts = 20.0
    total += cat_pts
    factors.append(
        {
            "factor": "event_category_hazard",
            "max_points": 34.0,
            "contribution": round(cat_pts, 2),
            "raw_value": {"event_category": cat, "species": inp.species},
            "detail": f"Base night-watch hazard weight for {cat}" + (f" ({inp.species})" if inp.species else ""),
        }
    )

    # 2. Detection confidence (0..12)
    if inp.confidence_score is not None:
        conf_clamped = max(0.0, min(1.0, float(inp.confidence_score)))
        conf_pts = round(conf_clamped * 12.0, 2)
        conf_detail = f"Detection confidence {conf_clamped:.2f}"
    elif inp.source_type in {"incident", "sighting", "camera_monitoring"}:
        conf_pts = 9.0 if inp.is_verified_source else 6.0
        conf_detail = f"Non-ML source '{inp.source_type}' ({'verified' if inp.is_verified_source else 'unverified'})"
    else:
        conf_pts = 4.0
        conf_detail = "No numeric confidence provided; conservative baseline applied"
    total += conf_pts
    factors.append(
        {
            "factor": "detection_confidence",
            "max_points": 12.0,
            "contribution": conf_pts,
            "raw_value": inp.confidence_score,
            "detail": conf_detail,
        }
    )

    # 3. Settlement proximity & human/livestock exposure (0..18)
    dist_km = inp.nearest_village_distance_km
    if dist_km is not None and math.isfinite(dist_km):
        if dist_km <= 0.5:
            prox_pts = 15.0
        elif dist_km <= 1.5:
            prox_pts = 12.0
        elif dist_km <= 3.0:
            prox_pts = 8.0
        elif dist_km <= 6.0:
            prox_pts = 4.0
        else:
            prox_pts = 1.0
        if (inp.village_population or 0) >= 500:
            prox_pts += 1.5
        if inp.solar_fence_breached:
            prox_pts += 1.5
        prox_pts = min(18.0, round(prox_pts, 2))
        prox_detail = (
            f"{dist_km:.2f} km from {inp.nearest_village_name or 'nearest village'}"
            + (" (solar fence breached)" if inp.solar_fence_breached else "")
        )
    else:
        prox_pts = 2.0
        prox_detail = "No nearby village record resolved within evaluation radius"
    total += prox_pts
    factors.append(
        {
            "factor": "settlement_proximity_exposure",
            "max_points": 18.0,
            "contribution": prox_pts,
            "raw_value": {
                "nearest_village": inp.nearest_village_name,
                "distance_km": round(dist_km, 3) if dist_km is not None else None,
                "population": inp.village_population,
                "solar_fence_breached": inp.solar_fence_breached,
            },
            "detail": prox_detail,
        }
    )

    # 4. Restricted zone severity & spatial containment (0..14)
    effective_level = (inp.zone_severity_override or inp.zone_risk_level or "").strip().lower()
    zone_pts = _ZONE_LEVEL_POINTS.get(effective_level, 0.0)
    if zone_pts == 0.0 and inp.zone_risk_score is not None:
        zone_pts = round(max(0.0, min(100.0, float(inp.zone_risk_score))) / 100.0 * 11.0, 2)
    if inp.zone_is_restricted and inp.inside_zone_polygon:
        zone_pts = min(14.0, round(zone_pts + 3.0, 2))
    elif inp.zone_is_restricted:
        zone_pts = min(14.0, round(zone_pts + 1.5, 2))
    total += zone_pts
    factors.append(
        {
            "factor": "restricted_zone_severity",
            "max_points": 14.0,
            "contribution": zone_pts,
            "raw_value": {
                "zone_name": inp.zone_name,
                "zone_risk_level": inp.zone_risk_level,
                "severity_override": inp.zone_severity_override,
                "is_restricted": inp.zone_is_restricted,
                "inside_polygon": inp.inside_zone_polygon,
            },
            "detail": (
                f"Inside restricted zone '{inp.zone_name}' ({effective_level or 'scored'})"
                if inp.inside_zone_polygon and inp.zone_name
                else (
                    f"Proximity buffer of zone '{inp.zone_name}'"
                    if inp.zone_name
                    else "Outside configured risk zones"
                )
            ),
        }
    )

    # 5. Historical conflict incidents & human/livestock exposure (0..10)
    inc_pts = min(5.0, inp.historical_incidents_count * 1.0)
    inc_pts += min(3.0, inp.severe_incidents_count * 1.5)
    inc_pts += min(2.0, (inp.human_injury_incidents_count + inp.livestock_loss_incidents_count) * 1.0)
    inc_pts = min(10.0, round(inc_pts, 2))
    total += inc_pts
    factors.append(
        {
            "factor": "historical_conflict_incidents",
            "max_points": 10.0,
            "contribution": inc_pts,
            "raw_value": {
                "historical_incidents_count": inp.historical_incidents_count,
                "severe_incidents_count": inp.severe_incidents_count,
                "human_injury_incidents_count": inp.human_injury_incidents_count,
                "livestock_loss_incidents_count": inp.livestock_loss_incidents_count,
            },
            "detail": (
                f"{inp.historical_incidents_count} historical incident(s) "
                f"({inp.severe_incidents_count} high/critical, "
                f"{inp.human_injury_incidents_count} human-injury, "
                f"{inp.livestock_loss_incidents_count} livestock-loss)"
            ),
        }
    )

    # 6. Recent sightings & repeated movement (0..7)
    rep_pts = min(3.5, inp.recent_sightings_24h * 0.9) + min(3.5, inp.repeated_movement_count * 1.2)
    rep_pts = min(7.0, round(rep_pts, 2))
    total += rep_pts
    factors.append(
        {
            "factor": "recent_sightings_and_repeated_movement",
            "max_points": 7.0,
            "contribution": rep_pts,
            "raw_value": {
                "recent_sightings_24h": inp.recent_sightings_24h,
                "repeated_movement_count": inp.repeated_movement_count,
            },
            "detail": (
                f"{inp.recent_sightings_24h} recent sighting(s) in 24h; "
                f"{inp.repeated_movement_count} repeated movement event(s)"
            ),
        }
    )

    # 7. Existing WICPS prediction engine risk score context (0..5, read-only)
    if inp.prediction_risk_score is not None and math.isfinite(inp.prediction_risk_score):
        pred_pts = round(max(0.0, min(100.0, float(inp.prediction_risk_score))) / 100.0 * 5.0, 2)
        pred_detail = f"Existing WICPS forecast score {float(inp.prediction_risk_score):.1f}/100"
    else:
        pred_pts = 0.0
        pred_detail = "No active WICPS conflict forecast score available for this zone"
    total += pred_pts
    factors.append(
        {
            "factor": "wicps_prediction_context",
            "max_points": 5.0,
            "contribution": pred_pts,
            "raw_value": inp.prediction_risk_score,
            "detail": pred_detail,
        }
    )

    final_score = round(max(0.0, min(100.0, total)), 2)

    if final_score >= 75.0:
        category = RISK_CATEGORY_CRITICAL
    elif final_score >= 55.0:
        category = RISK_CATEGORY_HIGH
    elif final_score >= 30.0:
        category = RISK_CATEGORY_MEDIUM
    else:
        category = RISK_CATEGORY_LOW

    # Immediate life-safety / severe hazard floor when high-confidence tiger/elephant/fire
    # occurs directly at a village boundary (<0.5 km) inside a restricted zone.
    if (
        cat in {EVENT_CATEGORY_ELEPHANT, EVENT_CATEGORY_TIGER, EVENT_CATEGORY_FIRE}
        and (inp.confidence_score is None or inp.confidence_score >= 0.70)
        and dist_km is not None
        and dist_km <= 0.5
        and inp.zone_is_restricted
        and final_score < 75.0
    ):
        final_score = 75.0
        category = RISK_CATEGORY_CRITICAL
        factors.append(
            {
                "factor": "immediate_settlement_safety_floor",
                "max_points": 0.0,
                "contribution": 0.0,
                "raw_value": True,
                "detail": f"Critical floor applied: {cat} within 0.5 km of settlement inside restricted zone.",
            }
        )

    unverified = not inp.is_verified_source
    confirmed_incident = bool(inp.source_type == "incident" and inp.is_verified_source)
    requires_alert = category in {
        RISK_CATEGORY_CRITICAL,
        RISK_CATEGORY_HIGH,
        RISK_CATEGORY_MEDIUM,
    }

    top_contributors = sorted(factors, key=lambda f: float(f["contribution"]), reverse=True)[:3]
    top_summary = "; ".join(f"{f['factor']} (+{f['contribution']:.1f})" for f in top_contributors)
    explanation = (
        f"Night Watch classified {cat}"
        + (f" ({inp.species})" if inp.species else "")
        + f" as {category} risk (heuristic score {final_score:.1f}/100, version {NIGHT_WATCH_SCORING_VERSION}). "
        + f"Primary drivers: {top_summary}. "
        + ("Unverified detection — officer verification required." if unverified else "Verified source record.")
    )

    supporting_evidence: dict[str, Any] = {
        "event_category": cat,
        "species": inp.species,
        "confidence_score": inp.confidence_score,
        "source_type": inp.source_type,
        "unverified_detection": unverified,
        "confirmed_incident": confirmed_incident,
        "is_heuristic_score": True,
        "calibrated_probability": None,
        "calibration_note": NIGHT_WATCH_HEURISTIC_DISCLAIMER,
        "nearest_village_name": inp.nearest_village_name,
        "nearest_village_distance_km": round(dist_km, 3) if dist_km is not None else None,
        "zone_name": inp.zone_name,
        "zone_risk_level": inp.zone_risk_level,
        "zone_is_restricted": inp.zone_is_restricted,
        "inside_zone_polygon": inp.inside_zone_polygon,
        "historical_incidents_count": inp.historical_incidents_count,
        "severe_incidents_count": inp.severe_incidents_count,
        "confirmed_sightings_count": inp.recent_sightings_24h if inp.is_verified_source else 0,
        "provisional_sightings_count": inp.recent_sightings_24h if not inp.is_verified_source else 0,
        "repeated_movement_count": inp.repeated_movement_count,
        "prediction_risk_score": inp.prediction_risk_score,
    }

    return RiskAssessmentResult(
        risk_score=final_score,
        risk_category=category,
        scoring_version=NIGHT_WATCH_SCORING_VERSION,
        is_heuristic_score=True,
        calibrated_probability=None,
        unverified_detection=unverified,
        confirmed_incident=confirmed_incident,
        risk_factors=factors,
        supporting_evidence=supporting_evidence,
        decision_explanation=explanation,
        requires_alert=requires_alert,
    )


# ---------------------------------------------------------------------------
# Stable Event Fingerprinting, Deduplication, Cooldown & Critical Bypass
# ---------------------------------------------------------------------------


def compute_event_fingerprint(
    *,
    event_category: str,
    species: str | None,
    event_timestamp: datetime,
    risk_zone_id: str | None = None,
    latitude: float | None = None,
    longitude: float | None = None,
    camera_id: str | None = None,
    animal_identity_id: str | None = None,
    track_id: int | None = None,
    bucket_minutes: int = 10,
) -> str:
    """Compute a stable SHA-256 event fingerprint for deduplication across burst frames/events."""
    ts_utc = (
        event_timestamp.astimezone(timezone.utc)
        if event_timestamp.tzinfo is not None
        else event_timestamp.replace(tzinfo=timezone.utc)
    )
    bucket_sec = max(60, int(bucket_minutes) * 60)
    bucket_idx = int(ts_utc.timestamp()) // bucket_sec

    if risk_zone_id:
        loc_key = f"zone:{risk_zone_id}"
    elif latitude is not None and longitude is not None:
        # ~500m spatial grid cell (~0.005 deg)
        loc_key = f"grid:{round(float(latitude) / 0.005) * 0.005:.3f}:{round(float(longitude) / 0.005) * 0.005:.3f}"
    else:
        loc_key = "loc:unknown"

    entity_key = (
        f"id:{animal_identity_id}"
        if animal_identity_id
        else (f"trk:{camera_id or 'nocam'}:{track_id}" if track_id is not None else f"cam:{camera_id or 'any'}")
    )
    norm_cat = normalize_event_category(event_category, species=species)
    norm_species = re.sub(r"[^a-z0-9]+", "-", (species or "none").strip().lower()).strip("-") or "none"

    canonical = f"nw:v1|{norm_cat}|{norm_species}|{loc_key}|{entity_key}|b:{bucket_idx}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:48]


@dataclass(frozen=True)
class RecentAlertSnapshot:
    alert_id: str
    severity: str
    event_category: str | None
    species: str | None
    event_fingerprint: str | None
    animal_identity_id: str | None
    triggered_at: datetime
    lifecycle_status: str


@dataclass(frozen=True)
class SuppressionDecision:
    should_create_alert: bool
    processing_status: str
    reason: str
    matched_alert_id: str | None = None
    critical_bypass_applied: bool = False


def evaluate_dedup_and_cooldown(
    *,
    event_fingerprint: str,
    event_category: str,
    species: str | None,
    risk_category: str,
    event_timestamp: datetime,
    animal_identity_id: str | None,
    recent_alerts: list[RecentAlertSnapshot] | tuple[RecentAlertSnapshot, ...],
    cooldown_minutes: int = 30,
    critical_bypass_cooldown: bool = True,
) -> SuppressionDecision:
    """Decide whether to create a new alert, suppress as duplicate, suppress under cooldown,
    or allow a genuinely new Critical event to bypass prior cooldown suppression.
    """
    event_utc = (
        event_timestamp.astimezone(timezone.utc)
        if event_timestamp.tzinfo is not None
        else event_timestamp.replace(tzinfo=timezone.utc)
    )
    cooldown_delta = timedelta(minutes=max(1, int(cooldown_minutes)))
    norm_cat = normalize_event_category(event_category, species=species)
    norm_sp = (species or "").strip().lower()

    # 1. Exact fingerprint duplicate check (always idempotent, even for Critical events!)
    for existing in recent_alerts:
        if existing.event_fingerprint and existing.event_fingerprint == event_fingerprint:
            return SuppressionDecision(
                should_create_alert=False,
                processing_status=PROC_STATUS_SUPPRESSED_DUPLICATE,
                reason=f"Duplicate event fingerprint matched existing alert {existing.alert_id}.",
                matched_alert_id=existing.alert_id,
                critical_bypass_applied=False,
            )

    # 2. Cooldown window check for same zone/category/species
    in_cooldown_matches: list[RecentAlertSnapshot] = []
    for existing in recent_alerts:
        ex_ts = (
            existing.triggered_at.astimezone(timezone.utc)
            if existing.triggered_at.tzinfo is not None
            else existing.triggered_at.replace(tzinfo=timezone.utc)
        )
        age = abs(event_utc - ex_ts)
        if age > cooldown_delta:
            continue

        same_cat = (existing.event_category or "").upper() == norm_cat
        same_sp = (existing.species or "").strip().lower() == norm_sp if norm_sp else True
        if same_cat and same_sp:
            in_cooldown_matches.append(existing)

    if not in_cooldown_matches:
        return SuppressionDecision(
            should_create_alert=True,
            processing_status=PROC_STATUS_ALERT_CREATED,
            reason="No active duplicate or cooldown match; alert approved.",
        )

    latest = max(
        in_cooldown_matches,
        key=lambda a: (
            a.triggered_at.astimezone(timezone.utc)
            if a.triggered_at.tzinfo is not None
            else a.triggered_at.replace(tzinfo=timezone.utc)
        ),
    )

    # 3. Critical event bypass: a genuinely new Critical threat must NOT be suppressed
    #    by an earlier lower-severity alert OR by a different animal identity's cooldown!
    if critical_bypass_cooldown and risk_category == RISK_CATEGORY_CRITICAL:
        prior_rank = SEVERITY_RANK.get(latest.severity, 2)
        is_severity_escalation = prior_rank < SEVERITY_RANK[RISK_CATEGORY_CRITICAL]
        is_new_individual = bool(
            animal_identity_id
            and latest.animal_identity_id
            and str(animal_identity_id) != str(latest.animal_identity_id)
        )
        if is_severity_escalation or is_new_individual:
            basis = (
                f"severity escalated from {latest.severity} to Critical"
                if is_severity_escalation
                else "new distinct animal identity detected"
            )
            return SuppressionDecision(
                should_create_alert=True,
                processing_status=PROC_STATUS_ALERT_CREATED,
                reason=f"Critical event bypassed {cooldown_minutes}m cooldown ({basis}).",
                matched_alert_id=latest.alert_id,
                critical_bypass_applied=True,
            )

    return SuppressionDecision(
        should_create_alert=False,
        processing_status=PROC_STATUS_SUPPRESSED_COOLDOWN,
        reason=(
            f"Suppressed by {cooldown_minutes}m cooldown after alert {latest.alert_id} "
            f"(severity={latest.severity})."
        ),
        matched_alert_id=latest.alert_id,
        critical_bypass_applied=False,
    )
