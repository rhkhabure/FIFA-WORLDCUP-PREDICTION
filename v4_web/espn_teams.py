"""ESPN club data for the football team page (team page plan T1).

Public site API, no key, cached with the player page's stale-while-refresh
cache (espn_players._cached_parsed):

  team       site/v2/sports/soccer/{slug}/teams/{id}               24 h
  standings  apis/v2/sports/soccer/{slug}/standings                 30 min
  results    site/v2/sports/soccer/{slug}/teams/{id}/schedule       30 min
  fixtures   site/v2/sports/soccer/{slug}/teams/{id}/schedule?fixture=true  1 h

These replace football-data.org on the team page (slow under its 10
requests/minute limit, which the live app shares); football-data stays as a
fallback in main.py.
"""

from __future__ import annotations

from espn_players import SITE, ShapeError, _cached_parsed, _logo, _num, _slug

STANDINGS = "https://site.api.espn.com/apis/v2/sports/soccer/{slug}/standings"
TTL = {"team": 24 * 60 * 60, "standings": 30 * 60, "results": 30 * 60, "fixtures": 60 * 60}


def _stat_values(stats: list[dict]) -> dict:
    return {s.get("name"): (s.get("value") if s.get("value") is not None else _num(s.get("displayValue")))
            for s in stats or [] if s.get("name")}


# ── Team ────────────────────────────────────────────────────────────────────

def parse_team(payload: dict) -> dict:
    team = payload.get("team")
    if not team or not team.get("id"):
        raise ShapeError("team")
    record = {}
    for item in (team.get("record") or {}).get("items") or []:
        if item.get("type") == "total":
            record = _stat_values(item.get("stats"))
            record["summary"] = item.get("summary")
    colour = team.get("color")
    return {"id": str(team["id"]), "name": team.get("displayName") or "", "short": team.get("shortDisplayName") or "",
            "abbr": team.get("abbreviation") or "", "logo": _logo(team),
            "colour": f"#{colour}" if colour and not colour.startswith("#") else colour,
            "standing": team.get("standingSummary"), "record": record}


def team_info(team_id: str, league: str, fetch=None, block: bool = True) -> dict | None:
    slug = _slug(league)
    return _cached_parsed(f"team:{slug}:{team_id}", TTL["team"],
                          lambda f: parse_team(f(f"{SITE}/{slug}/teams/{team_id}")), fetch, block=block)


# ── Standings ───────────────────────────────────────────────────────────────

def parse_standings(payload: dict) -> dict:
    try:
        group = payload["children"][0]
        entries = group["standings"]["entries"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ShapeError("standings") from exc
    rows = []
    for entry in entries:
        team = entry.get("team") or {}
        stats = _stat_values(entry.get("stats"))
        note = entry.get("note") or {}
        rows.append({
            "position": int(stats.get("rank") or 0), "team_id": str(team.get("id") or ""),
            "team_name": team.get("displayName") or "", "short": team.get("shortDisplayName") or "",
            "crest": _logo(team), "played": int(stats.get("gamesPlayed") or 0),
            "won": int(stats.get("wins") or 0), "drawn": int(stats.get("ties") or 0),
            "lost": int(stats.get("losses") or 0), "goals_for": int(stats.get("pointsFor") or 0),
            "goals_against": int(stats.get("pointsAgainst") or 0),
            "goal_difference": int(stats.get("pointDifferential") or 0), "points": int(stats.get("points") or 0),
            "zone": note.get("description"), "zone_colour": note.get("color"),
        })
    if not rows:
        raise ShapeError("no standings rows")
    rows.sort(key=lambda r: r["position"] or 99)
    season = (group.get("standings") or {}).get("season")
    return {"rows": rows, "season": int(season) if season else None, "name": group.get("name")}


def standings(league: str, fetch=None, block: bool = True) -> dict | None:
    slug = _slug(league)
    return _cached_parsed(f"standings:{slug}", TTL["standings"],
                          lambda f: parse_standings(f(STANDINGS.format(slug=slug))), fetch, block=block)


# ── Schedule ────────────────────────────────────────────────────────────────

def _score(competitor: dict):
    score = competitor.get("score")
    if isinstance(score, dict):
        score = score.get("displayValue", score.get("value"))
    return _num(score)


def parse_schedule_events(payload: dict, team_id: str, slug: str) -> list[dict]:
    """League matches from a team schedule, oldest first, from the club's
    side: opponent, venue, score and status."""
    if "events" not in payload:
        raise ShapeError("schedule")
    out = []
    for event in payload.get("events") or []:
        league = (event.get("league") or {}).get("slug")
        if league not in (None, slug):
            continue
        competition = (event.get("competitions") or [{}])[0]
        sides = {c.get("homeAway"): c for c in competition.get("competitors") or []}
        home, away = sides.get("home") or {}, sides.get("away") or {}
        if str((home.get("team") or {}).get("id")) == str(team_id):
            us, them, venue = home, away, "H"
        elif str((away.get("team") or {}).get("id")) == str(team_id):
            us, them, venue = away, home, "A"
        else:
            continue
        status = (competition.get("status") or event.get("status") or {}).get("type") or {}
        gf, ga = _score(us), _score(them)
        completed = bool(status.get("completed"))
        result = None
        if completed and gf is not None and ga is not None:
            result = "W" if gf > ga else "D" if gf == ga else "L"
        opponent = them.get("team") or {}
        out.append({
            "event_id": str(event.get("id") or ""), "date": event.get("date"), "venue": venue,
            "stadium": (competition.get("venue") or {}).get("fullName"),
            "opponent": {"id": str(opponent.get("id") or ""), "name": opponent.get("displayName") or "",
                         "logo": _logo(opponent)},
            "home": (home.get("team") or {}).get("displayName") or "",
            "away": (away.get("team") or {}).get("displayName") or "",
            "goals_for": gf if completed else None, "goals_against": ga if completed else None,
            "result": result, "completed": completed, "state": status.get("state"),
        })
    out.sort(key=lambda m: m["date"] or "")
    return out


def team_results(team_id: str, league: str, fetch=None, block: bool = True) -> list[dict] | None:
    slug = _slug(league)
    data = _cached_parsed(
        f"results:{slug}:{team_id}:v2", TTL["results"],
        lambda f: {"matches": parse_schedule_events(f(f"{SITE}/{slug}/teams/{team_id}/schedule"), team_id, slug)},
        fetch, block=block)
    return data["matches"] if data else None


def team_fixtures(team_id: str, league: str, fetch=None, block: bool = True) -> list[dict] | None:
    slug = _slug(league)
    data = _cached_parsed(
        f"fixtures:{slug}:{team_id}", TTL["fixtures"],
        lambda f: {"matches": parse_schedule_events(
            f(f"{SITE}/{slug}/teams/{team_id}/schedule?fixture=true"), team_id, slug)},
        fetch, block=block)
    return [m for m in data["matches"] if not m["completed"]] if data else None
