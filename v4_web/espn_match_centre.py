"""Match centre for the football match page: key events, team stats and
commentary from ESPN's public match summary (wide-screen layout work).

The lineup module caches the summary once the XI is confirmed, before
kickoff, so it cannot serve live events. This module keeps its own parsed
copy whose lifetime follows the match: 45 s while live, 10 min before
kickoff, a day after full time. Only parsed fields are stored.
"""

from __future__ import annotations

from espn_lineups import BASE as SITE, ESPN_SLUGS
from espn_players import ShapeError, _cached_parsed, _num, _team

LIVE_TTL, PRE_TTL, POST_TTL = 45, 10 * 60, 24 * 60 * 60
COMMENTARY_LIMIT = 40

EVENT_KINDS = {
    "goal": "goal", "goal---header": "goal", "goal---free-kick": "goal", "goal---volley": "goal",
    "penalty---scored": "goal", "own-goal": "own-goal", "penalty---missed": "penalty-missed",
    "penalty---saved": "penalty-missed", "yellow-card": "yellow", "red-card": "red",
    "yellow-red-card": "red", "substitution": "sub", "halftime": "whistle",
    "end-regular-time": "whistle", "end-extra-time": "whistle", "var---decision": "var",
}

TEAM_STATS = (  # (ESPN name, label, kind)
    ("possessionPct", "Possession", "pct"),
    ("totalShots", "Shots", "int"),
    ("shotsOnTarget", "On target", "int"),
    ("wonCorners", "Corners", "int"),
    ("saves", "Saves", "int"),
    ("totalPasses", "Passes", "int"),
    ("passPct", "Pass accuracy", "ratio"),
    ("totalTackles", "Tackles", "int"),
    ("interceptions", "Interceptions", "int"),
    ("foulsCommitted", "Fouls", "int"),
    ("offsides", "Offsides", "int"),
    ("yellowCards", "Yellow cards", "int"),
    ("redCards", "Red cards", "int"),
)


def _ttl(payload: dict) -> int:
    state = (payload or {}).get("state")
    return LIVE_TTL if state == "in" else PRE_TTL if state in (None, "pre") else POST_TTL


def _stat_value(raw, kind):
    value = _num(raw)
    if value is None:
        return None
    if kind == "ratio" and value <= 1:
        value *= 100  # ESPN sends pass accuracy as 0.8
    return round(value, 1) if kind in ("pct", "ratio") else int(value)


def parse_match_centre(summary: dict) -> dict:
    try:
        competition = summary["header"]["competitions"][0]
    except (KeyError, IndexError, TypeError) as exc:
        raise ShapeError("summary header") from exc
    status = (competition.get("status") or {}).get("type") or {}
    sides, side_of_team = {}, {}
    for competitor in competition.get("competitors") or []:
        side = competitor.get("homeAway")
        if side in ("home", "away"):
            sides[side] = {**_team(competitor.get("team") or {}), "score": _num(competitor.get("score"))}
            side_of_team[str(competitor.get("id") or (competitor.get("team") or {}).get("id"))] = side
    if set(sides) != {"home", "away"}:
        raise ShapeError("summary teams")

    events = []
    for event in summary.get("keyEvents") or []:
        kind = EVENT_KINDS.get((event.get("type") or {}).get("type"))
        if not kind:
            continue
        team_id = str((event.get("team") or {}).get("id") or "")
        events.append({
            "kind": kind,
            "label": (event.get("type") or {}).get("text") or "",
            "minute": ((event.get("clock") or {}).get("displayValue") or "").strip(),
            "side": side_of_team.get(team_id),
            "text": event.get("text") or event.get("shortText") or (event.get("type") or {}).get("text") or "",
        })

    stats = []
    by_side = {}
    for team in (summary.get("boxscore") or {}).get("teams") or []:
        side = team.get("homeAway") or side_of_team.get(str((team.get("team") or {}).get("id")))
        by_side[side] = {s.get("name"): s.get("displayValue") for s in team.get("statistics") or []}
    if by_side.get("home") and by_side.get("away"):
        for side_stats in by_side.values():
            # ESPN rounds passPct to one decimal (0.8); use the exact ratio.
            accurate, total = _num(side_stats.get("accuratePasses")), _num(side_stats.get("totalPasses"))
            if accurate is not None and total:
                side_stats["passPct"] = str(accurate / total)
        for name, label, kind in TEAM_STATS:
            home, away = _stat_value(by_side["home"].get(name), kind), _stat_value(by_side["away"].get(name), kind)
            if home is None or away is None:
                continue
            total = home + away
            stats.append({"label": label, "home": home, "away": away, "kind": kind,
                          "home_share": round(100 * home / total) if total else 50})

    commentary = [{"minute": ((c.get("time") or {}).get("displayValue") or "").strip(), "text": c.get("text") or ""}
                  for c in summary.get("commentary") or [] if c.get("text")]
    commentary = list(reversed(commentary))[:COMMENTARY_LIMIT]
    return {
        "state": status.get("state") or "pre",
        "status": status.get("description") or status.get("detail") or "",
        "clock": (competition.get("status") or {}).get("displayClock"),
        "home": sides["home"], "away": sides["away"],
        "events": events, "stats": stats, "commentary": commentary,
    }


def match_centre(event_id: str, league: str, fetch=None, block: bool = True) -> dict | None:
    slug = ESPN_SLUGS.get(league or "")
    if not slug:
        raise ValueError(f"unsupported league {league!r}")
    event_id = str(int(event_id))
    return _cached_parsed(
        f"centre:{slug}:{event_id}", _ttl,
        lambda f: parse_match_centre(f(f"{SITE}/{slug}/summary?event={event_id}")), fetch, block=block)
