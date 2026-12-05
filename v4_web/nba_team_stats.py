"""NBA.com stats for the team page (NBA team page plan G1, 2026-12-05).

One call per team (or per league) to stats.nba.com through nba_api, each
answering in under a second (checked 2026-12-05). Cached with the shared
stale-while-refresh cache; results are plain JSON (lists of dicts).

  league_team_stats   per-game team stats with league ranks: Base,
                      Opponent and Advanced (3 calls for all 30 teams)
  player_stats        the team's players, per game, plus totals
  clutch              the NBA's clutch stats (last 5 minutes, within 5)
  shots               every shot (LOC_X/LOC_Y, zone, made) and league
                      averages per zone
  splits              home/road, wins/losses, month, days of rest
  roster              players (number, position, height, age, school) and
                      coaching staff
  details             franchise facts: founded, arena, owner, coach,
                      titles, Hall of Famers, retired numbers

NBA.com's stats service often blocks cloud servers; it works from the
owner's machine. Every function returns None on failure, so the page can
label the section instead of failing.
"""

from __future__ import annotations

import json

from espn_players import _cached_parsed

TTL = 3 * 3600
TIMEOUT = 30


def _records(df) -> list[dict]:
    return json.loads(df.to_json(orient="records"))


def _season() -> str:
    from nba_api_client import current_nba_season
    return current_nba_season()


def _call(key: str, produce, ttl: int = TTL, block: bool = True):
    try:
        return _cached_parsed(f"nba:stats:{key}", ttl, lambda _fetch: produce(), None, block=block)
    except Exception as exc:
        print(f"[nba stats] {key} failed: {exc!r}")
        return None


def league_team_stats(season: str | None = None, block: bool = True) -> dict | None:
    """{team_id: {stat: value, stat_RANK: rank}} merged from Base, Opponent
    and Advanced per-game team stats (all 30 teams)."""
    season = season or _season()

    def produce():
        from nba_api.stats.endpoints import leaguedashteamstats
        merged: dict[str, dict] = {}
        for measure in ("Base", "Opponent", "Advanced"):
            df = leaguedashteamstats.LeagueDashTeamStats(season=season, measure_type_detailed_defense=measure,
                                                         per_mode_detailed="PerGame", timeout=TIMEOUT).get_data_frames()[0]
            for row in _records(df):
                merged.setdefault(str(row["TEAM_ID"]), {}).update(row)
        return {"teams": merged}
    data = _call(f"league:{season}", produce, block=block)
    return data["teams"] if data else None


def player_stats(team_id: int, season: str | None = None, block: bool = True) -> list[dict] | None:
    season = season or _season()

    def produce():
        from nba_api.stats.endpoints import leaguedashplayerstats
        df = leaguedashplayerstats.LeagueDashPlayerStats(season=season, team_id_nullable=team_id,
                                                         per_mode_detailed="PerGame", timeout=TIMEOUT).get_data_frames()[0]
        return {"rows": _records(df)}
    data = _call(f"players:{team_id}:{season}", produce, block=block)
    return data["rows"] if data else None


def clutch(team_id: int, season: str | None = None, block: bool = True) -> list[dict] | None:
    """Season totals in clutch time (NBA definition: last five minutes of
    the fourth quarter or overtime, score within five)."""
    season = season or _season()

    def produce():
        from nba_api.stats.endpoints import leaguedashplayerclutch
        df = leaguedashplayerclutch.LeagueDashPlayerClutch(season=season, team_id_nullable=team_id,
                                                           per_mode_detailed="Totals", timeout=TIMEOUT).get_data_frames()[0]
        return {"rows": _records(df)}
    data = _call(f"clutch:{team_id}:{season}", produce, block=block)
    return data["rows"] if data else None


def shots(team_id: int, season: str | None = None, block: bool = True) -> dict | None:
    """{"shots": [...], "league": [...zone averages...]}."""
    season = season or _season()

    def produce():
        from nba_api.stats.endpoints import shotchartdetail
        frames = shotchartdetail.ShotChartDetail(team_id=team_id, player_id=0, season_nullable=season,
                                                 context_measure_simple="FGA", timeout=TIMEOUT).get_data_frames()
        keep = ("PLAYER_ID", "PLAYER_NAME", "LOC_X", "LOC_Y", "SHOT_MADE_FLAG", "SHOT_ZONE_BASIC", "SHOT_ZONE_AREA",
                "SHOT_TYPE", "PERIOD", "GAME_DATE", "ACTION_TYPE")
        shot_rows = [{k: r.get(k) for k in keep} for r in _records(frames[0])]
        return {"shots": shot_rows, "league": _records(frames[1]) if len(frames) > 1 else []}
    return _call(f"shots:{team_id}:{season}", produce, block=block)


def splits(team_id: int, season: str | None = None, block: bool = True) -> list[dict] | None:
    season = season or _season()

    def produce():
        from nba_api.stats.endpoints import teamdashboardbygeneralsplits
        frames = teamdashboardbygeneralsplits.TeamDashboardByGeneralSplits(team_id=team_id, season=season,
                                                                           timeout=TIMEOUT).get_data_frames()
        rows = []
        for df in frames:
            for r in _records(df):
                rows.append({k: r.get(k) for k in ("GROUP_SET", "GROUP_VALUE", "GP", "W", "L", "W_PCT", "PTS", "PLUS_MINUS")})
        return {"rows": rows}
    data = _call(f"splits:{team_id}:{season}", produce, block=block)
    return data["rows"] if data else None


def roster(team_id: int, season: str | None = None, block: bool = True) -> dict | None:
    season = season or _season()

    def produce():
        from nba_api.stats.endpoints import commonteamroster
        frames = commonteamroster.CommonTeamRoster(team_id=team_id, season=season, timeout=TIMEOUT).get_data_frames()
        return {"players": _records(frames[0]), "coaches": _records(frames[1]) if len(frames) > 1 else []}
    return _call(f"roster:{team_id}:{season}", produce, ttl=12 * 3600, block=block)


def details(team_id: int, block: bool = True) -> dict | None:
    def produce():
        from nba_api.stats.endpoints import teamdetails
        return teamdetails.TeamDetails(team_id=team_id, timeout=TIMEOUT).get_normalized_dict()
    return _call(f"details:{team_id}", produce, ttl=7 * 24 * 3600, block=block)


def headshot(player_id) -> str:
    return f"https://cdn.nba.com/headshots/nba/latest/260x190/{player_id}.png"
