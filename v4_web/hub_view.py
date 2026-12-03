"""Sections of the football hub (hub plan H1), as pure functions.

Inputs: ESPN scoreboards (espn_scoreboard.window, per league), ESPN
standings (espn_teams.standings), the prediction log, and the archived
season (team_season.league_season). Every fixture's forecast is our logged
pre-match prediction, matched by league, kickoff and club names.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from football_player_view import EAT, eat_date, find_prediction, match_link, ordinal

LEAGUES = ("pl", "laliga", "bundesliga", "seriea", "ligue1")
MIN_ACCURACY_MATCHES = 20
SIDES = ("home", "draw", "away")


def _when(iso: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _probs(row: dict | None) -> dict | None:
    if not row or row.get("pre_dc_home") is None:
        return None
    values = [float(row.get(f"pre_dc_{side}") or 0) for side in SIDES]
    total = sum(values) or 1.0
    return {side: round(100 * v / total, 1) for side, v in zip(SIDES, values)}


def outcome(home_score, away_score) -> str | None:
    if home_score is None or away_score is None:
        return None
    return "home" if home_score > away_score else "draw" if home_score == away_score else "away"


def with_forecast(event: dict, league: str, predictions: list[dict]) -> dict:
    """An ESPN event plus our logged forecast, pick and match-page link."""
    row = find_prediction(predictions, league, event["date"], event["home"]["name"], event["away"]["name"])
    probs = _probs(row)
    pick = max(SIDES, key=lambda s: probs[s]) if probs else None
    result = outcome(event["home"]["score"], event["away"]["score"]) if event["completed"] else None
    return {**event, "league": league, "probs": probs, "pick": pick,
            "pick_label": ({"home": event["home"]["short"], "away": event["away"]["short"], "draw": "Draw"}[pick]
                           if pick else None),
            "top": probs[pick] if probs else None,
            "result": result, "right": (pick == result) if pick and result else None,
            "gave": probs[result] if probs and result else None,
            "link": match_link(row), "when": eat_date(event["date"], with_time=True),
            "time": (_when(event["date"]) or datetime.now(timezone.utc)).astimezone(EAT).strftime("%H:%M")}


def all_events(events_by_league: dict, predictions: list[dict]) -> list[dict]:
    rows = [with_forecast(e, league, predictions) for league in LEAGUES for e in events_by_league.get(league) or []]
    rows.sort(key=lambda r: r["date"] or "")
    return rows


# ── Live and today ──────────────────────────────────────────────────────────

def live_now(rows: list[dict], live_probs=None) -> list[dict]:
    """Matches in play, with our live probability when ``live_probs(row)``
    can compute it."""
    out = []
    for row in rows:
        if row["state"] != "in":
            continue
        probs = None
        if live_probs:
            try:
                probs = live_probs(row)
            except Exception:
                probs = None
        out.append({**row, "live_probs": probs})
    return out


def today(rows: list[dict], now: datetime) -> list[dict]:
    day = now.astimezone(EAT).date()
    return [r for r in rows if (k := _when(r["date"])) and k.astimezone(EAT).date() == day]


# ── This week's forecasts ───────────────────────────────────────────────────

def week_forecasts(rows: list[dict], now: datetime, days: int = 7) -> dict:
    end = now + timedelta(days=days)
    upcoming = [r for r in rows if r["state"] == "pre" and (k := _when(r["date"])) and now <= k <= end]
    by_day = defaultdict(list)
    for r in upcoming:
        by_day[_when(r["date"]).astimezone(EAT).strftime("%A %d %B")].append(r)
    forecast = [r for r in upcoming if r["probs"]]
    closest = sorted((r for r in forecast if r["top"] < 40), key=lambda r: r["top"])[:4]
    favourites = sorted(forecast, key=lambda r: -r["top"])[:4]
    return {"days": list(by_day.items()), "count": len(upcoming), "forecast": len(forecast),
            "closest": closest, "favourites": favourites}


# ── Results highlights ──────────────────────────────────────────────────────

def results_highlights(rows: list[dict], now: datetime) -> dict:
    """The latest round: finished matches in the last 4 days (10 if quiet),
    grouped by league, each with our pick right or wrong."""
    def finished_since(days):
        start = now - timedelta(days=days)
        return [r for r in rows if r["completed"] and (k := _when(r["date"])) and start <= k <= now]
    played = finished_since(4) or finished_since(10)
    played.sort(key=lambda r: r["date"], reverse=True)
    groups = [(league, [r for r in played if r["league"] == league]) for league in LEAGUES]
    called = [r for r in played if r["right"] is not None]
    right = sum(1 for r in called if r["right"])
    upset = min((r for r in called if not r["right"]), key=lambda r: r["gave"], default=None)
    return {"groups": [(lg, items) for lg, items in groups if items], "played": len(played),
            "called": len(called), "right": right,
            "label": _round_label(played), "upset": upset}


def _round_label(played: list[dict]) -> str:
    if not played:
        return "No recent matches"
    days = sorted({_when(r["date"]).astimezone(EAT).date() for r in played})
    if all(d.weekday() >= 4 for d in days):
        return "This weekend" if (datetime.now(EAT).date() - days[-1]).days < 5 else "Last weekend"
    first, last = days[0], days[-1]
    return first.strftime("%d %b") if first == last else f"{first:%d %b} – {last:%d %b}"


# ── Season accuracy ─────────────────────────────────────────────────────────

def season_accuracy(predictions: list[dict], league: str | None, season_start: str) -> dict:
    """Settled pre-match forecasts since ``season_start``: how often our
    pick was right, against always picking the home side."""
    rows = [p for p in predictions or [] if (league is None or p.get("league") == league)
            and p.get("actual_result") in ("H", "D", "A") and (p.get("kickoff_utc") or "") >= season_start
            and _probs(p)]
    n = len(rows)
    if not n:
        return {"matches": 0, "enough": False}
    right = sum(1 for p in rows if "HDA"[SIDES.index(max(SIDES, key=lambda s: _probs(p)[s]))] == p["actual_result"])
    home = sum(1 for p in rows if p["actual_result"] == "H")
    return {"matches": n, "right": right, "pct": round(100 * right / n, 1),
            "baseline": round(100 * home / n, 1), "enough": n >= MIN_ACCURACY_MATCHES,
            "edge": round(100 * (right - home) / n, 1)}


# ── Match of the day ────────────────────────────────────────────────────────

def match_of_the_day(rows: list[dict], tables: dict, now: datetime, days: int = 3) -> list[dict]:
    """Each league's biggest fixture in the next ``days`` days by the two
    clubs' league positions (lower sum = bigger), the overall biggest first."""
    end = now + timedelta(days=days)
    picks = []
    for league in LEAGUES:
        position = {r["team_id"]: r for r in tables.get(league) or []}
        candidates = []
        for r in rows:
            if r["league"] != league or r["state"] != "pre" or not ((k := _when(r["date"])) and now <= k <= end):
                continue
            home, away = position.get(r["home"]["id"]), position.get(r["away"]["id"])
            size = (home["position"] if home else 30) + (away["position"] if away else 30)
            candidates.append((size, r["date"], r, home, away))
        if candidates:
            size, _, r, home, away = min(candidates, key=lambda c: (c[0], c[1]))
            picks.append({**r, "size": size, "home_row": home, "away_row": away})
    picks.sort(key=lambda p: p["size"])
    return picks


# ── League cards ────────────────────────────────────────────────────────────

def league_card(league: str, table: list[dict], rows: list[dict], accuracy: dict, top_scorer: dict | None,
                top_attack: str | None, now: datetime, top: int = 3) -> dict:
    leader = table[0] if table else None
    gap = (table[0]["points"] - table[1]["points"]) if len(table) > 1 else None
    upcoming = [r for r in rows if r["league"] == league and r["state"] == "pre"]
    next_round = None
    if upcoming:
        first = _when(upcoming[0]["date"]).astimezone(EAT).date()
        same = [r for r in upcoming if _when(r["date"]).astimezone(EAT).date() <= first + timedelta(days=3)]
        next_round = {"date": first.strftime("%a %d %b"), "matches": same}
    called = [r for r in rows if r["league"] == league and r["right"] is not None]
    last_called = max(called, key=lambda r: r["date"]) if called else None
    return {"league": league, "leader": leader, "gap": gap, "table": table[:top], "accuracy": accuracy,
            "next_round": next_round, "top_scorer": top_scorer, "top_attack": top_attack,
            "last_called": last_called,
            "recent": sorted(called, key=lambda r: r["date"], reverse=True)[:8], "live": sum(1 for r in rows if r["league"] == league and r["state"] == "in"),
            "today": len([r for r in today([r for r in rows if r["league"] == league], now)])}


# ── Across Europe ───────────────────────────────────────────────────────────

def across_europe(seasons: dict, limit: int = 5) -> dict:
    """Leaders across the five leagues from the archived seasons
    ({league: team_season.league_season(...)})."""
    import team_season

    scorers, xg, teams, league_scorers = [], [], [], {}
    for league, data in seasons.items():
        if not data:
            continue
        names = {}
        for team_id, team in data["teams"].items():
            for m in team["matches"]:
                names[m["opponent"]["id"]] = m["opponent"]["name"]
        mine = []
        for team_id, team in data["teams"].items():
            matches = team["matches"]
            if not matches:
                continue
            lead = team_season.leaders(matches, data["player_xg"], data["player_xa"], limit=limit)
            club = names.get(team_id, team_id)
            for row in lead["goals"]:
                scorers.append({**row, "league": league, "club": club, "team_id": team_id})
                mine.append(scorers[-1])
            for row in lead["xg"]:
                xg.append({**row, "league": league, "club": club, "team_id": team_id})
            summary = team["summary"]
            with_xg = [m for m in matches if m.get("xg_for") is not None and m.get("xg_against") is not None]
            last5 = matches[-5:]
            teams.append({
                "league": league, "team_id": team_id, "name": club, "played": len(matches),
                "goal_diff": sum(m["goals_for"] - m["goals_against"] for m in matches),
                "xg_diff": round(sum(m["xg_for"] - m["xg_against"] for m in with_xg), 1) if with_xg else None,
                "form": [m["result"] for m in last5],
                "form_points": sum(3 if m["result"] == "W" else 1 if m["result"] == "D" else 0 for m in last5),
                "record": summary.get("record"),
            })
        if mine:
            league_scorers[league] = min(mine, key=lambda r: (-r["value"], r["name"] or ""))
    for row in teams:
        row["luck"] = round(row["goal_diff"] - row["xg_diff"], 1) if row["xg_diff"] is not None else None
    rated = [t for t in teams if t["luck"] is not None and t["played"] >= 5]
    return {
        "scorers": sorted(scorers, key=lambda r: (-r["value"], r["name"] or ""))[:limit],
        "xg": sorted(xg, key=lambda r: (-r["value"], r["name"] or ""))[:limit],
        "over": sorted(rated, key=lambda t: -t["luck"])[:3],
        "under": sorted(rated, key=lambda t: t["luck"])[:3],
        "form": sorted((t for t in teams if len(t["form"]) == 5), key=lambda t: (-t["form_points"], -t["goal_diff"]))[:limit],
        "league_scorers": league_scorers,
    }


def position_text(row: dict | None) -> str | None:
    return f"{ordinal(row['position'])}" if row else None


def football_today(now: datetime | None = None) -> dict:
    """Matches today (EAT) across the five leagues with our strongest pick,
    for the NBA hub's "Football today" tile. Uses the cached scoreboards."""
    import espn_scoreboard
    from predictions import get_all_predictions

    now = now or datetime.now(timezone.utc)
    day = now.astimezone(EAT)
    start = day.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    end = start + timedelta(days=1)
    events = {}
    for league in LEAGUES:
        try:
            events[league] = espn_scoreboard.window(league, start, end, block=False) or []
        except Exception:
            events[league] = []
    rows = all_events(events, get_all_predictions())
    picked = [r for r in rows if r["probs"]]
    best = max(picked, key=lambda r: r["top"], default=None)
    return {"count": len(rows), "live": sum(1 for r in rows if r["state"] == "in"),
            "first": min((r["time"] for r in rows if r["state"] == "pre"), default=None),
            "favourite": best}
