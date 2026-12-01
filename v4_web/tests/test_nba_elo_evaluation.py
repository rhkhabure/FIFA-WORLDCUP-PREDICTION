"""P6.1 NBA Elo candidate evaluation."""

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from evaluate_nba_elo_candidates import (
    _rate_to_elo,
    home_rate_probs,
    metrics,
    paired_bootstrap,
    replay,
)


def _games(rows):
    frame = pd.DataFrame(rows, columns=["season", "home", "away", "pts_home", "pts_away"])
    frame["home_won"] = (frame["pts_home"] > frame["pts_away"]).astype(int)
    frame["game_type"] = "regular"
    return frame


class ReplayTests(unittest.TestCase):
    def test_prediction_uses_only_earlier_results(self):
        games = _games([("2024-25", 1, 2, 110, 100), ("2024-25", 1, 2, 90, 100)])
        probs = replay(games, k=20, hca=0, carry=1.0, mov=False)
        self.assertAlmostEqual(probs[0], 0.5)          # nothing known yet
        self.assertGreater(probs[1], 0.5)               # first result applied

    def test_season_regression_pulls_toward_mean(self):
        games = _games([("2024-25", 1, 2, 110, 100), ("2025-26", 1, 2, 110, 100)])
        full = replay(games, k=20, hca=0, carry=1.0, mov=False)[1]
        half = replay(games, k=20, hca=0, carry=0.5, mov=False)[1]
        self.assertGreater(full, half)
        self.assertGreater(half, 0.5)

    def test_adaptive_home_advantage_tracks_recent_rate(self):
        self.assertAlmostEqual(_rate_to_elo(0.5), 0.0)
        self.assertGreater(_rate_to_elo(0.6), 0.0)
        games = _games([("2024-25", i, i + 100, 100, 90) for i in range(5)]
                       + [("2024-25", 50, 51, 100, 90)])
        probs = replay(games, k=0, hca=0, carry=1.0, mov=False, hca_window=5)
        self.assertGreater(probs[-1], 0.5)   # five home wins raise home advantage


class MetricTests(unittest.TestCase):
    def test_perfectly_calibrated_band_has_zero_ece(self):
        p = np.array([0.75] * 4)
        y = np.array([1, 1, 1, 0])
        m = metrics(p, y)
        self.assertAlmostEqual(m["ece"], 0.0)
        self.assertAlmostEqual(m["brier"], (3 * 0.0625 + 0.5625) / 4)

    def test_overconfidence_reported_per_band(self):
        p = np.array([0.85] * 40)
        y = np.array([1] * 20 + [0] * 20)
        m = metrics(p, y)
        self.assertAlmostEqual(m["max_band_overconfidence_n30"], 0.35)

    def test_home_rate_baseline_uses_previous_seasons_only(self):
        games = _games([("2023-24", 1, 2, 1, 0), ("2024-25", 1, 2, 0, 1), ("2024-25", 1, 2, 0, 1)])
        probs = home_rate_probs(games)
        self.assertTrue(np.isnan(probs[0]))
        self.assertEqual(probs[1], 1.0)

    def test_paired_bootstrap_sign(self):
        y = np.array([1, 0] * 50)
        better = np.where(y == 1, 0.7, 0.3)
        result = paired_bootstrap(better, np.full(100, 0.5), y)
        self.assertLess(result["ci95"][1], 0)


if __name__ == "__main__":
    unittest.main()
