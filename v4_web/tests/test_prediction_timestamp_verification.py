import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.verify_prediction_timestamps import build_report


class PredictionTimestampVerificationTests(unittest.TestCase):
    def test_classifies_unknown_and_ordered_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            football = Path(directory) / "football.db"
            nba = Path(directory) / "nba.db"
            connection = sqlite3.connect(football)
            connection.execute(
                """CREATE TABLE predictions (
                    match_id TEXT, kickoff_utc TEXT, pre_logged_at TEXT,
                    actual_result TEXT
                )"""
            )
            connection.executemany(
                "INSERT INTO predictions VALUES (?, ?, ?, ?)",
                [
                    ("a", "2026-01-01T12:00:00Z", "2026-01-01T11:00:00Z", "H"),
                    ("b", "2026-01-01T12:00:00Z", None, None),
                    ("c", "2026-01-01T12:00:00Z", "2026-01-01T13:00:00Z", "A"),
                ],
            )
            connection.commit()
            connection.close()
            connection = sqlite3.connect(nba)
            connection.execute(
                """CREATE TABLE predictions (
                    league TEXT, id INTEGER, game_id TEXT,
                    game_time_utc TEXT, pregame_logged_at TEXT,
                    home_score INTEGER, away_score INTEGER
                )"""
            )
            connection.execute(
                "INSERT INTO predictions VALUES "
                "('nba',1,'g1','2026-01-01T12:00:00Z',"
                "'2026-01-01T11:00:00Z',100,90)"
            )
            connection.commit()
            connection.close()

            report = build_report(football, nba)
            categories = report["football"]["categories"]
            self.assertEqual(categories["verified_pregame"], 1)
            self.assertEqual(categories["timestamp_unknown"], 1)
            self.assertEqual(categories["verified_postkickoff"], 1)
            self.assertEqual(report["nba"]["categories"]["verified_pregame"], 1)


if __name__ == "__main__":
    unittest.main()
