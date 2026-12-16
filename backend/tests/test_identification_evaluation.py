"""Unit tests for the Systematic Fine-Grained Identification Evaluation Framework.

Runnable without external ML packages or database dependencies:
    PYTHONPATH=backend python3 -m unittest -v backend/tests/test_identification_evaluation.py
"""

from __future__ import annotations

import unittest

from app.services.identification_eval import EvaluationSample, evaluate_identification_results


class IdentificationEvaluationTests(unittest.TestCase):
    def test_computes_accuracy_macro_f1_ancestor_accuracy_and_condition_slices(self) -> None:
        samples = [
            EvaluationSample(
                sample_id="s1",
                ground_truth_species="Gray Wolf",
                predicted_label="Gray Wolf",
                classification_confidence=0.92,
                taxonomic_rank="species",
                classification_status="species_confirmed",
                condition="daylight",
                needs_review=False,
            ),
            EvaluationSample(
                sample_id="s2",
                ground_truth_species="Domestic Dog",
                predicted_label="Domestic Dog",
                classification_confidence=0.89,
                taxonomic_rank="subspecies",
                classification_status="subspecies_confirmed",
                condition="daylight",
                needs_review=False,
            ),
            # Honest genus rollup in night IR between Canis species
            EvaluationSample(
                sample_id="s3",
                ground_truth_species="Gray Wolf",
                predicted_label="Canis",
                classification_confidence=0.58,
                taxonomic_rank="genus",
                classification_status="genus_uncertain",
                condition="night_ir",
                needs_review=True,
            ),
            # Low-res unknown sample
            EvaluationSample(
                sample_id="s4",
                ground_truth_species="Snow Leopard",
                predicted_label="Unknown / Needs Review",
                classification_confidence=None,
                taxonomic_rank="unknown",
                classification_status="unknown",
                condition="low_res",
                needs_review=True,
            ),
        ]

        report = evaluate_identification_results(samples)
        self.assertEqual(report.total_samples, 4)
        self.assertAlmostEqual(report.species_accuracy, 0.5, places=4)
        # s1, s2 exact + s3 valid genus ancestor ("Canis" contains Gray Wolf) = 3/4 = 0.75
        self.assertAlmostEqual(report.taxonomic_ancestor_accuracy, 0.75, places=4)
        self.assertAlmostEqual(report.uncertain_rate, 0.5, places=4)
        self.assertAlmostEqual(report.unsupported_rate, 0.25, places=4)
        self.assertIn("Canis lupus", report.confusion_matrix)
        self.assertEqual(report.condition_breakdown["daylight"]["samples"], 2)
        self.assertAlmostEqual(report.condition_breakdown["daylight"]["species_accuracy"], 1.0, places=4)
        self.assertEqual(report.condition_breakdown["night_ir"]["taxonomic_ancestor_accuracy"], 1.0)
        self.assertGreater(report.macro_f1, 0.0)


if __name__ == "__main__":
    unittest.main()
