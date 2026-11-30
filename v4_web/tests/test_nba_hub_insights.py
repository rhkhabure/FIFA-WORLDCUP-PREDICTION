import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routes.nba import _build_hub_insights


class NBAHubInsightsTests(unittest.TestCase):
    def test_selects_closest_matchup_and_streak_leaders(self):
        games = [
            {
                "status": "pre",
                "home_win_prob": 0.72,
                "away_win_prob": 0.28,
                "tip_off_eat": "18:00",
            },
            {
                "status": "pre",
                "home_win_prob": 0.53,
                "away_win_prob": 0.47,
                "tip_off_eat": "21:30",
            },
        ]
        standings = {
            "East": [
                {"tricode": "BOS", "streak": "W5", "rank": 1},
                {"tricode": "MIA", "streak": "L3", "rank": 8},
            ],
            "West": [
                {"tricode": "DEN", "streak": "W3", "rank": 2},
            ],
        }

        insights = _build_hub_insights(games, standings)

        self.assertIs(insights["featured_game"], games[1])
        self.assertIs(insights["upset_watch"], games[0])
        self.assertEqual(insights["hottest_team"]["tricode"], "BOS")
        self.assertEqual(insights["coldest_team"]["tricode"], "MIA")
        self.assertEqual(insights["first_tip"], "18:00")
        self.assertEqual(insights["last_tip"], "21:30")
        self.assertEqual(len(insights["playoff_picture"]["East"]["playoff"]), 2)

    def test_empty_hub_data_returns_empty_insights(self):
        insights = _build_hub_insights([], {})

        self.assertIsNone(insights["featured_game"])
        self.assertIsNone(insights["upset_watch"])
        self.assertIsNone(insights["hottest_team"])
        self.assertIsNone(insights["coldest_team"])
        self.assertIsNone(insights["first_tip"])
        self.assertEqual(insights["playoff_picture"]["West"]["play_in"], [])


if __name__ == "__main__":
    unittest.main()
