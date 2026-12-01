import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_prediction_results import audit_football, audit_nba


NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


class PredictionResultsAuditTests(unittest.TestCase):
    def test_football_audit_finds_settlement_gaps_and_timestamp_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "football.db"
            db = sqlite3.connect(path)
            db.execute("""
                CREATE TABLE predictions (
                    home_team TEXT, away_team TEXT, kickoff_utc TEXT,
                    actual_hg INTEGER, actual_ag INTEGER, actual_result TEXT,
                    result_logged_at TEXT, pre_correct INTEGER, adj_correct INTEGER,
                    pre_logged_at TEXT
                )
            """)
            db.executemany("INSERT INTO predictions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                ("A", "B", "2026-11-29T10:00:00+00:00", 2, 1, None, None, None, None, "2026-11-29T09:00:00+00:00"),
                ("C", "D", "2026-11-29T11:00:00+00:00", None, None, None, None, None, None, "2026-11-29T12:00:00+00:00"),
                ("E", "F", "2026-11-29T12:00:00+00:00", 1, 1, "X", None, None, None, "2026-11-29T11:00:00+00:00"),
            ])
            db.commit()
            db.close()

            report = audit_football(path, now=NOW)

            self.assertEqual(report["with_final_scores"], 2)
            self.assertEqual(report["settled_scores_missing_result"], 1)
            self.assertEqual(report["invalid_actual_result"], 1)
            self.assertEqual(report["prediction_after_kickoff"], 1)
            self.assertEqual(report["stale_unsettled"], 1)

    def test_nba_audit_finds_unsettled_completed_game(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nba.db"
            db = sqlite3.connect(path)
            db.execute("""
                CREATE TABLE predictions (
                    league TEXT, game_id TEXT, game_time_utc TEXT,
                    pregame_logged_at TEXT, home_win_prob REAL,
                    away_win_prob REAL, home_score INTEGER, away_score INTEGER,
                    correct INTEGER, brier REAL
                )
            """)
            db.execute(
                "INSERT INTO predictions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("nba", "g1", "2026-11-29T10:00:00+00:00",
                 "2026-11-29T09:00:00+00:00", .6, .4, 110, 100, None, None),
            )
            db.commit()
            db.close()

            report = audit_nba(path, now=NOW)

            self.assertEqual(report["with_final_scores"], 1)
            self.assertEqual(report["completed_missing_correct"], 1)
            self.assertEqual(report["completed_missing_brier"], 1)
            self.assertEqual(report["unverified_completed"], 0)


if __name__ == "__main__":
    unittest.main()
