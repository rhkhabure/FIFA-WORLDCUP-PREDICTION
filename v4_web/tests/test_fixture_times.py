"""Kickoff corrections from ESPN's schedule (placeholder and rescheduled kickoffs)."""

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1].parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import predictions
from fixture_times import board_events, due_for_check, find_kickoff, reconcile_kickoffs

NOW = datetime(2026, 12, 2, 6, 0, tzinfo=timezone.utc)


def _board(*events):
    return {"events": [{
        "id": eid, "date": when, "status": {"type": {"name": status}},
        "competitions": [{"timeValid": valid, "competitors": [
            {"homeAway": "home", "team": {"displayName": home}},
            {"homeAway": "away", "team": {"displayName": away}}]}]}
        for eid, when, home, away, valid, status in events]}


def _p(mid, home, away, kickoff, league="laliga", **extra):
    return {"match_id": mid, "home_team": home, "away_team": away, "kickoff_utc": kickoff,
            "league": league, "actual_result": None, **extra}


class MatchingTests(unittest.TestCase):
    def test_placeholder_matched_to_real_time_on_another_day(self):
        events = board_events(_board(
            ("1", "2026-12-04T20:00Z", "Alavés", "Espanyol", True, "STATUS_SCHEDULED"),
            ("2", "2026-12-06T20:00Z", "Atlético Madrid", "Real Betis", True, "STATUS_SCHEDULED")))
        ev = find_kickoff(_p("a", "Alaves", "Espanyol", "2026-12-06T00:00:00.000Z"), events)
        self.assertEqual(ev["id"], "1")
        self.assertIsNone(find_kickoff(_p("b", "Alaves", "Espanyol", "2026-12-20T00:00:00Z"), events))

    def test_due_window(self):
        rows = [_p("soon", "A", "B", "2026-12-05T00:00:00Z"),
                _p("today_placeholder", "A", "B", "2026-12-02T00:00:00Z"),
                _p("far", "A", "B", "2027-01-10T00:00:00Z"),
                _p("settled", "A", "B", "2026-12-03T00:00:00Z", actual_result="H"),
                _p("unknown_league", "A", "B", "2026-12-03T00:00:00Z", league="mls")]
        self.assertEqual([p["match_id"] for p in due_for_check(rows, NOW)],
                         ["soon", "today_placeholder"])


class ReconcileTests(unittest.TestCase):
    def test_outcomes(self):
        board = _board(
            ("1", "2026-12-05T13:00Z", "Racing Santander", "Deportivo", True, "STATUS_SCHEDULED"),
            ("2", "2026-12-06T20:00Z", "Getafe", "Valencia", False, "STATUS_SCHEDULED"),
            ("3", "2026-12-06T15:15Z", "Athletic Club", "Real Madrid", True, "STATUS_POSTPONED"))
        rows = [_p("fix", "Racing Santander", "Deportivo La Coruna", "2026-12-06T00:00:00.000Z"),
                _p("tbc", "Getafe", "Valencia", "2026-12-06T00:00:00.000Z"),
                _p("ppd", "Athletic Club", "Real Madrid", "2026-12-06T00:00:00.000Z"),
                _p("gone", "Elche", "Osasuna", "2026-12-06T00:00:00.000Z")]
        calls = []
        counts = reconcile_kickoffs(rows, lambda *a: calls.append(a) or "updated", NOW,
                                    board=lambda slug, date: board)
        self.assertEqual(calls, [("fix", "2026-12-05T13:00:00Z", "espn")])
        self.assertEqual(counts, {"checked": 4, "updated": 1, "time_not_confirmed": 1,
                                  "postponed_or_cancelled": 1, "not_found": 1})


class UpdateKickoffTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = Path(self._dir.name) / "p.db"
        self._patch = mock.patch.object(predictions, "DB_PATH", self.db)
        self._patch.start()
        predictions.init_db()
        with sqlite3.connect(self.db) as c:
            c.execute("INSERT INTO predictions (match_id, kickoff_utc, pre_logged_at) "
                      "VALUES ('m', '2026-12-06T00:00:00.000Z', '2026-12-01T10:00:00+00:00')")

    def tearDown(self):
        self._patch.stop()
        self._dir.cleanup()

    def _row(self):
        with sqlite3.connect(self.db) as c:
            c.row_factory = sqlite3.Row
            return dict(c.execute("SELECT * FROM predictions WHERE match_id='m'").fetchone())

    def test_update_keeps_first_logged_kickoff(self):
        self.assertEqual(predictions.update_kickoff("m", "2026-12-05T13:00Z", "espn", NOW), "updated")
        self.assertEqual(predictions.update_kickoff("m", "2026-12-05T17:30Z", "espn", NOW), "updated")
        row = self._row()
        self.assertEqual(row["kickoff_utc"], "2026-12-05T17:30:00Z")
        self.assertEqual(row["kickoff_logged_utc"], "2026-12-06T00:00:00.000Z")
        self.assertEqual(row["kickoff_source"], "espn")
        self.assertEqual(predictions.update_kickoff("m", "2026-12-05T17:30:30Z", "espn", NOW),
                         "unchanged")

    def test_refusals(self):
        self.assertEqual(predictions.update_kickoff("x", "2026-12-05T13:00Z", "espn", NOW), "missing")
        self.assertEqual(predictions.update_kickoff("m", "2026-12-01T13:00Z", "espn", NOW),
                         "refused:started")
        self.assertEqual(predictions.update_kickoff("m", "2026-12-01T09:00Z", "espn",
                                                    NOW - timedelta(days=2)),
                         "refused:pre_logged_at_after_new_kickoff")
        with sqlite3.connect(self.db) as c:
            c.execute("UPDATE predictions SET actual_result='H'")
        self.assertEqual(predictions.update_kickoff("m", "2026-12-05T13:00Z", "espn", NOW),
                         "refused:settled")
        self.assertEqual(self._row()["kickoff_utc"], "2026-12-06T00:00:00.000Z")


if __name__ == "__main__":
    unittest.main()
