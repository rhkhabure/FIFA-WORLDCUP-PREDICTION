"""NBA Teams page (NBA teams plan T1-T4): ESPN league data, the season
simulation with tiebreakers, playoff mode, the NBA Cup and the page."""

import json
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_nba_league as league
import nba_season_sim as sim
import nba_teams_view as view
from constants import NBA_TEAMS

FIX = WEB_ROOT / "tests" / "fixtures" / "espn_nba"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


TABLE = league.parse_standings(load("standings.json"))
ATL_GAMES = league.parse_team_schedule(load("team_schedule_atl.json"))


class LeagueDataTests(unittest.TestCase):
    def test_standings(self):
        self.assertEqual((len(TABLE["East"]), len(TABLE["West"])), (15, 15))
        top = TABLE["East"][0]
        self.assertEqual((top["seed"], top["code"]), (1, "PHI"))
        for key in ("wins", "losses", "diff", "last10", "home", "road", "streak", "team_id"):
            self.assertIn(key, top)
        self.assertTrue(all(r["team_id"] in NBA_TEAMS for r in TABLE["East"] + TABLE["West"]))

    def test_team_schedule_and_cup_note(self):
        self.assertEqual(len(ATL_GAMES), 81)
        cup = [g for g in ATL_GAMES if (g["note"] or "").endswith("Quarterfinals")]
        self.assertEqual((cup[0]["home"], cup[0]["away"]), ("ATL", "PHI"))
        self.assertTrue(all(g["home_score"] is not None for g in ATL_GAMES if g["state"] == "post"))


class SeriesMathsTests(unittest.TestCase):
    def test_series_probability(self):
        self.assertAlmostEqual(sim.series_prob(0.5, 0.5), 0.5)
        self.assertGreater(sim.series_prob(0.6, 0.45), 0.5)
        self.assertEqual(sim.series_prob(0.5, 0.5, 4, 2), 1.0)
        self.assertAlmostEqual(sim.series_prob(0.5, 0.5, 3, 0), 15 / 16)   # lose four straight to lose

    def test_blend_rating(self):
        self.assertEqual(sim.blend_rating(1600, None, 20), 1600)
        # 20 games: half Elo, half (1500 + 28 x differential)
        self.assertAlmostEqual(sim.blend_rating(1400, 5.0, 20), 0.5 * 1400 + 0.5 * 1640)


def league_of_equals(strong="OKC"):
    teams = {t["tricode"]: {"conf": t["conference"], "div": t["division"], "elo": 1500.0 + (300 if t["tricode"] == strong else 0),
                            "wins": 10, "losses": 10} for t in NBA_TEAMS.values()}
    codes = sorted(teams)
    remaining = [{"home": codes[i], "away": codes[(i + k) % 30]} for i in range(30) for k in (1, 2, 3)]
    return teams, [], remaining


class SimulationTests(unittest.TestCase):
    def test_chances_add_up(self):
        teams, played, remaining = league_of_equals()
        res = sim.simulate(teams, played, remaining, runs=400, seed=7)
        t = res["teams"]
        self.assertAlmostEqual(sum(v["title"] for v in t.values()), 100, delta=0.5)
        self.assertAlmostEqual(sum(v["finals"] for v in t.values()), 200, delta=0.5)
        for v in t.values():
            self.assertAlmostEqual(v["top6"] + v["playin"] + v["miss"], 100, delta=0.2)
            self.assertLessEqual(v["title"], v["finals"])
        self.assertEqual(max(t, key=lambda c: t[c]["title"]), "OKC")      # the strong team

    def test_head_to_head_breaks_a_two_way_tie(self):
        import numpy as np
        wins = np.zeros(4)
        wins[:] = [50, 50, 40, 30]
        h2h = lambda a, b: {(0, 1): 1, (1, 0): 3}.get((a, b), 0)        # team 1 won the season series 3-1
        z = np.zeros(4)
        run = sim._Run(wins, z, z, z, z, z, z, h2h, np.random.default_rng(1))
        order = sim.seed_conference([0, 1, 2, 3], run, ["A", "B", "C", "C"])
        self.assertEqual(order[:2], [1, 0])

    def test_division_leader_breaks_a_three_way_tie(self):
        import numpy as np
        wins = np.array([45.0, 45.0, 45.0, 50.0])
        z = np.zeros(4)
        run = sim._Run(wins, z, z, z, z, z, z, lambda a, b: 0, np.random.default_rng(1))
        # team 2 leads its division (alone in "B"); 0 and 1 trail team 3 in "A"
        order = sim.seed_conference([0, 1, 2, 3], run, ["A", "A", "B", "A"])
        self.assertEqual(order[:2], [3, 2])


class ViewTests(unittest.TestCase):
    def test_projected_bracket_and_tiles(self):
        rate = {r["code"]: 1500.0 for rs in TABLE.values() for r in rs}
        b = sim.projected_bracket(TABLE, rate)
        east = b["East"]["first_round"]
        self.assertEqual([(m["seed_high"], m["seed_low"]) for m in east], [(1, 8), (4, 5), (3, 6), (2, 7)])
        self.assertTrue(all(55 <= m["p_high"] <= 70 for m in east))      # equal ratings: home court only
        tiles = view.headline_tiles(TABLE, None)
        self.assertEqual(tiles["best"]["wins"], max(r["wins"] for rs in TABLE.values() for r in rs))

    def test_cup_bracket(self):
        cup = view.cup_bracket(ATL_GAMES, {"ATL": 1550, "PHI": 1450})
        self.assertEqual([(g["away"], g["home"]) for g in cup["east"]], [("PHI", "ATL")])
        self.assertGreater(cup["east"][0]["p_home"], 50)

    def test_playoff_series(self):
        def g(home, away, hs, as_, n, state="post"):
            return {"id": str(n), "date": f"2027-04-2{n}T00:00Z", "state": state, "season_type": 3, "home": home, "away": away,
                    "home_score": hs if state == "post" else None, "away_score": as_ if state == "post" else None,
                    "note": f"East 1st Round - Game {n}"}
        games = [g("BOS", "ORL", 110, 100, 1), g("BOS", "ORL", 99, 104, 2), g("ORL", "BOS", 90, 101, 3), g("ORL", "BOS", 0, 0, 4, "pre")]
        series = view.playoff_series(games, {"BOS": 1650, "ORL": 1500})
        s = series[0]
        self.assertEqual((s["high"], s["wins_high"], s["wins_low"], s["leader"], s["status"]), ("BOS", 2, 1, "BOS", "leads"))
        self.assertGreater(s["p_high"], 70)
        self.assertIsNone(view.playoff_series(ATL_GAMES, {}))           # regular season only


class PageRenderTests(unittest.TestCase):
    def render(self, **extra):
        from routes import nba as nba_routes

        class FakeRequest:
            url = type("U", (), {"path": "/nba/teams", "query": ""})()
            query_params, cookies, headers = {}, {}, {}
            state = type("S", (), {})()

            def url_for(self, name, **params):
                return f"/{name}/{params.get('path', '')}"
        elo = lambda tid: 1500.0
        teams, played, remaining = league_of_equals()
        result = sim.simulate(teams, played, remaining, runs=200, seed=3)
        cards = view.team_cards(TABLE, elo, result, ATL_GAMES, {"ATL": [{"name": "A. Player", "status": "Out"}]})
        rate = view.ratings(TABLE, elo)
        ctx = {"request": FakeRequest(), "table": TABLE, "cards": cards, "conferences": view.division_layout(),
               "code_cards": {c["code"]: c for c in cards.values()}, "tiles": view.headline_tiles(TABLE, result), "sim": result,
               "bracket": view.bracket(TABLE, rate, result), "cup": view.cup_bracket(ATL_GAMES, rate), "playoffs": None,
               "by_standings": {conf: [r["team_id"] for r in rows] for conf, rows in TABLE.items()},
               "by_elo": list(cards), "schedule_ready": True, "nba_pregame_caveat": True, **extra}
        return nba_routes.templates.env.get_template("nba_teams.html").render(ctx)

    def test_regular_season_page(self):
        html = self.render()
        for needle in ("Projected bracket", "NBA Cup", "Playoff chances", "Title favourite", 'data-view-panel="standings"',
                       'data-view-panel="elo"', "via play-in", "1 injured"):
            self.assertIn(needle, html, needle)
        self.assertEqual(html.count('class="nt-card"'), 90)                  # 30 teams x three orders

    def test_playoff_mode_replaces_the_projection(self):
        series = [{"round": "East 1st Round", "high": "BOS", "low": "ORL", "wins_high": 2, "wins_low": 1, "best_of": 7,
                   "done": False, "leader": "BOS", "status": "leads", "p_high": 78, "next": "Sat 24 Apr · 02:00"}]
        html = self.render(playoffs=series)
        self.assertIn("live bracket", html)
        self.assertIn("BOS leads 2-1", html)
        self.assertNotIn("Projected bracket", html)


if __name__ == "__main__":
    unittest.main()
