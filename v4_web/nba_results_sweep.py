"""Settle NBA predictions whose result was never saved (history plan H0).

Results used to be saved only when someone opened the NBA hub while the
game was on that day's scoreboard, so days nobody visited stayed "Pending"
forever. This module looks those games up on ESPN's scoreboard for their
US date and saves them through ``nba_predictions.log_result``.

Used by ``scripts/backfill_nba_results.py`` (every missing game, once) and
by the keep-warm loop (the last 14 days, at most every 3 hours).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import espn_nba
import nba_predictions as pred_log
from constants import NBA_TEAMS

GRACE = timedelta(hours=4)          # a game this long after tip-off should be final
CODE_TO_ID = {t["tricode"]: tid for tid, t in NBA_TEAMS.items()}


def _when(value: str | None) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def missing_rows(db, now: datetime, days: int | None = None) -> list[dict]:
    """Rows with a tip-off at least GRACE ago and no score. ``days`` limits
    how far back to look (None means the whole log)."""
    rows = db.execute("SELECT game_id, home_team, away_team, game_time_utc FROM predictions "
                      "WHERE league='nba' AND home_score IS NULL").fetchall()
    out = []
    for game_id, home, away, tip in rows:
        when = _when(tip)
        if when is None or when > now - GRACE:
            continue
        if days is not None and when < now - timedelta(days=days):
            continue
        out.append({"game_id": str(game_id), "home": (home or "").upper(), "away": (away or "").upper(),
                    "game_time_utc": tip})
    return out


def find(row: dict, espn_games: list[dict]) -> dict | None:
    """The ESPN game with the same two teams, either way round: rows saved
    before 2026-12-03 can have home and away swapped."""
    pair = {row["home"], row["away"]}
    for g in espn_games or []:
        if {g["home"]["code"], g["away"]["code"]} == pair:
            return g
    return None


def _cancelled(g: dict) -> bool:
    detail = (g.get("detail") or "").lower()
    return "postpon" in detail or "cancel" in detail


def settle(db, now: datetime | None = None, days: int | None = None, apply: bool = True,
           fetch=None) -> dict:
    """Look up and (with ``apply``) save every missing result.

    Returns a report: settled (game ids and scores), not_final, postponed,
    not_found, and the rows checked."""
    now = now or datetime.now(timezone.utc)
    report = {"checked": 0, "settled": [], "not_final": [], "postponed": [], "not_found": []}
    boards: dict[str, list[dict]] = {}
    for row in missing_rows(db, now, days):
        report["checked"] += 1
        if not row["home"] or not row["away"]:
            report["not_found"].append(row["game_id"])
            continue
        date = espn_nba.us_date(row["game_time_utc"])
        if date not in boards:
            try:
                boards[date] = espn_nba.scoreboard(date, fetch=fetch) or []
            except Exception:
                boards[date] = []
        game = find(row, boards[date])
        if game is None:
            report["not_found"].append(row["game_id"])
        elif _cancelled(game):
            report["postponed"].append(row["game_id"])
        elif game.get("state") != "post" or game["home"]["score"] is None or game["away"]["score"] is None:
            report["not_final"].append(row["game_id"])
        else:
            home_id = CODE_TO_ID.get(game["home"]["code"])
            line = {"game_id": row["game_id"], "home": game["home"]["code"], "away": game["away"]["code"],
                    "home_score": int(game["home"]["score"]), "away_score": int(game["away"]["score"])}
            if apply:
                pred_log.log_result(row["game_id"], line["home_score"], line["away_score"], home_id)
            report["settled"].append(line)
    return report
