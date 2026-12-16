"""Pure-Python unit tests for universal fine-grained wildlife taxonomy, confidence separation,
crop quality assessment, bounded regional biodiversity tie-breaking, and ByteTrack track aggregation.

Runnable without external ML packages or database dependencies:
    PYTHONPATH=backend python3 -m unittest -v backend/tests/test_fine_grained_taxonomy_unit.py
"""

from __future__ import annotations

import unittest

from app.services.classification_confidence import (
    CLASSIFICATION_STATUS_FAMILY_FALLBACK,
    CLASSIFICATION_STATUS_GENUS_UNCERTAIN,
    CLASSIFICATION_STATUS_NEEDS_REVIEW,
    CLASSIFICATION_STATUS_NON_WILDLIFE,
    CLASSIFICATION_STATUS_SPECIES_CONFIRMED,
    CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED,
    CLASSIFICATION_STATUS_UNKNOWN,
    TrackClassificationObservation,
    aggregate_track_taxonomy,
    classify_with_hierarchy,
    compute_context_padded_bbox,
    evaluate_crop_quality,
)
from app.services.regional_biodiversity import (
    MAX_BOUNDED_PRIOR_DELTA,
    apply_bounded_regional_context,
)
from app.services.taxonomy_service import (
    canonical_species_display_universal,
    list_reference_taxa,
    lowest_common_ancestor_taxon,
    normalize_species_family_universal,
    resolve_taxonomy,
)


class UniversalTaxonomyTests(unittest.TestCase):
    def test_parses_7part_speciesnet_labels_globally_across_clades(self) -> None:
        cases = [
            (
                "uuid-tiger;mammalia;carnivora;felidae;panthera;tigris;tiger",
                "Tiger",
                "Panthera tigris",
                "species",
            ),
            (
                "uuid-snow;mammalia;carnivora;felidae;panthera;uncia;snow leopard",
                "Snow Leopard",
                "Panthera uncia",
                "species",
            ),
            (
                "uuid-leopard;mammalia;carnivora;felidae;panthera;pardus;leopard",
                "Leopard",
                "Panthera pardus",
                "species",
            ),
            (
                "uuid-clouded;mammalia;carnivora;felidae;neofelis;nebulosa;clouded leopard",
                "Clouded Leopard",
                "Neofelis nebulosa",
                "species",
            ),
            (
                "uuid-wolf;mammalia;carnivora;canidae;canis;lupus;gray wolf",
                "Gray Wolf",
                "Canis lupus",
                "species",
            ),
            (
                "uuid-dog;mammalia;carnivora;canidae;canis;lupus familiaris;domestic dog",
                "Domestic Dog",
                "Canis lupus familiaris",
                "subspecies",
            ),
            (
                "uuid-jackal;mammalia;carnivora;canidae;canis;aureus;golden jackal",
                "Golden Jackal",
                "Canis aureus",
                "species",
            ),
            (
                "uuid-dhole;mammalia;carnivora;canidae;cuon;alpinus;dhole",
                "Dhole",
                "Cuon alpinus",
                "species",
            ),
            (
                "uuid-ele-as;mammalia;proboscidea;elephantidae;elephas;maximus;asian elephant",
                "Asian Elephant",
                "Elephas maximus",
                "species",
            ),
            (
                "uuid-ele-af;mammalia;proboscidea;elephantidae;loxodonta;africana;african savanna elephant",
                "African Savanna Elephant",
                "Loxodonta africana",
                "species",
            ),
            (
                "uuid-sloth;mammalia;carnivora;ursidae;melursus;ursinus;sloth bear",
                "Sloth Bear",
                "Melursus ursinus",
                "species",
            ),
            (
                "uuid-sambar;mammalia;artiodactyla;cervidae;rusa;unicolor;sambar deer",
                "Sambar Deer",
                "Rusa unicolor",
                "species",
            ),
            (
                "uuid-chital;mammalia;artiodactyla;cervidae;axis;axis;spotted deer",
                "Spotted Deer",
                "Axis axis",
                "species",
            ),
            (
                "uuid-rhino;mammalia;perissodactyla;rhinocerotidae;rhinoceros;unicornis;indian rhinoceros",
                "Indian Rhinoceros",
                "Rhinoceros unicornis",
                "species",
            ),
            (
                "uuid-boar;mammalia;artiodactyla;suidae;sus;scrofa;wild boar",
                "Wild Boar",
                "Sus scrofa",
                "species",
            ),
            (
                "uuid-langur;mammalia;primates;cercopithecidae;semnopithecus;entellus;hanuman langur",
                "Hanuman Langur",
                "Semnopithecus entellus",
                "species",
            ),
            (
                "uuid-peafowl;aves;galliformes;phasianidae;pavo;cristatus;indian peafowl",
                "Indian Peafowl",
                "Pavo cristatus",
                "species",
            ),
            (
                "uuid-mugger;reptilia;crocodilia;crocodylidae;crocodylus;palustris;mugger crocodile",
                "Mugger Crocodile",
                "Crocodylus palustris",
                "species",
            ),
        ]
        for raw_label, exp_common, exp_sci, exp_rank in cases:
            with self.subTest(raw_label=raw_label):
                res = resolve_taxonomy(raw_label)
                self.assertEqual(res.common_name, exp_common)
                self.assertEqual(res.scientific_name, exp_sci)
                self.assertEqual(res.taxonomic_rank, exp_rank)
                self.assertFalse(res.is_generic_or_unknown)
                self.assertFalse(res.is_non_wildlife)

    def test_distinguishes_related_species_never_collapsing_taxonomic_boundaries(self) -> None:
        canids = {
            normalize_species_family_universal("Gray Wolf")[0],
            normalize_species_family_universal("Domestic Dog")[0],
            normalize_species_family_universal("Golden Jackal")[0],
            normalize_species_family_universal("Dhole")[0],
        }
        self.assertEqual(len(canids), 4)
        self.assertNotEqual(
            canonical_species_display_universal("Asian Elephant"),
            canonical_species_display_universal("African Savanna Elephant"),
        )
        self.assertNotEqual(
            normalize_species_family_universal("Sambar Deer")[0],
            normalize_species_family_universal("Spotted Deer")[0],
        )
        self.assertNotEqual(
            normalize_species_family_universal("Snow Leopard")[0],
            normalize_species_family_universal("Leopard")[0],
        )

    def test_handles_non_wildlife_and_unknown_blank_inputs(self) -> None:
        human = resolve_taxonomy("human;mammalia;primates;hominidae;homo;sapiens;human")
        self.assertTrue(human.is_non_wildlife)
        vehicle = resolve_taxonomy("vehicle;;;;;;vehicle")
        self.assertTrue(vehicle.is_non_wildlife)

        blank = resolve_taxonomy("blank")
        self.assertTrue(blank.is_generic_or_unknown)
        self.assertEqual(blank.taxonomic_rank, "unknown")

    def test_lca_rolls_up_honestly_within_genus_and_family(self) -> None:
        wolf = resolve_taxonomy("Canis lupus")
        jackal = resolve_taxonomy("Canis aureus")
        rank, common, sci = lowest_common_ancestor_taxon([wolf, jackal])
        self.assertEqual(rank, "genus")
        self.assertEqual(sci, "Canis")
        self.assertIn("Canis", common or "")

        leopard = resolve_taxonomy("Panthera pardus")
        clouded = resolve_taxonomy("Neofelis nebulosa")
        f_rank, f_common, f_sci = lowest_common_ancestor_taxon([leopard, clouded])
        self.assertEqual(f_rank, "family")
        self.assertEqual(f_sci, "Felidae")
        self.assertIn("Felidae", f_common or "")

    def test_reference_taxa_registry_covers_global_wildlife(self) -> None:
        taxa = list_reference_taxa()
        sci_names = {t["scientific_name"] for t in taxa}
        self.assertGreaterEqual(len(taxa), 20)
        for expected in (
            "Elephas maximus",
            "Loxodonta africana",
            "Panthera tigris",
            "Panthera uncia",
            "Canis lupus",
            "Canis lupus familiaris",
            "Cuon alpinus",
            "Rusa unicolor",
            "Axis axis",
            "Pavo cristatus",
            "Crocodylus palustris",
        ):
            self.assertIn(expected, sci_names)


class ConfidenceSeparationAndHierarchyTests(unittest.TestCase):
    def test_never_copies_detector_confidence_when_classifier_score_missing(self) -> None:
        decision = classify_with_hierarchy(
            detector_confidence=0.94,
            ensemble_raw_label=None,
            ensemble_score=None,
            prediction_source="detector",
            raw_candidates=[],
        )
        self.assertAlmostEqual(decision.detector_confidence, 0.94, places=4)
        self.assertIsNone(decision.classification_confidence)
        self.assertEqual(decision.species_confidence, 0.0)
        self.assertEqual(decision.classification_status, CLASSIFICATION_STATUS_UNKNOWN)
        self.assertTrue(decision.needs_review)
        self.assertEqual(decision.species_label, "Unknown / Needs Review")

    def test_canid_ambiguity_rolls_up_to_genus_preserving_original_prediction(self) -> None:
        crop_q = evaluate_crop_quality(
            xmin=0.2,
            ymin=0.2,
            width=0.45,
            height=0.5,
            image_width=1280,
            image_height=720,
            blur_score=110.0,
        )
        decision = classify_with_hierarchy(
            detector_confidence=0.93,
            ensemble_raw_label="uuid-wolf;mammalia;carnivora;canidae;canis;lupus;gray wolf",
            ensemble_score=0.51,
            prediction_source="classifier+geofence_rollup",
            raw_candidates=[
                ("uuid-wolf;mammalia;carnivora;canidae;canis;lupus;gray wolf", 0.51),
                ("uuid-jackal;mammalia;carnivora;canidae;canis;aureus;golden jackal", 0.46),
            ],
            crop_quality=crop_q,
        )
        self.assertEqual(decision.classification_status, CLASSIFICATION_STATUS_GENUS_UNCERTAIN)
        self.assertEqual(decision.taxonomic_rank, "genus")
        self.assertEqual(decision.scientific_name, "Canis")
        self.assertEqual(decision.original_prediction, "Gray Wolf")
        self.assertAlmostEqual(decision.original_prediction_confidence or 0.0, 0.51, places=4)
        self.assertTrue(decision.needs_review)
        self.assertIn("rolled_up_to_genus", decision.uncertainty_reason or "")

        wolf_vs_dog = classify_with_hierarchy(
            detector_confidence=0.92,
            ensemble_raw_label="uuid-wolf;mammalia;carnivora;canidae;canis;lupus;gray wolf",
            ensemble_score=0.51,
            prediction_source="classifier+geofence_rollup",
            raw_candidates=[
                ("uuid-wolf;mammalia;carnivora;canidae;canis;lupus;gray wolf", 0.51),
                ("uuid-dog;mammalia;carnivora;canidae;canis;lupus familiaris;domestic dog", 0.46),
            ],
            crop_quality=crop_q,
        )
        self.assertEqual(wolf_vs_dog.classification_status, CLASSIFICATION_STATUS_NEEDS_REVIEW)
        self.assertTrue(wolf_vs_dog.needs_review)
        self.assertEqual(wolf_vs_dog.original_prediction, "Gray Wolf")

    def test_cross_genus_felid_tie_rolls_up_to_family(self) -> None:
        decision = classify_with_hierarchy(
            detector_confidence=0.91,
            ensemble_raw_label="uuid-l;mammalia;carnivora;felidae;panthera;pardus;leopard",
            ensemble_score=0.52,
            raw_candidates=[
                ("uuid-l;mammalia;carnivora;felidae;panthera;pardus;leopard", 0.52),
                ("uuid-cl;mammalia;carnivora;felidae;neofelis;nebulosa;clouded leopard", 0.47),
            ],
        )
        self.assertEqual(decision.classification_status, CLASSIFICATION_STATUS_FAMILY_FALLBACK)
        self.assertEqual(decision.taxonomic_rank, "family")
        self.assertEqual(decision.scientific_name, "Felidae")
        self.assertTrue(decision.needs_review)

    def test_confirms_subspecies_only_above_high_threshold_and_clean_crop(self) -> None:
        good_crop = evaluate_crop_quality(
            xmin=0.15, ymin=0.15, width=0.5, height=0.5, image_width=1280, image_height=720, blur_score=140.0
        )
        confirmed = classify_with_hierarchy(
            detector_confidence=0.96,
            ensemble_raw_label="uuid-dog;mammalia;carnivora;canidae;canis;lupus familiaris;domestic dog",
            ensemble_score=0.88,
            raw_candidates=[
                ("uuid-dog;mammalia;carnivora;canidae;canis;lupus familiaris;domestic dog", 0.88),
            ],
            crop_quality=good_crop,
        )
        self.assertEqual(confirmed.classification_status, CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED)
        self.assertEqual(confirmed.taxonomic_rank, "subspecies")
        self.assertFalse(confirmed.needs_review)

        confirmed_sp = classify_with_hierarchy(
            detector_confidence=0.96,
            ensemble_raw_label="uuid-tig;mammalia;carnivora;felidae;panthera;tigris;tiger",
            ensemble_score=0.91,
            raw_candidates=[("uuid-tig;mammalia;carnivora;felidae;panthera;tigris;tiger", 0.91)],
            crop_quality=good_crop,
        )
        self.assertEqual(confirmed_sp.classification_status, CLASSIFICATION_STATUS_SPECIES_CONFIRMED)
        self.assertEqual(confirmed_sp.taxonomic_rank, "species")
        self.assertFalse(confirmed_sp.needs_review)

    def test_non_wildlife_classified_explicitly(self) -> None:
        res = classify_with_hierarchy(
            detector_confidence=0.95,
            ensemble_raw_label="human;mammalia;primates;hominidae;homo;sapiens;human",
            ensemble_score=0.92,
            raw_candidates=[("human;mammalia;primates;hominidae;homo;sapiens;human", 0.92)],
        )
        self.assertEqual(res.classification_status, CLASSIFICATION_STATUS_NON_WILDLIFE)

    def test_crop_quality_penalizes_small_blurry_edge_clipped_crops_and_padding_clamps(self) -> None:
        degraded = evaluate_crop_quality(
            xmin=0.0,
            ymin=0.0,
            width=0.02,
            height=0.02,
            image_width=1000,
            image_height=1000,
            blur_score=12.0,
            brightness_mean=18.0,
            contrast_std=10.0,
        )
        self.assertTrue(degraded.edge_clipped)
        self.assertTrue(degraded.is_low_resolution)
        self.assertTrue(degraded.is_blurry)
        self.assertTrue(degraded.is_low_light)
        self.assertLess(degraded.quality_score, 0.30)

        padded = compute_context_padded_bbox([0.01, 0.01, 0.99, 0.99], pad_ratio=0.1)
        self.assertGreaterEqual(padded[0], 0.0)
        self.assertGreaterEqual(padded[1], 0.0)
        self.assertLessEqual(padded[0] + padded[2], 1.0001)
        self.assertLessEqual(padded[1] + padded[3], 1.0001)


class BoundedRegionalPriorTests(unittest.TestCase):
    def test_breaks_close_elephant_tie_in_india_without_inflating_raw_score(self) -> None:
        cands = [
            ("uuid-af;mammalia;proboscidea;elephantidae;loxodonta;africana;african savanna elephant", 0.49),
            ("uuid-as;mammalia;proboscidea;elephantidae;elephas;maximus;asian elephant", 0.47),
        ]
        res = apply_bounded_regional_context(
            cands,
            country_code="IND",
            admin1_region="Karnataka",
            forest_range="Bandipur Range",
        )
        self.assertTrue(res.regional_context["prior_applied"])
        top_lbl, top_raw_score = res.candidates[0]
        self.assertIn("elephas", top_lbl)
        # Raw visual score must never be inflated above 0.47
        self.assertAlmostEqual(top_raw_score, 0.47, places=4)
        self.assertLessEqual(MAX_BOUNDED_PRIOR_DELTA, 0.05)

    def test_never_overrides_clear_visual_margin(self) -> None:
        cands = [
            ("uuid-af;mammalia;proboscidea;elephantidae;loxodonta;africana;african savanna elephant", 0.89),
            ("uuid-as;mammalia;proboscidea;elephantidae;elephas;maximus;asian elephant", 0.35),
        ]
        res = apply_bounded_regional_context(cands, country_code="IND", admin1_region="Karnataka")
        self.assertFalse(res.regional_context["prior_applied"])
        self.assertIn("loxodonta", res.candidates[0][0])


class TrackAggregationTests(unittest.TestCase):
    def test_quality_weighting_prefers_sharp_species_frames_over_blurry_frames(self) -> None:
        obs = [
            TrackClassificationObservation(
                frame_index=0,
                timestamp_seconds=0.0,
                species_label="Unknown / Needs Review",
                taxonomic_rank="unknown",
                detector_confidence=0.88,
                classification_confidence=None,
                species_confidence=0.0,
                crop_quality_score=0.22,
                needs_review=True,
            ),
            TrackClassificationObservation(
                frame_index=2,
                timestamp_seconds=1.0,
                species_label="Domestic Dog",
                common_name="Domestic Dog",
                scientific_name="Canis lupus familiaris",
                taxonomic_rank="subspecies",
                detector_confidence=0.72,
                classification_confidence=0.51,
                species_confidence=0.51,
                crop_quality_score=0.25,
                needs_review=True,
            ),
            TrackClassificationObservation(
                frame_index=4,
                timestamp_seconds=2.0,
                species_label="Snow Leopard",
                common_name="Snow Leopard",
                scientific_name="Panthera uncia",
                taxonomic_rank="species",
                detector_confidence=0.95,
                classification_confidence=0.91,
                species_confidence=0.91,
                crop_quality_score=0.96,
                needs_review=False,
            ),
            TrackClassificationObservation(
                frame_index=6,
                timestamp_seconds=3.0,
                species_label="Snow Leopard",
                common_name="Snow Leopard",
                scientific_name="Panthera uncia",
                taxonomic_rank="species",
                detector_confidence=0.94,
                classification_confidence=0.89,
                species_confidence=0.89,
                crop_quality_score=0.94,
                needs_review=False,
            ),
        ]
        consensus = aggregate_track_taxonomy(obs)
        self.assertEqual(consensus.species_label, "Snow Leopard")
        self.assertEqual(consensus.scientific_name, "Panthera uncia")
        self.assertEqual(consensus.classification_status, CLASSIFICATION_STATUS_SPECIES_CONFIRMED)
        self.assertFalse(consensus.needs_review)

    def test_tight_track_competition_rolls_up_to_genus_honestly(self) -> None:
        obs = [
            TrackClassificationObservation(
                frame_index=0,
                timestamp_seconds=0.0,
                species_label="Gray Wolf",
                common_name="Gray Wolf",
                scientific_name="Canis lupus",
                taxonomic_rank="species",
                detector_confidence=0.91,
                classification_confidence=0.74,
                species_confidence=0.74,
                crop_quality_score=0.85,
                needs_review=False,
            ),
            TrackClassificationObservation(
                frame_index=2,
                timestamp_seconds=1.0,
                species_label="Golden Jackal",
                common_name="Golden Jackal",
                scientific_name="Canis aureus",
                taxonomic_rank="species",
                detector_confidence=0.90,
                classification_confidence=0.72,
                species_confidence=0.72,
                crop_quality_score=0.84,
                needs_review=False,
            ),
        ]
        consensus = aggregate_track_taxonomy(obs)
        self.assertEqual(consensus.taxonomic_rank, "genus")
        self.assertEqual(consensus.scientific_name, "Canis")
        self.assertEqual(consensus.classification_status, CLASSIFICATION_STATUS_GENUS_UNCERTAIN)
        self.assertTrue(consensus.needs_review)


if __name__ == "__main__":
    unittest.main()
