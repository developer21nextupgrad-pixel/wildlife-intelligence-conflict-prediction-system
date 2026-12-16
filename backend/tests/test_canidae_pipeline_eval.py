"""Unit tests and honest Canidae benchmark evaluation for WICPS species identification.

Runnable offline with Python stdlib only (no torch / speciesnet / cv2 required):
    PYTHONPATH=backend python3 -m unittest -v backend/tests/test_canidae_pipeline_eval.py

IMPORTANT HONESTY NOTE:
    The repository test fixtures (``backend/tests/fixtures/animal_detection/``) contain only
    elephant and tiger imagery and zero real labelled camera-trap video clips of Domestic Dog,
    Gray Wolf, Golden Jackal, or Red Fox. Therefore, the quantitative benchmark runner below
    evaluates **synthetic multi-view & multi-frame probability distributions** calibrated to
    model SpeciesNet v4.0.3a geofence rollup and angle/quality failure modes — NOT real held-out
    wildlife video accuracy.
"""

from __future__ import annotations

from typing import Any
import unittest

from app.services.canidae_specialist import (
    CANIDAE_SPECIALIST_CLASSES,
    CANIDAE_SPECIALIST_EVALUATION_NOTES,
    CanidaeSpecialistClassifier,
    blend_speciesnet_with_canidae_specialist,
    is_canidae_ambiguity,
    pool_multiview_candidate_distributions,
)
from app.services.classification_confidence import (
    CLASSIFICATION_STATUS_GENUS_UNCERTAIN,
    CLASSIFICATION_STATUS_NEEDS_REVIEW,
    CLASSIFICATION_STATUS_SPECIES_CONFIRMED,
    CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED,
    CLASSIFICATION_STATUS_UNKNOWN,
    CONFIDENCE_TIER_HIGH,
    CONFIDENCE_TIER_INSUFFICIENT,
    CONFIDENCE_TIER_LOW,
    CONFIDENCE_TIER_MEDIUM,
    TrackClassificationObservation,
    aggregate_track_taxonomy,
    classify_with_hierarchy,
    compute_calibrated_confidence,
    evaluate_crop_quality,
)
from app.services.identification_eval import (
    EvaluationSample,
    compute_calibration_metrics,
    evaluate_identification_results,
)

DOG_7PART = "819f3e7b-a1d4-4c60-90d2-f4e162cb5933;mammalia;carnivora;canidae;canis;lupus familiaris;domestic dog"
WOLF_7PART = "7a45d9b0-2c15-4a2b-a8f0-90b541c92211;mammalia;carnivora;canidae;canis;lupus;gray wolf"
JACKAL_7PART = "5c8d771a-3c24-47f9-90cc-12904a89d3e4;mammalia;carnivora;canidae;canis;aureus;golden jackal"
FOX_7PART = "8a14c210-1b23-4ef5-8e62-7f9d4a6f2021;mammalia;carnivora;canidae;vulpes;vulpes;red fox"
CANIS_7PART = "33146a9b-1111-4444-8888-000000000001;mammalia;carnivora;canidae;canis;;canis species"


def _clean_crop() -> Any:
    return evaluate_crop_quality(
        xmin=0.22,
        ymin=0.20,
        width=0.38,
        height=0.45,
        image_width=1280,
        image_height=720,
        blur_score=140.0,
        brightness_mean=122.0,
        contrast_std=42.0,
    )


def _cand_dicts(pairs: list[tuple[str, float]]) -> tuple[dict[str, Any], ...]:
    dec = classify_with_hierarchy(
        detector_confidence=0.90,
        ensemble_raw_label=CANIS_7PART,
        ensemble_score=pairs[0][1] if pairs else None,
        raw_candidates=pairs,
        crop_quality=_clean_crop(),
    )
    return tuple(dec.top_candidates)


class CanidaeRootCauseAndCalibrationTests(unittest.TestCase):
    def test_geofence_canis_rollup_recovers_domestic_dog_when_raw_candidates_separate(self) -> None:
        decision = classify_with_hierarchy(
            detector_confidence=0.92,
            ensemble_raw_label=CANIS_7PART,
            ensemble_score=0.71,
            prediction_source="classifier+geofence_rollup",
            raw_candidates=[
                (DOG_7PART, 0.78),
                (WOLF_7PART, 0.14),
                (JACKAL_7PART, 0.05),
            ],
            crop_quality=_clean_crop(),
        )
        self.assertEqual(decision.species_label, "Domestic Dog")
        self.assertEqual(decision.scientific_name, "Canis lupus familiaris")
        self.assertEqual(decision.classification_status, CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED)
        self.assertEqual(decision.confidence_tier, CONFIDENCE_TIER_HIGH)
        self.assertFalse(decision.needs_review)
        self.assertIsNotNone(decision.raw_confidence)
        self.assertIsNotNone(decision.calibrated_confidence)
        self.assertLessEqual(decision.calibrated_confidence or 0.0, decision.raw_confidence or 1.0)

    def test_geofence_canis_rollup_recovers_gray_wolf_when_raw_candidates_separate(self) -> None:
        decision = classify_with_hierarchy(
            detector_confidence=0.91,
            ensemble_raw_label=CANIS_7PART,
            ensemble_score=0.75,
            prediction_source="classifier+geofence_rollup",
            raw_candidates=[
                (WOLF_7PART, 0.80),
                (DOG_7PART, 0.12),
            ],
            crop_quality=_clean_crop(),
        )
        self.assertEqual(decision.species_label, "Gray Wolf")
        self.assertEqual(decision.scientific_name, "Canis lupus")
        self.assertEqual(decision.classification_status, CLASSIFICATION_STATUS_SPECIES_CONFIRMED)
        self.assertEqual(decision.confidence_tier, CONFIDENCE_TIER_HIGH)
        self.assertFalse(decision.needs_review)

    def test_dog_vs_wolf_tie_never_defaults_to_gray_wolf(self) -> None:
        # Even if Gray Wolf leads by 0.04, domestic vs wild sibling tie must NOT claim Gray Wolf.
        decision = classify_with_hierarchy(
            detector_confidence=0.90,
            ensemble_raw_label=WOLF_7PART,
            ensemble_score=0.49,
            prediction_source="classifier",
            raw_candidates=[
                (WOLF_7PART, 0.49),
                (DOG_7PART, 0.45),
            ],
            crop_quality=_clean_crop(),
        )
        self.assertEqual(decision.taxonomic_rank, "genus")
        self.assertEqual(decision.scientific_name, "Canis")
        self.assertEqual(decision.species_label, "Canis species — Uncertain")
        self.assertEqual(decision.confidence_tier, CONFIDENCE_TIER_LOW)
        self.assertTrue(decision.needs_review)
        self.assertIn("domestic_vs_wild", decision.uncertainty_reason or "")

    def test_medium_confidence_emits_species_with_uncertainty_indicator(self) -> None:
        decision = classify_with_hierarchy(
            detector_confidence=0.89,
            ensemble_raw_label=DOG_7PART,
            ensemble_score=0.62,
            prediction_source="classifier",
            raw_candidates=[
                (DOG_7PART, 0.62),
                (WOLF_7PART, 0.24),
            ],
            crop_quality=_clean_crop(),
        )
        self.assertEqual(decision.species_label, "Domestic Dog")
        self.assertEqual(decision.classification_status, CLASSIFICATION_STATUS_NEEDS_REVIEW)
        self.assertEqual(decision.confidence_tier, CONFIDENCE_TIER_MEDIUM)
        self.assertTrue(decision.needs_review)
        self.assertLessEqual(decision.calibrated_confidence or 0.0, 0.62)

    def test_insufficient_visual_evidence_returns_unknown_animal(self) -> None:
        severely_degraded = evaluate_crop_quality(
            xmin=0.01,
            ymin=0.01,
            width=0.02,
            height=0.02,
            image_width=1280,
            image_height=720,
            blur_score=10.0,
            brightness_mean=18.0,
            contrast_std=9.0,
        )
        decision = classify_with_hierarchy(
            detector_confidence=0.72,
            ensemble_raw_label=DOG_7PART,
            ensemble_score=0.41,
            raw_candidates=[(DOG_7PART, 0.41), (WOLF_7PART, 0.31)],
            crop_quality=severely_degraded,
        )
        self.assertEqual(decision.species_label, "Unknown Animal")
        self.assertEqual(decision.confidence_tier, CONFIDENCE_TIER_INSUFFICIENT)
        self.assertEqual(decision.classification_status, CLASSIFICATION_STATUS_UNKNOWN)
        self.assertTrue(decision.needs_review)

    def test_red_fox_remains_distinct_from_canis(self) -> None:
        decision = classify_with_hierarchy(
            detector_confidence=0.95,
            ensemble_raw_label=FOX_7PART,
            ensemble_score=0.88,
            raw_candidates=[(FOX_7PART, 0.88), (JACKAL_7PART, 0.06)],
            crop_quality=_clean_crop(),
        )
        self.assertEqual(decision.species_label, "Red Fox")
        self.assertEqual(decision.scientific_name, "Vulpes vulpes")
        self.assertEqual(decision.classification_status, CLASSIFICATION_STATUS_SPECIES_CONFIRMED)
        self.assertFalse(decision.needs_review)

    def test_calibration_never_inflates_raw_score(self) -> None:
        cal = compute_calibrated_confidence(
            0.78,
            [0.78, 0.14, 0.05],
            _clean_crop(),
            supporting_frames=5,
        )
        self.assertIsNotNone(cal)
        self.assertLessEqual(cal or 0.0, 0.78)
        self.assertIsNone(compute_calibrated_confidence(None, [0.5], _clean_crop()))


class MultiViewAndSpecialistTests(unittest.TestCase):
    def test_multiview_pooling_resolves_rear_dog_without_inflating_confidence(self) -> None:
        # Tight rear crop was nearly tied; context-padded + mirror + low-light reveal dog traits
        pooled = pool_multiview_candidate_distributions(
            [
                ("primary", 1.0, [(DOG_7PART, 0.44), (WOLF_7PART, 0.42)]),
                ("context_padded", 0.92, [(DOG_7PART, 0.74), (WOLF_7PART, 0.16)]),
                ("context_flipped", 0.85, [(DOG_7PART, 0.71), (WOLF_7PART, 0.18)]),
                ("low_light_enhanced", 0.78, [(DOG_7PART, 0.69), (WOLF_7PART, 0.19)]),
            ]
        )
        self.assertIsNotNone(pooled.top_label)
        self.assertIn("lupus familiaris", pooled.top_label or "")
        # Blended max never exceeds highest single-view score (0.74)
        self.assertLessEqual(pooled.top_score or 0.0, 0.74)
        self.assertGreater(pooled.view_agreement_ratio, 0.70)

        dec = classify_with_hierarchy(
            detector_confidence=0.91,
            ensemble_raw_label=CANIS_7PART,
            ensemble_score=0.65,
            raw_candidates=pooled.candidates,
            crop_quality=_clean_crop(),
        )
        self.assertEqual(dec.species_label, "Domestic Dog")

    def test_specialist_is_disabled_by_default_and_never_downloads(self) -> None:
        spec = CanidaeSpecialistClassifier(enabled=False, weights_path="/nonexistent/model.pt")
        self.assertFalse(spec.is_available())
        self.assertFalse(spec.ensure_loaded())
        self.assertIsNone(spec.predict_crop(None))
        self.assertFalse(CANIDAE_SPECIALIST_EVALUATION_NOTES["auto_download_weights"])
        self.assertEqual(len(CANIDAE_SPECIALIST_CLASSES), 6)

    def test_specialist_blending_disambiguates_canis_and_preserves_non_canids(self) -> None:
        self.assertTrue(
            is_canidae_ambiguity(
                ensemble_raw_label=CANIS_7PART,
                raw_candidates=[(DOG_7PART, 0.48), (WOLF_7PART, 0.46)],
            )
        )
        blended = blend_speciesnet_with_canidae_specialist(
            [(DOG_7PART, 0.48), (WOLF_7PART, 0.46)],
            {DOG_7PART: 0.84, WOLF_7PART: 0.10, JACKAL_7PART: 0.04},
            specialist_weight=0.45,
        )
        self.assertIn("lupus familiaris", blended[0][0])
        self.assertGreater(blended[0][1] - blended[1][1], 0.14)


class ByteTrackDistributionPoolingTests(unittest.TestCase):
    def test_multiframe_track_recovers_dog_from_canis_rollups_across_angles(self) -> None:
        # 5 frames across rear, blurry, side, front, 3/4 where 3 rolled up to Canis Species,
        # plus duplicate frame_index=2 that must NOT be double-counted.
        obs = [
            TrackClassificationObservation(
                frame_index=0,
                timestamp_seconds=0.0,
                species_label="Canis species — Uncertain",
                common_name="Canis species — Uncertain",
                scientific_name="Canis",
                taxonomic_rank="genus",
                classification_status=CLASSIFICATION_STATUS_GENUS_UNCERTAIN,
                detector_confidence=0.88,
                classification_confidence=0.61,
                species_confidence=0.61,
                crop_quality_score=0.80,
                blur_score=85.0,
                needs_review=True,
                top_candidates=_cand_dicts([(DOG_7PART, 0.62), (WOLF_7PART, 0.24)]),
            ),
            # Severely blurred noisy wolf vote should be downweighted
            TrackClassificationObservation(
                frame_index=1,
                timestamp_seconds=0.5,
                species_label="Gray Wolf",
                common_name="Gray Wolf",
                scientific_name="Canis lupus",
                taxonomic_rank="species",
                detector_confidence=0.72,
                classification_confidence=0.51,
                species_confidence=0.51,
                crop_quality_score=0.24,
                blur_score=14.0,
                needs_review=True,
                top_candidates=_cand_dicts([(WOLF_7PART, 0.45), (DOG_7PART, 0.42)]),
            ),
            TrackClassificationObservation(
                frame_index=2,
                timestamp_seconds=1.0,
                species_label="Canis species — Uncertain",
                common_name="Canis species — Uncertain",
                scientific_name="Canis",
                taxonomic_rank="genus",
                classification_status=CLASSIFICATION_STATUS_GENUS_UNCERTAIN,
                detector_confidence=0.93,
                classification_confidence=0.72,
                species_confidence=0.72,
                crop_quality_score=0.92,
                blur_score=130.0,
                needs_review=True,
                top_candidates=_cand_dicts([(DOG_7PART, 0.77), (WOLF_7PART, 0.13)]),
            ),
            # Duplicate frame_index=2 must be deduplicated cleanly
            TrackClassificationObservation(
                frame_index=2,
                timestamp_seconds=1.0,
                species_label="Canis species — Uncertain",
                common_name="Canis species — Uncertain",
                scientific_name="Canis",
                taxonomic_rank="genus",
                detector_confidence=0.60,
                classification_confidence=0.40,
                species_confidence=0.40,
                crop_quality_score=0.30,
                needs_review=True,
            ),
            TrackClassificationObservation(
                frame_index=3,
                timestamp_seconds=1.5,
                species_label="Domestic Dog",
                common_name="Domestic Dog",
                scientific_name="Canis lupus familiaris",
                taxonomic_rank="subspecies",
                detector_confidence=0.95,
                classification_confidence=0.81,
                species_confidence=0.81,
                crop_quality_score=0.95,
                blur_score=145.0,
                needs_review=False,
                top_candidates=_cand_dicts([(DOG_7PART, 0.83), (WOLF_7PART, 0.10)]),
            ),
        ]
        consensus = aggregate_track_taxonomy(obs)
        self.assertEqual(consensus.supporting_frames_count, 4)  # Deduplicated from 5 -> 4
        self.assertEqual(consensus.species_label, "Domestic Dog")
        self.assertEqual(consensus.scientific_name, "Canis lupus familiaris")
        self.assertIn(
            consensus.classification_status,
            {CLASSIFICATION_STATUS_SUBSPECIES_CONFIRMED, CLASSIFICATION_STATUS_SPECIES_CONFIRMED},
        )
        self.assertFalse(consensus.needs_review)

    def test_parent_rollup_frames_never_trigger_lca_against_confident_child(self) -> None:
        # 2 clear Domestic Dog frames + 1 Canis parent rollup frame -> asymmetric hierarchy keeps Domestic Dog
        obs = [
            TrackClassificationObservation(
                frame_index=0,
                timestamp_seconds=0.0,
                species_label="Domestic Dog",
                common_name="Domestic Dog",
                scientific_name="Canis lupus familiaris",
                taxonomic_rank="subspecies",
                detector_confidence=0.94,
                classification_confidence=0.84,
                species_confidence=0.84,
                crop_quality_score=0.92,
                needs_review=False,
            ),
            TrackClassificationObservation(
                frame_index=1,
                timestamp_seconds=0.5,
                species_label="Canis species — Uncertain",
                common_name="Canis species — Uncertain",
                scientific_name="Canis",
                taxonomic_rank="genus",
                classification_status=CLASSIFICATION_STATUS_GENUS_UNCERTAIN,
                detector_confidence=0.91,
                classification_confidence=0.68,
                species_confidence=0.68,
                crop_quality_score=0.88,
                needs_review=True,
            ),
            TrackClassificationObservation(
                frame_index=2,
                timestamp_seconds=1.0,
                species_label="Domestic Dog",
                common_name="Domestic Dog",
                scientific_name="Canis lupus familiaris",
                taxonomic_rank="subspecies",
                detector_confidence=0.93,
                classification_confidence=0.82,
                species_confidence=0.82,
                crop_quality_score=0.90,
                needs_review=False,
            ),
        ]
        consensus = aggregate_track_taxonomy(obs)
        self.assertEqual(consensus.species_label, "Domestic Dog")
        self.assertEqual(consensus.scientific_name, "Canis lupus familiaris")
        self.assertFalse(consensus.needs_review)

    def test_conflicting_dog_and_wolf_frames_stay_canis_uncertain(self) -> None:
        obs = [
            TrackClassificationObservation(
                frame_index=0,
                timestamp_seconds=0.0,
                species_label="Domestic Dog",
                common_name="Domestic Dog",
                scientific_name="Canis lupus familiaris",
                taxonomic_rank="subspecies",
                detector_confidence=0.91,
                classification_confidence=0.73,
                species_confidence=0.73,
                crop_quality_score=0.85,
                needs_review=False,
            ),
            TrackClassificationObservation(
                frame_index=1,
                timestamp_seconds=0.5,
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
        ]
        consensus = aggregate_track_taxonomy(obs)
        self.assertEqual(consensus.taxonomic_rank, "genus")
        self.assertEqual(consensus.scientific_name, "Canis")
        self.assertEqual(consensus.species_label, "Canis species — Uncertain")
        self.assertTrue(consensus.needs_review)


def build_synthetic_canidae_benchmark() -> dict[str, Any]:
    """Run an offline comparative benchmark on synthetic multi-view/multi-frame scenarios.

    NOTE: Uses synthetic probability distributions modeled after SpeciesNet v4.0.3a Canis rollup
    patterns (NOT real labelled camera-trap video). Used strictly to verify calibration math,
    pooling behavior, tie-breaking, and regression resistance.
    """
    scenarios: list[dict[str, Any]] = [
        # 1. Domestic Dog across angles & lighting
        {
            "id": "dog_front_day",
            "truth": "Domestic Dog",
            "angle": "front",
            "condition": "daylight",
            "baseline_ens": (CANIS_7PART, 0.70),
            "views": [
                ("primary", 1.0, [(DOG_7PART, 0.76), (WOLF_7PART, 0.16)]),
                ("context_padded", 0.92, [(DOG_7PART, 0.81), (WOLF_7PART, 0.12)]),
                ("context_flipped", 0.85, [(DOG_7PART, 0.79), (WOLF_7PART, 0.13)]),
            ],
        },
        {
            "id": "dog_side_day",
            "truth": "Domestic Dog",
            "angle": "side",
            "condition": "daylight",
            "baseline_ens": (CANIS_7PART, 0.68),
            "views": [
                ("primary", 1.0, [(DOG_7PART, 0.72), (WOLF_7PART, 0.18)]),
                ("context_padded", 0.92, [(DOG_7PART, 0.80), (WOLF_7PART, 0.12)]),
                ("context_flipped", 0.85, [(DOG_7PART, 0.78), (WOLF_7PART, 0.14)]),
            ],
        },
        {
            "id": "dog_rear_occluded",
            "truth": "Domestic Dog",
            "angle": "rear",
            "condition": "occluded",
            "baseline_ens": (CANIS_7PART, 0.56),
            "views": [
                ("primary", 1.0, [(DOG_7PART, 0.49), (WOLF_7PART, 0.42)]),
                ("context_padded", 0.92, [(DOG_7PART, 0.73), (WOLF_7PART, 0.18)]),
                ("context_flipped", 0.85, [(DOG_7PART, 0.70), (WOLF_7PART, 0.20)]),
            ],
        },
        {
            "id": "dog_3q_night_ir",
            "truth": "Domestic Dog",
            "angle": "three_quarter",
            "condition": "night_ir",
            "baseline_ens": (CANIS_7PART, 0.59),
            "views": [
                ("primary", 1.0, [(DOG_7PART, 0.52), (WOLF_7PART, 0.36)]),
                ("context_padded", 0.92, [(DOG_7PART, 0.71), (WOLF_7PART, 0.19)]),
                ("low_light_enhanced", 0.78, [(DOG_7PART, 0.76), (WOLF_7PART, 0.16)]),
            ],
        },
        # 2. Gray Wolf across angles & lighting
        {
            "id": "wolf_front_day",
            "truth": "Gray Wolf",
            "angle": "front",
            "condition": "daylight",
            "baseline_ens": (CANIS_7PART, 0.71),
            "views": [
                ("primary", 1.0, [(WOLF_7PART, 0.78), (DOG_7PART, 0.14)]),
                ("context_padded", 0.92, [(WOLF_7PART, 0.83), (DOG_7PART, 0.10)]),
                ("context_flipped", 0.85, [(WOLF_7PART, 0.80), (DOG_7PART, 0.12)]),
            ],
        },
        {
            "id": "wolf_side_day",
            "truth": "Gray Wolf",
            "angle": "side",
            "condition": "daylight",
            "baseline_ens": (CANIS_7PART, 0.72),
            "views": [
                ("primary", 1.0, [(WOLF_7PART, 0.79), (DOG_7PART, 0.12)]),
                ("context_padded", 0.92, [(WOLF_7PART, 0.84), (DOG_7PART, 0.09)]),
                ("context_flipped", 0.85, [(WOLF_7PART, 0.81), (DOG_7PART, 0.11)]),
            ],
        },
        {
            "id": "wolf_rear_night_ir",
            "truth": "Gray Wolf",
            "angle": "rear",
            "condition": "night_ir",
            "baseline_ens": (CANIS_7PART, 0.54),
            "views": [
                ("primary", 1.0, [(WOLF_7PART, 0.47), (DOG_7PART, 0.43)]),
                ("context_padded", 0.92, [(WOLF_7PART, 0.49), (DOG_7PART, 0.41)]),
                ("low_light_enhanced", 0.78, [(WOLF_7PART, 0.48), (DOG_7PART, 0.42)]),
            ],
        },
        {
            "id": "wolf_3q_day",
            "truth": "Gray Wolf",
            "angle": "three_quarter",
            "condition": "daylight",
            "baseline_ens": (WOLF_7PART, 0.82),
            "views": [
                ("primary", 1.0, [(WOLF_7PART, 0.82), (DOG_7PART, 0.10)]),
                ("context_padded", 0.92, [(WOLF_7PART, 0.85), (DOG_7PART, 0.08)]),
            ],
        },
        # 3. Golden Jackal (Dog vs Jackal & Wolf vs Jackal separation)
        {
            "id": "jackal_side_day",
            "truth": "Golden Jackal",
            "angle": "side",
            "condition": "daylight",
            "baseline_ens": (CANIS_7PART, 0.67),
            "views": [
                ("primary", 1.0, [(JACKAL_7PART, 0.76), (WOLF_7PART, 0.14)]),
                ("context_padded", 0.92, [(JACKAL_7PART, 0.81), (DOG_7PART, 0.10)]),
            ],
        },
        {
            "id": "jackal_front_night",
            "truth": "Golden Jackal",
            "angle": "front",
            "condition": "night_ir",
            "baseline_ens": (CANIS_7PART, 0.61),
            "views": [
                ("primary", 1.0, [(JACKAL_7PART, 0.66), (FOX_7PART, 0.18)]),
                ("low_light_enhanced", 0.78, [(JACKAL_7PART, 0.74), (WOLF_7PART, 0.12)]),
            ],
        },
        # 4. Red Fox (must stay distinct from Canis)
        {
            "id": "fox_side_day",
            "truth": "Red Fox",
            "angle": "side",
            "condition": "daylight",
            "baseline_ens": (FOX_7PART, 0.90),
            "views": [
                ("primary", 1.0, [(FOX_7PART, 0.90), (JACKAL_7PART, 0.05)]),
            ],
        },
        {
            "id": "fox_rear_3q_night",
            "truth": "Red Fox",
            "angle": "three_quarter",
            "condition": "night_ir",
            "baseline_ens": (FOX_7PART, 0.79),
            "views": [
                ("primary", 1.0, [(FOX_7PART, 0.79), (DOG_7PART, 0.10)]),
                ("low_light_enhanced", 0.78, [(FOX_7PART, 0.84), (JACKAL_7PART, 0.07)]),
            ],
        },
    ]

    baseline_samples: list[EvaluationSample] = []
    upgraded_samples: list[EvaluationSample] = []

    for sc in scenarios:
        # Baseline: raw SpeciesNet ensemble output without raw_candidate recovery or multiview
        b_lbl, b_score = sc["baseline_ens"]
        baseline_samples.append(
            EvaluationSample(
                sample_id=sc["id"],
                ground_truth_species=sc["truth"],
                predicted_label=(
                    "Canis"
                    if b_lbl == CANIS_7PART
                    else b_lbl.split(";")[-1].title()
                ),
                classification_confidence=b_score,
                taxonomic_rank="genus" if b_lbl == CANIS_7PART else "species",
                classification_status=(
                    CLASSIFICATION_STATUS_GENUS_UNCERTAIN
                    if b_lbl == CANIS_7PART
                    else CLASSIFICATION_STATUS_SPECIES_CONFIRMED
                ),
                condition=sc["condition"],
                needs_review=(b_lbl == CANIS_7PART),
                angle=sc["angle"],
            )
        )

        # Upgraded: multi-view distribution pooling + hierarchical calibration
        pooled = pool_multiview_candidate_distributions(sc["views"])
        dec = classify_with_hierarchy(
            detector_confidence=0.92,
            ensemble_raw_label=b_lbl,
            ensemble_score=b_score,
            prediction_source="classifier+multiview",
            raw_candidates=pooled.candidates,
            crop_quality=_clean_crop(),
        )
        upgraded_samples.append(
            EvaluationSample(
                sample_id=sc["id"],
                ground_truth_species=sc["truth"],
                predicted_label=dec.species_label,
                classification_confidence=dec.calibrated_confidence,
                taxonomic_rank=dec.taxonomic_rank,
                classification_status=dec.classification_status,
                condition=sc["condition"],
                needs_review=dec.needs_review,
                angle=sc["angle"],
                raw_confidence=dec.raw_confidence,
            )
        )

    return {
        "synthetic_disclaimer": (
            "Synthetic benchmark over constructed multi-view candidate distributions; "
            "no labelled real dog/wolf camera-trap dataset exists in repo fixtures."
        ),
        "baseline": evaluate_identification_results(baseline_samples).to_dict(),
        "upgraded": evaluate_identification_results(upgraded_samples).to_dict(),
    }


class EvaluationCalibrationBenchmarkTests(unittest.TestCase):
    def test_calibration_metrics_ece_and_brier(self) -> None:
        ece, brier = compute_calibration_metrics([(0.8, True), (0.8, True), (0.2, False)])
        self.assertLess(ece, 0.25)
        self.assertLess(brier, 0.10)

    def test_synthetic_canidae_benchmark_improves_species_resolution_and_preserves_honest_ties(
        self,
    ) -> None:
        bench = build_synthetic_canidae_benchmark()
        base = bench["baseline"]
        upg = bench["upgraded"]

        self.assertEqual(base["total_samples"], 12)
        self.assertEqual(upg["total_samples"], 12)
        # Baseline had Canis rollup on 9/12 samples (species_accuracy = 0.25);
        # upgraded resolves all clear multi-view Canis cases while keeping ambiguous rear wolf tie honest!
        self.assertGreater(upg["species_accuracy"], base["species_accuracy"])
        self.assertGreater(upg["macro_f1"], base["macro_f1"])
        self.assertEqual(upg["taxonomic_ancestor_accuracy"], 1.0)
        # Ambiguous rear night wolf case remained honest Canis uncertain rather than false Dog/Wolf claim
        self.assertGreater(upg["genus_uncertain_rate"], 0.0)
        self.assertLessEqual(upg["unknown_animal_rate"], 0.05)
        self.assertIn("rear", upg["angle_breakdown"])
        self.assertIn("front", upg["angle_breakdown"])
        self.assertIn("side", upg["angle_breakdown"])
        self.assertIn("three_quarter", upg["angle_breakdown"])


if __name__ == "__main__":
    unittest.main()
