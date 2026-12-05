"""Pre-game warm-up players (NBA replay plan section 12)."""

import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import nba_warmup


STATS = [{"PLAYER_ID": i, "PLAYER_NAME": n, "MIN": m, "GP": 10} for i, n, m in (
    (1, "Ana Guard", 36.1), (2, "Bo Wing", 34.0), (3, "Cy Center", 31.5), (4, "Dee Forward", 30.2),
    (5, "Ed Hurt", 35.0), (6, "Fin Bench", 22.0), (7, "Gus Deep", 12.0))]
ROSTER = [{"PLAYER_ID": 1, "POSITION": "G", "NUM": "0"}, {"PLAYER_ID": 3, "POSITION": "C", "NUM": "33"},
          {"PLAYER_ID": 4, "POSITION": "F-C", "NUM": "4"}, {"PLAYER_ID": 6, "POSITION": "G-F", "NUM": "6"}]


class WarmupTests(unittest.TestCase):
    def test_likely_five_by_minutes_without_injured(self):
        five = nba_warmup.likely_five(STATS, ROSTER, [{"name": "Ed Hurt", "status": "Out"}, {"name": "Bo Wing", "status": "Day-To-Day"}])
        self.assertEqual([p["name"] for p in five], ["Ana Guard", "Bo Wing", "Cy Center", "Dee Forward", "Fin Bench"])
        self.assertEqual([p["pos"] for p in five], ["G", "F", "C", "F", "G"])

    def test_confirmed_five(self):
        box = {"players": [{"personId": i, "name": f"P{i}", "starter": "1" if i <= 5 else "0", "position": "PG" if i == 1 else "C"}
                           for i in range(1, 9)]}
        five = nba_warmup.confirmed_five(box)
        self.assertEqual(len(five), 5)
        self.assertEqual(five[0]["pos"], "G")
        self.assertEqual(nba_warmup.confirmed_five({"players": [{"personId": 1, "starter": "0"}]}), [])

    def test_lineup_json(self):
        five = nba_warmup.likely_five(STATS, ROSTER, [])
        d = nba_warmup.lineup_json({"away": five, "home": []}, {"away": {"ana guard": "https://img/a.png"}},
                                   {"away": {"code": "AAA"}, "home": {"code": "BBB"}}, False, "2026-12-06T00:30:00Z")
        self.assertEqual(len(d["five"]["away"]), 5)
        self.assertEqual(d["players"]["1"]["n"], "A. Guard")
        self.assertEqual(d["players"]["1"]["h"], "https://img/a.png")
        self.assertFalse(d["confirmed"])


if __name__ == "__main__":
    unittest.main()
