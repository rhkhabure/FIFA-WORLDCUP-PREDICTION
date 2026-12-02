"""P6.2 football Dixon-Coles prior evaluation."""

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from evaluate_football_dc_priors import (
    dc_probs,
    metrics,
    paired_bootstrap,
    predict,
    promoted_params,
    relegated_between,
)

PRIORS = {
    "teams": {
        "Strong": {"alpha": 1.6, "beta": 0.7},
        "Mid": {"alpha": 1.0, "beta": 1.0},
        "Weak1": {"alpha": 0.7, "beta": 1.4},
        "Weak2": {"alpha": 0.6, "beta": 1.5},
        "Weak3": {"alpha": 0.8, "beta": 1.3},
    },
    "meta": {"gamma_home_advantage": 1.2, "rho_draw_correction": -0.05},
}


class ProbabilityTests(unittest.TestCase):
    def test_probabilities_sum_to_one_and_favour_stronger_home(self):
        p = dc_probs(PRIORS["teams"]["Strong"], PRIORS["teams"]["Weak1"], 1.2, -0.05, 0.0)
        self.assertAlmostEqual(p.sum(), 1.0)
        self.assertGreater(p[0], p[2])

    def test_draw_propensity_moves_mass_to_draw(self):
        base = dc_probs(PRIORS["teams"]["Mid"], PRIORS["teams"]["Mid"], 1.2, 0.0, 0.0)
        boosted = dc_probs(PRIORS["teams"]["Mid"], PRIORS["teams"]["Mid"], 1.2, 0.0, 0.10)
        self.assertAlmostEqual(boosted[1] - base[1], 0.10, places=6)


class PromotedRuleTests(unittest.TestCase):
    def test_relegated_mean_uses_named_teams(self):
        alpha, beta = promoted_params(PRIORS, "relegated_mean", ["Weak1", "Weak2"])
        self.assertAlmostEqual(alpha, 0.65)
        self.assertAlmostEqual(beta, 1.45)

    def test_relegated_mean_without_names_falls_back_to_bottom3(self):
        self.assertEqual(promoted_params(PRIORS, "relegated_mean", []),
                         promoted_params(PRIORS, "bottom3_mean", []))

    def test_quartile_matches_app_rule(self):
        alphas = [v["alpha"] for v in PRIORS["teams"].values()]
        betas = [v["beta"] for v in PRIORS["teams"].values()]
        self.assertEqual(promoted_params(PRIORS, "quartile", []),
                         (float(np.percentile(alphas, 25)), float(np.percentile(betas, 75))))

    def test_relegated_between_seasons(self):
        history = pd.DataFrame({"league": ["L"] * 2, "season": ["2425"] * 2,
                                "home_team": ["Mid", "Gone"]})
        self.assertEqual(relegated_between(history, "2425", {"L": {"Mid", "New"}}),
                         {"L": ["Gone"]})

    def test_predict_counts_fallbacks_and_applies_aliases(self):
        fixtures = pd.DataFrame({"league": ["L", "L"], "home_team": ["Mid", "Lille OSC"],
                                 "away_team": ["Promoted FC", "Strong"]})
        fits = {"L": {**PRIORS, "teams": {**PRIORS["teams"], "Lille": {"alpha": 1.2, "beta": 0.9}}}}
        _, without = predict(fixtures, fits, "quartile", 0.0, {})
        _, with_alias = predict(fixtures, fits, "quartile", 0.0, {}, {"Lille OSC": "Lille"})
        self.assertEqual((without, with_alias), (2, 1))


class LiveAliasTests(unittest.TestCase):
    def test_p6_2_alias_misses_resolve_in_the_app(self):
        from v4_backend.feature_builder import TEAM_NAME_ALIASES
        from evaluate_football_dc_priors import ALIAS_FIXES
        for raw, canonical in ALIAS_FIXES.items():
            self.assertEqual(TEAM_NAME_ALIASES.get(raw), canonical, raw)
        self.assertEqual(TEAM_NAME_ALIASES["Paris Saint-Germain"], "Paris Saint Germain")


class MetricTests(unittest.TestCase):
    def test_multiclass_scores(self):
        p = np.array([[1.0, 0.0, 0.0], [1 / 3, 1 / 3, 1 / 3]])
        m = metrics(p, ["H", "A"])
        self.assertAlmostEqual(m["brier"], (0 + 2 / 3) / 2, places=5)
        self.assertAlmostEqual(m["rps"], (0 + (1 / 9 + 4 / 9) / 2) / 2, places=5)

    def test_bootstrap_favours_better_forecast(self):
        results = ["H"] * 60
        good = np.tile([0.7, 0.2, 0.1], (60, 1))
        flat = np.full((60, 3), 1 / 3)
        self.assertLess(paired_bootstrap(good, flat, results)["ci95"][1], 0)


if __name__ == "__main__":
    unittest.main()
