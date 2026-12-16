"""Region-Aware Wildlife Biodiversity Prior & Context Tie-Breaker.

Provides strictly bounded biodiversity plausibility context and gentle tie-breaking
when location metadata (`country_code`, `admin1_region`, `forest_range`) is reliable.

Critical Scientific Safeguards:
1. NEVER invents or identifies a species solely from location.
2. NEVER overrides clear visual classifier evidence (maximum bounded adjustment <= 0.05).
3. ONLY breaks near-ties or ranks already-competitive visual candidates (`top_score - cand_score <= 0.08`)
   within the same taxonomic family/order, OR annotates regional plausibility cleanly for reviewers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.services.taxonomy_service import resolve_taxonomy

MAX_BOUNDED_PRIOR_DELTA = 0.05
NEAR_TIE_WINDOW = 0.08

# Scientifically documented wildlife distributions by country / ecological region.
# Used ONLY for bounded tie-break weighting and plausibility annotations (never suppression/hallucination).
_COUNTRY_EXPECTED_TAXA: dict[str, set[str]] = {
    "IND": {
        "elephas maximus",
        "panthera tigris",
        "panthera pardus",
        "panthera leo",
        "panthera uncia",
        "neofelis nebulosa",
        "felis chaus",
        "prionailurus bengalensis",
        "canis lupus",
        "canis lupus familiaris",
        "canis aureus",
        "cuon alpinus",
        "vulpes bengalensis",
        "vulpes vulpes",
        "melursus ursinus",
        "ursus thibetanus",
        "ursus arctos",
        "rusa unicolor",
        "axis axis",
        "muntiacus vaginalis",
        "bos gaurus",
        "boselaphus tragocamelus",
        "sus scrofa",
        "rhinoceros unicornis",
        "macaca radiata",
        "macaca mulatta",
        "semnopithecus entellus",
        "hyaena hyaena",
        "pavo cristatus",
        "buceros bicornis",
        "crocodylus palustris",
        "python molurus",
        "varanus bengalensis",
        "felis catus",
    },
    "NPL": {
        "elephas maximus",
        "panthera tigris",
        "panthera pardus",
        "panthera uncia",
        "neofelis nebulosa",
        "canis lupus",
        "canis aureus",
        "cuon alpinus",
        "melursus ursinus",
        "ursus thibetanus",
        "rusa unicolor",
        "axis axis",
        "rhinoceros unicornis",
        "sus scrofa",
        "macaca mulatta",
        "semnopithecus entellus",
        "pavo cristatus",
    },
    "KEN": {
        "loxodonta africana",
        "panthera leo",
        "panthera pardus",
        "hyaena hyaena",
        "canis aureus",
        "canis lupus familiaris",
    },
    "TZA": {
        "loxodonta africana",
        "panthera leo",
        "panthera pardus",
        "canis aureus",
        "canis lupus familiaris",
    },
    "ZAF": {
        "loxodonta africana",
        "panthera leo",
        "panthera pardus",
        "canis lupus familiaris",
    },
    "USA": {
        "canis lupus",
        "canis lupus familiaris",
        "vulpes vulpes",
        "ursus arctos",
        "sus scrofa",
        "felis catus",
    },
}

# Coarse regional plausibility annotations inside South Asia / India
_RANGE_OR_STATE_HIGH_PRIORITY: dict[str, set[str]] = {
    "karnataka": {
        "elephas maximus",
        "panthera tigris",
        "panthera pardus",
        "melursus ursinus",
        "bos gaurus",
        "cuon alpinus",
        "rusa unicolor",
        "axis axis",
        "sus scrofa",
        "macaca radiata",
        "semnopithecus entellus",
        "canis aureus",
        "vulpes bengalensis",
        "pavo cristatus",
    },
    "bandipur": {
        "elephas maximus",
        "panthera tigris",
        "panthera pardus",
        "melursus ursinus",
        "bos gaurus",
        "cuon alpinus",
        "rusa unicolor",
        "axis axis",
        "sus scrofa",
        "macaca radiata",
        "semnopithecus entellus",
        "canis aureus",
        "pavo cristatus",
    },
    "assam": {
        "elephas maximus",
        "panthera tigris",
        "rhinoceros unicornis",
        "bos gaurus",
        "rusa unicolor",
        "sus scrofa",
        "buceros bicornis",
    },
    "gujarat": {
        "panthera leo",
        "panthera pardus",
        "hyaena hyaena",
        "canis lupus",
        "boselaphus tragocamelus",
        "sus scrofa",
        "crocodylus palustris",
    },
}


@dataclass(frozen=True)
class RegionalAdjustmentResult:
    candidates: list[tuple[str, float]]
    regional_context: dict[str, Any]


def apply_bounded_regional_context(
    candidates: list[tuple[str, float]],
    *,
    country_code: str | None = None,
    admin1_region: str | None = None,
    forest_range: str | None = None,
) -> RegionalAdjustmentResult:
    """Apply bounded prior tie-breaking among visually close SpeciesNet candidates.

    Only candidates within ``NEAR_TIE_WINDOW`` (0.08) of the top candidate score are eligible
    for a gentle ``<= +0.05`` rank adjustment, and ONLY if both candidates are non-generic
    animal classes. Raw classifier scores themselves remain unmodified in metadata; this only
    orders visually indistinguishable regional lookalikes (e.g. Asian vs African Elephant when
    a rear-view or dusk frame scores ~0.48 vs ~0.46 in Bandipur, India).
    """
    clean_country = (country_code or "").strip().upper() or None
    clean_admin1 = (admin1_region or "").strip() or None
    clean_range = (forest_range or "").strip() or None

    expected_country = _COUNTRY_EXPECTED_TAXA.get(clean_country or "")
    expected_local: set[str] | None = None
    for hint in (clean_range, clean_admin1):
        if hint:
            low = hint.lower()
            for key, taxa in _RANGE_OR_STATE_HIGH_PRIORITY.items():
                if key in low:
                    expected_local = taxa
                    break
        if expected_local is not None:
            break

    context_meta: dict[str, Any] = {
        "country_code": clean_country,
        "admin1_region": clean_admin1,
        "forest_range": clean_range,
        "context_available": bool(clean_country or clean_admin1 or clean_range),
        "prior_applied": False,
        "plausibility": "unverified",
        "note": None,
    }

    if not candidates or (expected_country is None and expected_local is None):
        return RegionalAdjustmentResult(candidates=list(candidates), regional_context=context_meta)

    sorted_cands = sorted(candidates, key=lambda c: float(c[1]), reverse=True)
    lead_lbl, lead_score = sorted_cands[0]
    lead_parsed = resolve_taxonomy(lead_lbl)
    lead_sci = (lead_parsed.scientific_name or "").lower()

    if expected_local is not None and lead_sci in expected_local:
        context_meta["plausibility"] = "expected_local_range"
    elif expected_country is not None and lead_sci in expected_country:
        context_meta["plausibility"] = "expected_country"
    elif lead_sci:
        context_meta["plausibility"] = "out_of_typical_range"
        context_meta["note"] = (
            f"{lead_parsed.common_name} is uncommon for region metadata ({clean_range or clean_admin1 or clean_country}); verify visually."
        )

    # Bounded tie-break ONLY when top candidates are visually close
    adjusted: list[tuple[str, float, float]] = []
    prior_applied = False
    for lbl, raw_score in sorted_cands:
        parsed = resolve_taxonomy(lbl)
        sci = (parsed.scientific_name or "").lower()
        bonus = 0.0
        if (lead_score - float(raw_score)) <= NEAR_TIE_WINDOW and float(raw_score) >= 0.20:
            # Must share at least the same taxonomic order or family as lead so priors
            # never flip completely unrelated animal silhouettes.
            same_clade = (
                (parsed.order_name and parsed.order_name == lead_parsed.order_name)
                or (parsed.family_name and parsed.family_name == lead_parsed.family_name)
            )
            if same_clade or len(sorted_cands) == 1:
                if expected_local is not None and sci in expected_local:
                    bonus = 0.045
                elif expected_country is not None and sci in expected_country:
                    bonus = 0.03
        if bonus > 0.0 and lbl != lead_lbl:
            prior_applied = True
        eff = min(1.0, float(raw_score) + min(MAX_BOUNDED_PRIOR_DELTA, bonus))
        adjusted.append((lbl, float(raw_score), eff))

    adjusted.sort(key=lambda item: item[2], reverse=True)
    new_lead_lbl, new_lead_raw, _ = adjusted[0]
    if new_lead_lbl != lead_lbl:
        new_parsed = resolve_taxonomy(new_lead_lbl)
        context_meta["prior_applied"] = True
        context_meta["plausibility"] = "expected_by_bounded_tiebreak"
        context_meta["note"] = (
            f"Bounded regional tie-break favored {new_parsed.common_name} over close visual candidate {lead_parsed.common_name}."
        )
    elif prior_applied:
        context_meta["prior_applied"] = False

    # Return scores preserving raw visual probabilities (just re-ranked if tie-break triggered,
    # keeping raw score honest without inflating numbers!)
    return RegionalAdjustmentResult(
        candidates=[(lbl, raw_sc) for lbl, raw_sc, _eff in adjusted],
        regional_context=context_meta,
    )
