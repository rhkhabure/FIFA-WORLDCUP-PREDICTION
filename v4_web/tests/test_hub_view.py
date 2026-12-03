"""Hub plan H1: ESPN scoreboards by month and the hub sections."""

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_scoreboard
import hub_view

FIXTURES = WEB_ROOT / "tests" / "fixtures" / "espn_scoreboard"


def board(month):
    return json.loads((FIXTURES / f"eng1_{month}.json").read_text(encoding="utf-8"))


def event(eid, date, home, away, state="pre", hs=None, as_=None, hid=None, aid=None):
    return {"id": eid, "league_slug": "eng.1", "date": date, "state": state, "completed": state == "post",
            "detail": "", "clock": None, "period": None, "venue": None,
            "home": {"id": hid or home, "name": home, "short": home, "abbr": "", "logo": None, "colour": None, "score": hs},
            "away": {"id": aid or away, "name": away, "short": away, "abbr": "", "logo": None, "colour": None, "score": as_}}


def prediction(home, away, date, probs, result=None):
    return {"league": "pl", "home_team": home, "away_team": away, "kickoff_utc": date.replace("Z", ":00+00:00"),
            "pre_dc_home": probs[0], "pre_dc_draw": probs[1], "pre_dc_away": probs[2], "actual_result": result,
            "match_id": f"{home}-{away}"}


NOW = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)


class ScoreboardTests(unittest.TestCase):
    def test_parse_month(self):
        events = espn_scoreboard.parse_scoreboard(board("202612"), "eng.1")
        self.assertEqual(len(events), 60)
        first = events[0]
        self.assertEqual((first["home"]["name"], first["away"]["name"]), ("Coventry City", "Ipswich Town"))
        self.assertEqual((first["state"], first["completed"], first["home"]["score"]), ("post", True, 2))
        self.assertEqual(first["home"]["short"], "Coventry")
        self.assertTrue(all(e["state"] == "pre" for e in events if not e["completed"] and e["date"] > "2026-12-04"))

    def test_window_reads_months_and_filters(self):
        calls = []

        def fetch(url):
            calls.append(url)
            return board(url[-6:])
        with mock.patch("espn_players._cache_get", return_value=None), mock.patch("espn_players._cache_set"):
            events = espn_scoreboard.window("pl", datetime(2026, 11, 29, tzinfo=timezone.utc),
                                            datetime(2026, 12, 6, 23, 59, tzinfo=timezone.utc), fetch)
        self.assertEqual([u[-6:] for u in calls], ["202611", "202612"])
        self.assertTrue(events)
        self.assertTrue(all("2026-11-29" <= e["date"][:10] <= "2026-12-06" for e in events))

    def test_bad_payload(self):
        from espn_players import ShapeError
        with self.assertRaises(ShapeError):
            espn_scoreboard.parse_scoreboard({}, "eng.1")


class HubSectionTests(unittest.TestCase):
    def setUp(self):
        self.events = {"pl": [
            event("1", "2026-11-30T15:00Z", "Arsenal", "Chelsea", "post", 2, 0),
            event("2", "2026-11-30T17:30Z", "Leeds", "Everton", "post", 0, 1),
            event("3", "2026-12-03T08:30Z", "Spurs", "Fulham", "in", 1, 1),
            event("4", "2026-12-04T20:00Z", "Liverpool", "Arsenal", hid="L", aid="A"),
            event("5", "2026-12-05T15:00Z", "Burnley", "Wolves", hid="B", aid="W"),
            event("6", "2026-12-20T15:00Z", "Far", "Away"),
        ]}
        self.preds = [prediction("Arsenal", "Chelsea", "2026-11-30T15:00Z", (60, 25, 15), "H"),
                      prediction("Leeds", "Everton", "2026-11-30T17:30Z", (55, 25, 20), "A"),
                      prediction("Liverpool", "Arsenal", "2026-12-04T20:00Z", (36, 30, 34)),
                      prediction("Burnley", "Wolves", "2026-12-05T15:00Z", (20, 22, 58))]
        self.rows = hub_view.all_events(self.events, self.preds)

    def test_results_highlights(self):
        hl = hub_view.results_highlights(self.rows, NOW)
        self.assertEqual((hl["played"], hl["called"], hl["right"]), (2, 2, 1))
        self.assertEqual(hl["upset"]["id"], "2")
        self.assertEqual(hl["upset"]["gave"], 20.0)
        arsenal = next(r for _, items in hl["groups"] for r in items if r["id"] == "1")
        self.assertEqual((arsenal["pick"], arsenal["result"], arsenal["right"]), ("home", "home", True))

    def test_week_forecasts(self):
        week = hub_view.week_forecasts(self.rows, NOW)
        self.assertEqual((week["count"], week["forecast"]), (2, 2))
        self.assertEqual([r["id"] for r in week["closest"]], ["4"])
        self.assertEqual(week["favourites"][0]["id"], "5")
        self.assertEqual(week["favourites"][0]["pick_label"], "Wolves")

    def test_live_now_uses_the_live_model_when_it_can(self):
        live = hub_view.live_now(self.rows, lambda row: {"home": 40, "draw": 35, "away": 25})
        self.assertEqual([r["id"] for r in live], ["3"])
        self.assertEqual(live[0]["live_probs"]["home"], 40)
        self.assertIsNone(hub_view.live_now(self.rows, lambda row: 1 / 0)[0]["live_probs"])

    def test_match_of_the_day_prefers_top_of_the_table(self):
        tables = {"pl": [{"team_id": "A", "position": 1}, {"team_id": "L", "position": 3},
                         {"team_id": "B", "position": 18}, {"team_id": "W", "position": 20}]}
        picks = hub_view.match_of_the_day(self.rows, tables, NOW)
        self.assertEqual(picks[0]["id"], "4")
        self.assertEqual(picks[0]["size"], 4)

    def test_season_accuracy_against_home_baseline(self):
        acc = hub_view.season_accuracy(self.preds, "pl", "2026-07-01")
        self.assertEqual((acc["matches"], acc["right"], acc["pct"], acc["baseline"]), (2, 1, 50.0, 50.0))
        self.assertFalse(acc["enough"])
        self.assertEqual(hub_view.season_accuracy([], "pl", "2026-07-01"), {"matches": 0, "enough": False})

    def test_league_card(self):
        table = [{"team_id": "A", "team_name": "Arsenal", "position": 1, "points": 30},
                 {"team_id": "M", "team_name": "Man City", "position": 2, "points": 26}]
        card = hub_view.league_card("pl", table, self.rows, {"matches": 0}, None, "Arsenal", NOW)
        self.assertEqual(card["gap"], 4)
        self.assertEqual(card["live"], 1)
        self.assertEqual(card["next_round"]["date"], "Fri 04 Dec")  # 20:00 UTC = 23:00 EAT
        self.assertEqual(card["last_called"]["id"], "2")


class AcrossEuropeTests(unittest.TestCase):
    def test_leaders_and_luck(self):
        def m(opp, gf, ga, xf, xa, scorer_goals=0):
            return {"opponent": {"id": opp, "name": opp.title()}, "goals_for": gf, "goals_against": ga,
                    "xg_for": xf, "xg_against": xa, "result": "W" if gf > ga else "D" if gf == ga else "L",
                    "players": [{"id": "p1", "name": "Striker", "starter": True, "stats": {"G": scorer_goals}}]}
        lucky = [m("b", 2, 0, 0.5, 1.0, 2) for _ in range(5)]
        unlucky = [m("a", 0, 2, 1.0, 0.5) for _ in range(5)]
        data = {"teams": {"a": {"matches": lucky, "summary": {}}, "b": {"matches": unlucky, "summary": {}}},
                "player_xg": {"p1": 3.0}, "player_xa": {}}
        europe = hub_view.across_europe({"pl": data})
        self.assertEqual(europe["scorers"][0]["value"], 10)
        self.assertEqual(europe["over"][0]["name"], "A")
        self.assertEqual(europe["over"][0]["luck"], 12.5)
        self.assertEqual(europe["under"][0]["name"], "B")
        self.assertEqual(europe["form"][0]["form_points"], 15)
        self.assertEqual(europe["league_scorers"]["pl"]["value"], 10)


if __name__ == "__main__":
    unittest.main()
