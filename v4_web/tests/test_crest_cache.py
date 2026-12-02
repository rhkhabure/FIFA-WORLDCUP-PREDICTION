"""Crest proxy: disk cache, known teams only, stale refreshed in background."""

import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main

SVG = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"


class CrestCacheTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self._patch = mock.patch.object(main, "CREST_CACHE_DIR", Path(self._dir.name))
        self._patch.start()

    def tearDown(self):
        self._patch.stop()
        self._dir.cleanup()

    def test_fetched_once_then_served_from_disk(self):
        opened = []

        def fake_urlopen(req, timeout):
            opened.append(req.full_url)
            return io.BytesIO(SVG)

        with mock.patch.object(main, "_resolve_competition_crest", return_value="https://x/crest.svg"), \
                mock.patch.object(main._urllib_req, "urlopen", side_effect=fake_urlopen):
            first = main.crest_proxy("Arsenal")
            second = main.crest_proxy("Arsenal")
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        self.assertEqual(first.media_type, "image/svg+xml")
        self.assertEqual(len(opened), 1)
        self.assertIn("max-age=604800", second.headers["cache-control"])

    def test_unknown_team_is_404_without_fetching(self):
        with mock.patch.object(main, "_resolve_competition_crest", return_value=""), \
                mock.patch.object(main._urllib_req, "urlopen") as urlopen:
            self.assertEqual(main.crest_proxy("Not A Club").status_code, 404)
        urlopen.assert_not_called()

    def test_stale_crest_served_and_refreshed_in_background(self):
        path = main._crest_file("Chelsea")
        path.write_bytes(SVG)
        old = time.time() - main.CREST_CACHE_SECONDS - 10
        os.utime(path, (old, old))
        with mock.patch("background_refresh.refresh_async") as refresh:
            response = main.crest_proxy("Chelsea")
        self.assertEqual(response.status_code, 200)
        refresh.assert_called_once()


if __name__ == "__main__":
    unittest.main()


class CrestResolutionTests(unittest.TestCase):
    def setUp(self):
        main._COMPETITION_CREST_CACHE.clear()

    def test_failed_team_lists_do_not_cache_a_miss(self):
        with mock.patch.object(main, "get_crest_url", return_value=""), \
                mock.patch.object(main, "get_competition_teams_fd", return_value=[]):
            self.assertEqual(main._resolve_competition_crest("Arsenal"), "")
        self.assertNotIn(main._crest_lookup_key("Arsenal"), main._COMPETITION_CREST_CACHE)
        teams = [{"name": "Arsenal", "crest": "https://x/a.svg"}]
        with mock.patch.object(main, "get_crest_url", return_value=""), \
                mock.patch.object(main, "get_competition_teams_fd", return_value=teams):
            self.assertEqual(main._resolve_competition_crest("Arsenal"), "https://x/a.svg")

    def test_complete_lookup_caches_a_true_miss(self):
        teams = [{"name": "Arsenal", "crest": "https://x/a.svg"}]
        with mock.patch.object(main, "get_crest_url", return_value=""), \
                mock.patch.object(main, "get_competition_teams_fd", return_value=teams):
            main._resolve_competition_crest("Nobody FC")
        self.assertEqual(main._COMPETITION_CREST_CACHE[main._crest_lookup_key("Nobody FC")], "")


class TeamListCacheTests(unittest.TestCase):
    def test_error_response_is_not_cached(self):
        import footballdata
        footballdata._competition_teams_cache.clear()
        footballdata._recent_failures.clear()
        with mock.patch.object(footballdata, "_fetch", return_value={}) as fetch:
            self.assertEqual(footballdata.get_competition_teams_fd("PL", 2026), [])
            footballdata.get_competition_teams_fd("PL", 2026)      # cooling down
        self.assertEqual(fetch.call_count, 1)
        self.assertNotIn(("PL", 2026), footballdata._competition_teams_cache)


class KnownCrestTests(unittest.TestCase):
    def test_crests_seen_in_standings_resolve_without_team_lists(self):
        import footballdata
        main._COMPETITION_CREST_CACHE.clear()
        footballdata.known_crests.clear()
        footballdata.remember_crest("FC Barcelona", "https://x/fcb.svg")
        with mock.patch.object(main, "get_crest_url", return_value=""), \
                mock.patch.object(main, "get_competition_teams_fd") as teams:
            self.assertEqual(main._resolve_competition_crest("FC Barcelona"), "https://x/fcb.svg")
        teams.assert_not_called()
