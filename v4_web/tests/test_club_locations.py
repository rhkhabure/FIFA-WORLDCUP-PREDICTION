"""Team maps show the current season's clubs; season labels are computed."""

import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import club_locations as cl

PL_2627 = ["AFC Bournemouth", "Arsenal", "Aston Villa", "Brentford", "Brighton & Hove Albion",
           "Chelsea", "Coventry City", "Crystal Palace", "Everton", "Fulham", "Hull City",
           "Ipswich Town", "Leeds United", "Liverpool", "Manchester City", "Manchester United",
           "Newcastle United", "Nottingham Forest", "Sunderland", "Tottenham Hotspur"]


class ClubLocationTests(unittest.TestCase):
    def test_current_clubs_filtered_by_league_list(self):
        with mock.patch("espn_lineups.league_teams", return_value=PL_2627):
            shown = {c["name"] for c in cl.current_clubs("pl", cl.PL_CLUBS)}
        self.assertEqual(len(shown), 20)
        self.assertIn("Coventry City", shown)
        self.assertNotIn("Southampton", shown)
        self.assertNotIn("Wolverhampton Wanderers", shown)

    def test_unavailable_list_shows_all_rows(self):
        with mock.patch("espn_lineups.league_teams", return_value=None):
            self.assertEqual(len(cl.current_clubs("pl", cl.PL_CLUBS)), len(cl.PL_CLUBS))

    def test_rows_complete_and_ipswich_id(self):
        for c in cl.PL_CLUBS:
            self.assertTrue({"name", "id", "lat", "lon", "colour"} <= set(c), c)
        for c in cl.LALIGA_CLUBS:
            self.assertTrue({"name", "lat", "lon", "color", "abbr", "cluster"} <= set(c), c)
        self.assertEqual(next(c["id"] for c in cl.PL_CLUBS if c["name"] == "Ipswich"), 349)

    def test_season_label(self):
        self.assertEqual(cl.current_season_label(date(2026, 12, 2)), "2026/27")
        self.assertEqual(cl.current_season_label(date(2027, 5, 30)), "2026/27")
        self.assertEqual(cl.current_season_label(date(2027, 8, 1)), "2027/28")


if __name__ == "__main__":
    unittest.main()
