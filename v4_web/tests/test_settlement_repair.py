import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.apply_settlement_repairs import apply_manifest


class SettlementRepairTests(unittest.TestCase):
    def test_dry_run_does_not_change_database(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "football.db"
            connection = sqlite3.connect(database)
            connection.execute(
                """CREATE TABLE predictions (
                    match_id TEXT PRIMARY KEY, actual_result TEXT,
                    actual_hg INTEGER, actual_ag INTEGER,
                    result_logged_at TEXT, pre_correct INTEGER, adj_correct INTEGER
                )"""
            )
            connection.execute(
                "INSERT INTO predictions VALUES ('g1',NULL,NULL,NULL,NULL,NULL,NULL)"
            )
            connection.commit()
            connection.close()
            manifest = {
                "read_only": True,
                "approval_required": True,
                "football": {"proposals": [{
                    "match_id": "g1",
                    "current_result": None,
                    "current_home_score": None,
                    "current_away_score": None,
                    "proposed_result": "H",
                    "proposed_home_score": 2,
                    "proposed_away_score": 1,
                }]},
                "nba": {"proposals": []},
            }

            result = apply_manifest(manifest, database, database)

            self.assertEqual(result["changed"], 0)
            check = sqlite3.connect(database)
            self.assertEqual(
                check.execute(
                    "SELECT actual_result FROM predictions"
                ).fetchone()[0],
                None,
            )
            check.close()


if __name__ == "__main__":
    unittest.main()
