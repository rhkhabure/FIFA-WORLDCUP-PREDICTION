"""Configurable prediction database paths (plan WS0.3)."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT))

import db_paths

ENV_NAMES = ("FOOTBALL_PREDICTIONS_DB_PATH", "NBA_PREDICTIONS_DB_PATH")


def _clean_env(**overrides):
    env = {k: v for k, v in os.environ.items() if k not in ENV_NAMES}
    env.update(overrides)
    return env


class DbPathTests(unittest.TestCase):
    def test_defaults_are_the_existing_locations(self):
        with mock.patch.dict(os.environ, _clean_env(), clear=True):
            self.assertEqual(db_paths.football_db_path(), WEB_ROOT / "data" / "predictions.db")
            self.assertEqual(db_paths.nba_db_path(), WEB_ROOT / "predictions.db")

    def test_environment_overrides(self):
        with tempfile.TemporaryDirectory() as directory:
            football = Path(directory) / "f.db"
            nba = Path(directory) / "n.db"
            env = _clean_env(
                FOOTBALL_PREDICTIONS_DB_PATH=str(football),
                NBA_PREDICTIONS_DB_PATH=str(nba),
            )
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(db_paths.football_db_path(), football)
                self.assertEqual(db_paths.nba_db_path(), nba)

    def test_football_module_uses_override(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "nested" / "football.db"
            env = _clean_env(FOOTBALL_PREDICTIONS_DB_PATH=str(target))
            result = subprocess.run(
                [sys.executable, "-c", "import predictions; print(predictions.DB_PATH)"],
                cwd=WEB_ROOT, env=env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(Path(result.stdout.strip().splitlines()[-1]), target)
            self.assertTrue(target.parent.is_dir())


if __name__ == "__main__":
    unittest.main()
