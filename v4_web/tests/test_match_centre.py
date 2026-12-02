"""Wide-screen layout: match centre (ESPN key events, team stats, commentary)
and the player page's home/away split and match log."""

import json
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_match_centre as mc
import espn_players as ep
import football_player_view as view
from routes.match import match_centre_poll

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "espn_players"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class MatchCentreParseTests(unittest.TestCase):
    def setUp(self):
        self.centre = mc.parse_match_centre(load("arsenal_mancity_summary"))

    def test_header(self):
        c = self.centre
        self.assertEqual((c["state"], c["status"]), ("post", "Full Time"))
        self.assertEqual((c["home"]["name"], c["home"]["score"], c["away"]["score"]), ("Arsenal", 2, 2))

    def test_key_events(self):
        goals = [e for e in self.centre["events"] if e["kind"] == "goal"]
        self.assertEqual([g["minute"] for g in goals], ["34'", "40'", "48'", "83'"])
        self.assertEqual([g["side"] for g in goals], ["away", "home", "away", "home"])
        kinds = {e["kind"] for e in self.centre["events"]}
        self.assertTrue({"goal", "yellow", "sub", "whistle"} <= kinds)
        self.assertNotIn("Kickoff", [e["text"] for e in self.centre["events"]])

    def test_team_stats(self):
        stats = {s["label"]: s for s in self.centre["stats"]}
        self.assertEqual((stats["Possession"]["home"], stats["Possession"]["away"]), (55.8, 44.2))
        self.assertEqual(stats["Shots"]["home"], 13)
        self.assertEqual(stats["Pass accuracy"]["home"], round(392 / 462 * 100, 1))  # not ESPN's rounded 0.8
        self.assertEqual(stats["Corners"]["home_share"], 67)

    def test_commentary_latest_first(self):
        commentary = self.centre["commentary"]
        self.assertTrue(commentary[0]["text"].startswith("Match ends"))
        self.assertLessEqual(len(commentary), mc.COMMENTARY_LIMIT)

    def test_bad_payload(self):
        with self.assertRaises(ep.ShapeError):
            mc.parse_match_centre({})
        with self.assertRaises(ep.ShapeError):
            mc.parse_match_centre({"header": {"competitions": [{"competitors": []}]}})

    def test_cache_lifetime_and_polling_follow_the_match(self):
        self.assertEqual(mc._ttl({"state": "in"}), mc.LIVE_TTL)
        self.assertEqual(mc._ttl({"state": "pre"}), mc.PRE_TTL)
        self.assertEqual(mc._ttl({"state": "post"}), mc.POST_TTL)
        self.assertEqual(match_centre_poll({"state": "in"}), 45)
        self.assertEqual(match_centre_poll({"state": "post"}), 0)
        self.assertEqual(match_centre_poll(None), 300)

    def test_ids_are_validated(self):
        with self.assertRaises(ValueError):
            mc.match_centre("12x", "pl")
        with self.assertRaises(ValueError):
            mc.match_centre("123", "mls")


class EspnLiveStateTests(unittest.TestCase):
    """The match page learns from ESPN that a match has started (football-data
    lags), so the header and the live model switch on."""

    def run_state(self, state, status="", clock=None, home=1, away=0):
        from unittest.mock import patch
        import espn_lineups
        from routes import match as route
        data = {"state": state, "status": status, "clock": clock,
                "home": {"score": home}, "away": {"score": away}}
        with patch.object(espn_lineups, "find_event", return_value={"id": "1"}),              patch.object(mc, "match_centre", return_value=data):
            return route.espn_live_state("Brentford", "Arsenal", "pl", "2026-12-02T20:15:00Z")

    def test_states(self):
        self.assertEqual(self.run_state("in", "Second Half", "67'"), ("In Play", 67, 1, 0))
        self.assertEqual(self.run_state("in", "First Half", "45'+2'"), ("In Play", 45, 1, 0))
        self.assertEqual(self.run_state("in", "Halftime", "45'")[:2], ("Half Time", 45))
        self.assertEqual(self.run_state("in", "Half Time", "45'"), ("Half Time", 45, 1, 0))
        self.assertEqual(self.run_state("post", "Full Time"), ("Finished", 90, 1, 0))
        self.assertIsNone(self.run_state("pre"))
        self.assertEqual(self.run_state("in", "", "", 0, 0), ("In Play", 1, 0, 0))


class EspnLivePollTests(unittest.TestCase):
    def poll(self, data, event={"id": "1"}):
        from unittest.mock import patch
        import espn_lineups
        from routes import match as route
        with patch.object(espn_lineups, "find_event", return_value=event),              patch.object(mc, "match_centre", return_value=data):
            return route.espn_live_payload("Brentford", "Arsenal", "pl", None)

    def data(self, state, status="", clock=None):
        return {"state": state, "status": status, "clock": clock, "home": {"score": 0}, "away": {"score": 2}}

    def test_payloads(self):
        live = self.poll(self.data("in", "Second Half", "67'"))
        self.assertEqual((live["match_status"], live["live_minute"], live["minute_str"], live["away_score"]),
                         ("In Play", 67, "67", 2))
        self.assertEqual(self.poll(self.data("in", "Halftime", "45'"))["minute_str"], "HT")
        self.assertEqual(self.poll(self.data("post", "Full Time"))["match_status"], "Finished")
        self.assertEqual(self.poll(self.data("pre"))["match_status"], "Not Started")

    def test_unknown_match_falls_back(self):
        self.assertIsNone(self.poll(None, event=None))


class PlayerWideExtrasTests(unittest.TestCase):
    def test_home_away_split(self):
        log = ep.parse_gamelog(load("odegaard_gamelog"))
        splits = view.home_away_split(log, goalkeeper=False)
        self.assertEqual([s["label"] for s in splits], ["Home", "Away"])
        self.assertEqual(sum(s["played"] for s in splits), len(log["matches"]))
        home = splits[0]
        self.assertEqual(sum(home["record"].values()), home["played"])
        self.assertEqual([f[0] for f in home["figures"]], ["Goals", "Assists", "Shots per match"])

    def test_keeper_split_and_log_columns(self):
        log = ep.parse_gamelog(load("raya_gamelog"))
        splits = view.home_away_split(log, goalkeeper=True)
        self.assertEqual([f[0] for f in splits[0]["figures"]], ["Saves", "Conceded", "Clean sheets"])
        rows = view.form_rows(log, "Arsenal", "pl", [], goalkeeper=True, limit=60)
        table = view.match_log(rows, goalkeeper=True)
        self.assertEqual(table["columns"][0], ("clean_sheet", "CS"))
        self.assertEqual(len(table["rows"]), len(log["matches"]))
        self.assertEqual(view.home_away_split(None, False), [])


if __name__ == "__main__":
    unittest.main()
