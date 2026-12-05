"""NBA prediction history view (NBA history plan H1)."""

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import nba_history_view as view

LAL, BOS, DEN, MIA = 1610612747, 1610612738, 1610612743, 1610612748
NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)


def row(gid, home, away, p, hs=None, as_=None, tip="2026-12-01T01:00:00Z", verified=True):
    return {"game_id": gid, "home_team_id": home, "away_team_id": away, "home_win_prob": p,
            "home_score": hs, "away_score": as_, "game_time_utc": tip, "ok": verified}


def build(rows, replay=None):
    return view.build(rows, replay or {}, lambda r: r["ok"], NOW)


class GameTests(unittest.TestCase):
    def test_swapped_row_is_turned_round(self):
        # Saved as LAL home with 70%, but BOS was really at home; scores follow the row.
        gs = view.games([row("1", LAL, BOS, 0.7, 110, 100)], {"1": {"corrected_home_prob": 0.45}},
                        lambda r: True, NOW)
        g = gs[0]
        self.assertEqual((g["home"], g["away"]), ("BOS", "LAL"))
        self.assertEqual((g["home_score"], g["away_score"]), (100, 110))
        self.assertEqual((g["p_home"], g["pick"], g["state"]), (0.3, "LAL", "right"))
        self.assertEqual(g["corrected_home"], 0.45)
        self.assertEqual(g["confs"], "East West")

    def test_states(self):
        gs = {g["game_id"]: g["state"] for g in view.games([
            row("a", LAL, BOS, 0.6, 100, 90), row("b", LAL, BOS, 0.6, 90, 100),
            row("c", LAL, BOS, 0.6, tip="2026-12-06T01:00:00Z"), row("d", LAL, BOS, 0.6),
            row("e", LAL, BOS, 0.6, 100, 90, verified=False), row("f", 0, BOS, 0.5)], {}, lambda r: r["ok"], NOW)}
        self.assertEqual(gs, {"a": "right", "b": "wrong", "c": "upcoming", "d": "pending", "e": "unverified"})


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.rows = [
            row("1", LAL, BOS, 0.8, 110, 100, "2026-11-10T01:00:00Z"),   # right, home won
            row("2", DEN, MIA, 0.75, 90, 100, "2026-11-11T01:00:00Z"),   # wrong, away won
            row("3", BOS, DEN, 0.4, 95, 105, "2026-11-12T01:00:00Z"),    # right (away pick), away won
            row("4", MIA, LAL, 0.55, 101, 99, "2026-11-13T01:00:00Z"),   # right, home won
            row("5", LAL, MIA, 0.9, 80, 100, "2026-11-14T01:00:00Z", verified=False),
        ]

    def test_tiles(self):
        t = build(self.rows)["tiles"]
        self.assertEqual((t["played"], t["right"], t["pct"]), (4, 3, 75.0))
        self.assertEqual((t["baseline"], t["edge"]), (50.0, 25.0))
        self.assertEqual((t["run"], t["run_state"]), (2, "right"))
        self.assertAlmostEqual(t["brier"], (0.04 + 0.5625 + 0.16 + 0.2025) / 4, places=3)
        self.assertEqual(t["brier_vs_coin"], "better")

    def test_corrected_model_is_scored_on_the_same_games(self):
        t = build(self.rows, {"2": {"corrected_home_prob": 0.3}})["tiles"]
        # Game 2 turned round: MIA home won at 25%, corrected gives MIA 30%, still wrong.
        self.assertEqual((t["corrected_right"], t["replayed"]), (3, 1))

    def test_calibration_and_teams(self):
        b = build(self.rows)
        cal = {c["label"]: c for c in b["calibration"]}
        self.assertEqual((cal["70–80%"]["n"], cal["70–80%"]["won"]), (1, 0))
        self.assertEqual((cal["80% +"]["n"], cal["80% +"]["won"]), (1, 100))
        self.assertEqual((cal["50–60%"]["n"], cal["60–70%"]["n"]), (1, 1))   # a 40% home pick is a 60% away pick
        lal = next(t for t in b["teams"]["all"] if t["code"] == "LAL")
        self.assertEqual((lal["right"], lal["n"]), (2, 2))

    def test_line_highlights_days(self):
        b = build(self.rows)
        self.assertEqual([p["pct"] for p in b["season_line"]], [100.0, 50.0, 66.7, 75.0])
        self.assertEqual(b["highlights"]["best"][0]["game_id"], "1")
        self.assertEqual(b["highlights"]["worst"][0]["game_id"], "2")
        self.assertEqual(b["days"][0]["games"][0]["game_id"], "4")
        self.assertEqual(len(b["unverified"]), 1)
        self.assertNotIn("5", [g["game_id"] for d in b["days"] for g in d["games"]])

    def test_empty(self):
        self.assertEqual(build([])["tiles"], {"played": 0})


class PageRenderTests(unittest.TestCase):
    def test_page_renders(self):
        from routes import nba as nba_routes

        class FakeRequest:
            url = type("U", (), {"path": "/nba/history", "query": ""})()
            query_params, cookies, headers = {}, {}, {}
            state = type("S", (), {})()

            def url_for(self, name, **params):
                return f"/{name}/{params.get('path', '')}"
        t = SummaryTests()
        t.setUp()
        rows = t.rows + [row("9", LAL, BOS, 0.6, tip="2026-12-06T01:00:00Z")]
        ctx = {**build(rows, {"2": {"corrected_home_prob": 0.3}}), "request": FakeRequest(), "now_eat": "SATURDAY 05 DECEMBER",
               "nba_pregame_caveat": True}
        html = nba_routes.templates.env.get_template("nba_history.html").render(ctx)
        for needle in ("Prediction history", "Our record", "Corrected model", "Brier score", "Lower is better",
                       "When we say 70%, does it happen?", "Accuracy through the season", "How well we read each team",
                       "Called it", "Worst misses", "Coming up", "Every pick, game by game", "older picks, not counted",
                       'data-testid="nba-pregame-caveat"', "/nba/match?game_id=1"):
            self.assertIn(needle, html, needle)


if __name__ == "__main__":
    unittest.main()
