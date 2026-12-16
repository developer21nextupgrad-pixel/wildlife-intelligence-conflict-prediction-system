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
    angle: str | None = None  # front | side | rear | three_quarter
    raw_confidence: float | None = None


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
    expected_calibration_error: float = 0.0
    brier_score: float = 0.0
    mean_confidence_correct: float | None = None
    mean_confidence_incorrect: float | None = None
    genus_uncertain_rate: float = 0.0
    unknown_animal_rate: float = 0.0
    angle_breakdown: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_samples": self.total_samples,
            "species_accuracy": round(self.species_accuracy, 4),
            "taxonomic_ancestor_accuracy": round(self.taxonomic_ancestor_accuracy, 4),
            "macro_f1": round(self.macro_f1, 4),
            "weighted_f1": round(self.weighted_f1, 4),
            "uncertain_rate": round(self.uncertain_rate, 4),
            "unsupported_rate": round(self.unsupported_rate, 4),
            "genus_uncertain_rate": round(self.genus_uncertain_rate, 4),
            "unknown_animal_rate": round(self.unknown_animal_rate, 4),
            "expected_calibration_error": round(self.expected_calibration_error, 4),
            "brier_score": round(self.brier_score, 4),
            "mean_confidence_correct": (
                round(self.mean_confidence_correct, 4)
                if self.mean_confidence_correct is not None
                else None
            ),
            "mean_confidence_incorrect": (
                round(self.mean_confidence_incorrect, 4)
                if self.mean_confidence_incorrect is not None
                else None
            ),
            "per_species_metrics": {k: v.to_dict() for k, v in self.per_species_metrics.items()},
            "confusion_matrix": self.confusion_matrix,
            "condition_breakdown": self.condition_breakdown,
            "angle_breakdown": self.angle_breakdown,
        }


def compute_calibration_metrics(
    conf_correct_pairs: list[tuple[float, bool]],
    *,
    num_bins: int = 10,
) -> tuple[float, float]:
    """Compute ``(expected_calibration_error, brier_score)`` over ``(confidence, is_correct)`` pairs."""
    if not conf_correct_pairs:
        return (0.0, 0.0)
    n = len(conf_correct_pairs)
    bins: list[list[tuple[float, float]]] = [[] for _ in range(max(1, num_bins))]
    brier_sum = 0.0
    for conf, is_correct in conf_correct_pairs:
        p = max(0.0, min(1.0, float(conf)))
        y = 1.0 if is_correct else 0.0
        brier_sum += (p - y) ** 2
        idx = min(num_bins - 1, max(0, int(p * num_bins)))
        bins[idx].append((p, y))

    ece = 0.0
    for b in bins:
        if not b:
            continue
        avg_conf = sum(p for p, _y in b) / len(b)
        avg_acc = sum(y for _p, y in b) / len(b)
        ece += (len(b) / n) * abs(avg_acc - avg_conf)
    return (ece, brier_sum / n)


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
    """Evaluate identification outputs across global species, viewing angles, and environmental conditions."""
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
    genus_uncertain_count = 0
    unknown_animal_count = 0

    confusion: dict[str, dict[str, int]] = {}
    truth_counts: dict[str, int] = {}
    pred_counts: dict[str, int] = {}
    tp_counts: dict[str, int] = {}
    condition_buckets: dict[str, list[EvaluationSample]] = {}
    angle_buckets: dict[str, list[EvaluationSample]] = {}
    cal_pairs: list[tuple[float, bool]] = []
    correct_confs: list[float] = []
    incorrect_confs: list[float] = []

    for s in samples:
        truth_key = _canonical_eval_key(s.ground_truth_species)
        pred_key = _canonical_eval_key(s.predicted_label)

        truth_counts[truth_key] = truth_counts.get(truth_key, 0) + 1
        pred_counts[pred_key] = pred_counts.get(pred_key, 0) + 1
        row = confusion.setdefault(truth_key, {})
        row[pred_key] = row.get(pred_key, 0) + 1

        is_exact = truth_key == pred_key
        if is_exact:
            exact_matches += 1
            tp_counts[truth_key] = tp_counts.get(truth_key, 0) + 1

        if s.classification_confidence is not None:
            c_val = max(0.0, min(1.0, float(s.classification_confidence)))
            cal_pairs.append((c_val, is_exact))
            if is_exact:
                correct_confs.append(c_val)
            else:
                incorrect_confs.append(c_val)

        if is_exact or _is_valid_taxonomic_ancestor(s.ground_truth_species, s.predicted_label):
            ancestor_matches += 1

        if s.needs_review or s.classification_status in {
            "genus_uncertain",
            "family_fallback",
            "needs_review",
            "unknown",
        }:
            uncertain_count += 1

        if s.classification_status == "genus_uncertain" or s.taxonomic_rank == "genus":
            genus_uncertain_count += 1

        if s.classification_status == "unknown" or pred_key == "Unknown / Uncertain":
            unsupported_count += 1
            unknown_animal_count += 1

        condition_buckets.setdefault(s.condition, []).append(s)
        if s.angle:
            angle_buckets.setdefault(s.angle, []).append(s)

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

    def _summarize_slice(items: list[EvaluationSample]) -> dict[str, Any]:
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
        return {
            "samples": n,
            "species_accuracy": round(c_exact / n, 4),
            "taxonomic_ancestor_accuracy": round(c_anc / n, 4),
            "uncertain_rate": round(c_unc / n, 4),
        }

    condition_breakdown = {
        cond: _summarize_slice(items) for cond, items in sorted(condition_buckets.items())
    }
    angle_breakdown = {
        ang: _summarize_slice(items) for ang, items in sorted(angle_buckets.items())
    }
    ece, brier = compute_calibration_metrics(cal_pairs)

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
        expected_calibration_error=ece,
        brier_score=brier,
        mean_confidence_correct=(
            sum(correct_confs) / len(correct_confs) if correct_confs else None
        ),
        mean_confidence_incorrect=(
            sum(incorrect_confs) / len(incorrect_confs) if incorrect_confs else None
        ),
        genus_uncertain_rate=genus_uncertain_count / total,
        unknown_animal_rate=unknown_animal_count / total,
        angle_breakdown=angle_breakdown,
    )
