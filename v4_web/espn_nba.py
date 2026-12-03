"""ESPN extras for the NBA hub (NBA hub plan N1).

NBA.com stays the source of the schedule, standings and game ids (the
prediction log, Elo updates and live model are keyed to them); ESPN adds:

  scoreboard  site/v2/sports/basketball/nba/scoreboard?dates=YYYYMMDD
              records (overall/home/road), quarter line scores, game leaders
  summary     site/v2/sports/basketball/nba/summary?event=ID
              injuries, season series, every shot with court coordinates
  leaders     site/v3/sports/basketball/nba/leaders
              league leaders (checked reliable 2026-12-03: 3/3 calls, ~1.3 s)

Cached with the player page's stale-while-refresh cache. ESPN games are
matched to NBA.com games by the two team codes and the US date.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from espn_players import ShapeError, _cached_parsed, _logo, _num

SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
LEADERS = "https://site.api.espn.com/apis/site/v3/sports/basketball/nba/leaders"
CODES = {"GS": "GSW", "NY": "NYK", "NO": "NOP", "WSH": "WAS", "UTAH": "UTA", "SA": "SAS"}
LEADER_CATEGORIES = (("pointsPerGame", "Points"), ("reboundsPerGame", "Rebounds"), ("assistsPerGame", "Assists"),
                     ("3PointsMadePerGame", "Threes"), ("blocksPerGame", "Blocks"), ("stealsPerGame", "Steals"))


def tricode(abbr: str | None) -> str:
    return CODES.get((abbr or "").upper(), (abbr or "").upper())


def us_date(utc_iso: str | None) -> str | None:
    """The US calendar date (YYYYMMDD) ESPN files an NBA game under."""
    try:
        when = datetime.fromisoformat(str(utc_iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (when.astimezone(timezone.utc) - timedelta(hours=5)).strftime("%Y%m%d")


# ── Scoreboard ──────────────────────────────────────────────────────────────

def _side(c: dict) -> dict:
    team = c.get("team") or {}
    records = {r.get("type"): r.get("summary") for r in c.get("records") or []}
    leaders = {}
    for cat in c.get("leaders") or []:
        top = (cat.get("leaders") or [{}])[0]
        athlete = top.get("athlete") or {}
        if athlete:
            leaders[cat.get("name")] = {"id": str(athlete.get("id") or ""), "name": athlete.get("displayName"),
                                        "short": athlete.get("shortName") or athlete.get("displayName"),
                                        "value": top.get("displayValue"), "headshot": athlete.get("headshot")}
    return {"id": str(team.get("id") or ""), "code": tricode(team.get("abbreviation")),
            "name": team.get("displayName") or "", "logo": _logo(team),
            "colour": f"#{team['color']}" if team.get("color") else None,
            "score": _num(c.get("score")), "record": records.get("total"), "home_record": records.get("home"),
            "road_record": records.get("road"),
            "quarters": [_num(q.get("value")) for q in c.get("linescores") or []],
            "leaders": leaders, "winner": bool(c.get("winner"))}


def parse_scoreboard(payload: dict) -> list[dict]:
    if "events" not in payload:
        raise ShapeError("nba scoreboard")
    out = []
    for event in payload.get("events") or []:
        comp = (event.get("competitions") or [{}])[0]
        sides = {c.get("homeAway"): c for c in comp.get("competitors") or []}
        if "home" not in sides or "away" not in sides:
            continue
        status = (comp.get("status") or {})
        kind = status.get("type") or {}
        headline = ((comp.get("headlines") or [{}])[0] or {}).get("shortLinkText")
        out.append({"id": str(event.get("id") or ""), "date": event.get("date"), "state": kind.get("state"),
                    "detail": kind.get("shortDetail"), "period": status.get("period"),
                    "clock": status.get("displayClock"), "home": _side(sides["home"]), "away": _side(sides["away"]),
                    "headline": headline})
    return out


def scoreboard(date: str, fetch=None, block: bool = True) -> list[dict] | None:
    """ESPN games filed under a US date (YYYYMMDD)."""
    def ttl(payload):
        games = payload.get("games") or []
        if any(g["state"] == "in" for g in games):
            return 30
        return 24 * 3600 if games and all(g["state"] == "post" for g in games) else 300
    data = _cached_parsed(f"nba:scoreboard:{date}", ttl,
                          lambda f: {"games": parse_scoreboard(f(f"{SITE}/scoreboard?dates={date}"))}, fetch, block=block)
    return data["games"] if data else None


def match(nba_game: dict, espn_games: list[dict]) -> dict | None:
    """The ESPN game for an NBA.com game (same two team codes)."""
    home = (nba_game.get("home_tricode") or nba_game.get("home_team_tricode") or "").upper()
    away = (nba_game.get("away_tricode") or nba_game.get("away_team_tricode") or "").upper()
    for g in espn_games or []:
        if g["home"]["code"] == home and g["away"]["code"] == away:
            return g
    return None


# ── Summary: injuries, season series, shots ─────────────────────────────────

def parse_summary(payload: dict) -> dict:
    if "header" not in payload:
        raise ShapeError("nba summary")
    injuries = {}
    for block in payload.get("injuries") or []:
        code = tricode((block.get("team") or {}).get("abbreviation"))
        injuries[code] = [{"name": (i.get("athlete") or {}).get("displayName"), "status": i.get("status")}
                          for i in block.get("injuries") or []]
    series = next((s.get("summary") for s in payload.get("seasonseries") or [] if s.get("summary")), None)
    shots = []
    for play in payload.get("plays") or []:
        if not play.get("shootingPlay") or not play.get("coordinate"):
            continue
        coord = play["coordinate"]
        x, y = coord.get("x"), coord.get("y")
        if x is None or y is None or x < -5 or y < -5:          # ESPN uses large negatives for free throws
            continue
        people = [p.get("athlete") or {} for p in play.get("participants") or []]
        shooter = people[0] if people else {}
        shots.append({"x": x, "y": y, "made": bool(play.get("scoringPlay")),
                      "points": play.get("scoreValue") or 0, "attempted": play.get("pointsAttempted"),
                      "athlete_id": str(shooter.get("id") or ""), "team_id": str((play.get("team") or {}).get("id") or ""),
                      "period": (play.get("period") or {}).get("number"), "clock": (play.get("clock") or {}).get("displayValue"),
                      "text": play.get("text")})
    state = (((payload.get("header") or {}).get("competitions") or [{}])[0].get("status") or {}).get("type", {}).get("state")
    return {"injuries": injuries, "series": series, "shots": shots, "state": state}


def summary(event_id: str, fetch=None, block: bool = True) -> dict | None:
    return _cached_parsed(f"nba:summary:{event_id}", lambda p: 24 * 3600 if p.get("state") == "post" else 120,
                          lambda f: parse_summary(f(f"{SITE}/summary?event={event_id}")), fetch, block=block)


# ── League leaders ──────────────────────────────────────────────────────────

def parse_leaders(payload: dict, limit: int = 5) -> list[dict]:
    try:
        cats = {c.get("name"): c for c in payload["leaders"]["categories"]}
    except (KeyError, TypeError) as exc:
        raise ShapeError("nba leaders") from exc
    out = []
    for key, label in LEADER_CATEGORIES:
        cat = cats.get(key)
        if not cat:
            continue
        rows = []
        for item in (cat.get("leaders") or [])[:limit]:
            athlete = item.get("athlete") or {}
            team = item.get("team") or athlete.get("team") or {}
            rows.append({"id": str(athlete.get("id") or ""), "name": athlete.get("displayName"),
                         "team": tricode(team.get("abbreviation")) or None, "value": item.get("displayValue"),
                         "headshot": (athlete.get("headshot") or {}).get("href") if isinstance(athlete.get("headshot"), dict) else athlete.get("headshot")})
        if rows:
            out.append({"key": key, "label": label, "rows": rows})
    if not out:
        raise ShapeError("nba leaders empty")
    return out


def leaders(fetch=None, block: bool = True) -> list[dict] | None:
    data = _cached_parsed("nba:leaders", 6 * 3600, lambda f: {"categories": parse_leaders(f(LEADERS))}, fetch, block=block)
    return data["categories"] if data else None
