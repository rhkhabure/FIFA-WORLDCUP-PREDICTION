import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routes.nba import _build_game_flow


class NBAGameFlowTests(unittest.TestCase):
    def test_builds_quarter_scores_lead_changes_and_runs(self):
        actions = [
            {"period": 1, "scoreHome": 2, "scoreAway": 0, "teamId": 10, "description": "Home layup"},
            {"period": 1, "scoreHome": 2, "scoreAway": 7, "teamId": 20, "description": "Away run"},
            {"period": 2, "scoreHome": 12, "scoreAway": 9, "teamId": 10, "description": "Home run"},
        ]

        flow = _build_game_flow(actions, 10)

        self.assertTrue(flow["available"])
        self.assertEqual(flow["quarter_scores"], [
            {"period": 1, "home": 2, "away": 7},
            {"period": 2, "home": 10, "away": 2},
        ])
        self.assertEqual(flow["lead_changes"], 2)
        self.assertEqual(flow["biggest_home_lead"], 3)
        self.assertEqual(flow["biggest_away_lead"], 5)
        self.assertEqual(flow["biggest_run"]["team"], "home")
        self.assertEqual(flow["biggest_run"]["points"], 10)

    def test_empty_play_by_play_is_unavailable(self):
        flow = _build_game_flow([], 10)

        self.assertFalse(flow["available"])
        self.assertEqual(flow["quarter_scores"], [])
        self.assertEqual(flow["biggest_run"]["points"], 0)


if __name__ == "__main__":
    unittest.main()
