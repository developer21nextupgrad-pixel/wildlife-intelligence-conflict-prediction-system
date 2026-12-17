"""Integration tests for Alembic 0018 schema, persisted fine-grained taxonomy API payloads,
separated confidences, dynamic taxon reference endpoint, and Re-ID cross-species boundary checks.

Requires the full backend `.venv` runtime (SQLAlchemy, FastAPI, Pydantic, PIL, cv2).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models import (
    AnimalDetection,
    AnimalIdentity,
    CctvCamera,
    CctvDetectionEvent,
    ReidMatch,
    VideoDetectionEvent,
    VideoDetectionJob,
)
from app.services.reid_service import (
    apply_manual_review,
    merge_animal_identities,
    resolve_animal_identity,
)
from app.services.spatial import make_point_geom
from app.services.storage import LocalFilesystemStorageBackend
from tests.conftest import auth_headers, make_test_settings
from tests.ml_test_doubles import FakeMegaDescriptorExtractor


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
        "primary_hierarchy",
    ):
        assert col in det_cols

    vjob_cols = {c["name"] for c in inspector.get_columns("video_detection_jobs")}
    for col in (
        "primary_taxonomic_rank",
        "primary_classification_status",
        "primary_taxonomy_id",
        "primary_hierarchy",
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
        "species",
        "species_family",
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
    items = payload["items"]
    assert payload["total"] == len(items)
    sci_names = {item["scientific_name"] for item in items}
    assert len(items) >= 20
    assert {
        "Panthera uncia",
        "Canis lupus",
        "Canis lupus familiaris",
        "Elephas maximus",
        "Loxodonta africana",
    } <= sci_names

    # Valid nullable fields (such as subspecies=None for species-level taxa) must remain None
    snow_leopard = next(item for item in items if item["scientific_name"] == "Panthera uncia")
    assert snow_leopard["hierarchy"].get("subspecies") is None
    assert snow_leopard["species_family"] == "snow_leopard"


def test_taxonomy_taxa_serialization_preserves_nullable_subspecies_and_missing_family(
    client: TestClient,
    test_settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _RegistryStub:
        def list_reference_taxa(self) -> list[dict]:
            return [
                {
                    "taxonomy_id": "test-species-only",
                    "scientific_name": "Cuon alpinus",
                    "common_name": "Dhole",
                    "taxonomic_rank": "species",
                    "hierarchy": {
                        "kingdom": "Animalia",
                        "phylum": "Chordata",
                        "class": "Mammalia",
                        "order": "Carnivora",
                        "family": "Canidae",
                        "genus": "Cuon",
                        "species": "Cuon alpinus",
                        "subspecies": None,
                    },
                    "species_family": None,
                    "aliases": ["Indian Wild Dog"],
                }
            ]

    monkeypatch.setattr(
        "app.api.routes.animal_intelligence.get_taxonomy_registry",
        lambda: _RegistryStub(),
    )
    res = client.get(
        "/api/v1/animal-intelligence/taxonomy/taxa",
        headers=auth_headers(test_settings, role="operator"),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["scientific_name"] == "Cuon alpinus"
    assert item["hierarchy"]["subspecies"] is None
    assert item["species_family"] is None
    assert item["aliases"] == ["Indian Wild Dog"]


def test_reid_merge_rejects_distinct_species_within_same_family(db_session: Session) -> None:
    now = datetime.now(timezone.utc)
    wolf = AnimalIdentity(
        animal_code="WLF-001",
        species="Gray Wolf",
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
            source_identity_id=dog.id,
            target_identity_id=wolf.id,
            reviewed_by="Test Reviewer",
            reason="Should fail across subspecies/species boundary",
        )


def test_reid_creates_identity_with_taxonomic_hierarchy_dict_and_reject_flow(
    db_session: Session,
    tmp_path: Path,
) -> None:
    import numpy as np

    storage = LocalFilesystemStorageBackend(tmp_path / "storage")
    extractor = FakeMegaDescriptorExtractor()
    settings = make_test_settings(megadescriptor_enabled=True)
    # Build a crisp high-contrast checkerboard crop so Laplacian blur & contrast gates pass cleanly
    arr = np.zeros((192, 192, 3), dtype=np.uint8)
    for y in range(0, 192, 16):
        for x in range(0, 192, 16):
            arr[y : y + 16, x : x + 16] = (210, 145, 70) if ((x // 16 + y // 16) % 2 == 0) else (25, 25, 30)
    crop = Image.fromarray(arr, mode="RGB")
    now = datetime.now(timezone.utc)

    outcome = resolve_animal_identity(
        db_session,
        source_type="video",
        crop_image=crop,
        species_label="Tiger",
        scientific_name="Panthera tigris",
        needs_review=False,
        observed_at=now,
        storage=storage,
        extractor=extractor,
        settings=settings,
        crop_storage_key=f"crops/{uuid.uuid4()}.jpg",
        source_dedup_key=f"video-reg-{uuid.uuid4()}",
    )
    assert outcome.decision == "new_individual"
    assert outcome.animal_identity_id is not None

    created = db_session.get(AnimalIdentity, outcome.animal_identity_id)
    assert created is not None
    assert created.scientific_name == "Panthera tigris"
    assert isinstance(created.taxonomic_hierarchy, dict)
    assert created.taxonomic_hierarchy.get("species") == "Panthera tigris"
    assert created.taxonomic_hierarchy.get("genus") == "Panthera"
    assert created.taxonomic_hierarchy.get("subspecies") is None

    match = db_session.get(ReidMatch, outcome.reid_match_id)
    assert match is not None
    reviewed = apply_manual_review(
        db_session,
        match=match,
        action="reject",
        reviewed_by="Regression Reviewer",
        reason="Distinct coat stripe pattern",
        create_new_identity=True,
    )
    assert reviewed.matched_animal_id is not None
    assert reviewed.matched_animal_id != created.id
    rejected_new = db_session.get(AnimalIdentity, reviewed.matched_animal_id)
    assert rejected_new is not None
    assert isinstance(rejected_new.taxonomic_hierarchy, dict)
    assert rejected_new.taxonomic_hierarchy.get("species") == "Panthera tigris"


def test_api_serializes_null_classification_confidence_and_hierarchy(
    client: TestClient,
    db_session: Session,
    test_settings,
) -> None:
    det_id = uuid.uuid4()
    det = AnimalDetection(
        id=det_id,
        source_filename="camera_trap_01.jpg",
        content_type="image/jpeg",
        file_size_bytes=12345,
        width=1280,
        height=720,
        image_object_key="/static/test-det.jpg",
        processing_status="needs_review",
        detection_count=1,
        animal_count=1,
        primary_species="Unknown / Needs Review",
        primary_common_name=None,
        primary_scientific_name=None,
        primary_confidence=0.0,
        primary_taxonomic_rank="unknown",
        primary_classification_status="unknown",
        primary_hierarchy={},
        detector_model="md_v5a.0.1.pt",
        classifier_model="always_crop",
        detections=[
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
        camera_code="CAM-RIDGE-01",
        name="Ridge Cam",
        location_name="Spiti Ridge",
        forest_range="Spiti",
        latitude=32.2,
        longitude=78.0,
        geom=make_point_geom(78.0, 32.2, is_postgres=False),
        stream_protocol="rtsp",
        stream_url_encrypted="enc",
        masked_stream_hint="rtsp://***",
        enabled=True,
    )
    db_session.add_all([det, cam])
    db_session.flush()

    ev = CctvDetectionEvent(
        cctv_camera_id=cam.id,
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
        bbox={"xmin": 0.2, "ymin": 0.2, "width": 0.4, "height": 0.5},
        detected_at=datetime.now(timezone.utc),
        latitude=32.2,
        longitude=78.0,
        location_name="Spiti Ridge",
        forest_range="Spiti",
        dedup_key=f"cctv-reg-{uuid.uuid4()}",
        needs_review=True,
    )
    vjob = VideoDetectionJob(
        source_filename="ridge.mp4",
        content_type="video/mp4",
        file_size_bytes=99999,
        source_video_object_key="videos/ridge.mp4",
        status="completed",
        primary_species="Snow Leopard",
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
        bbox={"xmin": 0.1, "ymin": 0.1, "width": 0.4, "height": 0.5},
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
    cctv_items = cctv_res.json()["items"]
    assert cctv_items[0]["scientific_name"] == "Panthera"
    assert cctv_items[0]["original_prediction"] == "Snow Leopard"
