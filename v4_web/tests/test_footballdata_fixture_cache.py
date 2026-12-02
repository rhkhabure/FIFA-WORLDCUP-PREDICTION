"""football-data.org fixtures are cached (plan P1): page views must not
spend the 10 requests/minute free-tier budget, and errors serve stale data."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import footballdata

PAYLOAD = {"matches": [{"id": 1, "utcDate": "2026-12-05T15:00:00Z", "status": "TIMED",
                        "homeTeam": {"name": "Arsenal FC"}, "awayTeam": {"name": "Chelsea FC"},
                        "score": {"fullTime": {}, "regularTime": {}}, "matchday": 15}]}


class FixtureCacheTests(unittest.TestCase):
    def setUp(self):
        footballdata._fixtures_cache.clear()
        footballdata._recent_failures.clear()

    def test_second_call_within_ttl_uses_cache(self):
        with mock.patch.object(footballdata, "_fetch", return_value=PAYLOAD) as fetch:
            first = footballdata.get_fixtures_by_date_fd("PL", "2026-12-01", "2026-12-07", 2026)
            second = footballdata.get_fixtures_by_date_fd("PL", "2026-12-01", "2026-12-07", 2026)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(first, second)
        second[0]["home"] = "changed"           # callers cannot mutate the cache
        self.assertNotEqual(footballdata.get_fixtures_by_date_fd(
            "PL", "2026-12-01", "2026-12-07", 2026)[0]["home"], "changed")

    def test_expired_entry_refetches_and_error_serves_stale(self):
        with mock.patch.object(footballdata, "_fetch", return_value=PAYLOAD):
            good = footballdata.get_fixtures_by_date_fd("PL", "2026-12-01", "2026-12-07", 2026)
        key = ("PL", "2026-12-01", "2026-12-07", 2026)
        footballdata._fixtures_cache[key] = (footballdata._fixtures_cache[key][0], 0.0)
        with mock.patch.object(footballdata, "_fetch", return_value={}) as fetch:
            stale = footballdata.get_fixtures_by_date_fd("PL", "2026-12-01", "2026-12-07", 2026)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(stale, good)

    def test_errors_are_not_cached(self):
        footballdata._recent_failures.clear()
        with mock.patch.object(footballdata, "_fetch", return_value={}) as fetch:
            footballdata.get_fixtures_by_date_fd("BL1", "2026-12-01", "2026-12-07", 2026)
            footballdata._recent_failures.clear()
            footballdata.get_fixtures_by_date_fd("BL1", "2026-12-01", "2026-12-07", 2026)
        self.assertEqual(fetch.call_count, 2)
        self.assertNotIn(("BL1", "2026-12-01", "2026-12-07", 2026), footballdata._fixtures_cache)


if __name__ == "__main__":
    unittest.main()


class StaleWhileRefreshTests(unittest.TestCase):
    def setUp(self):
        footballdata._fixtures_cache.clear()

    def test_recently_expired_entry_is_served_and_refreshed_in_background(self):
        import time
        with mock.patch.object(footballdata, "_fetch", return_value=PAYLOAD):
            good = footballdata.get_fixtures_by_date_fd("PL", "2026-12-01", "2026-12-07", 2026)
        key = ("PL", "2026-12-01", "2026-12-07", 2026)
        footballdata._fixtures_cache[key] = (footballdata._fixtures_cache[key][0],
                                             time.time() - footballdata._FIXTURES_TTL - 5)
        started = []
        with mock.patch("background_refresh.refresh_async",
                        side_effect=lambda k, fn: started.append(k) or True), \
                mock.patch.object(footballdata, "_fetch") as fetch:
            stale = footballdata.get_fixtures_by_date_fd("PL", "2026-12-01", "2026-12-07", 2026)
        self.assertEqual(stale, good)
        self.assertEqual(fetch.call_count, 0)          # visitor did not wait
        self.assertEqual(len(started), 1)


class BackgroundRefreshTests(unittest.TestCase):
    def test_one_refresh_per_key_and_age_cap(self):
        import threading
        import background_refresh as br
        gate = threading.Event()
        calls = []

        def slow():
            calls.append(1)
            gate.wait(2)

        self.assertTrue(br.refresh_async("k", slow))
        self.assertFalse(br.refresh_async("k", slow))   # already running
        gate.set()
        for t in threading.enumerate():
            if t.name == "refresh:k":
                t.join(2)
        self.assertEqual(len(calls), 1)
        self.assertTrue(br.refresh_async("k", lambda: None))
        self.assertFalse(br.too_old(299, 30))
        self.assertTrue(br.too_old(301, 30))


class BbsStaleTests(unittest.TestCase):
    def test_bbs_serves_stale_and_refreshes(self):
        import time
        import bbs
        bbs._cache.clear()
        bbs._cache["k"] = ({"data": [1]}, time.time() - 40)
        started = []
        with mock.patch("background_refresh.refresh_async",
                        side_effect=lambda k, fn: started.append(k) or True), \
                mock.patch.object(bbs, "_fetch") as fetch:
            self.assertEqual(bbs._cached("k", "x", 30), {"data": [1]})
        self.assertEqual((fetch.call_count, started), (0, ["bbs:k"]))
        bbs._cache["k"] = ({"data": [1]}, time.time() - 1000)   # too old: synchronous
        with mock.patch.object(bbs, "_fetch", return_value={"data": [2]}):
            self.assertEqual(bbs._cached("k", "x", 30), {"data": [2]})


class NoCachingOfErrorsTests(unittest.TestCase):
    def test_errors_are_not_cached_and_cool_down(self):
        footballdata._competition_standings_cache.clear()
        footballdata._team_matches_cache.clear()
        footballdata._recent_failures.clear()
        with mock.patch.object(footballdata, "_fetch", return_value={}) as fetch:
            self.assertEqual(footballdata.get_competition_standings_fd("PL", 2026), [])
            footballdata.get_competition_standings_fd("PL", 2026)     # cooling down
            self.assertEqual(footballdata.get_team_matches_fd(57, "PL", 2026), [])
            footballdata.get_team_matches_fd(57, "PL", 2026)          # cooling down
        self.assertEqual(fetch.call_count, 2)
        self.assertNotIn(("PL", 2026), footballdata._competition_standings_cache)
        footballdata._recent_failures.clear()                        # cooldown over
        with mock.patch.object(footballdata, "_fetch", return_value={}) as fetch:
            footballdata.get_competition_standings_fd("PL", 2026)
        self.assertEqual(fetch.call_count, 1)

    def test_error_keeps_last_good_standings(self):
        footballdata._competition_standings_cache.clear()
        good = [{"team_name": "Arsenal"}]
        footballdata._competition_standings_cache[("PL", 2026)] = (good, 0.0)   # very old
        with mock.patch.object(footballdata, "_fetch", return_value={}):
            self.assertEqual(footballdata.get_competition_standings_fd("PL", 2026), good)
