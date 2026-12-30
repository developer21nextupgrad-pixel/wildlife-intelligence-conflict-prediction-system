"""Opt-in integration tests for real SpeciesNet (KaggleHub) and MegaDescriptor (Hugging Face) models.

These tests are excluded from default pytest runs via ``backend/pytest.ini``
(``addopts = -m "not ml_integration"``) because loading both PyTorch models
downloads ~420 MB of weights and requires >1.5 GB of free container RAM.

Run explicitly on a host with sufficient RAM and network/cache access:
    APP_ENV=test python -u -m pytest -vv -m ml_integration tests/test_ml_models_integration.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image
import pytest

from app.services.animal_detection import AnimalDetectionPipeline
from app.services.megadescriptor import MegaDescriptorExtractor

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "animal_detection"

pytestmark = pytest.mark.ml_integration


def test_real_speciesnet_pipeline_detects_elephant_and_tiger() -> None:
    pipeline = AnimalDetectionPipeline(
        model_name="kaggle:google/speciesnet/pyTorch/v4.0.3a/1",
        geofence_enabled=True,
        min_detection_confidence=0.20,
        min_species_confidence=0.50,
        max_detections_per_image=25,
    )
    pipeline.ensure_loaded()

    with Image.open(FIXTURES_DIR / "elephant.jpg") as img:
        ele_result = pipeline.analyze_image(img.convert("RGB"), image_key="elephant.jpg", country_code="IND")
    assert ele_result["processing_status"] == "completed"
    assert ele_result["animal_count"] >= 1
    assert "elephant" in (ele_result["primary_species"] or "").lower()

    with Image.open(FIXTURES_DIR / "tiger.jpg") as img:
        tig_result = pipeline.analyze_image(img.convert("RGB"), image_key="tiger.jpg", country_code="IND")
    assert tig_result["processing_status"] == "completed"
    assert tig_result["animal_count"] >= 1
    assert tig_result["primary_species"] == "Tiger"
    assert tig_result["primary_scientific_name"] == "Panthera tigris"


def test_real_speciesnet_deer_fox_and_bobcat_phase31() -> None:
    pipeline = AnimalDetectionPipeline(
        model_name="kaggle:google/speciesnet/pyTorch/v4.0.3a/1",
        geofence_enabled=True,
        min_detection_confidence=0.20,
        min_species_confidence=0.50,
        max_detections_per_image=25,
    )
    pipeline.ensure_loaded()

    expected = {
        "deer_phase31.jpg": ("White-tailed Deer", "Odocoileus virginianus"),
        "fox_phase31.jpg": ("Red Fox", "Vulpes vulpes"),
        "bobcat_phase31.jpg": ("Bobcat", "Lynx rufus"),
    }

    for filename, (common_name, scientific_name) in expected.items():
        with Image.open(FIXTURES_DIR / filename) as img:
            result = pipeline.analyze_image(
                img.convert("RGB"),
                image_key=filename,
                country_code="USA",
            )

        animal_detections = [d for d in result["detections"] if d.get("category") == "animal"]
        assert animal_detections
        matching = [
            d for d in animal_detections
            if d.get("common_name") == common_name
            and d.get("scientific_name") == scientific_name
        ]
        assert matching, (filename, result)
        assert matching[0]["classification_status"] == "species_confirmed"
        assert matching[0]["taxonomic_rank"] == "species"
        assert matching[0].get("top_candidates")


def test_real_megadescriptor_extractor_produces_unit_768_embedding() -> None:
    extractor = MegaDescriptorExtractor()
    extractor.ensure_loaded()

    with Image.open(FIXTURES_DIR / "elephant.jpg") as img:
        vec = extractor.extract_embedding(img.convert("RGB"))

    assert len(vec) == 768
    assert all(math.isfinite(v) for v in vec)
    norm = math.sqrt(sum(v * v for v in vec))
    assert abs(norm - 1.0) < 1e-4
