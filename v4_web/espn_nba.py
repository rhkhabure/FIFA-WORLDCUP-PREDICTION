"""ESPN extras for the NBA hub (NBA hub plan N1).

NBA.com stays the source of the schedule, standings and game ids (the
prediction log, Elo updates and live model are keyed to them); ESPN adds:

  scoreboard  site/v2/sports/basketball/nba/scoreboard?dates=YYYYMMDD
              records (overall/home/road), quarter line scores, game leaders
  summary     site/v2/sports/basketball/nba/summary?event=ID
              injuries, season series, every shot with court coordinates;
              for the match dashboard also the box score, team stats, every
              play, venue/officials, the closing moneyline, ESPN's own
              projection (kept private, for our benchmark), last five games
              and the recap headline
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


# ── Summary: the whole game (NBA hub N1, match dashboard M1) ──────────────

BOX_KEYS = {"MIN": "minutes", "PTS": "points", "FG": "fg", "3PT": "threes", "FT": "ft", "REB": "rebounds",
            "AST": "assists", "TO": "turnovers", "STL": "steals", "BLK": "blocks", "OREB": "oreb",
            "DREB": "dreb", "PF": "fouls", "+/-": "plus_minus"}
SHOT_ICON = (("dunk", "dunk"), ("layup", "layup"), ("hook", "hook"), ("jump", "jumper"), ("tip", "tip"))


def _header_teams(payload: dict) -> dict:
    comp = ((payload.get("header") or {}).get("competitions") or [{}])[0]
    out = {}
    for c in comp.get("competitors") or []:
        team = c.get("team") or {}
        records = {r.get("type"): r.get("summary") for r in c.get("record") or []}
        out[c.get("homeAway")] = {
            "id": str(team.get("id") or ""), "code": tricode(team.get("abbreviation")),
            "name": team.get("displayName") or "", "logo": _logo(team),
            "colour": f"#{team['color']}" if team.get("color") else None,
            "alt_colour": f"#{team['alternateColor']}" if team.get("alternateColor") else None,
            "score": _num(c.get("score")), "winner": bool(c.get("winner")),
            "record": records.get("total"), "home_record": records.get("home"),
            "road_record": records.get("road"),
            "quarters": [_num(q.get("displayValue")) for q in c.get("linescores") or []]}
    return out


def _box(payload: dict) -> dict:
    """Per team code: players (box-score line) and team stats."""
    box = payload.get("boxscore") or {}
    out = {}
    for block in box.get("players") or []:
        code = tricode((block.get("team") or {}).get("abbreviation"))
        stats = (block.get("statistics") or [{}])[0]
        labels = stats.get("labels") or []
        players = []
        for row in stats.get("athletes") or []:
            a = row.get("athlete") or {}
            line = dict(zip(labels, row.get("stats") or []))
            player = {"id": str(a.get("id") or ""), "name": a.get("displayName"),
                      "short": a.get("shortName") or a.get("displayName"),
                      "headshot": (a.get("headshot") or {}).get("href"), "jersey": a.get("jersey"),
                      "position": (a.get("position") or {}).get("abbreviation"),
                      "starter": bool(row.get("starter")), "dnp": bool(row.get("didNotPlay")),
                      "reason": row.get("reason") if row.get("didNotPlay") else None}
            for label, key in BOX_KEYS.items():
                value = line.get(label)
                player[key] = value if key in ("fg", "threes", "ft") else _num(value)
            players.append(player)
        out[code] = {"players": players, "stats": {}}
    for block in box.get("teams") or []:
        code = tricode((block.get("team") or {}).get("abbreviation"))
        out.setdefault(code, {"players": [], "stats": {}})["stats"] = {
            s.get("name"): s.get("displayValue") for s in block.get("statistics") or [] if s.get("name")}
    return out


def _clock(value: str | None) -> str | None:
    """ESPN shows the last minute as seconds ("45.2", "0.0"); keep tenths
    in the last minute but show the buzzer as 0:00."""
    return "0:00" if value in ("0.0", "0") else value


def _spot(value) -> float | None:
    """A court coordinate in feet, or None for ESPN's huge negative sentinel."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if -20 <= v <= 100 else None


def _plays(payload: dict, id_to_code: dict) -> list[dict]:
    wp = {w.get("playId"): w.get("homeWinPercentage") for w in payload.get("winprobability") or []}
    plays = []
    for play in payload.get("plays") or []:
        kind = ((play.get("type") or {}).get("text") or "").replace("\n", " ")
        text = play.get("text") or kind
        lower = kind.lower()
        shooting = bool(play.get("shootingPlay"))
        coord = play.get("coordinate") or {}
        plays.append({
            "id": str(play.get("id") or ""), "period": (play.get("period") or {}).get("number"),
            "clock": _clock((play.get("clock") or {}).get("displayValue")), "text": text, "type": kind,
            "team": id_to_code.get(str((play.get("team") or {}).get("id") or "")),
            "home": _num(play.get("homeScore")), "away": _num(play.get("awayScore")),
            "scoring": bool(play.get("scoringPlay")), "value": play.get("scoreValue") or 0,
            "shooting": shooting, "three": shooting and play.get("pointsAttempted") == 3,
            "free_throw": lower.startswith("free throw"),
            "shot": next((icon for word, icon in SHOT_ICON if word in lower), None) if shooting else None,
            "athletes": [str((x.get("athlete") or {}).get("id") or "") for x in play.get("participants") or []],
            "espn_wp": wp.get(play.get("id")),
            # Court replay (replay plan R1): ESPN's half-court spot in feet (None when
            # it sends its "no position" sentinel), the real-world time and the team.
            "x": _spot(coord.get("x")), "y": _spot(coord.get("y")), "wall": play.get("wallclock"),
            "team_id": str((play.get("team") or {}).get("id") or "") or None})
    return plays


def _odds(payload: dict) -> dict | None:
    """The bookmakers' closing moneyline (used only as a probability)."""
    for pick in payload.get("pickcenter") or []:
        ml = pick.get("moneyline") or {}
        home = (((ml.get("home") or {}).get("close") or {}).get("odds")) or (pick.get("homeTeamOdds") or {}).get("moneyLine")
        away = (((ml.get("away") or {}).get("close") or {}).get("odds")) or (pick.get("awayTeamOdds") or {}).get("moneyLine")
        home, away = _num(str(home).replace("+", "")) if home else None, _num(str(away).replace("+", "")) if away else None
        if home and away:
            return {"home_ml": home, "away_ml": away, "spread": pick.get("spread"), "total": pick.get("overUnder")}
    return None


def _last_five(payload: dict) -> dict:
    out = {}
    for block in payload.get("lastFiveGames") or []:
        code = tricode((block.get("team") or {}).get("abbreviation"))
        out[code] = [{"date": (e.get("gameDate") or "")[:10], "when": e.get("gameDate"), "at_vs": e.get("atVs"), "score": e.get("score"),
                      "result": e.get("gameResult"), "opponent": tricode((e.get("opponent") or {}).get("abbreviation")),
                      "opponent_logo": e.get("opponentLogo")} for e in block.get("events") or []]
    return out


def _team_leaders(payload: dict) -> dict:
    """Per team code: season leaders before tip-off (game leaders once it
    starts), one entry per player with every category they lead."""
    out = {}
    for block in payload.get("leaders") or []:
        code = tricode((block.get("team") or {}).get("abbreviation"))
        players: dict[str, dict] = {}
        for cat in block.get("leaders") or []:
            top = (cat.get("leaders") or [{}])[0]
            a = top.get("athlete") or {}
            if not a.get("id"):
                continue
            entry = players.setdefault(str(a["id"]), {
                "id": str(a["id"]), "name": a.get("displayName"), "short": a.get("shortName") or a.get("displayName"),
                "headshot": (a.get("headshot") or {}).get("href"), "jersey": a.get("jersey"),
                "position": (a.get("position") or {}).get("abbreviation"), "stats": []})
            entry["stats"].append({"label": cat.get("displayName"), "value": top.get("displayValue")})
        out[code] = list(players.values())
    return out


def _meetings(payload: dict) -> list[dict]:
    """This season's meetings of the two teams (played and to come)."""
    out = []
    for series in payload.get("seasonseries") or []:
        for ev in series.get("events") or []:
            sides = {c.get("homeAway"): c for c in ev.get("competitors") or []}
            if "home" not in sides or "away" not in sides:
                continue
            state = ev.get("statusType", {}).get("state") if isinstance(ev.get("statusType"), dict) else ev.get("status")
            out.append({"id": str(ev.get("id") or ""), "date": ev.get("date"), "state": state,
                        "home": tricode((sides["home"].get("team") or {}).get("abbreviation")),
                        "away": tricode((sides["away"].get("team") or {}).get("abbreviation")),
                        "home_score": _num(sides["home"].get("score")), "away_score": _num(sides["away"].get("score")),
                        "winner": "home" if sides["home"].get("winner") else "away" if sides["away"].get("winner") else None})
        break
    return out


def parse_summary(payload: dict) -> dict:
    if "header" not in payload:
        raise ShapeError("nba summary")
    injuries = {}
    for block in payload.get("injuries") or []:
        code = tricode((block.get("team") or {}).get("abbreviation"))
        injuries[code] = [{"name": (i.get("athlete") or {}).get("displayName"), "status": i.get("status"),
                           "detail": ((i.get("details") or {}).get("type")), "id": str((i.get("athlete") or {}).get("id") or "")}
                          for i in block.get("injuries") or []]
    series = next((s.get("summary") for s in payload.get("seasonseries") or [] if s.get("summary")), None)
    teams = _header_teams(payload)
    id_to_code = {t["id"]: t["code"] for t in teams.values()}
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
                      "play_id": str(play.get("id") or ""),
                      "period": (play.get("period") or {}).get("number"), "clock": (play.get("clock") or {}).get("displayValue"),
                      "text": play.get("text")})
    comp = ((payload.get("header") or {}).get("competitions") or [{}])[0]
    status = comp.get("status") or {}
    info = payload.get("gameInfo") or {}
    venue = info.get("venue") or {}
    address = venue.get("address") or {}
    article = payload.get("article") or {}
    recap_url = ((article.get("links") or {}).get("web") or {}).get("href")
    predictor = payload.get("predictor") or {}
    espn_home = _num((predictor.get("homeTeam") or {}).get("gameProjection"))
    return {
        "injuries": injuries, "series": series, "shots": shots, "state": (status.get("type") or {}).get("state"),
        "date": comp.get("date"),
        "detail": (status.get("type") or {}).get("shortDetail"), "period": status.get("period"),
        "clock": status.get("displayClock"),
        "teams": teams, "box": _box(payload), "plays": _plays(payload, id_to_code),
        "info": {"venue": venue.get("fullName"), "city": ", ".join(x for x in (address.get("city"), address.get("state")) if x),
                 "attendance": info.get("attendance"),
                 "officials": [o.get("displayName") for o in info.get("officials") or [] if o.get("displayName")],
                 "broadcasts": sorted({n for b in payload.get("broadcasts") or [] for n in (b.get("names") or [])
                                       } | {((b.get("media") or {}).get("shortName")) for b in payload.get("broadcasts") or []
                                            if (b.get("media") or {}).get("shortName")})},
        "odds": _odds(payload), "espn_pregame_home": espn_home / 100 if espn_home is not None else None,
        "last_five": _last_five(payload), "leaders": _team_leaders(payload), "meetings": _meetings(payload),
        "recap": {"headline": article.get("headline"), "url": recap_url} if article.get("headline") and recap_url else None,
    }


def summary(event_id: str, fetch=None, block: bool = True) -> dict | None:
    return _cached_parsed(f"nba:summary6:{event_id}",
                          lambda p: 24 * 3600 if p.get("state") == "post" else 20 if p.get("state") == "in" else 600,
                          lambda f: parse_summary(f(f"{SITE}/summary?event={event_id}")), fetch, block=block)


def find_game(home_code: str, away_code: str, utc_iso: str | None, fetch=None) -> dict | None:
    """The ESPN scoreboard game for two team codes around a tip-off time."""
    date = us_date(utc_iso)
    if not date:
        return None
    return match({"home_tricode": home_code, "away_tricode": away_code}, scoreboard(date, fetch) or [])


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
