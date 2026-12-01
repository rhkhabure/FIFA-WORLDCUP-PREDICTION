import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.classify_adjusted_input_provenance import build_manifest


class AdjustedInputProvenanceTests(unittest.TestCase):
    def test_manifest_keeps_legacy_rows_quarantined(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "predictions.db"
            connection = sqlite3.connect(path)
            connection.execute(
                """CREATE TABLE predictions (
                   match_id TEXT, league TEXT, home_team TEXT, away_team TEXT,
                   kickoff_utc TEXT, adj_home REAL, adj_draw REAL, adj_away REAL,
                   adj_status TEXT, adj_reason TEXT, adj_source TEXT,
                   adj_source_at TEXT
                )"""
            )
            connection.execute(
                """INSERT INTO predictions VALUES
                   ('legacy', 'pl', 'A', 'B', '2026-11-01T12:00:00Z',
                    NULL, NULL, NULL, NULL, NULL, NULL, NULL),
                   ('pending', 'pl', 'A', 'B', '2026-12-02T12:00:00Z',
                    NULL, NULL, NULL, NULL, NULL, NULL, NULL)"""
            )
            connection.commit()
            connection.close()

            manifest = build_manifest(
                path, datetime(2026, 12, 1, tzinfo=timezone.utc)
            )
            summary = manifest["summary"]
            self.assertEqual(summary["quarantined:legacy_reason_unavailable"], 1)
            self.assertEqual(summary["pending:fixture_not_started"], 1)
            self.assertFalse(manifest["records"][0]["safe_for_adjusted_evaluation"])


if __name__ == "__main__":
    unittest.main()
