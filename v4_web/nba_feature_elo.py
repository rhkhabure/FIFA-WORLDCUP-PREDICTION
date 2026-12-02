"""Elo inputs for the NBA live network, kept on the network's training rule.

The live network v4 (plan P6.5) was trained with pre-game Elo from a replay of
every regular-season, play-in and playoff game since 1996-97 under one rule:
K 20, no home advantage in the update, two thirds of each rating carried into
a new season (regressed toward 1500), no margin-of-victory term. Serving must
use the same numbers, so this module keeps a separate "feature Elo":

  * base: nba/model/feature_elo_base_v4.json, the replay's end state after
    2025-26 (built by scripts/build_nba_feature_elo_base.py from Kaggle v57);
  * current season: the base carried into the new season, then updated with
    every final result so far, in game order.

Results come from the nba_game_results table, filled from the NBA scoreboard
for every date since the season started (sync_results), plus any results the
app logged itself. The pregame Elo shown to users (elo_ratings_v3 with online
updates) is separate and unchanged (owner decision on P6.1).
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

RULE = {"k": 20.0, "hca": 0.0, "carry": 0.67}
ELO_START = 1500.0
BASE_PATH = Path(__file__).parent / "nba" / "model" / "feature_elo_base_v4.json"
GAME_PREFIXES = ("002", "004", "005")      # regular season, playoffs, play-in
SYNC_INTERVAL_SECONDS = 60 * 60
_lock = threading.RLock()
_last_sync = 0.0


def season_of(game_id: str) -> str:
    yy = int(str(game_id)[3:5])
    start = 1900 + yy if yy >= 46 else 2000 + yy
    return f"{start}-{str(start + 1)[2:]}"


def is_playoff_game(game_id: str | None) -> int:
    """Training's is_playoffs: playoff game ids start 004 (play-in is 005)."""
    return int(str(game_id or "").startswith("004"))


def _carry(ratings: dict[str, float]) -> dict[str, float]:
    return {t: ELO_START + RULE["carry"] * (r - ELO_START) for t, r in ratings.items()}


def replay(base_ratings: dict, base_season: str, games: list[dict],
           target_season: str | None = None) -> dict[str, float]:
    """Ratings after ``games`` (ordered), starting from the end of base_season.

    Mirrors scripts/rebuild_nba_training_features.replay_elo: a season change
    regresses every rating toward 1500 before that season's first game. If
    ``target_season`` is later than the last season seen, the carry is applied
    for it too, so ratings are always pre-game ratings for target_season.
    """
    ratings = {str(t): float(r) for t, r in base_ratings.items()}
    season = base_season
    for g in games:
        g_season = season_of(g["game_id"])
        if g_season != season:
            ratings = _carry(ratings)
            season = g_season
        home, away = str(g["home_team_id"]), str(g["away_team_id"])
        h = ratings.get(home, ELO_START)
        a = ratings.get(away, ELO_START)
        expected = 1.0 / (1.0 + 10 ** ((a - (h + RULE["hca"])) / 400.0))
        won = 1.0 if g["home_score"] > g["away_score"] else 0.0
        delta = RULE["k"] * (won - expected)
        ratings[home] = h + delta
        ratings[away] = a - delta
    if target_season and target_season > season:
        ratings = _carry(ratings)
    return ratings


def load_base(path: Path = BASE_PATH) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("rule") != {**RULE, "mov": False}:
        raise ValueError(f"Feature Elo base rule {data.get('rule')} != {RULE}")
    return data


# ── Results store ───────────────────────────────────────────────────────────

def ensure_table(db) -> None:
    db.execute("""
        CREATE TABLE IF NOT EXISTS nba_game_results (
            game_id       TEXT PRIMARY KEY,
            game_time_utc TEXT,
            home_team_id  TEXT NOT NULL,
            away_team_id  TEXT NOT NULL,
            home_score    INTEGER NOT NULL,
            away_score    INTEGER NOT NULL,
            source        TEXT NOT NULL,
            fetched_at    TEXT NOT NULL
        )
    """)


def store_results(db, games: list[dict], source: str, now: datetime | None = None) -> int:
    """Insert final results (game ids 002/004/005 only). Returns rows written."""
    ensure_table(db)
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    written = 0
    for g in games:
        gid = str(g.get("game_id") or "")
        if (g.get("status") != "final" or not gid.startswith(GAME_PREFIXES)
                or g.get("home_score") is None or g.get("away_score") is None):
            continue
        db.execute("""
            INSERT INTO nba_game_results
                (game_id, game_time_utc, home_team_id, away_team_id,
                 home_score, away_score, source, fetched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(game_id) DO UPDATE SET
                home_score=excluded.home_score, away_score=excluded.away_score,
                game_time_utc=COALESCE(excluded.game_time_utc, nba_game_results.game_time_utc),
                fetched_at=excluded.fetched_at
        """, (gid, g.get("game_time_utc"), str(g["home_team_id"]), str(g["away_team_id"]),
              int(g["home_score"]), int(g["away_score"]), source, stamp))
        written += 1
    db.commit()
    return written


def season_results(db, season: str) -> list[dict]:
    """Final results for a season: synced scoreboard rows plus app-logged ones,
    one per game id, in game order."""
    ensure_table(db)
    yy = season[2:4]
    patterns = [f"{p}{yy}%" for p in GAME_PREFIXES]
    found: dict[str, dict] = {}
    rows = db.execute(f"""
        SELECT game_id, game_time_utc, home_team_id, away_team_id, home_score, away_score
        FROM nba_game_results WHERE {' OR '.join(['game_id LIKE ?'] * 3)}
    """, patterns).fetchall()
    for r in rows:
        found[str(r[0])] = {"game_id": str(r[0]), "game_time_utc": r[1], "home_team_id": r[2],
                            "away_team_id": r[3], "home_score": r[4], "away_score": r[5]}
    try:
        logged = db.execute(f"""
            SELECT game_id, COALESCE(game_time_utc, created_at), home_team_id, away_team_id,
                   home_score, away_score
            FROM predictions
            WHERE league='nba' AND home_score IS NOT NULL AND away_score IS NOT NULL
              AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL
              AND ({' OR '.join(['game_id LIKE ?'] * 3)})
        """, patterns).fetchall()
    except Exception:
        logged = []
    for r in logged:
        found.setdefault(str(r[0]), {"game_id": str(r[0]), "game_time_utc": r[1],
                                     "home_team_id": r[2], "away_team_id": r[3],
                                     "home_score": r[4], "away_score": r[5]})
    return sorted(found.values(), key=lambda g: (str(g["game_time_utc"] or ""), g["game_id"]))


def season_start(season: str) -> date:
    """First date to scan: 1 October of the season's start year."""
    return date(int(season[:4]), 10, 1)


def sync_results(db, season: str, today: date, fetch_scoreboard, source: str = "nba_scoreboard") -> dict:
    """Fetch scoreboards for each date not yet covered (from 2 days before the
    latest stored result, or the season start) up to today. Idempotent."""
    ensure_table(db)
    yy = season[2:4]
    latest = db.execute(
        "SELECT MAX(substr(game_time_utc, 1, 10)) FROM nba_game_results WHERE game_id LIKE ?",
        (f"002{yy}%",)).fetchone()[0]
    start = season_start(season)
    if latest:
        start = max(start, date.fromisoformat(latest) - timedelta(days=2))
    written, dates, failures = 0, 0, 0
    day = start
    while day <= today:
        try:
            games = fetch_scoreboard(day.strftime("%m/%d/%Y"))
            written += store_results(db, games, source)
        except Exception as exc:
            failures += 1
            log.warning("NBA results sync failed for %s: %s", day, exc)
        dates += 1
        day += timedelta(days=1)
    return {"dates": dates, "rows_written": written, "failures": failures}


def current_ratings(db, season: str, base: dict | None = None) -> tuple[dict, dict]:
    base = base or load_base()
    games = season_results(db, season) if season > base["season"] else []
    ratings = replay(base["ratings"], base["season"], games, target_season=season)
    meta = {"rule": RULE, "base_season": base["season"], "season": season,
            "games_applied": len(games),
            "last_game": games[-1]["game_time_utc"] if games else None}
    return ratings, meta


def refresh(db, model, season: str, today: date, fetch_scoreboard=None, force: bool = False) -> dict | None:
    """Sync results (at most hourly) and load the current feature Elo into the model.

    Without ``fetch_scoreboard`` it only recomputes from stored results (used at
    startup) and does not count as a sync."""
    global _last_sync
    with _lock:
        summary = {}
        if fetch_scoreboard is not None:
            if not force and time.time() - _last_sync < SYNC_INTERVAL_SECONDS:
                return None
            _last_sync = time.time()
            summary = sync_results(db, season, today, fetch_scoreboard)
        ratings, meta = current_ratings(db, season)
        model.set_feature_elo(ratings, {**meta, "sync": summary})
        return meta
