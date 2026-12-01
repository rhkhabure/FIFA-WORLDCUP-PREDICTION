import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.repair_nba_provenance import apply_repairs


class NbaProvenanceRepairTests(unittest.TestCase):
    def test_dry_run_does_not_change_game_time(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nba.db"
            connection = sqlite3.connect(path)
            connection.execute(
                """CREATE TABLE predictions (
                   id INTEGER PRIMARY KEY, league TEXT, game_id TEXT,
                   game_time_utc TEXT, game_time_original_utc TEXT,
                   game_time_source TEXT, game_time_source_url TEXT,
                   game_time_evidence_at TEXT, game_competition_type TEXT,
                   game_provenance_status TEXT, pregame_provenance_status TEXT,
                   pregame_evidence_source TEXT, pregame_evidence_at TEXT
                )"""
            )
            connection.execute(
                "INSERT INTO predictions (id, league, game_id) VALUES (1, 'nba', '002001')"
            )
            connection.commit()
            connection.close()

            record = {
                "game_id": "002001",
                "primary_source": "nba.com",
                "primary_url": "https://www.nba.com/game/002001",
                "official_game_time_utc": "2026-01-01T01:00:00Z",
                "competition_type": "regular_season",
            }
            result = apply_repairs(path, [record], apply=False,
                                   repair_prediction_provenance=False)
            self.assertEqual(result["applied"][0]["action"], "repair_game_time")
            check = sqlite3.connect(path)
            stored = check.execute(
                "SELECT game_time_utc FROM predictions WHERE id=1"
            ).fetchone()[0]
            check.close()
            self.assertIsNone(stored)


if __name__ == "__main__":
    unittest.main()
