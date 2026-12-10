"""WICPS Phase 4: Data Readiness, Validation, Bulk Ingestion (CSV/XLSX) & Verification Service.

Core integrity guarantees:
1. Strict 4-way data separation:
   - Verified real-world data (`is_demo=False`, `verification_status='VERIFIED'`)
   - Unverified submitted data (`is_demo=False`, `verification_status='PENDING'`)
   - Rejected/invalid data (`is_demo=False`, `verification_status='REJECTED'` or `row_status='invalid'`)
   - Synthetic/demo data (`is_demo=True`) — strictly excluded from production readiness & forecasts.
2. Original source values are preserved verbatim in `data_import_rows.raw_payload_json` and
   `raw_record_json`; validation issues and normalized values are stored separately.
3. Imported records are NEVER automatically marked VERIFIED; every imported row starts as `PENDING`.
4. Safe CSV & pure-Python XLSX parsing (no untrusted XML entities, ZIP bomb size caps, CSV formula
   injection detection and export neutralization).
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import logging
import math
from pathlib import Path
import re
from typing import Any
import uuid
import xml.etree.ElementTree as ET
import zipfile

from fastapi import HTTPException, status
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import is_postgres_backend
from app.core.security import AuthenticatedPrincipal
from app.models import (
    Alert,
    DataImportBatch,
    DataImportRow,
    DataVerificationAuditLog,
    Incident,
    Sighting,
)
from app.services.filters import resolve_bearing
from app.services.spatial import make_point_geom, resolve_village_id
from app.services.spatial_algorithms import ensure_utc, haversine_km

logger = logging.getLogger("wicps.data_readiness")

# ==============================================================================
# Readiness Threshold Constants (Transparent & Documented)
# ==============================================================================

MIN_VERIFIED_INCIDENTS_FOR_READY = 10
MIN_VERIFIED_SIGHTINGS_FOR_READY = 15
MIN_GPS_VALID_PERCENT_FOR_READY = 90.0
MIN_REVIEW_COMPLETION_PERCENT_FOR_READY = 70.0
MIN_QUALITY_SCORE_FOR_READY = 75.0
MIN_DIVISIONS_OR_RANGES_FOR_READY = 1

READINESS_METHODOLOGY = (
    "Data Quality Score (0-100) is a weighted composite of non-demo real-world records only: "
    "35% Verification Completeness (verified / (verified + pending)), "
    "30% GPS Coordinate Integrity (valid GPS / total evaluated GPS observations), "
    "20% Verified Dataset Volume (progress toward >=10 verified incidents & >=15 verified sightings), "
    "and 15% Source & Ecological Coverage (distinct species, ranges/divisions, and verified sources). "
    "READY FOR ANALYSIS requires >=10 verified incidents, >=15 verified sightings, >=90% GPS validity, "
    ">=70% review completion, and Data Quality Score >=75. Synthetic/demo data is strictly excluded."
)

SYNTHETIC_ISOLATION_POLICY = (
    "Synthetic/demo records (is_demo=True) are strictly excluded from Data Readiness scores, "
    "production Conflict Prediction forecasts, real Alert generation, external WhatsApp/SMS "
    "notifications, and Patrol dispatches."
)

# Canonical WICPS vocabularies
VALID_SPECIES: tuple[str, ...] = (
    "Asian Elephant",
    "Bengal Tiger",
    "Indian Leopard",
    "Sloth Bear",
    "Wild Boar",
    "Gaur",
)
VALID_INCIDENT_TYPES: tuple[str, ...] = (
    "Crop Depredation",
    "Human Injury / Attack",
    "Livestock Predation",
    "Property / House Damage",
    "Village Incursion",
    "Infrastructure Breach",
)
VALID_SEVERITIES: tuple[str, ...] = ("Low", "Moderate", "High", "Critical")
VALID_HUMAN_INJURIES: tuple[str, ...] = ("None", "Minor", "Severe", "Fatal")
VALID_DIRECTIONS: tuple[str, ...] = (
    "North",
    "North-East",
    "East",
    "South-East",
    "South",
    "South-West",
    "West",
    "North-West",
    "Stationary",
)
VALID_BEHAVIORS: tuple[str, ...] = (
    "Foraging",
    "Moving towards village",
    "Near waterhole",
    "Aggressive / Agitated",
    "Resting",
)
VALID_OBSERVATION_SOURCES: tuple[str, ...] = (
    "field_patrol",
    "camera_trap",
    "cctv",
    "villager_report",
    "forest_guard",
    "drone",
    "gps_collar",
    "manual_entry",
    "csv_import",
    "xlsx_import",
)

# Suspicious regional bounds for India (warn/flag GPS outside India while preserving raw values)
INDIA_LAT_MIN, INDIA_LAT_MAX = 6.0, 37.5
INDIA_LNG_MIN, INDIA_LNG_MAX = 68.0, 97.5

# Impossible jump thresholds (wildlife cannot plausibly travel > 80 km/h over >= 20 km in <= 6h)
SUSPICIOUS_JUMP_SPEED_KMH = 80.0
SUSPICIOUS_JUMP_MIN_DIST_KM = 20.0
SUSPICIOUS_JUMP_MAX_HOURS = 6.0

_CSV_FORMULA_PREFIXES = ("=", "+", "@", "\t", "\r")
_NUMERIC_SIGNED_RE = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
_CELL_COL_RE = re.compile(r"^([A-Za-z]+)")


# ==============================================================================
# CSV Formula Injection & Normalization Utilities
# ==============================================================================


def has_csv_formula_injection(value: Any) -> bool:
    """Detect spreadsheet formula prefixes (=, +, -, @, tab, CR) while allowing negative numbers."""
    if value is None:
        return False
    text = str(value)
    if not text:
        return False
    first = text[0]
    if first in _CSV_FORMULA_PREFIXES:
        if first == "+" and _NUMERIC_SIGNED_RE.match(text.strip()):
            return False
        return True
    if first == "-":
        if _NUMERIC_SIGNED_RE.match(text.strip()):
            return False
        return True
    return False


def neutralize_csv_formula(value: Any) -> str:
    """Neutralize spreadsheet formula payloads for safe storage in normalized text or CSV export."""
    if value is None:
        return ""
    text = str(value).strip()
    if has_csv_formula_injection(text):
        return f"'{text}"
    return text


def _clean_text(value: Any, *, max_len: int = 500) -> tuple[str, bool]:
    """Strip text and flag/neutralize CSV formula injection if present."""
    if value is None:
        return "", False
    raw = str(value).replace("\x00", "").strip()
    injected = has_csv_formula_injection(raw)
    cleaned = f"'{raw}" if injected else raw
    return cleaned[:max_len], injected


def _normalize_header(raw_header: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", (raw_header or "").strip().lower()).strip("_")
    return cleaned


def _get_field(row: dict[str, Any], aliases: tuple[str, ...]) -> Any:
    for alias in aliases:
        if alias in row and row[alias] is not None and str(row[alias]).strip() != "":
            return row[alias]
    return None


def _match_canonical_species(raw: str | None) -> str | None:
    if not raw:
        return None
    norm = raw.strip().lower()
    for sp in VALID_SPECIES:
        if norm == sp.lower():
            return sp
    aliases = {
        "elephant": "Asian Elephant",
        "elephas maximus": "Asian Elephant",
        "tiger": "Bengal Tiger",
        "panthera tigris": "Bengal Tiger",
        "leopard": "Indian Leopard",
        "panthera pardus": "Indian Leopard",
        "bear": "Sloth Bear",
        "sloth bear": "Sloth Bear",
        "boar": "Wild Boar",
        "wild boar": "Wild Boar",
        "sus scrofa": "Wild Boar",
        "gaur": "Gaur",
        "indian bison": "Gaur",
        "bos gaurus": "Gaur",
    }
    for key, val in aliases.items():
        if key in norm:
            return val
    return None


def _match_canonical_incident_type(raw: str | None) -> str | None:
    if not raw:
        return None
    norm = raw.strip().lower()
    for it in VALID_INCIDENT_TYPES:
        if norm == it.lower():
            return it
    if "crop" in norm or "depredation" in norm:
        return "Crop Depredation"
    if "human" in norm or "injury" in norm or "attack" in norm:
        return "Human Injury / Attack"
    if "livestock" in norm or "cattle" in norm or "predation" in norm:
        return "Livestock Predation"
    if "property" in norm or "house" in norm:
        return "Property / House Damage"
    if "village" in norm or "incursion" in norm or "intrusion" in norm:
        return "Village Incursion"
    if "fence" in norm or "infrastructure" in norm or "breach" in norm:
        return "Infrastructure Breach"
    return None


def _match_canonical_severity(raw: str | None) -> str | None:
    if not raw:
        return None
    norm = raw.strip().lower()
    mapping = {
        "low": "Low",
        "moderate": "Moderate",
        "medium": "Moderate",
        "high": "High",
        "critical": "Critical",
        "severe": "Critical",
    }
    return mapping.get(norm)


def _match_canonical_injury(raw: str | None) -> str:
    if not raw:
        return "None"
    norm = raw.strip().lower()
    for val in VALID_HUMAN_INJURIES:
        if norm == val.lower():
            return val
    if "fatal" in norm or "death" in norm:
        return "Fatal"
    if "severe" in norm or "critical" in norm:
        return "Severe"
    if "minor" in norm or "light" in norm:
        return "Minor"
    return "None"


def _match_canonical_direction(raw: str | None) -> str:
    if not raw:
        return "Stationary"
    norm = raw.strip().lower()
    for d in VALID_DIRECTIONS:
        if norm == d.lower():
            return d
    short_map = {
        "n": "North",
        "ne": "North-East",
        "e": "East",
        "se": "South-East",
        "s": "South",
        "sw": "South-West",
        "w": "West",
        "nw": "North-West",
    }
    return short_map.get(norm, "Stationary")


def _match_canonical_behavior(raw: str | None) -> str:
    if not raw:
        return "Foraging"
    norm = raw.strip().lower()
    for b in VALID_BEHAVIORS:
        if norm == b.lower():
            return b
    if "village" in norm or "moving" in norm:
        return "Moving towards village"
    if "water" in norm:
        return "Near waterhole"
    if "aggress" in norm or "agitat" in norm or "charge" in norm:
        return "Aggressive / Agitated"
    if "rest" in norm or "sleep" in norm:
        return "Resting"
    return "Foraging"


def parse_flexible_timestamp(raw: Any) -> datetime | None:
    """Parse ISO-8601 and common field date formats into timezone-aware UTC datetime."""
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return ensure_utc(raw)
    text = str(raw).strip()
    if not text:
        return None
    # Excel serial date number (e.g. 45321.5)
    if re.match(r"^\d{5}(?:\.\d+)?$", text):
        try:
            serial = float(text)
            if 25000 <= serial <= 80000:
                base = datetime(1899, 12, 30, tzinfo=timezone.utc)
                return base + timedelta(days=serial)
        except ValueError:
            pass
    # Standard ISO-8601
    try:
        iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        parsed = datetime.fromisoformat(iso_candidate)
        return ensure_utc(parsed)
    except ValueError:
        pass
    # Common tabular formats used by Forest Department spreadsheets
    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
        "%d-%m-%Y %H:%M:%S",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y",
        "%m/%d/%Y %H:%M",
        "%m/%d/%Y",
    ):
        try:
            parsed = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return parsed
        except ValueError:
            continue
    return None


def _parse_float(raw: Any) -> float | None:
    if raw is None or str(raw).strip() == "":
        return None
    try:
        val = float(str(raw).strip())
        if not math.isfinite(val):
            return None
        return val
    except (ValueError, TypeError):
        return None


def _parse_int(raw: Any, default: int = 0) -> int | None:
    if raw is None or str(raw).strip() == "":
        return default
    try:
        val = int(float(str(raw).strip()))
        return val
    except (ValueError, TypeError):
        return None


def _parse_bool(raw: Any, default: bool = False) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    norm = str(raw).strip().lower()
    if norm in {"true", "1", "yes", "y"}:
        return True
    if norm in {"false", "0", "no", "n"}:
        return False
    return default


# ==============================================================================
# Safe CSV & Pure-Python XLSX File Parsing
# ==============================================================================


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


MAX_XLSX_ZIP_ENTRIES = 200


def _read_zip_entry_bounded(
    zf: zipfile.ZipFile,
    entry_name: str,
    max_bytes: int,
) -> bytes:
    """Stream-read a ZIP entry with a strict byte ceiling to defeat spoofed ZIP headers."""
    chunks: list[bytes] = []
    total = 0
    with zf.open(entry_name, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail="Excel archive decompressed content exceeds safety limit.",
                )
            chunks.append(chunk)
    return b"".join(chunks)


def _safe_parse_xml(xml_bytes: bytes) -> ET.Element:
    """Block XML DOCTYPE / ENTITY declarations anywhere in OOXML XML before parsing."""
    upper_bytes = xml_bytes.upper()
    if b"<!DOCTYPE" in upper_bytes or b"<!ENTITY" in upper_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded Excel file contains disallowed XML DOCTYPE/ENTITY declarations.",
        )
    try:
        return ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded Excel file has malformed XML structure.",
        ) from exc


def parse_xlsx_bytes(raw_bytes: bytes, *, max_rows: int, max_uncompressed_bytes: int) -> list[dict[str, str]]:
    """Parse first worksheet of an .xlsx workbook safely using stdlib zipfile + XML only."""
    if not raw_bytes.startswith(b"PK\x03\x04"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Invalid .xlsx file signature. Upload a valid Excel (.xlsx) or CSV file.",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes), "r")
    except zipfile.BadZipFile as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded .xlsx archive is corrupted or unreadable.",
        ) from exc

    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_XLSX_ZIP_ENTRIES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Excel archive contains too many internal entries.",
            )

        total_uncompressed = sum(info.file_size for info in infos)
        if total_uncompressed > max_uncompressed_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=(
                    f"Excel file uncompressed content exceeds safety limit "
                    f"({max_uncompressed_bytes // (1024 * 1024)} MB)."
                ),
            )

        names = set(zf.namelist())
        sheet_candidates = sorted(
            n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")
        )
        if not sheet_candidates:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Excel workbook does not contain any readable worksheet.",
            )

        remaining_bytes = max_uncompressed_bytes
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_bytes = _read_zip_entry_bounded(zf, "xl/sharedStrings.xml", remaining_bytes)
            remaining_bytes = max(0, remaining_bytes - len(ss_bytes))
            ss_root = _safe_parse_xml(ss_bytes)
            for si in ss_root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [
                        (t.text or "")
                        for t in si.iter()
                        if t.tag.endswith("}t") or t.tag == "t"
                    ]
                    shared_strings.append("".join(parts))

        sheet_bytes = _read_zip_entry_bounded(zf, sheet_candidates[0], max(1, remaining_bytes))
        sheet_root = _safe_parse_xml(sheet_bytes)
        matrix: list[list[str]] = []
        for row_el in sheet_root.iter():
            if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                continue
            row_values: dict[int, str] = {}
            max_col = -1
            for cell in row_el:
                if not (cell.tag.endswith("}c") or cell.tag == "c"):
                    continue
                ref = cell.attrib.get("r", "")
                m = _CELL_COL_RE.match(ref)
                col_idx = _col_letters_to_index(m.group(1)) if m else (max_col + 1)
                max_col = max(max_col, col_idx)
                cell_type = cell.attrib.get("t", "")
                val_text = ""
                if cell_type == "inlineStr":
                    val_text = "".join(
                        (t.text or "")
                        for t in cell.iter()
                        if t.tag.endswith("}t") or t.tag == "t"
                    )
                else:
                    v_el = next(
                        (c for c in cell if c.tag.endswith("}v") or c.tag == "v"),
                        None,
                    )
                    raw_val = (v_el.text or "") if v_el is not None else ""
                    if cell_type == "s":
                        try:
                            val_text = shared_strings[int(raw_val)]
                        except (ValueError, IndexError):
                            val_text = raw_val
                    elif cell_type == "b":
                        val_text = "true" if raw_val == "1" else "false"
                    else:
                        val_text = raw_val
                row_values[col_idx] = val_text
            if max_col >= 0:
                row_list = [row_values.get(i, "") for i in range(max_col + 1)]
                if any(cell.strip() for cell in row_list):
                    matrix.append(row_list)
            if len(matrix) > max_rows + 1:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Import exceeds maximum row limit of {max_rows} rows per batch.",
                )

    if len(matrix) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded Excel sheet must contain a header row and at least one data row.",
        )

    headers = [h.strip() for h in matrix[0]]
    if not any(headers):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Excel header row is empty.",
        )

    parsed_rows: list[dict[str, str]] = []
    for data_row in matrix[1:]:
        record: dict[str, str] = {}
        for idx, header in enumerate(headers):
            if not header:
                continue
            record[header] = data_row[idx] if idx < len(data_row) else ""
        if any(str(v).strip() for v in record.values()):
            parsed_rows.append(record)
    return parsed_rows


def parse_csv_bytes(raw_bytes: bytes, *, max_rows: int) -> list[dict[str, str]]:
    """Decode and parse CSV bytes safely, rejecting binary files and excessive row counts."""
    if b"\x00" in raw_bytes[:4096]:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Uploaded file appears to be binary rather than a valid UTF-8 CSV file.",
        )

    text: str | None = None
    for encoding in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            text = raw_bytes.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None or not text.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded CSV file is empty or cannot be decoded.",
        )

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or not any((h or "").strip() for h in reader.fieldnames):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CSV file is missing a valid header row.",
        )

    parsed_rows: list[dict[str, str]] = []
    for row in reader:
        cleaned_row: dict[str, str] = {}
        for key, val in row.items():
            if key is None:
                continue
            cleaned_row[str(key).strip()] = "" if val is None else str(val)
        if not any(v.strip() for v in cleaned_row.values()):
            continue
        parsed_rows.append(cleaned_row)
        if len(parsed_rows) > max_rows:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Import exceeds maximum row limit of {max_rows} rows per batch.",
            )

    if not parsed_rows:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="CSV file contains headers but no data rows.",
        )
    return parsed_rows


def parse_tabular_upload(
    *,
    filename: str,
    raw_bytes: bytes,
    settings: Settings,
) -> tuple[str, list[dict[str, str]]]:
    safe_name = Path(filename or "upload.csv").name
    ext = Path(safe_name).suffix.lower()
    if ext not in {".csv", ".xlsx"}:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file format '{ext or 'none'}'. Only .csv and .xlsx files are accepted.",
        )

    max_bytes = settings.max_data_import_mb * 1024 * 1024
    if not raw_bytes:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded file is empty.",
        )
    if len(raw_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File exceeds maximum allowed size ({settings.max_data_import_mb} MB).",
        )

    if ext == ".xlsx":
        rows = parse_xlsx_bytes(
            raw_bytes,
            max_rows=settings.max_data_import_rows,
            max_uncompressed_bytes=settings.max_xlsx_uncompressed_mb * 1024 * 1024,
        )
        return "xlsx", rows

    rows = parse_csv_bytes(raw_bytes, max_rows=settings.max_data_import_rows)
    return "csv", rows


# ==============================================================================
# GPS, Incident & Sighting Validation + Duplicate / Jump Detection
# ==============================================================================


def validate_gps_coordinates(
    raw_lat: Any, raw_lng: Any
) -> tuple[float | None, float | None, bool, list[str], list[str], list[str]]:
    """Validate GPS coordinates without mutating raw inputs.

    Returns: (lat, lng, gps_valid, errors, warnings, gps_flags)
    """
    errors: list[str] = []
    warnings: list[str] = []
    flags: list[str] = []

    lat_missing = raw_lat is None or str(raw_lat).strip() == ""
    lng_missing = raw_lng is None or str(raw_lng).strip() == ""
    if lat_missing or lng_missing:
        flags.append("missing_coordinates")
        errors.append("Missing required GPS coordinates (latitude and longitude).")
        return None, None, False, errors, warnings, flags

    lat = _parse_float(raw_lat)
    lng = _parse_float(raw_lng)
    if lat is None or lng is None:
        flags.append("non_numeric_coordinates")
        errors.append(f"Invalid non-numeric GPS coordinates (lat='{raw_lat}', lng='{raw_lng}').")
        return None, None, False, errors, warnings, flags

    if lat < -90.0 or lat > 90.0 or lng < -180.0 or lng > 180.0:
        flags.append("out_of_wgs84_range")
        errors.append(
            f"GPS coordinates out of WGS 84 range (lat={lat}, lng={lng}; expected lat -90..90, lng -180..180)."
        )
        return lat, lng, False, errors, warnings, flags

    if abs(lat) < 1e-6 and abs(lng) < 1e-6:
        flags.append("null_island_0_0")
        errors.append("Invalid placeholder GPS coordinate (0.0, 0.0).")
        return lat, lng, False, errors, warnings, flags

    gps_valid = True
    if not (INDIA_LAT_MIN <= lat <= INDIA_LAT_MAX and INDIA_LNG_MIN <= lng <= INDIA_LNG_MAX):
        flags.append("outside_india_bounds")
        gps_valid = False
        warnings.append(
            f"GPS coordinate ({lat:.4f}, {lng:.4f}) lies outside India bounding box; requires officer review."
        )

    return lat, lng, gps_valid, errors, warnings, flags


def compute_record_fingerprint(
    *,
    dataset_type: str,
    species: str,
    event_time: datetime,
    latitude: float,
    longitude: float,
    location_key: str,
) -> str:
    ts_minute = ensure_utc(event_time).strftime("%Y-%m-%dT%H:%M")
    key = (
        f"{dataset_type}|{species.strip().lower()}|{ts_minute}|"
        f"{latitude:.4f}|{longitude:.4f}|{location_key.strip().lower()}"
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _validate_incident_row(
    raw_row: dict[str, Any],
    *,
    default_source: str,
    now_utc: datetime,
) -> dict[str, Any]:
    norm_row = {_normalize_header(k): v for k, v in raw_row.items()}
    errors: list[str] = []
    warnings: list[str] = []
    gps_flags: list[str] = []

    # 1. Timestamp
    raw_dt = _get_field(norm_row, ("date_time", "datetime", "timestamp", "incident_date", "date"))
    parsed_dt = parse_flexible_timestamp(raw_dt)
    if parsed_dt is None:
        errors.append("Missing or unparseable incident date/time.")
    elif parsed_dt > now_utc + timedelta(hours=24):
        errors.append("Incident date/time cannot be more than 24 hours in the future.")

    # 2. Species
    raw_species = _get_field(norm_row, ("species", "animal_species", "animal"))
    species_clean, sp_inj = _clean_text(raw_species, max_len=64)
    if sp_inj:
        warnings.append("Formula prefix neutralized in species field.")
    species = _match_canonical_species(species_clean.lstrip("'"))
    if not species:
        errors.append(
            f"Invalid or missing animal species '{raw_species or ''}'. "
            f"Supported: {', '.join(VALID_SPECIES)}."
        )

    # 3. Incident category
    raw_type = _get_field(norm_row, ("incident_type", "category", "incident_category", "type"))
    type_clean, type_inj = _clean_text(raw_type, max_len=80)
    if type_inj:
        warnings.append("Formula prefix neutralized in incident_type field.")
    incident_type = _match_canonical_incident_type(type_clean.lstrip("'"))
    if not incident_type:
        errors.append(
            f"Invalid or missing incident category '{raw_type or ''}'. "
            f"Supported: {', '.join(VALID_INCIDENT_TYPES)}."
        )

    # 4. GPS coordinates
    raw_lat = _get_field(norm_row, ("latitude", "lat", "gps_lat"))
    raw_lng = _get_field(norm_row, ("longitude", "lng", "lon", "long", "gps_lng", "gps_lon"))
    lat, lng, gps_valid, gps_errs, gps_warns, g_flags = validate_gps_coordinates(raw_lat, raw_lng)
    errors.extend(gps_errs)
    warnings.extend(gps_warns)
    gps_flags.extend(g_flags)

    # 5. Location / Village / Division / Range
    raw_village = _get_field(norm_row, ("village", "location", "location_name", "site"))
    village, v_inj = _clean_text(raw_village, max_len=160)
    if v_inj:
        warnings.append("Formula prefix neutralized in village/location field.")
    if not village:
        errors.append("Missing required incident location / village.")

    raw_district = _get_field(norm_row, ("district", "division", "forest_division"))
    district, d_inj = _clean_text(raw_district, max_len=120)
    if d_inj:
        warnings.append("Formula prefix neutralized in district/division field.")
    if not district:
        district = "Unspecified Division"
        warnings.append("Forest division/district omitted; recorded as 'Unspecified Division' pending review.")

    raw_range = _get_field(norm_row, ("forest_range", "range", "beat"))
    forest_range, r_inj = _clean_text(raw_range, max_len=120)
    if r_inj:
        warnings.append("Formula prefix neutralized in forest_range field.")
    if not forest_range:
        forest_range = "Unspecified Range"
        warnings.append("Forest range omitted; recorded as 'Unspecified Range' pending review.")

    # 6. Severity & impact metrics
    raw_sev = _get_field(norm_row, ("severity", "risk_level", "priority"))
    severity = _match_canonical_severity(str(raw_sev) if raw_sev is not None else None)
    if not severity:
        severity = "Moderate"
        warnings.append("Severity missing or unrecognized; defaulted to 'Moderate' pending review.")

    human_inj_count = _parse_int(_get_field(norm_row, ("human_injuries_count", "human_injuries", "injuries")), 0)
    if human_inj_count is None or human_inj_count < 0:
        errors.append("human_injuries_count must be a non-negative integer.")
        human_inj_count = 0

    livestock_loss = _parse_int(_get_field(norm_row, ("livestock_loss_count", "livestock_loss")), 0)
    if livestock_loss is None or livestock_loss < 0:
        errors.append("livestock_loss_count must be a non-negative integer.")
        livestock_loss = 0

    crop_acres_raw = _get_field(norm_row, ("crop_damage_estimated_acres", "crop_damage_acres", "crop_damage"))
    crop_acres = _parse_float(crop_acres_raw) if crop_acres_raw is not None and str(crop_acres_raw).strip() != "" else 0.0
    if crop_acres is None or crop_acres < 0:
        errors.append("crop_damage_estimated_acres must be a non-negative number.")
        crop_acres = 0.0

    human_injury = _match_canonical_injury(
        str(_get_field(norm_row, ("human_injury", "injury_severity")) or "")
    )
    crop_type, c_inj = _clean_text(_get_field(norm_row, ("crop_type", "crop")), max_len=160)
    if c_inj:
        warnings.append("Formula prefix neutralized in crop_type field.")

    raw_desc = _get_field(norm_row, ("description", "details", "notes", "remarks"))
    description, desc_inj = _clean_text(raw_desc, max_len=5000)
    if desc_inj:
        warnings.append("Formula prefix neutralized in description field.")
    if not description:
        description = f"{incident_type or 'Wildlife incident'} involving {species or 'wildlife'} near {village or 'reported site'}."
        warnings.append("Description was blank; summary placeholder recorded alongside raw source row.")

    raw_reporter = _get_field(norm_row, ("reported_by", "reporter", "observer_name", "submitted_by"))
    reported_by, rep_inj = _clean_text(raw_reporter, max_len=160)
    if rep_inj:
        warnings.append("Formula prefix neutralized in reported_by field.")
    if not reported_by:
        reported_by = default_source[:160]

    raw_code = _get_field(norm_row, ("incident_code", "code", "reference_id", "external_id"))
    incident_code, code_inj = _clean_text(raw_code, max_len=64)
    if code_inj:
        warnings.append("Formula prefix neutralized in incident_code field.")

    raw_source = _get_field(norm_row, ("original_source", "source", "data_source"))
    source_label, src_inj = _clean_text(raw_source, max_len=200)
    if src_inj:
        warnings.append("Formula prefix neutralized in original_source field.")
    effective_source = source_label or default_source

    fingerprint: str | None = None
    normalized: dict[str, Any] | None = None
    if not errors and parsed_dt is not None and species and incident_type and lat is not None and lng is not None:
        fingerprint = compute_record_fingerprint(
            dataset_type="incidents",
            species=species,
            event_time=parsed_dt,
            latitude=lat,
            longitude=lng,
            location_key=village,
        )
        normalized = {
            "incident_code": incident_code or None,
            "species": species,
            "date_time": parsed_dt.isoformat(),
            "latitude": lat,
            "longitude": lng,
            "village": village,
            "district": district,
            "forest_range": forest_range,
            "incident_type": incident_type,
            "severity": severity,
            "human_injury": human_injury,
            "human_injuries_count": human_inj_count,
            "livestock_loss_count": livestock_loss,
            "crop_damage_estimated_acres": crop_acres,
            "crop_type": crop_type or None,
            "description": description,
            "reported_by": reported_by,
            "original_source": effective_source,
        }

    row_status = "invalid" if errors else ("warning" if warnings else "valid")
    return {
        "row_status": row_status,
        "gps_valid": gps_valid,
        "gps_flags": gps_flags,
        "errors": errors,
        "warnings": warnings,
        "normalized": normalized,
        "fingerprint": fingerprint,
        "event_time": parsed_dt,
        "species": species,
        "latitude": lat,
        "longitude": lng,
        "external_code": incident_code or None,
    }


def _validate_sighting_row(
    raw_row: dict[str, Any],
    *,
    default_source: str,
    now_utc: datetime,
) -> dict[str, Any]:
    norm_row = {_normalize_header(k): v for k, v in raw_row.items()}
    errors: list[str] = []
    warnings: list[str] = []
    gps_flags: list[str] = []

    # 1. Timestamp
    raw_ts = _get_field(norm_row, ("timestamp", "observed_at", "observation_timestamp", "date_time", "date"))
    parsed_ts = parse_flexible_timestamp(raw_ts)
    if parsed_ts is None:
        errors.append("Missing or unparseable observation timestamp.")
    elif parsed_ts > now_utc + timedelta(hours=24):
        errors.append("Observation timestamp cannot be more than 24 hours in the future.")

    # 2. Species
    raw_species = _get_field(norm_row, ("species", "animal_species", "animal"))
    species_clean, sp_inj = _clean_text(raw_species, max_len=64)
    if sp_inj:
        warnings.append("Formula prefix neutralized in species field.")
    species = _match_canonical_species(species_clean.lstrip("'"))
    if not species:
        errors.append(
            f"Invalid or missing animal species '{raw_species or ''}'. "
            f"Supported: {', '.join(VALID_SPECIES)}."
        )

    # 3. GPS coordinates
    raw_lat = _get_field(norm_row, ("latitude", "lat", "gps_lat"))
    raw_lng = _get_field(norm_row, ("longitude", "lng", "lon", "long", "gps_lng", "gps_lon"))
    lat, lng, gps_valid, gps_errs, gps_warns, g_flags = validate_gps_coordinates(raw_lat, raw_lng)
    errors.extend(gps_errs)
    warnings.extend(gps_warns)
    gps_flags.extend(g_flags)

    # 4. Observation source
    raw_obs_source = _get_field(norm_row, ("observation_source", "source_type", "source", "method"))
    obs_source_clean, obs_inj = _clean_text(raw_obs_source, max_len=80)
    if obs_inj:
        warnings.append("Formula prefix neutralized in observation_source field.")
    if not obs_source_clean:
        errors.append("Missing required observation_source (e.g., field_patrol, camera_trap, villager_report).")
        obs_source = "field_patrol"
    else:
        obs_source = obs_source_clean

    # 5. Location / division / range
    raw_loc = _get_field(norm_row, ("location_name", "location", "village", "site", "sector"))
    location_name, loc_inj = _clean_text(raw_loc, max_len=200)
    if loc_inj:
        warnings.append("Formula prefix neutralized in location_name field.")
    if not location_name:
        location_name = f"GPS Site ({lat:.4f}, {lng:.4f})" if (lat is not None and lng is not None) else "Unspecified Location"
        warnings.append("Location name omitted; generated GPS label pending officer review.")

    raw_district = _get_field(norm_row, ("district", "division", "forest_division"))
    district, d_inj = _clean_text(raw_district, max_len=120)
    if d_inj:
        warnings.append("Formula prefix neutralized in district field.")
    if not district:
        district = "Unspecified Division"
        warnings.append("Division/district omitted; recorded as 'Unspecified Division' pending review.")

    raw_range = _get_field(norm_row, ("forest_range", "range", "beat"))
    forest_range, r_inj = _clean_text(raw_range, max_len=120)
    if r_inj:
        warnings.append("Formula prefix neutralized in forest_range field.")
    if not forest_range:
        forest_range = "Unspecified Range"
        warnings.append("Forest range omitted; recorded as 'Unspecified Range' pending review.")

    # 6. Observer details
    raw_observer = _get_field(norm_row, ("observer_name", "observer", "reported_by"))
    observer_name, ob_inj = _clean_text(raw_observer, max_len=160)
    if ob_inj:
        warnings.append("Formula prefix neutralized in observer_name field.")
    if not observer_name:
        observer_name = "Unspecified Observer"
        warnings.append("Observer name was not provided in source file.")

    raw_role = _get_field(norm_row, ("observer_role", "role", "designation"))
    observer_role, role_inj = _clean_text(raw_role, max_len=120)
    if role_inj:
        warnings.append("Formula prefix neutralized in observer_role field.")
    if not observer_role:
        observer_role = "Field Reporter"

    herd_size = _parse_int(_get_field(norm_row, ("herd_size", "count", "group_size", "individuals")), 1)
    if herd_size is None or herd_size < 1 or herd_size > 500:
        errors.append("herd_size must be an integer between 1 and 500.")
        herd_size = 1

    direction = _match_canonical_direction(
        str(_get_field(norm_row, ("movement_direction", "direction")) or "")
    )
    bearing_raw = _parse_int(_get_field(norm_row, ("bearing_degrees", "bearing")), -1)
    bearing = resolve_bearing(direction, bearing_raw if (bearing_raw is not None and 0 <= bearing_raw <= 360) else None)
    behavior = _match_canonical_behavior(str(_get_field(norm_row, ("behavior", "activity")) or ""))
    juveniles = _parse_bool(_get_field(norm_row, ("juveniles_present", "juveniles")), False)

    raw_details = _get_field(norm_row, ("observation_details", "details", "description", "notes"))
    obs_details, det_inj = _clean_text(raw_details, max_len=5000)
    if det_inj:
        warnings.append("Formula prefix neutralized in observation_details field.")
    if not obs_details:
        obs_details = f"{species or 'Wildlife'} sighting via {obs_source} at {location_name}."

    raw_code = _get_field(norm_row, ("sighting_code", "code", "reference_id", "external_id"))
    sighting_code, code_inj = _clean_text(raw_code, max_len=64)
    if code_inj:
        warnings.append("Formula prefix neutralized in sighting_code field.")

    raw_source = _get_field(norm_row, ("original_source", "data_source"))
    source_label, src_inj = _clean_text(raw_source, max_len=200)
    if src_inj:
        warnings.append("Formula prefix neutralized in original_source field.")
    effective_source = source_label or default_source

    fingerprint: str | None = None
    normalized: dict[str, Any] | None = None
    if not errors and parsed_ts is not None and species and lat is not None and lng is not None:
        fingerprint = compute_record_fingerprint(
            dataset_type="sightings",
            species=species,
            event_time=parsed_ts,
            latitude=lat,
            longitude=lng,
            location_key=location_name,
        )
        normalized = {
            "sighting_code": sighting_code or None,
            "species": species,
            "timestamp": parsed_ts.isoformat(),
            "latitude": lat,
            "longitude": lng,
            "location_name": location_name,
            "district": district,
            "forest_range": forest_range,
            "herd_size": herd_size,
            "movement_direction": direction,
            "bearing_degrees": bearing,
            "behavior": behavior,
            "juveniles_present": juveniles,
            "observation_details": obs_details,
            "observer_name": observer_name,
            "observer_role": observer_role,
            "observation_source": obs_source,
            "original_source": effective_source,
        }

    row_status = "invalid" if errors else ("warning" if warnings else "valid")
    return {
        "row_status": row_status,
        "gps_valid": gps_valid,
        "gps_flags": gps_flags,
        "errors": errors,
        "warnings": warnings,
        "normalized": normalized,
        "fingerprint": fingerprint,
        "event_time": parsed_ts,
        "species": species,
        "latitude": lat,
        "longitude": lng,
        "external_code": sighting_code or None,
    }


def _flag_suspicious_location_jumps(evaluated_rows: list[dict[str, Any]]) -> None:
    """Detect impossible/suspicious sequential GPS jumps for the same species within a batch."""
    grouped: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for idx, item in enumerate(evaluated_rows):
        if item["row_status"] in {"invalid", "duplicate"}:
            continue
        if item["latitude"] is None or item["longitude"] is None or item["event_time"] is None:
            continue
        sp = str(item.get("species") or "").strip().lower()
        if not sp:
            continue
        grouped.setdefault(sp, []).append((idx, item))

    for _sp, entries in grouped.items():
        if len(entries) < 2:
            continue
        entries.sort(key=lambda pair: pair[1]["event_time"])
        for i in range(1, len(entries)):
            prev_idx, prev = entries[i - 1]
            curr_idx, curr = entries[i]
            dt_hours = abs((curr["event_time"] - prev["event_time"]).total_seconds()) / 3600.0
            if dt_hours <= 0.0 or dt_hours > SUSPICIOUS_JUMP_MAX_HOURS:
                continue
            dist_km = haversine_km(
                float(prev["latitude"]),
                float(prev["longitude"]),
                float(curr["latitude"]),
                float(curr["longitude"]),
            )
            speed_kmh = dist_km / max(dt_hours, 0.05)
            if dist_km >= SUSPICIOUS_JUMP_MIN_DIST_KM and speed_kmh >= SUSPICIOUS_JUMP_SPEED_KMH:
                msg = (
                    f"Suspicious GPS location jump detected: {dist_km:.1f} km in {dt_hours:.2f} h "
                    f"({speed_kmh:.1f} km/h) compared with row {prev['row_number']}."
                )
                if "suspicious_location_jump" not in curr["gps_flags"]:
                    curr["gps_flags"].append("suspicious_location_jump")
                curr["warnings"].append(msg)
                if curr["row_status"] == "valid":
                    curr["row_status"] = "warning"
                if "suspicious_location_jump" not in prev["gps_flags"]:
                    prev["gps_flags"].append("suspicious_location_jump")


# ==============================================================================
# Audit Log Helper
# ==============================================================================


def record_verification_audit(
    db: Session,
    *,
    record_type: str,
    record_id: uuid.UUID,
    record_code: str | None,
    action: str,
    principal: AuthenticatedPrincipal,
    previous_status: str | None = None,
    new_status: str | None = None,
    reason: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> DataVerificationAuditLog:
    entry = DataVerificationAuditLog(
        record_type=record_type,
        record_id=record_id,
        record_code=record_code,
        action=action,
        previous_status=previous_status,
        new_status=new_status,
        actor_name=principal.audit_label[:160],
        actor_role=principal.primary_role,
        acted_by_user_id=principal.user_id,
        reason=(reason or "").strip() or None,
        metadata_json=metadata,
    )
    db.add(entry)
    return entry


# ==============================================================================
# Bulk Import Preview, Commit & Rollback
# ==============================================================================


def preview_bulk_import(
    db: Session,
    *,
    dataset_type: str,
    filename: str,
    raw_bytes: bytes,
    original_source: str,
    principal: AuthenticatedPrincipal,
    notes: str | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Parse, validate, deduplicate, and store an import preview batch without writing live records."""
    if dataset_type not in {"incidents", "sightings"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="dataset_type must be 'incidents' or 'sightings'.",
        )

    cfg = settings or get_settings()
    file_format, parsed_rows = parse_tabular_upload(
        filename=filename, raw_bytes=raw_bytes, settings=cfg
    )
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    now_utc = datetime.now(timezone.utc)

    # Check whether exact same file was already committed for this dataset
    existing_committed_batch = db.execute(
        select(DataImportBatch)
        .where(
            DataImportBatch.dataset_type == dataset_type,
            DataImportBatch.file_sha256 == file_sha256,
            DataImportBatch.status == "committed",
        )
        .order_by(desc(DataImportBatch.created_at))
    ).scalar_one_or_none()

    # Load existing fingerprints & codes from DB for duplicate detection (non-demo operational rows)
    existing_fp_to_code: dict[str, str] = {}
    existing_codes: set[str] = set()
    if dataset_type == "incidents":
        existing_rows = db.execute(
            select(
                Incident.incident_code,
                Incident.content_fingerprint,
                Incident.species,
                Incident.date_time,
                Incident.latitude,
                Incident.longitude,
                Incident.village,
            ).where(Incident.is_demo.is_(False))
        ).all()
        for row in existing_rows:
            existing_codes.add(row.incident_code.strip().lower())
            fp = row.content_fingerprint or compute_record_fingerprint(
                dataset_type="incidents",
                species=row.species,
                event_time=row.date_time,
                latitude=float(row.latitude),
                longitude=float(row.longitude),
                location_key=row.village,
            )
            existing_fp_to_code[fp] = row.incident_code
    else:
        existing_rows = db.execute(
            select(
                Sighting.sighting_code,
                Sighting.content_fingerprint,
                Sighting.species,
                Sighting.timestamp,
                Sighting.latitude,
                Sighting.longitude,
                Sighting.location_name,
            ).where(Sighting.is_demo.is_(False))
        ).all()
        for row in existing_rows:
            existing_codes.add(row.sighting_code.strip().lower())
            fp = row.content_fingerprint or compute_record_fingerprint(
                dataset_type="sightings",
                species=row.species,
                event_time=row.timestamp,
                latitude=float(row.latitude),
                longitude=float(row.longitude),
                location_key=row.location_name,
            )
            existing_fp_to_code[fp] = row.sighting_code

    seen_batch_fps: dict[str, int] = {}
    seen_batch_codes: set[str] = set()
    evaluated: list[dict[str, Any]] = []

    source_clean = (original_source or "").strip()[:200] or f"{file_format.upper()} Upload"

    for idx, raw_row in enumerate(parsed_rows, start=1):
        res = (
            _validate_incident_row(raw_row, default_source=source_clean, now_utc=now_utc)
            if dataset_type == "incidents"
            else _validate_sighting_row(raw_row, default_source=source_clean, now_utc=now_utc)
        )
        res["row_number"] = idx
        res["raw_payload"] = raw_row
        res["duplicate_of_record_id"] = None

        # Duplicate detection (code or fingerprint against DB or earlier rows in same file)
        if res["row_status"] != "invalid":
            ext_code = (res.get("external_code") or "").strip().lower()
            fp = res.get("fingerprint")
            if ext_code and ext_code in existing_codes:
                res["row_status"] = "duplicate"
                res["duplicate_of_record_id"] = res["external_code"]
                res["warnings"].append(f"Duplicate code '{res['external_code']}' already exists in database.")
            elif ext_code and ext_code in seen_batch_codes:
                res["row_status"] = "duplicate"
                res["duplicate_of_record_id"] = f"batch-code:{res['external_code']}"
                res["warnings"].append(f"Duplicate code '{res['external_code']}' repeated within upload.")
            elif fp and fp in existing_fp_to_code:
                res["row_status"] = "duplicate"
                res["duplicate_of_record_id"] = existing_fp_to_code[fp]
                res["warnings"].append(
                    f"Duplicate observation matches existing record {existing_fp_to_code[fp]}."
                )
            elif fp and fp in seen_batch_fps:
                res["row_status"] = "duplicate"
                res["duplicate_of_record_id"] = f"row:{seen_batch_fps[fp]}"
                res["warnings"].append(
                    f"Duplicate observation within file (matches row {seen_batch_fps[fp]})."
                )
            else:
                if ext_code:
                    seen_batch_codes.add(ext_code)
                if fp:
                    seen_batch_fps[fp] = idx

        evaluated.append(res)

    _flag_suspicious_location_jumps(evaluated)

    valid_count = sum(1 for r in evaluated if r["row_status"] == "valid")
    warning_count = sum(1 for r in evaluated if r["row_status"] == "warning")
    invalid_count = sum(1 for r in evaluated if r["row_status"] == "invalid")
    dup_count = sum(1 for r in evaluated if r["row_status"] == "duplicate")
    invalid_gps_count = sum(1 for r in evaluated if not r["gps_valid"])
    jump_count = sum(1 for r in evaluated if "suspicious_location_jump" in r["gps_flags"])

    batch_code = f"IMP-{dataset_type[:3].upper()}-{now_utc.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    batch = DataImportBatch(
        batch_code=batch_code,
        dataset_type=dataset_type,
        original_source=source_clean,
        original_filename=Path(filename or "upload.csv").name[:255],
        file_format=file_format,
        file_size_bytes=len(raw_bytes),
        file_sha256=file_sha256,
        status="preview",
        total_rows=len(evaluated),
        valid_rows=valid_count,
        warning_rows=warning_count,
        invalid_rows=invalid_count,
        duplicate_rows=dup_count,
        imported_rows=0,
        invalid_gps_rows=invalid_gps_count,
        validation_summary_json={
            "suspicious_jump_rows": jump_count,
            "duplicate_file_detected": existing_committed_batch is not None,
            "duplicate_batch_code": existing_committed_batch.batch_code if existing_committed_batch else None,
        },
        submitted_by=principal.audit_label[:160],
        submitted_by_user_id=principal.user_id,
        notes=(notes or "").strip() or None,
        is_demo=False,
    )
    db.add(batch)
    db.flush()

    row_models: list[DataImportRow] = []
    for item in evaluated:
        row_model = DataImportRow(
            batch_id=batch.id,
            row_number=item["row_number"],
            row_status=item["row_status"],
            gps_valid=item["gps_valid"],
            gps_flags_json=item["gps_flags"],
            errors_json=item["errors"],
            warnings_json=item["warnings"],
            raw_payload_json=item["raw_payload"],
            normalized_payload_json=item["normalized"],
            content_fingerprint=item["fingerprint"],
            duplicate_of_record_id=item["duplicate_of_record_id"],
        )
        db.add(row_model)
        row_models.append(row_model)

    record_verification_audit(
        db,
        record_type="import_batch",
        record_id=batch.id,
        record_code=batch.batch_code,
        action="batch_previewed",
        principal=principal,
        previous_status=None,
        new_status="preview",
        metadata={
            "dataset_type": dataset_type,
            "filename": batch.original_filename,
            "total_rows": batch.total_rows,
            "valid_rows": valid_count,
            "warning_rows": warning_count,
            "invalid_rows": invalid_count,
            "duplicate_rows": dup_count,
        },
    )
    db.commit()
    db.refresh(batch)

    can_commit = (existing_committed_batch is None) and ((valid_count + warning_count) > 0)
    if existing_committed_batch is not None:
        commit_notice = (
            f"Duplicate bulk upload blocked: an identical file was already committed in batch "
            f"{existing_committed_batch.batch_code}."
        )
    elif (valid_count + warning_count) == 0:
        commit_notice = "No valid rows available to import. Resolve row validation errors before committing."
    else:
        commit_notice = (
            f"Ready to commit {valid_count + warning_count} eligible row(s) as PENDING verification. "
            "Imported records are never automatically marked VERIFIED."
        )

    return {
        "batch": batch,
        "duplicate_batch_detected": existing_committed_batch is not None,
        "duplicate_batch_code": existing_committed_batch.batch_code if existing_committed_batch else None,
        "can_commit": can_commit,
        "commit_notice": commit_notice,
        "rows": row_models[:250],
        "rows_truncated": len(row_models) > 250,
    }


def commit_import_batch(
    db: Session,
    *,
    batch_id: uuid.UUID,
    include_warning_rows: bool,
    notes: str | None,
    principal: AuthenticatedPrincipal,
) -> dict[str, Any]:
    """Commit eligible preview rows transaction-safely into `incidents` or `sightings` as PENDING."""
    batch_stmt = select(DataImportBatch).where(DataImportBatch.id == batch_id)
    if is_postgres_backend(db):
        batch_stmt = batch_stmt.with_for_update()
    batch = db.execute(batch_stmt).scalar_one_or_none()
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Import batch not found."
        )
    if batch.status == "committed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Import batch {batch.batch_code} has already been committed.",
        )
    if batch.status != "preview":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Import batch {batch.batch_code} is in status '{batch.status}' and cannot be committed.",
        )

    # Re-verify duplicate bulk file guard at commit time
    dup_committed = db.execute(
        select(DataImportBatch).where(
            DataImportBatch.id != batch.id,
            DataImportBatch.dataset_type == batch.dataset_type,
            DataImportBatch.file_sha256 == batch.file_sha256,
            DataImportBatch.status == "committed",
        )
    ).scalar_one_or_none()
    if dup_committed is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Duplicate bulk import rejected: identical file was already committed in batch "
                f"{dup_committed.batch_code}."
            ),
        )

    rows = list(
        db.scalars(
            select(DataImportRow)
            .where(DataImportRow.batch_id == batch.id)
            .order_by(DataImportRow.row_number.asc())
        ).all()
    )

    eligible_statuses = {"valid", "warning"} if include_warning_rows else {"valid"}
    now_utc = datetime.now(timezone.utc)
    postgres = is_postgres_backend(db)
    created_ids: list[uuid.UUID] = []
    skipped_invalid = 0
    skipped_dup = 0

    try:
        with db.begin_nested():
            for row in rows:
                if row.row_status == "duplicate":
                    skipped_dup += 1
                    continue
                if row.row_status not in eligible_statuses or not row.normalized_payload_json:
                    skipped_invalid += 1
                    continue

                payload = row.normalized_payload_json
                issues = list(row.warnings_json or []) + list(row.gps_flags_json or [])

                if batch.dataset_type == "incidents":
                    code = (
                        payload.get("incident_code")
                        or f"IMP-INC-{now_utc.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
                    )
                    # Guard against concurrent code conflict
                    if db.execute(select(Incident.id).where(Incident.incident_code == code)).scalar_one_or_none():
                        row.row_status = "duplicate"
                        row.duplicate_of_record_id = code
                        skipped_dup += 1
                        continue
                    lat = float(payload["latitude"])
                    lng = float(payload["longitude"])
                    village_id = resolve_village_id(db, None, payload["village"])
                    inc = Incident(
                        incident_code=code,
                        species=payload["species"],
                        date_time=parse_flexible_timestamp(payload["date_time"]) or now_utc,
                        latitude=lat,
                        longitude=lng,
                        geom=make_point_geom(lat, lng, postgres),
                        village_id=village_id,
                        village=payload["village"],
                        district=payload["district"],
                        forest_range=payload["forest_range"],
                        incident_type=payload["incident_type"],
                        severity=payload["severity"],
                        human_injury=payload.get("human_injury", "None"),
                        human_injuries_count=int(payload.get("human_injuries_count", 0)),
                        livestock_loss_count=int(payload.get("livestock_loss_count", 0)),
                        crop_damage_estimated_acres=float(payload.get("crop_damage_estimated_acres", 0.0)),
                        crop_type=payload.get("crop_type"),
                        description=payload["description"],
                        status="Reported",
                        reported_by=payload["reported_by"],
                        is_demo=False,
                        verification_status="PENDING",
                        verified_by=None,
                        verified_by_user_id=None,
                        verified_at=None,
                        original_source=payload.get("original_source") or batch.original_source,
                        import_batch_id=batch.id,
                        submitted_at=now_utc,
                        submitted_by=principal.audit_label[:160],
                        submitted_by_user_id=principal.user_id,
                        gps_valid=bool(row.gps_valid),
                        validation_issues_json=issues or None,
                        raw_record_json=row.raw_payload_json,
                        content_fingerprint=row.content_fingerprint,
                    )
                    db.add(inc)
                    db.flush()
                    row.created_record_id = inc.id
                    row.row_status = "imported"
                    created_ids.append(inc.id)
                else:
                    code = (
                        payload.get("sighting_code")
                        or f"IMP-SGT-{now_utc.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
                    )
                    if db.execute(select(Sighting.id).where(Sighting.sighting_code == code)).scalar_one_or_none():
                        row.row_status = "duplicate"
                        row.duplicate_of_record_id = code
                        skipped_dup += 1
                        continue
                    lat = float(payload["latitude"])
                    lng = float(payload["longitude"])
                    sgt = Sighting(
                        sighting_code=code,
                        species=payload["species"],
                        timestamp=parse_flexible_timestamp(payload["timestamp"]) or now_utc,
                        latitude=lat,
                        longitude=lng,
                        geom=make_point_geom(lat, lng, postgres),
                        location_name=payload["location_name"],
                        district=payload["district"],
                        forest_range=payload["forest_range"],
                        herd_size=int(payload.get("herd_size", 1)),
                        movement_direction=payload.get("movement_direction", "Stationary"),
                        bearing_degrees=int(payload.get("bearing_degrees", 0)),
                        behavior=payload.get("behavior", "Foraging"),
                        juveniles_present=bool(payload.get("juveniles_present", False)),
                        observation_details=payload["observation_details"],
                        observer_name=payload["observer_name"],
                        observer_role=payload["observer_role"],
                        verified_by_forest_guard=False,
                        is_demo=False,
                        verification_status="PENDING",
                        verified_by=None,
                        verified_by_user_id=None,
                        verified_at=None,
                        original_source=payload.get("original_source") or batch.original_source,
                        observation_source=payload.get("observation_source") or "field_patrol",
                        import_batch_id=batch.id,
                        submitted_at=now_utc,
                        submitted_by=principal.audit_label[:160],
                        submitted_by_user_id=principal.user_id,
                        gps_valid=bool(row.gps_valid),
                        validation_issues_json=issues or None,
                        raw_record_json=row.raw_payload_json,
                        content_fingerprint=row.content_fingerprint,
                    )
                    db.add(sgt)
                    db.flush()
                    row.created_record_id = sgt.id
                    row.row_status = "imported"
                    created_ids.append(sgt.id)

            if not created_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="No eligible rows remained to import after validation and duplicate checks.",
                )

            batch.status = "committed"
            batch.imported_rows = len(created_ids)
            batch.committed_at = now_utc
            batch.committed_by = principal.audit_label[:160]
            if notes and notes.strip():
                batch.notes = notes.strip()

            record_verification_audit(
                db,
                record_type="import_batch",
                record_id=batch.id,
                record_code=batch.batch_code,
                action="batch_committed",
                principal=principal,
                previous_status="preview",
                new_status="committed",
                reason=(notes or "").strip() or None,
                metadata={
                    "imported_count": len(created_ids),
                    "skipped_invalid_count": skipped_invalid,
                    "skipped_duplicate_count": skipped_dup,
                    "verification_status_assigned": "PENDING",
                },
            )
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        logger.warning("Import commit integrity conflict for batch %s: %s", batch_id, exc)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Import commit rolled back due to a duplicate or constraint conflict. No partial rows were saved.",
        ) from exc
    except Exception as exc:
        db.rollback()
        logger.exception("Transaction-safe batch commit failed for batch %s: %s", batch_id, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Import commit rolled back due to a database persistence error. No partial rows were saved.",
        ) from exc

    db.commit()
    db.refresh(batch)

    return {
        "batch": batch,
        "imported_count": len(created_ids),
        "skipped_invalid_count": skipped_invalid,
        "skipped_duplicate_count": skipped_dup,
        "verification_status_assigned": "PENDING",
        "created_record_ids": created_ids,
        "message": (
            f"Committed {len(created_ids)} {batch.dataset_type} record(s) from batch {batch.batch_code} "
            "with verification_status=PENDING. Reviewer authorization is required before production analysis."
        ),
    }


def rollback_import_batch(
    db: Session,
    *,
    batch_id: uuid.UUID,
    reason: str,
    principal: AuthenticatedPrincipal,
) -> dict[str, Any]:
    """Safely roll back unverified (PENDING/REJECTED) records from a committed import batch."""
    batch = db.get(DataImportBatch, batch_id)
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Import batch not found."
        )
    if batch.status == "rolled_back":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Import batch {batch.batch_code} has already been rolled back.",
        )
    if batch.status != "committed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only committed batches can be rolled back (current status: {batch.status}).",
        )

    now_utc = datetime.now(timezone.utc)
    removed_count = 0
    retained_verified = 0

    with db.begin_nested():
        if batch.dataset_type == "incidents":
            records = list(
                db.scalars(select(Incident).where(Incident.import_batch_id == batch.id)).all()
            )
            for rec in records:
                if rec.verification_status == "VERIFIED":
                    retained_verified += 1
                    continue
                db.delete(rec)
                removed_count += 1
        else:
            records = list(
                db.scalars(select(Sighting).where(Sighting.import_batch_id == batch.id)).all()
            )
            for rec in records:
                if rec.verification_status == "VERIFIED":
                    retained_verified += 1
                    continue
                db.delete(rec)
                removed_count += 1

        rows = list(
            db.scalars(
                select(DataImportRow).where(
                    DataImportRow.batch_id == batch.id,
                    DataImportRow.row_status == "imported",
                )
            ).all()
        )
        for row in rows:
            row.row_status = "rolled_back"

        batch.status = "rolled_back"
        batch.rolled_back_at = now_utc
        batch.rolled_back_by = principal.audit_label[:160]
        batch.rollback_reason = reason.strip()

        record_verification_audit(
            db,
            record_type="import_batch",
            record_id=batch.id,
            record_code=batch.batch_code,
            action="batch_rolled_back",
            principal=principal,
            previous_status="committed",
            new_status="rolled_back",
            reason=reason.strip(),
            metadata={
                "removed_pending_count": removed_count,
                "retained_verified_count": retained_verified,
            },
        )

    db.commit()
    db.refresh(batch)

    return {
        "batch": batch,
        "removed_pending_count": removed_count,
        "retained_verified_count": retained_verified,
        "message": (
            f"Rolled back batch {batch.batch_code}: removed {removed_count} unverified record(s)"
            + (
                f" and preserved {retained_verified} already-verified record(s)."
                if retained_verified > 0
                else "."
            )
        ),
    }


# ==============================================================================
# Verification Workflow (PENDING -> VERIFIED / REJECTED)
# ==============================================================================


def verify_or_reject_record(
    db: Session,
    *,
    record_type: str,
    record_id: uuid.UUID,
    decision: str,
    reason: str | None,
    principal: AuthenticatedPrincipal,
) -> dict[str, Any]:
    """Execute controlled verification transition PENDING -> VERIFIED / REJECTED with audit trail."""
    if record_type not in {"incident", "sighting"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="record_type must be 'incident' or 'sighting'.",
        )
    if decision not in {"VERIFIED", "REJECTED"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Verification decision must be 'VERIFIED' or 'REJECTED'.",
        )
    cleaned_reason = (reason or "").strip()
    if decision == "REJECTED" and len(cleaned_reason) < 3:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A rejection reason (at least 3 characters) is required when rejecting a record.",
        )

    record = db.get(Incident, record_id) if record_type == "incident" else db.get(Sighting, record_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{record_type.title()} record not found.",
        )

    if getattr(record, "is_demo", False):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Synthetic/demo records cannot be verified or promoted as real Forest Department data. "
                "Demo records are strictly isolated from production verification."
            ),
        )

    prev_status = (getattr(record, "verification_status", None) or "PENDING").upper()
    if prev_status != "PENDING":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Record is already '{prev_status}'. Controlled verification only permits "
                "transitions from PENDING to VERIFIED or REJECTED."
            ),
        )

    if decision == "VERIFIED" and not bool(getattr(record, "gps_valid", True)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Record has invalid or out-of-bounds GPS coordinates and cannot be verified "
                "until coordinates are corrected or the record is rejected."
            ),
        )

    now_utc = datetime.now(timezone.utc)
    record.verification_status = decision
    record.verified_by = principal.audit_label[:160]
    record.verified_by_user_id = principal.user_id
    record.verified_at = now_utc
    record.rejection_reason = cleaned_reason if decision == "REJECTED" else None

    if record_type == "incident":
        record_code = record.incident_code
        if decision == "VERIFIED" and record.status == "Reported":
            record.status = "Verified"
    else:
        record_code = record.sighting_code
        record.verified_by_forest_guard = decision == "VERIFIED"

    audit = record_verification_audit(
        db,
        record_type=record_type,
        record_id=record.id,
        record_code=record_code,
        action="verified" if decision == "VERIFIED" else "rejected",
        principal=principal,
        previous_status=prev_status,
        new_status=decision,
        reason=cleaned_reason or None,
        metadata={
            "original_source": getattr(record, "original_source", "manual_entry"),
            "import_batch_id": str(record.import_batch_id) if record.import_batch_id else None,
        },
    )
    db.commit()
    db.refresh(audit)

    return {
        "record_type": record_type,
        "record_id": record.id,
        "record_code": record_code,
        "previous_status": prev_status,
        "new_status": decision,
        "verified_by": record.verified_by,
        "verified_at": now_utc,
        "rejection_reason": record.rejection_reason,
        "audit_log_id": audit.id,
    }


def list_verification_queue(
    db: Session,
    *,
    record_type: str | None = None,
    verification_status: str | None = "PENDING",
    search: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> dict[str, Any]:
    """List real-world (non-demo) incident and sighting records for officer verification."""
    items: list[dict[str, Any]] = []
    target_status = verification_status.upper() if (verification_status and verification_status != "All") else None
    q_lower = (search or "").strip().lower()

    if record_type in (None, "", "All", "incident", "incidents"):
        inc_stmt = select(Incident).where(Incident.is_demo.is_(False))
        if target_status:
            inc_stmt = inc_stmt.where(Incident.verification_status == target_status)
        for inc in db.scalars(inc_stmt.order_by(desc(Incident.created_at)).limit(500)).all():
            item = {
                "record_type": "incident",
                "record_id": inc.id,
                "record_code": inc.incident_code,
                "species": inc.species,
                "event_timestamp": inc.date_time,
                "location_label": inc.village,
                "district": inc.district,
                "forest_range": inc.forest_range,
                "latitude": float(inc.latitude),
                "longitude": float(inc.longitude),
                "gps_valid": bool(inc.gps_valid),
                "verification_status": inc.verification_status,
                "original_source": inc.original_source or "manual_entry",
                "import_batch_id": inc.import_batch_id,
                "submitted_by": inc.submitted_by or inc.reported_by,
                "submitted_at": inc.submitted_at or inc.created_at,
                "verified_by": inc.verified_by,
                "verified_at": inc.verified_at,
                "rejection_reason": inc.rejection_reason,
                "validation_issues": list(inc.validation_issues_json or []),
                "raw_record": inc.raw_record_json,
                "summary_text": f"{inc.incident_type} ({inc.severity}) — {inc.description[:180]}",
                "is_demo": False,
            }
            if q_lower:
                haystack = f"{item['record_code']} {item['species']} {item['location_label']} {item['district']} {item['original_source']} {item['summary_text']}".lower()
                if q_lower not in haystack:
                    continue
            items.append(item)

    if record_type in (None, "", "All", "sighting", "sightings"):
        s_stmt = select(Sighting).where(Sighting.is_demo.is_(False))
        if target_status:
            s_stmt = s_stmt.where(Sighting.verification_status == target_status)
        for sgt in db.scalars(s_stmt.order_by(desc(Sighting.created_at)).limit(500)).all():
            item = {
                "record_type": "sighting",
                "record_id": sgt.id,
                "record_code": sgt.sighting_code,
                "species": sgt.species,
                "event_timestamp": sgt.timestamp,
                "location_label": sgt.location_name,
                "district": sgt.district,
                "forest_range": sgt.forest_range,
                "latitude": float(sgt.latitude),
                "longitude": float(sgt.longitude),
                "gps_valid": bool(sgt.gps_valid),
                "verification_status": sgt.verification_status,
                "original_source": sgt.original_source or "manual_entry",
                "import_batch_id": sgt.import_batch_id,
                "submitted_by": sgt.submitted_by or sgt.observer_name,
                "submitted_at": sgt.submitted_at or sgt.created_at,
                "verified_by": sgt.verified_by,
                "verified_at": sgt.verified_at,
                "rejection_reason": sgt.rejection_reason,
                "validation_issues": list(sgt.validation_issues_json or []),
                "raw_record": sgt.raw_record_json,
                "summary_text": f"Sighting ({sgt.observation_source}, herd={sgt.herd_size}) — {sgt.observation_details[:180]}",
                "is_demo": False,
            }
            if q_lower:
                haystack = f"{item['record_code']} {item['species']} {item['location_label']} {item['district']} {item['original_source']} {item['summary_text']}".lower()
                if q_lower not in haystack:
                    continue
            items.append(item)

    items.sort(key=lambda x: ensure_utc(x["submitted_at"] or x["event_timestamp"]), reverse=True)
    total = len(items)
    start_idx = (page - 1) * page_size
    return {
        "items": items[start_idx : start_idx + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    }


# ==============================================================================
# Data Readiness Assessment & Transparent Data Quality Score
# ==============================================================================


def compute_data_readiness_summary(db: Session) -> dict[str, Any]:
    """Compute authoritative Data Readiness metrics strictly from real-world (non-demo) records."""
    now_utc = datetime.now(timezone.utc)

    # Load real (non-demo) records only
    real_incidents = list(db.scalars(select(Incident).where(Incident.is_demo.is_(False))).all())
    real_sightings = list(db.scalars(select(Sighting).where(Sighting.is_demo.is_(False))).all())

    # Count synthetic/demo records separately for isolation transparency
    demo_incidents_count = int(
        db.execute(select(func.count()).select_from(Incident).where(Incident.is_demo.is_(True))).scalar_one() or 0
    )
    demo_sightings_count = int(
        db.execute(select(func.count()).select_from(Sighting).where(Sighting.is_demo.is_(True))).scalar_one() or 0
    )
    demo_alerts_count = int(
        db.execute(select(func.count()).select_from(Alert).where(Alert.is_demo.is_(True))).scalar_one() or 0
    )

    # Count invalid GPS rows captured during non-demo import batches
    import_invalid_gps_rows = int(
        db.execute(
            select(func.count())
            .select_from(DataImportRow)
            .join(DataImportBatch, DataImportRow.batch_id == DataImportBatch.id)
            .where(
                DataImportBatch.is_demo.is_(False),
                DataImportBatch.status.in_(("committed", "preview")),
                DataImportRow.gps_valid.is_(False),
                DataImportRow.row_status == "invalid",
            )
        ).scalar_one()
        or 0
    )

    verified_inc = [i for i in real_incidents if i.verification_status == "VERIFIED"]
    pending_inc = [i for i in real_incidents if i.verification_status == "PENDING"]
    rejected_inc = [i for i in real_incidents if i.verification_status == "REJECTED"]

    verified_sgt = [s for s in real_sightings if s.verification_status == "VERIFIED"]
    pending_sgt = [s for s in real_sightings if s.verification_status == "PENDING"]
    rejected_sgt = [s for s in real_sightings if s.verification_status == "REJECTED"]

    valid_gps_records = sum(1 for i in real_incidents if i.gps_valid) + sum(
        1 for s in real_sightings if s.gps_valid
    )
    invalid_gps_records = (
        sum(1 for i in real_incidents if not i.gps_valid)
        + sum(1 for s in real_sightings if not s.gps_valid)
        + import_invalid_gps_rows
    )
    gps_anomaly_flagged = sum(
        1
        for rec in (*real_incidents, *real_sightings)
        if any("jump" in str(issue).lower() or "outside_india" in str(issue).lower() for issue in (rec.validation_issues_json or []))
    )

    total_real_incidents = len(real_incidents)
    total_real_sightings = len(real_sightings)
    total_verified = len(verified_inc) + len(verified_sgt)
    total_pending = len(pending_inc) + len(pending_sgt)
    total_rejected = len(rejected_inc) + len(rejected_sgt)
    total_submitted = total_real_incidents + total_real_sightings

    # Spatial, species & source coverage across real records
    divisions = sorted(
        {
            d.strip()
            for d in (
                [i.district for i in real_incidents] + [s.district for s in real_sightings]
            )
            if d and d.strip() and d.strip().lower() != "unspecified division"
        }
    )
    species_covered = sorted(
        {
            sp.strip()
            for sp in (
                [i.species for i in real_incidents] + [s.species for s in real_sightings]
            )
            if sp and sp.strip()
        }
    )

    # Build source coverage breakdown
    source_map: dict[tuple[str, str], dict[str, Any]] = {}
    for inc in real_incidents:
        src = (inc.original_source or "manual_entry").strip()
        key = (src, "incidents")
        entry = source_map.setdefault(
            key,
            {
                "source_name": src,
                "record_type": "incidents",
                "total_records": 0,
                "verified_records": 0,
                "pending_records": 0,
                "rejected_records": 0,
                "latest_timestamp": None,
            },
        )
        entry["total_records"] += 1
        if inc.verification_status == "VERIFIED":
            entry["verified_records"] += 1
        elif inc.verification_status == "PENDING":
            entry["pending_records"] += 1
        else:
            entry["rejected_records"] += 1
        ts = ensure_utc(inc.updated_at or inc.created_at or inc.date_time)
        if entry["latest_timestamp"] is None or (ts and ts > entry["latest_timestamp"]):
            entry["latest_timestamp"] = ts

    for sgt in real_sightings:
        src = (sgt.original_source or "manual_entry").strip()
        key = (src, "sightings")
        entry = source_map.setdefault(
            key,
            {
                "source_name": src,
                "record_type": "sightings",
                "total_records": 0,
                "verified_records": 0,
                "pending_records": 0,
                "rejected_records": 0,
                "latest_timestamp": None,
            },
        )
        entry["total_records"] += 1
        if sgt.verification_status == "VERIFIED":
            entry["verified_records"] += 1
        elif sgt.verification_status == "PENDING":
            entry["pending_records"] += 1
        else:
            entry["rejected_records"] += 1
        ts = ensure_utc(sgt.updated_at or sgt.created_at or sgt.timestamp)
        if entry["latest_timestamp"] is None or (ts and ts > entry["latest_timestamp"]):
            entry["latest_timestamp"] = ts

    source_coverage = sorted(
        source_map.values(),
        key=lambda x: (x["verified_records"], x["total_records"]),
        reverse=True,
    )

    timestamps = [
        ensure_utc(rec.updated_at or rec.created_at)
        for rec in (*real_incidents, *real_sightings)
        if (rec.updated_at or rec.created_at) is not None
    ]
    latest_update = max(timestamps) if timestamps else None

    # Transparent Data Quality Score (0-100)
    reviewable_total = total_verified + total_pending
    review_completion_pct = (
        ((total_verified + total_rejected) / total_submitted) * 100.0
        if total_submitted > 0
        else 0.0
    )
    verification_score = (
        (total_verified / reviewable_total) * 100.0 if reviewable_total > 0 else 0.0
    )
    gps_total = valid_gps_records + invalid_gps_records
    gps_valid_pct = (valid_gps_records / gps_total) * 100.0 if gps_total > 0 else 0.0

    inc_vol_ratio = min(1.0, len(verified_inc) / float(MIN_VERIFIED_INCIDENTS_FOR_READY))
    sgt_vol_ratio = min(1.0, len(verified_sgt) / float(MIN_VERIFIED_SIGHTINGS_FOR_READY))
    volume_score = ((inc_vol_ratio * 0.5) + (sgt_vol_ratio * 0.5)) * 100.0

    verified_sources_count = len({s["source_name"] for s in source_coverage if s["verified_records"] > 0})
    coverage_score = (
        (min(1.0, len(species_covered) / 3.0) * 0.4)
        + (min(1.0, len(divisions) / 2.0) * 0.35)
        + (min(1.0, verified_sources_count / 2.0) * 0.25)
    ) * 100.0

    quality_factors = [
        {
            "key": "verification_completeness",
            "label": "Verification Completeness",
            "score": round(verification_score, 1),
            "weight": 0.35,
            "weighted_points": round(verification_score * 0.35, 1),
            "detail": (
                f"{total_verified} verified vs {total_pending} pending real-world records."
                if reviewable_total > 0
                else "No real-world Forest Department records submitted yet."
            ),
        },
        {
            "key": "gps_integrity",
            "label": "GPS Coordinate Integrity",
            "score": round(gps_valid_pct, 1),
            "weight": 0.30,
            "weighted_points": round(gps_valid_pct * 0.30, 1),
            "detail": (
                f"{valid_gps_records} valid vs {invalid_gps_records} invalid GPS observations ({gps_valid_pct:.1f}%)."
                if gps_total > 0
                else "No real-world GPS observations available for integrity evaluation."
            ),
        },
        {
            "key": "volume_adequacy",
            "label": "Verified Dataset Volume",
            "score": round(volume_score, 1),
            "weight": 0.20,
            "weighted_points": round(volume_score * 0.20, 1),
            "detail": (
                f"{len(verified_inc)}/{MIN_VERIFIED_INCIDENTS_FOR_READY} verified incidents; "
                f"{len(verified_sgt)}/{MIN_VERIFIED_SIGHTINGS_FOR_READY} verified sightings."
            ),
        },
        {
            "key": "source_spatial_coverage",
            "label": "Source & Ecological Coverage",
            "score": round(coverage_score, 1),
            "weight": 0.15,
            "weighted_points": round(coverage_score * 0.15, 1),
            "detail": (
                f"{len(species_covered)} species, {len(divisions)} division(s), "
                f"{verified_sources_count} verified source(s)."
            ),
        },
    ]
    data_quality_score = round(sum(f["weighted_points"] for f in quality_factors), 1)

    # Explicit Readiness Requirements Checklist
    req_inc_met = len(verified_inc) >= MIN_VERIFIED_INCIDENTS_FOR_READY
    req_sgt_met = len(verified_sgt) >= MIN_VERIFIED_SIGHTINGS_FOR_READY
    req_gps_met = gps_total > 0 and gps_valid_pct >= MIN_GPS_VALID_PERCENT_FOR_READY
    req_review_met = total_submitted > 0 and review_completion_pct >= MIN_REVIEW_COMPLETION_PERCENT_FOR_READY
    req_div_met = len(divisions) >= MIN_DIVISIONS_OR_RANGES_FOR_READY
    req_score_met = data_quality_score >= MIN_QUALITY_SCORE_FOR_READY

    requirements = [
        {
            "key": "min_verified_incidents",
            "label": "Minimum Verified Historical Incidents",
            "met": req_inc_met,
            "current_value": str(len(verified_inc)),
            "required_value": f">= {MIN_VERIFIED_INCIDENTS_FOR_READY}",
            "explanation": "Verified real-world conflict incidents anchor hotspot density and severity modeling.",
        },
        {
            "key": "min_verified_sightings",
            "label": "Minimum Verified Wildlife Sightings",
            "met": req_sgt_met,
            "current_value": str(len(verified_sgt)),
            "required_value": f">= {MIN_VERIFIED_SIGHTINGS_FOR_READY}",
            "explanation": "Verified field/camera sightings with valid GPS provide recent movement signals.",
        },
        {
            "key": "gps_integrity_threshold",
            "label": "GPS Coordinate Validity Rate",
            "met": req_gps_met,
            "current_value": f"{gps_valid_pct:.1f}%",
            "required_value": f">= {MIN_GPS_VALID_PERCENT_FOR_READY:.0f}%",
            "explanation": "At least 90% of submitted observations must have valid, in-bounds WGS 84 coordinates.",
        },
        {
            "key": "verification_backlog",
            "label": "Officer Verification Completion",
            "met": req_review_met,
            "current_value": f"{review_completion_pct:.1f}% ({total_pending} pending)",
            "required_value": f">= {MIN_REVIEW_COMPLETION_PERCENT_FOR_READY:.0f}%",
            "explanation": "Submitted records must be reviewed by authorized officers before production scoring.",
        },
        {
            "key": "quality_score_threshold",
            "label": "Composite Data Quality Score",
            "met": req_score_met,
            "current_value": f"{data_quality_score:.1f} / 100",
            "required_value": f">= {MIN_QUALITY_SCORE_FOR_READY:.0f} / 100",
            "explanation": "Composite score across verification, GPS integrity, volume, and coverage.",
        },
    ]

    all_ready = req_inc_met and req_sgt_met and req_gps_met and req_review_met and req_div_met and req_score_met

    blocking_reasons: list[str] = []
    if total_submitted == 0:
        blocking_reasons.append(
            "No authentic Forest Department incident or wildlife sighting records have been ingested yet."
        )
        if demo_incidents_count > 0 or demo_sightings_count > 0:
            blocking_reasons.append(
                f"{demo_incidents_count} synthetic demo incidents and {demo_sightings_count} synthetic demo sightings "
                "exist in isolated DEMO mode and are strictly excluded from production readiness."
            )
    else:
        if not req_inc_met:
            blocking_reasons.append(
                f"Need at least {MIN_VERIFIED_INCIDENTS_FOR_READY} verified real incidents (currently {len(verified_inc)})."
            )
        if not req_sgt_met:
            blocking_reasons.append(
                f"Need at least {MIN_VERIFIED_SIGHTINGS_FOR_READY} verified real sightings (currently {len(verified_sgt)})."
            )
        if not req_gps_met:
            blocking_reasons.append(
                f"GPS coordinate validity is {gps_valid_pct:.1f}% (minimum required: {MIN_GPS_VALID_PERCENT_FOR_READY:.0f}%)."
            )
        if not req_review_met:
            blocking_reasons.append(
                f"{total_pending} submitted record(s) are still PENDING officer verification "
                f"(review completion: {review_completion_pct:.1f}%, required >= {MIN_REVIEW_COMPLETION_PERCENT_FOR_READY:.0f}%)."
            )
        if not req_div_met:
            blocking_reasons.append("At least one named Forest Division must be represented in real records.")

    # Deterministic 4-state readiness classification
    if all_ready:
        readiness_status = "READY FOR ANALYSIS"
        status_explanation = (
            "Minimum verified data volume, GPS coordinate integrity, and officer verification thresholds "
            "are met. Explainable heuristic conflict forecasting may run on verified real-world records."
        )
    elif total_submitted == 0:
        readiness_status = "INSUFFICIENT DATA"
        status_explanation = (
            "No real-world Forest Department incidents or wildlife sightings have been submitted. "
            "Production predictions and High/Critical risk alerts are gated until authentic data is ingested and verified."
        )
    elif total_pending > 0 and (total_verified == 0 or not req_review_met):
        readiness_status = "DATA VALIDATION REQUIRED"
        status_explanation = (
            f"{total_pending} real-world record(s) have been ingested and require authorized reviewer verification "
            "(PENDING -> VERIFIED / REJECTED) before they can enter production analysis."
        )
    elif total_verified >= 5:
        readiness_status = "DATA COLLECTION IN PROGRESS"
        status_explanation = (
            f"Verified real-world data collection is underway ({len(verified_inc)} incidents, {len(verified_sgt)} sightings), "
            f"but minimum production thresholds ({MIN_VERIFIED_INCIDENTS_FOR_READY} incidents & "
            f"{MIN_VERIFIED_SIGHTINGS_FOR_READY} sightings) are not yet satisfied."
        )
    else:
        readiness_status = "INSUFFICIENT DATA"
        status_explanation = (
            f"Only {total_verified} verified real-world record(s) are available. Continue ingesting and verifying "
            "authentic Forest Department records before relying on production conflict forecasts."
        )

    return {
        "readiness_status": readiness_status,
        "is_ready_for_production_analysis": all_ready,
        "status_explanation": status_explanation,
        "blocking_reasons": blocking_reasons,
        "data_quality_score": data_quality_score,
        "data_quality_methodology": READINESS_METHODOLOGY,
        "quality_factors": quality_factors,
        "requirements": requirements,
        "total_incidents": total_real_incidents,
        "verified_incidents": len(verified_inc),
        "pending_incidents": len(pending_inc),
        "rejected_incidents": len(rejected_inc),
        "total_sightings": total_real_sightings,
        "verified_sightings": len(verified_sgt),
        "pending_sightings": len(pending_sgt),
        "rejected_sightings": len(rejected_sgt),
        "valid_gps_observations": valid_gps_records,
        "invalid_gps_observations": invalid_gps_records,
        "gps_anomaly_flagged_count": gps_anomaly_flagged,
        "divisions_covered": divisions,
        "species_covered": species_covered,
        "source_coverage": source_coverage,
        "latest_data_update": latest_update,
        "evaluated_at": now_utc,
        "synthetic_isolation": {
            "demo_incidents_count": demo_incidents_count,
            "demo_sightings_count": demo_sightings_count,
            "demo_alerts_count": demo_alerts_count,
            "demo_mixed_in_production": False,
            "isolation_policy": SYNTHETIC_ISOLATION_POLICY,
        },
    }
