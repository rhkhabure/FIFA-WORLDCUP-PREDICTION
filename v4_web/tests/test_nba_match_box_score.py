import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routes.nba import _normalise_box_score


class NBAMatchBoxScoreTests(unittest.TestCase):
    def test_normalises_team_and_player_statistics(self):
        result = _normalise_box_score({
            "home": {
                "teamId": 1,
                "statistics": {"PTS": 112, "REB": 44, "AST": 25, "FG_PCT": 51.2},
                "players": [{
                    "nameI": "A. Star",
                    "statistics": {"PTS": 31, "REB": 8, "AST": 7, "MIN": "36:10"},
                }],
            },
            "away": {
                "teamId": 2,
                "statistics": {"PTS": 108, "REB": 39, "AST": 21},
                "players": [{
                    "name": "B. Star",
                    "pts": 27,
                    "reb": 5,
                    "ast": 4,
                }],
            },
        })

        self.assertTrue(result["available"])
        self.assertEqual(result["home"]["stats"]["points"], 112)
        self.assertEqual(result["home"]["stats"]["rebounds"], 44)
        self.assertEqual(result["home"]["players"][0]["points"], 31)
        self.assertEqual(result["away"]["players"][0]["name"], "B. Star")

    def test_empty_box_score_is_unavailable(self):
        result = _normalise_box_score({})

        self.assertFalse(result["available"])
        self.assertEqual(result["home"]["players"], [])
        self.assertEqual(result["away"]["stats"], {})

    def test_score_fallback_keeps_phase_two_visible_when_detail_feed_is_empty(self):
        result = _normalise_box_score({}, {
            "home_score": 104,
            "away_score": 99,
        })

        self.assertTrue(result["available"])
        self.assertFalse(result["detailed_available"])
        self.assertEqual(result["home"]["stats"]["points"], 104)
        self.assertEqual(result["away"]["stats"]["points"], 99)


if __name__ == "__main__":
    unittest.main()
