"""Head-to-head record of two NBA teams (match page, round 6, 2026-12-04).

Past seasons come from the local historical database (games_index, every
game since 1996-97, regular season and playoffs); this season's meetings
come from ESPN's season series. Read-only and cached per team pair.
"""

from __future__ import annotations

from functools import lru_cache

import historical_nba


@lru_cache(maxsize=256)
def _history(team_a: int, team_b: int) -> tuple:
    """All past meetings of two team ids, newest first, as
    (date, season, home_id, away_id, home_pts, away_pts, playoffs)."""
    try:
        with historical_nba._read_only_connection(historical_nba.get_historical_db_path()) as conn:
            rows = conn.execute(
                "SELECT game_date, season_year, team_id_home, team_id_away, pts_home, pts_away, game_id "
                "FROM games_index WHERE (team_id_home = ? AND team_id_away = ?) OR (team_id_home = ? AND team_id_away = ?) "
                "ORDER BY game_date DESC", (team_a, team_b, team_b, team_a)).fetchall()
    except Exception:
        return ()
    return tuple((str(r[0])[:10], r[1], int(r[2]), int(r[3]), int(r[4] or 0), int(r[5] or 0), str(r[6]).startswith("004"))
                 for r in rows if r[4] is not None and r[5] is not None)


def head_to_head(home_id: int, away_id: int, home_code: str, away_code: str,
                 this_season: list[dict] | None = None, last_n: int = 10) -> dict | None:
    """Wins for each side: last ``last_n`` meetings (with a strip of who won
    each), the last five seasons and every meeting since 1996-97.
    ``this_season`` is ESPN's meetings list (finished ones are added)."""
    meetings = []
    for m in this_season or []:
        if m.get("state") == "post" and m.get("home_score") is not None:
            home = m["home"]
            meetings.append({"date": str(m.get("date") or "")[:10], "season": "this season",
                             "home": home, "away": m["away"], "home_pts": m["home_score"], "away_pts": m["away_score"],
                             "playoffs": False})
    code = {int(home_id): home_code, int(away_id): away_code}
    for date, season, h, a, hp, ap, po in _history(int(home_id), int(away_id)):
        meetings.append({"date": date, "season": season, "home": code[h], "away": code[a],
                         "home_pts": hp, "away_pts": ap, "playoffs": po})
    if not meetings:
        return None
    meetings.sort(key=lambda m: m["date"], reverse=True)
    for m in meetings:
        m["winner"] = m["home"] if m["home_pts"] > m["away_pts"] else m["away"]
        m["score"] = f"{m['away']} {m['away_pts']}–{m['home_pts']} {m['home']}"

    def tally(rows):
        return {home_code: sum(1 for r in rows if r["winner"] == home_code),
                away_code: sum(1 for r in rows if r["winner"] == away_code), "games": len(rows)}

    seasons = []
    for m in meetings:
        if m["season"] not in seasons:
            seasons.append(m["season"])
    recent_seasons = set(seasons[:5])
    last = meetings[:last_n]
    at_home = [m for m in meetings if m["home"] == home_code][:last_n]
    return {"last": tally(last), "strip": list(reversed(last)), "five_seasons": tally([m for m in meetings if m["season"] in recent_seasons]),
            "all": tally(meetings), "since": meetings[-1]["date"][:4],
            "at_venue": tally(at_home), "playoffs": tally([m for m in meetings if m["playoffs"]]),
            "latest": meetings[0]}
