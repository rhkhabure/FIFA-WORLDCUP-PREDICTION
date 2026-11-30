import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from routes.nba import _court_theme, _merge_espn_performers, _normalise_box_score
from constants import NBA_TEAM_IDS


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

    def test_espn_performers_fill_primary_provider_gap(self):
        result = _normalise_box_score({}, {
            "home": {"home_score": 112},
            "away": {"away_score": 109},
        })
        merged = _merge_espn_performers(result, {
            "performers": {
                "home": [{
                    "name": "Zion Williamson",
                    "points": 32,
                    "rebounds": 7,
                    "assists": 4,
                    "minutes": "35:12",
                }],
                "away": [{
                    "name": "Anfernee Simons",
                    "points": 28,
                    "rebounds": 3,
                    "assists": 6,
                    "minutes": "34:08",
                }],
            },
        })

        self.assertTrue(merged["performers_available"])
        self.assertEqual(merged["home"]["players"][0]["points"], 32)
        self.assertEqual(merged["away"]["players"][0]["name"], "Anfernee Simons")

    def test_home_court_theme_is_team_specific(self):
        pelicans = _court_theme(1610612740)
        celtics = _court_theme(1610612738)

        self.assertEqual(pelicans["tricode"], "NOP")
        self.assertEqual(celtics["tricode"], "BOS")
        self.assertNotEqual(pelicans["floor"], celtics["floor"])

    def test_every_nba_team_has_a_local_court_asset(self):
        court_dir = Path(__file__).resolve().parents[1] / "static" / "Court images"
        assets = []
        for team_id in NBA_TEAM_IDS:
            asset = _court_theme(team_id)["asset"]
            assets.append(asset)
            self.assertTrue(asset)
            self.assertTrue((court_dir / asset).is_file(), asset)
        self.assertEqual(len(set(assets)), 30)


if __name__ == "__main__":
    unittest.main()
