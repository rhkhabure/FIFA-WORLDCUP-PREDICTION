"""Keep-warm renders the provider-heavy pages off the request path (plan P1)."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main


class KeepWarmTests(unittest.TestCase):
    def test_warm_renders_home_and_la_liga_caches(self):
        with mock.patch.object(main, "hub") as hub, \
                mock.patch("bbs.get_today_matches") as today, \
                mock.patch("bbs.get_upcoming_fixtures") as upcoming, \
                mock.patch("nba_api_client.get_today_scoreboard") as nba_today, \
                mock.patch("nba_api_client.get_tomorrow_scoreboard"), \
                mock.patch("routes.nba._nba_hub_context") as nba_hub, \
                mock.patch("routes.nba._nba_teams_context") as nba_teams, \
                mock.patch("routes.nba.settle_missing_results") as sweep:
            main.warm_page_caches()
        sweep.assert_called_once()          # missed NBA results are settled (NBA history plan H0)
        nba_today.assert_called_once()
        nba_hub.assert_called_once()        # the NBA hub is kept warm too (NBA hub plan N4)
        nba_teams.assert_called_once()      # and the Teams page with its simulation (NBA teams plan T3)
        self.assertEqual(hub.call_count, 1)
        self.assertEqual(hub.call_args[0][0].url.path, "/")
        today.assert_called_once_with("laliga")
        upcoming.assert_called_once()

    def test_failures_do_not_raise(self):
        with mock.patch.object(main, "hub", side_effect=RuntimeError("provider down")), \
                mock.patch("bbs.get_today_matches", side_effect=RuntimeError("x")), \
                mock.patch("nba_api_client.get_today_scoreboard", side_effect=RuntimeError("x")), \
                mock.patch("routes.nba._nba_hub_context", side_effect=RuntimeError("nba down")), \
                mock.patch("routes.nba._nba_teams_context", side_effect=RuntimeError("nba down")):
            self.assertGreaterEqual(main.warm_page_caches(), 0)


if __name__ == "__main__":
    unittest.main()
