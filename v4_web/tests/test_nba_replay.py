"""Court replay timeline (NBA replay plan R1)."""

import json
import sys
import unittest
from collections import Counter
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import math

import espn_nba
import nba_replay
import nba_replay_ten

FULL = espn_nba.parse_summary(json.loads(
    (WEB_ROOT / "tests" / "fixtures" / "espn_nba" / "summary_full.json").read_text(encoding="utf-8")))
REPLAY = nba_replay.build(FULL["plays"], FULL["teams"], FULL["box"])
EVENTS = REPLAY["events"]


class ClassifyTests(unittest.TestCase):
    def test_kinds(self):
        c = lambda t, **kw: nba_replay.classify({"type": t, **kw})   # noqa: E731
        self.assertEqual(c("Alley Oop Dunk Shot", shooting=True), ("shot", "oop_dunk"))
        self.assertEqual(c("Running Dunk Shot", shooting=True), ("shot", "dunk"))
        self.assertEqual(c("Driving Finger Roll Layup", shooting=True), ("shot", "layup"))
        self.assertEqual(c("Step Back Jump Shot", shooting=True), ("shot", "jumper"))
        self.assertEqual(c("Free Throw - 2 of 2"), ("ft", None))
        self.assertEqual(c("Offensive Rebound"), ("reb", "off"))
        self.assertEqual(c("Shooting Foul"), ("foul", "shooting"))
        self.assertEqual(c("Offensive Foul Turnover"), ("to", "quiet"))
        self.assertEqual(c("Offensive Foul"), ("foul", "offensive"))
        self.assertEqual(c("Shot Clock Turnover"), ("to", "shotclock"))
        self.assertEqual(c("Flagrant Foul Type 1"), ("foul", "flagrant"))
        self.assertEqual(c("Double Technical Foul"), ("foul", "tech"))
        self.assertEqual(c("Full Timeout", team="DET"), ("timeout", None))
        self.assertEqual(c("Ref-Initiated Review (Overturned)"), ("review", "overturned"))
        self.assertEqual(c("Coach's Challenge (Overturned)"), ("review", "overturned"))
        self.assertEqual(c("Defensive Goaltending"), ("violation", "goaltending"))
        self.assertEqual(c("End Period"), ("qend", None))
        self.assertEqual(c("Jumpball"), ("jump", None))


class TimelineTests(unittest.TestCase):
    def test_every_play_becomes_an_event(self):
        self.assertEqual(len(EVENTS), len(FULL["plays"]))
        self.assertEqual(EVENTS[0]["k"], "jump")
        self.assertEqual(EVENTS[0]["d"], "tip")
        self.assertEqual(EVENTS[-1]["k"], "end")
        self.assertEqual((EVENTS[-1]["a"], EVENTS[-1]["h"]), (89, 97))

    def test_lineups_are_five_a_side_and_include_the_players_in_each_play(self):
        on, bad, total = None, 0, 0
        for e in EVENTS:
            if "on" in e:
                on = e["on"]
                self.assertEqual((len(on["away"]), len(on["home"])), (5, 5), e["txt"])
            if e["k"] in ("shot", "reb", "foul", "to", "ft") and on:
                for w in e.get("who", []):
                    side = REPLAY["players"].get(w, {}).get("sd")
                    if side:
                        total += 1
                        bad += w not in on[side]
        self.assertGreater(total, 200)
        self.assertLessEqual(bad / total, 0.02)

    def test_spots_are_on_the_court_at_the_right_end(self):
        for e in EVENTS:
            if "x" in e:
                self.assertTrue(0 <= e["x"] <= 94 and 0 <= e["y"] <= 50, e)
            if e["k"] == "shot":
                self.assertIn("x", e)
                attacking_left = e["sd"] == "away"
                self.assertEqual(e["x"] < 47, attacking_left, e["txt"])
        fts = [e for e in EVENTS if e["k"] == "ft"]
        self.assertTrue(all(e["x"] in (19.0, 75.0) for e in fts))

    def test_shot_clock_estimate(self):
        self.assertEqual(EVENTS[0]["sc"], 24.0)
        self.assertTrue(all(0 <= e["sc"] <= 24 for e in EVENTS))
        violations = [e for e in EVENTS if e["k"] == "to" and e["d"] == "shotclock"]
        self.assertTrue(violations)
        self.assertTrue(all(e["sc"] == 0 for e in violations))
        for e, nxt in zip(EVENTS, EVENTS[1:]):
            if e["k"] == "reb" and e["d"] == "off" and nxt["q"] == e["q"]:
                self.assertLessEqual(nxt["sc"], 14.0)

    def test_fouls_timeouts_and_roles(self):
        counted = Counter(e["sd"] for e in EVENTS if e["k"] == "foul" and e["d"] in nba_replay.DEFENSIVE_FOULS)
        self.assertGreater(sum(counted.values()), 20)
        self.assertTrue(all(0 <= n <= 7 for e in EVENTS for n in e["tl"]))
        self.assertTrue(any("ast" in e for e in EVENTS))
        self.assertTrue(any("stl" in e for e in EVENTS))
        subs = [e for e in EVENTS if e["k"] == "sub"]
        self.assertTrue(all("in" in e and "out" in e and "on" in e for e in subs))

    def test_no_plays(self):
        self.assertIsNone(nba_replay.build([], FULL["teams"], FULL["box"]))


class ReboundSpotTests(unittest.TestCase):
    def test_copied_rebound_spots_are_estimated_near_the_rim(self):
        rebounds = [(a, b) for a, b in zip(EVENTS, EVENTS[1:]) if b["k"] == "reb" and a["k"] == "shot" and "x" in a]
        self.assertTrue(rebounds)
        for shot, reb in rebounds:
            if reb.get("est"):
                rim_x = 5.25 if shot["sd"] == "away" else 88.75
                self.assertLess(abs(reb["x"] - rim_x), abs(shot["x"] - rim_x) + 0.01)


class AllTenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.replay = nba_replay.build(FULL["plays"], FULL["teams"], FULL["box"])
        nba_replay_ten.scenes(cls.replay)
        cls.events = cls.replay["events"]
        cls.players = cls.replay["players"]

    def test_ten_on_court_inside_the_lines(self):
        for e in self.events:
            self.assertEqual(len(e["tp"]), 10, e["txt"])
            sides = Counter(self.players[pid]["sd"] for pid in e["tp"])
            self.assertEqual(sides, Counter({"home": 5, "away": 5}))
            for x, y in e["tp"].values():
                self.assertTrue(0 <= x <= 188 and 0 <= y <= 100)

    def test_the_player_in_the_play_is_at_the_real_spot(self):
        checked = 0
        for e in self.events:
            actor = (e.get("who") or [None])[0]
            if e["k"] in ("shot", "to", "foul") and "x" in e and actor in e["tp"]:
                x, y = e["tp"][actor]
                self.assertLessEqual(math.hypot(x / 2 - e["x"], y / 2 - e["y"]), 1, e["txt"])
                checked += 1
        self.assertGreater(checked, 150)

    def test_attackers_are_at_the_attacking_end(self):
        for e in self.events:
            if e["k"] in ("shot", "to") and e.get("o"):
                xs = [p[0] / 2 for pid, p in e["tp"].items() if self.players[pid]["sd"] == e["o"]]
                mean = sum(xs) / len(xs)
                self.assertTrue(mean < 47 if e["o"] == "away" else mean > 47, e["txt"])

    def test_free_throw_and_timeout_layouts(self):
        ft = next(e for e in self.events if e["k"] == "ft")
        x, _y = ft["tp"][ft["who"][0]]
        self.assertIn(x / 2, (19.0, 75.0))
        to = next(e for e in self.events if e["k"] == "timeout")
        self.assertTrue(all(p[1] / 2 < 12 for p in to["tp"].values()))       # at the bench side

    def test_ball_path_into_shots(self):
        shots = [e for e in self.events if e["k"] == "shot"]
        self.assertGreater(sum("bp" in e for e in shots), 0.9 * len(shots))
        for e in shots:
            if "bp" not in e:
                continue
            self.assertEqual(e["bp"][-1][2], e["who"][0])                     # the shooter carries it last
            self.assertTrue(all(step[2] for step in e["bp"][1:]), e["txt"])    # never a ball without a player
            if e.get("ast"):
                self.assertIn(e["tp"][e["ast"]] + [e["ast"]], e["bp"])

    def test_inbound_after_a_made_basket(self):
        for prev, e in zip(self.events, self.events[1:]):
            if prev["k"] == "shot" and prev.get("m") and e["k"] == "shot" and e.get("o") != prev.get("o") and "bp" in e:
                self.assertEqual(e["bp"][1][:2], e["bp"][0][:2])                  # picked up where it lies
                self.assertTrue(any(s[0] / 2 < 0 or s[0] / 2 > 94 for s in e["bp"]), e["bp"])   # carried out behind the baseline
                break
        else:
            self.fail("no made basket followed by the other team's shot")


class MatchViewTests(unittest.TestCase):
    def test_build_includes_the_replay(self):
        import nba_match_view
        m = nba_match_view.build(FULL, FULL["teams"]["home"]["code"], FULL["teams"]["away"]["code"])
        self.assertEqual(len(m["replay"]["events"]), len(FULL["plays"]))


if __name__ == "__main__":
    unittest.main()
