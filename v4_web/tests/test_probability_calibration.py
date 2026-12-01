import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.evaluate_probability_calibration import (
    binary_transform,
    multiclass_transform,
)


class ProbabilityCalibrationTests(unittest.TestCase):
    def test_binary_temperature_scaling_moves_probability_toward_half(self):
        calibrated = binary_transform(0.9, 2.0)
        self.assertGreater(calibrated, 0.5)
        self.assertLess(calibrated, 0.9)

    def test_multiclass_temperature_scaling_preserves_distribution(self):
        calibrated = multiclass_transform([0.6, 0.3, 0.1], 1.5)
        self.assertAlmostEqual(sum(calibrated), 1.0)
        self.assertGreater(calibrated[0], calibrated[1])
        self.assertGreater(calibrated[1], calibrated[2])


if __name__ == "__main__":
    unittest.main()
