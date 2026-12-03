"""Match page shows the logged lineup adjustment (2026-12-02 display fix).

The page used to recompute the adjustment from the priors and skipped every
match with a promoted club missing from them (Sunderland, Hull City,
Coventry City), showing "Awaiting confirmed lineup" while the prediction job
had already logged an ESPN-based adjustment.
"""

import sys
import unittest
from unittest import mock
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

from routes.match import _eat_clock, lineup_adjustment_view

PRIORS = {"ENG-Premier League": {
    "teams": {"Liverpool": {"alpha": 1.6, "beta": 0.8}, "Arsenal": {"alpha": 1.5, "beta": 0.7},
              "Burnley": {"alpha": 0.8, "beta": 1.4}, "Leeds": {"alpha": 0.9, "beta": 1.3}},
    "meta": {"gamma_home_advantage": 1.2, "rho_draw_correction": -0.01}}}
LINEUP = [f"Player {i}" for i in range(11)]


def view(rows, home="Liverpool", away="Sunderland", lineup=LINEUP, match_id="m1"):
    return lineup_adjustment_view(match_id, rows, home, away, lineup, lineup,
                                  PRIORS, "ENG-Premier League")


class LineupAdjustmentViewTests(unittest.TestCase):
    def setUp(self):
        # The estimate looks the clubs up in ESPN's team list; no network here.
        patcher = mock.patch("espn_players.find_team", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_logged_adjustment_wins(self):
        row = {"match_id": "m1", "adj_status": "complete", "adj_home": 70.6, "adj_draw": 26.5,
               "adj_away": 3.0, "adj_lam": 2.25, "adj_mu": 0.58,
               "absent_home": '["Salah"]', "absent_away": "[]",
               "adj_logged_at": "2026-12-02T18:59:07.763235+00:00", "adj_source": "espn"}
        result = view([row], lineup=None)  # shown even before the page has a lineup
        self.assertEqual(result["origin"], "logged")
        self.assertEqual(result["prior"], (70.6, 26.5, 3.0))
        self.assertEqual((result["lam"], result["mu"]), (2.25, 0.58))
        self.assertEqual(result["absent_home"], ["Salah"])
        self.assertEqual(result["source"], "ESPN")

    def test_other_matches_rows_are_ignored(self):
        row = {"match_id": "other", "adj_status": "complete", "adj_home": 1, "adj_draw": 1,
               "adj_away": 98}
        self.assertEqual(view([row], lineup=None)["prior"], None)

    def test_promoted_club_without_row_uses_fallback(self):
        result = view([], home="Liverpool", away="Sunderland")
        self.assertEqual(result["origin"], "live")
        self.assertIsNotNone(result["prior"])
        self.assertAlmostEqual(sum(result["prior"]), 100, delta=0.5)
        self.assertGreater(result["prior"][0], result["prior"][2])

    def test_logged_pre_match_rates_are_the_base(self):
        row = {"match_id": "m1", "adj_status": "unavailable", "pre_dc_lam": 3.0, "pre_dc_mu": 0.5}
        from_row = view([row], home="Burnley", away="Leeds")
        from_priors = view([], home="Burnley", away="Leeds")
        self.assertEqual(from_row["origin"], "live")
        self.assertNotEqual(from_row["prior"], from_priors["prior"])
        self.assertGreater(from_row["prior"][0], 60)  # 3.0 v 0.5 goals: a clear home favourite

    def test_no_lineup_and_nothing_logged(self):
        result = view([], lineup=None)
        self.assertIsNone(result["prior"])
        self.assertIsNone(result["origin"])

    def test_eat_clock(self):
        self.assertEqual(_eat_clock("2026-12-02T18:59:07.763235+00:00"), "21:59 EAT")
        self.assertEqual(_eat_clock("2026-12-02T18:59:07Z"), "21:59 EAT")
        self.assertIsNone(_eat_clock(None))
        self.assertIsNone(_eat_clock("not a time"))


if __name__ == "__main__":
    unittest.main()
