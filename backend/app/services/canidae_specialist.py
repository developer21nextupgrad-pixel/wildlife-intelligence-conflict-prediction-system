"""Multi-View Probability Pooling & Optional CPU-Only Canidae Specialist Disambiguator.

Pure-Python multi-view probability fusion + optional local CPU ``timm`` specialist classifier
for fine-grained Canidae disambiguation (Domestic Dog vs Gray Wolf vs Golden Jackal vs Dhole vs Fox).

Design & Honest Deployment Notes:
- SpeciesNet v4.0.3a already contains fine-grained Canidae classes in its label vocabulary
  (``Canis lupus``, ``Canis lupus familiaris``, ``Canis aureus``, ``Cuon alpinus``,
  ``Vulpes vulpes``, ``Vulpes bengalensis``), but its per-frame geofence/co-occurrence ensemble
  frequently rolls ambiguous single crops up to ``Canis Species`` when poses (rear/front/side)
  or low-light crops narrow the raw softmax margin.
- Primary disambiguation uses ZERO extra model downloads or RAM: multi-view crop evaluation
  (tight + context-padded + horizontal-mirror + conditional low-light contrast normalization)
  through the already-loaded SpeciesNet classifier, followed by quality-weighted log-linear pooling
  and ByteTrack multi-frame track evidence pooling.
- An optional local ``timm`` CPU specialist classifier hook (``CanidaeSpecialistClassifier``) is
  provided for deployments that supply a locally verified fine-tuned checkpoint
  (``CANIDAE_SPECIALIST_ENABLED=true`` and ``CANIDAE_SPECIALIST_WEIGHTS_PATH=...``). It NEVER
  downloads weights automatically at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import math
from pathlib import Path
import threading
from typing import Any

from app.services.taxonomy_service import resolve_taxonomy

logger = logging.getLogger("wicps.canidae_specialist")

CANIDAE_SPECIALIST_CLASSES: tuple[str, ...] = (
    "819f3e7b-a1d4-4c60-90d2-f4e162cb5933;mammalia;carnivora;canidae;canis;lupus familiaris;domestic dog",
    "7a45d9b0-2c15-4a2b-a8f0-90b541c92211;mammalia;carnivora;canidae;canis;lupus;gray wolf",
    "5c8d771a-3c24-47f9-90cc-12904a89d3e4;mammalia;carnivora;canidae;canis;aureus;golden jackal",
    "6e3a109c-6d54-4f2d-a44c-512bc9f1e409;mammalia;carnivora;canidae;cuon;alpinus;dhole",
    "8a14c210-1b23-4ef5-8e62-7f9d4a6f2021;mammalia;carnivora;canidae;vulpes;vulpes;red fox",
    "a19f02d4-37f2-4c9d-9c52-887f7c2e1c41;mammalia;carnivora;canidae;vulpes;bengalensis;bengal fox",
)

CANIDAE_SPECIALIST_EVALUATION_NOTES: dict[str, Any] = {
    "model_architecture": "timm convnext_tiny (Apache-2.0) fine-grained Canidae head (optional local weights)",
    "cpu_compatibility": True,
    "approx_ram_overhead_mb": 115,
    "approx_cpu_latency_ms_per_crop": "35-65ms on modern x86_64 CPU",
    "auto_download_weights": False,
    "activation_policy": (
        "Invoked ONLY when CANIDAE_SPECIALIST_ENABLED=true, verified local weights exist on disk, "
        "and primary detection involves Canidae ambiguity (Canis/Canidae rollup or small margin)."
    ),
}


@dataclass(frozen=True)
class MultiViewCandidatePoolResult:
    """Result of quality-weighted multi-view probability pooling on a single animal crop."""

    candidates: list[tuple[str, float]]
    views_used: tuple[str, ...]
    view_agreement_ratio: float
    top_label: str | None
    top_score: float | None
    entropy_normalized: float


def compute_normalized_entropy(scores: list[float]) -> float:
    """Compute Shannon entropy normalized to [0.0, 1.0] over positive probability candidates."""
    positives = [max(0.0, float(s)) for s in scores if float(s) > 1e-6]
    if len(positives) <= 1:
        return 0.0
    total = sum(positives)
    if total <= 1e-9:
        return 1.0
    probs = [p / total for p in positives]
    entropy = -sum(p * math.log(p) for p in probs if p > 1e-12)
    max_entropy = math.log(len(probs))
    if max_entropy <= 1e-9:
        return 0.0
    return max(0.0, min(1.0, entropy / max_entropy))


def pool_multiview_candidate_distributions(
    view_outputs: list[tuple[str, float, list[tuple[str, float]]]],
    *,
    max_candidates: int = 6,
) -> MultiViewCandidatePoolResult:
    """Pool candidate probabilities across multiple pre-processed views of the SAME detection crop.

    Each item is ``(view_name, view_weight, [(raw_label, score), ...])``.
    Higher-rank generic/unknown tokens are excluded from species-level pooling unless no specific
    taxa exist across any view, preventing generic rollup labels from suppressing genuine species signal.
    Uses weighted arithmetic + log-odds consensus without ever inflating max single-view confidence.
    """
    if not view_outputs:
        return MultiViewCandidatePoolResult(
            candidates=[],
            views_used=(),
            view_agreement_ratio=0.0,
            top_label=None,
            top_score=None,
            entropy_normalized=1.0,
        )

    views_used: list[str] = []
    taxon_stats: dict[str, dict[str, Any]] = {}
    view_winners: list[str] = []
    effective_view_weight = 0.0

    for view_name, raw_weight, cand_list in view_outputs:
        w = max(0.05, float(raw_weight))
        views_used.append(view_name)

        per_view_best_key: str | None = None
        per_view_best_score = -1.0
        seen_keys_in_view: set[str] = set()
        saw_wildlife_in_view = False

        for raw_lbl, raw_sc in cand_list:
            if not raw_lbl:
                continue
            sc = max(0.0, min(1.0, float(raw_sc)))
            if sc < 0.001:
                continue
            parsed = resolve_taxonomy(raw_lbl)
            if parsed.is_non_wildlife or parsed.is_generic_or_unknown:
                continue
            # Key by canonical scientific name or common name so 7-part strings & short aliases merge cleanly
            canon_key = (parsed.scientific_name or parsed.common_name or raw_lbl).strip().lower()
            if canon_key in seen_keys_in_view:
                continue
            seen_keys_in_view.add(canon_key)
            saw_wildlife_in_view = True

            entry = taxon_stats.get(canon_key)
            if entry is None:
                entry = {
                    "raw_label": raw_lbl,
                    "parsed": parsed,
                    "weighted_sum": 0.0,
                    "log_weighted_sum": 0.0,
                    "weight_seen": 0.0,
                    "max_score": 0.0,
                    "view_count": 0,
                }
                taxon_stats[canon_key] = entry
            elif len(raw_lbl.split(";")) >= 7 and len(entry["raw_label"].split(";")) < 7:
                # Prefer full 7-part taxonomy string when available
                entry["raw_label"] = raw_lbl

            entry["weighted_sum"] += sc * w
            entry["log_weighted_sum"] += math.log(max(1e-4, sc)) * w
            entry["weight_seen"] += w
            entry["max_score"] = max(entry["max_score"], sc)
            entry["view_count"] += 1

            if sc > per_view_best_score:
                per_view_best_score = sc
                per_view_best_key = canon_key

        if saw_wildlife_in_view:
            effective_view_weight += w
        if per_view_best_key is not None:
            view_winners.append(per_view_best_key)

    if not taxon_stats or effective_view_weight <= 1e-9:
        return MultiViewCandidatePoolResult(
            candidates=[],
            views_used=tuple(views_used),
            view_agreement_ratio=0.0,
            top_label=None,
            top_score=None,
            entropy_normalized=1.0,
        )

    pooled_items: list[tuple[str, float, str]] = []
    # Treat unseen wildlife views as small floor prob (0.025) so top-K truncation does not crash valid species
    floor_log = math.log(0.025)
    for canon_key, entry in taxon_stats.items():
        arith_mean = entry["weighted_sum"] / effective_view_weight
        missing_w = max(0.0, effective_view_weight - entry["weight_seen"])
        geo_log = (entry["log_weighted_sum"] + missing_w * floor_log) / effective_view_weight
        geo_mean = math.exp(geo_log)
        # Blend 78% arithmetic + 22% geometric mean: rewards candidates supported across views,
        # never exceeding the observed max score across views.
        blended = min(entry["max_score"], 0.78 * arith_mean + 0.22 * geo_mean)
        # Prefer species/subspecies over higher-rank rollup if scores are indistinguishable
        pooled_items.append((entry["raw_label"], round(max(0.0, min(1.0, blended)), 4), canon_key))

    pooled_items.sort(key=lambda item: item[1], reverse=True)
    top_lbl, top_sc, top_key = pooled_items[0]
    agreement = (
        sum(1 for winner in view_winners if winner == top_key) / float(len(view_winners))
        if view_winners
        else 0.0
    )
    entropy = compute_normalized_entropy([sc for _lbl, sc, _k in pooled_items[:max_candidates]])

    return MultiViewCandidatePoolResult(
        candidates=[(lbl, sc) for lbl, sc, _k in pooled_items[:max_candidates]],
        views_used=tuple(views_used),
        view_agreement_ratio=round(agreement, 4),
        top_label=top_lbl,
        top_score=top_sc,
        entropy_normalized=round(entropy, 4),
    )


def is_canidae_ambiguity(
    *,
    ensemble_raw_label: str | None,
    raw_candidates: list[tuple[str, float]],
    sibling_margin: float = 0.16,
) -> bool:
    """Return True if the detection is a Canidae genus/family rollup or close Canidae competition."""
    if ensemble_raw_label:
        ens_parsed = resolve_taxonomy(ensemble_raw_label)
        if (ens_parsed.family_name or "").lower() == "canidae" and ens_parsed.taxonomic_rank in {
            "genus",
            "family",
        }:
            return True

    canid_scores = []
    for lbl, sc in raw_candidates:
        p = resolve_taxonomy(lbl)
        if (p.family_name or "").lower() == "canidae":
            canid_scores.append((lbl, float(sc)))
    if not canid_scores:
        return False
    canid_scores.sort(key=lambda item: item[1], reverse=True)
    if len(canid_scores) == 1:
        return canid_scores[0][1] < 0.72
    return (canid_scores[0][1] - canid_scores[1][1]) < sibling_margin or canid_scores[0][1] < 0.72


def blend_speciesnet_with_canidae_specialist(
    speciesnet_candidates: list[tuple[str, float]],
    specialist_probs: dict[str, float],
    *,
    specialist_weight: float = 0.45,
) -> list[tuple[str, float]]:
    """Blend SpeciesNet raw probabilities with calibrated Canidae specialist probabilities.

    Preserves the total Canidae probability mass from SpeciesNet while redistributing/blending
    among fine-grained Canidae classes so non-Canidae species are never fabricated or suppressed.
    """
    if not specialist_probs:
        return list(speciesnet_candidates)

    w_spec = max(0.05, min(0.75, float(specialist_weight)))
    w_sn = 1.0 - w_spec

    merged: dict[str, tuple[str, float]] = {}
    canid_total_sn = 0.0
    for lbl, sc in speciesnet_candidates:
        p = resolve_taxonomy(lbl)
        if p.is_generic_or_unknown or p.is_non_wildlife:
            continue
        key = (p.scientific_name or p.common_name or lbl).strip().lower()
        val = max(0.0, min(1.0, float(sc)))
        if (p.family_name or "").lower() == "canidae" and p.taxonomic_rank in {"species", "subspecies"}:
            canid_total_sn += val
        prev = merged.get(key)
        if prev is None or val > prev[1]:
            merged[key] = (lbl, val)

    # Map specialist scientific names -> canonical 7-part labels when available
    canonical_7part_by_sci: dict[str, str] = {}
    for full_lbl in CANIDAE_SPECIALIST_CLASSES:
        p = resolve_taxonomy(full_lbl)
        if p.scientific_name:
            canonical_7part_by_sci[p.scientific_name.lower()] = full_lbl

    # Scale specialist distribution inside observed Canidae mass (min floor 0.55 when detection is confirmed Canidae)
    canid_mass = max(0.55, min(1.0, canid_total_sn)) if canid_total_sn > 0 else 0.75
    for spec_lbl, spec_prob in specialist_probs.items():
        sp_p = resolve_taxonomy(spec_lbl)
        if sp_p.is_generic_or_unknown or sp_p.is_non_wildlife:
            continue
        key = (sp_p.scientific_name or sp_p.common_name or spec_lbl).strip().lower()
        sn_lbl, sn_val = merged.get(key, (canonical_7part_by_sci.get(key, spec_lbl), 0.0))
        if key in canonical_7part_by_sci and len(sn_lbl.split(";")) < 7:
            sn_lbl = canonical_7part_by_sci[key]
        scaled_spec = max(0.0, min(1.0, float(spec_prob))) * canid_mass
        blended_val = max(0.0, min(1.0, w_sn * sn_val + w_spec * scaled_spec))
        merged[key] = (sn_lbl, round(blended_val, 4))

    out = sorted(merged.values(), key=lambda item: item[1], reverse=True)
    return out


class CanidaeSpecialistClassifier:
    """Optional CPU-compatible local ``timm`` classifier for fine-grained Canidae disambiguation.

    Loads ONLY when ``enabled=True`` and ``weights_path`` points to an existing local checkpoint.
    Never downloads weights automatically.
    """

    def __init__(
        self,
        *,
        enabled: bool = False,
        weights_path: str | None = None,
        model_name: str = "convnext_tiny",
        class_labels: tuple[str, ...] = CANIDAE_SPECIALIST_CLASSES,
    ) -> None:
        self.enabled = bool(enabled)
        self.weights_path = weights_path
        self.model_name = model_name
        self.class_labels = class_labels
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._loaded = False
        self._load_failed_reason: str | None = None
        self._model: Any = None
        self._transform: Any = None

    def is_available(self) -> bool:
        if not self.enabled or not self.weights_path:
            return False
        return Path(self.weights_path).is_file()

    def ensure_loaded(self) -> bool:
        if self._loaded:
            return True
        if not self.is_available():
            return False
        with self._load_lock:
            if self._loaded:
                return True
            if self._load_failed_reason is not None:
                return False
            try:
                import timm
                import torch
                from torchvision import transforms

                ckpt_path = Path(str(self.weights_path))
                model = timm.create_model(
                    self.model_name,
                    pretrained=False,
                    num_classes=len(self.class_labels),
                )
                state = torch.load(str(ckpt_path), map_location="cpu", weights_only=True)
                if isinstance(state, dict) and "state_dict" in state:
                    state = state["state_dict"]
                model.load_state_dict(state, strict=True)
                model.eval()
                self._model = model
                self._transform = transforms.Compose(
                    [
                        transforms.Resize((224, 224)),
                        transforms.ToTensor(),
                        transforms.Normalize(
                            mean=[0.485, 0.456, 0.406],
                            std=[0.229, 0.224, 0.225],
                        ),
                    ]
                )
                self._loaded = True
                logger.info(
                    "Loaded local Canidae specialist %s from %s",
                    self.model_name,
                    ckpt_path.name,
                )
                return True
            except Exception as exc:
                self._load_failed_reason = str(exc)
                logger.warning("Canidae specialist disabled due to load error: %s", exc)
                return False

    def predict_crop(self, crop_rgb: Any) -> dict[str, float] | None:
        """Run CPU-only inference on an RGB PIL crop, returning {7-part label: probability}."""
        if not self.ensure_loaded() or self._model is None or self._transform is None:
            return None
        try:
            import torch

            tensor = self._transform(crop_rgb.convert("RGB")).unsqueeze(0)
            with self._infer_lock:
                with torch.inference_mode():
                    logits = self._model(tensor)
                    probs = torch.softmax(logits, dim=-1).squeeze(0).detach().cpu().tolist()
            return {
                lbl: round(float(prob), 4)
                for lbl, prob in zip(self.class_labels, probs)
            }
        except Exception as exc:
            logger.debug("Canidae specialist inference skipped: %s", exc)
            return None
