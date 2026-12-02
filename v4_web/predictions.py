"""
predictions.py  —  V4.2
========================
Prediction logging and evaluation store.

SQLite database at v4_web/data/predictions.db

Two snapshots per match:
  pre_lineup  — DC prior logged as soon as fixture is announced
  post_lineup — DC + lineup-adjusted logged once FotMob lineup confirmed

Background job (run_prediction_job) is called on startup and every
30 minutes. It is fully automatic — no user action required.

Schema
------
predictions (
    match_id        TEXT PRIMARY KEY,
    home_team       TEXT,
    away_team       TEXT,
    kickoff_utc     TEXT,
    season          INTEGER,

    -- Snapshot 1: pre-lineup DC odds (logged when fixture first seen)
    pre_dc_home     REAL,
    pre_dc_draw     REAL,
    pre_dc_away     REAL,
    pre_dc_lam      REAL,
    pre_dc_mu       REAL,
    pre_logged_at   TEXT,
    pre_input_metadata TEXT, -- JSON provenance and prior-fallback flags

    -- Snapshot 2: post-lineup adjusted odds (logged when lineup confirmed)
    adj_home        REAL,
    adj_draw        REAL,
    adj_away        REAL,
    adj_lam         REAL,
    adj_mu          REAL,
    absent_home     TEXT,   -- JSON list
    absent_away     TEXT,   -- JSON list
    adj_logged_at   TEXT,

    -- Result (filled after match)
    actual_result   TEXT,   -- 'H', 'D', 'A'
    actual_hg       INTEGER,
    actual_ag       INTEGER,
    result_logged_at TEXT,

    -- Evaluation flags
    pre_correct     INTEGER,  -- 1/0/NULL
    adj_correct     INTEGER   -- 1/0/NULL
)
"""

import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from footballdata import _clean_name
from database_migrations import FOOTBALL_MIGRATIONS, apply_migrations
from db_paths import football_db_path
from feature_provenance import ensure_feature_provenance_table, record_feature_provenance

# Override with FOOTBALL_PREDICTIONS_DB_PATH (see db_paths.py).
DB_PATH = football_db_path()
DB_DIR  = DB_PATH.parent
DB_DIR.mkdir(parents=True, exist_ok=True)


def predicted_outcome(home_pct, draw_pct, away_pct) -> str | None:
    """Return the most likely H/D/A outcome using stable H, D, A tie-breaking."""
    if home_pct is None or draw_pct is None or away_pct is None:
        return None
    return max(
        (("H", home_pct), ("D", draw_pct), ("A", away_pct)),
        key=lambda outcome: outcome[1],
    )[0]


# ── Database setup ─────────────────────────────────────────────────────────────

def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create tables if they don't exist. Idempotent."""
    with _conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS predictions (
                match_id         TEXT PRIMARY KEY,
                home_team        TEXT,
                away_team        TEXT,
                kickoff_utc      TEXT,
                season           INTEGER,
                league           TEXT DEFAULT 'pl',

                pre_dc_home      REAL,
                pre_dc_draw      REAL,
                pre_dc_away      REAL,
                pre_dc_lam       REAL,
                pre_dc_mu        REAL,
                pre_logged_at    TEXT,
                pre_input_metadata TEXT,

                adj_home         REAL,
                adj_draw         REAL,
                adj_away         REAL,
                adj_lam          REAL,
                adj_mu           REAL,
                absent_home      TEXT,
                absent_away      TEXT,
                adj_logged_at    TEXT,
                adj_status       TEXT,
                adj_reason       TEXT,
                adj_source       TEXT,
                adj_source_at    TEXT,

                actual_result    TEXT,
                actual_hg        INTEGER,
                actual_ag        INTEGER,
                result_logged_at TEXT,

                pre_correct      INTEGER,
                adj_correct      INTEGER
            )
        """)
        # Add league column to existing DBs (safe no-op if already present)
        try:
            conn.execute("ALTER TABLE predictions ADD COLUMN league TEXT DEFAULT 'pl'")
        except Exception:
            pass
        for column, definition in (
            ("pre_rating_lam_factor", "REAL NOT NULL DEFAULT 1.0"),
            ("pre_rating_mu_factor", "REAL NOT NULL DEFAULT 1.0"),
            ("rating_version", "TEXT NOT NULL DEFAULT 'dc-static-v0'"),
            ("pre_input_metadata", "TEXT"),
            ("adj_status", "TEXT"),
            ("adj_reason", "TEXT"),
            ("adj_source", "TEXT"),
            ("adj_source_at", "TEXT"),
            # Kickoff corrections (fixture_times.py): the kickoff first logged,
            # where the current kickoff came from, and when it last changed.
            ("kickoff_logged_utc", "TEXT"),
            ("kickoff_source", "TEXT"),
            ("kickoff_updated_at", "TEXT"),
        ):
            try:
                conn.execute(f"ALTER TABLE predictions ADD COLUMN {column} {definition}")
            except sqlite3.OperationalError as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise
        # Match snapshot table — stores everything needed to render match page
        # Persists across restarts so finished games always display correctly
        conn.execute("""
            CREATE TABLE IF NOT EXISTS match_snapshots (
                match_id        TEXT PRIMARY KEY,
                home_team       TEXT,
                away_team       TEXT,
                kickoff_utc     TEXT,
                h_score         INTEGER DEFAULT 0,
                a_score         INTEGER DEFAULT 0,
                status          TEXT DEFAULT 'Not Started',
                minute          INTEGER DEFAULT 0,
                home_formation  TEXT,
                away_formation  TEXT,
                home_players    TEXT,
                away_players    TEXT,
                absent_home     TEXT,
                absent_away     TEXT,
                home_colour     TEXT,
                away_colour     TEXT,
                fotmob_id       TEXT,
                snapped_at      TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS provider_api_cache (
                cache_key TEXT PRIMARY KEY,
                fetched_at REAL NOT NULL,
                payload TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS adjustment_attempts (
                attempt_id        INTEGER PRIMARY KEY AUTOINCREMENT,
                match_id          TEXT NOT NULL,
                status            TEXT NOT NULL,
                reason            TEXT NOT NULL,
                source            TEXT NOT NULL,
                provider_match_id TEXT,
                source_at         TEXT,
                observed_at       TEXT NOT NULL,
                latency_ms        REAL,
                cache_age_seconds REAL,
                details_json      TEXT
            )
        """)
        apply_migrations(conn, FOOTBALL_MIGRATIONS)
        ensure_feature_provenance_table(conn)
        conn.commit()


def get_provider_api_cache(cache_key: str) -> dict | None:
    """Return one persisted provider response and its fetch timestamp."""
    with _conn() as conn:
        row = conn.execute(
            "SELECT fetched_at, payload FROM provider_api_cache WHERE cache_key=?",
            (cache_key,),
        ).fetchone()
    if not row:
        return None
    try:
        payload = json.loads(row["payload"])
    except (TypeError, ValueError):
        return None
    return {"fetched_at": row["fetched_at"], "payload": payload}


def save_provider_api_cache(cache_key: str, fetched_at: float, payload: dict):
    """Persist a provider response so app restarts do not discard its cache."""
    with _conn() as conn:
        conn.execute("""
            INSERT INTO provider_api_cache (cache_key, fetched_at, payload)
            VALUES (?, ?, ?)
            ON CONFLICT(cache_key) DO UPDATE SET
                fetched_at=excluded.fetched_at,
                payload=excluded.payload
        """, (cache_key, fetched_at, json.dumps(payload)))
        conn.commit()


def prediction_correct_for_score(
    home_pct, draw_pct, away_pct, home_score, away_score
) -> bool | None:
    """Compare a saved pregame 1X2 pick with a completed score."""
    predicted = predicted_outcome(home_pct, draw_pct, away_pct)
    if predicted is None or home_score is None or away_score is None:
        return None
    actual = (
        "H" if home_score > away_score
        else "A" if home_score < away_score
        else "D"
    )
    return predicted == actual


def _normalize_prediction_team(value: str) -> str:
    value = _clean_name(value)
    ascii_name = unicodedata.normalize("NFKD", value)
    ascii_name = ascii_name.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", ascii_name.casefold()).strip()


def _prediction_kickoff(value: str) -> datetime | None:
    if not value:
        return None
    try:
        kickoff = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if kickoff.tzinfo is None:
        return kickoff.replace(tzinfo=timezone.utc)
    return kickoff.astimezone(timezone.utc)


def find_pregame_prediction(
    predictions: list[dict],
    *,
    league: str,
    match_id: str,
    home_team: str,
    away_team: str,
    kickoff_utc: str,
    team_aliases: dict[str, str],
) -> dict | None:
    """Find a saved pregame pick despite provider IDs and name-format differences."""
    league_predictions = [
        prediction
        for prediction in predictions
        if prediction.get("league", "pl") == league
        and all(
            prediction.get(key) is not None
            for key in ("pre_dc_home", "pre_dc_draw", "pre_dc_away")
        )
    ]
    for prediction in league_predictions:
        if str(prediction.get("match_id", "")) == str(match_id):
            return prediction

    kickoff = _prediction_kickoff(kickoff_utc)
    if kickoff is None:
        return None
    alias_map = {
        _normalize_prediction_team(alias): _normalize_prediction_team(canonical)
        for alias, canonical in team_aliases.items()
    }

    def team_key(name: str) -> str:
        key = _normalize_prediction_team(name)
        return alias_map.get(key, key)

    home_key = team_key(home_team)
    away_key = team_key(away_team)
    matches = []
    for prediction in league_predictions:
        if team_key(str(prediction.get("home_team", ""))) != home_key:
            continue
        if team_key(str(prediction.get("away_team", ""))) != away_key:
            continue
        saved_kickoff = _prediction_kickoff(
            str(prediction.get("kickoff_utc", ""))
        )
        if saved_kickoff is None:
            continue
        distance = abs((saved_kickoff - kickoff).total_seconds())
        if distance <= 36 * 60 * 60:
            matches.append((distance, prediction))
    return min(matches, key=lambda match: match[0])[1] if matches else None


# ── Write functions ────────────────────────────────────────────────────────────

def log_pre_lineup(
    match_id: str,
    home_team: str, away_team: str,
    kickoff_utc: str, season: int,
    dc_home: float, dc_draw: float, dc_away: float,
    dc_lam: float, dc_mu: float,
    league: str = "pl",
    rating_lam_factor: float = 1.0,
    rating_mu_factor: float = 1.0,
    rating_version: str = "dc-static-v0",
    input_metadata: dict | None = None,
):
    """
    Insert snapshot 1 (pre-lineup DC prior).
    Skips if match_id already has a pre_logged_at entry.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        existing = conn.execute(
            "SELECT pre_logged_at FROM predictions WHERE match_id=?",
            (match_id,)
        ).fetchone()

        if existing and existing["pre_logged_at"]:
            return  # already logged — never overwrite

        if existing:
            conn.execute("""
                UPDATE predictions SET
                    pre_dc_home=?, pre_dc_draw=?, pre_dc_away=?,
                    pre_dc_lam=?, pre_dc_mu=?, pre_logged_at=?,
                    pre_input_metadata=?,
                    league=?, pre_rating_lam_factor=?, pre_rating_mu_factor=?,
                    rating_version=?
                WHERE match_id=?
            """, (dc_home, dc_draw, dc_away, dc_lam, dc_mu, now,
                  json.dumps(input_metadata, sort_keys=True) if input_metadata else None,
                  league, rating_lam_factor, rating_mu_factor,
                  rating_version, match_id))
        else:
            conn.execute("""
                INSERT INTO predictions
                    (match_id, home_team, away_team, kickoff_utc, season,
                     league,
                     pre_dc_home, pre_dc_draw, pre_dc_away,
                     pre_dc_lam, pre_dc_mu, pre_logged_at,
                     pre_input_metadata,
                     pre_rating_lam_factor, pre_rating_mu_factor, rating_version)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """, (match_id, home_team, away_team, kickoff_utc, season,
                  league,
                  dc_home, dc_draw, dc_away, dc_lam, dc_mu, now,
                  json.dumps(input_metadata, sort_keys=True) if input_metadata else None,
                  rating_lam_factor, rating_mu_factor, rating_version))
        metadata = dict(input_metadata or {})
        dc_inputs = metadata.get("dc_inputs")
        feature_values = (
            {
                **dc_inputs,
                "rating_lam_factor": rating_lam_factor,
                "rating_mu_factor": rating_mu_factor,
            }
            if dc_inputs else {}
        )
        record_feature_provenance(
            conn,
            league=league,
            prediction_id=match_id,
            snapshot_kind="football_pre_lineup",
            model_version=rating_version,
            # Model inputs, not outputs (plan WS2.3). Outputs are kept in the
            # metadata so the row still documents what was published.
            feature_values=feature_values,
            source_metadata={
                **metadata,
                "outputs": {
                    "dc_home": dc_home,
                    "dc_draw": dc_draw,
                    "dc_away": dc_away,
                    "dc_lam": dc_lam,
                    "dc_mu": dc_mu,
                },
            },
            captured_at=now,
            generated_at=now,
            cutoff_at=kickoff_utc,
            missing_flags={
                "source_timestamps": True,
                "dc_inputs": not dc_inputs,
            },
            fallback_flags={
                "home_prior_fallback": bool(
                    metadata.get("home", {}).get("prior_fallback")
                ),
                "away_prior_fallback": bool(
                    metadata.get("away", {}).get("prior_fallback")
                ),
            },
        )
        conn.commit()


def _parse_utc(value: str | None) -> datetime | None:
    """Parse a stored timestamp (``...Z`` or ``+00:00``) into aware UTC."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def adjusted_logged_before_kickoff(prediction: dict) -> bool:
    """True only when the lineup-adjusted snapshot was saved before kickoff.

    Adjusted rows saved after kickoff are not pregame predictions and must not
    count towards adjusted accuracy.
    """
    logged = _parse_utc(prediction.get("adj_logged_at"))
    kickoff = _parse_utc(prediction.get("kickoff_utc"))
    return bool(logged and kickoff and logged < kickoff)


def update_kickoff(match_id: str, kickoff_utc: str, source: str,
                   now: datetime | None = None) -> str:
    """Correct a logged kickoff from a schedule source.

    Returns "updated", "unchanged", "missing" or "refused:<reason>". Settled
    and started matches are never changed, and the new kickoff must fall after
    every snapshot already logged for the match, so a correction can never make
    an earlier snapshot look as if it came after kickoff. The first logged
    kickoff is kept in kickoff_logged_utc.
    """
    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    new_dt = _parse_utc(kickoff_utc)
    if new_dt is None:
        return "refused:unparseable"
    new_iso = new_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    with _conn() as conn:
        row = conn.execute(
            "SELECT kickoff_utc, actual_result, pre_logged_at, adj_logged_at "
            "FROM predictions WHERE match_id=?", (match_id,)).fetchone()
        if not row:
            return "missing"
        old_dt = _parse_utc(row["kickoff_utc"])
        if old_dt is not None and abs((old_dt - new_dt).total_seconds()) < 60:
            return "unchanged"
        if row["actual_result"]:
            return "refused:settled"
        if now_dt >= new_dt:
            return "refused:started"
        for column in ("pre_logged_at", "adj_logged_at"):
            logged = _parse_utc(row[column])
            if logged is not None and logged >= new_dt:
                return f"refused:{column}_after_new_kickoff"
        conn.execute(
            """UPDATE predictions
               SET kickoff_logged_utc=COALESCE(kickoff_logged_utc, kickoff_utc),
                   kickoff_utc=?, kickoff_source=?, kickoff_updated_at=?
               WHERE match_id=?""",
            (new_iso, source, now_dt.isoformat(), match_id))
        conn.commit()
        return "updated"


def log_post_lineup(
    match_id: str,
    adj_home: float, adj_draw: float, adj_away: float,
    adj_lam: float, adj_mu: float,
    absent_home: list[str], absent_away: list[str],
    source: str = "fotmob",
    provider_match_id: str | None = None,
    latency_ms: float | None = None,
    cache_age_seconds: float | None = None,
    feature_snapshot: dict | None = None,
    now: datetime | None = None,
    model_version: str = "lineup-adjusted-v1",
) -> bool:
    """
    Insert snapshot 2 (post-lineup adjusted odds).

    Returns True when the snapshot was written. Skips if the match already has
    an adj_logged_at entry, and refuses to write at or after kickoff.
    The prediction update and its feature provenance share one transaction.
    """
    now_dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_iso = now_dt.isoformat()
    with _conn() as conn:
        existing = conn.execute(
            "SELECT adj_logged_at, kickoff_utc, league FROM predictions "
            "WHERE match_id=?",
            (match_id,)
        ).fetchone()

        if not existing:
            return False  # pre snapshot must exist first
        if existing["adj_logged_at"]:
            return False  # already logged — never overwrite

        kickoff = _parse_utc(existing["kickoff_utc"])
        if kickoff is None or now_dt >= kickoff:
            reason = "after_kickoff" if kickoff else "kickoff_unknown"
            conn.execute(
                """UPDATE predictions
                   SET adj_status=?, adj_reason=?, adj_source=?, adj_source_at=?
                   WHERE match_id=? AND adj_logged_at IS NULL""",
                ("rejected", reason, source, now_iso, match_id),
            )
            conn.commit()
            record_adjustment_attempt(
                match_id=match_id,
                status="rejected",
                reason=reason,
                source=source,
                provider_match_id=provider_match_id,
                source_at=now_iso,
                observed_at=now_iso,
                latency_ms=latency_ms,
                cache_age_seconds=cache_age_seconds,
            )
            return False

        league = existing["league"] or "pl"
        conn.execute("""
            UPDATE predictions SET
                adj_home=?, adj_draw=?, adj_away=?,
                adj_lam=?, adj_mu=?,
                absent_home=?, absent_away=?,
                adj_logged_at=?, adj_status=?, adj_reason=?,
                adj_source=?, adj_source_at=?
            WHERE match_id=?
        """, (adj_home, adj_draw, adj_away, adj_lam, adj_mu,
              json.dumps(absent_home), json.dumps(absent_away),
              now_iso, "complete", None, source, now_iso, match_id))
        record_feature_provenance(
            conn,
            league=league,
            prediction_id=match_id,
            snapshot_kind="football_post_lineup",
            model_version=model_version,
            feature_values=feature_snapshot or {
                "adj_home": adj_home,
                "adj_draw": adj_draw,
                "adj_away": adj_away,
                "adj_lam": adj_lam,
                "adj_mu": adj_mu,
            },
            source_metadata={
                "provider": source,
                "provider_match_id": provider_match_id,
                "cache_age_seconds": cache_age_seconds,
                "source_timestamps": {
                    "lineup_provider": (
                        (now_dt - timedelta(seconds=cache_age_seconds)).isoformat()
                        if cache_age_seconds is not None
                        else None
                    ),
                },
            },
            captured_at=now_iso,
            generated_at=now_iso,
            cutoff_at=existing["kickoff_utc"],
            missing_flags={"source_timestamps": cache_age_seconds is None},
        )
        conn.commit()
    record_adjustment_attempt(
        match_id=match_id,
        status="complete",
        reason="lineup_confirmed",
        source=source,
        provider_match_id=provider_match_id,
        source_at=now_iso,
        observed_at=now_iso,
        latency_ms=latency_ms,
        cache_age_seconds=cache_age_seconds,
    )
    return True


def log_adjustment_attempt(
    match_id: str,
    status: str,
    reason: str,
    source: str = "fotmob",
    source_at: str | None = None,
    provider_match_id: str | None = None,
    latency_ms: float | None = None,
    cache_age_seconds: float | None = None,
    details: dict | None = None,
):
    """Persist an adjustment outcome without fabricating adjusted probabilities."""
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            """UPDATE predictions
               SET adj_status=?, adj_reason=?, adj_source=?, adj_source_at=?
               WHERE match_id=? AND adj_logged_at IS NULL""",
            (status, reason, source, source_at or now, match_id),
        )
        conn.commit()
    record_adjustment_attempt(
        match_id=match_id,
        status=status,
        reason=reason,
        source=source,
        provider_match_id=provider_match_id,
        source_at=source_at or now,
        observed_at=now,
        latency_ms=latency_ms,
        cache_age_seconds=cache_age_seconds,
        details=details,
    )


def record_adjustment_attempt(
    match_id: str,
    status: str,
    reason: str,
    source: str = "fotmob",
    provider_match_id: str | None = None,
    source_at: str | None = None,
    observed_at: str | None = None,
    latency_ms: float | None = None,
    cache_age_seconds: float | None = None,
    details: dict | None = None,
):
    """Append one immutable adjustment-attempt provenance record."""
    observed = observed_at or datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute(
            """INSERT INTO adjustment_attempts
               (match_id, status, reason, source, provider_match_id,
                source_at, observed_at, latency_ms, cache_age_seconds,
                details_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                match_id,
                status,
                reason,
                source,
                provider_match_id,
                source_at or observed,
                observed,
                latency_ms,
                cache_age_seconds,
                json.dumps(details, sort_keys=True) if details else None,
            ),
        )
        conn.commit()


def log_result(
    match_id: str,
    actual_result: str,   # 'H', 'D', 'A'
    home_goals: int,
    away_goals: int,
):
    """
    Fill in actual result and compute correctness flags.
    Skips if result already logged.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM predictions WHERE match_id=?", (match_id,)
        ).fetchone()

        if not row or row["actual_result"]:
            return  # not found or already logged

        # Which outcome did each model predict?
        pre_pred = predicted_outcome(
            row["pre_dc_home"], row["pre_dc_draw"], row["pre_dc_away"]
        )
        adj_pred = predicted_outcome(
            row["adj_home"], row["adj_draw"], row["adj_away"]
        )

        pre_correct = int(pre_pred == actual_result) if pre_pred else None
        adj_correct = int(adj_pred == actual_result) if adj_pred else None

        conn.execute("""
            UPDATE predictions SET
                actual_result=?, actual_hg=?, actual_ag=?,
                result_logged_at=?,
                pre_correct=?, adj_correct=?
            WHERE match_id=?
        """, (actual_result, home_goals, away_goals, now,
              pre_correct, adj_correct, match_id))
        conn.commit()


# ── Read functions ─────────────────────────────────────────────────────────────

def get_all_predictions(season: int | None = None) -> list[dict]:
    """Return all predictions, optionally filtered by season."""
    with _conn() as conn:
        if season:
            rows = conn.execute(
                "SELECT * FROM predictions WHERE season=? ORDER BY kickoff_utc DESC",
                (season,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM predictions ORDER BY kickoff_utc DESC"
            ).fetchall()
    return [dict(r) for r in rows]


def save_match_snapshot(
    match_id: str,
    home_team: str, away_team: str,
    kickoff_utc: str,
    h_score: int, a_score: int,
    status: str, minute: int,
    home_formation: str = "", away_formation: str = "",
    home_players: list = None, away_players: list = None,
    absent_home: list = None, absent_away: list = None,
    home_colour: str = "", away_colour: str = "",
    fotmob_id: str = "",
):
    """
    Upsert a match snapshot. Called whenever we have live/finished data.
    Overwrites previous snapshot so the latest state is always stored.
    """
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as conn:
        conn.execute("""
            INSERT INTO match_snapshots
                (match_id, home_team, away_team, kickoff_utc,
                 h_score, a_score, status, minute,
                 home_formation, away_formation,
                 home_players, away_players,
                 absent_home, absent_away,
                 home_colour, away_colour,
                 fotmob_id, snapped_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(match_id) DO UPDATE SET
                h_score=excluded.h_score,
                a_score=excluded.a_score,
                status=excluded.status,
                minute=excluded.minute,
                home_formation=excluded.home_formation,
                away_formation=excluded.away_formation,
                home_players=excluded.home_players,
                away_players=excluded.away_players,
                absent_home=excluded.absent_home,
                absent_away=excluded.absent_away,
                home_colour=excluded.home_colour,
                away_colour=excluded.away_colour,
                fotmob_id=excluded.fotmob_id,
                snapped_at=excluded.snapped_at
        """, (
            str(match_id), home_team, away_team, kickoff_utc,
            h_score, a_score, status, minute,
            home_formation, away_formation,
            json.dumps(home_players or []),
            json.dumps(away_players or []),
            json.dumps(absent_home or []),
            json.dumps(absent_away or []),
            home_colour, away_colour,
            fotmob_id, now,
        ))
        conn.commit()


def get_match_snapshot(match_id: str) -> dict | None:
    """
    Retrieve a stored match snapshot. Returns None if not found.
    """
    with _conn() as conn:
        row = conn.execute(
            "SELECT * FROM match_snapshots WHERE match_id=?",
            (str(match_id),)
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    # Deserialise JSON fields
    for field in ("home_players", "away_players", "absent_home", "absent_away"):
        try:
            d[field] = json.loads(d[field]) if d[field] else []
        except Exception:
            d[field] = []
    return d


def get_accuracy_stats(
    season: int | None = None, league: str | None = None
) -> dict:
    """
    Return accuracy summary:
      pre_total, pre_correct, pre_accuracy
      adj_total, adj_correct, adj_accuracy
    """
    preds = get_all_predictions(season)
    if league is not None:
        preds = [p for p in preds if p.get("league", "pl") == league]
    finished = [p for p in preds if p.get("actual_result")]

    pre_scored = [p for p in finished if p.get("pre_correct") is not None]
    adj_scored = [
        p for p in finished
        if p.get("adj_correct") is not None and adjusted_logged_before_kickoff(p)
    ]

    def acc(lst, key):
        if not lst:
            return 0.0
        return sum(p[key] for p in lst) / len(lst) * 100

    return {
        "total_logged"   : len(preds),
        "total_finished" : len(finished),
        "pre_total"      : len(pre_scored),
        "pre_correct"    : sum(p["pre_correct"] for p in pre_scored),
        "pre_accuracy"   : round(acc(pre_scored, "pre_correct"), 1),
        "adj_total"      : len(adj_scored),
        "adj_correct"    : sum(p["adj_correct"] for p in adj_scored),
        "adj_accuracy"   : round(acc(adj_scored, "adj_correct"), 1),
    }
