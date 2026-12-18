"""Pure-Python helpers for reconciling ByteTrack consensus onto events and Re-ID calls.

Kept free of heavy runtime imports (cv2, numpy, sqlalchemy) so both runtime workers
and lightweight unit tests can execute the exact production reconciliation logic.
"""

from __future__ import annotations

from typing import Any, Mapping


def is_unknown_taxon_summary(
    *,
    species_label: str | None,
    taxonomic_rank: str | None = None,
    classification_status: str | None = None,
) -> bool:
    """Returns True when the track or frame resolved to an Unknown taxon state."""
    label_norm = str(species_label or "").strip().lower()
    rank_norm = str(taxonomic_rank or "").strip().lower()
    status_norm = str(classification_status or "").strip().lower()
    return (
        rank_norm == "unknown"
        or status_norm == "unknown"
        or label_norm.startswith("unknown")
    )


def resolve_track_reid_species_fields(track: Mapping[str, Any]) -> tuple[str, str | None]:
    """Resolves safe ``(species_label, scientific_name)`` inputs for Unified Re-ID.

    When a track's consensus is ``Unknown / Needs Review`` or ``Unknown Animal``,
    ``track['common_name']`` may still retain an unconfirmed low-confidence top candidate
    for review display. Re-ID must NOT adopt that rejected species name as an identity
    bucket; it must receive the Unknown label and ``scientific_name=None``.
    """
    raw_label = str(track.get("species_label") or "").strip()
    if is_unknown_taxon_summary(
        species_label=raw_label,
        taxonomic_rank=track.get("taxonomic_rank"),
        classification_status=track.get("classification_status"),
    ):
        return (raw_label or "Unknown / Needs Review", None)

    resolved_label = str(
        track.get("common_name") or raw_label or "Unknown Wildlife"
    ).strip()
    raw_sci = track.get("scientific_name")
    resolved_sci = str(raw_sci).strip() if isinstance(raw_sci, str) and raw_sci.strip() else None
    return (resolved_label, resolved_sci)


def reconcile_event_fields_with_track_consensus(
    *,
    ev_species_confidence: float,
    ev_classification_confidence: float | None,
    ev_needs_review: bool,
    ev_taxonomic_rank: str | None,
    ev_classification_status: str | None,
    ev_taxonomy_id: str | None,
    ev_taxonomic_hierarchy: dict[str, Any] | None,
    ev_original_prediction: str | None,
    ev_uncertainty_reason: str | None,
    ev_raw_confidence: float | None,
    ev_calibrated_confidence: float | None,
    ev_confidence_tier: str | None,
    summary_t: Mapping[str, Any],
) -> dict[str, Any]:
    """Synchronizes frame-level event metadata with its finalized ByteTrack consensus.

    Ensures persisted ``VideoDetectionEvent`` rows agree with both ``tracks_summary``
    and the rendered annotated video overlay (species label, taxonomy, needs_review,
    uncertainty_reason, species_confidence, and classification_confidence).
    """
    consensus_label = str(summary_t.get("species_label") or "Unknown / Needs Review")
    consensus_needs_review = bool(summary_t.get("needs_review", ev_needs_review))
    consensus_rank = summary_t.get("taxonomic_rank") or ev_taxonomic_rank
    consensus_status = summary_t.get("classification_status") or ev_classification_status

    taxonomy_id = (
        summary_t.get("taxonomy_id")
        if "taxonomy_id" in summary_t
        else ev_taxonomy_id
    )
    taxonomic_hierarchy = (
        summary_t.get("taxonomic_hierarchy")
        if "taxonomic_hierarchy" in summary_t
        else ev_taxonomic_hierarchy
    )

    if not consensus_needs_review:
        uncertainty_reason = summary_t.get("uncertainty_reason") or None
    else:
        uncertainty_reason = summary_t.get("uncertainty_reason") or ev_uncertainty_reason

    cal_conf_summary = summary_t.get("calibrated_confidence")
    cls_conf_summary = summary_t.get("classification_confidence")
    track_conf_summary = summary_t.get("track_confidence")

    if cal_conf_summary is not None:
        cal_val = float(cal_conf_summary)
        is_missing_score_unknown = (
            is_unknown_taxon_summary(
                species_label=consensus_label,
                taxonomic_rank=consensus_rank,
                classification_status=consensus_status,
            )
            and cal_val == 0.0
            and ev_classification_confidence is None
            and cls_conf_summary is None
        )
        reconciled_cls_conf = None if is_missing_score_unknown else cal_val
        reconciled_sp_conf = cal_val
    elif cls_conf_summary is not None:
        reconciled_cls_conf = float(cls_conf_summary)
        reconciled_sp_conf = (
            float(track_conf_summary)
            if track_conf_summary is not None
            else float(cls_conf_summary)
        )
    else:
        reconciled_cls_conf = ev_classification_confidence
        reconciled_sp_conf = (
            float(track_conf_summary)
            if track_conf_summary is not None
            else ev_species_confidence
        )

    return {
        "species_label": consensus_label,
        "common_name": summary_t.get("common_name"),
        "scientific_name": summary_t.get("scientific_name"),
        "species_confidence": reconciled_sp_conf,
        "classification_confidence": reconciled_cls_conf,
        "needs_review": consensus_needs_review,
        "taxonomic_rank": consensus_rank,
        "classification_status": consensus_status,
        "taxonomy_id": taxonomy_id,
        "taxonomic_hierarchy": taxonomic_hierarchy,
        "original_prediction": summary_t.get("original_prediction") or ev_original_prediction,
        "uncertainty_reason": uncertainty_reason,
        "raw_confidence": summary_t.get("raw_confidence", ev_raw_confidence),
        "calibrated_confidence": summary_t.get(
            "calibrated_confidence", ev_calibrated_confidence
        ),
        "confidence_tier": summary_t.get("confidence_tier") or ev_confidence_tier,
    }
