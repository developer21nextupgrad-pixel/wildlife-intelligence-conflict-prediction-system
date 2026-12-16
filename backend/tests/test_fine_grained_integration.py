"""Integration tests for Alembic 0018 schema, persisted fine-grained taxonomy API payloads,
separated confidences, dynamic taxon reference endpoint, and Re-ID cross-species boundary checks.

Requires the full backend `.venv` runtime (SQLAlchemy, FastAPI, Pydantic, PIL, cv2).
"""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models import (
    AnimalDetection,
    AnimalIdentity,
    CctvCamera,
    CctvDetectionEvent,
    VideoDetectionEvent,
    VideoDetectionJob,
)
from app.services.reid_service import merge_animal_identities
from app.services.spatial import make_point_geom
from tests.conftest import auth_headers


def test_alembic_0018_columns_present_on_orm_tables(db_session: Session) -> None:
    inspector = inspect(db_session.bind)
    assert inspector is not None

    det_cols = {c["name"] for c in inspector.get_columns("animal_detections")}
    for col in (
        "primary_common_name",
        "primary_scientific_name",
        "primary_taxonomic_rank",
        "primary_classification_status",
        "primary_taxonomy_id",
        "primary_taxonomic_hierarchy",
    ):
        assert col in det_cols

    vjob_cols = {c["name"] for c in inspector.get_columns("video_detection_jobs")}
    for col in (
        "primary_scientific_name",
        "primary_taxonomic_rank",
        "primary_classification_status",
        "primary_taxonomy_id",
    ):
        assert col in vjob_cols

    vevent_cols = {c["name"] for c in inspector.get_columns("video_detection_events")}
    for col in (
        "common_name",
        "scientific_name",
        "taxonomic_rank",
        "classification_status",
        "classification_confidence",
        "uncertainty_reason",
        "original_prediction",
    ):
        assert col in vevent_cols

    cctv_cols = {c["name"] for c in inspector.get_columns("cctv_detection_events")}
    for col in (
        "common_name",
        "scientific_name",
        "taxonomic_rank",
        "classification_status",
        "classification_confidence",
        "uncertainty_reason",
        "original_prediction",
    ):
        assert col in cctv_cols

    id_cols = {c["name"] for c in inspector.get_columns("animal_identities")}
    for col in (
        "common_name",
        "scientific_name",
        "taxonomic_rank",
        "taxonomy_id",
        "taxonomic_hierarchy",
    ):
        assert col in id_cols


def test_taxonomy_taxa_endpoint_returns_global_reference_list(
    client: TestClient,
    test_settings,
) -> None:
    res = client.get(
        "/api/v1/animal-intelligence/taxonomy/taxa",
        headers=auth_headers(test_settings, role="operator"),
    )
    assert res.status_code == 200
    payload = res.json()
    sci_names = {item["scientific_name"] for item in payload}
    assert len(payload) >= 20
    assert {"Panthera uncia", "Canis lupus", "Canis lupus familiaris", "Elephas maximus", "Loxodonta africana"} <= sci_names


def test_reid_merge_rejects_distinct_species_within_same_family(db_session: Session) -> None:
    now = datetime.now(timezone.utc)
    wolf = AnimalIdentity(
        animal_code="WLF-001",
        species="Gray Wolf",
        common_name="Gray Wolf",
        scientific_name="Canis lupus",
        taxonomic_rank="species",
        species_prefix="WLF",
        species_family="canis_lupus",
        first_seen_at=now,
        last_seen_at=now,
        total_sightings=1,
        status="active",
    )
    dog = AnimalIdentity(
        animal_code="DOG-001",
        species="Domestic Dog",
        common_name="Domestic Dog",
        scientific_name="Canis lupus familiaris",
        taxonomic_rank="subspecies",
        species_prefix="DOG",
        species_family="canis_lupus_familiaris",
        first_seen_at=now,
        last_seen_at=now,
        total_sightings=1,
        status="active",
    )
    db_session.add_all([wolf, dog])
    db_session.flush()

    with pytest.raises(ValueError, match="different species|species"):
        merge_animal_identities(
            db_session,
            source_id=dog.id,
            target_id=wolf.id,
            reviewer_name="Test Reviewer",
            reason="Should fail across subspecies/species boundary",
        )


def test_api_serializes_null_classification_confidence_and_hierarchy(
    client: TestClient,
    db_session: Session,
    test_settings,
) -> None:
    det_id = uuid.uuid4()
    det = AnimalDetection(
        id=det_id,
        image_url="/static/test-det.jpg",
        original_filename="camera_trap_01.jpg",
        file_size_bytes=12345,
        image_width=1280,
        image_height=720,
        processing_status="needs_review",
        detection_count=1,
        animal_count=1,
        primary_species="Unknown / Needs Review",
        primary_common_name=None,
        primary_scientific_name=None,
        primary_confidence=0.0,
        primary_taxonomic_rank="unknown",
        primary_classification_status="unknown",
        primary_taxonomic_hierarchy={},
        detections_json=[
            {
                "index": 1,
                "category": "animal",
                "detector_confidence": 0.91,
                "species_confidence": 0.0,
                "classification_confidence": None,
                "species_label": "Unknown / Needs Review",
                "taxonomic_level": "unknown",
                "taxonomic_rank": "unknown",
                "classification_status": "unknown",
                "needs_review": True,
                "uncertainty_reason": "missing_classifier_score",
                "bbox": {
                    "xmin": 0.1,
                    "ymin": 0.2,
                    "width": 0.3,
                    "height": 0.4,
                    "pixel_xmin": 128,
                    "pixel_ymin": 144,
                    "pixel_width": 384,
                    "pixel_height": 288,
                },
                "top_candidates": [],
            }
        ],
    )
    cam = CctvCamera(
        name="Ridge Cam",
        stream_protocol="rtsp",
        stream_url_encrypted="enc",
        location_name="Spiti Ridge",
        geom=make_point_geom(78.0, 32.2),
        is_active=True,
    )
    db_session.add_all([det, cam])
    db_session.flush()

    ev = CctvDetectionEvent(
        camera_id=cam.id,
        frame_index=1,
        track_id=5,
        species_label="Panthera",
        common_name="Panthera",
        scientific_name="Panthera",
        taxonomic_rank="genus",
        classification_status="genus_uncertain",
        detector_confidence=0.90,
        classification_confidence=0.52,
        species_confidence=0.52,
        uncertainty_reason="rolled_up_to_genus_ambiguous_sibling",
        original_prediction="Snow Leopard",
        bbox_json={"xmin": 0.2, "ymin": 0.2, "width": 0.4, "height": 0.5},
        needs_review=True,
    )
    vjob = VideoDetectionJob(
        original_filename="ridge.mp4",
        content_type="video/mp4",
        file_size_bytes=99999,
        status="completed",
        primary_species="Snow Leopard",
        primary_scientific_name="Panthera uncia",
        primary_taxonomic_rank="species",
        primary_classification_status="species_confirmed",
    )
    db_session.add_all([ev, vjob])
    db_session.flush()
    vev = VideoDetectionEvent(
        job_id=vjob.id,
        frame_index=0,
        timestamp_seconds=0.0,
        track_id=1,
        species_label="Snow Leopard",
        common_name="Snow Leopard",
        scientific_name="Panthera uncia",
        taxonomic_rank="species",
        classification_status="species_confirmed",
        detector_confidence=0.95,
        classification_confidence=0.91,
        species_confidence=0.91,
        bbox_json={"xmin": 0.1, "ymin": 0.1, "width": 0.4, "height": 0.5},
        needs_review=False,
    )
    db_session.add(vev)
    db_session.commit()

    det_res = client.get(
        f"/api/v1/detections/{det_id}",
        headers=auth_headers(test_settings, role="operator"),
    )
    assert det_res.status_code == 200
    det_body = det_res.json()
    assert det_body["detections"][0]["detector_confidence"] == pytest.approx(0.91)
    assert det_body["detections"][0]["classification_confidence"] is None
    assert det_body["primary_classification_status"] == "unknown"

    cctv_res = client.get(
        "/api/v1/cctv/events",
        headers=auth_headers(test_settings, role="operator"),
    )
    assert cctv_res.status_code == 200
    assert cctv_res.json()[0]["scientific_name"] == "Panthera"
    assert cctv_res.json()[0]["original_prediction"] == "Snow Leopard"
