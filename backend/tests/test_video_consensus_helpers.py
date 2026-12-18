"""Pure-Python unit tests for video consensus event and Re-ID label reconciliation."""

from __future__ import annotations

import unittest

from app.services.video_consensus_helpers import (
    reconcile_event_fields_with_track_consensus,
    resolve_track_reid_species_fields,
)


class VideoConsensusHelpersTests(unittest.TestCase):
    def test_reid_species_fields_do_not_leak_rejected_common_name_on_unknown_track(self) -> None:
        track = {
            "track_id": 2,
            "species_label": "Unknown / Needs Review",
            "common_name": "Red Fox",
            "scientific_name": "Vulpes vulpes",
            "taxonomic_rank": "species",
            "classification_status": "needs_review",
        }
        sp_label, sci_name = resolve_track_reid_species_fields(track)
        self.assertEqual(sp_label, "Unknown / Needs Review")
        self.assertIsNone(sci_name)

        track_rank_unk = {
            "track_id": 3,
            "species_label": "Unknown Animal",
            "common_name": "Dhole",
            "scientific_name": "Cuon alpinus",
            "taxonomic_rank": "unknown",
            "classification_status": "unknown",
        }
        sp2, sci2 = resolve_track_reid_species_fields(track_rank_unk)
        self.assertEqual(sp2, "Unknown Animal")
        self.assertIsNone(sci2)

    def test_reid_species_fields_preserve_confirmed_species_and_genus_rollups(self) -> None:
        track = {
            "track_id": 1,
            "species_label": "Red Fox",
            "common_name": "Red Fox",
            "scientific_name": "Vulpes vulpes",
            "taxonomic_rank": "species",
            "classification_status": "species_confirmed",
        }
        sp_label, sci_name = resolve_track_reid_species_fields(track)
        self.assertEqual(sp_label, "Red Fox")
        self.assertEqual(sci_name, "Vulpes vulpes")

    def test_reconcile_event_syncs_stale_frame_confidence_and_clears_stale_uncertainty(self) -> None:
        summary_t = {
            "species_label": "Red Fox",
            "common_name": "Red Fox",
            "scientific_name": "Vulpes vulpes",
            "needs_review": False,
            "taxonomic_rank": "species",
            "classification_status": "species_confirmed",
            "taxonomy_id": "spn:vulpes_vulpes",
            "taxonomic_hierarchy": {"genus": "Vulpes", "species": "Vulpes vulpes"},
            "original_prediction": "Red Fox",
            "uncertainty_reason": None,
            "raw_confidence": 0.86,
            "calibrated_confidence": 0.84,
            "classification_confidence": 0.84,
            "track_confidence": 0.84,
            "confidence_tier": "high",
        }
        reconciled = reconcile_event_fields_with_track_consensus(
            ev_species_confidence=0.22,
            ev_classification_confidence=None,
            ev_needs_review=True,
            ev_taxonomic_rank="unknown",
            ev_classification_status="unknown",
            ev_taxonomy_id=None,
            ev_taxonomic_hierarchy={},
            ev_original_prediction="Kit Fox",
            ev_uncertainty_reason="insufficient_visual_evidence",
            ev_raw_confidence=0.22,
            ev_calibrated_confidence=0.22,
            ev_confidence_tier="insufficient",
            summary_t=summary_t,
        )
        self.assertEqual(reconciled["species_label"], "Red Fox")
        self.assertFalse(reconciled["needs_review"])
        self.assertIsNone(reconciled["uncertainty_reason"])
        self.assertAlmostEqual(reconciled["species_confidence"], 0.84)
        self.assertAlmostEqual(reconciled["classification_confidence"], 0.84)
        self.assertAlmostEqual(reconciled["calibrated_confidence"], 0.84)
        self.assertEqual(reconciled["taxonomy_id"], "spn:vulpes_vulpes")

    def test_reconcile_event_preserves_none_classifier_score_when_unknown_missing_score(self) -> None:
        summary_t = {
            "species_label": "Unknown / Needs Review",
            "common_name": None,
            "scientific_name": None,
            "needs_review": True,
            "taxonomic_rank": "unknown",
            "classification_status": "unknown",
            "taxonomy_id": None,
            "taxonomic_hierarchy": {},
            "uncertainty_reason": "classifier_score_missing",
            "raw_confidence": None,
            "calibrated_confidence": 0.0,
            "classification_confidence": None,
            "track_confidence": 0.0,
            "confidence_tier": "insufficient",
        }
        reconciled = reconcile_event_fields_with_track_consensus(
            ev_species_confidence=0.0,
            ev_classification_confidence=None,
            ev_needs_review=True,
            ev_taxonomic_rank="unknown",
            ev_classification_status="unknown",
            ev_taxonomy_id="stale:id",
            ev_taxonomic_hierarchy={"species": "Stale"},
            ev_original_prediction=None,
            ev_uncertainty_reason="classifier_score_missing",
            ev_raw_confidence=None,
            ev_calibrated_confidence=0.0,
            ev_confidence_tier="insufficient",
            summary_t=summary_t,
        )
        self.assertIsNone(reconciled["classification_confidence"])
        self.assertEqual(reconciled["species_confidence"], 0.0)
        self.assertIsNone(reconciled["taxonomy_id"])
        self.assertEqual(reconciled["taxonomic_hierarchy"], {})


if __name__ == "__main__":
    unittest.main()
