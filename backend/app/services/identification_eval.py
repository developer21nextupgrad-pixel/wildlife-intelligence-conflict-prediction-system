"""Systematic Fine-Grained Wildlife Identification Evaluation Framework.

Computes scientifically honest accuracy, per-species precision/recall/F1, confusion matrix,
genus/family rollup accuracy, uncertain/unsupported rates, and condition-sliced metrics
across camera-trap / video conditions (daylight, night_ir, low_res, occluded, multi_animal,
visually_similar) without fabricating any runtime benchmarks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.services.taxonomy_service import resolve_taxonomy


@dataclass(frozen=True)
class EvaluationSample:
    sample_id: str
    ground_truth_species: str  # canonical common or scientific name
    predicted_label: str
    classification_confidence: float | None
    taxonomic_rank: str
    classification_status: str
    condition: str = "daylight"  # daylight | night_ir | low_res | occluded | multi_animal | visually_similar
    needs_review: bool = False


@dataclass
class PrecisionRecallF1:
    label: str
    support: int
    predicted_count: int
    true_positives: int
    precision: float
    recall: float
    f1: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "support": self.support,
            "predicted_count": self.predicted_count,
            "true_positives": self.true_positives,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
        }


@dataclass
class IdentificationEvaluationReport:
    total_samples: int
    species_accuracy: float
    taxonomic_ancestor_accuracy: float  # true if exact species match OR honest correct genus/family ancestor
    macro_f1: float
    weighted_f1: float
    uncertain_rate: float
    unsupported_rate: float
    per_species_metrics: dict[str, PrecisionRecallF1] = field(default_factory=dict)
    confusion_matrix: dict[str, dict[str, int]] = field(default_factory=dict)
    condition_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_samples": self.total_samples,
            "species_accuracy": round(self.species_accuracy, 4),
            "taxonomic_ancestor_accuracy": round(self.taxonomic_ancestor_accuracy, 4),
            "macro_f1": round(self.macro_f1, 4),
            "weighted_f1": round(self.weighted_f1, 4),
            "uncertain_rate": round(self.uncertain_rate, 4),
            "unsupported_rate": round(self.unsupported_rate, 4),
            "per_species_metrics": {k: v.to_dict() for k, v in self.per_species_metrics.items()},
            "confusion_matrix": self.confusion_matrix,
            "condition_breakdown": self.condition_breakdown,
        }


def _canonical_eval_key(label: str) -> str:
    parsed = resolve_taxonomy(label)
    if parsed.is_generic_or_unknown:
        return "Unknown / Uncertain"
    return parsed.scientific_name or parsed.common_name or label


def _is_valid_taxonomic_ancestor(truth_label: str, pred_label: str) -> bool:
    t_parsed = resolve_taxonomy(truth_label)
    p_parsed = resolve_taxonomy(pred_label)
    if t_parsed.is_generic_or_unknown or p_parsed.is_generic_or_unknown:
        return False
    t_sci = (t_parsed.scientific_name or t_parsed.common_name or "").lower()
    p_sci = (p_parsed.scientific_name or p_parsed.common_name or "").lower()
    if t_sci and p_sci and t_sci == p_sci:
        return True
    if p_parsed.taxonomic_rank == "genus" and p_parsed.genus_name and t_parsed.genus_name:
        return p_parsed.genus_name.lower() == t_parsed.genus_name.lower()
    if p_parsed.taxonomic_rank == "family" and p_parsed.family_name and t_parsed.family_name:
        return p_parsed.family_name.lower() == t_parsed.family_name.lower()
    if p_parsed.taxonomic_rank == "order" and p_parsed.order_name and t_parsed.order_name:
        return p_parsed.order_name.lower() == t_parsed.order_name.lower()
    return False


def evaluate_identification_results(
    samples: list[EvaluationSample],
) -> IdentificationEvaluationReport:
    """Evaluate identification outputs across global species and environmental conditions."""
    if not samples:
        return IdentificationEvaluationReport(
            total_samples=0,
            species_accuracy=0.0,
            taxonomic_ancestor_accuracy=0.0,
            macro_f1=0.0,
            weighted_f1=0.0,
            uncertain_rate=0.0,
            unsupported_rate=0.0,
        )

    total = len(samples)
    exact_matches = 0
    ancestor_matches = 0
    uncertain_count = 0
    unsupported_count = 0

    confusion: dict[str, dict[str, int]] = {}
    truth_counts: dict[str, int] = {}
    pred_counts: dict[str, int] = {}
    tp_counts: dict[str, int] = {}
    condition_buckets: dict[str, list[EvaluationSample]] = {}

    for s in samples:
        truth_key = _canonical_eval_key(s.ground_truth_species)
        pred_key = _canonical_eval_key(s.predicted_label)

        truth_counts[truth_key] = truth_counts.get(truth_key, 0) + 1
        pred_counts[pred_key] = pred_counts.get(pred_key, 0) + 1
        row = confusion.setdefault(truth_key, {})
        row[pred_key] = row.get(pred_key, 0) + 1

        if truth_key == pred_key:
            exact_matches += 1
            tp_counts[truth_key] = tp_counts.get(truth_key, 0) + 1

        if truth_key == pred_key or _is_valid_taxonomic_ancestor(s.ground_truth_species, s.predicted_label):
            ancestor_matches += 1

        if s.needs_review or s.classification_status in {
            "genus_uncertain",
            "family_fallback",
            "needs_review",
            "unknown",
        }:
            uncertain_count += 1

        if s.classification_status == "unknown" or pred_key == "Unknown / Uncertain":
            unsupported_count += 1

        condition_buckets.setdefault(s.condition, []).append(s)

    per_species: dict[str, PrecisionRecallF1] = {}
    for label, support in sorted(truth_counts.items()):
        tp = tp_counts.get(label, 0)
        p_cnt = pred_counts.get(label, 0)
        precision = tp / p_cnt if p_cnt > 0 else 0.0
        recall = tp / support if support > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
        per_species[label] = PrecisionRecallF1(
            label=label,
            support=support,
            predicted_count=p_cnt,
            true_positives=tp,
            precision=precision,
            recall=recall,
            f1=f1,
        )

    macro_f1 = (
        sum(m.f1 for m in per_species.values()) / len(per_species)
        if per_species
        else 0.0
    )
    weighted_f1 = (
        sum(m.f1 * m.support for m in per_species.values()) / total
        if total > 0
        else 0.0
    )

    condition_breakdown: dict[str, dict[str, Any]] = {}
    for cond, items in sorted(condition_buckets.items()):
        n = len(items)
        c_exact = sum(
            1
            for it in items
            if _canonical_eval_key(it.ground_truth_species) == _canonical_eval_key(it.predicted_label)
        )
        c_anc = sum(
            1
            for it in items
            if _is_valid_taxonomic_ancestor(it.ground_truth_species, it.predicted_label)
        )
        c_unc = sum(
            1
            for it in items
            if it.needs_review
            or it.classification_status in {"genus_uncertain", "family_fallback", "needs_review", "unknown"}
        )
        condition_breakdown[cond] = {
            "samples": n,
            "species_accuracy": round(c_exact / n, 4),
            "taxonomic_ancestor_accuracy": round(c_anc / n, 4),
            "uncertain_rate": round(c_unc / n, 4),
        }

    return IdentificationEvaluationReport(
        total_samples=total,
        species_accuracy=exact_matches / total,
        taxonomic_ancestor_accuracy=ancestor_matches / total,
        macro_f1=macro_f1,
        weighted_f1=weighted_f1,
        uncertain_rate=uncertain_count / total,
        unsupported_rate=unsupported_count / total,
        per_species_metrics=per_species,
        confusion_matrix=confusion,
        condition_breakdown=condition_breakdown,
    )
