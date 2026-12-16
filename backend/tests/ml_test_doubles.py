"""Deterministic offline test doubles for SpeciesNet and MegaDescriptor ML models.

These test doubles implement the exact runtime contracts of
``AnimalDetectionPipeline`` and ``MegaDescriptorExtractor`` without importing
``speciesnet``, ``kagglehub``, ``timm``, or downloading model weights from
KaggleHub or Hugging Face Hub.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from pathlib import Path
import time
from typing import Any

from PIL import Image

from app.services.animal_detection import (
    AnimalDetectionPipeline,
    clamp_normalized_bbox,
)
from app.services.classification_confidence import (
    classify_with_hierarchy,
    evaluate_crop_quality,
)
from app.services.megadescriptor import MegaDescriptorExtractor
from app.services.regional_biodiversity import apply_bounded_regional_context

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "animal_detection"


@dataclass(frozen=True)
class _FixtureDetectionSpec:
    bbox: tuple[float, float, float, float]  # normalized [xmin, ymin, width, height]
    detector_confidence: float
    species_confidence: float
    taxonomy_raw: str
    reid_slot: int


# Canonical deterministic detection specs for fixture images in tests/fixtures/animal_detection/
_FIXTURE_SPECS: dict[str, tuple[_FixtureDetectionSpec, ...]] = {
    "elephant.jpg": (
        _FixtureDetectionSpec(
            bbox=(0.14, 0.16, 0.68, 0.68),
            detector_confidence=0.96,
            species_confidence=0.94,
            taxonomy_raw=(
                "1d57d5a8-6b29-4a12-901a-3b1f7c8a5e01;"
                "mammalia;proboscidea;elephantidae;elephas;maximus;asian elephant"
            ),
            reid_slot=0,
        ),
    ),
    "elephant_b.jpg": (
        _FixtureDetectionSpec(
            bbox=(0.12, 0.14, 0.72, 0.72),
            detector_confidence=0.93,
            species_confidence=0.91,
            taxonomy_raw=(
                "1d57d5a8-6b29-4a12-901a-3b1f7c8a5e01;"
                "mammalia;proboscidea;elephantidae;elephas;maximus;asian elephant"
            ),
            reid_slot=1,
        ),
    ),
    "tiger.jpg": (
        _FixtureDetectionSpec(
            bbox=(0.14, 0.14, 0.70, 0.72),
            detector_confidence=0.97,
            species_confidence=0.95,
            taxonomy_raw=(
                "e1c6c5b2-b808-4d50-bf01-90aa46f964c2;"
                "mammalia;carnivora;felidae;panthera;tigris;tiger"
            ),
            reid_slot=2,
        ),
    ),
    "tiger_b.jpg": (
        _FixtureDetectionSpec(
            bbox=(0.12, 0.15, 0.74, 0.70),
            detector_confidence=0.94,
            species_confidence=0.92,
            taxonomy_raw=(
                "e1c6c5b2-b808-4d50-bf01-90aa46f964c2;"
                "mammalia;carnivora;felidae;panthera;tigris;tiger"
            ),
            reid_slot=3,
        ),
    ),
    "multi_animals.jpg": (
        _FixtureDetectionSpec(
            bbox=(0.08, 0.18, 0.38, 0.64),
            detector_confidence=0.95,
            species_confidence=0.93,
            taxonomy_raw=(
                "1d57d5a8-6b29-4a12-901a-3b1f7c8a5e01;"
                "mammalia;proboscidea;elephantidae;elephas;maximus;asian elephant"
            ),
            reid_slot=4,
        ),
        _FixtureDetectionSpec(
            bbox=(0.52, 0.20, 0.38, 0.62),
            detector_confidence=0.92,
            species_confidence=0.89,
            taxonomy_raw=(
                "1d57d5a8-6b29-4a12-901a-3b1f7c8a5e01;"
                "mammalia;proboscidea;elephantidae;elephas;maximus;asian elephant"
            ),
            reid_slot=5,
        ),
    ),
    "empty_forest.jpg": (),
}


def _normalized_rgb_signature(pil_image: Image.Image, size: int = 16) -> list[float]:
    """Compute a brightness-invariant zero-mean unit-norm RGB descriptor (768 floats)."""
    resampling = getattr(Image, "Resampling", Image).BILINEAR
    thumb = pil_image.convert("RGB").resize((size, size), resampling)
    vals = [float(b) for b in thumb.tobytes()]
    n = len(vals)
    mean = sum(vals) / n
    centered = [v - mean for v in vals]
    norm = math.sqrt(sum(v * v for v in centered))
    if norm <= 1e-6:
        out = [0.0] * n
        if n > 0:
            out[0] = 1.0
        return out
    return [v / norm for v in centered]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


_FULL_FIXTURE_SIGNATURES: dict[str, list[float]] | None = None
_REID_SIGNATURE_INDEX: list[tuple[int, list[float]]] | None = None


def _get_full_fixture_signatures() -> dict[str, list[float]]:
    global _FULL_FIXTURE_SIGNATURES
    if _FULL_FIXTURE_SIGNATURES is None:
        sigs: dict[str, list[float]] = {}
        for filename in _FIXTURE_SPECS:
            path = FIXTURES_DIR / filename
            if path.is_file():
                with Image.open(path) as img:
                    sigs[filename] = _normalized_rgb_signature(img)
        _FULL_FIXTURE_SIGNATURES = sigs
    return _FULL_FIXTURE_SIGNATURES


def _get_reid_signature_index() -> list[tuple[int, list[float]]]:
    global _REID_SIGNATURE_INDEX
    if _REID_SIGNATURE_INDEX is None:
        entries: list[tuple[int, list[float]]] = []
        for filename, specs in _FIXTURE_SPECS.items():
            if not specs:
                continue
            path = FIXTURES_DIR / filename
            if not path.is_file():
                continue
            with Image.open(path) as img:
                rgb = img.convert("RGB")
                width, height = rgb.size
                # Full-image signature maps to lead animal slot (supports direct extract_embedding calls)
                entries.append((specs[0].reid_slot, _normalized_rgb_signature(rgb)))
                for spec in specs:
                    bbox = clamp_normalized_bbox(list(spec.bbox), width, height)
                    x0, y0 = bbox["pixel_xmin"], bbox["pixel_ymin"]
                    x1 = min(width, x0 + max(1, bbox["pixel_width"]))
                    y1 = min(height, y0 + max(1, bbox["pixel_height"]))
                    crop = rgb.crop((x0, y0, x1, y1)) if x1 > x0 and y1 > y0 else rgb
                    entries.append((spec.reid_slot, _normalized_rgb_signature(crop)))
        _REID_SIGNATURE_INDEX = entries
    return _REID_SIGNATURE_INDEX


class FakeAnimalDetectionPipeline(AnimalDetectionPipeline):
    """Offline, deterministic AnimalDetectionPipeline double for unit and API tests."""

    def __init__(
        self,
        model_name: str = "test-double/speciesnet-v4.0.3a",
        *,
        geofence_enabled: bool = True,
        min_detection_confidence: float = 0.20,
        min_species_confidence: float = 0.35,
        max_detections_per_image: int = 25,
    ) -> None:
        super().__init__(
            model_name=model_name,
            geofence_enabled=geofence_enabled,
            min_detection_confidence=min_detection_confidence,
            min_species_confidence=min_species_confidence,
            max_detections_per_image=max_detections_per_image,
        )
        self._detector_model_name = "MegaDetector v5 (test-double)"
        self._classifier_model_name = "SpeciesNet v4.0.3a (test-double)"
        self._speciesnet_version = "4.0.3a-test"
        self._loaded = True

    def ensure_loaded(self) -> None:
        self._loaded = True

    def _resolve_fixture_specs(
        self, pil_image: Image.Image, image_key: str
    ) -> tuple[_FixtureDetectionSpec, ...]:
        sig = _normalized_rgb_signature(pil_image)
        best_name: str | None = None
        best_score = -1.0
        for name, ref_sig in _get_full_fixture_signatures().items():
            score = _cosine(sig, ref_sig)
            if score > best_score:
                best_score = score
                best_name = name

        if best_name is not None and best_score >= 0.80:
            return _FIXTURE_SPECS[best_name]

        key_lower = (image_key or "").lower()
        if "empty" in key_lower or "blank" in key_lower:
            return ()
        if "tiger" in key_lower or "tig" in key_lower:
            return _FIXTURE_SPECS["tiger.jpg"]
        if "multi" in key_lower:
            return _FIXTURE_SPECS["multi_animals.jpg"]
        return _FIXTURE_SPECS["elephant.jpg"]

    def analyze_image(
        self,
        pil_image: Image.Image,
        *,
        image_key: str = "upload.jpg",
        country_code: str | None = None,
        admin1_region: str | None = None,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        if pil_image.mode != "RGB":
            pil_image = pil_image.convert("RGB")
        width, height = pil_image.size
        clean_country = country_code.strip().upper() if country_code and country_code.strip() else None
        clean_admin1 = admin1_region.strip() if admin1_region and admin1_region.strip() else None

        specs = [
            spec
            for spec in self._resolve_fixture_specs(pil_image, image_key)
            if spec.detector_confidence >= self.min_detection_confidence
        ][: self.max_detections_per_image]

        parsed_items: list[dict[str, Any]] = []
        animal_items: list[dict[str, Any]] = []

        for idx, spec in enumerate(specs, start=1):
            bbox_dict = clamp_normalized_bbox(list(spec.bbox), width, height)
            x0, y0 = bbox_dict["pixel_xmin"], bbox_dict["pixel_ymin"]
            x1 = min(width, x0 + max(1, bbox_dict["pixel_width"]))
            y1 = min(height, y0 + max(1, bbox_dict["pixel_height"]))
            crop_img = pil_image.crop((x0, y0, x1, y1)) if x1 > x0 and y1 > y0 else pil_image

            crop_q = evaluate_crop_quality(
                xmin=float(bbox_dict["xmin"]),
                ymin=float(bbox_dict["ymin"]),
                width=float(bbox_dict["width"]),
                height=float(bbox_dict["height"]),
                image_width=width,
                image_height=height,
            )
            if self.geofence_enabled:
                regional_res = apply_bounded_regional_context(
                    [(spec.taxonomy_raw, spec.species_confidence)],
                    country_code=clean_country,
                    admin1_region=clean_admin1,
                )
                adjusted_cands = regional_res.candidates
                reg_meta = regional_res.regional_context
            else:
                adjusted_cands = [(spec.taxonomy_raw, spec.species_confidence)]
                reg_meta = None
            decision = classify_with_hierarchy(
                detector_confidence=spec.detector_confidence,
                ensemble_raw_label=spec.taxonomy_raw,
                ensemble_score=spec.species_confidence,
                prediction_source="classifier+geofence_rollup" if self.geofence_enabled else "classifier",
                raw_candidates=adjusted_cands,
                min_species_confidence=self.min_species_confidence,
                crop_quality=crop_q,
                regional_context=reg_meta,
            )
            reid_status = self.reid_hook.extract_status(crop_img, decision.species_label)

            item = {
                "index": idx,
                "category": "animal",
                "detector_confidence": decision.detector_confidence,
                "bbox": bbox_dict,
                "species_label": decision.species_label,
                "common_name": decision.common_name,
                "scientific_name": decision.scientific_name,
                "taxonomic_level": decision.taxonomic_level,
                "taxonomic_rank": decision.taxonomic_rank,
                "classification_status": decision.classification_status,
                "taxonomy_raw": spec.taxonomy_raw,
                "taxonomy_id": decision.taxonomy_id,
                "taxonomic_hierarchy": decision.taxonomic_hierarchy,
                "species_confidence": decision.species_confidence,
                "classification_confidence": decision.classification_confidence,
                "prediction_source": decision.prediction_source,
                "needs_review": decision.needs_review,
                "uncertainty_reason": decision.uncertainty_reason,
                "original_prediction": decision.original_prediction,
                "original_prediction_confidence": decision.original_prediction_confidence,
                "top_candidates": decision.top_candidates,
                "crop_quality": crop_q.to_dict(),
                "regional_context": reg_meta,
                "individual_reid_status": reid_status,
            }
            parsed_items.append(item)
            animal_items.append(item)

        animal_count = len(animal_items)
        if animal_count == 0:
            processing_status = "no_animal_detected"
            primary_species = None
            primary_common = None
            primary_scientific = None
            primary_conf = None
            primary_rank = None
            primary_status = None
            primary_taxonomy_id = None
            primary_hierarchy = None
        else:
            ranked_animals = sorted(
                animal_items,
                key=lambda x: (
                    not x["needs_review"],
                    x.get("taxonomic_level") == "species",
                    x["species_confidence"],
                    x["detector_confidence"],
                ),
                reverse=True,
            )
            lead = ranked_animals[0]
            all_need_review = all(x["needs_review"] for x in animal_items)
            processing_status = "needs_review" if all_need_review else "completed"
            primary_species = lead["species_label"]
            primary_common = lead["common_name"]
            primary_scientific = lead["scientific_name"]
            primary_conf = lead["species_confidence"]
            primary_rank = lead["taxonomic_rank"]
            primary_status = lead["classification_status"]
            primary_taxonomy_id = lead["taxonomy_id"]
            primary_hierarchy = lead["taxonomic_hierarchy"]

        duration_ms = max(1, int(round((time.perf_counter() - started) * 1000)))
        return {
            "processing_status": processing_status,
            "detection_count": len(parsed_items),
            "animal_count": animal_count,
            "primary_species": primary_species,
            "primary_common_name": primary_common,
            "primary_scientific_name": primary_scientific,
            "primary_confidence": primary_conf,
            "primary_taxonomic_rank": primary_rank,
            "primary_classification_status": primary_status,
            "primary_taxonomy_id": primary_taxonomy_id,
            "primary_hierarchy": primary_hierarchy,
            "country_code": clean_country,
            "admin1_region": clean_admin1,
            "detector_model": self._detector_model_name,
            "classifier_model": self._classifier_model_name,
            "speciesnet_version": self._speciesnet_version,
            "inference_duration_ms": duration_ms,
            "detections": parsed_items,
        }


class FakeMegaDescriptorExtractor(MegaDescriptorExtractor):
    """Offline, deterministic 768-dim L2-normalized MegaDescriptor double for tests."""

    def __init__(self, model_name: str = "BVRA/MegaDescriptor-T-224") -> None:
        super().__init__(model_name=model_name)
        self._loaded = True

    def ensure_loaded(self) -> None:
        self._loaded = True

    def extract_embedding(self, crop: Image.Image) -> list[float]:
        sig = _normalized_rgb_signature(crop, size=16)  # 768 floats, L2-normalized

        best_slot: int | None = None
        best_score = -1.0
        for slot, ref_sig in _get_reid_signature_index():
            score = _cosine(sig, ref_sig)
            if score > best_score:
                best_score = score
                best_slot = slot

        if best_slot is not None and best_score >= 0.80:
            # Disjoint 64-dim orthogonal subspaces within 768 dims keep distinct fixture
            # individuals orthogonal (~0.0 cosine) while identical / brightness-adjusted
            # crops of the same individual yield high cosine similarity (>= 0.98).
            vec = [0.0] * self.embedding_dim
            base = (best_slot % 12) * 64
            for i in range(64):
                anchor = 1.0 if (i % 2 == 0) else -0.5
                detail = sig[(i * 12) % len(sig)]
                vec[base + i] = anchor + 0.15 * detail
            norm = math.sqrt(sum(v * v for v in vec))
            return [v / norm for v in vec]

        return sig
