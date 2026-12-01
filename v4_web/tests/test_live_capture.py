"""Server-side live capture and uptime log (plan WS4)."""

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import live_capture
import predictions
from live_capture import (
    capture_football_once,
    estimate_minute,
    football_candidate_leagues,
    nba_candidate_games,
)

NOW = datetime(2026, 12, 6, 16, 0, tzinfo=timezone.utc)


def _fixture(league, kickoff, result=None):
    return {"league": league, "kickoff_utc": kickoff, "actual_result": result}


class MinuteEstimateTests(unittest.TestCase):
    def test_first_half_half_time_and_second_half(self):
        kickoff = NOW - timedelta(minutes=20)
        self.assertEqual(estimate_minute(kickoff, NOW, "In Play"), 20)
        self.assertEqual(estimate_minute(NOW - timedelta(minutes=49), NOW, "In Play"), 45)
        self.assertEqual(estimate_minute(NOW - timedelta(minutes=55), NOW, "Half Time"), 45)
        self.assertEqual(estimate_minute(NOW - timedelta(minutes=80), NOW, "In Play"), 63)
        self.assertEqual(estimate_minute(NOW - timedelta(minutes=125), NOW, "In Play"), 90)
        self.assertIsNone(estimate_minute(NOW - timedelta(minutes=80), NOW, "Finished"))


class FootballCaptureTests(unittest.TestCase):
    def test_candidate_leagues_only_inside_match_window(self):
        rows = [
            _fixture("pl", "2026-12-06T15:00:00Z"),
            _fixture("seriea", "2026-12-06T14:30:00Z"),
            _fixture("laliga", "2026-12-06T19:00:00Z"),          # not started
            _fixture("bundesliga", "2026-12-06T11:00:00Z"),      # window over
            _fixture("ligue1", "2026-12-06T15:00:00Z", "H"),     # settled
        ]
        self.assertEqual(
            football_candidate_leagues(rows, NOW),
            {"pl": {"2026-12-06"}, "seriea": {"2026-12-06"}},
        )

    def _run(self, rows, pl=(), other=()):
        captured = []
        fetched = []

        def fetch_other(league, dates, now):
            fetched.append(league)
            return [m for m in other if m["league"] == league]

        def capture(**kwargs):
            captured.append(kwargs)
            return len(captured) == 1  # second capture is a duplicate

        summary = capture_football_once(
            NOW,
            load_rows=lambda: rows,
            fetch_pl=lambda: list(pl),
            fetch_other=fetch_other,
            feature_row=lambda *args: [0.0] * 11,
            capture=capture,
        )
        return summary, captured, fetched

    def _match(self, league, source, flags):
        return {"league": league, "home": "A", "away": "B", "status": "In Play",
                "minute": 60, "home_score": 1, "away_score": 0,
                "source": source, "flags": flags}

    def test_no_live_window_makes_no_provider_calls(self):
        summary, captured, fetched = self._run([_fixture("seriea", "2026-12-07T15:00:00Z")])
        self.assertEqual((summary["candidate_games"], fetched, captured), (0, [], []))

    def test_sources_flags_and_duplicates_are_reported(self):
        rows = [_fixture("pl", "2026-12-06T15:00:00Z"), _fixture("seriea", "2026-12-06T15:00:00Z")]
        summary, captured, fetched = self._run(
            rows,
            pl=[self._match("pl", "fpl", {})],
            other=[self._match("seriea", "football-data.org",
                               {"minute_estimated_from_kickoff": True})],
        )
        self.assertEqual(fetched, ["seriea"])
        self.assertEqual(summary["live_games"], 2)
        self.assertEqual((summary["vectors_written"], summary["duplicates"]), (1, 1))
        flags = {c["source"]: c["fallback_flags"] for c in captured}
        self.assertEqual(flags["fpl"], {})
        self.assertTrue(flags["football-data.org"]["minute_estimated_from_kickoff"])

    def test_provider_error_is_counted_not_raised(self):
        def boom(*_):
            raise TimeoutError
        summary = capture_football_once(
            NOW, load_rows=lambda: [_fixture("seriea", "2026-12-06T15:00:00Z")],
            fetch_pl=lambda: [], fetch_other=boom,
            feature_row=lambda *a: [0.0], capture=lambda **k: True,
        )
        self.assertEqual(summary["errors"], 1)
        self.assertIn("seriea: TimeoutError", summary["notes"])


class NBACandidateTests(unittest.TestCase):
    def test_only_unsettled_games_inside_window(self):
        connection = sqlite3.connect(":memory:")
        connection.execute(
            "CREATE TABLE predictions (league TEXT, game_id TEXT, game_time_utc TEXT, home_score INTEGER)"
        )
        connection.executemany("INSERT INTO predictions VALUES (?,?,?,?)", [
            ("nba", "live", "2026-12-06T14:30:00Z", None),
            ("nba", "later", "2026-12-06T20:00:00Z", None),
            ("nba", "done", "2026-12-06T14:30:00Z", 110),
            ("nba", "old", "2026-12-06T10:00:00Z", None),
        ])
        self.assertEqual(nba_candidate_games(connection, NOW), ["live"])


class UptimeLogTests(unittest.TestCase):
    def test_every_run_is_logged_even_with_no_games(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            db = str(Path(directory) / "f.db")
            empty = {"candidate_games": 0, "live_games": 0, "vectors_written": 0,
                     "duplicates": 0, "errors": 0, "notes": []}
            with mock.patch.object(predictions, "DB_PATH", db), \
                    mock.patch.object(live_capture, "capture_football_once",
                                      return_value=empty):
                live_capture.run_capture("football_live")
                live_capture.run_capture("football_live")
            connection = sqlite3.connect(db)
            rows = connection.execute(
                "SELECT capture_kind, live_games, errors FROM capture_runs"
            ).fetchall()
            connection.close()
        self.assertEqual(rows, [("football_live", 0, 0)] * 2)


if __name__ == "__main__":
    unittest.main()
