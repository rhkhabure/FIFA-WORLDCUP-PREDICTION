"""Runtime feature capture correctness (plan WS2)."""

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import feature_provenance
import nba_predictions
import predictions
from feature_provenance import normalize_utc, record_feature_provenance
from nba_api_client import _snapshot_from_scoreboard
from routes import match as match_routes

NBA_COLS = ["quarter", "quarter_time_elapsed_pct", "score_diff"]


def _rows(connection, sql="SELECT * FROM feature_provenance"):
    connection.row_factory = sqlite3.Row
    return connection.execute(sql).fetchall()


class TimestampTests(unittest.TestCase):
    def test_formats_normalise_to_one_utc_form(self):
        expected = "2026-12-06T20:00:00+00:00"
        self.assertEqual(normalize_utc("2026-12-06T20:00:00Z"), expected)
        self.assertEqual(normalize_utc("2026-12-06T20:00:00.000Z"), expected)
        self.assertEqual(normalize_utc("2026-12-06T23:00:00+03:00"), expected)
        self.assertEqual(normalize_utc("2026-12-06T20:00:00"), expected)
        self.assertIsNone(normalize_utc(None))

    def test_unparseable_cutoff_is_flagged_not_stored(self):
        connection = sqlite3.connect(":memory:")
        record_feature_provenance(
            connection, league="pl", prediction_id="m", snapshot_kind="k",
            model_version="v", feature_values={"a": 1}, cutoff_at="not a time",
        )
        row = _rows(connection)[0]
        self.assertIsNone(row["cutoff_at"])
        self.assertTrue(json.loads(row["missing_flags_json"])["cutoff_unparseable"])


class DedupTests(unittest.TestCase):
    def test_same_bucket_writes_one_row(self):
        connection = sqlite3.connect(":memory:")
        kwargs = dict(
            league="pl", prediction_id="g1", snapshot_kind="football_live_neural",
            model_version="v", feature_values={"a": 1}, dedup_key="m40",
        )
        self.assertTrue(record_feature_provenance(connection, **kwargs))
        self.assertFalse(record_feature_provenance(connection, **kwargs))
        self.assertTrue(record_feature_provenance(connection, **{**kwargs, "dedup_key": "m45"}))
        self.assertEqual(len(_rows(connection)), 2)

    def test_rows_without_dedup_key_are_not_deduplicated(self):
        connection = sqlite3.connect(":memory:")
        for _ in range(2):
            record_feature_provenance(
                connection, league="nba", prediction_id="g1", snapshot_kind="nba_pregame",
                model_version="v", feature_values={"a": 1},
            )
        self.assertEqual(len(_rows(connection)), 2)

    def test_existing_table_gains_dedup_column(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE feature_provenance (provenance_id INTEGER PRIMARY KEY, "
            "league TEXT NOT NULL, prediction_id TEXT NOT NULL, snapshot_kind TEXT NOT NULL, "
            "model_version TEXT, schema_version TEXT NOT NULL, feature_schema_hash TEXT NOT NULL, "
            "feature_values_json TEXT, source_metadata_json TEXT, captured_at TEXT NOT NULL, "
            "generated_at TEXT NOT NULL, cutoff_at TEXT, status TEXT NOT NULL, "
            "missing_flags_json TEXT, fallback_flags_json TEXT)"
        )
        record_feature_provenance(
            connection, league="pl", prediction_id="g", snapshot_kind="k",
            model_version="v", feature_values={"a": 1}, dedup_key="m0",
        )
        self.assertEqual(_rows(connection)[0]["dedup_key"], "m0")


class FootballLiveCaptureTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = str(Path(self._dir.name) / "f.db")
        self._patch = mock.patch.object(
            match_routes, "_conn", lambda: sqlite3.connect(self.db)
        )
        self._patch.start()
        feature_provenance.reset_capture_failures()

    def tearDown(self):
        self._patch.stop()
        self._dir.cleanup()

    def capture(self, minute, status):
        return match_routes.capture_football_live_provenance(
            league="pl", home_team="Arsenal", away_team="Chelsea",
            minute=minute, status=status, feat=[0.0] * 11,
            now=datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc),
        )

    def test_bucket_grid(self):
        self.assertEqual(match_routes.football_live_bucket(0, "In Play"), 0)
        self.assertEqual(match_routes.football_live_bucket(44, "In Play"), 40)
        self.assertEqual(match_routes.football_live_bucket(47, "Half Time"), 45)
        self.assertEqual(match_routes.football_live_bucket(96, "In Play"), 90)

    def test_repeated_polls_in_one_bucket_produce_one_row(self):
        self.assertTrue(self.capture(41, "In Play"))
        self.assertFalse(self.capture(43, "In Play"))
        self.assertTrue(self.capture(46, "In Play"))
        connection = sqlite3.connect(self.db)
        rows = _rows(connection)
        connection.close()
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["prediction_id"] for row in rows},
                         {"football-live:pl:Arsenal:Chelsea:2026-12-06"})

    def test_finished_and_not_started_are_not_captured(self):
        self.assertFalse(self.capture(90, "Finished"))
        self.assertFalse(self.capture(0, "Not Started"))
        self.assertFalse(self.capture(90, None))
        self.assertFalse(Path(self.db).exists() and _rows(sqlite3.connect(self.db)))

    def test_capture_failure_is_counted(self):
        with mock.patch.object(match_routes, "record_feature_provenance", side_effect=RuntimeError):
            self.assertFalse(self.capture(10, "In Play"))
        self.assertEqual(feature_provenance.capture_failure_counts(),
                         {"football_live_neural": 1})


class NBALiveCaptureTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self._patch = mock.patch.object(nba_predictions, "_db", self.connection)
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self.connection.close()

    def capture(self, quarter, pct, status="live", flags=None):
        return nba_predictions.record_live_feature_provenance(
            "g1", NBA_COLS, [quarter, pct, 3], "nba-v1",
            game_status=status, fallback_flags=flags,
            now=datetime(2026, 12, 6, 1, 0, tzinfo=timezone.utc),
        )

    def test_bucket_is_quarter_by_three_minute_block(self):
        bucket = nba_predictions.nba_live_bucket
        self.assertEqual(bucket({"quarter": 1, "quarter_time_elapsed_pct": 0.0}), "q1b0")
        self.assertEqual(bucket({"quarter": 2, "quarter_time_elapsed_pct": 0.26}), "q2b1")
        self.assertEqual(bucket({"quarter": 4, "quarter_time_elapsed_pct": 1.0}), "q4b3")
        self.assertEqual(bucket({"quarter": 5, "quarter_time_elapsed_pct": 1.0}), "q5b0")

    def test_finished_game_produces_no_row(self):
        self.assertFalse(self.capture(4, 1.0, status="final"))
        self.assertFalse(self.capture(0, 0.0, status="pre"))

    def test_live_dedup_and_cutoff_is_generation_time(self):
        self.assertTrue(self.capture(2, 0.10))
        self.assertFalse(self.capture(2, 0.20))
        row = _rows(self.connection)[0]
        self.assertEqual(row["cutoff_at"], row["generated_at"])
        self.assertEqual(row["dedup_key"], "q2b0")

    def test_scoreboard_fallback_vector_carries_flags(self):
        snapshot = _snapshot_from_scoreboard(
            {"period": 3, "clock": "PT05M00.00S", "home_score": 70, "away_score": 66},
            1500.0, 1500.0, 0, 0.0, 0.0,
        )
        self.assertTrue(snapshot["fallback_flags"]["possession_default"])
        self.capture(3, 0.5, flags=snapshot["fallback_flags"])
        flags = json.loads(_rows(self.connection)[0]["fallback_flags_json"])
        self.assertTrue(flags["scoreboard_only"])


class PregameInputsTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = str(Path(self._dir.name) / "football.db")
        self._patch = mock.patch.object(predictions, "DB_PATH", self.db)
        self._patch.start()
        predictions.init_db()

    def tearDown(self):
        self._patch.stop()
        self._dir.cleanup()

    def log(self, metadata):
        predictions.log_pre_lineup(
            match_id="m1", home_team="Ipswich", away_team="Arsenal",
            kickoff_utc="2026-12-06T15:00:00Z", season=2026,
            dc_home=20.0, dc_draw=25.0, dc_away=55.0, dc_lam=0.9, dc_mu=2.1,
            league="pl", input_metadata=metadata,
        )

    def provenance(self):
        connection = sqlite3.connect(self.db)
        try:
            return _rows(connection)[0]
        finally:
            connection.close()

    def test_pregame_provenance_stores_dc_inputs_not_outputs(self):
        inputs = {"home_alpha": 0.8, "home_beta": 1.3, "away_alpha": 1.6,
                  "away_beta": 0.7, "gamma": 1.2, "rho": -0.05, "draw_propensity": 0.1}
        self.log({"dc_inputs": inputs, "home": {"prior_fallback": True}, "away": {}})
        row = self.provenance()
        values = json.loads(row["feature_values_json"])
        self.assertEqual(values["home_alpha"], 0.8)
        self.assertNotIn("dc_home", values)
        self.assertEqual(json.loads(row["source_metadata_json"])["outputs"]["dc_home"], 20.0)
        self.assertTrue(json.loads(row["fallback_flags_json"])["home_prior_fallback"])
        self.assertEqual(row["status"], "complete")

    def test_missing_inputs_are_incomplete_not_filled_with_outputs(self):
        self.log({"home": {}, "away": {}})
        row = self.provenance()
        self.assertEqual(row["status"], "incomplete")
        self.assertTrue(json.loads(row["missing_flags_json"])["dc_inputs"])

    def test_provenance_failure_rolls_back_prediction(self):
        with mock.patch.object(predictions, "record_feature_provenance", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.log({})
        connection = sqlite3.connect(self.db)
        count = connection.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
        connection.close()
        self.assertEqual(count, 0)


if __name__ == "__main__":
    unittest.main()
