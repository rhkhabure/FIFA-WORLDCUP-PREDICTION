"""NBA live network v4 serving: feature Elo, results sync, live inputs, contract."""

import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

import nba_feature_elo as fe
from rebuild_nba_training_features import replay_elo


def _g(gid, home, away, hs, as_, when):
    return {"game_id": gid, "home_team_id": home, "away_team_id": away,
            "home_score": hs, "away_score": as_, "game_time_utc": when, "status": "final"}


GAMES = [_g("0022500001", 1, 2, 110, 100, "2025-10-21T23:00:00Z"),
         _g("0022500002", 2, 3, 90, 99, "2025-10-22T23:00:00Z"),
         _g("0042500001", 3, 1, 101, 100, "2026-04-20T23:00:00Z"),
         _g("0022600001", 1, 3, 95, 100, "2026-10-20T23:00:00Z"),
         _g("0022600002", 2, 1, 120, 100, "2026-10-21T23:00:00Z")]


class ReplayParityTests(unittest.TestCase):
    def test_matches_training_replay_across_seasons(self):
        frame = pd.DataFrame({
            "game_id": [g["game_id"] for g in GAMES],
            "season": [fe.season_of(g["game_id"]) for g in GAMES],
            "team_id_home": [g["home_team_id"] for g in GAMES],
            "team_id_away": [g["away_team_id"] for g in GAMES],
            "pts_home": [g["home_score"] for g in GAMES],
            "pts_away": [g["away_score"] for g in GAMES]})
        _, _, final = replay_elo(frame, k=20, hca=0, carry=0.67, mov=False)
        serving = fe.replay({}, "", GAMES)
        for team, rating in final.items():
            self.assertAlmostEqual(serving[str(team)], rating, places=9)

    def test_split_replay_equals_full_replay(self):
        full = fe.replay({}, "", GAMES)
        base = fe.replay({}, "", GAMES[:3])
        self.assertEqual(fe.replay(base, "2025-26", GAMES[3:]), full)

    def test_target_season_applies_carry_before_first_game(self):
        base = {"1": 1600.0, "2": 1400.0}
        carried = fe.replay(base, "2025-26", [], target_season="2026-27")
        self.assertAlmostEqual(carried["1"], 1500 + 0.67 * 100)
        self.assertEqual(fe.replay(base, "2025-26", []), base)

    def test_playoff_flag(self):
        self.assertEqual([fe.is_playoff_game(g) for g in ("0042600101", "0022600001", "0052600001", None)],
                         [1, 0, 0, 0])

    def test_installed_base_uses_training_rule(self):
        base = fe.load_base()
        self.assertEqual(base["season"], "2025-26")
        self.assertEqual(len(base["ratings"]), 30)
        self.assertEqual(base["serving_replay_max_abs_diff"], 0.0)


class ResultsStoreTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("""CREATE TABLE predictions (game_id TEXT, league TEXT, game_time_utc TEXT,
            created_at TEXT, home_team_id TEXT, away_team_id TEXT, home_score INT, away_score INT)""")

    def test_sync_stores_finals_only_and_prefers_official_scores(self):
        boards = {"10/20/2026": [GAMES[3], {**GAMES[4], "status": "live"}],
                  "10/21/2026": [GAMES[4], _g("0012600001", 1, 2, 1, 0, "2026-10-21T20:00:00Z")]}
        out = fe.sync_results(self.db, "2026-27", date(2026, 10, 21),
                              lambda d: boards.get(d, []))
        self.assertEqual(out["failures"], 0)
        self.db.execute("INSERT INTO predictions VALUES ('0022600002','nba','2026-10-21T23:00:00Z',"
                        "NULL,'2','1',118,100)")     # app logged a provisional score
        self.db.execute("INSERT INTO predictions VALUES ('0022600003','nba','2026-10-22T23:00:00Z',"
                        "NULL,'3','2',100,90)")      # only the app has this one
        games = fe.season_results(self.db, "2026-27")
        self.assertEqual([g["game_id"] for g in games], ["0022600001", "0022600002", "0022600003"])
        self.assertEqual(games[1]["home_score"], 120)          # official, not 118

    def test_refresh_without_fetch_does_not_consume_sync_slot(self):
        class Model:
            def set_feature_elo(self, ratings, meta):
                self.meta = meta
        fe._last_sync = 0.0
        model = Model()
        fe.refresh(self.db, model, "2026-27", date(2026, 10, 21))
        self.assertEqual(fe._last_sync, 0.0)
        self.assertEqual(model.meta["games_applied"], 0)


class LiveInputsTests(unittest.TestCase):
    def test_live_inputs_and_contract(self):
        from nba_model import ALL_FEATURE_COLS, FEATURE_COLS, NBAModel
        model = NBAModel()
        model.setup()
        self.assertTrue(model.loaded)
        self.assertEqual(len(FEATURE_COLS), 14)
        self.assertNotIn("home_avail_delta", FEATURE_COLS)
        model.set_feature_elo({"10": 1600.0, "20": 1450.0}, {"games_applied": 5})
        inputs = model.live_inputs("0042600101", 10, 20)
        self.assertEqual((inputs["home_elo"], inputs["away_elo"], inputs["is_playoffs"]),
                         (1600.0, 1450.0, 1))
        self.assertEqual(inputs["fallback_flags"], {})
        self.assertTrue(model.live_inputs("0022600001", 10, 99)["fallback_flags"]["feature_elo_team_missing"])
        vec = model._build_feature_vector({"score_diff": 4, "home_elo": 1600.0, "away_elo": 1450.0,
                                           "is_playoffs": 1})
        self.assertEqual(len(vec), 14)
        self.assertEqual(vec[FEATURE_COLS.index("elo_diff")], 150.0)
        self.assertEqual(vec[FEATURE_COLS.index("is_playoffs")], 1.0)
        self.assertEqual(len(ALL_FEATURE_COLS), 16)


if __name__ == "__main__":
    unittest.main()
