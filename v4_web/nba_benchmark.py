"""Private benchmark: our NBA forecasts against ESPN's and the market's
(NBA match plan 3.12, owner decision D2, 2026-12-03).

ESPN's win probability is never shown on the site. Before each tip-off we
record, side by side for the TRUE home team (ESPN/NBA.com home side):
  ours     our saved pre-game pick (the official, immutable log row)
  espn     ESPN's "matchup predictor" game projection
  market   the closing moneyline as a probability, bookmaker margin removed
Games already played before this existed are backfilled from ESPN's
summary: the first point of ESPN's in-game line stands in for its
projection (source 'first-play'), flagged so the report can split them.

Table nba_benchmarks lives in the NBA database; the report is
scripts/nba_benchmark_report.py.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

SCHEMA = """CREATE TABLE IF NOT EXISTS nba_benchmarks (
    game_id TEXT PRIMARY KEY, game_time_utc TEXT, home_code TEXT, away_code TEXT,
    our_home_prob REAL, espn_home_prob REAL, espn_source TEXT, market_home_prob REAL,
    home_won INTEGER, saved_at TEXT)"""


def ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute(SCHEMA)


def espn_numbers(summary: dict) -> tuple[float | None, str | None, float | None]:
    """(ESPN's home probability, its source, market home probability)."""
    from nba_match_view import market_probability

    espn, source = summary.get("espn_pregame_home"), "projection"
    if espn is None:
        first = next((p.get("espn_wp") for p in summary.get("plays") or [] if p.get("espn_wp") is not None), None)
        espn, source = (first, "first-play") if first is not None else (None, None)
    market = market_probability(summary.get("odds"))
    return espn, source, (market or {}).get("home")


def upsert(conn: sqlite3.Connection, row: dict, overwrite: bool = True) -> None:
    ensure_table(conn)
    verb = "INSERT OR REPLACE" if overwrite else "INSERT OR IGNORE"
    conn.execute(f"{verb} INTO nba_benchmarks VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (row["game_id"], row.get("game_time_utc"), row.get("home_code"), row.get("away_code"),
                  row.get("our_home_prob"), row.get("espn_home_prob"), row.get("espn_source"),
                  row.get("market_home_prob"), row.get("home_won"),
                  datetime.now(timezone.utc).isoformat(timespec="seconds")))
    conn.commit()


def record_upcoming(conn: sqlite3.Connection | None, games: list[dict], espn_games: dict, summary_fn,
                    now: datetime | None = None, window_hours: float = 6) -> int:
    """Save the benchmark row for every verified pre-game pick that tips off
    within ``window_hours``. Rows are refreshed on each call until tip-off,
    so the last one before the game holds the closing numbers.
    ``summary_fn(event_id)`` must not block (cached or None)."""
    if conn is None:
        return 0
    now = now or datetime.now(timezone.utc)
    saved = 0
    for g in games:
        if g.get("status") != "pre" or not g.get("pregame_verified"):
            continue
        try:
            tip = datetime.fromisoformat(str(g.get("game_time_utc")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if not (now <= tip <= now + timedelta(hours=window_hours)):
            continue
        found = espn_games.get(str(g.get("game_id")))
        summary = summary_fn(found["id"]) if found else None
        if not summary:
            continue
        espn, source, market = espn_numbers(summary)
        if espn is None and market is None:
            continue
        upsert(conn, {"game_id": str(g["game_id"]), "game_time_utc": g.get("game_time_utc"),
                      "home_code": g.get("home_tricode"), "away_code": g.get("away_tricode"),
                      "our_home_prob": g.get("home_win_prob"), "espn_home_prob": espn, "espn_source": source,
                      "market_home_prob": market, "home_won": None})
        saved += 1
    return saved
