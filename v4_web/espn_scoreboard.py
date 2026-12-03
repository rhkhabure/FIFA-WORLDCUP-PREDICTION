"""ESPN league scoreboards for a window of days (hub plan H1).

ESPN's scoreboard accepts one day (``dates=YYYYMMDD``) or one month
(``dates=YYYYMM``); date ranges now return HTTP 400 (checked 2026-12-03).
A window is therefore read month by month, at most two calls per league,
and filtered to the window. Cached with the player page's
stale-while-refresh cache: 30 s while a match in the month is live, 2 min on
a match day, 30 min otherwise, a day for months already over.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from espn_players import SITE, ShapeError, _cached_parsed, _logo, _num, _slug


def _team(competitor: dict) -> dict:
    team = competitor.get("team") or {}
    return {"id": str(team.get("id") or ""), "name": team.get("displayName") or "",
            "short": team.get("shortDisplayName") or team.get("displayName") or "",
            "abbr": team.get("abbreviation") or "", "logo": _logo(team),
            "colour": f"#{team['color']}" if team.get("color") else None,
            "score": _num(competitor.get("score"))}


def parse_scoreboard(payload: dict, slug: str) -> list[dict]:
    if "events" not in payload:
        raise ShapeError("scoreboard")
    out = []
    for event in payload.get("events") or []:
        competition = (event.get("competitions") or [{}])[0]
        sides = {c.get("homeAway"): c for c in competition.get("competitors") or []}
        if "home" not in sides or "away" not in sides:
            continue
        status = competition.get("status") or event.get("status") or {}
        kind = status.get("type") or {}
        out.append({
            "id": str(event.get("id") or ""), "league_slug": slug, "date": event.get("date"),
            "state": kind.get("state") or "pre", "completed": bool(kind.get("completed")),
            "detail": kind.get("shortDetail") or kind.get("detail") or "",
            "clock": status.get("displayClock"), "period": status.get("period"),
            "home": _team(sides["home"]), "away": _team(sides["away"]),
            "venue": (competition.get("venue") or {}).get("fullName"),
        })
    out.sort(key=lambda e: e["date"] or "")
    return out


def _ttl(now: datetime):
    def ttl(payload: dict) -> float:
        events = payload.get("events") or []
        if any(e["state"] == "in" for e in events):
            return 30
        today = now.date().isoformat()
        if any((e["date"] or "")[:10] == today for e in events):
            return 120
        months = {(e["date"] or "")[:7] for e in events}
        if months and max(months) < now.strftime("%Y-%m"):
            return 24 * 60 * 60
        return 30 * 60
    return ttl


def month_events(league: str, month: str, fetch=None, block: bool = True, now: datetime | None = None) -> list | None:
    """Every league event in a month (``month`` = "YYYYMM")."""
    slug = _slug(league)
    data = _cached_parsed(
        f"scoreboard:{slug}:{month}", _ttl(now or datetime.now(timezone.utc)),
        lambda f: {"events": parse_scoreboard(f(f"{SITE}/{slug}/scoreboard?dates={month}"), slug)},
        fetch, block=block)
    return data["events"] if data else None


def window(league: str, start: datetime, end: datetime, fetch=None, block: bool = True) -> list[dict] | None:
    """Events kicking off between ``start`` and ``end`` (aware datetimes).
    None when no month could be read at all."""
    months, cursor = [], start.replace(day=1)
    while cursor <= end:
        months.append(cursor.strftime("%Y%m"))
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    events, got_any = [], False
    for month in months:
        found = month_events(league, month, fetch, block=block)
        if found is None:
            continue
        got_any = True
        events.extend(found)
    if not got_any:
        return None
    lo, hi = start.astimezone(timezone.utc), end.astimezone(timezone.utc)

    def kickoff(event):
        try:
            return datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            return None
    return [e for e in events if (k := kickoff(e)) and lo <= k <= hi]
