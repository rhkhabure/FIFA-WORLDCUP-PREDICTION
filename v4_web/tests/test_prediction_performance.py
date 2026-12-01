import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.report_prediction_performance import (
    binary_metrics,
    multiclass_metrics,
)


class PredictionPerformanceTests(unittest.TestCase):
    def test_multiclass_metrics_include_brier_log_loss_and_calibration(self):
        result = multiclass_metrics([
            {
                "probabilities": [0.8, 0.1, 0.1],
                "actual": "H",
                "timestamp": datetime.now(timezone.utc),
            },
            {
                "probabilities": [0.2, 0.7, 0.1],
                "actual": "D",
                "timestamp": datetime.now(timezone.utc),
            },
        ])

        self.assertEqual(result["count"], 2)
        self.assertEqual(result["accuracy"], 1.0)
        self.assertIsNotNone(result["brier"])
        self.assertIsNotNone(result["log_loss"])
        self.assertEqual(
            sum(bucket["count"] for bucket in result["calibration"]),
            2,
        )

    def test_binary_metrics_use_home_win_probability(self):
        result = binary_metrics([
            {"probability": 0.8, "actual": 1},
            {"probability": 0.2, "actual": 0},
            {"probability": 0.7, "actual": 0},
        ])

        self.assertEqual(result["count"], 3)
        self.assertAlmostEqual(result["accuracy"], 2 / 3, places=4)
        self.assertGreater(result["brier"], 0)
        self.assertEqual(
            sum(bucket["count"] for bucket in result["calibration"]),
            3,
        )


if __name__ == "__main__":
    unittest.main()
