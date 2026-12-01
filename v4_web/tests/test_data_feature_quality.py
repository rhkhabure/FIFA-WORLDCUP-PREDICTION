import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_data_feature_quality import classify_adjusted_gap, finite_probability


class DataFeatureQualityTests(unittest.TestCase):
    def test_probability_guard_rejects_invalid_values(self):
        self.assertTrue(finite_probability(0.5))
        self.assertFalse(finite_probability(None))
        self.assertFalse(finite_probability(1.2))
        self.assertFalse(finite_probability("nan"))

    def test_adjusted_gap_classification_does_not_infer_historical_cause(self):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        row = {
            "adj_home": None,
            "adj_draw": None,
            "adj_away": None,
            "kickoff_utc": "2026-11-30T12:00:00Z",
        }
        self.assertEqual(
            classify_adjusted_gap(row, now),
            "historical_attempt_reason_not_persisted",
        )

    def test_adjusted_gap_classifies_future_fixture_separately(self):
        now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        row = {
            "adj_home": None,
            "adj_draw": None,
            "adj_away": None,
            "kickoff_utc": "2026-12-02T12:00:00Z",
        }
        self.assertEqual(classify_adjusted_gap(row, now), "fixture_not_started")


if __name__ == "__main__":
    unittest.main()
