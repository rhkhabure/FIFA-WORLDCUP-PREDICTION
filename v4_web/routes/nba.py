"""
routes/nba.py  —  NBA routes for v4_web
========================================
All NBA page and API routes as a FastAPI APIRouter.
Mounted in main.py with prefix="/nba".

Routes:
    GET  /nba                       → nba_hub.html
    GET  /nba/match                 → nba_match.html
    GET  /nba/live/{game_id}        → JSON (live poll, called every 20s)
    GET  /nba/history               → nba_history.html
    GET  /nba/teams                 → nba_teams.html
    GET  /nba/team/{team_id}        → nba_team.html
    GET  /nba/debug                 → JSON (model + cache health)

Usage in main.py:
    from routes.nba import router as nba_router, nba_setup
    app.include_router(nba_router, prefix="/nba")
    # in lifespan:
    nba_setup(nba_model, predictions_db)
"""

import logging
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timezone
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from constants import (
    NBA_PREGAME_CAVEAT,
    NBA_TEAMS,
    NBA_CONFERENCES,
    NBA_TEAM_IDS,
    nba_team,
    nba_primary_colour,
    nba_tricode,
    EAT,
)
from nba_api_client import (
    get_today_scoreboard,
    get_tomorrow_scoreboard,
    get_yesterday_scoreboard,
    get_next_team_game,
    get_scheduled_game,
    get_conference_standings,
    get_live_game,
    get_live_pbp,
    get_box_score,
    get_espn_lineup,
    get_team_roster,
    get_player_profile,
    current_nba_season,
    build_live_snapshot,
    build_snapshot_series,
    to_eat,
    cache_stats,
    _parse_clock,
    _elapsed,
)
from nba_model import NBA_LIVE_MODEL_VERSION, NBAModel
from security import require_admin
from historical_nba import (
    HISTORICAL_SEASON_CUTOFF,
    HistoricalNBADataUnavailableError,
    get_player_history,
    get_player_shot_profile,
    get_team_seasons,
)
from fan_votes import (
    cast_nba_vote,
    configured_retention_days,
    get_nba_vote_summary,
    init_nba_fan_votes,
)
from teamdata import _flag_img
import nba_predictions as pred_log
import espn_nba
import nba_match_view

log = logging.getLogger(__name__)

router    = APIRouter()
templates = Jinja2Templates(
    directory=Path(__file__).resolve().parent.parent / "templates"
)
templates.env.globals["nba_pregame_caveat"] = NBA_PREGAME_CAVEAT


def _player_href(name):
    from nba_hub_view import player_href
    return player_href(name)


templates.env.globals["player_href"] = _player_href


def _ink(colour):
    """Readable text on a team colour (dark on pale teams such as SAS silver)."""
    from team_map_view import ink
    return ink(colour)


templates.env.globals["ink"] = _ink

# ── Module-level refs (set by nba_setup() from main.py lifespan) ─────────────
_model: NBAModel | None = None
_db    = None   # predictions SQLite connection (same as football, league='nba')
_db_path: str | None = None


def nba_setup(model: NBAModel, db=None) -> None:
    """Called once from main.py lifespan after model is loaded."""
    global _model, _db, _db_path
    _model = model
    _db    = db
    _db_path = None
    pred_log.set_db(db)   # share the same connection
    if db is not None:
        pred_log.normalize_conferences()
        db_row = db.execute("PRAGMA database_list").fetchone()
        if db_row and db_row[2]:
            _db_path = str(db_row[2])
            init_nba_fan_votes(_db_path, configured_retention_days())
    try:
        _refresh_nba_elo()
    except Exception:
        log.exception("NBA Elo result update failed during startup")
    if db is not None and model.loaded:
        try:
            import nba_feature_elo
            from nba_api_client import current_nba_season

            nba_feature_elo.refresh(db, model, current_nba_season(),
                                    datetime.now(timezone.utc).date())
        except Exception:
            log.exception("NBA feature Elo load from stored results failed")
    log.info("NBA routes ready — model loaded: %s", model.loaded)


def _refresh_nba_elo() -> None:
    if not _model or not _model.loaded or _db is None:
        return
    baseline_ratings = _model.get_base_elo_ratings()
    if not baseline_ratings:
        log.warning("Skipping NBA Elo update because baseline ratings are unavailable")
        return
    from model_updates import refresh_nba_elo

    update = refresh_nba_elo(_db, baseline_ratings)
    _model.set_elo_ratings(update["ratings"], updated=update["accepted"])
    if update.get("changed"):
        log.info(
            "NBA Elo update: %d completed regular-season games, active=%s",
            update["sample_size"], update["accepted"],
        )


SWEEP_SECONDS = 3 * 3600
SWEEP_DAYS = 14
_last_sweep: float | None = None


def settle_missing_results(force: bool = False) -> dict | None:
    """Save any result from the last two weeks that was missed (history plan
    H0). Runs from keep-warm at most every three hours; the first run after
    startup also refreshes Elo, so ratings always include every result."""
    global _last_sweep
    import time
    import nba_results_sweep

    if _db is None:
        return None
    if not force and _last_sweep is not None and time.monotonic() - _last_sweep < SWEEP_SECONDS:
        return None
    first = _last_sweep is None
    _last_sweep = time.monotonic()
    report = nba_results_sweep.settle(_db, days=SWEEP_DAYS)
    if report["settled"]:
        log.info("NBA results sweep saved %d missed results", len(report["settled"]))
    if report["settled"] or first:
        try:
            _refresh_nba_elo()
        except Exception:
            log.exception("NBA Elo update failed after the results sweep")
    return report


# ── Helpers ───────────────────────────────────────────────────────────────────

def _enrich_game(game: dict) -> dict:
    """
    Add team colour, full name, and pregame win probability to a scoreboard
    game dict. Returns the enriched dict.
    """
    ht_id = game.get("home_team_id")
    at_id = game.get("away_team_id")
    ht    = nba_team(ht_id)
    at    = nba_team(at_id)

    pregame = {"home_win_prob": 0.5, "away_win_prob": 0.5,
               "home_elo": 1500, "away_elo": 1500, "elo_diff": 0}

    if _model and _model.loaded and ht_id and at_id:
        pregame = _model.predict_pregame(ht_id, at_id)

    if _model and _model.loaded:
        pred_log.log_pregame(
            game,
            pregame["home_win_prob"],
            _model.elo_rating_version,
            feature_snapshot={
                "home_elo": pregame["home_elo"],
                "away_elo": pregame["away_elo"],
                "elo_diff": pregame["elo_diff"],
            },
            source_metadata={
                "provider": "nba.com",
                "source_timestamps": {
                    "schedule_observed_at": game.get("source_fetched_at"),
                },
            },
        )

    enriched = {
        **game,
        "home_colour":    ht.get("primary", "#6b7280"),
        "away_colour":    at.get("primary", "#6b7280"),
        "home_full":      f"{ht.get('city','')} {ht.get('name','')}".strip(),
        "away_full":      f"{at.get('city','')} {at.get('name','')}".strip(),
        "home_conference": ht.get("conference", ""),
        "away_conference": at.get("conference", ""),
        "home_win_prob":  pregame["home_win_prob"],
        "away_win_prob":  pregame["away_win_prob"],
        "home_elo":       pregame["home_elo"],
        "away_elo":       pregame["away_elo"],
        "elo_diff":       pregame["elo_diff"],
        "tip_off_eat":    to_eat(game.get("game_time_utc", "")),
    }
    return _apply_saved_pregame(enriched)


def _apply_saved_pregame(game: dict) -> dict:
    """Use only the timestamp-verified snapshot as a pregame pick."""
    prediction = pred_log.get_prediction(str(game.get("game_id", "")))
    verified = pred_log.is_verified_pregame(prediction)
    if verified:
        home_prob = float(prediction["home_win_prob"])
        away_prob = float(prediction["away_win_prob"])
        # Rows logged before 2026-12-03 have home and away swapped (the
        # ScoreboardV3 row-order bug): orient the saved pick by team id so it
        # is shown for the team it was made for.
        if (prediction.get("home_team_id") is not None and game.get("home_team_id") is not None
                and str(prediction["home_team_id"]) == str(game.get("away_team_id"))
                and str(prediction["home_team_id"]) != str(game.get("home_team_id"))):
            home_prob, away_prob = away_prob, home_prob
        game["home_win_prob"] = home_prob
        game["away_win_prob"] = away_prob
        game["pregame_model_version"] = prediction.get("model_version")
    game["pregame_verified"] = verified
    game["pregame_logged_at"] = (
        prediction.get("pregame_logged_at") if verified else None
    )
    game["pregame_correct"] = (
        prediction.get("correct")
        if verified and prediction.get("correct") is not None
        else None
    )
    return game


def _is_future_game(game_time_utc: str, now: datetime) -> bool:
    try:
        tip = datetime.fromisoformat(game_time_utc.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return False
    return tip.tzinfo is not None and tip.astimezone(timezone.utc) > now


def _get_nba_team_season_record(team_id: int, season: str) -> dict[str, int]:
    """Return the team's actual logged wins and losses for the NBA season."""
    record = {"wins": 0, "losses": 0, "played": 0}
    if _db is None:
        return record
    try:
        season_start = f"{season[:4]}-09-01"
        season_end = f"{int(season[:4]) + 1}-09-01"
        rows = _db.execute(
            "SELECT home_team_id, home_score, away_score "
            "FROM predictions WHERE league='nba' "
            "AND (home_team_id=? OR away_team_id=?) "
            "AND home_score IS NOT NULL AND away_score IS NOT NULL "
            "AND COALESCE(NULLIF(substr(game_time_utc, 1, 10), ''), "
            "substr(created_at, 1, 10)) >= ? "
            "AND COALESCE(NULLIF(substr(game_time_utc, 1, 10), ''), "
            "substr(created_at, 1, 10)) < ?",
            (team_id, team_id, season_start, season_end),
        ).fetchall()
        record["played"] = len(rows)
        record["wins"] = sum(
            (home_score > away_score) == (home_team_id == team_id)
            for home_team_id, home_score, away_score in rows
        )
        record["losses"] = record["played"] - record["wins"]
    except Exception as exc:
        log.warning("NBA team season record error for %s: %s", team_id, exc)
    return record


def _ordinal_label(rank: int) -> str:
    """Format a conference rank as an ordinal label."""
    suffix = "th" if 10 <= rank % 100 <= 20 else {
        1: "st", 2: "nd", 3: "rd"
    }.get(rank % 10, "th")
    return f"{rank}{suffix}"


def _get_team_standing(
    standings: dict[str, list[dict]], team_id: int, conference: str
) -> dict | None:
    """Find a team's row in its conference table."""
    return next(
        (row for row in standings.get(conference, []) if row["team_id"] == team_id),
        None,
    )


def _build_hub_insights(
    games: list[dict], standings: dict[str, list[dict]]
) -> dict:
    """Build user-facing NBA hub highlights from already-loaded data."""
    candidates = [g for g in games if g.get("status") in ("pre", "live")]
    if not candidates:
        candidates = [g for g in games if g.get("status") == "final"]

    featured_game = min(
        candidates,
        key=lambda g: abs(float(g.get("home_win_prob", 0.5)) - 0.5),
        default=None,
    )
    upset_watch = max(
        candidates,
        key=lambda g: abs(float(g.get("home_win_prob", 0.5)) - 0.5),
        default=None,
    )

    all_standings = [
        {**row, "conference": conference}
        for conference in ("East", "West")
        for row in standings.get(conference, [])
    ]

    def streak_length(row: dict) -> int:
        match = re.search(r"(\d+)$", str(row.get("streak", "")))
        return int(match.group(1)) if match else 0

    hottest = max(
        (row for row in all_standings if str(row.get("streak", "")).startswith("W")),
        key=streak_length,
        default=None,
    )
    coldest = max(
        (row for row in all_standings if str(row.get("streak", "")).startswith("L")),
        key=streak_length,
        default=None,
    )

    playoff_picture = {
        conference: {
            "playoff": standings.get(conference, [])[:6],
            "play_in": standings.get(conference, [])[6:10],
            "outside": standings.get(conference, [])[10:],
        }
        for conference in ("East", "West")
    }

    tip_times = [g.get("tip_off_eat") for g in games if g.get("tip_off_eat")]
    return {
        "featured_game": featured_game,
        "upset_watch": upset_watch,
        "hottest_team": hottest,
        "coldest_team": coldest,
        "playoff_picture": playoff_picture,
        "first_tip": min(tip_times) if tip_times else None,
        "last_tip": max(tip_times) if tip_times else None,
    }


def _box_value(source: dict, *names: str, default=None):
    """Read a box-score field across nba_api's varying key spellings."""
    if not isinstance(source, dict):
        return default
    lowered = {str(key).lower().replace("_", ""): value for key, value in source.items()}
    for name in names:
        value = lowered.get(name.lower().replace("_", ""))
        if value not in (None, ""):
            return value
    return default


def _normalise_box_team(team: dict) -> dict:
    """Convert a raw nba_api team box-score record into template-safe data."""
    raw_stats = _box_value(team, "statistics", "teamStats", "stats", default={})
    if isinstance(raw_stats, list):
        raw_stats = {
            str(item.get("name") or item.get("statName") or ""): item.get("value")
            for item in raw_stats if isinstance(item, dict)
        }
    if not isinstance(raw_stats, dict):
        raw_stats = {}

    stats = {}
    stat_names = {
        "points": ("points", "pts"),
        "rebounds": ("rebounds", "reb", "totalRebounds"),
        "assists": ("assists", "ast"),
        "turnovers": ("turnovers", "tov"),
        "steals": ("steals", "stl"),
        "blocks": ("blocks", "blk"),
        "fg_pct": ("fieldGoalPercentage", "fgPercentage", "fgPct"),
        "three_pct": ("threePointPercentage", "fg3Pct", "threePct"),
        "ft_pct": ("freeThrowPercentage", "ftPct"),
    }
    for output, names in stat_names.items():
        value = _box_value(raw_stats, *names)
        if value is not None:
            try:
                stats[output] = float(value)
            except (TypeError, ValueError):
                stats[output] = value

    raw_players = _box_value(team, "players", "playerStats", default=[])
    if isinstance(raw_players, dict):
        raw_players = raw_players.get("players", [])
    players = []
    for player in raw_players if isinstance(raw_players, list) else []:
        if not isinstance(player, dict):
            continue
        player_stats = _box_value(player, "statistics", "stats", default={})
        if not isinstance(player_stats, dict):
            player_stats = {}
        name = _box_value(player, "name", "nameI", default=" ".join(
            filter(None, (
                _box_value(player, "firstName", default=""),
                _box_value(player, "familyName", "lastName", default=""),
            ))
        ))
        points = _box_value(player_stats, "points", "pts", default=_box_value(player, "points", "pts", default=0))
        try:
            points = float(points or 0)
        except (TypeError, ValueError):
            points = 0
        players.append({
            "name": name or "Unknown player",
            "person_id": _box_value(player, "personId", "playerId", default=""),
            "points": points,
            "rebounds": _box_value(player_stats, "rebounds", "reb", default=_box_value(player, "rebounds", "reb", default=0)),
            "assists": _box_value(player_stats, "assists", "ast", default=_box_value(player, "assists", "ast", default=0)),
            "minutes": _box_value(player_stats, "minutes", "min", default=_box_value(player, "minutes", "min", default="")),
        })
    players.sort(key=lambda player: player["points"], reverse=True)

    return {
        "team_id": _box_value(team, "teamId", "teamID", default=""),
        "stats": stats,
        "players": players[:5],
    }


def _normalise_box_score(raw: dict, game: dict | None = None) -> dict:
    """Return a stable home/away box-score structure for the match page."""
    if not isinstance(raw, dict):
        raw = {}
    home = _normalise_box_team(raw.get("home", {}))
    away = _normalise_box_team(raw.get("away", {}))
    if isinstance(game, dict):
        if "points" not in home["stats"] and game.get("home_score") is not None:
            home["stats"]["points"] = float(game["home_score"])
        if "points" not in away["stats"] and game.get("away_score") is not None:
            away["stats"]["points"] = float(game["away_score"])
    return {
        "available": bool(home["stats"] or away["stats"] or home["players"] or away["players"]),
        "detailed_available": bool(
            len(home["stats"]) > 1 or len(away["stats"]) > 1
            or home["players"] or away["players"]
        ),
        "performers_available": bool(home["players"] or away["players"]),
        "home": home,
        "away": away,
    }


def _merge_espn_performers(box_score: dict, fallback: dict) -> dict:
    """Use ESPN player rows when the primary NBA box-score feed is unavailable."""
    for side in ("home", "away"):
        players = fallback.get("performers", {}).get(side, [])
        if not isinstance(players, list) or not players:
            continue
        box_score[side]["players"] = [
            {
                "name": player.get("name") or "Unknown player",
                "person_id": "",
                "points": player.get("points", 0),
                "rebounds": player.get("rebounds", 0),
                "assists": player.get("assists", 0),
                "minutes": player.get("minutes", ""),
            }
            for player in players[:5]
        ]
    box_score["performers_available"] = any(
        box_score[side]["players"] for side in ("home", "away")
    )
    box_score["detailed_available"] = (
        box_score["detailed_available"] or box_score["performers_available"]
    )
    return box_score


def _court_theme(team_id: int | str) -> dict:
    """Return the local NBA Cup court asset and fallback theme for the home team."""
    team = nba_team(team_id)
    tricode = team.get("tricode", "NBA")
    court_assets = {
        "ATL": "atlanta.avif",
        "BOS": "celtics.avif",
        "BKN": "nets.avif",
        "CHA": "hornetts.avif",
        "CHI": "bulls.jpg",
        "CLE": "cleveland.avif",
        "DAL": "dallas.jpg",
        "DEN": "nuggets.avif",
        "DET": "detriot.avif",
        "GSW": "GSW.avif",
        "HOU": "rocekts.avif",
        "IND": "pacers.avif",
        "LAC": "clippers.avif",
        "LAL": "lakers.avif",
        "MEM": "grizzlies.avif",
        "MIA": "heat.avif",
        "MIL": "bucks.avif",
        "MIN": "timerwolves.avif",
        "NOP": "new orleans.avif",
        "NYK": "knicks.avif",
        "OKC": "okc.avif",
        "ORL": "orlando magi.avif",
        "PHI": "76sers.avif",
        "PHX": "pheonix.avif",
        "POR": "trailbblazers.avif",
        "SAC": "sacramento.avif",
        "SAS": "spurs.avif",
        "TOR": "toronto.avif",
        "UTA": "utah jazz.avif",
        "WAS": "wizards.avif",
    }
    themes = {
        "ATL": ("#c1272d", "#fdb927", "#fff4d6", "ATL", "ATLANTA"),
        "BOS": ("#007a33", "#ba9653", "#f4ead4", "BOSTON", "CELTICS"),
        "BKN": ("#262626", "#bfc5cc", "#f5f5f5", "BROOKLYN", "BROOKLYN"),
        "CHA": ("#1d1160", "#00788c", "#e7f7fa", "CLT", "HORNETS"),
        "CHI": ("#ce1141", "#000000", "#fff1f3", "CHI", "BULLS"),
        "CLE": ("#860038", "#fdbb30", "#fff0bd", "CLEVELAND", "CAVALIERS"),
        "DAL": ("#00538c", "#b8c4ca", "#edf8ff", "DALLAS", "MAVS"),
        "DEN": ("#0e2240", "#fec524", "#fff2bc", "MILE HIGH", "NUGGETS"),
        "DET": ("#c8102e", "#006bb6", "#edf6ff", "DETROIT", "PISTONS"),
        "GSW": ("#1d428a", "#ffc72c", "#fff4c4", "THE BAY", "WARRIORS"),
        "HOU": ("#ce1141", "#000000", "#fff1f3", "H-TOWN", "ROCKETS"),
        "IND": ("#002d62", "#fdbb30", "#fff2bd", "BOOM", "PACERS"),
        "LAC": ("#c8102e", "#1d428a", "#eef5ff", "LOS ANGELES", "CLIPPERS"),
        "LAL": ("#552583", "#fdb927", "#fff1b8", "LOS ANGELES", "LAKERS"),
        "MEM": ("#5d76a9", "#12173f", "#eaf2ff", "MEMPHIS", "GRIZZLIES"),
        "MIA": ("#98002e", "#f9a01b", "#fff0c8", "305", "HEAT"),
        "MIL": ("#00471b", "#eee1c6", "#f2eadc", "FEAR THE DEER", "BUCKS"),
        "MIN": ("#0c2340", "#236192", "#e7f7ff", "WOLVES", "MINNESOTA"),
        "NOP": ("#0c2340", "#c8102e", "#fbe9ed", "NEW ORLEANS", "PELICANS"),
        "NYK": ("#006bb6", "#f58426", "#fff0df", "NEW YORK", "KNICKS"),
        "OKC": ("#007ac1", "#ef3b24", "#fff0eb", "OKLAHOMA CITY", "THUNDER"),
        "ORL": ("#0077c0", "#c4ced4", "#eefaff", "ORLANDO", "MAGIC"),
        "PHI": ("#006bb6", "#ed174c", "#fff0f4", "PHILLY", "76ERS"),
        "PHX": ("#1d1160", "#e56020", "#fff0df", "VALLEY", "SUNS"),
        "POR": ("#e03a3e", "#000000", "#fff0f0", "RIP CITY", "TRAIL BLAZERS"),
        "SAC": ("#5a2d81", "#63727a", "#f5effa", "SACRAMENTO", "KINGS"),
        "SAS": ("#c4ced4", "#000000", "#ffffff", "SAN ANTONIO", "SPURS"),
        "TOR": ("#ce1141", "#000000", "#fff0f3", "TORONTO", "RAPTORS"),
        "UTA": ("#002b5c", "#f9a01b", "#fff1db", "UTAH", "JAZZ"),
        "WAS": ("#002b5c", "#e31837", "#fff0f3", "WASHINGTON", "WIZARDS"),
    }
    floor, accent, light, motif, label = themes.get(
        tricode, (team.get("primary", "#17324d"), team.get("secondary", "#d9a441"), "#f7f1df", tricode, team.get("name", "NBA"))
    )
    return {
        "floor": floor,
        "accent": accent,
        "light": light,
        "motif": motif,
        "label": label,
        "tricode": tricode,
        "asset": court_assets.get(tricode, ""),
    }


def _build_game_flow(actions: list[dict], home_team_id: int) -> dict:
    """Summarise normalized play-by-play actions for live and final reviews."""
    quarter_scores: dict[int, dict[str, int]] = {}
    previous_home = previous_away = 0
    previous_leader = 0
    lead_changes = 0
    biggest_home_lead = biggest_away_lead = 0
    current_run_team = None
    current_run_points = 0
    biggest_run = {"team": None, "points": 0, "description": ""}
    current_period = None
    period_start_home = period_start_away = 0

    for action in actions if isinstance(actions, list) else []:
        try:
            period = int(action.get("period") or 1)
            home_score = int(action.get("scoreHome") or previous_home)
            away_score = int(action.get("scoreAway") or previous_away)
        except (TypeError, ValueError):
            continue
        if period != current_period:
            current_period = period
            period_start_home, period_start_away = previous_home, previous_away
        quarter_scores[period] = {
            "home": home_score - period_start_home,
            "away": away_score - period_start_away,
        }
        home_lead = home_score - away_score
        biggest_home_lead = max(biggest_home_lead, home_lead)
        biggest_away_lead = max(biggest_away_lead, -home_lead)
        leader = 1 if home_lead > 0 else -1 if home_lead < 0 else 0
        if leader and previous_leader and leader != previous_leader:
            lead_changes += 1
        if leader:
            previous_leader = leader

        home_delta = max(home_score - previous_home, 0)
        away_delta = max(away_score - previous_away, 0)
        if action.get("teamId") == home_team_id:
            scoring_team = "home"
        elif action.get("teamId"):
            scoring_team = "away"
        else:
            scoring_team = "home" if home_delta else "away"
        points_added = home_delta if scoring_team == "home" else away_delta
        if points_added > 0:
            team = scoring_team
            if team == current_run_team:
                current_run_points += points_added
            else:
                current_run_team = team
                current_run_points = points_added
            if current_run_points >= biggest_run["points"]:
                biggest_run = {
                    "team": team,
                    "points": current_run_points,
                    "description": action.get("description", ""),
                }
        previous_home, previous_away = home_score, away_score

    return {
        "available": bool(quarter_scores),
        "quarter_scores": [
            {"period": period, **scores}
            for period, scores in sorted(quarter_scores.items())
        ],
        "lead_changes": lead_changes,
        "biggest_home_lead": biggest_home_lead,
        "biggest_away_lead": biggest_away_lead,
        "biggest_run": biggest_run,
        "last_play": actions[-1].get("description", "") if actions else "",
    }


# ─────────────────────────────────────────────────────────────────────────────
# PAGE ROUTES
# ─────────────────────────────────────────────────────────────────────────────

def _past_game(game: dict) -> dict:
    """A finished game for the hub: our saved pre-game pick if there is one,
    else the model's estimate, without logging anything (it is past)."""
    ht, at = nba_team(game.get("home_team_id")), nba_team(game.get("away_team_id"))
    pregame = {"home_win_prob": 0.5, "away_win_prob": 0.5}
    if _model and _model.loaded and game.get("home_team_id") and game.get("away_team_id"):
        pregame = _model.predict_pregame(game["home_team_id"], game["away_team_id"])
    return _apply_saved_pregame({
        **game, "home_colour": ht.get("primary", "#6b7280"), "away_colour": at.get("primary", "#6b7280"),
        "home_full": f"{ht.get('city', '')} {ht.get('name', '')}".strip(),
        "away_full": f"{at.get('city', '')} {at.get('name', '')}".strip(),
        "home_win_prob": pregame["home_win_prob"], "away_win_prob": pregame["away_win_prob"],
        "tip_off_eat": to_eat(game.get("game_time_utc", "")),
    })


def _espn_for(games: list[dict]) -> dict:
    """ESPN extras per NBA.com game id (matched by tricodes and US date)."""
    import espn_nba

    by_date: dict[str, list] = {}
    out = {}
    for g in games:
        date = espn_nba.us_date(g.get("game_time_utc"))
        if not date:
            continue
        if date not in by_date:
            try:
                by_date[date] = espn_nba.scoreboard(date) or []
            except Exception:
                by_date[date] = []
        found = espn_nba.match(g, by_date[date])
        if found:
            out[str(g.get("game_id"))] = found
    return out


def _nba_hub_context() -> dict:
    """Everything the redesigned NBA hub shows (NBA hub plan N2/N3)."""
    import espn_nba
    import hub_view
    import nba_hub_view as view

    now = datetime.now(timezone.utc)
    today_raw, tomorrow_raw = get_today_scoreboard(), get_tomorrow_scoreboard()
    today = [_enrich_game(g) for g in today_raw]
    tomorrow = [_enrich_game(g) for g in tomorrow_raw]
    # Log results for finished games, as the old hub did (keeps Elo current).
    changed = False
    for game in today:
        if game["status"] == "final" and game.get("home_score") is not None:
            changed = pred_log.log_result(str(game["game_id"]), int(game["home_score"]),
                                          int(game["away_score"]), game.get("home_team_id")) or changed
            game.update(_apply_saved_pregame(game))
    if changed:
        try:
            _refresh_nba_elo()
        except Exception:
            log.exception("NBA Elo result update failed after hub result logging")
    finals = [g for g in today if g["status"] == "final"]
    finals_label = "Last night"
    if not finals:
        finals = [_past_game(g) for g in get_yesterday_scoreboard() if g.get("status") == "final"]
        finals_label = "Previous game day"
    upcoming = [g for g in today + tomorrow if g["status"] in ("pre", "live")]
    espn = _espn_for(upcoming + finals)
    try:   # private benchmark against ESPN and the market (NBA match plan 3.12); never blocks
        import nba_benchmark
        nba_benchmark.record_upcoming(pred_log._db, upcoming, espn,
                                      lambda event: espn_nba.summary(event, block=False))
    except Exception:
        log.exception("NBA benchmark recording failed")
    slate = [view.card(g, espn.get(str(g["game_id"]))) for g in upcoming]
    final_cards = [view.card(g, espn.get(str(g["game_id"]))) for g in finals]
    elo = (lambda tid: _model.get_elo(tid)) if _model else (lambda tid: 1500.0)

    featured = view.game_of_the_night(slate, elo)
    if featured and featured.get("espn"):
        extra = espn_nba.summary(featured["espn"]["id"], block=False)
        featured["injuries"] = (extra or {}).get("injuries", {})
        featured["series"] = (extra or {}).get("series")
    top = view.top_scorer(final_cards)
    # Night in shots: one chart per player of the night (swipeable carousel).
    shot_slides = []
    summaries: dict = {}
    for player in view.night_players(final_cards):
        event = player.get("event")
        if event not in summaries:
            summaries[event] = espn_nba.summary(event) if event else None
        chart = view.shot_chart((summaries[event] or {}).get("shots", []), player["id"])
        if chart:
            shot_slides.append({**player, "chart": chart, "zones": view.shot_zones(chart["points"])})
    chart = shot_slides[0]["chart"] if shot_slides else None

    standings = get_conference_standings()
    season_start = f"{now.year if now.month >= 10 else now.year - 1}-10-01"
    record = pred_log.season_summary(season_start)
    replay = pred_log.corrected_replay_summary()
    live = [c for c in slate if c["status"] == "live"]
    pre = [c for c in slate if c["status"] == "pre"]
    try:
        football = hub_view.football_today(now)
    except Exception:
        football = None
    now_eat = datetime.now(EAT)
    season_start_year = now_eat.year if now_eat.month >= 10 else now_eat.year - 1
    play_in = datetime(season_start_year + 1, 4, 14, tzinfo=EAT)
    race = view.playoff_race(standings)
    return {
        "now_eat": now_eat.strftime("%A %d %B"),
        "live": live, "pre": pre, "slate": slate, "finals": final_cards, "finals_label": finals_label,
        "night": view.last_night(final_cards), "featured": featured, "top": top, "chart": chart,
        "shot_slides": shot_slides,
        "record": record, "replay": replay, "race": race, "closest_race": min(race, key=lambda r: abs(r["gap"]), default=None),
        "days_to_play_in": max(0, (play_in - now_eat).days),
        # Share of the regular season gone (opening night ~20 Oct to the play-in) for the Playoff race tile.
        "season_pct": max(0, min(100, round(100 * (now_eat - datetime(season_start_year, 10, 20, tzinfo=EAT)).days
                                         / max(1, (play_in - datetime(season_start_year, 10, 20, tzinfo=EAT)).days)))),
        "power": view.power_rankings(standings, elo), "standings": standings,
        "leaders": espn_nba.leaders(block=False), "football": football,
        "first_tip": pre[0]["tip_off_eat"] if pre else None, "last_tip": pre[-1]["tip_off_eat"] if pre else None,
        "strongest": max(pre, key=lambda c: c["pick_prob"], default=None),
        "model_info": _model.info() if _model else {},
        "updated": now_eat.strftime("%d %b %Y, %H:%M EAT"),
    }


@router.get("", response_class=HTMLResponse)
@router.get("/", response_class=HTMLResponse)
async def nba_hub(request: Request):
    """/nba — the NBA hub (NBA hub plan): tiles, live strip, game of the
    night, tonight's slate, last night, night in shots, power rankings,
    standings and league leaders."""
    ctx = await run_in_threadpool(_nba_hub_context)
    return templates.TemplateResponse(
        request=request, name="nba_hub.html",
        context={"request": request, "sport": "nba", "topbar_title": "NBA · Today", "title": "NBA Hub",
                 "live_count": len(ctx["live"]), **ctx},
    )


@router.get("/hub/live", response_class=HTMLResponse)
async def nba_hub_live(request: Request):
    """The hub's live strip, polled every 30 s while games are live."""
    import nba_hub_view as view

    games = [_enrich_game(g) for g in await run_in_threadpool(get_today_scoreboard)]
    games += [_enrich_game(g) for g in await run_in_threadpool(get_tomorrow_scoreboard)]
    live_games = [g for g in games if g["status"] == "live"]
    espn = await run_in_threadpool(_espn_for, live_games)
    cards = [view.card(g, espn.get(str(g["game_id"]))) for g in live_games]
    for c in cards:
        try:
            # Same inputs as the match page's live poll (feature Elo, playoff flag).
            inputs = _model.live_inputs(str(c["game_id"]), c["home_team_id"], c["away_team_id"]) if _model else None
            snap = (build_live_snapshot(str(c["game_id"]), home_elo=inputs["home_elo"], away_elo=inputs["away_elo"],
                                        is_playoffs=inputs["is_playoffs"]) if inputs else None)
            c["live_prob"] = (round(100 * _model.predict_live(snap)["home_win_prob"])
                              if snap and _model.loaded else None)
        except Exception:
            c["live_prob"] = None
    upcoming = sorted((g for g in games if g["status"] == "pre"), key=lambda g: g.get("game_time_utc") or "")
    return templates.TemplateResponse(request=request, name="partials/nba_hub_live.html",
                                      context={"request": request, "live": cards,
                                               "next_game": upcoming[0] if upcoming else None},
                                      headers={"Cache-Control": "no-cache"})


def _match_extras(game: dict) -> dict | None:
    """ESPN sections of the match dashboard (NBA match plan M1-M2): box
    score, team stats, shots, plays, venue, market, last five. None when
    ESPN has no matching game or fails; the page then shows what NBA.com has."""
    try:
        found = espn_nba.find_game(game.get("home_tricode", ""), game.get("away_tricode", ""),
                                   game.get("game_time_utc"))
        summary = espn_nba.summary(found["id"]) if found else None
        if not summary or "teams" not in summary:
            return None
        extras = nba_match_view.build(summary, game.get("home_tricode", ""), game.get("away_tricode", ""))
        if extras:
            extras["espn_id"] = found["id"]
            try:
                import nba_h2h
                extras["h2h"] = nba_h2h.head_to_head(int(game["home_team_id"]), int(game["away_team_id"]),
                                                     game.get("home_tricode", ""), game.get("away_tricode", ""),
                                                     extras.get("meetings"))
            except Exception:
                log.exception("NBA head-to-head failed for %s", game.get("game_id"))
                extras["h2h"] = None
        return extras
    except Exception:
        log.exception("NBA match extras failed for %s", game.get("game_id"))
        return None


def _line_colours(game: dict) -> dict:
    """Team colours for charts; when both primaries match (e.g. NYK v PHI)
    the away side uses its secondary, or slate when that is white/black."""
    home, away = nba_team(game.get("home_team_id")), nba_team(game.get("away_team_id"))
    h, a = home.get("primary") or "#1d428a", away.get("primary") or "#c8102e"
    if a.lower() == h.lower():
        secondary = away.get("secondary") or ""
        a = secondary if secondary.upper() not in ("", "#FFFFFF", "#000000") else "#94A3B8"
    return {"home": h, "away": a}


def _locate_game(game_id: str, game_date: str = "") -> dict:
    """A game by id: today/tomorrow first, then the given date, then the
    date the prediction log holds for it (old links from the hub)."""
    for g in (*get_today_scoreboard(), *get_tomorrow_scoreboard()):
        if str(g.get("game_id")) == str(game_id):
            return g
    if not game_date:
        saved = pred_log.get_prediction(str(game_id)) or {}
        game_date = str(saved.get("game_time_utc") or "")[:10]
    return (get_scheduled_game(game_id, game_date=game_date) or {}) if game_date else {}


@router.get("/match", response_class=HTMLResponse)
async def nba_match(
    request: Request,
    game_id: str = "",
    game_date: str = "",
):
    """
    /nba/match?game_id=... — live match page.
    Left panel: pregame analysis.
    Right panel: live win probability chart (Chart.js, polls /nba/live/{id}).
    """
    games = get_today_scoreboard()
    tomorrow_games = get_tomorrow_scoreboard()
    all_games = [*games, *tomorrow_games]

    # If no game_id given, use first live game, else first game today
    if not game_id:
        live = [g for g in games if g["status"] == "live"]
        game_id = (
            live[0]["game_id"] if live else
            games[0]["game_id"] if games else
            tomorrow_games[0]["game_id"] if tomorrow_games else ""
        )

    game = next((g for g in all_games if g["game_id"] == game_id), {})
    if not game and game_id:
        game = await run_in_threadpool(_locate_game, game_id, game_date)
    if not game:
        return templates.TemplateResponse(
            request=request,
            name="nba_match.html",
            context={"error": "Game not found", "game_id": game_id, "sport": "nba",
                     "topbar_title": "NBA · Match", "title": "NBA Match"},
        )

    enriched = _enrich_game(game)
    if (
        game.get("status") == "final"
        and game.get("home_score") is not None
        and game.get("away_score") is not None
    ):
        pred_log.log_result(
            str(game_id),
            int(game["home_score"]),
            int(game["away_score"]),
            game.get("home_team_id"),
        )
        enriched = _apply_saved_pregame(enriched)
    ht_id    = game.get("home_team_id")
    at_id    = game.get("away_team_id")
    ht       = nba_team(ht_id)
    at       = nba_team(at_id)
    extras = await run_in_threadpool(_match_extras, enriched)
    if game.get("status") == "pre":
        box_score = _normalise_box_score({}, game)
        flow = _build_game_flow([], int(ht_id or 0))
    else:
        if extras and extras.get("box"):
            box_score = _normalise_box_score({}, game)       # ESPN's box score is shown instead
        else:
            raw_box_score = await run_in_threadpool(get_box_score, str(game_id))
            box_score = _normalise_box_score(raw_box_score, game)
            if not box_score["performers_available"]:
                espn_fallback = await run_in_threadpool(
                    get_espn_lineup,
                    game.get("game_time_utc", ""),
                    game.get("home_tricode", ""),
                    game.get("away_tricode", ""),
                )
                box_score = _merge_espn_performers(box_score, espn_fallback)
        flow = _build_game_flow(
            await run_in_threadpool(get_live_pbp, str(game_id), game),
            int(ht_id or 0),
        )

    return templates.TemplateResponse(
        request=request,
        name="nba_match.html",
        context={
            "game":           enriched,
            "game_id":        game_id,
            "game_date":      game.get("game_time_utc", "")[:10],
            "home_team":      ht,
            "away_team":      at,
            "m":              extras,
            "lines":          _line_colours(game),
            "replay":         pred_log.corrected_replay_for(str(game_id)),
            "fixtures":       [_enrich_game(g) for g in all_games],
            "box_score":      box_score,
            "court_theme":    _court_theme(ht_id),
            "game_flow":      flow,
            "model_info":     _model.info() if _model else {},
            "sport":          "nba",
            # Score and game-clock poll interval (ms); the ESPN sections refresh on the same beat
            "poll_interval":  20000,
            "topbar_title":   f"{enriched['away_tricode']} @ {enriched['home_tricode']}",
            "live_count":     sum(1 for g in games if g["status"] == "live"),
            "title":          f"{enriched['away_tricode']} @ {enriched['home_tricode']}",
        },
    )


@router.get("/match/sections", response_class=HTMLResponse)
async def nba_match_sections(request: Request, game_id: str = "", game_date: str = ""):
    """The ESPN-based sections of a live game, re-rendered for the page's
    20-second refresh (line score, lead tracker, moments, shots, team
    stats, box score, play-by-play)."""
    game = await run_in_threadpool(_locate_game, game_id, game_date) if game_id else {}
    if not game:
        return HTMLResponse("", status_code=404)
    extras = await run_in_threadpool(_match_extras, game)
    if not extras:
        return HTMLResponse("", status_code=204)
    return templates.TemplateResponse(
        request=request, name="partials/nba_match_sections.html",
        context={"m": extras, "game": game, "lines": _line_colours(game), "live_refresh": True})


def _warmup_data(game_id: str) -> dict | None:
    """Who warms up on the pre-game court (NBA replay plan section 12)."""
    import espn_nba_league
    import nba_team_stats
    import nba_warmup

    game = _locate_game(game_id)
    if not game:
        return None
    found = espn_nba.find_game(game.get("home_tricode", ""), game.get("away_tricode", ""), game.get("game_time_utc"))
    summary = espn_nba.summary(found["id"]) if found else None
    teams_espn = (summary or {}).get("teams") or {}
    injuries = (summary or {}).get("injuries") or {}
    box = get_box_score(game_id) or {}
    sides, confirmed, headshots, teams = {}, True, {}, {}
    for side in ("away", "home"):
        code, nba_id = game.get(f"{side}_tricode", ""), game.get(f"{side}_team_id")
        espn_team = teams_espn.get(side) or {}
        teams[side] = {"code": code, "colour": espn_team.get("colour") or nba_primary_colour(nba_id), "id": espn_team.get("id"),
                       "nba_id": nba_id}
        try:
            headshots[side] = espn_nba_league.team_headshots(espn_team["id"]) if espn_team.get("id") else {}
        except Exception:
            headshots[side] = {}
        five = nba_warmup.confirmed_five(box.get(side) or {})
        if not five:
            confirmed = False
            try:
                five = nba_warmup.likely_five(nba_team_stats.player_stats(int(nba_id)) or [],
                                              (nba_team_stats.roster(int(nba_id)) or {}).get("players") or [],
                                              injuries.get(code) or [])
            except Exception:
                log.exception("NBA warm-up likely five failed for %s", code)
                five = []
        sides[side] = five
    return nba_warmup.lineup_json(sides, headshots, teams, confirmed, game.get("game_time_utc"))


@router.get("/warmup/{game_id}")
async def nba_warmup_players(game_id: str):
    """The pre-game court's players: confirmed starters, else likely starters."""
    data = await run_in_threadpool(_warmup_data, game_id)
    if not data:
        return JSONResponse({"error": "game not found"}, status_code=404)
    return JSONResponse(data)


@router.get("/lineup/{game_id}")
async def nba_lineup(
    game_id: str,
    game_time_utc: str = "",
    home_tricode: str = "",
    away_tricode: str = "",
):
    """Return current on-court players, falling back to confirmed starters."""
    box = await run_in_threadpool(get_box_score, game_id)
    used_starters = False

    def is_flagged(value: object) -> bool:
        return value is True or str(value).strip().lower() in ("1", "true", "yes")

    def on_court(team: dict) -> list[dict]:
        nonlocal used_starters
        roster = team.get("players")
        if not isinstance(roster, list):
            roster = []
        active = [
            player for player in roster
            if isinstance(player, dict)
            and is_flagged(
                player.get(
                    "oncourt",
                    player.get("onCourt", player.get("isOnCourt")),
                )
            )
        ]
        if not active and roster:
            active = [
                player for player in roster
                if isinstance(player, dict)
                and is_flagged(
                    player.get("starter", player.get("isStarter"))
                )
            ][:5]
            used_starters = used_starters or bool(active)

        players = []
        for player in active[:5]:
            person_id = str(player.get("personId", ""))
            name = player.get("nameI") or player.get("name") or " ".join(
                filter(None, (player.get("firstName"), player.get("familyName")))
            )
            if not name and person_id.isdigit():
                name = f"Player {person_id}"
            players.append({
                "name": name,
                "jersey": player.get("jerseyNum", ""),
                "position": player.get("position", ""),
                "headshot": (
                    f"https://cdn.nba.com/headshots/nba/latest/260x190/{person_id}.png"
                    if person_id.isdigit() else ""
                ),
            })
        return players

    home_players = on_court(box.get("home", {}))
    away_players = on_court(box.get("away", {}))
    lineup_source = "NBA live" if not used_starters else "NBA starters"

    if (not home_players or not away_players) and all(
        (game_time_utc, home_tricode, away_tricode)
    ):
        fallback = await run_in_threadpool(
            get_espn_lineup,
            game_time_utc,
            home_tricode,
            away_tricode,
        )
        if not home_players and fallback.get("home"):
            home_players = fallback["home"]
            used_starters = True
        if not away_players and fallback.get("away"):
            away_players = fallback["away"]
            used_starters = True
        if fallback.get("available"):
            lineup_source = "ESPN starters"

    return JSONResponse({
        "available": bool(home_players or away_players),
        "used_starters": used_starters,
        "source": lineup_source,
        "home": home_players,
        "away": away_players,
    })


@router.get("/flow/{game_id}")
async def nba_game_flow(game_id: str, game_date: str = ""):
    """Return a compact live/post-game play-by-play summary."""
    game = await run_in_threadpool(_find_nba_game, game_id, game_date)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")
    actions = await run_in_threadpool(get_live_pbp, game_id, game)
    return JSONResponse(_build_game_flow(actions, int(game.get("home_team_id") or 0)))


def _find_nba_game(game_id: str, game_date: str = "") -> dict | None:
    if game_date:
        return get_scheduled_game(game_id, game_date=game_date)
    for game in (*get_today_scoreboard(), *get_tomorrow_scoreboard()):
        if str(game.get("game_id", "")) == game_id:
            return game
    return None


@router.get("/api/fan-vote/{game_id}")
async def nba_fan_vote_summary(
    game_id: str,
    game_date: str = "",
    voter_id: str = "",
):
    if not _db_path:
        raise HTTPException(status_code=503, detail="NBA polls are unavailable")
    game = await run_in_threadpool(_find_nba_game, game_id, game_date)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")
    closed = game.get("status") != "pre"
    if not closed:
        try:
            tip = datetime.fromisoformat(
                game.get("game_time_utc", "").replace("Z", "+00:00")
            )
            closed = tip.tzinfo is None or tip <= datetime.now(tip.tzinfo)
        except (AttributeError, ValueError):
            closed = True
    return await run_in_threadpool(
        get_nba_vote_summary,
        _db_path,
        game_id,
        voter_id or None,
        closed=closed,
    )


@router.post("/api/fan-vote/{game_id}")
async def nba_submit_fan_vote(game_id: str, request: Request):
    if not _db_path:
        raise HTTPException(status_code=503, detail="NBA polls are unavailable")
    try:
        body = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Expected a JSON vote payload") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON vote payload")

    game_date = body.get("game_date", "")
    if not isinstance(game_date, str):
        raise HTTPException(status_code=422, detail="Invalid game date")
    game = await run_in_threadpool(_find_nba_game, game_id, game_date)
    if not game:
        raise HTTPException(status_code=404, detail="Game not found")

    result = await run_in_threadpool(
        cast_nba_vote,
        _db_path,
        game_id,
        body.get("choice"),
        body.get("voter_id"),
        game.get("status", ""),
        game.get("game_time_utc", ""),
    )
    if result["reason"] in ("invalid_choice", "invalid_voter"):
        raise HTTPException(status_code=422, detail=result["reason"])
    if result["reason"] in ("invalid_kickoff", "poll_closed"):
        raise HTTPException(status_code=409, detail=result["reason"])
    if result["reason"] == "already_voted":
        raise HTTPException(
            status_code=409,
            detail={"reason": "already_voted", **result},
        )
    return result


def _nba_history_context() -> dict:
    """Everything the prediction history page shows (NBA history plan H1)."""
    import nba_history_view

    rows, replay = [], {}
    if _db is not None:
        try:
            cur = _db.execute("SELECT * FROM predictions WHERE league='nba'")
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        except Exception as exc:
            log.warning("NBA history DB error: %s", exc)
        try:
            cur = _db.execute("SELECT game_id, corrected_home_prob FROM nba_corrected_replay")
            replay = {str(g): {"corrected_home_prob": p} for g, p in cur.fetchall()}
        except Exception:
            replay = {}
    ctx = nba_history_view.build(rows, replay, pred_log.is_verified_pregame)
    ctx["now_eat"] = datetime.now(timezone(timedelta(hours=3))).strftime("%A %d %B").upper()
    return ctx


@router.get("/history", response_class=HTMLResponse)
def nba_history(request: Request):
    """/nba/history — how good our pre-game picks have been (NBA history plan H2)."""
    ctx = _nba_history_context()
    return templates.TemplateResponse(
        request=request,
        name="nba_history.html",
        context={**ctx, "sport": "nba", "topbar_title": "Prediction history", "live_count": 0,
                 "title": "NBA prediction history"},
    )


def _nba_teams_context() -> dict:
    """The Teams page (NBA teams plan T3): standings, team cards, the
    projected bracket, the NBA Cup and the playoff chances. The 30 team
    schedules and the simulation never block the page: both refresh in the
    background (schedules every six hours, the simulation hourly)."""
    import espn_nba_league as league
    import nba_season_sim as sim_mod
    import nba_teams_view as view

    elo_fn = (lambda tid: _model.get_elo(tid)) if _model else (lambda tid: 1500.0)
    table = league.standings() or {}
    schedule = league.league_schedule(table, block=False) if table else []
    injuries = league.injuries(block=False) or {}

    def build_inputs():
        full = league.league_schedule(table, block=True)
        return view.sim_inputs(table, full, elo_fn) if full else None
    if table:
        sim_mod.refresh_async(build_inputs)
    sim = sim_mod.latest()
    # Warm every past game day's scoreboard (top scorers and quarter scores
    # for the team pages' game logs); cached a day, never blocks.
    try:
        import espn_nba
        for day in sorted({espn_nba.us_date(g["date"]) for g in schedule if g.get("state") == "post"}):
            espn_nba.scoreboard(day, block=False)
    except Exception:
        log.exception("NBA scoreboard warm failed")
    rate = view.ratings(table, elo_fn)
    cards = view.team_cards(table, elo_fn, sim, schedule, injuries)
    playoffs = view.playoff_series(schedule, rate)
    return {
        "table": table, "cards": cards, "conferences": NBA_CONFERENCES,
        "code_cards": {c["code"]: c for c in cards.values()},
        "tiles": view.headline_tiles(table, sim), "sim": sim,
        "bracket": view.bracket(table, rate, sim) if table else {},
        "cup": view.cup_bracket(schedule, rate), "playoffs": playoffs,
        "by_standings": {conf: [r["team_id"] for r in rows if r.get("team_id")] for conf, rows in table.items()},
        "by_elo": sorted(cards, key=lambda tid: -cards[tid]["elo"]),
        "schedule_ready": bool(schedule),
    }


@router.get("/teams", response_class=HTMLResponse)
async def nba_teams(request: Request):
    """/nba/teams — all 30 teams, the projected bracket (the live bracket in
    the playoffs), the NBA Cup knockout and our playoff chances."""
    ctx = await run_in_threadpool(_nba_teams_context)
    return templates.TemplateResponse(
        request=request,
        name="nba_teams.html",
        context={**ctx, "sport": "nba", "topbar_title": "Teams", "live_count": 0, "title": "NBA Teams"},
    )


def _team_picks(team_id: int, season_start: str) -> dict:
    """Our saved picks on this team's games this season, keyed by
    (US date, opponent code): the team we picked, its probability, right?"""
    import espn_nba
    out = {}
    if _db is None:
        return out
    try:
        rows = _db.execute(
            "SELECT home_team_id, away_team_id, home_win_prob, away_win_prob, correct, game_time_utc, pregame_logged_at "
            "FROM predictions WHERE league='nba' AND (home_team_id=? OR away_team_id=?) AND game_time_utc >= ?",
            (team_id, team_id, season_start)).fetchall()
    except Exception:
        return out
    for hid, aid, hp, ap, correct, when, logged in rows:
        if not logged or hp is None:
            continue
        opp_id = aid if hid == team_id else hid
        picked = hid if (hp or 0) >= (ap or 0) else aid
        out[(espn_nba.us_date(when), nba_tricode(opp_id))] = {
            "pick": nba_tricode(picked), "p": round(100 * max(hp or 0, ap or 0)),
            "right": None if correct is None else bool(correct)}
    return out


def _nba_team_context(team_id: int) -> dict:
    """The redesigned team page (NBA team page plan G1-G4): NBA.com stats
    (fetched in parallel, cached three hours), ESPN standings, schedule,
    scoreboards and injuries, and ours (Elo, simulation, picks, history).
    Each section reports ready / building / unavailable."""
    from concurrent.futures import ThreadPoolExecutor

    import espn_nba
    import espn_nba_league as league
    import nba_season_sim
    import nba_team_stats as stats
    import nba_team_view as view

    t = nba_team(team_id)
    code = t["tricode"]
    season = current_nba_season()
    with ThreadPoolExecutor(max_workers=7) as pool:
        jobs = {"league": pool.submit(stats.league_team_stats, season), "players": pool.submit(stats.player_stats, team_id, season),
                "clutch": pool.submit(stats.clutch, team_id, season), "shots": pool.submit(stats.shots, team_id, season),
                "splits": pool.submit(stats.splits, team_id, season), "roster": pool.submit(stats.roster, team_id, season),
                "details": pool.submit(stats.details, team_id)}
        table = league.standings() or {}
        got = {k: f.result() for k, f in jobs.items()}
    row = next((r for rs in table.values() for r in rs if r["code"] == code), {})
    schedule = league.team_schedule(row["espn_id"]) if row.get("espn_id") else None
    injuries = (league.injuries(block=False) or {}).get(code) or []

    # Scoreboards of the dates played (shared by all teams; never block the page)
    boards, missing = {}, 0
    for g in schedule or []:
        if code in (g["home"], g["away"]) and g["state"] == "post":
            date = espn_nba.us_date(g["date"])
            if date not in boards:
                boards[date] = espn_nba.scoreboard(date, block=False)
                missing += boards[date] is None
    conf_of = {x["tricode"]: x["conference"] for x in NBA_TEAMS.values()}
    season_start = f"{season[:4]}-10-01"
    picks = _team_picks(team_id, season_start)
    log_rows = view.game_log(schedule, code, {d: b or [] for d, b in boards.items()}, picks, conf_of)

    code_to_id = {x["tricode"]: tid for tid, x in NBA_TEAMS.items()}

    def predict(home_code, away_code):
        try:
            return _model.predict_pregame(code_to_id[home_code], code_to_id[away_code])["home_win_prob"] if _model else None
        except Exception:
            return None
    espn_faces = league.team_headshots(row["espn_id"]) if row.get("espn_id") else {}

    def headshot(pid, name):
        # ESPN first: NBA.com's image CDN refuses some clients (seen with headless Chrome)
        return espn_faces.get(league.name_key(name)) or stats.headshot(pid)
    lines = view.player_lines(got["players"], got["clutch"], got["roster"], injuries, headshot)
    team_gp = (row.get("wins") or 0) + (row.get("losses") or 0)
    zone_rows, zones_by_player = view.zones(got["shots"], lines)
    elo = _model.get_elo(team_id) if _model else 1500.0
    power = sorted(NBA_TEAM_IDS, key=lambda tid: -(_model.get_elo(tid) if _model else 1500.0)).index(team_id) + 1
    sim = (nba_season_sim.latest() or {}).get("teams", {}).get(code)
    conf, near = view.neighbours(table, code)
    history = []
    try:
        history = get_team_seasons(team_id)
    except (HistoricalNBADataUnavailableError, sqlite3.Error) as exc:
        log.error("NBA historical team data unavailable for %s: %s", team_id, exc)
    decided = [p for p in picks.values() if p["right"] is not None]
    status = {
        "stats": "ready" if got["league"] else "unavailable",
        "players": "ready" if got["players"] else "unavailable",
        "shots": "ready" if got["shots"] else "unavailable",
        "games": "ready" if schedule else "unavailable",
        "quarters": "ready" if not missing else "building",
        "facts": "ready" if got["details"] else "unavailable",
    }
    return {
        "team": {**t, "team_id": team_id, "code": code, "elo": round(elo), "power": power},
        "row": row, "conf": conf, "neighbours": near, "sim": sim,
        "tiles": view.tiles(got["league"], team_id), "lines": lines,
        "mvp": view.mvp_race(lines, team_gp), "awards": view.awards(lines, zones_by_player, team_gp),
        "zones": zone_rows, "shot_points": view.shot_points(got["shots"]),
        "shot_players": [{"id": p["id"], "name": p["name"]} for p in lines],
        "log": log_rows, "upcoming": view.upcoming(schedule, code, predict),
        "quarters": view.quarter_profile(log_rows), "states": view.game_states(log_rows),
        "splits": view.our_splits(log_rows, got["splits"]),
        "roster": got["roster"] or {}, "details": got["details"] or {}, "injuries": injuries,
        "history": view.history_chart(history, row), "picks_record": {"right": sum(1 for p in decided if p["right"]), "called": len(decided)},
        "status": status, "missing_boards": missing,
        "code_ids": {x["tricode"]: tid for tid, x in NBA_TEAMS.items()},
    }


@router.get("/team/{team_id}", response_class=HTMLResponse)
async def nba_team_profile(request: Request, team_id: int):
    """/nba/team/{team_id} — the team page (NBA team page plan)."""
    if team_id not in NBA_TEAM_IDS:
        raise HTTPException(status_code=404, detail="NBA team not found")
    ctx = await run_in_threadpool(_nba_team_context, team_id)
    t = ctx["team"]
    return templates.TemplateResponse(
        request=request,
        name="nba_team.html",
        context={**ctx, "sport": "nba", "topbar_title": f"{t.get('city', '')} {t.get('name', '')}", "live_count": 0,
                 "title": f"{t.get('tricode', '')} · NBA"},
    )


def _player_experience(
    seasons: list[dict], history_available: bool
) -> dict[str, object]:
    played = set()
    if history_available:
        for row in seasons:
            season = str(row.get("SEASON_ID") or "")
            try:
                games = float(row.get("GP") or 0)
            except (TypeError, ValueError):
                continue
            if re.fullmatch(r"\d{4}-\d{2}", season) and games > 0:
                played.add(season)

    count = len(played)
    tiers = (
        (1, "Rookie", "rookie"),
        (3, "Early Career", "early"),
        (7, "Established", "established"),
        (11, "Veteran", "veteran"),
        (15, "Long-Tenured", "long"),
        (float("inf"), "Career Veteran", "career"),
    )
    tier = next((label, key) for maximum, label, key in tiers if count <= maximum)
    return {
        "available": history_available and count > 0,
        "seasons_played": count,
        "label": tier[0] if count else None,
        "key": tier[1] if count else None,
    }


def _player_honors(
    awards: list[dict],
    awards_available: bool,
    team_timeline: list[dict] | None = None,
) -> dict[str, object]:
    counted: dict[str, set[str]] = {"championships": set(), "mvps": set()}
    championship_teams: dict[str, dict] = {}
    timeline_by_season = {
        row["season"]: row["teams"] for row in (team_timeline or [])
    }
    for award in awards:
        description = str(award.get("DESCRIPTION") or "").strip().casefold()
        season = str(award.get("SEASON") or "").strip()
        if not season:
            continue
        if description == "nba champion":
            counted["championships"].add(season)
            try:
                team_id = int(award.get("TEAM_ID") or 0)
            except (TypeError, ValueError):
                team_id = 0
            team_id = team_id if team_id in NBA_TEAM_IDS else None
            award_team_name = str(award.get("TEAM") or "").strip()
            normalized_award_team = " ".join(award_team_name.casefold().split())
            if not team_id and normalized_award_team:
                for candidate_id, candidate in NBA_TEAMS.items():
                    candidate_name = " ".join(
                        f"{candidate.get('city', '')} {candidate.get('name', '')}"
                        .casefold()
                        .split()
                    )
                    if normalized_award_team == candidate_name:
                        team_id = candidate_id
                        break
            if not team_id:
                season_teams = timeline_by_season.get(season, [])
                if len(season_teams) == 1:
                    team_id = season_teams[0]["team_id"]
            team = nba_team(team_id) if team_id else {}
            entry = {
                "season": season,
                "team_id": team_id,
                "team_name": (
                    f"{team.get('city', '')} {team.get('name', '')}".strip()
                    if team
                    else award_team_name
                ),
                "tricode": team.get("tricode") or "",
            }
            existing = championship_teams.get(season)
            if not existing or (not existing["team_id"] and team_id):
                championship_teams[season] = entry
        elif description == "nba most valuable player":
            counted["mvps"].add(season)
    return {
        "available": awards_available,
        "championships": len(counted["championships"]),
        "championship_seasons": [
            championship_teams[season]
            for season in sorted(counted["championships"])
        ],
        "mvps": len(counted["mvps"]),
    }


def _player_team_timeline(
    career_seasons: list[dict], historical_teams: list[dict]
) -> dict[str, object]:
    by_season_team: dict[tuple[str, int], dict] = {}
    for row in [*historical_teams, *career_seasons]:
        season = str(row.get("SEASON_ID") or row.get("season_year") or "")
        abbreviation = str(
            row.get("TEAM_ABBREVIATION") or row.get("team_abbreviation") or ""
        ).upper()
        if not re.fullmatch(r"\d{4}-\d{2}", season) or abbreviation in ("", "TOT"):
            continue
        try:
            team_id = int(row.get("TEAM_ID") or row.get("team_id") or 0)
            games = float(row.get("GP") or row.get("games_played") or 0)
        except (TypeError, ValueError):
            continue
        if team_id not in NBA_TEAM_IDS or games <= 0:
            continue
        team = nba_team(team_id)
        by_season_team[(season, team_id)] = {
            "season": season,
            "team_id": team_id,
            "tricode": team.get("tricode") or abbreviation,
            "name": f"{team.get('city', '')} {team.get('name', '')}".strip(),
            "primary": team.get("primary", "#6b7280"),
        }

    grouped: dict[str, list[dict]] = {}
    for row in sorted(
        by_season_team.values(), key=lambda item: (item["season"], item["team_id"])
    ):
        grouped.setdefault(row["season"], []).append(
            {key: value for key, value in row.items() if key != "season"}
        )
    seasons = [
        {"season": season, "teams": teams}
        for season, teams in sorted(grouped.items())
    ]
    return {
        "seasons": seasons,
        "team_ids": {row["team_id"] for row in by_season_team.values()},
    }


def _has_one_franchise_career(
    timeline: dict[str, object], experience: dict[str, object]
) -> bool:
    return (
        bool(experience.get("available"))
        and int(experience.get("seasons_played") or 0) >= 3
        and len(timeline.get("team_ids", set())) == 1
    )


def _nba_player_context(player_id: int) -> dict:
    """The redesigned player page (NBA player page plan P1-P4): NBA.com
    player and league stats (cached three hours), ESPN headshot, injuries
    and schedule, our pick and team MVP index, and the local history to
    2024-25 (single-game highs, shot types)."""
    import espn_nba_league as league
    import nba_player_stats as pstats
    import nba_player_view as pview
    import nba_team_stats as tstats
    import nba_team_view as tview
    from concurrent.futures import ThreadPoolExecutor

    season = current_nba_season()
    with ThreadPoolExecutor(max_workers=4) as pool:
        f_profile = pool.submit(get_player_profile, player_id)
        f_bundle = pool.submit(pstats.bundle, player_id, season)
        f_league = pool.submit(pstats.league_players, season)
        f_track = pool.submit(pstats.league_tracking, season)
        profile, bundle, players, tracking = f_profile.result(), f_bundle.result(), f_league.result(), f_track.result()
    info = dict(profile.get("info") or {})
    try:
        team_id = int(info.get("TEAM_ID"))
    except (TypeError, ValueError):
        team_id = None
    team = nba_team(team_id) if team_id in NBA_TEAM_IDS else {}
    code = team.get("tricode")
    name = info.get("DISPLAY_FIRST_LAST") or f"Player {player_id}"

    table = league.standings() or {}
    row = next((r for rs in table.values() for r in rs if r["code"] == code), {}) if code else {}
    faces = league.team_headshots(row["espn_id"]) if row.get("espn_id") else {}
    headshot = faces.get(league.name_key(name)) or tstats.headshot(player_id)
    injury = next((i for i in (league.injuries(block=False) or {}).get(code, []) if league.name_key(i.get("name")) == league.name_key(name)), None)
    schedule = league.team_schedule(row["espn_id"]) if row.get("espn_id") else None

    try:
        born = datetime.fromisoformat(str(info.get("BIRTHDATE"))[:10])
        today = datetime.now()
        age = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    except ValueError:
        age = None

    log_view = pview.game_log((bundle.get("gamelog") or {}).get("rows"))
    me_line = [{"id": player_id, "name": name, "headshot": headshot}]
    zone_rows, _ = tview.zones(bundle.get("shots"), me_line)
    next_game = None
    nxt = ((bundle.get("profile") or {}).get("NextGame") or [None])[0]
    if nxt and team_id:
        home = nxt.get("LOCATION") == "H"
        opp_id = nxt.get("VS_TEAM_ID")
        p = None
        try:
            if _model:
                hp = _model.predict_pregame(team_id if home else opp_id, opp_id if home else team_id)["home_win_prob"]
                p = round(100 * (hp if home else 1 - hp))
        except Exception:
            p = None
        next_game = {"opp": nxt.get("VS_TEAM_ABBREVIATION"), "opp_id": opp_id, "home": home,
                     "date": f"{(nxt.get('GAME_DATE') or '').title()} · {nxt.get('GAME_TIME') or ''} ET", "p": p}

    team_rank = None
    if team_id:
        try:
            lines = tview.player_lines(tstats.player_stats(team_id, season), tstats.clutch(team_id, season),
                                       tstats.roster(team_id, season), [], lambda pid, n: "")
            team_gp = (row.get("wins") or 0) + (row.get("losses") or 0)
            race = tview.mvp_race(lines, team_gp, top=99)
            team_rank = next(({"rank": i + 1, "of": len(race), "mvp": r["mvp"]} for i, r in enumerate(race) if r["id"] == player_id), None)
        except Exception:
            log.exception("Team MVP rank failed for %s", player_id)

    historical = {"career_highs": []}
    try:
        historical = get_player_history(player_id)
    except (HistoricalNBADataUnavailableError, sqlite3.Error) as exc:
        log.error("NBA player history unavailable for %s: %s", player_id, exc)
    shot_profile = {}
    try:
        shot_profile = get_player_shot_profile(player_id)
    except (HistoricalNBADataUnavailableError, sqlite3.Error) as exc:
        log.error("NBA player shot history unavailable for %s: %s", player_id, exc)

    me = (players or {}).get(str(player_id)) or {}
    status = {"shots": "ready" if bundle.get("shots") else "unavailable",
              "league": "ready" if players else "unavailable", "tracking": "ready" if tracking else "unavailable",
              "log": "ready" if bundle.get("gamelog") else "unavailable", "career": "ready" if bundle.get("profile") else "unavailable"}
    return {
        "player_id": player_id, "name": name, "info": info, "team": team, "team_id": team_id, "code": code,
        "headshot": headshot, "age": age, "injury": injury, "flag": _flag_img(str(info.get("COUNTRY") or "")),
        "season_line": {"pts": me.get("PTS"), "reb": me.get("REB"), "ast": me.get("AST"), "gp": me.get("GP"), "min": me.get("MIN")},
        "tiles": pview.rank_tiles(players, player_id), "dna": pview.dna(players, player_id),
        "tracking": pview.tracking_cards(tracking, players, player_id), "shooting": pview.shooting(bundle.get("shooting")),
        "zones": zone_rows, "shot_points": tview.shot_points(bundle.get("shots")), "shot_players": [],
        "log": log_view, "form": pview.form(bundle.get("lastn")), "splits": pview.splits(bundle.get("splits"), bundle.get("clutch")),
        "with_without": pview.with_without(log_view["games"], schedule, code) if code else None,
        "big_nights": pview.big_nights(log_view["games"]),
        "career": pview.career(bundle.get("profile"), nba_primary_colour), "honours": pview.honours(profile.get("awards")),
        "next_game": next_game, "team_rank": team_rank,
        "local_highs": historical.get("career_highs") or [], "shot_profile": shot_profile,
        "historical_season_cutoff": HISTORICAL_SEASON_CUTOFF, "status": status,
        "code_ids": {x["tricode"]: tid for tid, x in NBA_TEAMS.items()},
        "unavailable": not info and not bundle.get("gamelog"),
    }


@router.get("/player/{player_id}", response_class=HTMLResponse)
async def nba_player_profile(request: Request, player_id: int):
    """/nba/player/{id} — the player page (NBA player page plan)."""
    if player_id <= 0:
        raise HTTPException(status_code=404, detail="NBA player not found")
    ctx = await run_in_threadpool(_nba_player_context, player_id)
    return templates.TemplateResponse(
        request=request, name="nba_player.html",
        context={**ctx, "sport": "nba", "topbar_title": ctx["name"], "live_count": 0, "title": f"{ctx['name']} · NBA"},
    )


# ─────────────────────────────────────────────────────────────────────────────
# API / POLL ROUTES
# ─────────────────────────────────────────────────────────────────────────────

@router.get("/live/{game_id}")
async def nba_live_poll(game_id: str, game_date: str = ""):
    """
    /nba/live/{game_id} — live poll endpoint.
    Called by Chart.js every 20 seconds from nba_match.html.

    Returns:
        {
            "home_score":     int,
            "away_score":     int,
            "status":         "pre" | "live" | "final",
            "status_text":    str,
            "period":         int,
            "clock":          str,
            "home_win_prob":  float,
            "away_win_prob":  float,
            "elo_prior_weight": float,
            "confidence":     str,
            "possession":     float,
            "home_in_bonus":  int,
            "away_in_bonus":  int,
            "source":         str,
        }
    """
    game = await run_in_threadpool(get_live_game, game_id, game_date)
    if not game:
        return JSONResponse({"error": "game not found"}, status_code=404)

    ht_id = game.get("home_team_id")
    at_id = game.get("away_team_id")

    # Live-network inputs on its training definitions: feature Elo (not the
    # displayed pregame Elo) and the true playoff flag (plan P6.5).
    inputs = (_model.live_inputs(game_id, ht_id, at_id) if _model else
              {"home_elo": 1500.0, "away_elo": 1500.0, "is_playoffs": 0,
               "fallback_flags": {"feature_elo_unavailable": True}})

    status = game.get("status", "pre")

    # Before tip-off there is no game state: period=0 and an empty clock would
    # be read as "Q1, 0:00 left in the quarter". Use the Elo pregame prob instead.
    snapshot = {}
    if status != "pre":
        snapshot = build_live_snapshot(
            game_id,
            home_elo=inputs["home_elo"],
            away_elo=inputs["away_elo"],
            is_playoffs=inputs["is_playoffs"],
        )

    # Run inference
    if snapshot and _model and _model.loaded:
        pred = _model.predict_live(snapshot)
    else:
        # Fallback: Elo-only pregame prob
        pred = _model.predict_pregame(ht_id, at_id) if _model else {
            "home_win_prob": 0.5, "away_win_prob": 0.5,
            "elo_prior_weight": 1.0, "confidence": "low", "source": "fallback",
        }
    if snapshot and pred.get("feature_vector"):
        pred_log.record_live_feature_provenance(
            game_id,
            pred.get("feature_cols", []),
            pred["feature_vector"],
            NBA_LIVE_MODEL_VERSION,
            game_status=status,
            fallback_flags={**(snapshot.get("fallback_flags") or {}),
                            **inputs["fallback_flags"]},
        )

    home_score = game.get("home_score", 0)
    away_score = game.get("away_score", 0)
    game_status = game.get("status", "pre")

    # When a game goes final, fill in the result
    if game_status == "final":
        if pred_log.log_result(game_id, home_score, away_score, ht_id):
            try:
                _refresh_nba_elo()
            except Exception:
                log.exception("NBA Elo result update failed after live result logging")

    return JSONResponse({
        # Scoreboard state
        "home_score":       home_score,
        "away_score":       away_score,
        "status":           game_status,
        "status_text":      game.get("status_text", ""),
        "period":           game.get("period", 0),
        "clock":            game.get("clock", ""),
        # Model output
        "home_win_prob":    pred.get("home_win_prob", 0.5),
        "away_win_prob":    pred.get("away_win_prob", 0.5),
        "elo_prior_weight": pred.get("elo_prior_weight", 1.0),
        "confidence":       pred.get("confidence", "low"),
        # Game state features (for UI indicators)
        "possession":       snapshot.get("possession", 0.5) if snapshot else 0.5,
        "home_in_bonus":    snapshot.get("home_in_bonus", 0) if snapshot else 0,
        "away_in_bonus":    snapshot.get("away_in_bonus", 0) if snapshot else 0,
        "source":           pred.get("source", "unknown"),
        # Seconds since tip-off — x-axis position for the chart (0 before tip)
        "elapsed_sec":      (_elapsed(game.get("period") or 1, _parse_clock(game.get("clock", "")))
                             if game_status != "pre" else 0),
    })


@router.get("/curve/{game_id}")
async def nba_curve(game_id: str, game_date: str = ""):
    """
    /nba/curve/{game_id} — full win-probability history for the chart.
    Called once when nba_match.html loads (and once more at the final buzzer),
    so a game opened mid-way shows how it got there, not an empty chart.

    One point per play (thinned to one per 10 s between scoring plays; NBA
    match plan M2), plus a tip-off point at the pregame Elo prob.
    Returns: {"points": [{"t", "hp", "hs", "as", "period", "clock", "desc"}]}
    """
    game = await run_in_threadpool(get_live_game, game_id, game_date)
    if not game:
        return JSONResponse({"error": "game not found"}, status_code=404)

    ht_id = game.get("home_team_id")
    at_id = game.get("away_team_id")
    pre   = (_model.predict_pregame(ht_id, at_id) if _model
             else {"home_win_prob": 0.5, "home_elo": 1500.0, "away_elo": 1500.0})

    points = [{"t": 0, "hp": pre["home_win_prob"], "hs": 0, "as": 0,
               "period": 1, "clock": "12:00", "desc": "Tip-off (pregame Elo)"}]

    if game.get("status") == "pre":
        return JSONResponse({"points": points})

    inputs = (_model.live_inputs(game_id, ht_id, at_id) if _model else
              {"home_elo": 1500.0, "away_elo": 1500.0, "is_playoffs": 0})
    series = build_snapshot_series(
        game_id, ht_id,
        home_elo=inputs["home_elo"], away_elo=inputs["away_elo"],
        is_playoffs=inputs["is_playoffs"],
        game=game,
        every_event=True,
    )
    if series and _model and _model.loaded:
        preds = _model.predict_live_batch([s["snapshot"] for s in series])
        for s, p in zip(series, preds):
            points.append({
                "t":      round(s["elapsed_sec"], 1),
                "hp":     p["home_win_prob"],
                "hs":     s["home_score"],
                "as":     s["away_score"],
                "period": s["period"],
                "clock":  s["clock"],
                "desc":   s["description"],
                "sc":     bool(s.get("scoring")),
            })
    elif game.get("status") == "final":
        home_won = game.get("home_score", 0) > game.get("away_score", 0)
        points.append({
            "t": 2880,
            "hp": 1.0 if home_won else 0.0,
            "hs": game.get("home_score", 0),
            "as": game.get("away_score", 0),
            "period": 4,
            "clock": "0:00",
            "desc": "Final result · play-by-play unavailable",
        })

    return JSONResponse({"points": points})


@router.get("/debug")
async def nba_debug(request: Request):
    """
    /nba/debug — model health + cache stats.
    Not linked in the UI, useful during development.
    """
    require_admin(request)
    return JSONResponse({
        "model":  _model.info() if _model else {"loaded": False},
        "cache":  cache_stats(),
    })
