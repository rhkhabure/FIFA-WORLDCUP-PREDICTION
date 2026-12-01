import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.classify_prediction_settlement import (
    classify_football,
    classify_nba,
)


class SettlementClassificationTests(unittest.TestCase):
    def test_classifies_football_settlement_anomalies_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "football.db"
            connection = sqlite3.connect(path)
            connection.execute(
                """CREATE TABLE predictions (
                    match_id TEXT, home_team TEXT, away_team TEXT,
                    kickoff_utc TEXT, actual_hg INTEGER, actual_ag INTEGER,
                    actual_result TEXT, pre_dc_home REAL, pre_dc_draw REAL,
                    pre_dc_away REAL, adj_home REAL, adj_draw REAL,
                    adj_away REAL, pre_logged_at TEXT, league TEXT
                )"""
            )
            connection.execute(
                """INSERT INTO predictions VALUES
                ('valid','A','B','2026-11-01T12:00:00Z',1,0,'H',
                 60,20,20,55,25,20,'2026-11-01T11:00:00Z','pl'),
                ('missing-score','A','C','2026-11-01T12:00:00Z',NULL,NULL,'A',
                 30,30,40,NULL,NULL,NULL,NULL,'pl'),
                ('stale','D','E','2026-01-01T12:00:00Z',NULL,NULL,NULL,
                 30,30,40,30,30,40,NULL,'pl')"""
            )
            connection.commit()
            connection.close()

            report = classify_football(
                path, datetime(2026, 12, 1, tzinfo=timezone.utc)
            )

            self.assertEqual(report["categories"]["valid_settled"], 1)
            self.assertEqual(report["categories"]["result_missing_scores"], 1)
            self.assertEqual(report["categories"]["stale_unsettled"], 1)
            verification = sqlite3.connect(path)
            try:
                self.assertEqual(
                    verification.execute(
                        "SELECT COUNT(*) FROM predictions"
                    ).fetchone()[0],
                    3,
                )
            finally:
                verification.close()

    def test_classifies_unverified_nba_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nba.db"
            connection = sqlite3.connect(path)
            connection.execute(
                """CREATE TABLE predictions (
                    id INTEGER, league TEXT, game_id TEXT, home_team TEXT,
                    away_team TEXT, game_time_utc TEXT, pregame_logged_at TEXT,
                    home_score INTEGER, away_score INTEGER, correct INTEGER,
                    brier REAL, home_win_prob REAL, away_win_prob REAL
                )"""
            )
            connection.execute(
                """INSERT INTO predictions VALUES
                (1,'nba','g1','A','B',NULL,NULL,100,90,1,.2,.6,.4),
                (2,'nba','g2','C','D','2026-11-30T12:00:00Z',
                 '2026-11-30T11:00:00Z',90,95,0,.2,.4,.6),
                (3,'nba','g3','E','F',NULL,NULL,NULL,NULL,NULL,NULL,.5,.5)"""
            )
            connection.commit()
            connection.close()

            report = classify_nba(
                path, datetime(2026, 12, 1, tzinfo=timezone.utc)
            )

            self.assertEqual(report["categories"]["valid_verified_settled"], 1)
            self.assertEqual(report["categories"]["completed_unverified"], 1)
            self.assertEqual(report["categories"]["completed_missing_game_timestamp"], 1)
            self.assertEqual(report["categories"]["unsettled"], 1)


if __name__ == "__main__":
    unittest.main()
