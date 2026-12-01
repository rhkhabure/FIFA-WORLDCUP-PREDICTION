import sqlite3
import unittest

from feature_provenance import record_feature_provenance


class FeatureProvenanceTests(unittest.TestCase):
    def test_records_schema_hash_and_cutoff_metadata(self):
        connection = sqlite3.connect(":memory:")
        record_feature_provenance(
            connection,
            league="nba",
            prediction_id="g1",
            snapshot_kind="nba_pregame",
            model_version="v1",
            feature_values={"home_elo": 1500, "away_elo": 1490},
            source_metadata={"provider": "nba.com"},
            captured_at="2026-01-01T00:00:00+00:00",
            generated_at="2026-01-01T00:01:00+00:00",
            cutoff_at="2026-01-01T01:00:00+00:00",
        )
        row = connection.execute(
            "SELECT status, feature_schema_hash, cutoff_at FROM feature_provenance"
        ).fetchone()
        self.assertEqual(row[0], "complete")
        self.assertTrue(row[1])
        self.assertEqual(row[2], "2026-01-01T01:00:00+00:00")
        connection.close()


if __name__ == "__main__":
    unittest.main()
