import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from scripts.classify_nba_provenance import build_manifest


class NbaProvenanceTests(unittest.TestCase):
    def test_missing_game_time_is_quarantined(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nba.db"
            connection = sqlite3.connect(path)
            connection.execute(
                """CREATE TABLE predictions (
                   game_id TEXT, league TEXT, home_team TEXT, away_team TEXT,
                   game_time_utc TEXT, pregame_logged_at TEXT
                )"""
            )
            connection.execute(
                """INSERT INTO predictions VALUES
                   ('002001', 'nba', 'A', 'B', NULL, '2026-01-01T10:00:00Z')"""
            )
            connection.commit()
            connection.close()

            manifest = build_manifest(
                path, datetime(2026, 12, 1, tzinfo=timezone.utc)
            )
            record = manifest["records"][0]
            self.assertEqual(
                record["game_time_reason"], "official_game_time_required"
            )
            self.assertFalse(record["safe_for_feedback_evaluation"])


if __name__ == "__main__":
    unittest.main()
