"""NBA player page (NBA player page plan P1-P3): ranks and percentiles,
DNA, tracking, shooting, game log, splits, with/without, career, honours."""

import json
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import nba_player_view as view
from constants import NBA_TEAMS, nba_primary_colour

FIX = WEB_ROOT / "tests" / "fixtures" / "nba_stats"
LUKA = 1629029


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


BUNDLE, PLAYERS, TRACKING = load("luka_bundle.json"), load("league_players.json"), load("league_tracking.json")


class RankTests(unittest.TestCase):
    def test_standing(self):
        self.assertEqual(view.standing(30, [10, 20, 30, 40]), {"rank": 2, "pool": 4, "pct": 67})
        self.assertEqual(view.standing(10, [10, 20, 30, 40], higher_better=False)["rank"], 1)
        self.assertIsNone(view.standing(None, [1, 2]))

    def test_qualified_pool(self):
        pool = view.qualified(PLAYERS)
        self.assertTrue(all(r["GP"] >= view.MIN_GP and r["MIN"] >= view.MIN_MIN for r in pool.values()))
        self.assertIn(str(LUKA), pool)

    def test_tiles_and_dna(self):
        tiles = view.rank_tiles(PLAYERS, LUKA)
        self.assertEqual([t["label"] for t in tiles], ["Points", "Rebounds", "Assists", "True shooting", "Plus-minus"])
        self.assertEqual(tiles[0]["st"]["rank"], 1)                        # the league's top scorer
        dna = {d["label"]: d for d in view.dna(PLAYERS, LUKA)}
        self.assertEqual(dna["Scoring"]["pct"], 100)
        self.assertTrue(dna["Getting to the line"]["value"].endswith("%"))
        self.assertLess(float(dna["Getting to the line"]["value"][:-1]), 100)   # per-game FTA/FGA, not totals
        self.assertFalse(dna["Ball security"]["value"].endswith("%"))      # NBA.com sends it per 100 already
        self.assertEqual(view.rank_tiles(PLAYERS, 1), [])

    def test_tracking_cards(self):
        cards = {c["title"]: c for c in view.tracking_cards(TRACKING, PLAYERS, LUKA)}
        for title in ("Drives", "Catch and shoot", "Pull-ups", "Passing", "Rim protection", "Engine"):
            self.assertIn(title, cards)
        self.assertTrue(all(0 <= i["pct"] <= 100 for c in cards.values() for i in c["items"] if i["pct"] is not None))


class SeasonTests(unittest.TestCase):
    def test_shooting(self):
        s = view.shooting(BUNDLE["shooting"])
        self.assertEqual(s["assisted"] + s["unassisted"], 233)
        self.assertEqual(len(s["assisted_by"]), 5)
        self.assertEqual(s["assisted_by"], sorted(s["assisted_by"], key=lambda b: -b["fgm"]))
        self.assertFalse(any("," in b["name"] for b in s["assisted_by"]))   # "Grimes, Quentin" -> "Quentin Grimes"

    def test_game_log(self):
        log = view.game_log(BUNDLE["gamelog"]["rows"])
        games = log["games"]
        self.assertEqual(len(games), 20)
        self.assertEqual(log["avg"], round(sum(g["pts"] for g in games) / 20, 1))
        self.assertEqual(games[4]["roll"], round(sum(g["pts"] for g in games[:5]) / 5, 1))
        self.assertEqual(len(log["best"]), 3)
        self.assertEqual(games[-1]["opp"], "NOP")
        self.assertFalse(games[-1]["home"])

    def test_form_and_splits_are_per_game(self):
        season = view.form(BUNDLE["lastn"])[0]
        self.assertEqual(season["label"], "Season")
        self.assertLess(season["reb"], 20)                                  # totals turned into per game
        sp = view.splits(BUNDLE["splits"], BUNDLE["clutch"])
        home = next(r for r in sp["rows"] if r["label"] == "At home")
        self.assertLess(home["reb"], 20)
        self.assertEqual(sp["clutch"]["gp"], 7)

    def test_with_without_and_big_nights(self):
        games = [{"team": "LAL", "us_date": "20261101", "won": True, "pts": 41, "reb": 10, "ast": 11, "stl": 1, "blk": 0, "fg": "15-25"},
                 {"team": "LAL", "us_date": "20261103", "won": False, "pts": 18, "reb": 5, "ast": 5, "stl": 1, "blk": 0, "fg": "6-18"}]
        sched = [{"home": "LAL", "away": "BOS", "state": "post", "date": "2026-11-02T00:30Z", "home_score": 110, "away_score": 100},   # US 1 Nov
                 {"home": "NYK", "away": "LAL", "state": "post", "date": "2026-11-04T00:30Z", "home_score": 105, "away_score": 99},    # US 3 Nov
                 {"home": "LAL", "away": "MIA", "state": "post", "date": "2026-11-06T00:30Z", "home_score": 90, "away_score": 95},     # US 5 Nov, missed
                 {"home": "LAL", "away": "PHX", "state": "post", "date": "2026-10-25T00:30Z", "home_score": 90, "away_score": 80}]    # before his first game
        ww = view.with_without(games, sched, "LAL")
        self.assertEqual((ww["with"]["w"], ww["with"]["l"]), (1, 1))
        self.assertEqual((ww["without"]["gp"], ww["without"]["l"]), (1, 1))
        nights = {n["label"]: n for n in view.big_nights(games)}
        self.assertEqual(nights["Scores 40+"]["w"], 1)
        self.assertIn("Triple-double", nights)
        self.assertEqual(nights["Scores under 20"]["l"], 1)


class CareerTests(unittest.TestCase):
    def test_traded_season_is_one_line(self):
        c = view.career(BUNDLE["profile"], nba_primary_colour)
        seasons = {s["season"]: s for s in c["seasons"]}
        traded = seasons["2024-25"]
        self.assertEqual(traded["teams"], ["DAL", "LAL"])
        self.assertEqual(len(traded["parts"]), 2)
        self.assertEqual(len([s for s in c["seasons"] if s["season"] == "2024-25"]), 1)
        self.assertEqual([st["team"] for st in c["stints"]], ["DAL", "LAL"])
        self.assertEqual(c["career_highs"][0]["label"], "Points")
        self.assertEqual(c["career_highs"][0]["value"], 73)

    def test_honours_grouped_and_ordered(self):
        awards = [{"DESCRIPTION": "NBA Player of the Week", "SEASON": "2025-26"}, {"DESCRIPTION": "All-NBA", "SEASON": "2023-24", "ALL_NBA_TEAM_NUMBER": "1"},
                  {"DESCRIPTION": "All-NBA", "SEASON": "2022-23", "ALL_NBA_TEAM_NUMBER": "1"}, {"DESCRIPTION": "NBA Champion", "SEASON": "2024-25"}]
        h = view.honours(awards)
        self.assertEqual([x["label"] for x in h], ["NBA Champion", "All-NBA", "NBA Player of the Week"])
        self.assertEqual(h[1]["count"], 2)
        self.assertTrue(h[0]["major"])


class PageRenderTests(unittest.TestCase):
    def test_player_page_renders(self):
        from routes import nba as nba_routes
        import nba_team_view as tview

        class FakeRequest:
            url = type("U", (), {"path": "/nba/player/1629029", "query": ""})()
            query_params, cookies, headers = {}, {}, {}
            state = type("S", (), {})()

            def url_for(self, name, **params):
                return f"/{name}/{params.get('path', '')}"
        log = view.game_log(BUNDLE["gamelog"]["rows"])
        zones, _ = tview.zones(BUNDLE["shots"], [{"id": LUKA, "name": "Luka", "headshot": ""}])
        ctx = {"request": FakeRequest(), "player_id": LUKA, "name": "Luka Dončić", "unavailable": False,
               "info": {"JERSEY": "77", "POSITION": "Forward-Guard", "HEIGHT": "6-8", "WEIGHT": "230", "COUNTRY": "Slovenia",
                        "DRAFT_YEAR": "2018", "DRAFT_ROUND": "1", "DRAFT_NUMBER": "3", "SCHOOL": "Real Madrid", "SEASON_EXP": 8},
               "team": {**NBA_TEAMS[1610612747]}, "team_id": 1610612747, "code": "LAL", "headshot": "https://img/77.png", "age": 27,
               "injury": None, "flag": "", "season_line": {"pts": 36.3, "reb": 6.6, "ast": 7.9, "gp": 20, "min": 36.4},
               "tiles": view.rank_tiles(PLAYERS, LUKA), "dna": view.dna(PLAYERS, LUKA),
               "tracking": view.tracking_cards(TRACKING, PLAYERS, LUKA), "shooting": view.shooting(BUNDLE["shooting"]),
               "zones": zones, "shot_points": tview.shot_points(BUNDLE["shots"]), "shot_players": [], "log": log,
               "form": view.form(BUNDLE["lastn"]), "splits": view.splits(BUNDLE["splits"], BUNDLE["clutch"]),
               "with_without": {"with": {"gp": 18, "w": 13, "l": 5, "pct": 72, "pf": 117.0, "pa": 112.0, "diff": 5.0},
                                "without": {"gp": 2, "w": 2, "l": 0, "pct": 100, "pf": 112.0, "pa": 101.5, "diff": 10.5}},
               "big_nights": view.big_nights(log["games"]), "career": view.career(BUNDLE["profile"], nba_primary_colour),
               "honours": view.honours([{"DESCRIPTION": "All-NBA", "SEASON": "2023-24"}]),
               "next_game": {"opp": "OKC", "opp_id": 1610612760, "home": False, "date": "Dec 06 2026 · 07:00 PM ET", "p": 27},
               "team_rank": {"rank": 1, "of": 12, "mvp": 96}, "local_highs": [], "shot_profile": {}, "historical_season_cutoff": "2024-25",
               "status": {"shots": "ready", "league": "ready", "tracking": "ready", "log": "ready", "career": "ready"},
               "code_ids": {t["tricode"]: tid for tid, t in NBA_TEAMS.items()}, "nba_pregame_caveat": True}
        html = nba_routes.templates.env.get_template("nba_player.html").render(ctx)
        for needle in ("Player DNA", "How he plays", "Where he scores", "Every shot this season", "Form · 2026-27 game log",
                       "Clutch time", "With and without him", "When he goes off", "Career highs", "Trophy shelf",
                       "#1 of 12 in the LAL MVP race", "percentage points", "2018 draft · round 1, pick 3"):
            self.assertIn(needle, html, needle)


if __name__ == "__main__":
    unittest.main()
