"""
nba_predictions.py  —  NBA prediction logging
==============================================
Logs pregame predictions when a game appears on the scoreboard,
and fills in the result when the game goes final.

Called from:
  - nba_api_client.get_today_scoreboard() — after enrichment
  - routes/nba.py nba_live_poll() — when status flips to 'final'

Uses the shared predictions.db (same file as football, league='nba').
All DB writes are fire-and-forget — failures are logged and ignored
so a DB error never crashes a page load.
"""

import logging
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from constants import EAT, nba_team
from feature_provenance import (
    ensure_feature_provenance_table,
    note_capture_failure,
    record_feature_provenance,
)

log = logging.getLogger(__name__)

# Module-level DB ref — injected by nba_setup() in routes/nba.py
_db: sqlite3.Connection | None = None


def set_db(conn: sqlite3.Connection | None) -> None:
    """Called once from nba_setup() after the DB is opened."""
    global _db
    _db = conn
    if conn is None:
        return
    ensure_feature_provenance_table(conn)
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(predictions)")
    }
    if "pregame_logged_at" not in columns:
        conn.execute("ALTER TABLE predictions ADD COLUMN pregame_logged_at TEXT")
    for column in (
        "game_time_original_utc",
        "game_time_source",
        "game_time_source_url",
        "game_time_evidence_at",
        "game_competition_type",
        "game_provenance_status",
        "pregame_provenance_status",
        "pregame_evidence_source",
        "pregame_evidence_at",
    ):
        if column not in columns:
            conn.execute(f"ALTER TABLE predictions ADD COLUMN {column} TEXT")
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_nba_prediction_game
        ON predictions(game_id)
        WHERE league='nba' AND game_id IS NOT NULL
    """)
    conn.execute("DROP TRIGGER IF EXISTS nba_pregame_snapshot_immutable")
    conn.execute("""
        CREATE TRIGGER nba_pregame_snapshot_immutable
        BEFORE UPDATE OF league, game_id, home_team, away_team, home_team_id,
            away_team_id, game_time_utc, model_version, home_win_prob,
            away_win_prob, pregame_logged_at
        ON predictions
        WHEN OLD.league = 'nba' AND (
            NEW.league IS NOT OLD.league OR
            NEW.game_id IS NOT OLD.game_id OR
            NEW.home_team IS NOT OLD.home_team OR
            NEW.away_team IS NOT OLD.away_team OR
            NEW.home_team_id IS NOT OLD.home_team_id OR
            NEW.away_team_id IS NOT OLD.away_team_id OR
            NEW.game_time_utc IS NOT OLD.game_time_utc OR
            NEW.model_version IS NOT OLD.model_version OR
            NEW.home_win_prob IS NOT OLD.home_win_prob OR
            NEW.away_win_prob IS NOT OLD.away_win_prob OR
            NEW.pregame_logged_at IS NOT OLD.pregame_logged_at
        ) AND NOT (
            OLD.pregame_logged_at IS NULL
            AND OLD.home_score IS NULL
            AND OLD.away_score IS NULL
            AND julianday(NEW.game_time_utc) > julianday('now')
            AND NEW.pregame_logged_at IS NOT NULL
            AND julianday(NEW.pregame_logged_at) < julianday(NEW.game_time_utc)
        )
        BEGIN
            SELECT RAISE(ABORT, 'NBA pregame snapshots are immutable');
        END
    """)
    conn.commit()


# ── Core write helpers ────────────────────────────────────────────────────────

def _execute(sql: str, params: tuple) -> bool:
    """Run one SQL statement; return True on success."""
    if _db is None:
        return False
    try:
        _db.execute(sql, params)
        _db.commit()
        return True
    except Exception as exc:
        log.warning("NBA predictions DB error: %s", exc)
        return False


def _parse_utc(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def is_verified_pregame(prediction: dict | None) -> bool:
    """True only when a recorded snapshot timestamp precedes its scheduled tip."""
    if not prediction:
        return False
    logged_at = _parse_utc(prediction.get("pregame_logged_at"))
    tipoff = _parse_utc(prediction.get("game_time_utc"))
    try:
        home_prob = float(prediction.get("home_win_prob"))
        away_prob = float(prediction.get("away_win_prob"))
    except (TypeError, ValueError):
        return False
    return (
        logged_at is not None
        and tipoff is not None
        and logged_at < tipoff
        and math.isfinite(home_prob)
        and math.isfinite(away_prob)
        and 0.0 <= home_prob <= 1.0
        and 0.0 <= away_prob <= 1.0
        and abs(home_prob + away_prob - 1.0) <= 0.00011
    )


def get_prediction(game_id: str) -> dict | None:
    """Return the immutable NBA prediction snapshot for a game."""
    if _db is None:
        return None
    try:
        cursor = _db.execute(
            "SELECT * FROM predictions WHERE game_id=? AND league='nba' "
            "ORDER BY id LIMIT 1",
            (str(game_id),),
        )
        row = cursor.fetchone()
        return dict(zip((column[0] for column in cursor.description), row)) if row else None
    except sqlite3.Error as exc:
        log.warning("NBA prediction lookup failed for %s: %s", game_id, exc)
        return None


def _conference_for_teams(home_team_id, away_team_id) -> str:
    """Assign a game to its home team's conference, falling back to away team."""
    for team_id in (home_team_id, away_team_id):
        try:
            conference = nba_team(int(team_id)).get("conference", "")
        except (TypeError, ValueError):
            continue
        if conference in ("East", "West"):
            return conference
    return ""


def normalize_conferences() -> int:
    """Reclassify legacy NBA rows whose conference is not East or West."""
    if _db is None:
        return 0
    try:
        rows = _db.execute(
            "SELECT id, home_team_id, away_team_id FROM predictions "
            "WHERE league='nba' AND (conference IS NULL OR conference NOT IN ('East', 'West'))"
        ).fetchall()
        updates = [
            (_conference_for_teams(row[1], row[2]), row[0])
            for row in rows
        ]
        updates = [(conference, row_id) for conference, row_id in updates if conference]
        if updates:
            _db.executemany(
                "UPDATE predictions SET conference=? WHERE id=?",
                updates,
            )
            _db.commit()
        if updates:
            log.info("Reclassified %s NBA predictions by team conference", len(updates))
        return len(updates)
    except sqlite3.Error as exc:
        log.warning("NBA conference normalization failed: %s", exc)
        return 0


# ── Public API ────────────────────────────────────────────────────────────────

def log_pregame(
    game: dict,
    home_win_prob: float,
    model_version: str = "nba-elo-static-v0",
    *,
    now: datetime | None = None,
    feature_snapshot: dict | None = None,
    source_metadata: dict | None = None,
) -> bool:
    """
    Insert a prediction only for an unstarted game, preserving its original snapshot.

    game dict keys used:
        game_id, home_tricode, away_tricode,
        home_team_id, away_team_id, game_time_utc, status
    """
    game_id = str(game.get("game_id", ""))
    if not game_id or game.get("status") != "pre":
        return False
    # NBA Cup knockouts are scheduled before both teams are known: no pick
    # until they are (history plan H0; a blank "PHI @" row was saved before).
    if not (game.get("home_tricode") and game.get("away_tricode")
            and game.get("home_team_id") and game.get("away_team_id")):
        return False

    kickoff = game.get("game_time_utc") or ""
    kickoff_dt = _parse_utc(kickoff)
    captured_at = now or datetime.now(timezone.utc)
    if captured_at.tzinfo is None:
        return False
    captured_at = captured_at.astimezone(timezone.utc)
    if kickoff_dt is None or kickoff_dt <= captured_at:
        return False
    try:
        hp = float(home_win_prob)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(hp) or not 0.0 <= hp <= 1.0:
        return False
    hp = round(hp, 4)
    away_win_prob = round(1.0 - hp, 4)
    created_at = kickoff_dt.astimezone(EAT).date().isoformat()
    pregame_logged_at = captured_at.isoformat()

    home_team_id = game.get("home_team_id")
    away_team_id = game.get("away_team_id")
    conference = _conference_for_teams(home_team_id, away_team_id)

    existing = get_prediction(game_id)
    if existing:
        if is_verified_pregame(existing):
            return False
        if existing.get("home_score") is not None or existing.get("away_score") is not None:
            return False
        result = _execute("""
            UPDATE predictions
            SET home_team=?, away_team=?, home_team_id=?, away_team_id=?,
                conference=?, game_time_utc=?, model_version=?, created_at=?,
                home_win_prob=?, away_win_prob=?, pregame_logged_at=?
            WHERE id=? AND league='nba' AND pregame_logged_at IS NULL
        """, (
            game.get("home_tricode", ""),
            game.get("away_tricode", ""),
            home_team_id,
            away_team_id,
            conference,
            kickoff,
            model_version,
            created_at,
            hp,
            away_win_prob,
            pregame_logged_at,
            existing["id"],
        ))
        if result:
            _record_pregame_provenance(
                game_id, model_version, feature_snapshot, source_metadata,
                kickoff, captured_at
            )
        return result

    result = _execute("""
        INSERT OR IGNORE INTO predictions
            (league, game_id, home_team, away_team,
             home_team_id, away_team_id, conference, game_time_utc, model_version,
             home_win_prob, away_win_prob, pregame_logged_at,
             home_score, away_score, correct, brier, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        "nba",
        game_id,
        game.get("home_tricode", ""),
        game.get("away_tricode", ""),
        home_team_id,
        away_team_id,
        conference,
        kickoff,
        model_version,
        hp,
        away_win_prob,
        pregame_logged_at,
        None,   # scores filled in by log_result()
        None,
        None,   # correct filled in by log_result()
        None,   # brier filled in by log_result()
        created_at,
    ))
    if result:
        _record_pregame_provenance(
            game_id, model_version, feature_snapshot, source_metadata,
            kickoff, captured_at
        )
    return result


def _record_pregame_provenance(
    game_id: str,
    model_version: str,
    feature_snapshot: dict | None,
    source_metadata: dict | None,
    cutoff_at: str,
    generated_at: datetime,
) -> None:
    if _db is None:
        return
    record_feature_provenance(
        _db,
        league="nba",
        prediction_id=game_id,
        snapshot_kind="nba_pregame",
        model_version=model_version,
        feature_values=feature_snapshot or {},
        source_metadata=source_metadata or {
            "provider": "nba.com",
            "source_timestamps": {},
        },
        cutoff_at=cutoff_at,
        generated_at=generated_at.astimezone(timezone.utc).isoformat(),
        missing_flags={"feature_snapshot": not bool(feature_snapshot)},
    )
    _db.commit()


def nba_live_bucket(values: dict) -> str | None:
    """Quarter x 3-minute block, e.g. ``q2b1`` (plan WS2.1)."""
    try:
        quarter = int(values["quarter"])
        elapsed_pct = float(values["quarter_time_elapsed_pct"])
    except (KeyError, TypeError, ValueError):
        return None
    period_len = 300.0 if quarter >= 5 else 720.0
    blocks = int(period_len // 180)
    block = min(int(max(elapsed_pct, 0.0) * period_len // 180), blocks - 1)
    return f"q{quarter}b{block}"


def record_live_feature_provenance(
    game_id: str,
    feature_cols: list[str],
    feature_vector: list[float] | None,
    model_version: str,
    *,
    game_status: str | None = None,
    fallback_flags: dict | None = None,
    now: datetime | None = None,
) -> bool:
    """Persist one live vector per game and time bucket while the game is live.

    Finished or pre-game views are not runtime observations (plan WS2.2).
    cutoff_at is the generation time: a live vector's decision point is now.
    Returns True when a new row was written.
    """
    if _db is None or not feature_vector or game_status != "live":
        return False
    values = dict(zip(feature_cols, feature_vector))
    bucket = nba_live_bucket(values)
    if bucket is None:
        return False
    generated_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    try:
        inserted = record_feature_provenance(
            _db,
            league="nba",
            prediction_id=str(game_id),
            snapshot_kind="nba_live",
            model_version=model_version,
            feature_values=values,
            source_metadata={"provider": "nba_live_snapshot", "bucket": bucket},
            captured_at=generated_at,
            generated_at=generated_at,
            cutoff_at=generated_at,
            missing_flags={},
            fallback_flags=fallback_flags or {},
            dedup_key=bucket,
        )
        _db.commit()
        return inserted
    except Exception:
        note_capture_failure("nba_live")
        log.exception("NBA live feature provenance capture failed")
        return False


def log_result(game_id: str, home_score: int, away_score: int, home_team_id=None) -> bool:
    """
    Fill in the final score and compute correct/brier once a game is final.
    Only updates rows that don't already have a result (correct IS NULL).

    ``home_team_id`` (the scoreboard's home team) makes the scoring follow
    team identity: if the logged row has that team as its AWAY side, the
    scores are flipped to the row's orientation, so the forecast is scored
    for the team it was made for. Rows were logged with home/away swapped
    until 2026-12-03 (ScoreboardV3 row-order bug); scoreboards are correct
    from then on, so the two would otherwise disagree.
    """
    if _db is None:
        return False

    try:
        row = _db.execute(
            "SELECT id, home_win_prob, away_win_prob, pregame_logged_at, game_time_utc, "
            "home_team_id, away_team_id "
            "FROM predictions "
            "WHERE game_id=? AND league='nba' AND correct IS NULL",
            (game_id,)
        ).fetchone()
    except Exception as exc:
        log.warning("log_result lookup failed: %s", exc)
        return False

    if row is None:
        return False   # not found or already has a result

    pred_id      = row[0]
    if home_team_id is not None and row[6] is not None and str(row[6]) == str(home_team_id)             and str(row[5]) != str(home_team_id):
        home_score, away_score = away_score, home_score     # row has the teams the other way round
    home_win_prob = float(row[1])
    home_won = home_score > away_score
    verified = is_verified_pregame({
        "home_win_prob": row[1],
        "away_win_prob": row[2],
        "pregame_logged_at": row[3],
        "game_time_utc": row[4],
    })
    correct = 1 if (home_win_prob >= 0.5) == home_won else 0
    brier = round((home_win_prob - (1 if home_won else 0)) ** 2, 6)

    return _execute("""
        UPDATE predictions
        SET home_score=?, away_score=?, correct=?, brier=?
        WHERE id=?
    """, (
        home_score,
        away_score,
        correct if verified else None,
        brier if verified else None,
        pred_id,
    ))


def bulk_log_pregame(
    games: list[dict],
    probs: dict[str, float],
    model_version: str = "nba-elo-static-v0",
) -> int:
    """
    Log multiple games at once. probs = {game_id: home_win_prob}.
    Returns count of newly inserted rows.
    """
    inserted = 0
    for game in games:
        gid = game.get("game_id", "")
        hp  = probs.get(gid, 0.5)
        if log_pregame(game, hp, model_version):
            inserted += 1
    return inserted


def get_stats(conference: str = "all") -> dict:
    """Return accuracy stats using only timestamp-verified pregame snapshots."""
    if _db is None:
        return {
            "total": 0, "verified": 0, "unverified": 0, "played": 0,
            "correct": 0, "accuracy": 0.0, "avg_brier": None,
        }
    where = "league='nba'"
    params: tuple = ()
    if conference in ("East", "West"):
        where += " AND conference=?"
        params = (conference,)
    verified_where = (
        f"{where} AND pregame_logged_at IS NOT NULL "
        "AND game_time_utc IS NOT NULL "
        "AND julianday(pregame_logged_at) < julianday(game_time_utc)"
        " AND home_win_prob BETWEEN 0 AND 1"
        " AND away_win_prob BETWEEN 0 AND 1"
    )
    try:
        total   = _db.execute(
            f"SELECT COUNT(*) FROM predictions WHERE {where}", params
        ).fetchone()[0]
        verified = _db.execute(
            f"SELECT COUNT(*) FROM predictions WHERE {verified_where}", params
        ).fetchone()[0]
        played = _db.execute(
            f"SELECT COUNT(*) FROM predictions WHERE {verified_where} "
            "AND correct IS NOT NULL",
            params,
        ).fetchone()[0]
        correct = _db.execute(
            f"SELECT SUM(correct) FROM predictions WHERE {verified_where} "
            "AND correct IS NOT NULL",
            params,
        ).fetchone()[0] or 0
        avg_b   = _db.execute(
            f"SELECT AVG(brier) FROM predictions WHERE {verified_where} "
            "AND brier IS NOT NULL",
            params,
        ).fetchone()[0]
        return {
            "total":     total,
            "correct":   correct,
            "played":    played,
            "verified":  verified,
            "unverified": total - verified,
            "accuracy":  round(correct / played * 100, 1) if played else 0.0,
            "avg_brier": round(avg_b, 4) if avg_b is not None else None,
        }
    except Exception as exc:
        log.warning("get_stats error: %s", exc)
        return {
            "total": 0, "verified": 0, "unverified": 0, "played": 0,
            "correct": 0, "accuracy": 0.0, "avg_brier": None,
        }


def season_summary(since_utc: str) -> dict:
    """Verified pre-game picks settled since ``since_utc`` (NBA hub plan N1):
    how many, how many right, the always-home baseline, and how often our
    70%+ favourites actually won (the calibration chip on the hub)."""
    empty = {"played": 0}
    if _db is None:
        return empty
    try:
        rows = _db.execute(
            "SELECT home_win_prob, home_score, away_score, correct, game_id FROM predictions "
            "WHERE league='nba' AND correct IS NOT NULL AND home_score IS NOT NULL AND away_score IS NOT NULL "
            "AND pregame_logged_at IS NOT NULL AND game_time_utc >= ? "
            "AND julianday(pregame_logged_at) < julianday(game_time_utc) "
            "AND home_win_prob BETWEEN 0 AND 1", (since_utc,)).fetchall()
    except Exception as exc:
        log.warning("season_summary error: %s", exc)
        return empty
    if not rows:
        return empty
    played = len(rows)
    right = sum(int(r[3]) for r in rows)
    # The baseline backs the REAL home team. Rows saved before 2026-12-03 have
    # the sides swapped (their scores follow the row), so for those games the
    # real home team is the row's away side (history plan H1).
    swapped = swapped_game_ids()
    home_wins = sum(1 for r in rows if (r[1] > r[2]) != (str(r[4]) in swapped))
    confident = [r for r in rows if max(float(r[0]), 1 - float(r[0])) >= 0.70]
    confident_won = sum(1 for r in confident if (r[1] > r[2]) == (float(r[0]) >= 0.5))
    avg_conf = (sum(max(float(r[0]), 1 - float(r[0])) for r in confident) / len(confident)) if confident else None
    return {"played": played, "right": right, "pct": round(100 * right / played, 1),
            "baseline": round(100 * home_wins / played, 1), "edge": round(100 * (right - home_wins) / played, 1),
            "confident": len(confident), "confident_won": confident_won,
            "confident_pct": round(100 * confident_won / len(confident), 1) if confident else None,
            "confident_promised": round(100 * avg_conf, 1) if avg_conf else None}


def swapped_game_ids() -> set[str]:
    """Games whose logged row has home and away the other way round from
    the real fixture (the corrected replay's table), as strings."""
    if _db is None:
        return set()
    try:
        return {str(r[0]) for r in _db.execute("SELECT game_id FROM nba_corrected_replay")}
    except Exception:
        return set()


def corrected_replay_summary() -> dict:
    """The labelled corrected replay (owner decision B, 2026-12-03): this
    season's swapped-side forecasts recomputed with the right home team
    (scripts/replay_nba_corrected.py). Picks right and games settled."""
    if _db is None:
        return {"played": 0}
    try:
        rows = _db.execute("SELECT corrected_home_prob, true_home_won FROM nba_corrected_replay "
                           "WHERE true_home_won IS NOT NULL").fetchall()
    except Exception:
        return {"played": 0}
    if not rows:
        return {"played": 0}
    right = sum(1 for p, won in rows if (p >= 0.5) == bool(won))
    return {"played": len(rows), "right": right, "pct": round(100 * right / len(rows), 1)}


def corrected_replay_for(game_id: str) -> dict | None:
    """The corrected replay of one game hit by the home/away bug, or None.
    Probability is for the true home team (the NBA.com/ESPN home side)."""
    if _db is None:
        return None
    try:
        row = _db.execute("SELECT true_home_team_id, true_away_team_id, logged_row_home_prob, corrected_home_prob, "
                          "true_home_won FROM nba_corrected_replay WHERE game_id = ?", (str(game_id),)).fetchone()
    except Exception:
        return None
    if not row:
        return None
    home_id, away_id, logged, corrected, home_won = row
    return {"home_team_id": home_id, "away_team_id": away_id,
            "logged_true_home_prob": round(1 - float(logged), 4),   # the logged row had the sides swapped
            "home_prob": float(corrected), "away_prob": round(1 - float(corrected), 4),
            "home_won": None if home_won is None else bool(home_won),
            "right": None if home_won is None else (float(corrected) >= 0.5) == bool(home_won)}
