"""P6.4 step 3: ESPN as the pregame lineup source."""

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_lineups
from prediction_job import resolve_lineup


def _scoreboard(*events):
    return {"events": [{
        "id": eid, "date": when,
        "competitions": [{"competitors": [
            {"homeAway": "home", "team": {"displayName": home}},
            {"homeAway": "away", "team": {"displayName": away}}]}]}
        for eid, when, home, away in events]}


def _summary(home_starters=11, away_starters=11, state="pre"):
    def roster(side, n, prefix):
        players = [{"starter": i < n, "athlete": {"displayName": f"{prefix} {i}"}} for i in range(18)]
        return {"homeAway": side, "formation": "4-2-3-1", "roster": players}
    return {"rosters": [roster("home", home_starters, "H"), roster("away", away_starters, "A")],
            "header": {"competitions": [{"status": {"type": {"state": state}, "displayClock": "0'"},
                                         "competitors": [{"homeAway": "home", "score": "0"},
                                                         {"homeAway": "away", "score": "0"}]}]}}


class TeamMatchingTests(unittest.TestCase):
    def test_app_names_match_espn_names(self):
        for ours, espn in [("Man City", "Manchester City"), ("Nott'm Forest", "Nottingham Forest"),
                           ("Man Utd", "Manchester United"), ("Spurs", "Tottenham Hotspur"),
                           ("Brighton", "Brighton & Hove Albion"),
                           ("Stade Rennais FC 1901", "Stade Rennais"),
                           ("FC Bayern München", "Bayern Munich"),
                           ("Atletico Madrid", "Atlético Madrid")]:
            self.assertGreaterEqual(espn_lineups.team_score(ours, espn), espn_lineups.MIN_NAME_SCORE,
                                    (ours, espn))
        self.assertLess(espn_lineups.team_score("Arsenal", "Chelsea"), espn_lineups.MIN_NAME_SCORE)

    def test_find_event_uses_both_teams_and_kickoff(self):
        board = _scoreboard(
            ("1", "2026-12-02T19:30Z", "Manchester City", "Leeds United"),
            ("2", "2026-12-02T19:30Z", "Manchester United", "Leeds United"),   # name decoy
            ("3", "2026-12-09T19:30Z", "Manchester City", "Leeds United"))     # wrong week
        event = espn_lineups.find_event("Man City", "Leeds", "pl", "2026-12-02T19:30:00Z", board)
        self.assertEqual(event["id"], "1")
        self.assertIsNone(espn_lineups.find_event("Man City", "Leeds", "pl",
                                                  "2026-12-05T19:30:00Z", board))
        self.assertIsNone(espn_lineups.find_event("Arsenal", "Chelsea", "pl",
                                                  "2026-12-02T19:30:00Z", board))


LALIGA = ["Alavés", "Athletic Club", "Atlético Madrid", "Barcelona", "Deportivo", "Málaga",
          "Racing Santander", "Real Betis", "Real Madrid", "Real Sociedad"]


class LeagueMembershipTests(unittest.TestCase):
    def test_cup_tie_is_not_a_league_fixture(self):
        self.assertFalse(espn_lineups.is_league_fixture(
            "CD Artistico Navalcarnero", "Real Betis", "laliga", LALIGA))
        for home, away in [("Atletico Madrid", "Real Betis"), ("Malaga", "Athletic Club"),
                           ("Deportivo La Coruna", "Barcelona"), ("Alaves", "Real Sociedad")]:
            self.assertTrue(espn_lineups.is_league_fixture(home, away, "laliga", LALIGA), (home, away))

    def test_unavailable_team_list_fails_open(self):
        self.assertIsNone(espn_lineups.is_league_fixture("A", "B", "laliga", []))

    def test_league_teams_parses_and_caches(self):
        store = {}
        fake_cache = SimpleNamespace(
            get_provider_api_cache=lambda k: store.get(k),
            save_provider_api_cache=lambda k, t, p: store.__setitem__(k, {"fetched_at": t, "payload": p}))
        calls = []

        def fetch(url):
            calls.append(url)
            return {"sports": [{"leagues": [{"teams": [{"team": {"displayName": n}} for n in LALIGA]}]}]}

        with patch.dict(sys.modules, {"predictions": fake_cache}):
            self.assertEqual(espn_lineups.league_teams("laliga", fetch), LALIGA)
            espn_lineups.league_teams("laliga", fetch)
            self.assertIsNone(espn_lineups.league_teams("mls", fetch))
        self.assertEqual(len(calls), 1)
        self.assertIn("esp.1/teams", calls[0])


class SummaryTests(unittest.TestCase):
    def test_parse_summary_shape(self):
        lineup = espn_lineups.parse_summary(_summary())
        self.assertEqual(len(lineup["home_players"]), 11)
        self.assertEqual(len(lineup["away_subs"]), 7)
        self.assertEqual(lineup["home_formation"], "4-2-3-1")
        self.assertEqual(lineup["match_status"], "scheduled")

    def test_no_lineup_until_both_sides_have_starters(self):
        self.assertIsNone(espn_lineups.parse_summary(_summary(away_starters=0)))
        self.assertIsNone(espn_lineups.parse_summary({}))

    def test_get_lineup_is_window_gated_and_cached(self):
        store = {}
        fake_cache = SimpleNamespace(
            get_provider_api_cache=lambda k: store.get(k),
            save_provider_api_cache=lambda k, t, p: store.__setitem__(k, {"fetched_at": t, "payload": p}))
        calls = []

        def fetch(url):
            calls.append(url)
            return _summary()

        event = {"id": "9", "slug": "eng.1"}
        soon = (datetime.now(timezone.utc) + timedelta(minutes=45)).isoformat()
        later = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
        with patch.dict(sys.modules, {"predictions": fake_cache}):
            self.assertIsNone(espn_lineups.get_lineup(event, later, fetch))
            self.assertEqual(calls, [])
            self.assertEqual(len(espn_lineups.get_lineup(event, soon, fetch)["home_players"]), 11)
            espn_lineups.get_lineup(event, soon, fetch)
        self.assertEqual(len(calls), 1)            # confirmed lineup is kept


class ResolveLineupTests(unittest.TestCase):
    P = {"home_team": "Man City", "away_team": "Leeds", "league": "pl",
         "kickoff_utc": "2026-12-02T19:30:00Z"}

    def _espn(self, event):
        return SimpleNamespace(SOURCE="espn", find_event=lambda *a: event,
                               get_lineup=lambda e, k: {"home_players": ["x"]},
                               lineup_cache_age=lambda e: 1.0)

    def test_espn_first_and_fotmob_untouched(self):
        fotmob_calls = []
        out = resolve_lineup(self.P, "20261202", self._espn({"id": "7", "slug": "eng.1"}),
                             lambda: True, lambda *a: fotmob_calls.append(a), None, None)
        self.assertEqual(out[:2], ("espn", "7"))
        self.assertEqual(fotmob_calls, [])

    def test_fotmob_fallback_only_when_espn_has_no_match(self):
        out = resolve_lineup(self.P, "20261202", self._espn(None), lambda: True,
                             lambda *a: "555", lambda mid, k: {"home_players": ["y"]}, lambda mid: 2.0)
        self.assertEqual(out, ("fotmob", "555", {"home_players": ["y"]}, 2.0))
        self.assertEqual(resolve_lineup(self.P, "20261202", self._espn(None), lambda: False,
                                        None, None, None), (None, None, None, None))


if __name__ == "__main__":
    unittest.main()
