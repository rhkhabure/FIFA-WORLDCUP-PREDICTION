"""Lineup adjustment must be a pregame snapshot (plan P6.4, WS2.4, WS2.5)."""

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import predictions
from fotmob import LINEUP_LEAD_BEFORE_KICKOFF, lineup_window_is_open
from prediction_job import select_lineup_candidates

KICKOFF = datetime(2026, 12, 6, 20, 0, tzinfo=timezone.utc)
KICKOFF_Z = "2026-12-06T20:00:00Z"


def _row(**overrides):
    row = {
        "match_id": "m1",
        "home_team": "Arsenal",
        "away_team": "Chelsea",
        "kickoff_utc": KICKOFF_Z,
        "pre_logged_at": "2026-12-05T10:00:00+00:00",
        "adj_logged_at": None,
        "actual_result": None,
        "league": "pl",
    }
    row.update(overrides)
    return row


class LineupWindowTests(unittest.TestCase):
    def test_window_opens_before_kickoff_and_closes_at_kickoff(self):
        lead = timedelta(seconds=LINEUP_LEAD_BEFORE_KICKOFF)
        self.assertFalse(lineup_window_is_open(KICKOFF_Z, KICKOFF - lead - timedelta(seconds=1)))
        self.assertTrue(lineup_window_is_open(KICKOFF_Z, KICKOFF - lead))
        self.assertTrue(lineup_window_is_open(KICKOFF_Z, KICKOFF - timedelta(minutes=1)))
        self.assertFalse(lineup_window_is_open(KICKOFF_Z, KICKOFF))
        self.assertFalse(lineup_window_is_open(None, KICKOFF))

    def test_candidates_only_inside_pregame_window(self):
        now = KICKOFF - timedelta(minutes=45)
        rows = [
            _row(match_id="in_window"),
            _row(match_id="later", kickoff_utc="2026-12-07T20:00:00Z"),
            _row(match_id="started", kickoff_utc="2026-12-06T19:00:00Z"),
            _row(match_id="seriea", league="seriea"),
            _row(match_id="finished", actual_result="H"),
            _row(match_id="done", adj_logged_at="2026-12-06T19:10:00+00:00"),
            _row(match_id="no_pre", pre_logged_at=None),
        ]
        picked = select_lineup_candidates(rows, now)
        self.assertEqual([(p["match_id"], d) for p, d in picked], [("in_window", "20261206")])

    def test_candidate_date_is_fixture_kickoff_date_not_today(self):
        late = "2026-12-07T00:30:00Z"
        now = datetime(2026, 12, 6, 23, 30, tzinfo=timezone.utc)
        picked = select_lineup_candidates([_row(kickoff_utc=late)], now)
        self.assertEqual(picked[0][1], "20261207")


class AdjustedTimingTests(unittest.TestCase):
    def test_before_kickoff_check_handles_both_timestamp_formats(self):
        self.assertTrue(predictions.adjusted_logged_before_kickoff(
            {"adj_logged_at": "2026-12-06T19:00:00.000Z", "kickoff_utc": "2026-12-06T20:00:00+00:00"}))
        self.assertFalse(predictions.adjusted_logged_before_kickoff(
            {"adj_logged_at": "2026-12-06T21:00:00+00:00", "kickoff_utc": KICKOFF_Z}))
        self.assertFalse(predictions.adjusted_logged_before_kickoff(
            {"adj_logged_at": None, "kickoff_utc": KICKOFF_Z}))


class LogPostLineupTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = str(Path(self._dir.name) / "football.db")
        self._patch = mock.patch.object(predictions, "DB_PATH", self.db)
        self._patch.start()
        predictions.init_db()
        predictions.log_pre_lineup(
            match_id="m1", home_team="Real Madrid", away_team="Sevilla",
            kickoff_utc=KICKOFF_Z, season=2026,
            dc_home=0.6, dc_draw=0.25, dc_away=0.15, dc_lam=1.8, dc_mu=0.9,
            league="laliga",
        )

    def tearDown(self):
        self._patch.stop()
        self._dir.cleanup()

    def _log(self, now):
        return predictions.log_post_lineup(
            match_id="m1", adj_home=0.55, adj_draw=0.27, adj_away=0.18,
            adj_lam=1.7, adj_mu=0.95, absent_home=[], absent_away=[],
            provider_match_id="999", cache_age_seconds=30.0, now=now,
        )

    def _query(self, sql):
        connection = sqlite3.connect(self.db)
        try:
            return connection.execute(sql).fetchall()
        finally:
            connection.close()

    def test_pregame_snapshot_records_real_league_with_provenance(self):
        self.assertTrue(self._log(KICKOFF - timedelta(minutes=50)))
        self.assertIsNotNone(self._query("SELECT adj_logged_at FROM predictions")[0][0])
        provenance = self._query(
            "SELECT league, cutoff_at FROM feature_provenance "
            "WHERE snapshot_kind='football_post_lineup'"
        )
        self.assertEqual(provenance, [("laliga", "2026-12-06T20:00:00+00:00")])

    def test_snapshot_after_kickoff_is_rejected(self):
        self.assertFalse(self._log(KICKOFF + timedelta(minutes=5)))
        row = self._query("SELECT adj_logged_at, adj_home, adj_status, adj_reason FROM predictions")[0]
        self.assertEqual(row, (None, None, "rejected", "after_kickoff"))
        self.assertEqual(
            self._query("SELECT COUNT(*) FROM feature_provenance WHERE snapshot_kind='football_post_lineup'"),
            [(0,)],
        )
        self.assertEqual(
            self._query("SELECT status, reason FROM adjustment_attempts"),
            [("rejected", "after_kickoff")],
        )

    def test_provenance_failure_rolls_back_adjusted_snapshot(self):
        with mock.patch.object(predictions, "record_feature_provenance", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self._log(KICKOFF - timedelta(minutes=50))
        self.assertEqual(self._query("SELECT adj_logged_at FROM predictions"), [(None,)])

    def test_accuracy_stats_ignore_adjustments_saved_after_kickoff(self):
        connection = sqlite3.connect(self.db)
        connection.execute(
            "UPDATE predictions SET adj_home=0.5, adj_draw=0.3, adj_away=0.2, "
            "adj_logged_at='2026-12-06T21:00:00+00:00', adj_correct=1, "
            "actual_result='H', pre_correct=1"
        )
        connection.commit()
        connection.close()
        stats = predictions.get_accuracy_stats()
        self.assertEqual(stats["pre_total"], 1)
        self.assertEqual(stats["adj_total"], 0)


if __name__ == "__main__":
    unittest.main()
