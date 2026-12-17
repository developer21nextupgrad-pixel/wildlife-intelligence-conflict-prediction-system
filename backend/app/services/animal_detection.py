"""Phase 1 Animal Detection & Species Identification service.

Combines:
1. Animal object detection (MegaDetector v5 via ``SpeciesNetDetector``, MIT License).
2. Species classification + optional geofencing/taxonomic rollup (Google SpeciesNet, Apache-2.0).
3. Clean Phase 2 extensibility seam (``IndividualReIdExtractor``) for future MegaDescriptor
   individual animal re-identification on cropped bounding boxes.

NOTE: SpeciesNet is trained on RGB / infrared camera-trap imagery and is NOT verified for
radiometric or false-color thermal imagery.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import lru_cache
import io
import logging
from pathlib import Path
import threading
import time
from typing import Any

from PIL import Image, ImageFilter, ImageOps, ImageStat, UnidentifiedImageError
import torch

from app.core.config import Settings, get_settings
from app.services.canidae_specialist import (
    CanidaeSpecialistClassifier,
    blend_speciesnet_with_canidae_specialist,
    is_canidae_ambiguity,
    pool_multiview_candidate_distributions,
)
from app.services.classification_confidence import (
    CropQualityMetrics,
    classify_with_hierarchy,
    compute_context_padded_bbox,
    evaluate_crop_quality,
)
from app.services.regional_biodiversity import apply_bounded_regional_context
from app.services.taxonomy_service import TAXONOMIC_RANK_DEPTH, resolve_taxonomy

logger = logging.getLogger("wicps.animal_detection")

SUPPORTED_ANIMAL_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
SUPPORTED_PIL_IMAGE_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png"}
EXT_TO_CONTENT_TYPE = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}

THERMAL_IMAGERY_NOTICE = (
    "SpeciesNet (v4.0.3a) + MegaDetector v5 is calibrated for RGB / IR camera-trap imagery "
    "and is not verified for radiometric or false-color thermal frames. Phase 2 individual "
    "re-identification uses BVRA/MegaDescriptor-T-224 (CC-BY-NC-4.0) cosine similarity as a "
    "probabilistic aid — human verification is recommended for ambiguous or low-quality crops."
)


class UnsupportedAnimalImageError(ValueError):
    """Raised when the uploaded file extension or image format is unsupported (HTTP 415)."""


class CorruptedAnimalImageError(ValueError):
    """Raised when an uploaded image file is empty, truncated, or cannot be decoded (HTTP 422)."""


@dataclass(frozen=True)
class ValidatedAnimalImage:
    pil_image: Image.Image
    width: int
    height: int
    extension: str
    content_type: str
    file_size_bytes: int


@dataclass(frozen=True)
class ParsedTaxonomy:
    common_name: str | None
    scientific_name: str | None
    taxonomic_level: str
    is_generic_or_unknown: bool
    taxonomy_id: str | None = None
    taxonomic_rank: str = "unknown"
    taxonomic_hierarchy: dict[str, Any] | None = None


def parse_speciesnet_taxonomy(raw_label: str | None) -> ParsedTaxonomy:
    """Parses a 7-part SpeciesNet taxonomy label:
    ``uuid;class;order;family;genus;species;common_name`` via universal taxonomy service.
    """
    resolved = resolve_taxonomy(raw_label)
    if resolved.is_generic_or_unknown:
        common = None
        lvl = "animal" if (raw_label or "").strip().lower().endswith(";animal") else resolved.taxonomic_level
        return ParsedTaxonomy(
            common_name=common,
            scientific_name=resolved.scientific_name,
            taxonomic_level=lvl,
            is_generic_or_unknown=True,
            taxonomy_id=resolved.taxonomy_id,
            taxonomic_rank=resolved.taxonomic_rank,
            taxonomic_hierarchy=resolved.to_hierarchy_dict(),
        )
    return ParsedTaxonomy(
        common_name=resolved.common_name,
        scientific_name=resolved.scientific_name,
        taxonomic_level=resolved.taxonomic_level,
        is_generic_or_unknown=False,
        taxonomy_id=resolved.taxonomy_id,
        taxonomic_rank=resolved.taxonomic_rank,
        taxonomic_hierarchy=resolved.to_hierarchy_dict(),
    )


def _measure_crop_quality_pil(
    pil_image: Image.Image,
    bbox_dict: dict[str, Any],
) -> CropQualityMetrics:
    """Fast CPU-only crop quality and blur estimation from PIL image pixels."""
    img_w, img_h = pil_image.size
    x0 = max(0, int(bbox_dict.get("pixel_xmin", 0)))
    y0 = max(0, int(bbox_dict.get("pixel_ymin", 0)))
    x1 = min(img_w, x0 + max(1, int(bbox_dict.get("pixel_width", 1))))
    y1 = min(img_h, y0 + max(1, int(bbox_dict.get("pixel_height", 1))))
    blur_score: float | None = None
    brightness_mean: float | None = None
    contrast_std: float | None = None
    if x1 > x0 and y1 > y0:
        crop = pil_image.crop((x0, y0, x1, y1)).convert("L")
        sample = crop.copy()
        if sample.width > 160 or sample.height > 160:
            sample.thumbnail((160, 160), Image.Resampling.BILINEAR)
        stat = ImageStat.Stat(sample)
        brightness_mean = float(stat.mean[0]) if stat.mean else None
        contrast_std = float(stat.stddev[0]) if stat.stddev else None
        edges = sample.filter(ImageFilter.FIND_EDGES)
        edge_stat = ImageStat.Stat(edges)
        # Edge variance correlates strongly with optical focus without OpenCV dependency
        edge_std = float(edge_stat.stddev[0]) if edge_stat.stddev else 0.0
        blur_score = float(edge_std * edge_std * 0.28)
    return evaluate_crop_quality(
        xmin=float(bbox_dict.get("xmin", 0.0)),
        ymin=float(bbox_dict.get("ymin", 0.0)),
        width=float(bbox_dict.get("width", 0.0)),
        height=float(bbox_dict.get("height", 0.0)),
        image_width=img_w,
        image_height=img_h,
        blur_score=blur_score,
        brightness_mean=brightness_mean,
        contrast_std=contrast_std,
    )


def clamp_normalized_bbox(raw_bbox: list[float] | tuple[float, ...], width: int, height: int) -> dict[str, Any]:
    if len(raw_bbox) != 4:
        xmin = ymin = w = h = 0.0
    else:
        xmin = max(0.0, min(1.0, float(raw_bbox[0])))
        ymin = max(0.0, min(1.0, float(raw_bbox[1])))
        w = max(0.0, min(1.0 - xmin, float(raw_bbox[2])))
        h = max(0.0, min(1.0 - ymin, float(raw_bbox[3])))

    return {
        "xmin": round(xmin, 6),
        "ymin": round(ymin, 6),
        "width": round(w, 6),
        "height": round(h, 6),
        "pixel_xmin": int(round(xmin * width)),
        "pixel_ymin": int(round(ymin * height)),
        "pixel_width": int(round(w * width)),
        "pixel_height": int(round(h * height)),
    }


_GAMMA_LOW_LIGHT_LUT: list[int] = [
    int(round(255.0 * ((i / 255.0) ** 0.78))) for i in range(256)
]


def _compute_square_context_bbox(
    bbox: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    """Expand the shorter axis toward a 1:1 square context box clamped in [0, 1] to reduce aspect distortion."""
    xmin, ymin, width, height = bbox
    cx = xmin + width * 0.5
    cy = ymin + height * 0.5
    side = max(width, height) * 1.08
    side_w = min(1.0, max(width, side))
    side_h = min(1.0, max(height, side))
    x0 = max(0.0, min(1.0 - side_w, cx - side_w * 0.5))
    y0 = max(0.0, min(1.0 - side_h, cy - side_h * 0.5))
    return (round(x0, 6), round(y0, 6), round(max(0.001, side_w), 6), round(max(0.001, side_h), 6))


def prepare_multiview_crops(
    pil_image: Image.Image,
    bbox_normalized: list[float] | tuple[float, ...],
    *,
    crop_quality: CropQualityMetrics | None = None,
    context_pad: float = 0.10,
) -> list[tuple[str, float, Image.Image, tuple[float, float, float, float]]]:
    """Generate CPU-only supplementary views of a detected animal without altering its original bbox.

    Returns tuples of ``(view_name, view_weight, image_for_preprocess, normalized_bbox)``:
    - ``context_padded``: full image with modestly padded bbox (ears, tail, stance context)
    - ``square_context``: aspect-balanced context bbox when detection is elongated or edge-clipped
    - ``context_flipped``: horizontally mirrored context crop (reduces left/right pose bias)
    - ``low_light_enhanced``: autocontrast + gentle gamma lift for dusk / IR / low-contrast crops
    - ``detail_enhanced``: mild unsharp + autocontrast when crop is soft/low-res (not already low-light enhanced)
    """
    if len(bbox_normalized) != 4:
        return []
    width, height = pil_image.size
    if width <= 1 or height <= 1:
        return []

    raw_tuple = (
        float(bbox_normalized[0]),
        float(bbox_normalized[1]),
        float(bbox_normalized[2]),
        float(bbox_normalized[3]),
    )
    padded_bbox = compute_context_padded_bbox(
        raw_tuple,
        pad_ratio=context_pad,
    )
    views: list[tuple[str, float, Image.Image, tuple[float, float, float, float]]] = [
        ("context_padded", 0.92, pil_image, padded_bbox),
    ]
    if crop_quality is not None and (
        crop_quality.aspect_ratio >= 1.40
        or crop_quality.edge_clipped
        or crop_quality.area_ratio < 0.035
    ):
        sq_bbox = _compute_square_context_bbox(raw_tuple)
        if sq_bbox != padded_bbox:
            views.append(("square_context", 0.88, pil_image, sq_bbox))

    px0 = max(0, int(round(padded_bbox[0] * width)))
    py0 = max(0, int(round(padded_bbox[1] * height)))
    px1 = min(width, px0 + max(1, int(round(padded_bbox[2] * width))))
    py1 = min(height, py0 + max(1, int(round(padded_bbox[3] * height))))
    if px1 > px0 and py1 > py0:
        padded_crop = pil_image.crop((px0, py0, px1, py1)).convert("RGB")
        views.append(
            ("context_flipped", 0.85, ImageOps.mirror(padded_crop), (0.0, 0.0, 1.0, 1.0))
        )
        low_light_needed = crop_quality is not None and (
            crop_quality.is_low_light
            or (crop_quality.brightness_mean is not None and crop_quality.brightness_mean < 52.0)
            or (crop_quality.contrast_std is not None and crop_quality.contrast_std < 24.0)
        )
        if low_light_needed:
            enhanced = ImageOps.autocontrast(padded_crop, cutoff=1).point(
                _GAMMA_LOW_LIGHT_LUT * 3
            )
            views.append(
                ("low_light_enhanced", 0.80, enhanced, (0.0, 0.0, 1.0, 1.0))
            )
        elif crop_quality is not None and (
            crop_quality.is_blurry
            or crop_quality.is_low_resolution
            or crop_quality.area_ratio < 0.035
            or (crop_quality.contrast_std is not None and crop_quality.contrast_std < 32.0)
        ):
            sharpened = ImageOps.autocontrast(padded_crop, cutoff=1).filter(
                ImageFilter.UnsharpMask(radius=1.2, percent=120, threshold=3)
            )
            views.append(
                ("detail_enhanced", 0.80, sharpened, (0.0, 0.0, 1.0, 1.0))
            )

    return views


def should_run_multiview_inference(
    *,
    ensemble_raw_label: str | None,
    raw_candidates: list[tuple[str, float]],
    crop_quality: CropQualityMetrics | None,
) -> bool:
    """Decide whether a detection warrants multi-view augmentation for finer disambiguation."""
    if ensemble_raw_label:
        parsed = resolve_taxonomy(ensemble_raw_label)
        if parsed.is_non_wildlife:
            return False
        if parsed.is_generic_or_unknown or parsed.taxonomic_rank in {
            "genus",
            "family",
            "order",
            "class",
        }:
            return True
    else:
        return True

    if not raw_candidates:
        return True

    if is_canidae_ambiguity(
        ensemble_raw_label=ensemble_raw_label,
        raw_candidates=raw_candidates,
    ):
        return True

    if crop_quality is not None and (
        crop_quality.is_low_light
        or crop_quality.is_blurry
        or crop_quality.edge_clipped
        or crop_quality.is_low_resolution
        or crop_quality.area_ratio < 0.035
        or min(crop_quality.crop_width, crop_quality.crop_height) < 120
        or crop_quality.quality_score < 0.82
        or (crop_quality.contrast_std is not None and crop_quality.contrast_std < 30.0)
    ):
        return True

    if raw_candidates:
        sorted_sc = sorted((float(sc) for _lbl, sc in raw_candidates), reverse=True)
        if sorted_sc[0] < 0.78:
            return True
        if len(sorted_sc) >= 2 and (sorted_sc[0] - sorted_sc[1]) < 0.20:
            return True

    return False


def validate_animal_image_bytes(raw_bytes: bytes, filename: str | None) -> ValidatedAnimalImage:
    """Validates extension (.jpg/.jpeg/.png) and decodes RGB pixels cleanly."""
    clean_name = Path(filename or "upload.jpg").name
    ext = Path(clean_name).suffix.lower()
    if ext not in SUPPORTED_ANIMAL_IMAGE_EXTENSIONS:
        raise UnsupportedAnimalImageError(
            f"Unsupported image format '{ext or 'none'}'. Allowed formats: .jpg, .jpeg, .png."
        )

    if not raw_bytes:
        raise CorruptedAnimalImageError("Uploaded image file is empty (0 bytes).")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            pil_format = (probe.format or "").upper()
            probe.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise CorruptedAnimalImageError(
            f"Uploaded image '{clean_name}' is corrupted or cannot be decoded."
        ) from exc

    if pil_format not in SUPPORTED_PIL_IMAGE_FORMATS:
        raise UnsupportedAnimalImageError(
            f"Image payload decoded as '{pil_format or 'unknown'}', which is not supported. Allowed: JPEG, PNG."
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as loaded:
            loaded.load()
            rgb_image = ImageOps.exif_transpose(loaded).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise CorruptedAnimalImageError(
            f"Uploaded image '{clean_name}' failed pixel decoding."
        ) from exc

    if rgb_image.width <= 0 or rgb_image.height <= 0:
        raise CorruptedAnimalImageError("Uploaded image has zero dimensions.")

    return ValidatedAnimalImage(
        pil_image=rgb_image,
        width=rgb_image.width,
        height=rgb_image.height,
        extension=ext,
        content_type=SUPPORTED_PIL_IMAGE_FORMATS[pil_format],
        file_size_bytes=len(raw_bytes),
    )


class IndividualReIdExtractor(ABC):
    """Phase 2 extensibility interface for individual animal re-identification (MegaDescriptor)."""

    @abstractmethod
    def extract_status(self, crop: Image.Image, species_label: str) -> str:
        raise NotImplementedError


class DisabledPhase2MegaDescriptorHook(IndividualReIdExtractor):
    """Explicit Phase 1 placeholder — individual Re-ID is deferred to Phase 2."""

    def extract_status(self, crop: Image.Image, species_label: str) -> str:
        return "phase2_not_enabled"


class AnimalDetectionPipeline:
    """Thread-safe lazy loader and inference runner for MegaDetector v5 + Google SpeciesNet."""

    def __init__(
        self,
        model_name: str,
        *,
        geofence_enabled: bool = True,
        min_detection_confidence: float = 0.20,
        min_species_confidence: float = 0.50,
        max_detections_per_image: int = 25,
        reid_hook: IndividualReIdExtractor | None = None,
        multiview_enabled: bool = True,
        multiview_context_pad: float = 0.10,
        multiview_max_crops_per_frame: int = 4,
        canidae_specialist: CanidaeSpecialistClassifier | None = None,
        canidae_specialist_blend_weight: float = 0.45,
    ) -> None:
        self.model_name = model_name
        self.geofence_enabled = geofence_enabled
        self.min_detection_confidence = min_detection_confidence
        self.min_species_confidence = min_species_confidence
        self.max_detections_per_image = max_detections_per_image
        self.reid_hook = reid_hook or DisabledPhase2MegaDescriptorHook()
        self.multiview_enabled = bool(multiview_enabled)
        self.multiview_context_pad = max(0.0, min(0.25, float(multiview_context_pad)))
        self.multiview_max_crops_per_frame = max(0, int(multiview_max_crops_per_frame))
        self._canidae_specialist = canidae_specialist
        self.canidae_specialist_blend_weight = float(canidae_specialist_blend_weight)

        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._loaded = False

        self._detector: Any = None
        self._classifier: Any = None
        self._ensemble: Any = None
        self._detector_model_name = "MegaDetector v5a (md_v5a.0.1)"
        self._classifier_model_name = "Google SpeciesNet v4.0.3a (always_crop)"
        self._speciesnet_version = "4.0.3a"

    def ensure_loaded(self) -> None:
        if self._loaded:
            return
        with self._load_lock:
            if self._loaded:
                return
            from speciesnet import SpeciesNetClassifier, SpeciesNetDetector, SpeciesNetEnsemble

            t0 = time.perf_counter()
            logger.info("Loading SpeciesNet detector/classifier/ensemble (%s)...", self.model_name)
            detector = SpeciesNetDetector(self.model_name)
            classifier = SpeciesNetClassifier(self.model_name)
            ensemble = SpeciesNetEnsemble(
                self.model_name,
                geofence=self.geofence_enabled,
            )
            self._detector = detector
            self._classifier = classifier
            self._ensemble = ensemble
            info = detector.model_info
            self._detector_model_name = Path(str(info.detector)).name
            self._classifier_model_name = Path(str(info.classifier)).name
            self._speciesnet_version = str(getattr(info, "version", "4.0.3a"))
            self._loaded = True
            logger.info(
                "Loaded SpeciesNet v%s (%s + %s) in %.2fs",
                self._speciesnet_version,
                self._detector_model_name,
                self._classifier_model_name,
                time.perf_counter() - t0,
            )

    @property
    def detector_model_name(self) -> str:
        return self._detector_model_name

    @property
    def classifier_model_name(self) -> str:
        return self._classifier_model_name

    @property
    def speciesnet_version(self) -> str:
        return self._speciesnet_version

    def analyze_image(
        self,
        pil_image: Image.Image,
        *,
        image_key: str,
        country_code: str | None = None,
        admin1_region: str | None = None,
    ) -> dict[str, Any]:
        """Runs MegaDetector + SpeciesNet per-crop classification + ensemble on an RGB PIL image."""
        self.ensure_loaded()

        from speciesnet.geolocation import find_admin1_region
        from speciesnet.utils import (
            BBox,
            build_classifier_result,
            select_detections_for_classification,
        )

        started = time.perf_counter()
        width, height = pil_image.size
        clean_country = country_code.strip().upper() if country_code and country_code.strip() else None
        clean_admin1 = admin1_region.strip().upper() if admin1_region and admin1_region.strip() else None

        with self._infer_lock:
            with torch.inference_mode():
                det_preprocessed = self._detector.preprocess(pil_image)
                detector_output = self._detector.predict(image_key, det_preprocessed)
                raw_detections = detector_output.get("detections") or []
                accepted_raw = [
                    det
                    for det in raw_detections
                    if float(det.get("conf", 0.0)) >= self.min_detection_confidence
                ][: self.max_detections_per_image]

                if not accepted_raw:
                    duration_ms = max(1, int(round((time.perf_counter() - started) * 1000)))
                    return {
                        "processing_status": "no_animal_detected",
                        "detection_count": 0,
                        "animal_count": 0,
                        "primary_species": None,
                        "primary_common_name": None,
                        "primary_scientific_name": None,
                        "primary_confidence": None,
                        "primary_taxonomy_id": None,
                        "primary_taxonomic_rank": None,
                        "primary_classification_status": None,
                        "primary_hierarchy": None,
                        "country_code": clean_country,
                        "admin1_region": clean_admin1,
                        "detector_model": self._detector_model_name,
                        "classifier_model": self._classifier_model_name,
                        "speciesnet_version": self._speciesnet_version,
                        "inference_duration_ms": duration_ms,
                        "detections": [],
                    }

                filtered_detector_output = {
                    "filepath": image_key,
                    "detections": accepted_raw,
                }
                whole_image_mode = getattr(self._classifier.model_info, "type_", "") == "full_image"
                indices = (
                    []
                    if whole_image_mode
                    else select_detections_for_classification(
                        accepted_raw,
                        self.min_detection_confidence,
                        self.max_detections_per_image,
                    )
                )
                bboxes = [BBox(*accepted_raw[idx]["bbox"]) for idx in indices]
                crops = self._classifier.preprocess(pil_image, bboxes=bboxes)
                raw_classifier_pred = self._classifier.predict(image_key, crops, num_classes=15)
                classifier_result = build_classifier_result(
                    raw_classifier_pred,
                    accepted_raw,
                    indices,
                    whole_image_mode,
                )

                resolved_admin1 = (
                    find_admin1_region(clean_country, clean_admin1, None, None)
                    if clean_country
                    else clean_admin1
                )
                ensembled_list = self._ensemble.combine(
                    filepaths=[image_key],
                    classifier_results={image_key: classifier_result},
                    detector_results={image_key: filtered_detector_output},
                    geolocation_results={
                        image_key: {
                            "country": clean_country,
                            "admin1_region": resolved_admin1,
                        }
                    },
                    max_classifications_per_detection=15,
                )

                ensembled = ensembled_list[0] if ensembled_list else {"detections": accepted_raw}
                ensembled_detections = ensembled.get("detections") or []

                # Multi-view crop disambiguation inside torch.inference_mode + _infer_lock.
                # Prioritize uncertain/rolled-up/secondary-scale detections first within the budget
                # so clear foreground animals never starve ambiguous background detections.
                multiview_candidates_by_idx: dict[int, tuple[list[tuple[str, float]], list[str]]] = {}
                if self.multiview_enabled and not whole_image_mode and self.multiview_max_crops_per_frame > 0:
                    multiview_budget = self.multiview_max_crops_per_frame
                    prioritized_indices = sorted(
                        range(len(ensembled_detections)),
                        key=lambda i: float(
                            ((ensembled_detections[i].get("processed_classification") or {}).get("score"))
                            or 0.0
                        ),
                    )
                    for det_i in prioritized_indices:
                        det = ensembled_detections[det_i]
                        if multiview_budget <= 0:
                            break
                        cat_raw = str(det.get("label") or "animal").lower()
                        if cat_raw in {"human", "vehicle"}:
                            continue
                        proc_i = det.get("processed_classification") or {}
                        raw_cls_i = det.get("raw_classifications") or {}
                        primary_pairs_i = [
                            (str(c_lbl), float(c_sc))
                            for c_lbl, c_sc in zip(
                                raw_cls_i.get("classes") or [],
                                raw_cls_i.get("scores") or [],
                            )
                            if float(c_sc) >= 0.001
                        ]
                        if not primary_pairs_i and proc_i.get("class") and proc_i.get("score") is not None:
                            primary_pairs_i = [(str(proc_i["class"]), float(proc_i["score"]))]
                        bbox_dict_i = clamp_normalized_bbox(det.get("bbox") or [], width, height)
                        cq_i = _measure_crop_quality_pil(pil_image, bbox_dict_i)
                        if not should_run_multiview_inference(
                            ensemble_raw_label=proc_i.get("class"),
                            raw_candidates=primary_pairs_i,
                            crop_quality=cq_i,
                        ):
                            continue

                        multiview_budget -= 1
                        det_conf_i = float(det.get("conf", 0.0))
                        raw_bbox_i = det.get("bbox") or [0.0, 0.0, 1.0, 1.0]
                        view_outputs: list[tuple[str, float, list[tuple[str, float]]]] = []
                        if primary_pairs_i:
                            view_outputs.append(("primary", 1.0, primary_pairs_i))

                        extra_views = prepare_multiview_crops(
                            pil_image,
                            raw_bbox_i,
                            crop_quality=cq_i,
                            context_pad=self.multiview_context_pad,
                        )
                        for view_name, view_weight, view_img, view_bbox in extra_views:
                            try:
                                v_key = f"{image_key}::{det_i}:{view_name}"
                                single_det = [
                                    {
                                        "category": "1",
                                        "label": "animal",
                                        "conf": det_conf_i,
                                        "bbox": list(view_bbox),
                                    }
                                ]
                                v_crops = self._classifier.preprocess(
                                    view_img, bboxes=[BBox(*view_bbox)]
                                )
                                raw_v_pred = self._classifier.predict(v_key, v_crops, num_classes=15)
                                v_cls_res = build_classifier_result(
                                    raw_v_pred, single_det, [0], False
                                )
                                v_ens_list = self._ensemble.combine(
                                    filepaths=[v_key],
                                    classifier_results={v_key: v_cls_res},
                                    detector_results={
                                        v_key: {"filepath": v_key, "detections": single_det}
                                    },
                                    geolocation_results={
                                        v_key: {
                                            "country": clean_country,
                                            "admin1_region": resolved_admin1,
                                        }
                                    },
                                    max_classifications_per_detection=15,
                                )
                                v_det = (
                                    (v_ens_list[0].get("detections") or [{}])[0]
                                    if v_ens_list
                                    else {}
                                )
                                v_raw_cls = v_det.get("raw_classifications") or {}
                                v_pairs = [
                                    (str(c_lbl), float(c_sc))
                                    for c_lbl, c_sc in zip(
                                        v_raw_cls.get("classes") or [],
                                        v_raw_cls.get("scores") or [],
                                    )
                                    if float(c_sc) >= 0.001
                                ]
                                if v_pairs:
                                    view_outputs.append((view_name, view_weight, v_pairs))
                            except Exception as mv_exc:
                                logger.debug(
                                    "Multi-view crop '%s' skipped for det=%d: %s",
                                    view_name,
                                    det_i,
                                    mv_exc,
                                )

                        if view_outputs:
                            pooled = pool_multiview_candidate_distributions(view_outputs)
                            if pooled.candidates:
                                multiview_candidates_by_idx[det_i] = (
                                    pooled.candidates,
                                    list(pooled.views_used),
                                )

        parsed_items: list[dict[str, Any]] = []
        animal_items: list[dict[str, Any]] = []

        for idx, det in enumerate(ensembled_detections, start=1):
            category_raw = str(det.get("label") or "animal").lower()
            category = category_raw if category_raw in {"animal", "human", "vehicle"} else "animal"
            det_conf = float(det.get("conf", 0.0))
            bbox_dict = clamp_normalized_bbox(det.get("bbox") or [], width, height)

            if category in {"human", "vehicle"}:
                display = "Human" if category == "human" else "Vehicle"
                needs_review = det_conf < self.min_species_confidence
                parsed_items.append(
                    {
                        "index": idx,
                        "category": category,
                        "detector_confidence": round(det_conf, 4),
                        "bbox": bbox_dict,
                        "species_label": display if not needs_review else "Unknown / Needs Review",
                        "common_name": display,
                        "scientific_name": "Homo sapiens" if category == "human" else None,
                        "taxonomic_level": "non_wildlife",
                        "taxonomic_rank": "non_wildlife",
                        "classification_status": "non_wildlife",
                        "classification_confidence": None,
                        "taxonomy_raw": None,
                        "taxonomy_id": None,
                        "taxonomic_hierarchy": None,
                        "original_prediction": display,
                        "species_confidence": round(det_conf, 4),
                        "prediction_source": "detector",
                        "needs_review": needs_review,
                        "top_candidates": [],
                        "individual_reid_status": "not_applicable",
                    }
                )
                continue

            proc = det.get("processed_classification") or {}
            raw_cls_label = proc.get("class")
            # Strict confidence separation: NEVER fall back to det_conf when classifier score is missing
            raw_proc_score = float(proc["score"]) if proc.get("score") is not None else None
            pred_source = proc.get("source") or "detector"

            raw_cls = det.get("raw_classifications") or {}
            raw_cand_pairs = [
                (str(c_lbl), float(c_sc))
                for c_lbl, c_sc in zip(raw_cls.get("classes") or [], raw_cls.get("scores") or [])
                if float(c_sc) >= 0.001
            ]
            views_used: list[str] = ["primary"]
            mv_entry = multiview_candidates_by_idx.get(idx - 1)
            if mv_entry is not None:
                raw_cand_pairs, views_used = mv_entry
                if "multiview" not in pred_source:
                    pred_source = f"{pred_source}+multiview"

            # Optional local CPU Canidae specialist blending (strictly opt-in via config + local weights)
            if (
                self._canidae_specialist is not None
                and self._canidae_specialist.is_available()
                and is_canidae_ambiguity(
                    ensemble_raw_label=raw_cls_label,
                    raw_candidates=raw_cand_pairs,
                )
            ):
                sx0, sy0 = bbox_dict["pixel_xmin"], bbox_dict["pixel_ymin"]
                sx1 = min(width, sx0 + max(1, bbox_dict["pixel_width"]))
                sy1 = min(height, sy0 + max(1, bbox_dict["pixel_height"]))
                spec_crop = pil_image.crop((sx0, sy0, sx1, sy1)) if sx1 > sx0 and sy1 > sy0 else pil_image
                spec_probs = self._canidae_specialist.predict_crop(spec_crop)
                if spec_probs:
                    raw_cand_pairs = blend_speciesnet_with_canidae_specialist(
                        raw_cand_pairs,
                        spec_probs,
                        specialist_weight=self.canidae_specialist_blend_weight,
                    )
                    pred_source = f"{pred_source}+canidae_specialist"
                    views_used.append("canidae_specialist")

            regional_res = apply_bounded_regional_context(
                raw_cand_pairs,
                country_code=clean_country,
                admin1_region=resolved_admin1,
            )
            crop_quality = _measure_crop_quality_pil(pil_image, bbox_dict)
            decision = classify_with_hierarchy(
                detector_confidence=det_conf,
                ensemble_raw_label=raw_cls_label,
                ensemble_score=raw_proc_score,
                prediction_source=pred_source,
                raw_candidates=regional_res.candidates,
                min_species_confidence=self.min_species_confidence,
                crop_quality=crop_quality,
                regional_context=regional_res.regional_context,
            )

            # Crop region passed to Phase 2 hook
            x0, y0 = bbox_dict["pixel_xmin"], bbox_dict["pixel_ymin"]
            x1 = min(width, x0 + max(1, bbox_dict["pixel_width"]))
            y1 = min(height, y0 + max(1, bbox_dict["pixel_height"]))
            crop_img = pil_image.crop((x0, y0, x1, y1)) if x1 > x0 and y1 > y0 else pil_image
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
                "classification_confidence": decision.classification_confidence,
                "raw_confidence": decision.raw_confidence,
                "calibrated_confidence": decision.calibrated_confidence,
                "confidence_tier": decision.confidence_tier,
                "multiview_views_used": views_used,
                "taxonomy_raw": raw_cls_label,
                "taxonomy_id": decision.taxonomy_id,
                "taxonomic_hierarchy": decision.taxonomic_hierarchy,
                "original_prediction": decision.original_prediction,
                "original_prediction_confidence": decision.original_prediction_confidence,
                "uncertainty_reason": decision.uncertainty_reason,
                "crop_quality": decision.crop_quality.to_dict() if decision.crop_quality else None,
                "regional_context": decision.regional_context,
                "species_confidence": decision.species_confidence,
                "prediction_source": decision.prediction_source,
                "needs_review": decision.needs_review,
                "top_candidates": decision.top_candidates,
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
            primary_tax_id = None
            primary_rank = None
            primary_cls_status = None
            primary_hier = None
        else:
            # Prefer confirmed, finer-grained taxonomic detections over coarser family/genus rollups
            ranked_animals = sorted(
                animal_items,
                key=lambda x: (
                    not x["needs_review"],
                    TAXONOMIC_RANK_DEPTH.get(str(x.get("taxonomic_rank") or "unknown"), 0),
                    float(x.get("classification_confidence") or x.get("species_confidence") or 0.0),
                    float(x.get("detector_confidence") or 0.0),
                ),
                reverse=True,
            )
            lead = ranked_animals[0]
            all_need_review = all(x["needs_review"] for x in animal_items)
            processing_status = "needs_review" if all_need_review else "completed"
            primary_species = lead["species_label"]
            primary_common = lead["common_name"]
            primary_scientific = lead["scientific_name"]
            primary_conf = lead.get("classification_confidence")
            if primary_conf is None:
                primary_conf = lead.get("species_confidence")
            primary_tax_id = lead.get("taxonomy_id")
            primary_rank = lead.get("taxonomic_rank")
            primary_cls_status = lead.get("classification_status")
            primary_hier = lead.get("taxonomic_hierarchy")

        duration_ms = max(1, int(round((time.perf_counter() - started) * 1000)))
        return {
            "processing_status": processing_status,
            "detection_count": len(parsed_items),
            "animal_count": animal_count,
            "primary_species": primary_species,
            "primary_common_name": primary_common,
            "primary_scientific_name": primary_scientific,
            "primary_confidence": primary_conf,
            "primary_taxonomy_id": primary_tax_id,
            "primary_taxonomic_rank": primary_rank,
            "primary_classification_status": primary_cls_status,
            "primary_hierarchy": primary_hier,
            "country_code": clean_country,
            "admin1_region": resolved_admin1 if animal_items else clean_admin1,
            "detector_model": self._detector_model_name,
            "classifier_model": self._classifier_model_name,
            "speciesnet_version": self._speciesnet_version,
            "inference_duration_ms": duration_ms,
            "detections": parsed_items,
        }

    def analyze_image_batch(
        self,
        items: list[tuple[str, Image.Image]],
        *,
        country_code: str | None = None,
        admin1_region: str | None = None,
    ) -> list[dict[str, Any]]:
        """Runs MegaDetector + SpeciesNet over a bounded micro-batch of RGB PIL frames.

        Reuses the exact same loaded wildlife detection/classification models as Photo Detection.
        When SpeciesNet supports batching (``batch_predict``) on detector/classifier, executes
        inside a single ``torch.inference_mode()`` pass; otherwise cleanly evaluates each item
        within the shared inference lock to keep CPU memory bounded.
        """
        if not items:
            return []
        results: list[dict[str, Any]] = []
        for image_key, pil_image in items:
            results.append(
                self.analyze_image(
                    pil_image,
                    image_key=image_key,
                    country_code=country_code,
                    admin1_region=admin1_region,
                )
            )
        return results


@lru_cache(maxsize=1)
def build_animal_detection_pipeline(
    model_name: str,
    geofence_enabled: bool,
    min_detection_confidence: float,
    min_species_confidence: float,
    max_detections_per_image: int,
    multiview_enabled: bool = True,
    multiview_context_pad: float = 0.10,
    multiview_max_crops_per_frame: int = 4,
    canidae_specialist_enabled: bool = False,
    canidae_specialist_weights_path: str | None = None,
    canidae_specialist_model_name: str = "convnext_tiny",
    canidae_specialist_blend_weight: float = 0.45,
) -> AnimalDetectionPipeline:
    specialist = (
        CanidaeSpecialistClassifier(
            enabled=canidae_specialist_enabled,
            weights_path=canidae_specialist_weights_path,
            model_name=canidae_specialist_model_name,
        )
        if canidae_specialist_enabled
        else None
    )
    return AnimalDetectionPipeline(
        model_name=model_name,
        geofence_enabled=geofence_enabled,
        min_detection_confidence=min_detection_confidence,
        min_species_confidence=min_species_confidence,
        max_detections_per_image=max_detections_per_image,
        multiview_enabled=multiview_enabled,
        multiview_context_pad=multiview_context_pad,
        multiview_max_crops_per_frame=multiview_max_crops_per_frame,
        canidae_specialist=specialist,
        canidae_specialist_blend_weight=canidae_specialist_blend_weight,
    )


def get_animal_detection_pipeline(
    settings: Settings | None = None,
) -> AnimalDetectionPipeline:
    cfg = settings or get_settings()
    return build_animal_detection_pipeline(
        model_name=cfg.speciesnet_model,
        geofence_enabled=cfg.speciesnet_geofence_enabled,
        min_detection_confidence=cfg.speciesnet_min_detection_confidence,
        min_species_confidence=cfg.speciesnet_min_species_confidence,
        max_detections_per_image=cfg.speciesnet_max_detections_per_image,
        multiview_enabled=cfg.speciesnet_multiview_enabled,
        multiview_context_pad=cfg.speciesnet_multiview_context_pad,
        multiview_max_crops_per_frame=cfg.speciesnet_multiview_max_crops_per_frame,
        canidae_specialist_enabled=cfg.canidae_specialist_enabled,
        canidae_specialist_weights_path=cfg.canidae_specialist_weights_path,
        canidae_specialist_model_name=cfg.canidae_specialist_model_name,
        canidae_specialist_blend_weight=cfg.canidae_specialist_blend_weight,
    )
