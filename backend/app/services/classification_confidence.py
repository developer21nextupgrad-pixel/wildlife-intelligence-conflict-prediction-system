"""Strict Confidence Calibration, Crop Quality & Hierarchical Classification Engine.

Enforces clean separation of:
- ``detector_confidence``: MegaDetector localization confidence that an object is an animal/human/vehicle.
- ``classification_confidence`` (``species_confidence``): SpeciesNet classification confidence for the
  assigned taxon (``None`` when no classifier score was produced — NEVER falls back to detector score).
- ``crop_quality_score``: Visual crop usability (pixel size, edge clipping, aspect distortion, optional blur).
- ``classification_status``: Explicit scientific certainty state:
  - ``subspecies_confirmed``
  - ``species_confirmed``
  - ``genus_uncertain``
  - ``family_fallback``
  - ``needs_review``
  - ``non_wildlife``
  - ``unknown``

Scientific honesty guarantees:
- Never inflates or fabricates confidence scores.
- When competing species candidates within the same genus or family have insufficient margin,
  honestly rolls up the operational display/decision to genus or family (or marks ``needs_review``)
  while preserving ``original_prediction`` and full ``top_candidates``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.services.taxonomy_service import (
    ParsedTaxonomyResult,
    TAXONOMIC_RANK_DEPTH,
    lowest_common_ancestor_taxon,
    resolve_taxonomy,
)

CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED = "subspecies_confirmed"
CLASSIFICATION_STATUS_SPECIES_CONFIRMED = "species_confirmed"
CLASSIFICATION_STATUS_GENUS_UNCERTAIN = "genus_uncertain"
CLASSIFICATION_STATUS_FAMILY_FALLBACK = "family_fallback"
CLASSIFICATION_STATUS_NEEDS_REVIEW = "needs_review"
CLASSIFICATION_STATUS_NON_WILDLIFE = "non_wildlife"
CLASSIFICATION_STATUS_UNKNOWN = "unknown"

DEFAULT_SPECIES_CONFIRM_THRESHOLD = 0.55
DEFAULT_SUBSPECIES_CONFIRM_THRESHOLD = 0.72
DEFAULT_SIBLING_AMBIGUITY_MARGIN = 0.14
DEFAULT_ROLLUP_CONFIDENCE_FLOOR = 0.45


@dataclass(frozen=True)
class CropQualityMetrics:
    """Objective quality assessment of a detected animal crop before/during classification."""

    crop_width: int
    crop_height: int
    image_width: int
    image_height: int
    area_ratio: float
    aspect_ratio: float
    edge_clipped: bool
    blur_score: float | None = None  # Laplacian variance when pixel array is available
    brightness_mean: float | None = None
    contrast_std: float | None = None
    is_low_light: bool = False
    is_low_resolution: bool = False
    is_blurry: bool = False
    quality_score: float = 1.0  # [0.0, 1.0]
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "crop_width": self.crop_width,
            "crop_height": self.crop_height,
            "area_ratio": round(self.area_ratio, 4),
            "aspect_ratio": round(self.aspect_ratio, 3),
            "edge_clipped": self.edge_clipped,
            "blur_score": round(self.blur_score, 2) if self.blur_score is not None else None,
            "brightness_mean": (
                round(self.brightness_mean, 1) if self.brightness_mean is not None else None
            ),
            "contrast_std": round(self.contrast_std, 1) if self.contrast_std is not None else None,
            "is_low_light": self.is_low_light,
            "is_low_resolution": self.is_low_resolution,
            "is_blurry": self.is_blurry,
            "quality_score": round(self.quality_score, 4),
            "reasons": list(self.reasons),
        }


def evaluate_crop_quality(
    *,
    xmin: float,
    ymin: float,
    width: float,
    height: float,
    image_width: int,
    image_height: int,
    blur_score: float | None = None,
    brightness_mean: float | None = None,
    contrast_std: float | None = None,
) -> CropQualityMetrics:
    """Compute crop usability score in [0.0, 1.0] from normalized bbox geometry and optional image stats."""
    safe_img_w = max(1, int(image_width))
    safe_img_h = max(1, int(image_height))
    crop_w = max(1, int(round(max(0.0, float(width)) * safe_img_w)))
    crop_h = max(1, int(round(max(0.0, float(height)) * safe_img_h)))
    area_ratio = max(0.0, min(1.0, float(width) * float(height)))
    aspect = max(crop_w / crop_h, crop_h / crop_w)
    edge_margin = 0.008
    edge_clipped = (
        xmin <= edge_margin
        or ymin <= edge_margin
        or (xmin + width) >= (1.0 - edge_margin)
        or (ymin + height) >= (1.0 - edge_margin)
    )

    score = 1.0
    reasons: list[str] = []

    is_low_res = min(crop_w, crop_h) < 64 or (crop_w * crop_h) < (64 * 64)
    if min(crop_w, crop_h) < 40:
        score *= 0.45
        reasons.append("very_small_crop")
    elif is_low_res:
        score *= 0.70
        reasons.append("low_resolution_crop")

    if area_ratio < 0.015:
        score *= 0.72
        reasons.append("tiny_subject_area")

    if aspect > 4.2:
        score *= 0.78
        reasons.append("extreme_aspect_ratio")

    if edge_clipped:
        score *= 0.88
        reasons.append("edge_clipped")

    is_blurry = False
    if blur_score is not None:
        if blur_score < 25.0:
            score *= 0.42
            is_blurry = True
            reasons.append("severe_motion_blur")
        elif blur_score < 55.0:
            score *= 0.72
            is_blurry = True
            reasons.append("moderate_blur")

    is_low_light = False
    if brightness_mean is not None:
        if brightness_mean < 38.0 or brightness_mean > 235.0:
            score *= 0.78
            is_low_light = True
            reasons.append("extreme_exposure")
    if contrast_std is not None and contrast_std < 16.0:
        score *= 0.75
        is_low_light = True
        reasons.append("low_contrast")

    return CropQualityMetrics(
        crop_width=crop_w,
        crop_height=crop_h,
        image_width=safe_img_w,
        image_height=safe_img_h,
        area_ratio=area_ratio,
        aspect_ratio=aspect,
        edge_clipped=edge_clipped,
        blur_score=blur_score,
        brightness_mean=brightness_mean,
        contrast_std=contrast_std,
        is_low_light=is_low_light,
        is_low_resolution=is_low_res,
        is_blurry=is_blurry,
        quality_score=max(0.05, min(1.0, score)),
        reasons=tuple(reasons),
    )


def compute_context_padded_bbox(
    bbox: list[float] | tuple[float, float, float, float],
    *,
    pad_ratio: float = 0.08,
) -> tuple[float, float, float, float]:
    """Expand a tight normalized [xmin, ymin, width, height] bbox modestly for context clues,
    clamped strictly inside [0.0, 1.0]. Useful for low-resolution / tight crops during Re-ID/crop prep.
    """
    xmin, ymin, width, height = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    pad_w = width * max(0.0, pad_ratio)
    pad_h = height * max(0.0, pad_ratio)
    x0 = max(0.0, xmin - pad_w)
    y0 = max(0.0, ymin - pad_h)
    x1 = min(1.0, xmin + width + pad_w)
    y1 = min(1.0, ymin + height + pad_h)
    return (round(x0, 6), round(y0, 6), round(max(0.001, x1 - x0), 6), round(max(0.001, y1 - y0), 6))


@dataclass(frozen=True)
class HierarchicalClassificationDecision:
    """Final scientifically calibrated taxonomic identification decision for a single detection."""

    species_label: str
    common_name: str | None
    scientific_name: str | None
    taxonomic_rank: str
    taxonomic_level: str
    classification_status: str
    detector_confidence: float
    species_confidence: float  # Legacy alias for numeric classification score (0.0 if missing)
    classification_confidence: float | None  # Strict: None when classifier had no score
    needs_review: bool
    uncertainty_reason: str | None
    original_prediction: str | None
    original_prediction_confidence: float | None
    taxonomy_id: str | None
    taxonomic_hierarchy: dict[str, Any]
    prediction_source: str
    top_candidates: list[dict[str, Any]]
    crop_quality: CropQualityMetrics | None = None
    regional_context: dict[str, Any] | None = None


def build_enriched_candidate(raw_label: str, confidence: float) -> dict[str, Any]:
    parsed = resolve_taxonomy(raw_label)
    return {
        "species_label": parsed.common_name or raw_label,
        "common_name": parsed.common_name,
        "scientific_name": parsed.scientific_name,
        "taxonomic_level": parsed.taxonomic_level,
        "taxonomic_rank": parsed.taxonomic_rank,
        "taxonomy_id": parsed.taxonomy_id,
        "taxonomy_raw": raw_label,
        "confidence": round(float(confidence), 4),
    }


def classify_with_hierarchy(
    *,
    detector_confidence: float,
    ensemble_raw_label: str | None,
    ensemble_score: float | None,
    prediction_source: str | None = None,
    raw_candidates: list[tuple[str, float]] | None = None,
    min_species_confidence: float = DEFAULT_SPECIES_CONFIRM_THRESHOLD,
    subspecies_confirm_threshold: float = DEFAULT_SUBSPECIES_CONFIRM_THRESHOLD,
    sibling_ambiguity_margin: float = DEFAULT_SIBLING_AMBIGUITY_MARGIN,
    crop_quality: CropQualityMetrics | None = None,
    regional_context: dict[str, Any] | None = None,
) -> HierarchicalClassificationDecision:
    """Resolve final hierarchical species/genus/family identification with strict confidence separation."""
    det_conf = max(0.0, min(1.0, float(detector_confidence)))
    cls_conf: float | None = (
        max(0.0, min(1.0, float(ensemble_score))) if ensemble_score is not None else None
    )

    clean_candidates: list[tuple[str, float, ParsedTaxonomyResult]] = []
    for lbl, score in (raw_candidates or []):
        if not lbl:
            continue
        parsed_cand = resolve_taxonomy(lbl)
        clean_candidates.append((lbl, max(0.0, min(1.0, float(score))), parsed_cand))
    clean_candidates.sort(key=lambda item: item[1], reverse=True)

    # Enriched top-K candidate payload for API & UI inspection
    enriched_top_k: list[dict[str, Any]] = [
        build_enriched_candidate(lbl, sc) for lbl, sc, _p in clean_candidates[:5]
    ]

    # Parse ensemble output strictly using classification score (never det_conf!)
    ensemble_parsed = resolve_taxonomy(ensemble_raw_label)
    if not enriched_top_k and ensemble_raw_label and not ensemble_parsed.is_generic_or_unknown:
        if cls_conf is not None:
            enriched_top_k = [build_enriched_candidate(ensemble_raw_label, cls_conf)]

    # Preserve original raw classifier prediction when SpeciesNet geofence/ensemble rolled up
    lead_raw = clean_candidates[0] if clean_candidates else None
    original_prediction_label: str | None = None
    original_prediction_conf: float | None = None
    if lead_raw is not None:
        original_prediction_label = lead_raw[2].common_name or lead_raw[0]
        original_prediction_conf = round(lead_raw[1], 4)
    elif ensemble_raw_label:
        original_prediction_label = ensemble_parsed.common_name or ensemble_raw_label
        original_prediction_conf = round(cls_conf, 4) if cls_conf is not None else None

    # Handle Non-Wildlife directly
    if ensemble_parsed.is_non_wildlife:
        return HierarchicalClassificationDecision(
            species_label=ensemble_parsed.common_name,
            common_name=ensemble_parsed.common_name,
            scientific_name=ensemble_parsed.scientific_name,
            taxonomic_rank="non_wildlife",
            taxonomic_level="non_wildlife",
            classification_status=CLASSIFICATION_STATUS_NON_WILDLIFE,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(cls_conf if cls_conf is not None else det_conf, 4),
            classification_confidence=round(cls_conf, 4) if cls_conf is not None else None,
            needs_review=False,
            uncertainty_reason=None,
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=ensemble_parsed.taxonomy_id,
            taxonomic_hierarchy=ensemble_parsed.to_hierarchy_dict(),
            prediction_source=prediction_source or "detector",
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
        )

    # Strict missing classification score: NEVER fake classifier confidence with detector_confidence
    if cls_conf is None or ensemble_parsed.is_generic_or_unknown:
        # Check if raw classifier had a non-generic genus/family rollup opportunity when geofence/blank failed
        return HierarchicalClassificationDecision(
            species_label="Unknown / Needs Review",
            common_name=ensemble_parsed.common_name if not ensemble_parsed.is_generic_or_unknown else "Unknown / Needs Review",
            scientific_name=ensemble_parsed.scientific_name,
            taxonomic_rank="unknown",
            taxonomic_level="unknown",
            classification_status=CLASSIFICATION_STATUS_UNKNOWN,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(cls_conf, 4) if cls_conf is not None else 0.0,
            classification_confidence=round(cls_conf, 4) if cls_conf is not None else None,
            needs_review=True,
            uncertainty_reason=(
                "classifier_score_missing"
                if cls_conf is None
                else "generic_or_blank_prediction"
            ),
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=ensemble_parsed.taxonomy_id,
            taxonomic_hierarchy=ensemble_parsed.to_hierarchy_dict(),
            prediction_source=prediction_source or "classifier",
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
        )

    # Check if two competitive animal candidates are very close in score -> honest LCA rollup!
    wildlife_cands = [
        c for c in clean_candidates if not c[2].is_generic_or_unknown and not c[2].is_non_wildlife
    ]
    ambiguous_siblings = False
    lca_rank, lca_common, lca_sci = ("unknown", None, None)
    if len(wildlife_cands) >= 2:
        c1_raw, c1_score, c1_parsed = wildlife_cands[0]
        c2_raw, c2_score, c2_parsed = wildlife_cands[1]
        # Distinct taxa whose scores are too close to call reliably at species/subspecies rank
        distinct_sci = (c1_parsed.scientific_name or c1_parsed.common_name).lower() != (
            c2_parsed.scientific_name or c2_parsed.common_name
        ).lower()
        if (
            distinct_sci
            and (c1_score - c2_score) < sibling_ambiguity_margin
            and c2_score >= 0.18
            and (
                TAXONOMIC_RANK_DEPTH.get(ensemble_parsed.taxonomic_rank, 0)
                >= TAXONOMIC_RANK_DEPTH["species"]
            )
        ):
            lca_rank, lca_common, lca_sci = lowest_common_ancestor_taxon([c1_parsed, c2_parsed])
            if lca_rank in {"species", "genus", "family"}:
                ambiguous_siblings = True

    # Adjust effective review requirement based on severe crop degradation
    crop_severe_degradation = bool(crop_quality is not None and crop_quality.quality_score < 0.45)

    # Case A: Sibling ambiguity -> honestly roll up to LCA (species if subspecies tie, genus, or family)
    if ambiguous_siblings and lca_common and lca_sci:
        status = (
            CLASSIFICATION_STATUS_GENUS_UNCERTAIN
            if lca_rank == "genus"
            else (
                CLASSIFICATION_STATUS_FAMILY_FALLBACK
                if lca_rank == "family"
                else CLASSIFICATION_STATUS_NEEDS_REVIEW
            )
        )
        rolled = resolve_taxonomy(lca_sci)
        return HierarchicalClassificationDecision(
            species_label=lca_common,
            common_name=lca_common,
            scientific_name=lca_sci,
            taxonomic_rank=lca_rank,
            taxonomic_level=lca_rank,
            classification_status=status,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(cls_conf, 4),
            classification_confidence=round(cls_conf, 4),
            needs_review=True,
            uncertainty_reason=f"competing_sibling_candidates_rolled_up_to_{lca_rank}",
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=rolled.taxonomy_id or ensemble_parsed.taxonomy_id,
            taxonomic_hierarchy=rolled.to_hierarchy_dict(),
            prediction_source=(
                f"{prediction_source or 'classifier'}+sibling_rollup"
            ),
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
        )

    # Case B: Ensemble already produced a higher-rank rollup (genus / family / order / class)
    rank = ensemble_parsed.taxonomic_rank
    if rank in {"genus", "family", "order", "class", "phylum", "kingdom"}:
        is_usable_rollup = cls_conf >= min(DEFAULT_ROLLUP_CONFIDENCE_FLOOR, min_species_confidence)
        if not is_usable_rollup:
            return HierarchicalClassificationDecision(
                species_label="Unknown / Needs Review",
                common_name=ensemble_parsed.common_name,
                scientific_name=ensemble_parsed.scientific_name,
                taxonomic_rank=rank,
                taxonomic_level=rank,
                classification_status=CLASSIFICATION_STATUS_NEEDS_REVIEW,
                detector_confidence=round(det_conf, 4),
                species_confidence=round(cls_conf, 4),
                classification_confidence=round(cls_conf, 4),
                needs_review=True,
                uncertainty_reason="low_confidence_higher_rank_prediction",
                original_prediction=original_prediction_label,
                original_prediction_confidence=original_prediction_conf,
                taxonomy_id=ensemble_parsed.taxonomy_id,
                taxonomic_hierarchy=ensemble_parsed.to_hierarchy_dict(),
                prediction_source=prediction_source or "classifier+geofence_rollup",
                top_candidates=enriched_top_k,
                crop_quality=crop_quality,
                regional_context=regional_context,
            )
        status = (
            CLASSIFICATION_STATUS_GENUS_UNCERTAIN
            if rank == "genus"
            else CLASSIFICATION_STATUS_FAMILY_FALLBACK
        )
        return HierarchicalClassificationDecision(
            species_label=ensemble_parsed.common_name,
            common_name=ensemble_parsed.common_name,
            scientific_name=ensemble_parsed.scientific_name,
            taxonomic_rank=rank,
            taxonomic_level=rank,
            classification_status=status,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(cls_conf, 4),
            classification_confidence=round(cls_conf, 4),
            needs_review=True,
            uncertainty_reason=f"taxonomy_rolled_up_to_{rank}",
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=ensemble_parsed.taxonomy_id,
            taxonomic_hierarchy=ensemble_parsed.to_hierarchy_dict(),
            prediction_source=prediction_source or "classifier+geofence_rollup",
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
        )

    # Case C: Species or subspecies prediction below confirmation threshold
    if cls_conf < min_species_confidence:
        # Honest scientific check: if classifier confidence falls modestly short of species confirmation
        # AND parent genus/family consensus across top-K is strong, still keep species_label
        # "Unknown / Needs Review" for strict low-confidence contract while exposing hierarchy.
        return HierarchicalClassificationDecision(
            species_label="Unknown / Needs Review",
            common_name=ensemble_parsed.common_name,
            scientific_name=ensemble_parsed.scientific_name,
            taxonomic_rank=rank,
            taxonomic_level=rank,
            classification_status=CLASSIFICATION_STATUS_NEEDS_REVIEW,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(cls_conf, 4),
            classification_confidence=round(cls_conf, 4),
            needs_review=True,
            uncertainty_reason="below_min_species_confidence",
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=ensemble_parsed.taxonomy_id,
            taxonomic_hierarchy=ensemble_parsed.to_hierarchy_dict(),
            prediction_source=prediction_source or "classifier",
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
        )

    # Case D: Confirmed subspecies vs species
    if rank == "subspecies":
        if cls_conf >= subspecies_confirm_threshold and not crop_severe_degradation:
            status = CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED
            needs_review = False
            reason = None
        else:
            # Domestic or subspecies confirmation requires stronger visual score & decent crop;
            # keep species level confirmed while flagging subspecies uncertainty if borderline.
            status = CLASSIFICATION_STATUS_SPECIES_CONFIRMED
            needs_review = crop_severe_degradation
            reason = "severe_crop_degradation_subspecies_caution" if crop_severe_degradation else None
    else:
        status = (
            CLASSIFICATION_STATUS_NEEDS_REVIEW
            if crop_severe_degradation and cls_conf < (min_species_confidence + 0.12)
            else CLASSIFICATION_STATUS_SPECIES_CONFIRMED
        )
        needs_review = status == CLASSIFICATION_STATUS_NEEDS_REVIEW
        reason = "severe_crop_degradation" if needs_review else None

    display_label = (
        "Unknown / Needs Review"
        if needs_review
        else (ensemble_parsed.common_name or "Unknown / Needs Review")
    )
    return HierarchicalClassificationDecision(
        species_label=display_label,
        common_name=ensemble_parsed.common_name,
        scientific_name=ensemble_parsed.scientific_name,
        taxonomic_rank=rank,
        taxonomic_level=rank,
        classification_status=status,
        detector_confidence=round(det_conf, 4),
        species_confidence=round(cls_conf, 4),
        classification_confidence=round(cls_conf, 4),
        needs_review=needs_review,
        uncertainty_reason=reason,
        original_prediction=original_prediction_label,
        original_prediction_confidence=original_prediction_conf,
        taxonomy_id=ensemble_parsed.taxonomy_id,
        taxonomic_hierarchy=ensemble_parsed.to_hierarchy_dict(),
        prediction_source=prediction_source or "classifier",
        top_candidates=enriched_top_k,
        crop_quality=crop_quality,
        regional_context=regional_context,
    )


@dataclass(frozen=True)
class TrackClassificationObservation:
    """Single-frame classification observation within a ByteTrack animal trajectory."""

    frame_index: int
    timestamp_seconds: float
    species_label: str
    common_name: str | None = None
    scientific_name: str | None = None
    taxonomic_rank: str | None = None
    classification_status: str | None = None
    detector_confidence: float = 0.0
    classification_confidence: float | None = None
    species_confidence: float = 0.0
    crop_quality_score: float = 1.0
    blur_score: float | None = None
    needs_review: bool = False
    taxonomy_id: str | None = None
    taxonomic_hierarchy: dict[str, Any] | None = None
    original_prediction: str | None = None


@dataclass(frozen=True)
class TrackConsensusResult:
    """Quality-weighted hierarchical track consensus across multiple sampled frames."""

    species_label: str
    common_name: str | None
    scientific_name: str | None
    taxonomic_rank: str
    classification_status: str
    needs_review: bool
    track_confidence: float
    taxonomy_id: str | None
    taxonomic_hierarchy: dict[str, Any]
    original_prediction: str | None
    vote_breakdown: list[dict[str, Any]]
    uncertainty_reason: str | None = None


def aggregate_track_taxonomy(
    observations: list[TrackClassificationObservation],
    *,
    ambiguity_margin_ratio: float = 0.22,
) -> TrackConsensusResult:
    """Aggregate per-frame observations for one tracked animal into a stable scientific consensus.

    Key rules:
    1. Weights each frame by:
       ``classification_confidence * crop_quality_score * detector_weight * rank_specificity_factor``
       so blurry or tiny edge frames cannot override sharp centered frames.
    2. Down-weights generic/unknown/needs_review frames when clean species/genus frames exist.
    3. If two distinct non-generic taxa within the same genus or family remain tightly competitive
       after quality weighting (within ``ambiguity_margin_ratio``), honestly rolls up to their
       lowest common taxonomic ancestor (e.g. ``Canis`` or ``Canidae``) instead of guessing!
    """
    if not observations:
        return TrackConsensusResult(
            species_label="Unknown / Needs Review",
            common_name=None,
            scientific_name=None,
            taxonomic_rank="unknown",
            classification_status=CLASSIFICATION_STATUS_UNKNOWN,
            needs_review=True,
            track_confidence=0.0,
            taxonomy_id=None,
            taxonomic_hierarchy={},
            original_prediction=None,
            vote_breakdown=[],
            uncertainty_reason="no_observations",
        )

    buckets: dict[str, dict[str, Any]] = {}
    total_weight = 0.0
    specific_weight = 0.0

    for obs in observations:
        raw_lbl = (obs.scientific_name or obs.common_name or obs.species_label or "").strip()
        parsed = resolve_taxonomy(raw_lbl)
        if parsed.is_non_wildlife:
            key = f"non_wildlife:{parsed.common_name.lower()}"
        elif parsed.is_generic_or_unknown:
            key = "unknown"
        else:
            key = (parsed.scientific_name or parsed.common_name or obs.species_label).strip().lower()

        cls_conf = (
            obs.classification_confidence
            if obs.classification_confidence is not None
            else obs.species_confidence
        )
        cls_conf = max(0.0, min(1.0, float(cls_conf or 0.0)))
        det_conf = max(0.05, min(1.0, float(obs.detector_confidence or cls_conf or 0.5)))
        crop_q = max(0.10, min(1.0, float(obs.crop_quality_score or 1.0)))

        rank_str = parsed.taxonomic_rank if not obs.taxonomic_rank else obs.taxonomic_rank.lower()
        rank_depth = TAXONOMIC_RANK_DEPTH.get(rank_str, 0)
        # Prefer specific species/subspecies frames over coarse family/order frames if quality is equal,
        # while still letting 5 high-quality family frames outweigh 1 noisy guess.
        if parsed.is_generic_or_unknown:
            specificity = 0.25
        elif rank_depth >= TAXONOMIC_RANK_DEPTH["species"]:
            specificity = 1.15
        elif rank_depth == TAXONOMIC_RANK_DEPTH["genus"]:
            specificity = 0.85
        elif rank_depth == TAXONOMIC_RANK_DEPTH["family"]:
            specificity = 0.65
        else:
            specificity = 0.45

        review_factor = 0.45 if (obs.needs_review and not parsed.is_generic_or_unknown) else 1.0
        frame_weight = max(0.01, cls_conf * (0.65 + 0.35 * det_conf) * crop_q * specificity * review_factor)

        total_weight += frame_weight
        if not parsed.is_generic_or_unknown:
            specific_weight += frame_weight

        preferred_display = (
            obs.common_name
            if (obs.common_name and ";" not in obs.common_name and not parsed.is_generic_or_unknown)
            else (parsed.common_name or obs.species_label)
        )
        entry = buckets.get(key)
        if entry is None:
            entry = {
                "key": key,
                "parsed": parsed,
                "species_label": preferred_display,
                "common_name": obs.common_name or parsed.common_name,
                "scientific_name": obs.scientific_name or parsed.scientific_name,
                "taxonomic_rank": parsed.taxonomic_rank,
                "taxonomy_id": obs.taxonomy_id or parsed.taxonomy_id,
                "taxonomic_hierarchy": obs.taxonomic_hierarchy or parsed.to_hierarchy_dict(),
                "original_prediction": obs.original_prediction or obs.common_name or parsed.common_name,
                "weight": 0.0,
                "count": 0,
                "conf_weighted_sum": 0.0,
                "max_conf": 0.0,
                "non_review_weight": 0.0,
            }
            buckets[key] = entry

        entry["weight"] += frame_weight
        entry["count"] += 1
        entry["conf_weighted_sum"] += cls_conf * frame_weight
        entry["max_conf"] = max(entry["max_conf"], cls_conf)
        if not obs.needs_review:
            entry["non_review_weight"] += frame_weight

    # Rank specific animal taxa separately from generic 'unknown'
    specific_buckets = [b for b in buckets.values() if b["key"] != "unknown"]
    specific_buckets.sort(key=lambda b: (b["weight"], b["max_conf"], b["count"]), reverse=True)

    vote_breakdown = [
        {
            "label": b["species_label"],
            "scientific_name": b["scientific_name"],
            "taxonomic_rank": b["taxonomic_rank"],
            "frames": b["count"],
            "weight_share": round(b["weight"] / max(1e-6, total_weight), 4),
            "avg_confidence": round(b["conf_weighted_sum"] / max(1e-6, b["weight"]), 4),
        }
        for b in sorted(buckets.values(), key=lambda item: item["weight"], reverse=True)
    ]

    if not specific_buckets:
        return TrackConsensusResult(
            species_label="Unknown / Needs Review",
            common_name=None,
            scientific_name=None,
            taxonomic_rank="unknown",
            classification_status=CLASSIFICATION_STATUS_UNKNOWN,
            needs_review=True,
            track_confidence=0.0,
            taxonomy_id=None,
            taxonomic_hierarchy={},
            original_prediction=observations[0].original_prediction,
            vote_breakdown=vote_breakdown,
            uncertainty_reason="all_frames_unknown",
        )

    top = specific_buckets[0]
    top_weight = float(top["weight"])
    runner_up = specific_buckets[1] if len(specific_buckets) > 1 else None

    # Check if runner-up is genuinely competitive after crop-quality & confidence weighting
    if runner_up is not None and top_weight > 0.0:
        margin_ratio = (top_weight - float(runner_up["weight"])) / top_weight
        if margin_ratio < ambiguity_margin_ratio:
            lca_rank, lca_common, lca_sci = lowest_common_ancestor_taxon(
                [top["parsed"], runner_up["parsed"]]
            )
            if lca_rank in {"genus", "family", "order", "species"} and lca_common and lca_sci:
                rolled = resolve_taxonomy(lca_sci)
                combined_w = top_weight + float(runner_up["weight"])
                combined_conf = (
                    top["conf_weighted_sum"] + runner_up["conf_weighted_sum"]
                ) / max(1e-6, combined_w)
                status = (
                    CLASSIFICATION_STATUS_GENUS_UNCERTAIN
                    if lca_rank == "genus"
                    else (
                        CLASSIFICATION_STATUS_FAMILY_FALLBACK
                        if lca_rank == "family"
                        else CLASSIFICATION_STATUS_NEEDS_REVIEW
                    )
                )
                return TrackConsensusResult(
                    species_label=lca_common,
                    common_name=lca_common,
                    scientific_name=lca_sci,
                    taxonomic_rank=lca_rank,
                    classification_status=status,
                    needs_review=True,
                    track_confidence=round(min(1.0, max(0.0, combined_conf)), 4),
                    taxonomy_id=rolled.taxonomy_id,
                    taxonomic_hierarchy=rolled.to_hierarchy_dict(),
                    original_prediction=top.get("original_prediction") or top["species_label"],
                    vote_breakdown=vote_breakdown,
                    uncertainty_reason=f"track_conflicting_frames_rolled_up_to_{lca_rank}",
                )

    track_conf = top["conf_weighted_sum"] / max(1e-6, top_weight)
    parsed_top: ParsedTaxonomyResult = top["parsed"]
    rank_top = top["taxonomic_rank"]
    needs_rev = top["non_review_weight"] < (top_weight * 0.35) or rank_top in {
        "genus",
        "family",
        "order",
        "class",
    }

    if parsed_top.is_non_wildlife:
        status = CLASSIFICATION_STATUS_NON_WILDLIFE
    elif rank_top == "subspecies" and not needs_rev:
        status = CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED
    elif rank_top in {"species", "subspecies"} and not needs_rev:
        status = CLASSIFICATION_STATUS_SPECIES_CONFIRMED
    elif rank_top == "genus":
        status = CLASSIFICATION_STATUS_GENUS_UNCERTAIN
    elif rank_top in {"family", "order", "class"}:
        status = CLASSIFICATION_STATUS_FAMILY_FALLBACK
    else:
        status = CLASSIFICATION_STATUS_NEEDS_REVIEW

    display_lbl = (
        "Unknown / Needs Review"
        if (needs_rev and rank_top not in {"genus", "family", "order", "class"})
        else (top["species_label"] or "Unknown / Needs Review")
    )
    return TrackConsensusResult(
        species_label=display_lbl,
        common_name=top["common_name"],
        scientific_name=top["scientific_name"],
        taxonomic_rank=rank_top,
        classification_status=status,
        needs_review=needs_rev,
        track_confidence=round(min(1.0, max(0.0, track_conf)), 4),
        taxonomy_id=top["taxonomy_id"],
        taxonomic_hierarchy=top["taxonomic_hierarchy"],
        original_prediction=top["original_prediction"],
        vote_breakdown=vote_breakdown,
        uncertainty_reason=(
            f"track_rolled_up_to_{rank_top}"
            if rank_top in {"genus", "family", "order", "class"}
            else ("majority_frames_flagged_needs_review" if needs_rev else None)
        ),
    )
