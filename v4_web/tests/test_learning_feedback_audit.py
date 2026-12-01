import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.audit_learning_feedback import build_report


class LearningFeedbackAuditTests(unittest.TestCase):
    def test_reports_verified_feedback_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            football = Path(directory) / "football.db"
            nba = Path(directory) / "nba.db"
            connection = sqlite3.connect(football)
            connection.execute(
                """CREATE TABLE predictions (
                    match_id TEXT, home_team TEXT, away_team TEXT,
                    kickoff_utc TEXT, actual_result TEXT, actual_hg INTEGER,
                    actual_ag INTEGER, pre_dc_home REAL, pre_dc_draw REAL,
                    pre_dc_away REAL, pre_dc_lam REAL, pre_dc_mu REAL,
                    pre_rating_lam_factor REAL, pre_rating_mu_factor REAL,
                    pre_logged_at TEXT
                )"""
            )
            connection.executemany(
                "INSERT INTO predictions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    ("a", "A", "B", "2026-01-01T12:00:00Z", "H", 1, 0,
                     60, 20, 20, 1, 1, 1, 1, "2026-01-01T11:00:00Z"),
                    ("b", "A", "C", "2026-01-01T12:00:00Z", "A", 0, 1,
                     60, 20, 20, 1, 1, 1, 1, "2026-01-01T13:00:00Z"),
                ],
            )
            connection.commit()
            connection.close()
            connection = sqlite3.connect(nba)
            connection.execute(
                """CREATE TABLE predictions (
                    league TEXT, game_id TEXT, home_team_id INTEGER,
                    away_team_id INTEGER, home_score INTEGER, away_score INTEGER,
                    pregame_logged_at TEXT, game_time_utc TEXT,
                    home_win_prob REAL
                )"""
            )
            connection.execute(
                "INSERT INTO predictions VALUES "
                "('nba','0021',1,2,100,90,'2026-01-01T11:00:00Z',"
                "'2026-01-01T12:00:00Z',.6)"
            )
            connection.commit()
            connection.close()

            report = build_report(football, nba)
            self.assertEqual(report["football"]["eligible_feedback_rows"], 1)
            self.assertEqual(report["football"]["postkickoff_rows_excluded"], 1)
            self.assertEqual(report["nba"]["verified_evaluation_rows"], 1)


if __name__ == "__main__":
    unittest.main()
