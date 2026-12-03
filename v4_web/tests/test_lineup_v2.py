"""Key-player plan K3: lineup-adjusted-v2 and the local summary archive."""

import gzip
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))

import espn_summary_archive as archive
import lineup_v2 as v2

MODEL = {"coef": {"attack": -0.2, "keeper": 0.05, "defence": 0.1}}
POSITIONS = ["G", "CD-L", "CD-R", "LB", "RB", "CM", "CM", "AM", "LW", "RW", "F"]


def player(i, team="1", starter=True, goals=0):
    return {"id": f"{team}-{i}", "name": f"Player{team} Number{i}", "position": POSITIONS[i] if starter else "SUB",
            "starter": starter, "subbed_in": False, "subbed_out": False,
            "stats": {"G": goals, "A": 0, "SHOT": goals * 2}}


def match(event_id, date, home="1", away="2", home_goals=1, away_goals=0, scorer=10):
    def side(team, goals):
        return {"team_id": team, "players": [player(i, team, goals=goals if i == scorer else 0)
                                             for i in range(11)] + [player(11, team, starter=False)]}
    return {"event_id": event_id, "slug": "eng.1", "date": date,
            "teams": {"home": {"id": home, "name": f"Team {home}", "score": str(home_goals)},
                      "away": {"id": away, "name": f"Team {away}", "score": str(away_goals)}},
            "rosters": {"home": side(home, home_goals), "away": side(away, away_goals)},
            "shots": [], "events": [], "team_stats": {}}


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_index_finds_a_clubs_matches_before_kickoff(self):
        for n in range(3):
            archive.save(match(str(n), f"2026-11-0{n + 1}T15:00Z"), self.root)
        archive.save(match("x", "2026-11-02T15:00Z", home="7", away="8"), self.root)
        self.assertEqual(archive.team_events("eng.1", "1", "2026-11-03T15:00:00Z", self.root), ["0", "1"])
        self.assertEqual(archive.team_events("eng.1", "8", None, self.root), ["x"])

    def test_index_picks_up_files_written_by_the_collector(self):
        folder = self.root / "eng.1"
        folder.mkdir(parents=True)
        with gzip.open(folder / "55.json.gz", "wt", encoding="utf-8") as handle:
            json.dump(match("55", "2026-10-01T15:00Z"), handle)
        self.assertEqual(archive.team_events("eng.1", "2", None, self.root), ["55"])

    def test_parse_results_keeps_completed_league_matches(self):
        payload = {"events": [
            {"id": 1, "date": "d1", "league": {"slug": "eng.1"},
             "competitions": [{"status": {"type": {"completed": True}}}]},
            {"id": 2, "date": "d2", "league": {"slug": "eng.1"},
             "competitions": [{"status": {"type": {"completed": False}}}]},
            {"id": 3, "date": "d3", "league": {"slug": "eng.league_cup"},
             "competitions": [{"status": {"type": {"completed": True}}}]}]}
        self.assertEqual(archive.parse_results(payload, "eng.1"), [{"id": "1", "date": "d1"}])

    def test_refresh_team_archives_missing_matches(self):
        summary = {"header": {"competitions": [{"date": "2026-11-20T15:00Z", "status": {"type": {"name": "FT"}},
                                                "competitors": [
                                                    {"homeAway": "home", "score": "2", "team": {"id": "1"}},
                                                    {"homeAway": "away", "score": "1", "team": {"id": "2"}}]}]},
                   "rosters": [], "commentary": [], "keyEvents": []}
        results = {"events": [{"id": "900", "date": "2026-11-20T15:00Z", "league": {"slug": "eng.1"},
                               "competitions": [{"status": {"type": {"completed": True}}}]}]}
        calls = []

        def fetch(url):
            calls.append(url)
            return results if url.endswith("/schedule") else summary

        from unittest import mock
        with mock.patch("espn_players._cache_get", return_value=None), \
                mock.patch("espn_players._cache_set"):
            added = archive.refresh_team("eng.1", "1", fetch, self.root)
            again = archive.refresh_team("eng.1", "1", fetch, self.root)
        self.assertEqual((added, again), (1, 0))
        self.assertEqual(archive.team_events("eng.1", "1", None, self.root), ["900"])
        self.assertEqual(sum("summary" in c for c in calls), 1)


class LineupV2Tests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        for n in range(10):
            archive.save(match(f"m{n}", f"2026-10-{n + 10}T15:00Z"), self.root)
        self.xi_home = [player(i, "1") for i in range(11)]
        self.xi_away = [player(i, "2") for i in range(11)]

    def run_v2(self, home_xi, away_xi, by_ids=True, kickoff="2026-11-01T15:00:00+00:00"):
        return v2.compute_lineup_adjusted_odds_v2(
            "Team 1", "Team 2", [p["name"] for p in home_xi], [p["name"] for p in away_xi], 1.5, 1.0, "pl",
            home_ids=[p["id"] for p in home_xi] if by_ids else None,
            away_ids=[p["id"] for p in away_xi] if by_ids else None,
            home_team_id="1", away_team_id="2", kickoff_utc=kickoff, refresh=False, root=self.root,
            model=MODEL)

    def test_full_xi_changes_nothing(self):
        _, lam, mu, details = self.run_v2(self.xi_home, self.xi_away)
        self.assertEqual((lam, mu), (1.5, 1.0))
        self.assertEqual(details["home"]["missing"], [])
        self.assertEqual(details["home"]["history_matches"], 10)

    def test_missing_scorer_lowers_own_goals(self):
        _, lam, mu, details = self.run_v2(self.xi_home[:10] + [player(11, "1", starter=False)], self.xi_away)
        self.assertEqual(details["home"]["missing"], ["Player1 Number10"])
        self.assertAlmostEqual(details["home"]["attack"], 1.0)  # the only scorer
        self.assertLess(lam, 1.5)
        self.assertEqual(mu, 1.0)

    def test_missing_keeper_and_defenders_raise_opponent_goals(self):
        bench = [player(11, "1", starter=False)] * 3
        _, lam, mu, details = self.run_v2(self.xi_home[3:] + bench, self.xi_away)
        self.assertEqual(details["home"]["keeper"], 1.0)
        self.assertAlmostEqual(details["home"]["defence"], 0.5)  # 2 of 4 regular defenders
        self.assertGreater(mu, 1.0)

    def test_names_used_when_ids_are_unknown(self):
        by_name = self.run_v2(self.xi_home[:10] + [player(11, "1", starter=False)], self.xi_away, by_ids=False)
        by_id = self.run_v2(self.xi_home[:10] + [player(11, "1", starter=False)], self.xi_away)
        self.assertEqual(by_name[:3], by_id[:3])

    def test_short_history_is_not_adjusted(self):
        _, lam, mu, details = self.run_v2(self.xi_home[:5], self.xi_away[:5], kickoff="2026-10-13T00:00:00Z")
        self.assertEqual(details["home"]["status"], "short_history")
        self.assertEqual((lam, mu), (1.5, 1.0))

    def test_only_matches_before_kickoff_count(self):
        _, _, _, details = self.run_v2(self.xi_home, self.xi_away, kickoff="2026-10-15T15:00:00Z")
        self.assertEqual(details["home"]["history_matches"], 5)

    def test_league_not_covered(self):
        probs, lam, mu, details = v2.compute_lineup_adjusted_odds_v2(
            "A", "B", [], [], 1.2, 1.1, "mls", refresh=False, model=MODEL)
        self.assertEqual(details["home"]["status"], "league_not_covered")
        self.assertEqual((lam, mu), (1.2, 1.1))

    def test_missing_model_file_raises(self):
        with self.assertRaises(OSError):
            v2.load_model(self.root / "absent.json")

    def test_committed_model_matches_the_k2_report(self):
        model = v2.load_model()
        self.assertEqual(model["version"], v2.MODEL_VERSION)
        self.assertLess(model["coef"]["attack"], 0)
        self.assertLess(model["test_log_loss"]["C"], model["test_log_loss"]["A"])


if __name__ == "__main__":
    unittest.main()
