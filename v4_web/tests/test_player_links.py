"""Player page plan F3: player links from match lineups and team squads."""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_lineups
import espn_players as ep
import football_player_view as view
from routes.match import lineup_link_lists

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "espn_players"


def summary():
    def roster(side, team_id, prefix):
        players = [{"starter": i < 11, "jersey": str(i + 1), "subbedIn": {"didSub": i == 12},
                    "subbedOut": {"didSub": i == 3},
                    "position": {"abbreviation": "G" if i == 0 else "M"},
                    "athlete": {"id": f"{team_id}{i:02d}", "displayName": f"{prefix} {i}"}}
                   for i in range(16)]
        return {"homeAway": side, "team": {"id": team_id}, "formation": "4-3-3", "roster": players}
    return {"rosters": [roster("home", "359", "H"), roster("away", "337", "A")],
            "header": {"competitions": [{"status": {"type": {"state": "in"}, "displayClock": "55'"},
                                         "competitors": [{"homeAway": "home", "score": "1"},
                                                         {"homeAway": "away", "score": "0"}]}]}}


class LineupLinkTests(unittest.TestCase):
    def test_summary_keeps_ids_without_changing_names(self):
        lineup = espn_lineups.parse_summary(summary())
        self.assertEqual(lineup["home_players"][:2], ["H 0", "H 1"])  # adjustment input unchanged
        self.assertEqual(lineup["home_team_id"], "359")
        first = lineup["home_lineup"][0]
        self.assertEqual((first["id"], first["jersey"], first["position"], first["starter"]),
                         ("35900", "1", "G", True))

    def test_link_lists(self):
        links = lineup_link_lists(espn_lineups.parse_summary(summary()), "pl")
        home = links["home"]
        self.assertEqual(len(home["starters"]), 11)
        self.assertEqual(len(home["bench"]), 5)
        self.assertEqual(home["starters"][0]["href"], "/football/player/35900?league=pl&team=359")
        self.assertTrue(home["starters"][3]["subbed_out"])
        self.assertFalse(home["starters"][2]["subbed_out"])  # {"didSub": false} is not a sub
        self.assertTrue(home["bench"][1]["subbed_in"])

    def test_no_links_without_ids(self):
        self.assertIsNone(lineup_link_lists({"home_players": ["A"], "away_players": ["B"]}, "pl"))
        self.assertIsNone(lineup_link_lists(None, "pl"))
        odd = {"home_lineup": [{"id": "12; x", "name": "X", "starter": True}], "away_lineup": []}
        self.assertIsNone(lineup_link_lists(odd, "pl")["home"]["starters"][0]["href"])


class SquadTests(unittest.TestCase):
    def setUp(self):
        self.roster = ep.parse_roster(json.loads((FIXTURES / "arsenal_roster.json").read_text(encoding="utf-8")))

    def test_groups_in_position_order_with_links(self):
        squad = view.squad_groups(self.roster, "pl")
        self.assertEqual([g for g, _ in squad["groups"]], ["Goalkeeper", "Defender", "Midfielder", "Forward"])
        keepers = dict(squad["groups"])["Goalkeeper"]
        self.assertEqual(keepers[0]["name"], "David Raya")  # most appearances first
        self.assertEqual(keepers[0]["href"], "/football/player/196176?league=pl&team=359")
        self.assertEqual(squad["count"], len(self.roster["players"]))
        self.assertIsNone(view.squad_groups(None, "pl"))


class SquadLoadingTests(unittest.TestCase):
    def setUp(self):
        import main
        self.main = main
        self.roster = ep.parse_roster(json.loads((FIXTURES / "arsenal_roster.json").read_text(encoding="utf-8")))
        self.teams = [{"id": "359", "name": "Arsenal"}, {"id": "337", "name": "Brentford"}]

    def test_cached_roster_is_shown(self):
        with patch.object(ep, "league_teams", return_value=self.teams), \
             patch.object(ep, "find_team", return_value=self.teams[0]), \
             patch.object(ep, "team_roster", return_value=self.roster):
            squad, pending = self.main._espn_squad("Arsenal FC", "pl")
        self.assertFalse(pending)
        self.assertEqual(squad["team"]["id"], "359")

    def test_uncached_data_is_loaded_afterwards(self):
        with patch.object(ep, "league_teams", return_value=None):
            self.assertEqual(self.main._espn_squad("Arsenal", "pl"), (None, True))
        with patch.object(ep, "league_teams", return_value=self.teams), \
             patch.object(ep, "find_team", return_value=self.teams[0]), \
             patch.object(ep, "team_roster", return_value=None):
            self.assertEqual(self.main._espn_squad("Arsenal", "pl"), (None, True))

    def test_unknown_club_or_league_falls_back(self):
        with patch.object(ep, "league_teams", return_value=self.teams), \
             patch.object(ep, "find_team", return_value=None):
            self.assertEqual(self.main._espn_squad("Nowhere Town", "pl"), (None, False))
        self.assertEqual(self.main._espn_squad("Arsenal", "copadelrey"), (None, False))
        self.assertEqual(self.main._espn_squad("", "pl"), (None, False))


if __name__ == "__main__":
    unittest.main()
