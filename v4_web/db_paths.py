"""Locations of the live prediction databases (plan WS0.3).

Both paths can be overridden with environment variables (or the repo-root
``.env``), so evidence databases can live outside the repository:

    FOOTBALL_PREDICTIONS_DB_PATH   default: v4_web/data/predictions.db
    NBA_PREDICTIONS_DB_PATH        default: v4_web/predictions.db

Paths are resolved on every call, so tests and scripts can change the
environment at runtime.
"""

from __future__ import annotations

from pathlib import Path

from config import get_env

WEB_ROOT = Path(__file__).resolve().parent
DEFAULT_FOOTBALL_DB = WEB_ROOT / "data" / "predictions.db"
DEFAULT_NBA_DB = WEB_ROOT / "predictions.db"


def _resolve(name: str, default: Path) -> Path:
    value = get_env(name)
    return Path(value).expanduser() if value else default


def football_db_path() -> Path:
    return _resolve("FOOTBALL_PREDICTIONS_DB_PATH", DEFAULT_FOOTBALL_DB)


def nba_db_path() -> Path:
    return _resolve("NBA_PREDICTIONS_DB_PATH", DEFAULT_NBA_DB)
