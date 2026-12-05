"""NBA.com stats for the player page (NBA player page plan P1, 2026-12-05).

League tables (all players, cached three hours, shared by every page):
  league_players   per-game Base + Advanced (TS%, usage, PIE, net rating)
  league_tracking  drives, catch-and-shoot, pull-ups, passing, speed and
                   distance, rim defence (NBA.com player tracking)
Per player (cached three hours):
  bundle           game log, profile (career/season highs, next game),
                   splits, last N games, clutch, shooting splits (distance,
                   area, assisted, assisted by), every shot
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from nba_team_stats import TIMEOUT, TTL, _call, _records, _season

TRACKING = ("Drives", "CatchShoot", "PullUpShot", "Passing", "SpeedDistance", "Defense")


def league_players(season: str | None = None, block: bool = True) -> dict | None:
    """{player_id: merged Base + Advanced per-game row}."""
    season = season or _season()

    def produce():
        from nba_api.stats.endpoints import leaguedashplayerstats
        merged: dict[str, dict] = {}
        for measure in ("Advanced", "Base"):          # Base last: its per-game counts win over Advanced's
            df = leaguedashplayerstats.LeagueDashPlayerStats(season=season, measure_type_detailed_defense=measure,
                                                             per_mode_detailed="PerGame", timeout=TIMEOUT).get_data_frames()[0]
            for row in _records(df):
                merged.setdefault(str(row["PLAYER_ID"]), {}).update(row)
        return {"players": merged}
    data = _call(f"league-players2:{season}", produce, block=block)
    return data["players"] if data else None


def league_tracking(season: str | None = None, block: bool = True) -> dict | None:
    """{player_id: {measure: row}} for the six tracking tables."""
    season = season or _season()

    def produce():
        from nba_api.stats.endpoints import leaguedashptstats
        out: dict[str, dict] = {}
        for measure in TRACKING:
            df = leaguedashptstats.LeagueDashPtStats(season=season, player_or_team="Player", pt_measure_type=measure,
                                                     per_mode_simple="PerGame", timeout=TIMEOUT).get_data_frames()[0]
            for row in _records(df):
                out.setdefault(str(row["PLAYER_ID"]), {})[measure] = row
        return {"players": out}
    data = _call(f"league-tracking:{season}", produce, block=block)
    return data["players"] if data else None


def _one(key, produce, block):
    return _call(key, produce, block=block)


def bundle(player_id: int, season: str | None = None, block: bool = True) -> dict:
    """Every per-player NBA.com call, fetched in parallel. Missing pieces
    are None so the page can label them."""
    season = season or _season()
    from nba_api.stats import endpoints as ep

    def gamelog():
        return {"rows": _records(ep.playergamelog.PlayerGameLog(player_id=player_id, season=season, timeout=TIMEOUT).get_data_frames()[0])}

    def profile():
        d = ep.playerprofilev2.PlayerProfileV2(player_id=player_id, timeout=TIMEOUT).get_normalized_dict()
        keep = ("SeasonTotalsRegularSeason", "CareerTotalsRegularSeason", "SeasonTotalsPostSeason", "CareerTotalsPostSeason",
                "SeasonHighs", "CareerHighs", "NextGame", "SeasonRankingsRegularSeason")
        return {k: d.get(k) for k in keep}

    def frames_to_groups(frames):
        rows = []
        for df in frames:
            rows += _records(df)
        return {"rows": rows}

    def splits():
        return frames_to_groups(ep.playerdashboardbygeneralsplits.PlayerDashboardByGeneralSplits(
            player_id=player_id, season=season, timeout=TIMEOUT).get_data_frames())

    def lastn():
        return frames_to_groups(ep.playerdashboardbylastngames.PlayerDashboardByLastNGames(
            player_id=player_id, season=season, timeout=TIMEOUT).get_data_frames())

    def clutch():
        return frames_to_groups(ep.playerdashboardbyclutch.PlayerDashboardByClutch(
            player_id=player_id, season=season, timeout=TIMEOUT).get_data_frames())

    def shooting():
        return ep.playerdashboardbyshootingsplits.PlayerDashboardByShootingSplits(
            player_id=player_id, season=season, timeout=TIMEOUT).get_normalized_dict()

    def shots():
        frames = ep.shotchartdetail.ShotChartDetail(team_id=0, player_id=player_id, season_nullable=season,
                                                    context_measure_simple="FGA", timeout=TIMEOUT).get_data_frames()
        keep = ("PLAYER_ID", "PLAYER_NAME", "LOC_X", "LOC_Y", "SHOT_MADE_FLAG", "SHOT_ZONE_BASIC", "SHOT_ZONE_AREA",
                "SHOT_TYPE", "PERIOD", "GAME_DATE", "ACTION_TYPE")
        return {"shots": [{k: r.get(k) for k in keep} for r in _records(frames[0])],
                "league": _records(frames[1]) if len(frames) > 1 else []}

    jobs = {"gamelog": gamelog, "profile": profile, "splits": splits, "lastn": lastn, "clutch": clutch,
            "shooting": shooting, "shots": shots}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {k: pool.submit(_one, f"player:{k}:{player_id}:{season}", fn, block) for k, fn in jobs.items()}
        return {k: f.result() for k, f in futures.items()}
