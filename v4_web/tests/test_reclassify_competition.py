"""Competition reclassification: manifest first, verified apply with audit."""

import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT.parent))
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from reclassify_fixture_competition import apply, propose

TEAMS = ["Real Betis", "Real Madrid", "Barcelona", "Sevilla"]


class ReclassifyTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = Path(self._dir.name) / "p.db"
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("CREATE TABLE predictions (match_id TEXT, league TEXT, season INT, home_team TEXT, "
                      "away_team TEXT, kickoff_utc TEXT, actual_result TEXT)")
            c.executemany("INSERT INTO predictions VALUES (?, 'laliga', 2026, ?, ?, ?, ?)", [
                ("ll_cup", "CD Artistico Navalcarnero", "Real Betis", "2026-11-12T18:00:00.000Z", "A"),
                ("ll_lg", "Real Madrid", "Sevilla", "2026-11-14T20:00:00.000Z", "H")])
            c.commit()

    def tearDown(self):
        self._dir.cleanup()

    def _league(self, mid):
        with closing(sqlite3.connect(self.db)) as c:
            return c.execute("SELECT league FROM predictions WHERE match_id=?", (mid,)).fetchone()[0]

    def test_propose_is_read_only_and_finds_cup_tie(self):
        manifest = propose(self.db, "laliga", "copadelrey", 2026, TEAMS)
        self.assertEqual([p["match_id"] for p in manifest["proposals"]], ["ll_cup"])
        self.assertIn("Navalcarnero", manifest["proposals"][0]["reason"])
        self.assertEqual(self._league("ll_cup"), "laliga")

    def test_apply_changes_only_league_and_audits(self):
        manifest = propose(self.db, "laliga", "copadelrey", 2026, TEAMS)
        self.assertEqual(apply(self.db, manifest)["applied"], 1)
        self.assertEqual((self._league("ll_cup"), self._league("ll_lg")), ("copadelrey", "laliga"))
        with closing(sqlite3.connect(self.db)) as c:
            audit = c.execute("SELECT record_id, before_json, after_json FROM data_correction_audit").fetchall()
        self.assertEqual(audit, [("ll_cup", json.dumps({"league": "laliga"}),
                                  json.dumps({"league": "copadelrey"}))])

    def test_apply_refuses_changed_rows(self):
        manifest = propose(self.db, "laliga", "copadelrey", 2026, TEAMS)
        with closing(sqlite3.connect(self.db)) as c:
            c.execute("UPDATE predictions SET actual_result='D' WHERE match_id='ll_cup'")
            c.commit()
        with self.assertRaises(ValueError):
            apply(self.db, manifest)
        self.assertEqual(self._league("ll_cup"), "laliga")


if __name__ == "__main__":
    unittest.main()
