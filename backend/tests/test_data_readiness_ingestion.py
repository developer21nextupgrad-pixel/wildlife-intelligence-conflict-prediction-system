"""Comprehensive backend test suite for WICPS Phase 4: Data Readiness & Data Ingestion Pipeline."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import io
import uuid
import zipfile

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import is_postgres_backend
from app.models.incident import Incident
from app.models.sighting import Sighting
from app.services.seed import seed_demo_data
from app.services.spatial import make_point_geom


def _build_minimal_xlsx(rows: list[list[str]]) -> bytes:
    """Build a minimal valid OOXML (.xlsx) workbook in memory using stdlib zipfile."""

    def _col_letter(idx: int) -> str:
        result = ""
        n = idx
        while n >= 0:
            result = chr(ord("A") + (n % 26)) + result
            n = (n // 26) - 1
        return result

    def _xml_escape(text: str) -> str:
        return (
            text.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
        )

    sheet_rows_xml: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cells: list[str] = []
        for c_idx, val in enumerate(row):
            ref = f"{_col_letter(c_idx)}{r_idx}"
            cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{_xml_escape(str(val))}</t></is></c>')
        sheet_rows_xml.append(f'<row r="{r_idx}">{"".join(cells)}</row>')

    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows_xml)}</sheetData>'
        "</worksheet>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>'
        "</workbook>"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", rels_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def test_readiness_summary_strictly_isolates_synthetic_demo_data(
    client: TestClient,
    db_session: Session,
) -> None:
    seed_demo_data(db_session)

    res = client.get("/api/v1/data-readiness/summary")
    assert res.status_code == 200
    body = res.json()

    assert body["readiness_status"] == "INSUFFICIENT DATA"
    assert body["is_ready_for_production_analysis"] is False
    assert body["total_incidents"] == 0
    assert body["verified_incidents"] == 0
    assert body["total_sightings"] == 0
    assert body["verified_sightings"] == 0
    assert body["synthetic_isolation"]["demo_mixed_in_production"] is False
    assert body["synthetic_isolation"]["demo_incidents_count"] > 0
    assert body["synthetic_isolation"]["demo_sightings_count"] > 0


def test_csv_incident_import_validation_formula_neutralization_and_pending_commit(
    client: TestClient,
    operator_client: TestClient,
    db_session: Session,
) -> None:
    csv_payload = (
        "incident_code,date_time,species,incident_type,severity,latitude,longitude,village,district,"
        "forest_range,human_injury,human_injuries_count,livestock_loss_count,"
        "crop_damage_estimated_acres,crop_type,reported_by,original_source,description\n"
        # Row 1: clean valid
        "UPFD-2026-101,2026-04-10T06:15:00Z,Elephant,Crop Raiding,High,28.4812,80.6710,"
        "Belrayan Fringe,Dudhwa Division,Belrayan Range,None,0,0,2.5,Sugarcane,"
        "Beat Guard A,Dudhwa Control Room,Herd entered sugarcane plot near boundary pillar 12.\n"
        # Row 2: CSV formula injection cell + valid GPS
        "UPFD-2026-102,2026-04-10T07:00:00Z,Tiger,Livestock Predation,High,28.5015,80.6520,"
        "=HYPERLINK(\"http://evil.test\"),Dudhwa Division,Dudhwa Range,None,0,1,0,,"
        "Beat Guard B,Dudhwa Control Room,+cmd|' /C calc'!A0 livestock killed near fireline.\n"
        # Row 3: invalid GPS (0, 0)
        "UPFD-2026-103,2026-04-10T07:30:00Z,Leopard,Sighting Near Settlement,Medium,0.0,0.0,"
        "Palya Fringe,Dudhwa Division,Palya Range,None,0,0,0,,Guard C,Dudhwa Control Room,Invalid null island.\n"
        # Row 4: intra-file duplicate of row 1
        "UPFD-2026-101,2026-04-10T06:15:00Z,Elephant,Crop Raiding,High,28.4812,80.6710,"
        "Belrayan Fringe,Dudhwa Division,Belrayan Range,None,0,0,2.5,Sugarcane,"
        "Beat Guard A,Dudhwa Control Room,Herd entered sugarcane plot near boundary pillar 12.\n"
    ).encode("utf-8")

    # Operator can preview and commit
    preview_res = operator_client.post(
        "/api/v1/data-readiness/imports/preview",
        data={
            "dataset_type": "incidents",
            "original_source": "Dudhwa Control Room Register",
            "notes": "Phase 4 test CSV upload",
        },
        files={"file": ("dudhwa_incidents.csv", csv_payload, "text/csv")},
    )
    assert preview_res.status_code == 201
    preview = preview_res.json()
    batch_id = preview["batch"]["id"]

    assert preview["duplicate_batch_detected"] is False
    assert preview["can_commit"] is True
    assert preview["batch"]["total_rows"] == 4
    assert preview["batch"]["invalid_rows"] == 1
    assert preview["batch"]["duplicate_rows"] == 1
    assert preview["batch"]["invalid_gps_rows"] == 1
    assert preview["batch"]["valid_rows"] + preview["batch"]["warning_rows"] == 2

    # Formula injection should be neutralized in normalized payload
    row2 = next(r for r in preview["rows"] if r["row_number"] == 2)
    assert row2["normalized_payload"]["village"].startswith("'")
    assert row2["normalized_payload"]["description"].startswith("'")

    # Preview MUST NOT insert any rows into operational `incidents` table
    assert db_session.scalars(select(Incident).where(Incident.is_demo.is_(False))).all() == []

    # Commit transactionally as PENDING (never auto-verified)
    commit_res = operator_client.post(
        f"/api/v1/data-readiness/imports/{batch_id}/commit",
        json={"include_warning_rows": True, "notes": "Commit validated rows"},
    )
    assert commit_res.status_code == 200
    commit_body = commit_res.json()
    assert commit_body["imported_count"] == 2
    assert commit_body["skipped_invalid_count"] == 1
    assert commit_body["skipped_duplicate_count"] == 1
    assert commit_body["verification_status_assigned"] == "PENDING"

    # Re-uploading identical file triggers duplicate SHA-256 batch guard
    dup_preview_res = operator_client.post(
        "/api/v1/data-readiness/imports/preview",
        data={"dataset_type": "incidents", "original_source": "Dudhwa Control Room Register"},
        files={"file": ("dudhwa_incidents.csv", csv_payload, "text/csv")},
    )
    assert dup_preview_res.status_code == 201
    dup_preview = dup_preview_res.json()
    assert dup_preview["duplicate_batch_detected"] is True
    assert dup_preview["can_commit"] is False

    # Readiness summary reflects DATA VALIDATION REQUIRED (pending > 0, verified == 0)
    summary = client.get("/api/v1/data-readiness/summary").json()
    assert summary["readiness_status"] == "DATA VALIDATION REQUIRED"
    assert summary["pending_incidents"] == 2
    assert summary["verified_incidents"] == 0


def test_xlsx_sightings_upload_suspicious_gps_jump_and_verification_rbac(
    anon_client: TestClient,
    operator_client: TestClient,
    reviewer_client: TestClient,
) -> None:
    # Unauthenticated access rejected
    assert anon_client.get("/api/v1/data-readiness/summary").status_code == 401

    xlsx_bytes = _build_minimal_xlsx(
        [
            [
                "sighting_code",
                "timestamp",
                "species",
                "latitude",
                "longitude",
                "location_name",
                "district",
                "forest_range",
                "observation_source",
                "observer_name",
                "observer_role",
                "herd_size",
                "movement_direction",
                "behavior",
                "juveniles_present",
                "original_source",
                "observation_details",
            ],
            [
                "UPFD-SGT-301",
                "2026-04-11T05:00:00Z",
                "Tiger",
                "28.5100",
                "80.6600",
                "Dudhwa Corridor A",
                "Dudhwa Division",
                "Dudhwa Range",
                "camera_trap",
                "RFO A. Singh",
                "Range Forest Officer",
                "1",
                "East",
                "Moving",
                "false",
                "Dudhwa Camera Trap Excel",
                "Adult tiger moving east along river trail.",
            ],
            # 120 km jump in 30 minutes for same species -> suspicious jump warning
            [
                "UPFD-SGT-302",
                "2026-04-11T05:30:00Z",
                "Tiger",
                "29.5500",
                "81.1000",
                "Distant Ridge B",
                "Pilibhit Division",
                "Mala Range",
                "camera_trap",
                "RFO A. Singh",
                "Range Forest Officer",
                "1",
                "North",
                "Moving",
                "false",
                "Dudhwa Camera Trap Excel",
                "Possible timestamp or coordinate entry error.",
            ],
        ]
    )

    preview_res = operator_client.post(
        "/api/v1/data-readiness/imports/preview",
        data={
            "dataset_type": "sightings",
            "original_source": "Dudhwa Camera Trap Excel",
        },
        files={
            "file": (
                "sightings_q2.xlsx",
                xlsx_bytes,
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert preview_res.status_code == 201
    preview = preview_res.json()
    assert preview["batch"]["file_format"] == "xlsx"
    assert preview["batch"]["total_rows"] == 2
    assert preview["batch"]["warning_rows"] >= 1
    row2 = next(r for r in preview["rows"] if r["row_number"] == 2)
    assert "suspicious_location_jump" in row2["gps_flags"]

    batch_id = preview["batch"]["id"]
    commit_res = operator_client.post(
        f"/api/v1/data-readiness/imports/{batch_id}/commit",
        json={"include_warning_rows": True},
    )
    assert commit_res.status_code == 200
    created_ids = commit_res.json()["created_record_ids"]
    assert len(created_ids) == 2

    # Operator CANNOT verify or reject (403 Forbidden)
    forbid_verify = operator_client.post(
        f"/api/v1/data-readiness/verification/sighting/{created_ids[0]}",
        json={"decision": "VERIFIED"},
    )
    assert forbid_verify.status_code == 403

    # Operator CANNOT rollback batch (403 Forbidden)
    forbid_rollback = operator_client.post(
        f"/api/v1/data-readiness/imports/{batch_id}/rollback",
        json={"reason": "Operator attempting unauthorized rollback"},
    )
    assert forbid_rollback.status_code == 403

    # Reviewer verifies first sighting
    ok_verify = reviewer_client.post(
        f"/api/v1/data-readiness/verification/sighting/{created_ids[0]}",
        json={"decision": "VERIFIED", "reason": "Confirmed against camera-trap EXIF metadata"},
    )
    assert ok_verify.status_code == 200
    assert ok_verify.json()["previous_status"] == "PENDING"
    assert ok_verify.json()["new_status"] == "VERIFIED"

    # Rejection without reason fails validation (422)
    bad_reject = reviewer_client.post(
        f"/api/v1/data-readiness/verification/sighting/{created_ids[1]}",
        json={"decision": "REJECTED", "reason": ""},
    )
    assert bad_reject.status_code == 422

    # Reviewer rolls back batch -> preserves VERIFIED row, deletes remaining unverified row
    rb_res = reviewer_client.post(
        f"/api/v1/data-readiness/imports/{batch_id}/rollback",
        json={"reason": "Second sighting had unconfirmed GPS jump"},
    )
    assert rb_res.status_code == 200
    rb_body = rb_res.json()
    assert rb_body["retained_verified_count"] == 1
    assert rb_body["removed_pending_count"] == 1

    # Audit log contains commit, verification, and rollback events
    audits = reviewer_client.get("/api/v1/data-readiness/audit-logs").json()
    actions = {item["action"] for item in audits["items"]}
    assert "batch_committed" in actions
    assert "verified" in actions
    assert "batch_rolled_back" in actions

    # Audit logs are immutable: no PUT/PATCH/DELETE endpoints exist
    assert reviewer_client.delete("/api/v1/data-readiness/audit-logs").status_code == 405
    assert reviewer_client.put("/api/v1/data-readiness/audit-logs", json={}).status_code == 405


def test_prediction_readiness_gate_demo_isolation_and_alert_suppression(
    client: TestClient,
    db_session: Session,
) -> None:
    seed_demo_data(db_session)

    # Production forecast strictly excludes demo data and suppresses High/Critical alerts
    prod_forecast = client.get(
        "/api/v1/conflict-prediction/forecast?horizon_hours=24&data_mode=production"
    )
    assert prod_forecast.status_code == 200
    pf = prod_forecast.json()
    assert pf["data_readiness"]["data_mode"] == "production"
    assert pf["data_readiness"]["is_synthetic_demo"] is False
    assert pf["data_readiness"]["readiness_status"] == "INSUFFICIENT DATA"
    assert pf["data_readiness"]["high_critical_alerts_suppressed"] is True
    assert pf["data_readiness"]["excluded_synthetic_count"] > 0
    assert pf["summary"]["total_incidents_evaluated"] == 0
    assert pf["risk_zones"] == []

    # Horizons 48h and 72h remain valid in production mode
    for h in (48, 72):
        r = client.get(f"/api/v1/conflict-prediction/forecast?horizon_hours={h}&data_mode=production")
        assert r.status_code == 200
        assert r.json()["horizon_hours"] == h

    # Explicit isolated demo sandbox exposes synthetic forecast with unmistakable labeling
    demo_forecast = client.get(
        "/api/v1/conflict-prediction/forecast?horizon_hours=24&data_mode=demo"
    )
    assert demo_forecast.status_code == 200
    df = demo_forecast.json()
    assert df["data_readiness"]["data_mode"] == "demo"
    assert df["data_readiness"]["is_synthetic_demo"] is True
    assert df["data_readiness"]["high_critical_alerts_suppressed"] is True
    assert "SYNTHETIC / DEMO" in (df["data_readiness"]["warning_message"] or "")

    # Alert decision engine suppresses alerts in production when data readiness is insufficient
    gen_prod = client.post(
        "/api/v1/alerts/generate-from-prediction",
        json={"horizon_hours": 24, "data_mode": "production"},
    )
    assert gen_prod.status_code == 200
    assert gen_prod.json()["generated_count"] == 0

    # Alert decision engine refuses to dispatch real operational alerts from synthetic demo mode
    gen_demo = client.post(
        "/api/v1/alerts/generate-from-prediction",
        json={"horizon_hours": 24, "data_mode": "demo"},
    )
    assert gen_demo.status_code == 200
    assert gen_demo.json()["generated_count"] == 0
    assert "SYNTHETIC / DEMO MODE BLOCKED" in gen_demo.json()["status_message"]


def test_readiness_transitions_to_ready_for_analysis_when_thresholds_met(
    client: TestClient,
    db_session: Session,
) -> None:
    now = datetime.now(timezone.utc)
    is_pg = is_postgres_backend(db_session)
    divisions = ["Dudhwa Division", "Pilibhit Division"]
    species_list = ["Asian Elephant", "Bengal Tiger", "Indian Leopard"]

    # Insert 20 verified real incidents + 30 verified real sightings with valid UP coordinates
    for i in range(20):
        lat = 28.48 + (i % 5) * 0.005
        lng = 80.66 + (i % 4) * 0.005
        db_session.add(
            Incident(
                id=uuid.uuid4(),
                incident_code=f"UPFD-VER-INC-{i:03d}",
                species=species_list[i % len(species_list)],
                date_time=now - timedelta(days=i % 15, hours=i % 12),
                latitude=lat,
                longitude=lng,
                geom=make_point_geom(lat, lng, is_pg),
                village=f"Village {i}",
                district=divisions[i % len(divisions)],
                forest_range="Belrayan Range",
                incident_type="Crop Depredation",
                severity="High" if i % 3 == 0 else "Moderate",
                human_injury="None",
                crop_damage_estimated_acres=1.5,
                description="Verified UPFD historical incident record.",
                status="Verified",
                reported_by="Range Forest Officer",
                is_demo=False,
                verification_status="VERIFIED",
                verified_by="DFO Reviewer",
                verified_at=now,
                original_source="Dudhwa Historical Register" if i % 2 == 0 else "Pilibhit Register",
                gps_valid=True,
                submitted_by="Field Desk",
                submitted_at=now,
            )
        )

    for j in range(30):
        lat = 28.49 + (j % 5) * 0.004
        lng = 80.67 + (j % 4) * 0.004
        db_session.add(
            Sighting(
                id=uuid.uuid4(),
                sighting_code=f"UPFD-VER-SGT-{j:03d}",
                species=species_list[j % len(species_list)],
                timestamp=now - timedelta(hours=(j % 48) + 1),
                latitude=lat,
                longitude=lng,
                geom=make_point_geom(lat, lng, is_pg),
                location_name=f"Corridor Point {j}",
                district=divisions[j % len(divisions)],
                forest_range="Dudhwa Range",
                herd_size=2 if j % 2 == 0 else 1,
                movement_direction="East",
                bearing_degrees=90,
                behavior="Moving towards village",
                juveniles_present=False,
                observation_details="Verified camera-trap observation.",
                observer_name="Beat Officer",
                observer_role="Forest Guard",
                verified_by_forest_guard=True,
                observation_source="camera_trap",
                is_demo=False,
                verification_status="VERIFIED",
                verified_by="DFO Reviewer",
                verified_at=now,
                original_source="Camera Trap Log" if j % 2 == 0 else "Patrol GPS Log",
                gps_valid=True,
                submitted_by="Field Desk",
                submitted_at=now,
            )
        )
    db_session.commit()

    summary = client.get("/api/v1/data-readiness/summary").json()
    assert summary["readiness_status"] == "READY FOR ANALYSIS"
    assert summary["is_ready_for_production_analysis"] is True
    assert summary["data_quality_score"] >= 75.0
    assert summary["verified_incidents"] == 20
    assert summary["verified_sightings"] == 30

    # Production forecast now runs on verified real records without alert suppression
    forecast_res = client.get(
        "/api/v1/conflict-prediction/forecast?horizon_hours=24&data_mode=production"
    )
    assert forecast_res.status_code == 200
    fc = forecast_res.json()
    assert fc["data_readiness"]["readiness_status"] == "READY FOR ANALYSIS"
    assert fc["data_readiness"]["is_production_ready"] is True
    assert fc["data_readiness"]["high_critical_alerts_suppressed"] is False
    assert fc["summary"]["total_incidents_evaluated"] == 20


def test_manual_incident_and_sighting_creation_preserve_pending_governance(
    operator_client: TestClient,
) -> None:
    inc_res = operator_client.post(
        "/api/v1/incidents",
        json={
            "species": "Asian Elephant",
            "date_time": "2026-04-12T04:20:00Z",
            "latitude": 28.501,
            "longitude": 80.672,
            "village": "Gauri Phanta Border",
            "district": "Dudhwa Division",
            "forest_range": "Gauri Phanta Range",
            "incident_type": "Crop Depredation",
            "severity": "Medium",
            "human_injury": "None",
            "crop_damage_estimated_acres": 1.2,
            "description": "Manual field officer report awaiting supervisor verification.",
            "reported_by": "Beat Guard S. Yadav",
        },
    )
    assert inc_res.status_code == 201
    inc = inc_res.json()
    assert inc["is_demo"] is False
    assert inc["verification_status"] == "PENDING"
    assert inc["original_source"] == "manual_entry"
    assert inc["gps_valid"] is True

    # Operator cannot bypass verification gate via PUT status='Verified'
    bypass_inc = operator_client.put(
        f"/api/v1/incidents/{inc['id']}",
        json={"status": "Verified"},
    )
    assert bypass_inc.status_code == 403

    # Updating coordinates to (0, 0) recomputes gps_valid=False
    bad_gps_inc = operator_client.put(
        f"/api/v1/incidents/{inc['id']}",
        json={"latitude": 0.0, "longitude": 0.0},
    )
    assert bad_gps_inc.status_code == 200
    assert bad_gps_inc.json()["gps_valid"] is False

    sgt_res = operator_client.post(
        "/api/v1/sightings",
        json={
            "species": "Bengal Tiger",
            "timestamp": "2026-04-12T05:10:00Z",
            "latitude": 28.515,
            "longitude": 80.680,
            "location_name": "Sonaripur Fireline",
            "district": "Dudhwa Division",
            "forest_range": "Sonaripur Range",
            "herd_size": 1,
            "movement_direction": "North-East",
            "bearing_degrees": 45,
            "behavior": "Foraging",
            "juveniles_present": False,
            "observation_details": "Direct visual sighting by patrol guard.",
            "observer_name": "Guard R. Kumar",
            "observer_role": "Forest Guard",
        },
    )
    assert sgt_res.status_code == 201
    sgt = sgt_res.json()
    assert sgt["is_demo"] is False
    assert sgt["verification_status"] == "PENDING"
    assert sgt["original_source"] == "manual_entry"
    assert sgt["gps_valid"] is True

    # Operator cannot self-verify sighting via PUT verified_by_forest_guard=True
    bypass_sgt = operator_client.put(
        f"/api/v1/sightings/{sgt['id']}",
        json={"verified_by_forest_guard": True},
    )
    assert bypass_sgt.status_code == 403

    # Updating sighting coordinates to (0, 0) recomputes gps_valid=False and persists GPS errors
    bad_gps_sgt = operator_client.put(
        f"/api/v1/sightings/{sgt['id']}",
        json={"latitude": 0.0, "longitude": 0.0},
    )
    assert bad_gps_sgt.status_code == 200
    bad_gps_sgt_body = bad_gps_sgt.json()
    assert bad_gps_sgt_body["gps_valid"] is False
    assert bad_gps_sgt_body["validation_issues_json"]

    # Manual incident creation with Null Island (0, 0) preserves GPS error details instead of discarding them
    bad_create_inc = operator_client.post(
        "/api/v1/incidents",
        json={
            "species": "Bengal Tiger",
            "date_time": datetime.now(timezone.utc).isoformat(),
            "latitude": 0.0,
            "longitude": 0.0,
            "village": "Null Island Check",
            "district": "Dudhwa Division",
            "forest_range": "Dudhwa Range",
            "incident_type": "Village Incursion",
            "severity": "Low",
            "description": "Coordinate validation persistence regression test.",
            "reported_by": "Beat Officer",
        },
    )
    assert bad_create_inc.status_code == 201
    bad_inc_body = bad_create_inc.json()
    assert bad_inc_body["gps_valid"] is False
    assert bad_inc_body["validation_issues_json"]


def test_xlsx_xxe_doctype_rejected_and_commit_failure_rolls_back_cleanly(
    operator_client: TestClient,
    db_session: Session,
    monkeypatch,
) -> None:
    # 1. Malicious XLSX containing XML DOCTYPE/ENTITY declaration must be rejected (422)
    malicious_buf = io.BytesIO()
    with zipfile.ZipFile(malicious_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            '<worksheet><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>&xxe;</t></is></c></row></sheetData></worksheet>',
        )
    xxe_res = operator_client.post(
        "/api/v1/data-readiness/imports/preview",
        data={"dataset_type": "incidents", "original_source": "Untrusted Upload"},
        files={
            "file": (
                "xxe_payload.xlsx",
                malicious_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert xxe_res.status_code == 422
    assert "DOCTYPE" in xxe_res.json()["detail"]

    # 2. Simulated DB persistence error mid-commit rolls back completely (zero partial rows saved)
    csv_two_rows = (
        "incident_code,date_time,species,incident_type,severity,latitude,longitude,village,district,"
        "forest_range,reported_by,description\n"
        "UPFD-RB-001,2026-04-12T06:00:00Z,Asian Elephant,Crop Depredation,High,28.4812,80.6710,"
        "Belrayan Fringe,Dudhwa Division,Belrayan Range,Guard A,First valid row.\n"
        "UPFD-RB-002,2026-04-12T07:00:00Z,Bengal Tiger,Livestock Predation,High,28.5015,80.6520,"
        "Dudhwa Sector,Dudhwa Division,Dudhwa Range,Guard B,Second valid row.\n"
    ).encode("utf-8")
    prev = operator_client.post(
        "/api/v1/data-readiness/imports/preview",
        data={"dataset_type": "incidents", "original_source": "Rollback Test Register"},
        files={"file": ("rollback_test.csv", csv_two_rows, "text/csv")},
    )
    assert prev.status_code == 201
    batch_id = prev.json()["batch"]["id"]

    from app.services import data_readiness_service as drs

    call_counter = {"n": 0}
    orig_resolve = drs.resolve_village_id

    def _boom_on_second(db, village_id, village_name):
        call_counter["n"] += 1
        if call_counter["n"] == 2:
            raise RuntimeError("Simulated database persistence failure on row 2")
        return orig_resolve(db, village_id, village_name)

    monkeypatch.setattr(drs, "resolve_village_id", _boom_on_second)
    failed_commit = operator_client.post(
        f"/api/v1/data-readiness/imports/{batch_id}/commit",
        json={"include_warning_rows": True},
    )
    assert failed_commit.status_code == 500
    # Zero partial incidents committed
    assert db_session.scalars(select(Incident).where(Incident.is_demo.is_(False))).all() == []
