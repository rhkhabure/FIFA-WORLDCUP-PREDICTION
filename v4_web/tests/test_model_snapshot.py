import sqlite3
import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.snapshot_model_state import record_file, sha256_file, sqlite_inventory


class ModelSnapshotTests(unittest.TestCase):
    def test_sha256_and_file_record_are_stable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "artifact.bin"
            path.write_bytes(b"model-state")

            self.assertEqual(
                sha256_file(path),
                "46a4473ac808ff15bc24bd77c598f57ce05c5e612f52508e551b00462354b3b1",
            )
            record = record_file(path, Path(directory))
            self.assertTrue(record["exists"])
            self.assertEqual(record["size_bytes"], 11)
            self.assertEqual(record["path"], "artifact.bin")

    def test_sqlite_inventory_reports_integrity_and_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "predictions.db"
            connection = sqlite3.connect(path)
            connection.execute("CREATE TABLE predictions (id INTEGER)")
            connection.executemany("INSERT INTO predictions VALUES (?)", [(1,), (2,)])
            connection.commit()
            connection.close()

            inventory = sqlite_inventory(path)

            self.assertTrue(inventory["integrity_ok"])
            self.assertEqual(inventory["tables"]["predictions"], 2)


if __name__ == "__main__":
    unittest.main()
