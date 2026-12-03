"""Promotion monitoring: rollback criteria evaluated on served vectors."""

import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import numpy as np

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

import monitor_promotions as mp

SPEC = {"ece_limit": 0.04}
GOOD = {"brier": 0.40, "ece": 0.01, "max_band_overconfidence_n30": 0.0}
NAIVE = {"brier": 0.45}


class VerdictTests(unittest.TestCase):
    def test_insufficient_below_30_games(self):
        self.assertEqual(mp._verdict(SPEC, 29, GOOD, NAIVE, {"status": "pass"}, [])["verdict"],
                         "insufficient_data")

    def test_ok_and_each_failure(self):
        self.assertEqual(mp._verdict(SPEC, 30, GOOD, NAIVE, {"status": "warn"}, [])["verdict"], "ok")
        cases = {
            "brier_worse_than_naive_baseline": ({**GOOD, "brier": 0.5}, {"status": "pass"}, []),
            "ece_above_0.04": ({**GOOD, "ece": 0.05}, {"status": "pass"}, []),
            "band_overconfident_over_5_points": ({**GOOD, "max_band_overconfidence_n30": 0.06},
                                                 {"status": "pass"}, []),
            "drift_fail": (GOOD, {"status": "fail"}, []),
            "feature_elo_not_updating": (GOOD, {"status": "pass"}, ["feature_elo_not_updating"]),
        }
        for reason, (served, drift, extra) in cases.items():
            v = mp._verdict(SPEC, 40, served, NAIVE, drift, extra)
            self.assertEqual((v["verdict"], v["failed"]), ("rollback_criteria_met", [reason]))


class FootballEndToEndTests(unittest.TestCase):
    def test_served_vectors_joined_to_results(self):
        from model_contract import FOOTBALL_FEATURE_COLS
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = Path(tmp) / "f.db"
            with sqlite3.connect(db) as c:
                c.execute("CREATE TABLE predictions (league TEXT, home_team TEXT, away_team TEXT, "
                          "kickoff_utc TEXT, actual_result TEXT)")
                c.execute("""CREATE TABLE feature_provenance (prediction_id TEXT, snapshot_kind TEXT,
                    model_version TEXT, feature_values_json TEXT, fallback_flags_json TEXT,
                    feature_schema_hash TEXT, captured_at TEXT, status TEXT)""")
                rng = np.random.default_rng(1)
                for i in range(31):
                    result = "HDA"[i % 3]
                    c.execute("INSERT INTO predictions VALUES ('pl', ?, ?, '2026-12-05T15:00:00Z', ?)",
                              (f"Club {i} FC", f"Team {i}", result))
                    gd = {"H": 1, "D": 0, "A": -1}[result]
                    for minute in (30, 60, 85):
                        values = dict(zip(FOOTBALL_FEATURE_COLS, [
                            gd, minute / 90, int(minute > 45), rng.random(), rng.random(), 0.0,
                            {1: 2, 0: 1, -1: 0}[gd], 0.0]))
                        c.execute("INSERT INTO feature_provenance VALUES (?, 'football_live_neural', "
                                  "'football-neural-live-v5', ?, '{}', 'h', '2026-12-05T16:00:00Z', 'complete')",
                                  (f"football-live:pl:Club {i}:Team {i}:2026-12-05", json.dumps(values)))
            base = Path(tmp) / "baselines"
            base.mkdir()
            table = np.full((7, 7, 3), 1 / 3).tolist()
            (base / mp.FOOTBALL["naive"]).write_text(json.dumps({"table": table}))
            with mock.patch.object(mp, "BASELINES", base), \
                    mock.patch.object(mp, "_drift", return_value={"status": "pass"}):
                report = mp.check_football(db)
        self.assertEqual((report["settled_games"], report["settled_vectors"]), (31, 93))
        self.assertAlmostEqual(report["naive_score_state"]["brier"], 2 / 3, places=6)
        self.assertLess(report["served"]["brier"], report["naive_score_state"]["brier"])
        self.assertIn(report["verdict"], ("ok", "rollback_criteria_met"))


class NbaTests(unittest.TestCase):
    def test_official_result_preferred_and_stale_elo_flagged(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db = Path(tmp) / "n.db"
            with sqlite3.connect(db) as c:
                c.execute("CREATE TABLE predictions (game_id TEXT, league TEXT, home_score INT, away_score INT)")
                c.execute("CREATE TABLE nba_game_results (game_id TEXT, game_time_utc TEXT, "
                          "home_score INT, away_score INT)")
                c.execute("""CREATE TABLE feature_provenance (prediction_id TEXT, snapshot_kind TEXT,
                    model_version TEXT, feature_values_json TEXT, fallback_flags_json TEXT,
                    feature_schema_hash TEXT, captured_at TEXT, status TEXT)""")
                c.execute("INSERT INTO predictions VALUES ('g1', 'nba', 100, 101)")      # provisional
                c.execute("INSERT INTO nba_game_results VALUES ('g1', '2026-11-20T03:00:00Z', 103, 101)")
                c.execute("INSERT INTO predictions VALUES ('g2', 'nba', 90, 99)")
            import pandas as pd
            outcomes = mp.nba_outcomes(db, pd.DataFrame({"prediction_id": ["g1", "g2"]}))
            self.assertEqual(outcomes.to_dict(), {"g1": 1, "g2": 0})
            report = mp.check_nba(db, datetime(2026, 12, 2, tzinfo=timezone.utc))
        self.assertEqual(report["verdict"], "insufficient_data")
        self.assertGreater(report["feature_elo_results"]["age_days"], 3)




class LineupV2MonitorTests(unittest.TestCase):
    def make_db(self, rows):
        folder = Path(tempfile.mkdtemp())
        db = folder / "f.sqlite"
        with sqlite3.connect(db) as c:
            c.execute("CREATE TABLE predictions (match_id TEXT, pre_dc_home REAL, pre_dc_draw REAL, "
                      "pre_dc_away REAL, adj_home REAL, adj_draw REAL, adj_away REAL, actual_result TEXT)")
            c.execute("CREATE TABLE feature_provenance (prediction_id TEXT, snapshot_kind TEXT, model_version TEXT)")
            for i, (pre, adj, result, version) in enumerate(rows):
                c.execute("INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?)", (f"m{i}", *pre, *adj, result))
                c.execute("INSERT INTO feature_provenance VALUES (?,?,?)", (f"m{i}", "football_post_lineup", version))
        return db

    def test_insufficient_and_other_versions_ignored(self):
        rows = [((50, 30, 20), (50, 30, 20), "H", "lineup-adjusted-v2")] * 1 + \
               [((50, 30, 20), (50, 30, 20), "H", "lineup-adjusted-v1-k1")] * 40
        report = mp.check_lineup_v2(self.make_db(rows))
        self.assertEqual((report["settled_games"], report["verdict"]), (1, "insufficient_data"))

    def test_clearly_worse_v2_meets_rollback(self):
        rows = [((60, 25, 15), (20, 25, 55), "H", "lineup-adjusted-v2")] * 40
        report = mp.check_lineup_v2(self.make_db(rows))
        self.assertEqual(report["settled_games"], 40)
        self.assertEqual(report["verdict"], "rollback_criteria_met")

    def test_same_as_pre_match_is_ok(self):
        rows = [((60, 25, 15), (60, 25, 15), r, "lineup-adjusted-v2") for r in "HDA" * 12]
        report = mp.check_lineup_v2(self.make_db(rows))
        self.assertEqual(report["verdict"], "ok")
        self.assertIn("Lineup adjustment v2 — **ok**",
                      mp.markdown({"generated_at": "2026-12-03T00:00", "football": {"verdict": "ok", "window_end": "x",
                                   "vectors_served": 0}, "nba": {"verdict": "ok", "window_end": "x",
                                   "vectors_served": 0}, "lineup_v2": report}))


if __name__ == "__main__":
    unittest.main()
