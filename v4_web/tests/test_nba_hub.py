"""NBA hub plan N1: ESPN extras, hub sections and the season summary."""

import json
import sqlite3
import sys
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_nba
import nba_hub_view as view

FIX = WEB_ROOT / "tests" / "fixtures" / "espn_nba"


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


class EspnNbaTests(unittest.TestCase):
    def test_scoreboard(self):
        games = espn_nba.parse_scoreboard(load("scoreboard_20261202.json"))
        self.assertEqual(len(games), 11)
        det = games[0]["home"]
        self.assertEqual((det["code"], det["record"]), ("DET", "14-7"))
        self.assertEqual(len(det["quarters"]), 4)
        self.assertEqual(sum(det["quarters"]), det["score"])
        self.assertEqual(det["leaders"]["points"]["name"], "Daniss Jenkins")

    def test_espn_codes_map_to_nba_tricodes(self):
        self.assertEqual([espn_nba.tricode(c) for c in ("GS", "NY", "NO", "WSH", "UTAH", "SA", "lal")],
                         ["GSW", "NYK", "NOP", "WAS", "UTA", "SAS", "LAL"])

    def test_match_and_us_date(self):
        games = espn_nba.parse_scoreboard(load("scoreboard_20261202.json"))
        found = espn_nba.match({"home_tricode": "DET", "away_tricode": "MEM"}, games)
        self.assertEqual(found["away"]["code"], "MEM")
        self.assertIsNone(espn_nba.match({"home_tricode": "MEM", "away_tricode": "DET"}, games))
        self.assertEqual(espn_nba.us_date("2026-12-03T00:30:00Z"), "20261202")   # 19:30 in New York

    def test_summary(self):
        s = espn_nba.parse_summary(load("summary.json"))
        self.assertGreater(len(s["shots"]), 100)
        self.assertEqual(s["series"], "DET leads series 1-0")
        self.assertEqual(set(s["injuries"]), {"DET", "MEM"})
        self.assertTrue(all(-5 <= shot["y"] <= 47 and 0 <= shot["x"] <= 50 for shot in s["shots"]))

    def test_leaders(self):
        cats = espn_nba.parse_leaders(load("leaders.json"))
        self.assertEqual([c["label"] for c in cats], ["Points", "Rebounds", "Assists", "Threes", "Blocks", "Steals"])
        self.assertEqual(cats[0]["rows"][0]["team"], "LAL")
        from espn_players import ShapeError
        with self.assertRaises(ShapeError):
            espn_nba.parse_leaders({})


def game(gid, home, away, hp, status="pre", hs=None, as_=None, verified=False, correct=None, hid=1, aid=2):
    return {"game_id": gid, "home_tricode": home, "away_tricode": away, "home_win_prob": hp, "status": status,
            "home_score": hs, "away_score": as_, "pregame_verified": verified, "pregame_correct": correct,
            "home_team_id": hid, "away_team_id": aid}


class HubSectionTests(unittest.TestCase):
    def setUp(self):
        self.espn = {g["home"]["code"]: g for g in espn_nba.parse_scoreboard(load("scoreboard_20261202.json"))}

    def test_cards_and_last_night(self):
        det = self.espn["DET"]
        cards = [view.card(game("1", "DET", "MEM", 0.33, "final", det["home"]["score"], det["away"]["score"]), det),
                 view.card(game("2", "BOS", "CHA", 0.82, "final", 105, 99, verified=True, correct=1), None)]
        self.assertEqual(cards[0]["pick"], "away")
        self.assertEqual(cards[0]["right"], det["away"]["score"] > det["home"]["score"])
        self.assertIsNotNone(cards[0]["top_scorer"])
        night = view.last_night(cards)
        self.assertEqual(night["called"], 2)
        if not cards[0]["right"]:
            self.assertEqual(night["upset"]["game_id"], "1")

    def test_game_of_the_night_and_power_rankings(self):
        ratings = {1: 1650, 2: 1640, 3: 1400, 4: 1700}
        elo = lambda tid: ratings.get(tid, 1500)
        cards = [view.card(game("a", "AAA", "BBB", 0.6, hid=1, aid=2), None),
                 view.card(game("b", "CCC", "DDD", 0.2, hid=3, aid=4), None)]
        self.assertEqual(view.game_of_the_night(cards, elo)["game_id"], "a")
        standings = {"East": [{"team_id": 1, "wins": 10, "losses": 5}, {"team_id": 3, "wins": 2, "losses": 12}],
                     "West": [{"team_id": 4, "wins": 12, "losses": 3}]}
        ranks = view.power_rankings(standings, elo)
        self.assertEqual([r["team_id"] for r in ranks], [4, 1, 3])
        self.assertEqual((ranks[0]["width"], ranks[-1]["width"]), (100, 15))
        self.assertEqual(ranks[0]["conference"], "West")

    def test_playoff_race(self):
        rows = [{"team_id": i, "wins": 20 - i, "losses": i} for i in range(12)]
        race = view.playoff_race({"East": rows, "West": []})
        self.assertEqual([r["label"] for r in race], ["Top-6 line", "Play-in line"])
        self.assertEqual(race[0]["gap"], 1.0)

    def test_shot_chart(self):
        shots = espn_nba.parse_summary(load("summary.json"))["shots"]
        athlete = shots[0]["athlete_id"]
        chart = view.shot_chart(shots, athlete)
        self.assertEqual(chart["attempts"], sum(1 for s in shots if s["athlete_id"] == athlete))
        self.assertTrue(all(0 < p["y"] < 47 for p in chart["points"]))
        self.assertIsNone(view.shot_chart(shots, "nobody"))


class SeasonSummaryTests(unittest.TestCase):
    def test_summary_against_home_baseline(self):
        import nba_predictions
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE predictions (league TEXT, game_id TEXT, home_win_prob REAL, away_win_prob REAL, "
                     "home_score INTEGER, away_score INTEGER, correct INTEGER, pregame_logged_at TEXT, game_time_utc TEXT)")
        rows = [(0.75, 110, 100, 1), (0.80, 90, 100, 0), (0.40, 95, 100, 1), (0.55, 100, 90, 1)]
        for i, (p, h, a, c) in enumerate(rows):
            conn.execute("INSERT INTO predictions VALUES ('nba', ?, ?, ?, ?, ?, ?, '2026-11-01T00:00:00+00:00', "
                         "'2026-11-02T00:00:00+00:00')", (str(i), p, 1 - p, h, a, c))
        old = nba_predictions._db
        nba_predictions._db = conn
        try:
            s = nba_predictions.season_summary("2026-10-01")
        finally:
            nba_predictions._db = old
        self.assertEqual((s["played"], s["right"], s["pct"], s["baseline"]), (4, 3, 75.0, 50.0))
        self.assertEqual((s["confident"], s["confident_won"], s["confident_promised"]), (2, 1, 77.5))
        # Game 1 was saved with the sides swapped: its row "home" lost, so the real home team won.
        conn.execute("CREATE TABLE nba_corrected_replay (game_id TEXT)")
        conn.execute("INSERT INTO nba_corrected_replay VALUES ('1')")
        nba_predictions._db = conn
        try:
            s = nba_predictions.season_summary("2026-10-01")
        finally:
            nba_predictions._db = old
        self.assertEqual((s["baseline"], s["edge"]), (75.0, 0.0))


if __name__ == "__main__":
    unittest.main()


class RouteTests(unittest.TestCase):
    def test_nba_and_nba_slash_both_reach_the_hub(self):
        from routes import nba as nba_routes
        hubs = [r for r in nba_routes.router.routes if getattr(r, "endpoint", None) is nba_routes.nba_hub]
        self.assertEqual(sorted(r.path for r in hubs), ["", "/"])
        helpers = [r for r in nba_routes.router.routes if getattr(r, "name", "").startswith("_")]
        self.assertEqual(helpers, [])   # no private helper may be registered as a route


class ScoreboardV3SidesTests(unittest.TestCase):
    """The 2026-12-03 bug: LineScore listed the home team first and the
    parser assumed away first, swapping home and away."""

    def board(self, rows):
        import pandas as pd

        class Frame:
            def __init__(self, df):
                self.df = df

            def get_data_frame(self):
                return self.df
        header = pd.DataFrame([{"gameId": "1", "gameCode": "20261202/MEMDET", "gameStatus": 3, "gameStatusText": "Final",
                                "period": 4, "gameClock": "", "gameTimeUTC": "2026-12-03T00:00:00Z"}])
        return type("Board", (), {"game_header": Frame(header), "line_score": Frame(pd.DataFrame(rows))})()

    def test_sides_come_from_the_game_code_not_row_order(self):
        from nba_api_client import _parse_scoreboardv3
        det = {"gameId": "1", "teamId": 1610612765, "teamTricode": "DET", "teamName": "Pistons", "teamCity": "Detroit", "score": 97}
        mem = {"gameId": "1", "teamId": 1610612763, "teamTricode": "MEM", "teamName": "Grizzlies", "teamCity": "Memphis", "score": 89}
        for order in ([det, mem], [mem, det]):
            game = _parse_scoreboardv3(self.board(order))[0]
            self.assertEqual((game["home_tricode"], game["away_tricode"]), ("DET", "MEM"))
            self.assertEqual((game["home_score"], game["away_score"]), (97, 89))


class LogResultOrientationTests(unittest.TestCase):
    def test_scores_follow_the_logged_rows_teams(self):
        import nba_predictions
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE predictions (id INTEGER PRIMARY KEY, league TEXT, game_id TEXT, home_team_id INTEGER, "
                     "away_team_id INTEGER, home_win_prob REAL, away_win_prob REAL, pregame_logged_at TEXT, "
                     "game_time_utc TEXT, home_score INTEGER, away_score INTEGER, correct INTEGER, brier REAL)")
        # Logged the old (swapped) way: MEM (763) as home with 67%.
        conn.execute("INSERT INTO predictions (league, game_id, home_team_id, away_team_id, home_win_prob, away_win_prob, "
                     "pregame_logged_at, game_time_utc) VALUES ('nba', 'g1', 763, 765, 0.67, 0.33, "
                     "'2026-12-02T20:00:00+00:00', '2026-12-03T00:00:00+00:00')")
        old = nba_predictions._db
        nba_predictions._db = conn
        try:
            # Correct scoreboard: DET (765) home 97, MEM 89.
            self.assertTrue(nba_predictions.log_result("g1", 97, 89, home_team_id=765))
        finally:
            nba_predictions._db = old
        hs, as_, correct = conn.execute("SELECT home_score, away_score, correct FROM predictions").fetchone()
        self.assertEqual((hs, as_), (89, 97))      # stored in the row's orientation: MEM 89, DET 97
        self.assertEqual(correct, 0)               # we backed MEM, MEM lost


class SavedPickOrientationTests(unittest.TestCase):
    def test_saved_pick_follows_team_identity(self):
        from unittest import mock
        from routes import nba as nba_routes
        saved = {"home_team_id": 763, "away_team_id": 765, "home_win_prob": 0.67, "away_win_prob": 0.33,
                 "pregame_logged_at": "x", "correct": 0}
        with mock.patch.object(nba_routes.pred_log, "get_prediction", return_value=saved), \
                mock.patch.object(nba_routes.pred_log, "is_verified_pregame", return_value=True):
            game = nba_routes._apply_saved_pregame({"game_id": "g", "home_team_id": 765, "away_team_id": 763})
            same = nba_routes._apply_saved_pregame({"game_id": "g", "home_team_id": 763, "away_team_id": 765})
        self.assertEqual((game["home_win_prob"], game["away_win_prob"]), (0.33, 0.67))   # MEM (away) keeps its 67%
        self.assertEqual((same["home_win_prob"], same["away_win_prob"]), (0.67, 0.33))
