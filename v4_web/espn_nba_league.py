"""League-wide NBA data from ESPN for the Teams page (NBA teams plan T1).

  standings   apis/v2/sports/basketball/nba/standings
              record, home/road, last 10, streak, conference and division
              records, points for/against, seed, games behind
  schedules   site/v2/.../teams/{espn_id}/schedule (one per team)
              every game of the season, played and to come; NBA Cup games
              carry a note ("NBA Cup - Quarterfinals")
  injuries    site/v2/.../injuries   every team's injury list

All keyed by NBA tricode. Cached with the player pages' stale-while-refresh
cache; the schedules are heavy (30 calls) and cached for six hours.
"""

from __future__ import annotations

from constants import NBA_TEAMS
from espn_nba import tricode
from espn_players import ShapeError, _cached_parsed, _num

SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
STANDINGS = "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
CODE_TO_NBA_ID = {t["tricode"]: tid for tid, t in NBA_TEAMS.items()}
STAT_KEYS = {"wins": "wins", "losses": "losses", "winPercent": "pct", "gamesBehind": "gb", "playoffSeed": "seed",
             "avgPointsFor": "ppg", "avgPointsAgainst": "oppg", "differential": "diff", "streak": "streak",
             "Home": "home", "Road": "road", "Last Ten Games": "last10", "vs. Conf.": "conf_record",
             "vs. Div.": "div_record", "pointsFor": "points_for", "pointsAgainst": "points_against"}
TEXT_KEYS = {"streak", "home", "road", "last10", "conf_record", "div_record", "gb"}


def parse_standings(payload: dict) -> dict:
    if "children" not in payload:
        raise ShapeError("nba standings")
    out = {}
    for child in payload.get("children") or []:
        conf = "East" if "East" in (child.get("name") or "") else "West"
        rows = []
        for entry in (child.get("standings") or {}).get("entries") or []:
            team = entry.get("team") or {}
            row = {"code": tricode(team.get("abbreviation")), "espn_id": str(team.get("id") or "")}
            for stat in entry.get("stats") or []:
                key = STAT_KEYS.get(stat.get("name")) or STAT_KEYS.get(stat.get("displayName"))
                if not key:
                    continue
                row[key] = (stat.get("displayValue") if key in TEXT_KEYS else _num(stat.get("value", stat.get("displayValue"))))
            row["team_id"] = CODE_TO_NBA_ID.get(row["code"])
            rows.append(row)
        rows.sort(key=lambda r: (r.get("seed") or 99))
        out[conf] = rows
    return out


def standings(fetch=None, block: bool = True) -> dict | None:
    return _cached_parsed("nba:league:standings", 900, lambda f: parse_standings(f(STANDINGS)), fetch, block=block)


def parse_team_schedule(payload: dict) -> list[dict]:
    if "events" not in payload:
        raise ShapeError("nba team schedule")
    games = []
    for ev in payload.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        sides = {c.get("homeAway"): c for c in comp.get("competitors") or []}
        if "home" not in sides or "away" not in sides:
            continue
        note = next((n.get("headline") for n in comp.get("notes") or [] if n.get("headline")), None)

        def score(c):
            s = c.get("score")
            return _num(s.get("value") if isinstance(s, dict) else s)
        state = ((comp.get("status") or {}).get("type") or {}).get("state")
        games.append({"id": str(ev.get("id") or ""), "date": ev.get("date"), "state": state,
                      "season_type": (ev.get("seasonType") or {}).get("type"),
                      "home": tricode((sides["home"].get("team") or {}).get("abbreviation")),
                      "away": tricode((sides["away"].get("team") or {}).get("abbreviation")),
                      "home_score": score(sides["home"]) if state == "post" else None,
                      "away_score": score(sides["away"]) if state == "post" else None,
                      "note": note})
    return games


def team_schedule(espn_team_id: str, fetch=None, block: bool = True) -> list[dict] | None:
    data = _cached_parsed(f"nba:league:schedule:{espn_team_id}", 6 * 3600,
                          lambda f: {"games": parse_team_schedule(f(f"{SITE}/teams/{espn_team_id}/schedule"))},
                          fetch, block=block)
    return data["games"] if data else None


def league_schedule(table: dict, fetch=None, block: bool = True) -> list[dict]:
    """Every game of the season (deduplicated), from all 30 team schedules."""
    games: dict[str, dict] = {}
    for rows in (table or {}).values():
        for row in rows:
            for g in team_schedule(row["espn_id"], fetch, block=block) or []:
                games.setdefault(g["id"], g)
    return sorted(games.values(), key=lambda g: g.get("date") or "")


def parse_injuries(payload: dict) -> dict:
    if "injuries" not in payload:
        raise ShapeError("nba injuries")
    out = {}
    names = {f"{t['city']} {t['name']}": t["tricode"] for t in NBA_TEAMS.values()}
    names["LA Clippers"] = "LAC"
    for block in payload.get("injuries") or []:
        code = names.get(block.get("displayName"))
        if not code:
            continue
        out[code] = [{"name": (i.get("athlete") or {}).get("displayName"), "status": i.get("status")}
                     for i in block.get("injuries") or []]
    return out


def injuries(fetch=None, block: bool = True) -> dict | None:
    return _cached_parsed("nba:league:injuries", 1800, lambda f: parse_injuries(f(f"{SITE}/injuries")), fetch, block=block)


def name_key(name: str | None) -> str:
    """Lower case, accents stripped (ESPN writes "Luka Doncic", NBA.com "Luka Dončić")."""
    import unicodedata
    return unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower().strip()


def parse_team_headshots(payload: dict) -> dict:
    """{lower-case player name: ESPN headshot URL} from the team roster."""
    team = payload.get("team")
    if team is None:
        raise ShapeError("nba team detail")
    def href(a):
        h = a.get("headshot")
        return h.get("href") if isinstance(h, dict) else h          # ESPN gives a dict or a bare URL
    return {name_key(a.get("displayName")): href(a) for a in team.get("athletes") or [] if href(a)}


def team_headshots(espn_team_id: str, fetch=None, block: bool = True) -> dict:
    data = _cached_parsed(f"nba:league:headshots2:{espn_team_id}", 12 * 3600,
                          lambda f: {"map": parse_team_headshots(f(f"{SITE}/teams/{espn_team_id}?enable=roster"))},
                          fetch, block=block)
    return (data or {}).get("map") or {}
