"""Missed NBA results are settled from ESPN's scoreboard (history plan H0)."""

import json
import sqlite3
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_nba
import nba_predictions
import nba_results_sweep as sweep

BOARD = espn_nba.parse_scoreboard(json.loads(
    (WEB_ROOT / "tests" / "fixtures" / "espn_nba" / "scoreboard_20261202.json").read_text(encoding="utf-8")))
NOW = datetime(2026, 12, 5, 12, tzinfo=timezone.utc)
IDS = {"DET": 1610612765, "MEM": 1610612763, "PHI": 1610612755, "DEN": 1610612743, "BOS": 1610612738,
       "CHA": 1610612766, "MIN": 1610612750, "LAC": 1610612746}


class SweepTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("""CREATE TABLE predictions (id INTEGER PRIMARY KEY, league TEXT, game_id TEXT,
            home_team TEXT, away_team TEXT, home_team_id INTEGER, away_team_id INTEGER, conference TEXT,
            game_time_utc TEXT, model_version TEXT, home_win_prob REAL, away_win_prob REAL, home_score INTEGER,
            away_score INTEGER, correct INTEGER, brier REAL, created_at TEXT, pregame_logged_at TEXT)""")
        nba_predictions.set_db(self.db)

    def tearDown(self):
        nba_predictions.set_db(None)
        self.db.close()

    def add(self, gid, home, away, tip, p=0.7, logged="2026-12-02T12:00:00Z"):
        self.db.execute("INSERT INTO predictions (league, game_id, home_team, away_team, home_team_id, away_team_id, "
                        "game_time_utc, home_win_prob, away_win_prob, pregame_logged_at) VALUES ('nba',?,?,?,?,?,?,?,?,?)",
                        (gid, home, away, IDS.get(home, 0), IDS.get(away, 0), tip, p, round(1 - p, 4), logged))

    def row(self, gid):
        return self.db.execute("SELECT home_score, away_score, correct FROM predictions WHERE game_id=?", (gid,)).fetchone()

    def run_sweep(self, **kw):
        with mock.patch.object(espn_nba, "scoreboard", return_value=BOARD) as board:
            report = sweep.settle(self.db, now=NOW, **kw)
        return report, board

    def test_settles_a_missed_game(self):
        self.add("1", "DET", "MEM", "2026-12-03T00:00:00Z", p=0.7)        # DET 97, MEM 89
        report, _ = self.run_sweep()
        self.assertEqual(len(report["settled"]), 1)
        self.assertEqual(self.row("1"), (97, 89, 1))

    def test_swapped_row_is_scored_for_its_own_teams(self):
        # Saved with the sides the wrong way round (before 2026-12-03): the row has DEN at home, ESPN has PHI.
        self.add("2", "DEN", "PHI", "2026-12-03T00:00:00Z", p=0.6)        # ESPN: DEN 103 @ PHI 119
        self.run_sweep()
        self.assertEqual(self.row("2"), (103, 119, 0))                     # we backed DEN, DEN lost

    def test_recent_unplayed_blank_and_old_rows(self):
        self.add("3", "BOS", "CHA", "2026-12-05T10:00:00Z")                # tipped 2 h ago: too soon
        self.add("4", "", "PHI", "2026-12-03T00:00:00Z")                   # Cup game, opponent unknown
        self.add("5", "LAC", "MIN", "2026-11-01T03:30:00Z")                # older than the sweep window
        report, _ = self.run_sweep(days=14)
        self.assertEqual(report["checked"], 1)
        self.assertEqual(report["not_found"], ["4"])
        self.assertIsNone(self.row("3")[0])

    def test_postponed_and_not_final(self):
        board = [dict(g) for g in BOARD]
        board[0] = {**board[0], "detail": "Postponed"}
        board[2] = {**board[2], "state": "in"}
        self.add("6", "DET", "MEM", "2026-12-03T00:00:00Z")
        self.add("7", "BOS", "CHA", "2026-12-03T00:30:00Z")
        with mock.patch.object(espn_nba, "scoreboard", return_value=board):
            report = sweep.settle(self.db, now=NOW)
        self.assertEqual((report["postponed"], report["not_final"]), (["6"], ["7"]))
        self.assertIsNone(self.row("6")[0])

    def test_dry_run_writes_nothing_and_one_board_per_date(self):
        self.add("8", "DET", "MEM", "2026-12-03T00:00:00Z")
        self.add("9", "BOS", "CHA", "2026-12-03T00:30:00Z")
        report, board = self.run_sweep(apply=False)
        self.assertEqual(len(report["settled"]), 2)
        self.assertEqual(board.call_count, 1)
        self.assertIsNone(self.row("8")[0])

    def test_no_pick_without_both_teams(self):
        game = {"game_id": "0022601227", "home_tricode": "", "away_tricode": "PHI", "home_team_id": 0,
                "away_team_id": IDS["PHI"], "game_time_utc": "2026-12-11T00:00:00Z", "status": "pre"}
        self.assertFalse(nba_predictions.log_pregame(game, 0.5, now=NOW))


if __name__ == "__main__":
    unittest.main()
