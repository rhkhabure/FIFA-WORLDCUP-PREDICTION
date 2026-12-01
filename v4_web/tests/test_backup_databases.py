"""Scheduled database backups (plan WS0.7)."""

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from backup_databases import LOG_NAME, run_backups

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=timezone.utc)


def _make_db(path: Path) -> Path:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE t (x INTEGER)")
    connection.execute("INSERT INTO t VALUES (1)")
    connection.commit()
    connection.close()
    return path


class BackupTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._dir.name)
        self.out = self.root / "backups"
        self.dbs = {
            "football": _make_db(self.root / "f.db"),
            "nba": _make_db(self.root / "n.db"),
        }

    def tearDown(self):
        self._dir.cleanup()

    def test_creates_dated_backups_and_logs(self):
        self.assertEqual(run_backups(self.out, self.dbs, keep_days=30, now=NOW), 0)
        self.assertTrue((self.out / "football-predictions-20261202T090000Z.db").is_file())
        self.assertTrue((self.out / "nba-predictions-20261202T090000Z.db").is_file())
        log = (self.out / LOG_NAME).read_text(encoding="utf-8")
        self.assertEqual(log.count("\tok\t"), 2)

    def test_prunes_only_old_backups_from_this_script(self):
        self.out.mkdir()
        old = self.out / "football-predictions-20261001T090000Z.db"
        recent = self.out / "nba-predictions-20261125T090000Z.db"
        unrelated = self.out / "football-predictions-manual-copy.db"
        for path in (old, recent, unrelated):
            path.write_bytes(b"x")
        run_backups(self.out, self.dbs, keep_days=30, now=NOW)
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(unrelated.exists())

    def test_failure_is_logged_other_db_still_backed_up_and_nothing_pruned(self):
        self.out.mkdir()
        old = self.out / "football-predictions-20261001T090000Z.db"
        old.write_bytes(b"x")
        dbs = {"football": self.root / "missing.db", "nba": self.dbs["nba"]}
        self.assertEqual(run_backups(self.out, dbs, keep_days=30, now=NOW), 1)
        self.assertTrue((self.out / "nba-predictions-20261202T090000Z.db").is_file())
        self.assertTrue(old.exists())
        self.assertIn("FAILED", (self.out / LOG_NAME).read_text(encoding="utf-8"))

    def test_keep_days_zero_keeps_everything(self):
        self.out.mkdir()
        old = self.out / "nba-predictions-20200101T000000Z.db"
        old.write_bytes(b"x")
        run_backups(self.out, self.dbs, keep_days=0, now=NOW + timedelta(days=1))
        self.assertTrue(old.exists())


if __name__ == "__main__":
    unittest.main()
