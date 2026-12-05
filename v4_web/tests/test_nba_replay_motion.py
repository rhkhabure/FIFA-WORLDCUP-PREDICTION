"""The "All ten" movement planner against the rulebook (docs/REPLAY_PLAYER_LOGIC.md)."""

import copy
import gzip
import json
import math
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

import espn_nba
import nba_replay
import nba_replay_motion as motion
from check_replay_motion import TICK, check, pos, seg

FIX = WEB_ROOT / "tests" / "fixtures" / "espn_nba"


def built(summary):
    r = nba_replay.build(summary["plays"], summary["teams"], summary["box"])
    motion.plan(r)
    return r


MEM_DET = espn_nba.parse_summary(json.loads((FIX / "summary_full.json").read_text(encoding="utf-8")))
with gzip.open(FIX / "summary_sas_dal.json.gz", "rt", encoding="utf-8") as fh:
    SAS_DAL = espn_nba.parse_summary(json.load(fh))


class PhysicsTests(unittest.TestCase):
    def test_travel_and_profile(self):
        t, k = motion.travel(40, motion.RUN)
        self.assertAlmostEqual(t, 40 / motion.RUN + motion.RUN / motion.ACCEL, places=6)
        s = [0, t, 0, 0, 40, 0, k]
        self.assertEqual(motion.profile(s, 0), (0, 0))
        self.assertAlmostEqual(motion.profile(s, t)[0], 40)
        self.assertAlmostEqual(motion.profile(s, t / 2)[0], 20, places=6)
        cut = s + [t / 2]                                    # cut short: he stops where he was
        self.assertAlmostEqual(motion.profile(cut, t)[0], 20, places=6)

    def test_track_arrive_respects_top_speed(self):
        tr = motion.Track((0.0, 0.0))
        when = tr.arrive(0.0, (90.0, 0.0), 1.0)              # 90 ft in a second: impossible
        self.assertGreater(when, 90 / motion.SPRINT)


class RulebookTests(unittest.TestCase):
    """Rulebook section 1, on two real games."""

    def assert_clean(self, replay):
        rep = check(replay)
        for key in ("too_fast", "jumps", "ball_gaps", "bad_catch", "bad_throw", "off_spot", "holder_off_court"):
            self.assertEqual(rep[key], [], key)
        self.assertLessEqual(rep["max_speed"], 28.0)

    def test_mem_det(self):
        self.assert_clean(built(MEM_DET))

    def test_sas_dal(self):
        self.assert_clean(built(SAS_DAL))

    def test_every_play_has_a_script(self):
        r = built(SAS_DAL)
        self.assertTrue(all("mv" in e and e["mv"]["d"] > 0 for e in r["events"]))
        tags = {e["mv"].get("tag") for e in r["events"]}
        self.assertTrue({"HALF COURT", "FAST BREAK", "FREE THROWS", "TIMEOUT"} <= tags)


class SceneTests(unittest.TestCase):
    """Rulebook section 11 test scenes."""

    @classmethod
    def setUpClass(cls):
        cls.r = built(SAS_DAL)
        cls.ev = cls.r["events"]
        cls.players = cls.r["players"]

    def tracks(self, e):
        return {pid: [seg(s) for s in segs] for pid, segs in e["mv"]["p"].items()}

    def find(self, start):
        return next(i for i, e in enumerate(self.ev) if e["txt"].startswith(start))

    def test_breakaway_castle_to_harper(self):
        i = self.find("Dylan Harper makes two point shot (Stephon Castle")
        e = self.ev[i]
        self.assertIn(e["mv"]["tag"], ("BREAKAWAY", "FAST BREAK"))
        tr = self.tracks(e)
        rel = e["mv"]["a"] * TICK
        harper = e["who"][0]
        rim = (5.25, 25) if e["sd"] == "away" else (88.75, 25)
        h = pos(tr[harper], rel)
        defenders = [p for p, v in self.players.items() if v["sd"] != e["sd"] and p in tr]
        for d in defenders:
            p = pos(tr[d], rel)
            self.assertGreater(math.hypot(p[0] - rim[0], p[1] - rim[1]), math.hypot(h[0] - rim[0], h[1] - rim[1]))
        # he leaked out while Kyrie's shot was in the air
        miss = self.ev[self.find("Kyrie Irving misses 24-foot")]
        self.assertIn(harper, miss["mv"]["p"])

    def test_rebounder_collects_the_loose_ball(self):
        for i, e in enumerate(self.ev):
            if e["k"] == "reb" and e.get("who"):
                b = e["mv"]["b"]
                holds = [kf for kf in b if kf[0] == "h"]
                self.assertTrue(holds and holds[-1][3] == e["who"][0], e["txt"])

    def test_inbound_after_a_basket(self):
        i = next(i for i, e in enumerate(self.ev) if e["k"] == "shot" and e.get("m") and i + 1 < len(self.ev)
                 and self.ev[i + 1]["k"] == "shot" and self.ev[i + 1]["sd"] != e["sd"])
        nxt = self.ev[i + 1]
        holds = [kf for kf in nxt["mv"]["b"] if kf[0] == "h"]
        tr = self.tracks(nxt)
        inbounder = holds[0][3]
        out = pos(tr[inbounder], holds[0][2] * TICK)                      # where he passes it in from
        self.assertTrue(out[0] < 0 or out[0] > 94 or out[1] < 0 or out[1] > 50, out)

    def test_shooters_jump(self):
        shots = [e for e in self.ev if e["k"] == "shot" and e.get("who")]
        self.assertTrue(all(any(j[0] == e["who"][0] for j in e["mv"].get("j", [])) for e in shots))


class EasterEggTests(unittest.TestCase):
    def test_elevator_doors_for_curry(self):
        s = copy.deepcopy(SAS_DAL)
        r = nba_replay.build(s["plays"], s["teams"], s["box"])
        e = next(x for x in r["events"] if x["k"] == "shot" and x.get("m") and x.get("th") and x.get("ast"))
        side = e["sd"]
        r["teams"][side]["code"] = "GSW"
        r["players"][e["who"][0]]["f"] = "Stephen Curry"
        motion.plan(r)
        self.assertEqual(e["mv"].get("egg"), "elevator")
        self.assertEqual(e["mv"].get("tag"), "ELEVATOR DOORS")
        self.assertEqual(check(r)["off_spot"], [])


if __name__ == "__main__":
    unittest.main()
