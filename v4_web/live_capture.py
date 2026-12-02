"""Server-side live feature capture (plan WS4).

Runtime vectors for the live models are collected by background loops, so
drift evidence does not depend on someone having a match page open.

Football
    Polled every FOOTBALL_POLL_SECONDS. Only leagues with a logged fixture
    inside its match window trigger provider calls.
    - Premier League: the FPL fixtures feed, which reports the real live minute.
    - Other leagues: football-data.org, which reports score and status but no
      live minute. The minute is estimated from kickoff time and the vector is
      flagged ``minute_estimated_from_kickoff``; the drift monitor excludes
      flagged vectors unless explicitly asked to include them.
NBA
    Polled every NBA_POLL_SECONDS for logged games inside their window, using
    the same snapshot and model path as the live match page.

Each run appends one row to ``capture_runs`` in that sport's database
(uptime log). Nothing is backfilled: a game missed while the laptop sleeps is
simply not observed.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

log = logging.getLogger(__name__)

FOOTBALL_POLL_SECONDS = 150   # 5-minute buckets; poll twice per bucket
NBA_POLL_SECONDS = 180
FOOTBALL_WINDOW = timedelta(minutes=150)   # kickoff .. kickoff + 2.5 h
NBA_WINDOW = timedelta(hours=4)
LIVE_STATUSES = ("In Play", "Half Time")


# ── Football ────────────────────────────────────────────────────────────────

def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def estimate_minute(kickoff: datetime, now: datetime, status: str) -> int | None:
    """Estimate the match minute from kickoff time (used when no feed minute).

    First half: minutes since kickoff (capped at 45). After 50 minutes an
    in-play match is taken to be in the second half: elapsed minus a 15-minute
    break and ~2 minutes of first-half added time, clamped to 46-90.
    """
    if status == "Half Time":
        return 45
    if status != "In Play":
        return None
    elapsed = int((now - kickoff).total_seconds() // 60)
    if elapsed < 0:
        return None
    if elapsed <= 50:
        return max(1, min(elapsed, 45))
    return max(46, min(elapsed - 17, 90))


def football_candidate_leagues(rows: list[dict], now: datetime) -> dict[str, set[str]]:
    """Leagues (ctx keys) with an unsettled fixture inside its match window,
    mapped to the UTC kickoff dates to query."""
    leagues: dict[str, set[str]] = {}
    for row in rows:
        if row.get("actual_result"):
            continue
        kickoff = _parse(row.get("kickoff_utc"))
        if kickoff is None or not (kickoff <= now <= kickoff + FOOTBALL_WINDOW):
            continue
        league = row.get("league") or "pl"
        leagues.setdefault(league, set()).add(kickoff.strftime("%Y-%m-%d"))
    return leagues


def fpl_live_matches() -> list[dict]:
    """Live Premier League matches with the FPL feed's real minute."""
    import fpl

    gameweek = fpl.get_current_gameweek()
    if not gameweek:
        return []
    team_map = fpl.get_team_map()
    # Uncached on purpose: the shared fixtures cache lives for hours.
    fixtures = fpl._fetch(f"fixtures/?event={gameweek}")
    matches = []
    for fixture in fixtures if isinstance(fixtures, list) else []:
        if not fixture.get("started") or fixture.get("finished") \
                or fixture.get("finished_provisional"):
            continue
        minute = fixture.get("minutes")
        if minute is None:
            continue
        matches.append({
            "league": "pl",
            "home": team_map.get(fixture.get("team_h"), ""),
            "away": team_map.get(fixture.get("team_a"), ""),
            "status": "In Play",
            "minute": int(minute),
            "home_score": int(fixture.get("team_h_score") or 0),
            "away_score": int(fixture.get("team_a_score") or 0),
            "source": "fpl",
            "flags": {},
        })
    return matches


def fd_live_matches(league: str, dates: set[str], now: datetime) -> list[dict]:
    """Live matches from football-data.org with a kickoff-estimated minute."""
    from constants import MATCH_LEAGUES
    from footballdata import get_fixtures_by_date_fd

    comp = MATCH_LEAGUES.get(league, {}).get("comp")
    if not comp or not dates:
        return []
    matches = []
    for fixture in get_fixtures_by_date_fd(comp, min(dates), max(dates)):
        status = fixture.get("status")
        kickoff = _parse(fixture.get("kickoff_utc"))
        if status not in LIVE_STATUSES or kickoff is None:
            continue
        minute = estimate_minute(kickoff, now, status)
        if minute is None:
            continue
        matches.append({
            "league": league,
            "home": fixture.get("home", ""),
            "away": fixture.get("away", ""),
            "status": status,
            "minute": minute,
            "home_score": int(fixture.get("home_score") or 0),
            "away_score": int(fixture.get("away_score") or 0),
            "source": "football-data.org",
            "flags": {"minute_estimated_from_kickoff": True},
        })
    return matches


def capture_football_once(
    now: datetime | None = None,
    *,
    load_rows: Callable[[], list[dict]] | None = None,
    fetch_pl: Callable[[], list[dict]] = fpl_live_matches,
    fetch_other: Callable[[str, set[str], datetime], list[dict]] = fd_live_matches,
    feature_row: Callable | None = None,
    capture: Callable | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    if load_rows is None:
        from predictions import get_all_predictions
        load_rows = get_all_predictions
    if feature_row is None or capture is None:
        from routes import match as match_routes
        feature_row = feature_row or match_routes.live_feature_row
        capture = capture or match_routes.capture_football_live_provenance

    summary = {"candidate_games": 0, "live_games": 0, "vectors_written": 0,
               "duplicates": 0, "errors": 0, "notes": []}
    rows = load_rows()
    candidates = football_candidate_leagues(rows, now)
    summary["candidate_games"] = sum(
        1 for row in rows
        if not row.get("actual_result")
        and (kickoff := _parse(row.get("kickoff_utc"))) is not None
        and kickoff <= now <= kickoff + FOOTBALL_WINDOW
    )

    for league, dates in sorted(candidates.items()):
        try:
            live = fetch_pl() if league == "pl" else fetch_other(league, dates, now)
        except Exception as exc:
            summary["errors"] += 1
            summary["notes"].append(f"{league}: {type(exc).__name__}")
            log.exception("Live score fetch failed for %s", league)
            continue
        for match in live:
            summary["live_games"] += 1
            feat = feature_row(
                match["home"], match["away"], match["league"], match["minute"],
                match["home_score"], match["away_score"],
            )
            if feat is None:
                summary["errors"] += 1
                summary["notes"].append(f"{league}: feature build failed")
                continue
            written = capture(
                league=match["league"], home_team=match["home"],
                away_team=match["away"], minute=match["minute"],
                status=match["status"], feat=feat, now=now,
                fallback_flags=match["flags"], source=match["source"],
            )
            summary["vectors_written" if written else "duplicates"] += 1
    return summary


# ── NBA ─────────────────────────────────────────────────────────────────────

def nba_candidate_games(connection, now: datetime) -> list[str]:
    rows = connection.execute(
        "SELECT game_id, game_time_utc FROM predictions "
        "WHERE league='nba' AND home_score IS NULL AND game_id IS NOT NULL"
    ).fetchall()
    games = []
    for game_id, tip in rows:
        tip_at = _parse(tip)
        if tip_at is not None and tip_at <= now <= tip_at + NBA_WINDOW:
            games.append(str(game_id))
    return games


def capture_nba_once(now: datetime | None = None) -> dict:
    import nba_predictions as pred_log
    from nba_api_client import build_live_snapshot, get_live_game
    from routes import nba as nba_routes
    from nba_model import NBA_LIVE_MODEL_VERSION

    now = now or datetime.now(timezone.utc)
    summary = {"candidate_games": 0, "live_games": 0, "vectors_written": 0,
               "duplicates": 0, "errors": 0, "notes": []}
    model = nba_routes._model
    if pred_log._db is None or model is None or not model.loaded:
        summary["notes"].append("nba model or database unavailable")
        return summary
    # Keep the live network's feature Elo current (results sync at most hourly).
    try:
        import nba_feature_elo
        from nba_api_client import current_nba_season, get_scoreboard_by_date

        nba_feature_elo.refresh(pred_log._db, model, current_nba_season(),
                                (now - timedelta(hours=6)).date(), get_scoreboard_by_date)
    except Exception as exc:
        log.exception("NBA feature Elo refresh failed")
        summary["notes"].append(f"feature_elo_refresh_failed:{type(exc).__name__}")
    candidates = nba_candidate_games(pred_log._db, now)
    summary["candidate_games"] = len(candidates)
    for game_id in candidates:
        try:
            game = get_live_game(game_id)
            if not game or game.get("status") != "live":
                continue
            summary["live_games"] += 1
            inputs = model.live_inputs(game_id, game.get("home_team_id"),
                                       game.get("away_team_id"))
            snapshot = build_live_snapshot(
                game_id,
                home_elo=inputs["home_elo"],
                away_elo=inputs["away_elo"],
                is_playoffs=inputs["is_playoffs"],
            )
            if not snapshot:
                continue
            pred = model.predict_live(snapshot)
            if not pred.get("feature_vector"):
                continue
            written = pred_log.record_live_feature_provenance(
                game_id,
                pred.get("feature_cols", []),
                pred["feature_vector"],
                NBA_LIVE_MODEL_VERSION,
                game_status="live",
                fallback_flags={**(snapshot.get("fallback_flags") or {}),
                                **inputs["fallback_flags"]},
                now=now,
            )
            summary["vectors_written" if written else "duplicates"] += 1
        except Exception as exc:
            summary["errors"] += 1
            summary["notes"].append(f"{game_id}: {type(exc).__name__}")
            log.exception("NBA live capture failed for %s", game_id)
    return summary


# ── Uptime log and loops ────────────────────────────────────────────────────

def _log_run(kind: str, started: datetime, summary: dict) -> None:
    from feature_provenance import record_capture_run

    finished = datetime.now(timezone.utc)
    note = "; ".join(summary.get("notes", []))[:500] or None
    fields = dict(
        capture_kind=kind,
        started_at=started.isoformat(),
        finished_at=finished.isoformat(),
        candidate_games=summary["candidate_games"],
        live_games=summary["live_games"],
        vectors_written=summary["vectors_written"],
        duplicates=summary["duplicates"],
        errors=summary["errors"],
        note=note,
    )
    if kind == "football_live":
        import predictions
        with predictions._conn() as conn:
            record_capture_run(conn, **fields)
            conn.commit()
    else:
        import nba_predictions as pred_log
        if pred_log._db is not None:
            record_capture_run(pred_log._db, **fields)
            pred_log._db.commit()


def run_capture(kind: str) -> dict:
    started = datetime.now(timezone.utc)
    try:
        summary = (capture_football_once if kind == "football_live"
                   else capture_nba_once)(started)
    except Exception as exc:
        log.exception("%s capture run failed", kind)
        summary = {"candidate_games": 0, "live_games": 0, "vectors_written": 0,
                   "duplicates": 0, "errors": 1, "notes": [type(exc).__name__]}
    try:
        _log_run(kind, started, summary)
    except Exception:
        log.exception("Could not write %s capture uptime log", kind)
    return summary


async def capture_loop(kind: str, interval_seconds: int) -> None:
    """Run one capture kind forever; cancelled on application shutdown."""
    while True:
        started = time.perf_counter()
        summary = await asyncio.to_thread(run_capture, kind)
        if summary["vectors_written"] or summary["errors"]:
            print(
                f"[live_capture] {kind}: live={summary['live_games']} "
                f"written={summary['vectors_written']} errors={summary['errors']}"
            )
        elapsed = time.perf_counter() - started
        await asyncio.sleep(max(5.0, interval_seconds - elapsed))
