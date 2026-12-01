import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.reconcile_prediction_results import build_manifest


class PredictionReconciliationTests(unittest.TestCase):
    def test_local_football_snapshot_creates_proposal_without_writing(self):
        with tempfile.TemporaryDirectory() as directory:
            football = Path(directory) / "football.db"
            nba = Path(directory) / "nba.db"
            connection = sqlite3.connect(football)
            connection.executescript(
                """CREATE TABLE predictions (
                    match_id TEXT, home_team TEXT, away_team TEXT,
                    kickoff_utc TEXT, actual_hg INTEGER, actual_ag INTEGER,
                    actual_result TEXT
                );
                CREATE TABLE match_snapshots (
                    match_id TEXT, h_score INTEGER, a_score INTEGER,
                    status TEXT, snapped_at TEXT
                );
                INSERT INTO predictions VALUES
                    ('g1','A','B','2026-01-01T12:00:00Z',NULL,NULL,NULL);
                INSERT INTO match_snapshots VALUES
                    ('g1',2,1,'Finished','2026-01-01T14:00:00Z');"""
            )
            connection.commit()
            connection.close()
            connection = sqlite3.connect(nba)
            connection.execute(
                "CREATE TABLE predictions (league TEXT, id INTEGER, game_id TEXT, "
                "home_team TEXT, away_team TEXT, game_time_utc TEXT, "
                "pregame_logged_at TEXT, home_score INTEGER, away_score INTEGER)"
            )
            connection.commit()
            connection.close()

            manifest = build_manifest(
                football,
                nba,
                datetime(2026, 12, 1, tzinfo=timezone.utc),
            )

            proposal = manifest["football"]["proposals"][0]
            self.assertEqual(proposal["proposed_result"], "H")
            self.assertEqual(manifest["nba"]["proposal_count"], 0)
            check = sqlite3.connect(football)
            try:
                self.assertEqual(
                    check.execute(
                        "SELECT actual_hg FROM predictions"
                    ).fetchone()[0],
                    None,
                )
            finally:
                check.close()


if __name__ == "__main__":
    unittest.main()
