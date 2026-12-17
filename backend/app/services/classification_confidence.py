"""Strict Confidence Calibration, Crop Quality & Hierarchical Classification Engine.

Enforces clean separation of:
- ``detector_confidence``: MegaDetector localization confidence that an object is an animal/human/vehicle.
- ``raw_confidence``: Unmodified classifier probability for the winning taxon (``None`` if missing).
- ``calibrated_confidence`` (``classification_confidence``): Uncertainty-calibrated confidence incorporating
  top-2 probability margin, Shannon entropy across competing candidates, and crop visual quality
  (resolution, Laplacian blur/sharpness, low-light contrast, edge clipping). Never inflates single-frame raw score.
- ``confidence_tier``: ``high`` | ``medium`` | ``low`` | ``insufficient`` | ``non_wildlife`` | ``unknown``.
- ``classification_status``: Explicit scientific certainty state:
  - ``subspecies_confirmed``
  - ``species_confirmed``
  - ``genus_uncertain``
  - ``family_fallback``
  - ``needs_review``
  - ``non_wildlife``
  - ``unknown``

Scientific honesty guarantees:
- Never invents species from bounding-box geometry, color, or location alone.
- Recovers exact species when SpeciesNet geofence rolled up to genus/family despite clear candidate separation.
- Never forces a Domestic Dog / Gray Wolf tie to default to Gray Wolf; rolls up to ``Canis species — Uncertain``.
- Returns ``Unknown Animal`` when visual evidence is genuinely insufficient (tiny/severely blurred/blank).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from app.services.taxonomy_service import (
    ParsedTaxonomyResult,
    TAXONOMIC_RANK_DEPTH,
    format_uncertain_taxon_label,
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

CONFIDENCE_TIER_HIGH = "high"
CONFIDENCE_TIER_MEDIUM = "medium"
CONFIDENCE_TIER_LOW = "low"
CONFIDENCE_TIER_INSUFFICIENT = "insufficient"

DEFAULT_SPECIES_CONFIRM_THRESHOLD = 0.55
DEFAULT_HIGH_CONFIDENCE_THRESHOLD = 0.72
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
    blur_score: float | None = None  # Laplacian variance or edge energy when pixel array is available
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
        score *= 0.74
        reasons.append("low_resolution_crop")

    if area_ratio < 0.015:
        # Sharp secondary-scale animals in wide HD frames should trigger multi-view context
        # without collapsing visual quality below 0.55 on geometry alone.
        score *= 0.72 if min(crop_w, crop_h) < 40 else 0.86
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
    if contrast_std is not None:
        if contrast_std < 5.0:
            score *= 0.35
            is_low_light = True
            reasons.append("uniform_or_blank_crop")
        elif contrast_std < 16.0:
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
    clamped strictly inside [0.0, 1.0].
    """
    xmin, ymin, width, height = (float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3]))
    pad_w = width * max(0.0, pad_ratio)
    pad_h = height * max(0.0, pad_ratio)
    x0 = max(0.0, xmin - pad_w)
    y0 = max(0.0, ymin - pad_h)
    x1 = min(1.0, xmin + width + pad_w)
    y1 = min(1.0, ymin + height + pad_h)
    return (round(x0, 6), round(y0, 6), round(max(0.001, x1 - x0), 6), round(max(0.001, y1 - y0), 6))


def compute_calibrated_confidence(
    raw_confidence: float | None,
    candidate_scores: list[float] | tuple[float, ...] = (),
    crop_quality: CropQualityMetrics | None = None,
    *,
    supporting_frames: int = 1,
) -> float | None:
    """Calibrate classifier probability using top-2 margin, candidate entropy, and crop quality.

    Guarantees:
    - Returns ``None`` when ``raw_confidence is None``.
    - Never inflates single-frame probability above ``raw_confidence``.
    """
    if raw_confidence is None:
        return None

    p_raw = max(0.0, min(1.0, float(raw_confidence)))
    sorted_scores = sorted(
        (max(0.0, min(1.0, float(s))) for s in candidate_scores if float(s) >= 0.005),
        reverse=True,
    )

    margin_mult = 1.0
    entropy_mult = 1.0
    if len(sorted_scores) >= 2:
        margin = max(0.0, p_raw - sorted_scores[1])
        if margin < 0.14:
            margin_mult = 0.80 + 0.20 * (margin / 0.14)

        # Only apply entropy attenuation when a runner-up meaningfully competes;
        # small tail noise across 4+ minor classes must not penalize a clear winner.
        if margin < 0.28:
            total_s = sum(sorted_scores)
            if total_s > 1e-6:
                probs = [s / total_s for s in sorted_scores]
                entropy = -sum(pr * math.log(pr) for pr in probs if pr > 1e-12)
                max_ent = math.log(len(probs))
                h_norm = (entropy / max_ent) if max_ent > 1e-9 else 0.0
                if h_norm > 0.70:
                    entropy_mult = 1.0 - 0.10 * ((h_norm - 0.70) / 0.30)

    quality_mult = 1.0
    if crop_quality is not None and crop_quality.quality_score < 0.55:
        quality_mult = 0.55 + 0.45 * (crop_quality.quality_score / 0.55)

    cal = min(p_raw, p_raw * margin_mult * entropy_mult * quality_mult)
    # Multi-frame corroboration can stabilize slightly against one noisy metric without inflating raw ceiling
    if supporting_frames > 1 and margin_mult > 0.90 and quality_mult > 0.85:
        cal = min(p_raw, cal)

    return round(max(0.0, min(1.0, cal)), 4)


def _is_domestic_vs_wild_same_genus(
    c1: ParsedTaxonomyResult,
    c2: ParsedTaxonomyResult,
) -> bool:
    """Detect Domestic Dog (Canis lupus familiaris) vs Gray Wolf (Canis lupus) or domestic/wild sibling pair."""
    if not c1.genus_name or not c2.genus_name:
        return False
    if c1.genus_name.lower() != c2.genus_name.lower():
        return False
    return bool(c1.is_domestic != c2.is_domestic)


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
    species_confidence: float  # Legacy alias for numeric calibrated classification score (0.0 if missing)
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
    raw_confidence: float | None = None
    calibrated_confidence: float | None = None
    confidence_tier: str = CONFIDENCE_TIER_INSUFFICIENT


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


def _is_insufficient_evidence(
    *,
    crop_quality: CropQualityMetrics | None,
    raw_conf: float | None,
    calibrated_conf: float | None,
    is_generic_or_unknown: bool,
    has_specific_wildlife_candidate: bool,
) -> bool:
    if crop_quality is not None and crop_quality.quality_score < 0.35:
        degraded_flag = (
            crop_quality.is_blurry
            or "very_small_crop" in crop_quality.reasons
            or "uniform_or_blank_crop" in crop_quality.reasons
        )
        if degraded_flag and (
            calibrated_conf is None
            or calibrated_conf < 0.45
            or is_generic_or_unknown
        ):
            return True
    if is_generic_or_unknown and not has_specific_wildlife_candidate and (raw_conf is None or raw_conf < 0.35):
        return crop_quality is not None and crop_quality.quality_score < 0.55
    return False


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
    high_confidence_threshold: float = DEFAULT_HIGH_CONFIDENCE_THRESHOLD,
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

    wildlife_cands = [
        c for c in clean_candidates if not c[2].is_generic_or_unknown and not c[2].is_non_wildlife
    ]
    specific_species_cands = [
        c
        for c in wildlife_cands
        if TAXONOMIC_RANK_DEPTH.get(c[2].taxonomic_rank, 0) >= TAXONOMIC_RANK_DEPTH["species"]
    ]

    # Enriched top-K candidate payload for API & UI inspection
    enriched_top_k: list[dict[str, Any]] = [
        build_enriched_candidate(lbl, sc) for lbl, sc, _p in clean_candidates[:5]
    ]

    ensemble_parsed = resolve_taxonomy(ensemble_raw_label)
    if not enriched_top_k and ensemble_raw_label and not ensemble_parsed.is_generic_or_unknown:
        if cls_conf is not None:
            enriched_top_k = [build_enriched_candidate(ensemble_raw_label, cls_conf)]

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
            raw_confidence=round(cls_conf, 4) if cls_conf is not None else None,
            calibrated_confidence=round(cls_conf, 4) if cls_conf is not None else None,
            confidence_tier="non_wildlife",
        )

    eff_parsed = ensemble_parsed
    eff_score = cls_conf
    eff_source = prediction_source or "classifier"

    # Recover exact species globally when:
    # 1. SpeciesNet ensemble/geofence rolled up to genus/family/order/class/generic despite
    #    raw_candidates showing clear separation within the rolled-up clade, OR
    # 2. Multi-view candidate pooling produced a stronger separated winner across augmented views.
    ens_cand_score = 0.0
    if not ensemble_parsed.is_generic_or_unknown:
        ens_key = (ensemble_parsed.scientific_name or ensemble_parsed.common_name or "").strip().lower()
        for _l, sc, p in wildlife_cands:
            if (p.scientific_name or p.common_name or "").strip().lower() == ens_key:
                ens_cand_score = sc
                break

    if (
        cls_conf is not None
        and specific_species_cands
        and (
            ensemble_parsed.taxonomic_rank in {"genus", "family", "order", "class"}
            or ensemble_parsed.is_generic_or_unknown
            or (prediction_source and "multiview" in prediction_source)
        )
    ):
        if ensemble_parsed.taxonomic_rank == "genus" and ensemble_parsed.genus_name:
            clade_cands = [
                c
                for c in specific_species_cands
                if (c[2].genus_name or "").lower() == ensemble_parsed.genus_name.lower()
            ]
        elif ensemble_parsed.taxonomic_rank == "family" and ensemble_parsed.family_name:
            clade_cands = [
                c
                for c in specific_species_cands
                if (c[2].family_name or "").lower() == ensemble_parsed.family_name.lower()
            ]
        else:
            clade_cands = specific_species_cands

        if clade_cands:
            c1_raw, c1_sc, c1_p = clade_cands[0]
            c2_sc = clade_cands[1][1] if len(clade_cands) >= 2 else 0.0
            c1_cal = compute_calibrated_confidence(
                c1_sc,
                [sc for _l, sc, _p in clade_cands],
                crop_quality,
            )
            margin_ok = (c1_sc - c2_sc) >= sibling_ambiguity_margin or c2_sc < 0.18
            recovery_floor = min(0.30, min_species_confidence) if min_species_confidence <= 0.75 else min_species_confidence
            is_rollup_or_generic = (
                ensemble_parsed.taxonomic_rank in {"genus", "family", "order", "class"}
                or ensemble_parsed.is_generic_or_unknown
            )
            multiview_better = (
                (ens_cand_score < 0.50 and c1_sc > ens_cand_score + 0.03)
                or c1_sc >= ens_cand_score + 0.08
            )
            multiview_override = (
                bool(prediction_source and "multiview" in prediction_source)
                and c1_sc >= 0.36
                and multiview_better
            )
            if (
                margin_ok
                and c1_cal is not None
                and c1_cal >= recovery_floor
                and (is_rollup_or_generic or multiview_override)
            ):
                eff_parsed = c1_p
                eff_score = c1_sc
                if is_rollup_or_generic and "raw_disambiguated" not in eff_source:
                    eff_source = f"{eff_source}+raw_disambiguated"
                elif multiview_override and "multiview_promoted" not in eff_source:
                    eff_source = f"{eff_source}+multiview_promoted"

    cal_conf = compute_calibrated_confidence(
        eff_score,
        [sc for _l, sc, _p in wildlife_cands] if wildlife_cands else ([eff_score] if eff_score is not None else []),
        crop_quality,
    )

    # Check insufficient visual evidence OR missing classifier score
    if eff_score is None or eff_parsed.is_generic_or_unknown:
        insufficient = _is_insufficient_evidence(
            crop_quality=crop_quality,
            raw_conf=eff_score,
            calibrated_conf=cal_conf,
            is_generic_or_unknown=eff_parsed.is_generic_or_unknown,
            has_specific_wildlife_candidate=bool(specific_species_cands and specific_species_cands[0][1] >= 0.40),
        )
        # If raw_candidates still share a usable parent genus/family (e.g. Canis species — Uncertain), emit it
        if (
            eff_score is not None
            and not insufficient
            and len(specific_species_cands) >= 1
            and min_species_confidence <= 0.75
        ):
            lca_r, lca_c, lca_s = lowest_common_ancestor_taxon([c[2] for c in specific_species_cands[:2]])
            if lca_r in {"genus", "family"} and lca_s and eff_score >= min(DEFAULT_ROLLUP_CONFIDENCE_FLOOR, min_species_confidence):
                rolled = resolve_taxonomy(lca_s)
                disp = format_uncertain_taxon_label(lca_s, lca_r)
                status = (
                    CLASSIFICATION_STATUS_GENUS_UNCERTAIN
                    if lca_r == "genus"
                    else CLASSIFICATION_STATUS_FAMILY_FALLBACK
                )
                return HierarchicalClassificationDecision(
                    species_label=disp,
                    common_name=disp,
                    scientific_name=lca_s,
                    taxonomic_rank=lca_r,
                    taxonomic_level=lca_r,
                    classification_status=status,
                    detector_confidence=round(det_conf, 4),
                    species_confidence=round(cal_conf if cal_conf is not None else eff_score, 4),
                    classification_confidence=round(cal_conf if cal_conf is not None else eff_score, 4),
                    needs_review=True,
                    uncertainty_reason=f"generic_ensemble_rolled_up_to_{lca_r}",
                    original_prediction=original_prediction_label,
                    original_prediction_confidence=original_prediction_conf,
                    taxonomy_id=rolled.taxonomy_id,
                    taxonomic_hierarchy=rolled.to_hierarchy_dict(),
                    prediction_source=f"{eff_source}+taxon_rollup",
                    top_candidates=enriched_top_k,
                    crop_quality=crop_quality,
                    regional_context=regional_context,
                    raw_confidence=round(eff_score, 4),
                    calibrated_confidence=cal_conf,
                    confidence_tier=CONFIDENCE_TIER_LOW,
                )

        label_out = "Unknown Animal" if insufficient else "Unknown / Needs Review"
        reason_out = (
            "insufficient_visual_evidence"
            if insufficient
            else ("classifier_score_missing" if eff_score is None else "generic_or_blank_prediction")
        )
        return HierarchicalClassificationDecision(
            species_label=label_out,
            common_name=(
                eff_parsed.common_name
                if (not eff_parsed.is_generic_or_unknown and not insufficient)
                else label_out
            ),
            scientific_name=eff_parsed.scientific_name if not insufficient else None,
            taxonomic_rank="unknown",
            taxonomic_level="unknown",
            classification_status=CLASSIFICATION_STATUS_UNKNOWN,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(cal_conf, 4) if cal_conf is not None else 0.0,
            classification_confidence=round(cal_conf, 4) if cal_conf is not None else None,
            needs_review=True,
            uncertainty_reason=reason_out,
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=eff_parsed.taxonomy_id if not insufficient else None,
            taxonomic_hierarchy=eff_parsed.to_hierarchy_dict() if not insufficient else {},
            prediction_source=eff_source,
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
            raw_confidence=round(eff_score, 4) if eff_score is not None else None,
            calibrated_confidence=cal_conf,
            confidence_tier=CONFIDENCE_TIER_INSUFFICIENT if insufficient else "unknown",
        )

    assert eff_score is not None
    effective_cal = cal_conf if cal_conf is not None else eff_score
    crop_severe_degradation = bool(
        crop_quality is not None
        and crop_quality.quality_score < 0.45
        and (
            crop_quality.is_blurry
            or "very_small_crop" in crop_quality.reasons
            or "uniform_or_blank_crop" in crop_quality.reasons
            or crop_quality.quality_score < 0.35
        )
    )

    # Insufficient visual evidence gate even if a severely degraded crop emitted a weak guess
    if _is_insufficient_evidence(
        crop_quality=crop_quality,
        raw_conf=eff_score,
        calibrated_conf=effective_cal,
        is_generic_or_unknown=False,
        has_specific_wildlife_candidate=False,
    ):
        return HierarchicalClassificationDecision(
            species_label="Unknown Animal",
            common_name="Unknown Animal",
            scientific_name=None,
            taxonomic_rank="unknown",
            taxonomic_level="unknown",
            classification_status=CLASSIFICATION_STATUS_UNKNOWN,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(effective_cal, 4),
            classification_confidence=round(effective_cal, 4),
            needs_review=True,
            uncertainty_reason="insufficient_visual_evidence",
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=None,
            taxonomic_hierarchy={},
            prediction_source=eff_source,
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
            raw_confidence=round(eff_score, 4),
            calibrated_confidence=round(effective_cal, 4),
            confidence_tier=CONFIDENCE_TIER_INSUFFICIENT,
        )

    # Check if two competitive animal candidates are very close in score -> honest LCA rollup!
    ambiguous_siblings = False
    domestic_vs_wild_tie = False
    lca_rank, lca_common, lca_sci = ("unknown", None, None)
    if len(wildlife_cands) >= 2:
        _c1_raw, c1_score, c1_parsed = wildlife_cands[0]
        _c2_raw, c2_score, c2_parsed = wildlife_cands[1]
        distinct_sci = (c1_parsed.scientific_name or c1_parsed.common_name).lower() != (
            c2_parsed.scientific_name or c2_parsed.common_name
        ).lower()
        if (
            distinct_sci
            and (c1_score - c2_score) < sibling_ambiguity_margin
            and c2_score >= 0.18
            and (
                TAXONOMIC_RANK_DEPTH.get(eff_parsed.taxonomic_rank, 0)
                >= TAXONOMIC_RANK_DEPTH["species"]
            )
        ):
            if _is_domestic_vs_wild_same_genus(c1_parsed, c2_parsed):
                # Never default Domestic Dog vs Gray Wolf tie to "Gray Wolf"!
                domestic_vs_wild_tie = True
                ambiguous_siblings = True
                lca_rank = "genus"
                lca_sci = c1_parsed.genus_name
                lca_common = format_uncertain_taxon_label(lca_sci or "", "genus")
            else:
                lca_rank, lca_common, lca_sci = lowest_common_ancestor_taxon([c1_parsed, c2_parsed])
                if lca_rank in {"species", "genus", "family"}:
                    ambiguous_siblings = True
                elif lca_rank == "order" and (c1_score - c2_score) < 0.08 and min_species_confidence <= 0.75:
                    ambiguous_siblings = True

    # Case A: Sibling ambiguity -> honestly roll up to genus/family uncertain
    if ambiguous_siblings and lca_common and lca_sci:
        if domestic_vs_wild_tie:
            status = CLASSIFICATION_STATUS_NEEDS_REVIEW
            reason = "competing_domestic_vs_wild_canis_rolled_up_to_genus"
        else:
            status = (
                CLASSIFICATION_STATUS_GENUS_UNCERTAIN
                if lca_rank == "genus"
                else (
                    CLASSIFICATION_STATUS_FAMILY_FALLBACK
                    if lca_rank == "family"
                    else CLASSIFICATION_STATUS_NEEDS_REVIEW
                )
            )
            reason = f"competing_sibling_candidates_rolled_up_to_{lca_rank}"
        rolled = resolve_taxonomy(lca_sci)
        disp_lca = format_uncertain_taxon_label(lca_sci, lca_rank) if lca_rank in {"genus", "family"} else lca_common
        return HierarchicalClassificationDecision(
            species_label=disp_lca,
            common_name=disp_lca,
            scientific_name=lca_sci,
            taxonomic_rank=lca_rank,
            taxonomic_level=lca_rank,
            classification_status=status,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(effective_cal, 4),
            classification_confidence=round(effective_cal, 4),
            needs_review=True,
            uncertainty_reason=reason,
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=rolled.taxonomy_id or eff_parsed.taxonomy_id,
            taxonomic_hierarchy=rolled.to_hierarchy_dict(),
            prediction_source=f"{eff_source}+sibling_rollup",
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
            raw_confidence=round(eff_score, 4),
            calibrated_confidence=round(effective_cal, 4),
            confidence_tier=CONFIDENCE_TIER_LOW,
        )

    # Case B: Higher-rank rollup (genus / family / order / class)
    rank = eff_parsed.taxonomic_rank
    if rank in {"genus", "family", "order", "class", "phylum", "kingdom"}:
        rollup_floor = (
            min(0.32, min_species_confidence)
            if (min_species_confidence <= 0.75 and not crop_severe_degradation)
            else min(DEFAULT_ROLLUP_CONFIDENCE_FLOOR, min_species_confidence)
        )
        is_usable_rollup = eff_score >= rollup_floor
        if not is_usable_rollup:
            return HierarchicalClassificationDecision(
                species_label="Unknown Animal" if crop_severe_degradation else "Unknown / Needs Review",
                common_name=eff_parsed.common_name,
                scientific_name=eff_parsed.scientific_name,
                taxonomic_rank=rank,
                taxonomic_level=rank,
                classification_status=CLASSIFICATION_STATUS_NEEDS_REVIEW,
                detector_confidence=round(det_conf, 4),
                species_confidence=round(effective_cal, 4),
                classification_confidence=round(effective_cal, 4),
                needs_review=True,
                uncertainty_reason="low_confidence_higher_rank_prediction",
                original_prediction=original_prediction_label,
                original_prediction_confidence=original_prediction_conf,
                taxonomy_id=eff_parsed.taxonomy_id,
                taxonomic_hierarchy=eff_parsed.to_hierarchy_dict(),
                prediction_source=eff_source,
                top_candidates=enriched_top_k,
                crop_quality=crop_quality,
                regional_context=regional_context,
                raw_confidence=round(eff_score, 4),
                calibrated_confidence=round(effective_cal, 4),
                confidence_tier=CONFIDENCE_TIER_LOW,
            )
        status = (
            CLASSIFICATION_STATUS_GENUS_UNCERTAIN
            if rank == "genus"
            else CLASSIFICATION_STATUS_FAMILY_FALLBACK
        )
        unc_label = (
            format_uncertain_taxon_label(eff_parsed.scientific_name or eff_parsed.common_name, rank)
            if eff_parsed.scientific_name
            else eff_parsed.common_name
        )
        return HierarchicalClassificationDecision(
            species_label=unc_label,
            common_name=unc_label,
            scientific_name=eff_parsed.scientific_name,
            taxonomic_rank=rank,
            taxonomic_level=rank,
            classification_status=status,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(effective_cal, 4),
            classification_confidence=round(effective_cal, 4),
            needs_review=True,
            uncertainty_reason=f"taxonomy_rolled_up_to_{rank}",
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=eff_parsed.taxonomy_id,
            taxonomic_hierarchy=eff_parsed.to_hierarchy_dict(),
            prediction_source=eff_source,
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
            raw_confidence=round(eff_score, 4),
            calibrated_confidence=round(effective_cal, 4),
            confidence_tier=CONFIDENCE_TIER_LOW,
        )

    # Case C: Below minimum species confirmation threshold
    if effective_cal < min_species_confidence:
        # Check if parent genus has strong combined support across competing wildlife candidates
        # (only under normal thresholds when there is no single clear dominant species)
        c2_cand_score = specific_species_cands[1][1] if len(specific_species_cands) >= 2 else 0.0
        c2_diff_clade = False
        if len(specific_species_cands) >= 2:
            p1_ord = (eff_parsed.order_name or "").lower()
            p2_ord = (specific_species_cands[1][2].order_name or "").lower()
            c2_diff_clade = bool(p1_ord and p2_ord and p1_ord != p2_ord)
        margin_clear = (
            (eff_score - c2_cand_score) >= sibling_ambiguity_margin
            or c2_cand_score < 0.18
            or (c2_diff_clade and (eff_score - c2_cand_score) >= 0.08)
        )
        clear_single_winner = (
            min_species_confidence <= 0.75
            and not crop_severe_degradation
            and eff_score >= 0.30
            and effective_cal >= 0.27
            and margin_clear
        )
        if clear_single_winner:
            return HierarchicalClassificationDecision(
                species_label=eff_parsed.common_name or "Unknown / Needs Review",
                common_name=eff_parsed.common_name,
                scientific_name=eff_parsed.scientific_name,
                taxonomic_rank=rank,
                taxonomic_level=rank,
                classification_status=CLASSIFICATION_STATUS_NEEDS_REVIEW,
                detector_confidence=round(det_conf, 4),
                species_confidence=round(effective_cal, 4),
                classification_confidence=round(effective_cal, 4),
                needs_review=True,
                uncertainty_reason="low_confidence_species_uncertain",
                original_prediction=original_prediction_label,
                original_prediction_confidence=original_prediction_conf,
                taxonomy_id=eff_parsed.taxonomy_id,
                taxonomic_hierarchy=eff_parsed.to_hierarchy_dict(),
                prediction_source=eff_source,
                top_candidates=enriched_top_k,
                crop_quality=crop_quality,
                regional_context=regional_context,
                raw_confidence=round(eff_score, 4),
                calibrated_confidence=round(effective_cal, 4),
                confidence_tier=CONFIDENCE_TIER_LOW,
            )

        if (
            min_species_confidence <= 0.75
            and eff_parsed.genus_name
            and sum(
                sc
                for _l, sc, p in wildlife_cands
                if (p.genus_name or "").lower() == eff_parsed.genus_name.lower()
            )
            >= max(0.55, min_species_confidence)
        ):
            g_sci = eff_parsed.genus_name
            g_disp = format_uncertain_taxon_label(g_sci, "genus")
            g_rolled = resolve_taxonomy(g_sci)
            return HierarchicalClassificationDecision(
                species_label=g_disp,
                common_name=g_disp,
                scientific_name=g_sci,
                taxonomic_rank="genus",
                taxonomic_level="genus",
                classification_status=CLASSIFICATION_STATUS_GENUS_UNCERTAIN,
                detector_confidence=round(det_conf, 4),
                species_confidence=round(effective_cal, 4),
                classification_confidence=round(effective_cal, 4),
                needs_review=True,
                uncertainty_reason="low_confidence_species_rolled_up_to_genus",
                original_prediction=original_prediction_label,
                original_prediction_confidence=original_prediction_conf,
                taxonomy_id=g_rolled.taxonomy_id,
                taxonomic_hierarchy=g_rolled.to_hierarchy_dict(),
                prediction_source=f"{eff_source}+genus_fallback",
                top_candidates=enriched_top_k,
                crop_quality=crop_quality,
                regional_context=regional_context,
                raw_confidence=round(eff_score, 4),
                calibrated_confidence=round(effective_cal, 4),
                confidence_tier=CONFIDENCE_TIER_LOW,
            )

        return HierarchicalClassificationDecision(
            species_label="Unknown Animal" if crop_severe_degradation else "Unknown / Needs Review",
            common_name=eff_parsed.common_name,
            scientific_name=eff_parsed.scientific_name,
            taxonomic_rank=rank,
            taxonomic_level=rank,
            classification_status=CLASSIFICATION_STATUS_NEEDS_REVIEW,
            detector_confidence=round(det_conf, 4),
            species_confidence=round(effective_cal, 4),
            classification_confidence=round(effective_cal, 4),
            needs_review=True,
            uncertainty_reason="below_min_species_confidence",
            original_prediction=original_prediction_label,
            original_prediction_confidence=original_prediction_conf,
            taxonomy_id=eff_parsed.taxonomy_id,
            taxonomic_hierarchy=eff_parsed.to_hierarchy_dict(),
            prediction_source=eff_source,
            top_candidates=enriched_top_k,
            crop_quality=crop_quality,
            regional_context=regional_context,
            raw_confidence=round(eff_score, 4),
            calibrated_confidence=round(effective_cal, 4),
            confidence_tier=CONFIDENCE_TIER_INSUFFICIENT if crop_severe_degradation else CONFIDENCE_TIER_LOW,
        )

    # Case D: High confidence vs Medium confidence (with uncertainty indicator)
    eff_high_threshold = max(min_species_confidence, high_confidence_threshold)
    if rank == "subspecies":
        if effective_cal >= max(subspecies_confirm_threshold, eff_high_threshold) and not crop_severe_degradation:
            status = CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED
            needs_review = False
            reason = None
            tier = CONFIDENCE_TIER_HIGH
        elif effective_cal >= eff_high_threshold and not crop_severe_degradation:
            status = CLASSIFICATION_STATUS_SPECIES_CONFIRMED
            needs_review = False
            reason = None
            tier = CONFIDENCE_TIER_HIGH
        else:
            status = CLASSIFICATION_STATUS_NEEDS_REVIEW
            needs_review = True
            reason = (
                "severe_crop_degradation_subspecies_caution"
                if crop_severe_degradation
                else "medium_confidence_species_uncertain"
            )
            tier = CONFIDENCE_TIER_MEDIUM
    else:
        if effective_cal >= eff_high_threshold and not crop_severe_degradation:
            status = CLASSIFICATION_STATUS_SPECIES_CONFIRMED
            needs_review = False
            reason = None
            tier = CONFIDENCE_TIER_HIGH
        else:
            status = CLASSIFICATION_STATUS_NEEDS_REVIEW
            needs_review = True
            reason = (
                "severe_crop_degradation"
                if crop_severe_degradation
                else "medium_confidence_species_uncertain"
            )
            tier = CONFIDENCE_TIER_MEDIUM

    # Preserve best supported species label on Medium confidence (with needs_review=True indicator),
    # while falling back to Unknown / Needs Review only if strictly threshold-rejected or severely degraded near floor.
    if crop_severe_degradation and effective_cal < (min_species_confidence + 0.04):
        display_label = "Unknown / Needs Review"
    else:
        display_label = eff_parsed.common_name or "Unknown / Needs Review"

    return HierarchicalClassificationDecision(
        species_label=display_label,
        common_name=eff_parsed.common_name,
        scientific_name=eff_parsed.scientific_name,
        taxonomic_rank=rank,
        taxonomic_level=rank,
        classification_status=status,
        detector_confidence=round(det_conf, 4),
        species_confidence=round(effective_cal, 4),
        classification_confidence=round(effective_cal, 4),
        needs_review=needs_review,
        uncertainty_reason=reason,
        original_prediction=original_prediction_label,
        original_prediction_confidence=original_prediction_conf,
        taxonomy_id=eff_parsed.taxonomy_id,
        taxonomic_hierarchy=eff_parsed.to_hierarchy_dict(),
        prediction_source=eff_source,
        top_candidates=enriched_top_k,
        crop_quality=crop_quality,
        regional_context=regional_context,
        raw_confidence=round(eff_score, 4),
        calibrated_confidence=round(effective_cal, 4),
        confidence_tier=tier,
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
    top_candidates: tuple[dict[str, Any], ...] = ()
    raw_confidence: float | None = None
    calibrated_confidence: float | None = None
    sharpness_score: float | None = None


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
    raw_confidence: float | None = None
    calibrated_confidence: float | None = None
    confidence_tier: str = CONFIDENCE_TIER_LOW
    supporting_frames_count: int = 0


def _deduplicate_track_observations(
    observations: list[TrackClassificationObservation],
) -> list[TrackClassificationObservation]:
    """Ensure each sampled ``frame_index`` contributes at most once per track (never double-count frames)."""
    by_frame: dict[int, TrackClassificationObservation] = {}
    for obs in observations:
        fidx = int(obs.frame_index)
        existing = by_frame.get(fidx)
        if existing is None:
            by_frame[fidx] = obs
        else:
            existing_score = float(existing.crop_quality_score or 0.0) * float(
                existing.classification_confidence or existing.species_confidence or 0.0
            )
            new_score = float(obs.crop_quality_score or 0.0) * float(
                obs.classification_confidence or obs.species_confidence or 0.0
            )
            if new_score > existing_score:
                by_frame[fidx] = obs
    return [by_frame[k] for k in sorted(by_frame.keys())]


def _is_parent_of(parent: ParsedTaxonomyResult, child: ParsedTaxonomyResult) -> bool:
    """Return True if ``parent`` is a strict taxonomic ancestor (genus/family/order) of ``child``."""
    p_depth = TAXONOMIC_RANK_DEPTH.get(parent.taxonomic_rank, 0)
    c_depth = TAXONOMIC_RANK_DEPTH.get(child.taxonomic_rank, 0)
    if p_depth >= c_depth:
        return False
    if parent.taxonomic_rank == "genus" and parent.genus_name and child.genus_name:
        return parent.genus_name.lower() == child.genus_name.lower()
    if parent.taxonomic_rank == "family" and parent.family_name and child.family_name:
        return parent.family_name.lower() == child.family_name.lower()
    if parent.taxonomic_rank == "order" and parent.order_name and child.order_name:
        return parent.order_name.lower() == child.order_name.lower()
    return False


def aggregate_track_taxonomy(
    observations: list[TrackClassificationObservation],
    *,
    ambiguity_margin_ratio: float = 0.22,
    high_confidence_threshold: float = DEFAULT_HIGH_CONFIDENCE_THRESHOLD,
) -> TrackConsensusResult:
    """Aggregate per-frame observations for one tracked animal into a stable scientific consensus.

    Upgraded evidence-pooling algorithm:
    1. Deduplicates by ``frame_index`` so no frame is ever double-counted.
    2. Pools full candidate probability distributions (``top_candidates``) across all unique frames
       of the track weighted by ``crop_quality * sharpness_factor * detector_weight``, recovering
       exact species even when individual frames had geofence rollups to ``Canis Species``.
    3. Asymmetric hierarchy rule: a higher-rank parent rollup (e.g. ``Canis``) NEVER drags down
       its own confident child species (e.g. ``Canis lupus familiaris``) in LCA comparison.
    4. Domestic Dog vs Gray Wolf tie guard: genuinely tied ``Canis lupus`` vs ``Canis lupus familiaris``
       across frames honestly rolls up to ``Canis species — Uncertain`` instead of defaulting to Wolf.
    """
    if not observations:
        return TrackConsensusResult(
            species_label="Unknown Animal",
            common_name="Unknown Animal",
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
            raw_confidence=0.0,
            calibrated_confidence=0.0,
            confidence_tier=CONFIDENCE_TIER_INSUFFICIENT,
            supporting_frames_count=0,
        )

    dedup_obs = _deduplicate_track_observations(observations)
    has_usable_quality_frame = any(
        float(o.crop_quality_score or 1.0) >= 0.55 and (o.blur_score is None or float(o.blur_score) >= 35.0)
        for o in dedup_obs
    )
    buckets: dict[str, dict[str, Any]] = {}
    species_candidate_pool: dict[str, dict[str, Any]] = {}
    total_weight = 0.0
    total_cand_frame_weight = 0.0

    for obs in dedup_obs:
        raw_lbl = (obs.scientific_name or obs.common_name or obs.species_label or "").strip()
        parsed = resolve_taxonomy(raw_lbl)
        if parsed.is_non_wildlife:
            key = f"non_wildlife:{parsed.common_name.lower()}"
        elif parsed.is_generic_or_unknown:
            key = "unknown"
        else:
            key = (parsed.scientific_name or parsed.common_name or obs.species_label).strip().lower()

        raw_obs_conf = (
            obs.raw_confidence
            if obs.raw_confidence is not None
            else (
                obs.classification_confidence
                if obs.classification_confidence is not None
                else obs.species_confidence
            )
        )
        cls_conf = (
            obs.calibrated_confidence
            if obs.calibrated_confidence is not None
            else (
                obs.classification_confidence
                if obs.classification_confidence is not None
                else obs.species_confidence
            )
        )
        cls_conf = max(0.0, min(1.0, float(cls_conf or 0.0)))
        raw_obs_conf = max(0.0, min(1.0, float(raw_obs_conf or cls_conf)))
        det_conf = max(0.05, min(1.0, float(obs.detector_confidence or cls_conf or 0.5)))
        crop_q = max(0.10, min(1.0, float(obs.crop_quality_score or 1.0)))

        # Incorporate sharpness/blur factor cleanly without penalizing tests omitting blur_score
        sharp_factor = 1.0
        if obs.blur_score is not None:
            if obs.blur_score < 20.0:
                sharp_factor = 0.42
            elif obs.blur_score < 45.0:
                sharp_factor = 0.72

        outlier_suppress = (
            0.40 if (has_usable_quality_frame and (crop_q < 0.35 or sharp_factor < 0.50)) else 1.0
        )
        view_quality_w = crop_q * sharp_factor * (0.65 + 0.35 * det_conf) * outlier_suppress
        total_cand_frame_weight += view_quality_w
        is_usable_obs = crop_q >= 0.50 and sharp_factor >= 0.70

        # Pool full candidate probability distributions when available across frames
        if obs.top_candidates:
            seen_cand_keys: set[str] = set()
            for cand in obs.top_candidates:
                if not isinstance(cand, dict):
                    continue
                c_raw = str(cand.get("taxonomy_raw") or cand.get("scientific_name") or cand.get("species_label") or "")
                c_sc = float(cand.get("confidence") or 0.0)
                if not c_raw or c_sc < 0.01:
                    continue
                c_parsed = resolve_taxonomy(c_raw)
                if c_parsed.is_generic_or_unknown or c_parsed.is_non_wildlife:
                    continue
                if TAXONOMIC_RANK_DEPTH.get(c_parsed.taxonomic_rank, 0) < TAXONOMIC_RANK_DEPTH["species"]:
                    continue
                c_key = (c_parsed.scientific_name or c_parsed.common_name or c_raw).strip().lower()
                if c_key in seen_cand_keys:
                    continue
                seen_cand_keys.add(c_key)

                c_entry = species_candidate_pool.get(c_key)
                if c_entry is None:
                    c_entry = {
                        "key": c_key,
                        "parsed": c_parsed,
                        "species_label": c_parsed.common_name,
                        "common_name": c_parsed.common_name,
                        "scientific_name": c_parsed.scientific_name,
                        "taxonomic_rank": c_parsed.taxonomic_rank,
                        "taxonomy_id": cand.get("taxonomy_id") or c_parsed.taxonomy_id,
                        "taxonomic_hierarchy": c_parsed.to_hierarchy_dict(),
                        "original_prediction": c_parsed.common_name,
                        "weight": 0.0,
                        "count": 0,
                        "conf_weighted_sum": 0.0,
                        "raw_weighted_sum": 0.0,
                        "max_conf": 0.0,
                        "non_review_weight": 0.0,
                        "clean_frames": 0,
                        "usable_frames": 0,
                    }
                    species_candidate_pool[c_key] = c_entry

                ev_w = max(0.001, c_sc * view_quality_w)
                c_entry["weight"] += ev_w
                c_entry["count"] += 1
                c_entry["conf_weighted_sum"] += c_sc * ev_w
                c_entry["raw_weighted_sum"] += c_sc * ev_w
                c_entry["max_conf"] = max(c_entry["max_conf"], c_sc)
                if is_usable_obs and c_sc >= 0.30:
                    c_entry["usable_frames"] += 1
                if crop_q >= 0.55 and sharp_factor >= 0.70 and c_sc >= 0.50:
                    c_entry["non_review_weight"] += ev_w
                    c_entry["clean_frames"] += 1

        rank_str = parsed.taxonomic_rank if not obs.taxonomic_rank else obs.taxonomic_rank.lower()
        rank_depth = TAXONOMIC_RANK_DEPTH.get(rank_str, 0)
        if parsed.is_generic_or_unknown:
            specificity = 0.25
        elif rank_depth >= TAXONOMIC_RANK_DEPTH["species"]:
            specificity = 1.20
        elif rank_depth == TAXONOMIC_RANK_DEPTH["genus"]:
            specificity = 0.75
        elif rank_depth == TAXONOMIC_RANK_DEPTH["family"]:
            specificity = 0.55
        else:
            specificity = 0.40

        review_factor = 0.65 if (obs.needs_review and not parsed.is_generic_or_unknown) else 1.0
        frame_weight = max(0.01, cls_conf * view_quality_w * specificity * review_factor)
        total_weight += frame_weight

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
                "raw_weighted_sum": 0.0,
                "max_conf": 0.0,
                "non_review_weight": 0.0,
                "clean_frames": 0,
                "usable_frames": 0,
            }
            buckets[key] = entry

        entry["weight"] += frame_weight
        entry["count"] += 1
        entry["conf_weighted_sum"] += cls_conf * frame_weight
        entry["raw_weighted_sum"] += raw_obs_conf * frame_weight
        entry["max_conf"] = max(entry["max_conf"], cls_conf)
        if is_usable_obs and cls_conf >= 0.42:
            entry["usable_frames"] += 1
        if not obs.needs_review:
            entry["non_review_weight"] += frame_weight
            entry["clean_frames"] += 1

    specific_buckets = [b for b in buckets.values() if b["key"] != "unknown"]
    specific_buckets.sort(key=lambda b: (b["weight"], b["max_conf"], b["count"]), reverse=True)

    # Check if pooled candidate distributions resolve a track whose individual frames had rollups or uncertainty!
    pooled_candidates_sorted = sorted(
        species_candidate_pool.values(),
        key=lambda b: (b["weight"], b["max_conf"], b["count"]),
        reverse=True,
    )
    use_pooled_species = False
    if pooled_candidates_sorted:
        p_top = pooled_candidates_sorted[0]
        p_top_mean = p_top["conf_weighted_sum"] / max(1e-6, p_top["weight"])
        p_runner = pooled_candidates_sorted[1] if len(pooled_candidates_sorted) > 1 else None
        p_margin_ok = (
            p_runner is None
            or ((p_top["weight"] - p_runner["weight"]) / max(1e-6, p_top["weight"])) >= ambiguity_margin_ratio
        )
        top_bucket_rank = specific_buckets[0]["taxonomic_rank"] if specific_buckets else "unknown"
        top_bucket_non_rev = specific_buckets[0]["non_review_weight"] if specific_buckets else 0.0
        top_bucket_is_unknown_lbl = (
            not specific_buckets
            or "unknown" in str(specific_buckets[0].get("species_label") or "").lower()
        )
        if top_bucket_rank in {"genus", "family", "order", "class", "unknown"} or top_bucket_is_unknown_lbl:
            if p_margin_ok and (p_top["max_conf"] >= 0.32 or p_top_mean >= 0.30):
                use_pooled_species = True
        elif top_bucket_non_rev <= 1e-6 and p_top["usable_frames"] >= 2 and p_margin_ok and p_top_mean >= 0.32:
            use_pooled_species = True

    active_buckets = pooled_candidates_sorted if use_pooled_species else specific_buckets
    active_total_weight = (
        sum(b["weight"] for b in active_buckets) if active_buckets else total_weight
    )

    vote_breakdown = [
        {
            "label": b["species_label"],
            "scientific_name": b["scientific_name"],
            "taxonomic_rank": b["taxonomic_rank"],
            "frames": b["count"],
            "weight_share": round(b["weight"] / max(1e-6, active_total_weight), 4),
            "avg_confidence": round(b["conf_weighted_sum"] / max(1e-6, b["weight"]), 4),
        }
        for b in sorted(active_buckets or buckets.values(), key=lambda item: item["weight"], reverse=True)
    ]

    if not active_buckets:
        avg_q = sum(max(0.0, float(o.crop_quality_score or 0.0)) for o in dedup_obs) / max(1, len(dedup_obs))
        label_unk = "Unknown Animal" if avg_q < 0.45 else "Unknown / Needs Review"
        return TrackConsensusResult(
            species_label=label_unk,
            common_name=label_unk if label_unk == "Unknown Animal" else None,
            scientific_name=None,
            taxonomic_rank="unknown",
            classification_status=CLASSIFICATION_STATUS_UNKNOWN,
            needs_review=True,
            track_confidence=0.0,
            taxonomy_id=None,
            taxonomic_hierarchy={},
            original_prediction=dedup_obs[0].original_prediction,
            vote_breakdown=vote_breakdown,
            uncertainty_reason="insufficient_visual_evidence" if label_unk == "Unknown Animal" else "all_frames_unknown",
            raw_confidence=0.0,
            calibrated_confidence=0.0,
            confidence_tier=CONFIDENCE_TIER_INSUFFICIENT,
            supporting_frames_count=len(dedup_obs),
        )

    top = active_buckets[0]
    top_weight = float(top["weight"])
    top_parsed: ParsedTaxonomyResult = top["parsed"]

    # Asymmetric hierarchy rule: ignore parent genus/family rollup buckets as competitors against child species!
    rival_buckets = [
        b
        for b in active_buckets[1:]
        if not _is_parent_of(b["parsed"], top_parsed)
    ]
    runner_up = rival_buckets[0] if rival_buckets else None

    # Check if rival is genuinely competitive after crop-quality & confidence weighting
    if runner_up is not None and top_weight > 0.0:
        margin_ratio = (top_weight - float(runner_up["weight"])) / top_weight
        if margin_ratio < ambiguity_margin_ratio:
            if _is_domestic_vs_wild_same_genus(top_parsed, runner_up["parsed"]):
                lca_rank = "genus"
                lca_sci = top_parsed.genus_name or "Canis"
                lca_common = format_uncertain_taxon_label(lca_sci, "genus")
            else:
                lca_rank, lca_common, lca_sci = lowest_common_ancestor_taxon(
                    [top_parsed, runner_up["parsed"]]
                )
            if lca_rank in {"genus", "family", "order", "species"} and lca_common and lca_sci:
                rolled = resolve_taxonomy(lca_sci)
                disp_lca = (
                    format_uncertain_taxon_label(lca_sci, lca_rank)
                    if lca_rank in {"genus", "family", "order"}
                    else lca_common
                )
                combined_w = top_weight + float(runner_up["weight"])
                combined_conf = (
                    top["conf_weighted_sum"] + runner_up["conf_weighted_sum"]
                ) / max(1e-6, combined_w)
                combined_raw = (
                    top["raw_weighted_sum"] + runner_up["raw_weighted_sum"]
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
                    species_label=disp_lca,
                    common_name=disp_lca,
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
                    raw_confidence=round(min(1.0, max(0.0, combined_raw)), 4),
                    calibrated_confidence=round(min(1.0, max(0.0, combined_conf * 0.90)), 4),
                    confidence_tier=CONFIDENCE_TIER_LOW,
                    supporting_frames_count=len(dedup_obs),
                )

    track_conf = top["conf_weighted_sum"] / max(1e-6, top_weight)
    track_raw_conf = top["raw_weighted_sum"] / max(1e-6, top_weight)
    rank_top = top["taxonomic_rank"]

    # Calibrated track confidence accounts for multi-frame agreement margin vs rival
    rival_ratio = (float(runner_up["weight"]) / top_weight) if (runner_up and top_weight > 0) else 0.0
    cal_track_conf = min(
        track_raw_conf,
        track_conf * (1.0 - 0.16 * rival_ratio),
    )
    cal_track_conf = round(min(1.0, max(0.0, cal_track_conf)), 4)

    top_share = top_weight / max(1e-6, active_total_weight)
    usable_frames_cnt = int(top.get("usable_frames") or 0)
    strong_multiframe_recovery = (
        use_pooled_species
        and top["clean_frames"] >= 2
        and cal_track_conf >= high_confidence_threshold
    )
    # Consistent multi-frame agreement across >= 3 clean sampled frames without competing rivals
    # corroborates species identity even when individual frames sat in the 0.60..0.71 medium band.
    corroborated_multiframe = (
        rank_top in {"species", "subspecies"}
        and not top_parsed.is_non_wildlife
        and usable_frames_cnt >= 3
        and top_share >= 0.75
        and rival_ratio <= 0.22
        and cal_track_conf >= 0.60
        and track_raw_conf >= 0.62
    )
    needs_rev = (
        not corroborated_multiframe
        and (
            (not strong_multiframe_recovery and top["non_review_weight"] < (top_weight * 0.35))
            or (not top_parsed.is_non_wildlife and cal_track_conf < high_confidence_threshold)
        )
    ) or (rank_top in {"genus", "family", "order", "class"})

    avg_q = sum(max(0.0, float(o.crop_quality_score or 0.0)) for o in dedup_obs) / max(1, len(dedup_obs))

    if top_parsed.is_non_wildlife:
        status = CLASSIFICATION_STATUS_NON_WILDLIFE
        tier = "non_wildlife"
        needs_rev = False
    elif rank_top == "subspecies" and not needs_rev and cal_track_conf >= high_confidence_threshold:
        status = CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED
        tier = CONFIDENCE_TIER_HIGH
    elif rank_top in {"species", "subspecies"} and not needs_rev:
        status = CLASSIFICATION_STATUS_SPECIES_CONFIRMED
        tier = CONFIDENCE_TIER_HIGH if cal_track_conf >= high_confidence_threshold else CONFIDENCE_TIER_MEDIUM
    elif rank_top in {"species", "subspecies"} and cal_track_conf >= DEFAULT_ROLLUP_CONFIDENCE_FLOOR:
        # Medium confidence: preserve best supported species with explicit uncertainty flag
        status = CLASSIFICATION_STATUS_NEEDS_REVIEW
        tier = CONFIDENCE_TIER_MEDIUM
    elif rank_top in {"species", "subspecies"} and cal_track_conf >= 0.27 and avg_q >= 0.40:
        # Low confidence but usable visual crop & consistent candidate: preserve candidate label + review flag
        status = CLASSIFICATION_STATUS_NEEDS_REVIEW
        tier = CONFIDENCE_TIER_LOW
    elif rank_top == "genus":
        status = CLASSIFICATION_STATUS_GENUS_UNCERTAIN
        tier = CONFIDENCE_TIER_LOW
    elif rank_top in {"family", "order", "class"}:
        status = CLASSIFICATION_STATUS_FAMILY_FALLBACK
        tier = CONFIDENCE_TIER_LOW
    else:
        status = CLASSIFICATION_STATUS_NEEDS_REVIEW
        tier = CONFIDENCE_TIER_LOW

    if rank_top in {"genus", "family", "order", "class"} and top["scientific_name"]:
        display_lbl = format_uncertain_taxon_label(top["scientific_name"], rank_top)
        common_out = display_lbl
    elif rank_top in {"species", "subspecies"} and (
        not needs_rev
        or tier in {CONFIDENCE_TIER_HIGH, CONFIDENCE_TIER_MEDIUM}
        or (cal_track_conf >= 0.27 and avg_q >= 0.40)
    ):
        display_lbl = top["species_label"] or "Unknown / Needs Review"
        common_out = top["common_name"]
    else:
        display_lbl = "Unknown Animal" if (avg_q < 0.40 and cal_track_conf < 0.34) else "Unknown / Needs Review"
        common_out = top["common_name"]

    return TrackConsensusResult(
        species_label=display_lbl,
        common_name=common_out,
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
            else (
                "medium_confidence_track_uncertain"
                if (needs_rev and tier == CONFIDENCE_TIER_MEDIUM)
                else (
                    "low_confidence_track_uncertain"
                    if (needs_rev and tier == CONFIDENCE_TIER_LOW)
                    else ("majority_frames_flagged_needs_review" if needs_rev else None)
                )
            )
        ),
        raw_confidence=round(min(1.0, max(0.0, track_raw_conf)), 4),
        calibrated_confidence=cal_track_conf,
        confidence_tier=tier,
        supporting_frames_count=len(dedup_obs),
    )
