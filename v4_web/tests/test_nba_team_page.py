"""NBA team page (NBA team page plan G1-G3): NBA.com stats, the MVP index,
awards, shot zones, game log, splits and the page render."""

import json
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_nba_league as league
import nba_team_view as view
from constants import NBA_TEAMS

FIX = WEB_ROOT / "tests" / "fixtures"
ATL = 1610612737


def stats(name):
    return json.loads((FIX / "nba_stats" / f"atl_{name}.json").read_text(encoding="utf-8"))


LEAGUE, PLAYERS, CLUTCH, SHOTS = stats("league"), stats("players"), stats("clutch"), stats("shots")
ROSTER, SPLITS, DETAILS = stats("roster"), stats("splits"), stats("details")
SCHEDULE = league.parse_team_schedule(json.loads((FIX / "espn_nba" / "team_schedule_atl.json").read_text(encoding="utf-8")))
TABLE = league.parse_standings(json.loads((FIX / "espn_nba" / "standings.json").read_text(encoding="utf-8")))
CONF = {t["tricode"]: t["conference"] for t in NBA_TEAMS.values()}


def lines():
    return view.player_lines(PLAYERS, CLUTCH, ROSTER, [{"name": "Asa Newell", "status": "Out"}],
                             lambda pid, name: f"https://img/{pid}.png")


class StatsTests(unittest.TestCase):
    def test_tiles_have_league_ranks(self):
        t = view.tiles(LEAGUE, ATL)
        self.assertEqual([b["label"] for b in t["big"]], ["Offence", "Defence", "Net rating", "Three-point", "Rebounding"])
        self.assertTrue(all(1 <= b["rank"] <= 30 for b in t["big"]))
        self.assertGreater(len(t["strip"]), 8)
        self.assertEqual(view.tiles(LEAGUE, 1), {})

    def test_game_score_is_exact_on_averages(self):
        row = {"PTS": 20, "FGM": 8, "FGA": 15, "FTA": 5, "FTM": 4, "OREB": 2, "DREB": 6, "STL": 1, "AST": 5, "BLK": 1, "PF": 2, "TOV": 3}
        self.assertEqual(view.game_score(row), 16.9)
        self.assertAlmostEqual(view.true_shooting({"PTS": 20, "FGA": 15, "FTA": 5}), 20 / (2 * (15 + 2.2)), places=3)


class PlayersTests(unittest.TestCase):
    def test_lines_join_roster_clutch_and_injuries(self):
        ls = lines()
        self.assertEqual(ls[0]["pts"], max(p["pts"] for p in ls))
        newell = next(p for p in ls if p["name"] == "Asa Newell")
        self.assertEqual(newell["injury"], "Out")
        self.assertTrue(all(p["headshot"].startswith("https://img/") for p in ls))
        self.assertTrue(any(p["clutch_pts"] for p in ls))
        self.assertTrue(all(p["num"] is not None for p in ls if p["pos"]))

    def test_mvp_index_weights_and_eligibility(self):
        ls = lines()
        race = view.mvp_race(ls, 22)
        self.assertEqual(len(race), 3)
        self.assertEqual(race, sorted(race, key=lambda p: -p["mvp"]))
        top = race[0]
        expected = round(0.6 * top["parts"]["gs"] + 0.2 * top["parts"]["clutch"] + 0.2 * top["parts"]["ts"])
        self.assertLessEqual(abs(top["mvp"] - expected), 1)
        self.assertTrue(all(p["gp"] >= 22 / 3 for p in race))

    def test_awards(self):
        ls = lines()
        zone_rows, by_player = view.zones(SHOTS, ls)
        aw = {a["key"]: a for a in view.awards(ls, by_player, 22)}
        for key in ("scorer", "playmaker", "glass", "defence", "sixth", "iron", "plusminus", "clutch", "sharp", "ft"):
            self.assertIn(key, aw)
        self.assertGreaterEqual(aw["sharp"]["player"]["fg3a"], view.MIN_3PA_PER_GAME)
        self.assertGreaterEqual(aw["ft"]["player"]["fta"], view.MIN_FTA_PER_GAME)
        top_five_minutes = {p["id"] for p in sorted(ls, key=lambda p: -p["min"])[:5]}
        self.assertNotIn(aw["sixth"]["player"]["id"], top_five_minutes)


class ShotTests(unittest.TestCase):
    def test_zones(self):
        rows, by_player = view.zones(SHOTS, lines())
        self.assertEqual([r["key"] for r in rows], ["RA", "PAINT", "MID_L", "MID_C", "MID_R", "C3_L", "C3_R", "ATB"])
        self.assertEqual(sum(r["att"] for r in rows), sum(1 for s in SHOTS["shots"] if view.zone_of(s["SHOT_ZONE_BASIC"], s["SHOT_ZONE_AREA"])))
        ra = rows[0]
        self.assertIsNotNone(ra["league"])
        if ra["qualified"]:
            self.assertGreaterEqual(ra["top"][0]["att"], view.MIN_ZONE_ATTEMPTS)
        self.assertEqual(view.zone_of("Mid-Range", "Left Side Center(LC)"), "MID_L")
        self.assertIsNone(view.zone_of("Above the Break 3", "Back Court(BC)"))

    def test_shot_points_on_the_half_court(self):
        pts = view.shot_points(SHOTS)
        self.assertTrue(pts)
        self.assertTrue(all(0 <= x <= 50 and 0 <= y <= 47 and made in (0, 1) for x, y, made, *_ in pts))
        self.assertEqual(len(pts[0]), 6)                                    # x, y, made, player, shot type, quarter
        left = [p for p, s in zip(pts, SHOTS["shots"]) if s["SHOT_ZONE_BASIC"] == "Left Corner 3"]
        self.assertTrue(all(p[0] < 25 for p in left))                       # left corner drawn on the left


class GameTests(unittest.TestCase):
    def test_game_log_and_rest_days(self):
        log = view.game_log(SCHEDULE, "ATL", {}, {}, CONF)
        self.assertEqual(len(log), sum(1 for g in SCHEDULE if g["state"] == "post"))
        self.assertEqual(sum(1 for g in log if g["rest"] == 0), 4)         # NBA.com's split agrees: 4 on no rest
        self.assertEqual(view.days_off("2026-12-03T00:30Z", "2026-12-04T00:00Z"), 0)
        self.assertEqual(view.days_off("2026-12-03T00:30Z", "2026-12-05T00:00Z"), 1)

    def test_quarter_profile(self):
        log = [{"quarters": [30, 25, 28, 27], "opp_quarters": [20, 30, 28, 22]},
               {"quarters": [28, 26, 30, 20], "opp_quarters": [22, 31, 25, 30]}]
        q = view.quarter_profile(log)
        self.assertEqual(q[0]["for"], 29.0)
        self.assertTrue(q[0]["best"])
        self.assertEqual(q[0]["won"], 2)
        self.assertIsNone(view.quarter_profile([]))

    def test_game_states(self):
        log = [{"won": True, "opp": "BOS", "date": "x", "quarters": [20, 20, 20, 40], "opp_quarters": [30, 25, 25, 20]},   # down 20 after Q3, won
               {"won": False, "opp": "NYK", "date": "y", "quarters": [30, 30, 30, 10], "opp_quarters": [20, 20, 20, 50]}]  # up 30 after Q3, lost
        s = view.game_states(log)
        self.assertEqual((s["comebacks"], s["blown"]), (1, 1))
        self.assertEqual(s["best_comeback"]["deficit"], 20)
        self.assertEqual(s["rows"][2]["behind"], {"w": 1, "l": 0})
        self.assertIsNone(view.game_states([]))

    def test_splits_neighbours_and_history(self):
        log = view.game_log(SCHEDULE, "ATL", {}, {}, CONF)
        labels = [s["label"] for s in view.our_splits(log, SPLITS)]
        for needle in ("At home", "On the road", "Close games (5 or fewer)", "Back-to-backs", "0 Days Rest"):
            self.assertIn(needle, labels)
        conf, near = view.neighbours(TABLE, "ATL")
        self.assertEqual(conf, "East")
        self.assertIn("ATL", [r["code"] for r in near])
        self.assertLessEqual(len(near), 7)
        hist = view.history_chart([{"season_year": "2024-25", "wins": 40, "losses": 42}, {"season_year": "2014-15", "wins": 60, "losses": 22}],
                                  {"wins": 14, "losses": 8})
        self.assertEqual(hist["best"]["season"], "2014-15")
        self.assertTrue(hist["rows"][-1]["current"])


class PageRenderTests(unittest.TestCase):
    def test_team_page_renders(self):
        from routes import nba as nba_routes

        class FakeRequest:
            url = type("U", (), {"path": "/nba/team/1610612737", "query": ""})()
            query_params, cookies, headers = {}, {}, {}
            state = type("S", (), {})()

            def url_for(self, name, **params):
                return f"/{name}/{params.get('path', '')}"
        ls = lines()
        zone_rows, by_player = view.zones(SHOTS, ls)
        log = view.game_log(SCHEDULE, "ATL", {}, {}, CONF)
        conf, near = view.neighbours(TABLE, "ATL")
        row = next(r for r in TABLE["East"] if r["code"] == "ATL")
        ctx = {"request": FakeRequest(), "team": {**NBA_TEAMS[ATL], "team_id": ATL, "code": "ATL", "elo": 1516, "power": 15},
               "row": row, "conf": conf, "neighbours": near, "sim": {"playoffs": 98.0, "finals": 4.8, "title": 0.5},
               "tiles": view.tiles(LEAGUE, ATL), "lines": ls, "mvp": view.mvp_race(ls, 22), "awards": view.awards(ls, by_player, 22),
               "zones": zone_rows, "shot_points": view.shot_points(SHOTS), "shot_players": [{"id": p["id"], "name": p["name"]} for p in ls],
               "log": log, "upcoming": view.upcoming(SCHEDULE, "ATL", lambda h, a: 0.6), "quarters": None,
               "splits": view.our_splits(log, SPLITS), "roster": ROSTER, "details": DETAILS, "injuries": [{"name": "Asa Newell", "status": "Out"}],
               "history": view.history_chart([{"season_year": "2024-25", "wins": 40, "losses": 42}], row),
               "picks_record": {"right": 4, "called": 8},
               "status": {"stats": "ready", "players": "ready", "shots": "ready", "games": "ready", "quarters": "building", "facts": "ready"},
               "missing_boards": 3, "code_ids": {t["tricode"]: tid for tid, t in NBA_TEAMS.items()}, "nba_pregame_caveat": True}
        html = nba_routes.templates.env.get_template("nba_team.html").render(ctx)
        for needle in ("Team MVP race", "Who's best at which shot", "Season shot chart", "Season game log", "Quarter profile",
                       "Splits", "Roster · 2026-27", "The franchise", "Coaching staff", "Every season since 1996-97",
                       "Building · ready in a few minutes", "Sharpshooter", "Retired numbers", 'data-testid="nba-pregame-caveat"'):
            self.assertIn(needle, html, needle)


if __name__ == "__main__":
    unittest.main()


class HeadshotParseTests(unittest.TestCase):
    def test_both_headshot_shapes(self):
        payload = {"team": {"athletes": [{"displayName": "A One", "headshot": "https://a/1.png"},
                                         {"displayName": "B Two", "headshot": {"href": "https://a/2.png"}},
                                         {"displayName": "C Three"}]}}
        self.assertEqual(league.parse_team_headshots(payload), {"a one": "https://a/1.png", "b two": "https://a/2.png"})
        self.assertEqual(league.name_key("Luka Dončić"), league.name_key("Luka Doncic"))
