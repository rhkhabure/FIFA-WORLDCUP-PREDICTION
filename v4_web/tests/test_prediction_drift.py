import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.diagnose_prediction_drift import build_report


class PredictionDriftTests(unittest.TestCase):
    def test_reports_coverage_and_verified_nba_sample(self):
        with tempfile.TemporaryDirectory() as directory:
            football = Path(directory) / "football.db"
            nba = Path(directory) / "nba.db"
            connection = sqlite3.connect(football)
            connection.execute(
                """CREATE TABLE predictions (
                    actual_result TEXT, pre_dc_home REAL, pre_dc_draw REAL,
                    pre_dc_away REAL, adj_home REAL, adj_draw REAL,
                    adj_away REAL, kickoff_utc TEXT, league TEXT
                )"""
            )
            connection.execute(
                "INSERT INTO predictions VALUES "
                "('H',60,20,20,55,25,20,'2026-01-01T12:00:00Z','pl')"
            )
            connection.commit()
            connection.close()
            connection = sqlite3.connect(nba)
            connection.execute(
                """CREATE TABLE predictions (
                    league TEXT, home_score INTEGER, away_score INTEGER,
                    game_time_utc TEXT, pregame_logged_at TEXT,
                    home_win_prob REAL, away_win_prob REAL,
                    model_version TEXT, conference TEXT,
                    home_team TEXT, away_team TEXT
                )"""
            )
            connection.execute(
                "INSERT INTO predictions VALUES "
                "('nba',100,90,'2026-01-01T12:00:00Z',"
                "'2026-01-01T11:00:00Z',.6,.4,'v1','East','A','B')"
            )
            connection.commit()
            connection.close()

            report = build_report(football, nba)
            self.assertEqual(report["football"]["adjusted_valid"], 1)
            self.assertEqual(report["nba"]["verified_completed"], 1)


if __name__ == "__main__":
    unittest.main()
