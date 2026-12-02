"""Rating updates must use each league's own priors (Ligue 1 was missing)."""

import json
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

from constants import MATCH_LEAGUES
from model_updates import football_priors_key


class PriorsKeyTests(unittest.TestCase):
    def test_every_league_maps_to_deployed_priors(self):
        priors = json.loads((WEB_ROOT.parent / "v4_backend" / "v4_priors.json").read_text())
        for league in MATCH_LEAGUES:
            key = football_priors_key(league)
            self.assertIn(key, priors, league)
            self.assertIn("rho_draw_correction", priors[key]["meta"])
        self.assertEqual(football_priors_key("ligue1"), "FRA-Ligue 1")

    def test_non_league_rows_are_not_fitted(self):
        self.assertIsNone(football_priors_key("copadelrey"))


if __name__ == "__main__":
    unittest.main()
