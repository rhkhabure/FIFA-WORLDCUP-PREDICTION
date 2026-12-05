"""NBA match dashboard (NBA match plan M1-M4): ESPN game summary parsing,
the page sections, the corrected-replay lookup, the private benchmark and
a full render of the page."""

import json
import sqlite3
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_nba
import nba_benchmark
import nba_match_view as mv

FIX = WEB_ROOT / "tests" / "fixtures" / "espn_nba"


def load(name):
    return espn_nba.parse_summary(json.loads((FIX / name).read_text(encoding="utf-8")))


FULL = load("summary_full.json")      # MEM @ DET, final 89-97, 2 Dec 2026
PRE = load("summary_pre.json")        # WAS @ MIA, before tip-off


class SummaryParseTests(unittest.TestCase):
    def test_final_game(self):
        t = FULL["teams"]
        self.assertEqual((t["home"]["code"], t["away"]["code"], t["home"]["score"], t["away"]["score"]), ("DET", "MEM", 97, 89))
        self.assertEqual(sum(t["home"]["quarters"]), 97)
        self.assertEqual(len(FULL["plays"]), 524)
        self.assertEqual(FULL["info"]["attendance"], 17933)
        self.assertIn("Scott Foster", FULL["info"]["officials"])
        self.assertTrue(FULL["recap"]["url"].startswith("http://www.espn.com/nba/recap"))
        self.assertEqual(FULL["odds"]["home_ml"], -161)
        self.assertIsNone(FULL["espn_pregame_home"])
        self.assertTrue(all(p["espn_wp"] is not None for p in FULL["plays"]))

    def test_box_score(self):
        det = FULL["box"]["DET"]
        jenkins = next(p for p in det["players"] if p["name"] == "Daniss Jenkins")
        self.assertEqual((jenkins["points"], jenkins["starter"]), (24, True))
        self.assertEqual(det["stats"]["leadChanges"], "13")

    def test_buzzer_reads_0_00(self):
        ends = [p for p in FULL["plays"] if p["type"] == "End Period"]
        self.assertTrue(ends and all(p["clock"] == "0:00" for p in ends))

    def test_pre_game(self):
        self.assertEqual(PRE["state"], "pre")
        self.assertEqual(PRE["espn_pregame_home"], 0.76)
        self.assertEqual(len(PRE["last_five"]["MIA"]), 5)
        self.assertEqual(PRE["plays"], [])


class ViewTests(unittest.TestCase):
    def test_market_probability_removes_the_margin(self):
        self.assertAlmostEqual(mv.american_to_prob(-161), 0.6169, places=3)
        self.assertAlmostEqual(mv.american_to_prob("+136"), 0.4237, places=3)
        m = mv.market_probability({"home_ml": -161, "away_ml": 136})
        self.assertAlmostEqual(m["home"] + m["away"], 1.0, places=3)
        self.assertGreater(m["margin"], 0)
        self.assertIsNone(mv.market_probability({"home_ml": None, "away_ml": 120}))

    def test_comparison_marks_the_better_side(self):
        rows = {r["label"]: r for r in mv.comparison(FULL["box"], "DET", "MEM")}
        self.assertEqual(rows["Rebounds"]["better"], "away")            # MEM 52, DET 33
        self.assertEqual(rows["Turnovers"]["better"], "home")           # fewer is better
        self.assertEqual(rows["Field goal %"]["home_share"] + rows["Field goal %"]["away_share"], 100)
        pre = mv.comparison(PRE["box"], "MIA", "WAS", mv.SEASON_COMPARISON)
        self.assertEqual(pre[0]["label"], "Points per game")

    def test_box_tables(self):
        box = mv.box_tables(FULL["box"], "DET", "MEM")
        self.assertEqual(box["home"]["totals"]["points"], 97)
        self.assertEqual(box["away"]["totals"]["points"], 89)
        self.assertEqual(len(box["home"]["starters"]), 5)
        jenkins = next(r for r in box["home"]["starters"] if r["name"] == "Daniss Jenkins")
        self.assertIn("points", jenkins["leads"])                      # 24, the game high
        self.assertEqual(mv.box_tables(PRE["box"], "MIA", "WAS"), {})

    def test_shots_attack_opposite_baskets(self):
        shots = mv.game_shots(FULL["shots"], FULL["teams"])
        self.assertTrue(all(p["x"] < 47 for p in shots["points"] if p["side"] == "away"))
        self.assertTrue(all(p["x"] > 47 for p in shots["points"] if p["side"] == "home"))
        self.assertEqual(sum(z["att"] for z in shots["zones"]["home"]), shots["attempts"]["home"])

    def test_flow_runs_and_moments(self):
        plays = FULL["plays"]
        worm = mv.margin_worm(plays)
        self.assertEqual(len(worm["bars"]), 48)
        self.assertEqual(worm["bars"][-1]["margin"], 8)                # DET by 8
        runs = mv.runs(plays)
        self.assertIn(("away", 14), [(r["side"], r["points"]) for r in runs])
        feed = mv.play_feed(plays, FULL["teams"], runs)
        self.assertEqual(sum(r["lead_change"] for r in feed), 13)      # ESPN's team stat says 13
        moments = mv.key_moments(plays, FULL["teams"], runs)
        kinds = [m["kind"] for m in moments]
        self.assertIn("go-ahead", kinds)
        self.assertEqual(kinds[-1], "quarter")                         # "Final" closes the list
        self.assertEqual([m["i"] for m in moments], sorted(m["i"] for m in moments))
        mem_run = next(m for m in moments if m["title"].startswith("MEM 14"))
        self.assertIn("MEM largest lead: 10", mem_run["also"])

    def test_build_refuses_the_wrong_game(self):
        self.assertIsNone(mv.build(FULL, "MEM", "DET"))                # sides reversed
        built = mv.build(FULL, "DET", "MEM")
        self.assertEqual(built["feed_scoring"], sum(1 for p in FULL["plays"] if p["scoring"]))
        self.assertEqual([b["label"] for b in built["bands"]], ["Q1", "Q2", "Q3", "Q4"])


class PreGameTests(unittest.TestCase):
    def test_rest_days_use_us_dates(self):
        # MIA last played 2 Dec 00:30 UTC (1 Dec in the US); this game is 4 Dec 00:30 UTC (3 Dec in the US).
        self.assertEqual(mv.build(PRE, "MIA", "WAS")["rest"], {"MIA": 1, "WAS": 2})
        b2b = [{"when": "2026-12-03T00:30Z", "date": "2026-12-03"}]
        self.assertEqual(mv.rest_days(b2b, "2026-12-04T00:30Z"), 0)      # US 2 Dec, then US 3 Dec
        self.assertIsNone(mv.rest_days([], "2026-12-04T00:30Z"))

    def test_leaders_and_meetings(self):
        mia = PRE["leaders"]["MIA"]
        giannis = next(p for p in mia if p["name"] == "Giannis Antetokounmpo")
        self.assertEqual([s["label"] for s in giannis["stats"]], ["Points", "Rebounds"])   # one card, two stats
        meets = mv.build(PRE, "MIA", "WAS")["meetings"]
        self.assertEqual(len(meets), 4)
        self.assertEqual(meets[0]["label"], "Fri 04 Dec")                  # EAT


class FinalGameExtrasTests(unittest.TestCase):
    def test_player_of_the_game_and_numbers(self):
        b = mv.build(FULL, "DET", "MEM")
        potg = b["potg"]
        self.assertEqual(potg["game_score"], max(mv.game_score(p) for code in ("DET", "MEM")
                                                 for p in FULL["box"][code]["players"] if not p["dnp"] and p["minutes"]))
        self.assertIsNotNone(potg["chart"])
        nums = {n["label"]: n for n in b["numbers"]}
        self.assertEqual(nums["Lead changes"]["value"], 13)
        self.assertEqual((nums["Biggest run"]["away"], nums["Biggest run"]["home"]), (14, 11))
        self.assertEqual(mv.build(PRE, "MIA", "WAS")["numbers"], [])

    def test_game_score_formula(self):
        line = {"points": 20, "fg": "8-15", "ft": "4-5", "oreb": 2, "dreb": 6, "rebounds": 8, "steals": 1,
                "assists": 5, "blocks": 1, "fouls": 2, "turnovers": 3}
        # 20 + 3.2 - 10.5 - 0.4 + 1.4 + 1.8 + 1 + 3.5 + 0.7 - 0.8 - 3
        self.assertEqual(mv.game_score(line), 16.9)


class HeadToHeadTests(unittest.TestCase):
    def test_tallies_this_season_and_history(self):
        from unittest import mock
        import nba_h2h
        history = (("2026-03-07", "2025-26", 1, 2, 125, 116, False), ("2025-12-14", "2025-26", 1, 2, 120, 117, False),
                   ("2024-04-01", "2023-24", 2, 1, 110, 100, True))
        this = [{"state": "post", "date": "2026-11-20T00:00Z", "home": "BBB", "away": "AAA", "home_score": 99, "away_score": 101}]
        with mock.patch.object(nba_h2h, "_history", return_value=history):
            h = nba_h2h.head_to_head(1, 2, "AAA", "BBB", this)
        self.assertEqual(h["all"], {"AAA": 3, "BBB": 1, "games": 4})
        self.assertEqual(h["latest"]["winner"], "AAA")                  # this season's meeting is newest
        self.assertEqual(h["playoffs"]["games"], 1)
        self.assertEqual(h["strip"][-1]["date"], "2026-11-20")          # oldest first, newest last
        with mock.patch.object(nba_h2h, "_history", return_value=()):
            self.assertIsNone(nba_h2h.head_to_head(1, 2, "AAA", "BBB", []))


class ReplayLookupTests(unittest.TestCase):
    def test_corrected_replay_for(self):
        import nba_predictions
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE nba_corrected_replay (game_id TEXT PRIMARY KEY, true_home_team_id INTEGER, "
                     "true_away_team_id INTEGER, logged_row_home_prob REAL, corrected_home_prob REAL, "
                     "true_home_won INTEGER, game_time_utc TEXT, method TEXT, replayed_at TEXT)")
        conn.execute("INSERT INTO nba_corrected_replay VALUES ('g', 765, 763, 0.6656, 0.6137, 1, 'x', 'm', 'y')")
        old = nba_predictions._db
        nba_predictions._db = conn
        try:
            r = nba_predictions.corrected_replay_for("g")
            missing = nba_predictions.corrected_replay_for("other")
        finally:
            nba_predictions._db = old
        self.assertEqual((r["home_prob"], r["right"]), (0.6137, True))
        self.assertAlmostEqual(r["logged_true_home_prob"], 0.3344, places=4)
        self.assertIsNone(missing)


class BenchmarkTests(unittest.TestCase):
    def test_espn_numbers(self):
        self.assertEqual(nba_benchmark.espn_numbers(PRE)[:2], (0.76, "projection"))
        espn, source, market = nba_benchmark.espn_numbers(FULL)
        self.assertEqual(source, "first-play")
        self.assertAlmostEqual(market, 0.5928, places=3)

    def test_record_upcoming_only_saves_verified_picks_in_the_window(self):
        conn = sqlite3.connect(":memory:")
        now = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc)
        base = {"status": "pre", "pregame_verified": True, "home_tricode": "MIA", "away_tricode": "WAS",
                "home_win_prob": 0.7}
        games = [{**base, "game_id": "soon", "game_time_utc": "2026-12-04T00:30:00Z"},
                 {**base, "game_id": "late", "game_time_utc": "2026-12-05T00:30:00Z"},
                 {**base, "game_id": "unverified", "pregame_verified": False, "game_time_utc": "2026-12-04T00:30:00Z"}]
        espn = {g["game_id"]: {"id": "e"} for g in games}
        saved = nba_benchmark.record_upcoming(conn, games, espn, lambda _e: PRE, now=now)
        self.assertEqual(saved, 1)
        row = conn.execute("SELECT game_id, our_home_prob, espn_home_prob, espn_source FROM nba_benchmarks").fetchall()
        self.assertEqual(row, [("soon", 0.7, 0.76, "projection")])
        self.assertEqual(nba_benchmark.record_upcoming(None, games, espn, lambda _e: PRE, now=now), 0)


class PageRenderTests(unittest.TestCase):
    """The whole page renders for a final and a pre-game game."""

    def render(self, status, summary, home, away, replay=None):
        from routes import nba as nba_routes

        class FakeRequest:
            url = type("U", (), {"path": "/nba/match", "query": ""})()
            query_params = {}
            cookies = {}
            headers = {}
            state = type("S", (), {})()

            def url_for(self, name, **params):
                return f"/{name}/{params.get('path', '')}"

        game = {"game_id": "0022600327", "status": status, "status_text": "Final", "home_tricode": home,
                "away_tricode": away, "home_team_id": 1610612765, "away_team_id": 1610612763,
                "home_score": 97 if status == "final" else None, "away_score": 89 if status == "final" else None,
                "home_full": "Home Team", "away_full": "Away Team", "home_conference": "East",
                "away_conference": "West", "home_win_prob": 0.33, "away_win_prob": 0.67, "home_elo": 1518,
                "away_elo": 1496, "tip_off_eat": "3:30 EAT", "game_time_utc": "2026-12-03T00:00:00Z",
                "pregame_verified": True, "pregame_correct": 0, "home_colour": "#1d428a", "away_colour": "#5d76a9"}
        ctx = {"request": FakeRequest(), "game": game, "game_id": game["game_id"], "game_date": "2026-12-03",
               "m": mv.build(summary, home, away), "lines": {"home": "#c8102e", "away": "#5d76a9"},
               "replay": replay, "fixtures": [], "box_score": {"performers_available": False},
               "court_theme": {"label": "Pistons", "floor": "#000", "light": "#fff", "asset": "x.avif"},
               "game_flow": {"available": False}, "model_info": {}, "poll_interval": 20000,
               "nba_pregame_caveat": True}
        return nba_routes.templates.env.get_template("nba_match.html").render(ctx)

    def test_final_game_page(self):
        replay = {"home_prob": 0.6137, "right": True}
        html = self.render("final", FULL, "DET", "MEM", replay)
        for needle in ("Our call", "Corrected replay", "The market", "Every shot", "Play-by-play", "Box score",
                       "Key moments", "Daniss Jenkins", "Recap on ESPN", "Little Caesars Arena", 'data-nm-slot="feed"',
                       "Called wrong", 'data-testid="nba-pregame-caveat"'):
            self.assertIn(needle, html, needle)
        self.assertNotIn("vote-onboarding", html)
        self.assertNotIn("espn_wp", html)                              # ESPN's own line is never sent
        # Court replay (NBA replay plan): the switch, the stage, its data and script.
        for needle in ('data-view="replay"', 'id="nm-replay"', "data-nm-replay", "nba_replay.js",
                       'data-pick="MEM"', "rebound spots and the shot clock are our estimates"):
            self.assertIn(needle, html, needle)

    def test_pre_game_page(self):
        html = self.render("pre", PRE, "MIA", "WAS")
        for needle in ("Season averages", "Who wins?", "Last five", "data-vote-enable", "js-countdown",
                       "Tale of the tape", "Players to watch", "This season's meetings", "Giannis Antetokounmpo",
                       'data-vote-bar="A"'):
            self.assertIn(needle, html, needle)
        self.assertNotIn("Every shot", html)
        for needle in ('id="nm-warmup"', "nba_warmup.js", "The warm-up is an animation, not real"):   # replay plan section 12
            self.assertIn(needle, html, needle)

    def test_live_sections_partial(self):
        from routes import nba as nba_routes
        game = {"status": "live", "home_tricode": "DET", "away_tricode": "MEM", "home_team_id": 1, "away_team_id": 2}
        html = nba_routes.templates.env.get_template("partials/nba_match_sections.html").render(
            m=mv.build(FULL, "DET", "MEM"), game=game, lines={"home": "#c8102e", "away": "#5d76a9"},
            live_refresh=True, request=type("R", (), {"url_for": lambda self, n, **p: "/x"})(),
            player_href=lambda name: None)
        for slot in ("linescore", "tracker", "moments", "shots", "teamstats", "performers", "box", "feed", "replay"):
            self.assertIn(f'data-nm-slot="{slot}"', html)
        # Live feed: newest play first
        self.assertLess(html.index("End of Game"), html.index("Zach Edey vs. John Collins"))


if __name__ == "__main__":
    unittest.main()
