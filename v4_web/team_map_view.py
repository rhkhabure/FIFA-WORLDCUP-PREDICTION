"""Everything the league map shows (team map plan M2/M3), as pure functions.

Inputs: ESPN league teams and standings, the archived season
(team_season.league_season), the league's events with our forecasts
(hub_view.all_events), the Dixon-Coles priors and the map geometry
(league_map). Output: one dict for the template, including the per-club
data the lenses use.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

import league_map
from football_player_view import EAT, model_card

LENSES = (("clubs", "Clubs"), ("table", "Table"), ("form", "Form"), ("model", "Our model"),
          ("luck", "Luck"), ("round", "This round"))


def ink(colour: str | None) -> str:
    """Readable text colour on a club colour: dark on pale clubs (Real
    Madrid white), white otherwise."""
    try:
        r, g, b = (int((colour or "#64748b").lstrip("#")[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return "#fff"
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#0f172a" if lum > 0.62 else "#fff"


def _heat(rank: int | None, count: int) -> str:
    """Green (top) to red (bottom) for a rank 1..count."""
    if not rank or count < 2:
        return "#94a3b8"
    t = (rank - 1) / (count - 1)
    hue = round(140 - 140 * t)          # 140 = green, 0 = red
    return f"hsl({hue} 72% 42%)"


def _when(iso):
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _stadium_name(title: str | None) -> str | None:
    """Wikipedia article title -> display name ("Stamford Bridge (stadium)" -> "Stamford Bridge")."""
    import re
    return re.sub(r"\s*\([^)]*\)\s*$", "", title).strip() if title else None


def club_rows(league: str, teams: list[dict], table: list[dict], season: dict | None, events: list[dict],
              priors: dict | None, aliases: dict, league_name: str) -> list[dict]:
    """One row per current club with everything the lenses and panel need."""
    from team_season import leaders

    positions = {r["team_id"]: r for r in table}
    stadiums = league_map.stadiums().get(league, {})
    names = [t["name"] for t in teams]
    count = len(teams)
    out = []
    for team in teams:
        tid = team["id"]
        row = positions.get(tid, {})
        matches = ((season or {}).get("teams", {}).get(tid) or {}).get("matches", [])
        form = [m["result"] for m in matches[-5:]]
        with_xg = [m for m in matches if m.get("xg_for") is not None and m.get("xg_against") is not None]
        goal_diff = sum(m["goals_for"] - m["goals_against"] for m in matches)
        xg_diff = sum(m["xg_for"] - m["xg_against"] for m in with_xg)
        luck = round(goal_diff - xg_diff, 1) if len(with_xg) >= 3 else None
        top = leaders(matches, (season or {}).get("player_xg", {}), {}, limit=1)["goals"] if matches else []
        card = model_card(team["name"], priors, aliases, names, league_name)
        upcoming = [e for e in events if e["state"] == "pre" and tid in (e["home"]["id"], e["away"]["id"])]
        nxt = upcoming[0] if upcoming else None
        place = stadiums.get(tid)
        out.append({
            "id": tid, "name": team["name"], "short": team.get("abbr") or team["name"][:3].upper(),
            "logo": team.get("logo"), "colour": f"#{team['color']}" if team.get("color") else "#64748b",
            "href": f"/league-team?league={league}&team={team['name'].replace(' ', '%20')}",
            "stadium": _stadium_name((place or {}).get("stadium")), "city": (place or {}).get("city"),
            "lat": (place or {}).get("lat"), "lon": (place or {}).get("lon"),
            "position": row.get("position"), "points": row.get("points"), "played": row.get("played"),
            "gd": row.get("goal_difference"), "zone": row.get("zone"),
            "form": form, "form_points": sum(3 if r == "W" else 1 if r == "D" else 0 for r in form),
            "luck": luck, "xg_diff": round(xg_diff, 1) if with_xg else None,
            "attack_rank": card.get("attack_rank"), "defence_rank": card.get("defence_rank"),
            "rated_count": card.get("count"), "top_scorer": top[0] if top else None,
            "next": ({"opponent": nxt["away"] if nxt["home"]["id"] == tid else nxt["home"],
                      "venue": "H" if nxt["home"]["id"] == tid else "A", "when": nxt["when"],
                      "probs": nxt["probs"], "pick": nxt["pick"], "pick_label": nxt["pick_label"],
                      "top": nxt["top"], "link": nxt["link"]} if nxt else None),
            "heat": _heat(row.get("position"), count),
            "ink": ink(f"#{team['color']}" if team.get("color") else None),
        })
    out.sort(key=lambda c: (c["position"] or 99, c["name"]))
    return out


def next_round(events: list[dict], days: int = 4) -> list[dict]:
    """The next matchday: upcoming fixtures within ``days`` of the first."""
    upcoming = [e for e in events if e["state"] == "pre" and _when(e["date"])]
    if not upcoming:
        return []
    first = min(_when(e["date"]) for e in upcoming)
    return sorted((e for e in upcoming if _when(e["date"]) <= first + timedelta(days=days)), key=lambda e: e["date"])


def arcs(fixtures: list[dict], placed: dict) -> list[dict]:
    """Fixture lines from the away crest to the home crest, with our pick and
    the away side's travel distance."""
    out = []
    for e in fixtures:
        home, away = placed.get(e["home"]["id"]), placed.get(e["away"]["id"])
        if not home or not away:
            continue
        distance = league_map.km((away["lat"], away["lon"]), (home["lat"], home["lon"]))
        top = e.get("top")
        out.append({
            "path": league_map.arc(away["cx"], away["cy"], home["cx"], home["cy"], trim=league_map.CREST / 2 + 6),
            "home": e["home"]["short"], "away": e["away"]["short"], "home_id": e["home"]["id"],
            "away_id": e["away"]["id"], "when": e["when"], "pick": e.get("pick"),
            "pick_label": e.get("pick_label"), "top": top, "probs": e.get("probs"), "link": e.get("link"),
            "km": round(distance), "width": round(1.5 + (top or 34) / 100 * 7, 1),
            "label_x": round((away["cx"] + home["cx"]) / 2, 1), "label_y": round((away["cy"] + home["cy"]) / 2, 1),
        })
    return out


def fun_facts(clubs: list[dict], round_arcs: list[dict]) -> list[dict]:
    mapped = [c for c in clubs if c.get("lat") is not None]
    facts = []
    if round_arcs:
        far = max(round_arcs, key=lambda a: a["km"])
        facts.append({"label": "Longest trip this round", "value": f"{far['km']} km",
                      "text": f"{far['away']} travel to {far['home']}"})
    cities = Counter(c["city"] for c in mapped if c.get("city"))
    if cities:
        city, n = cities.most_common(1)[0]
        if n > 1:
            facts.append({"label": "Football capital", "value": str(n), "text": f"clubs in {city}"})
    if len(mapped) >= 2:
        pairs = [(league_map.km((a["lat"], a["lon"]), (b["lat"], b["lon"])), a, b)
                 for i, a in enumerate(mapped) for b in mapped[i + 1:]]
        d, a, b = min(pairs, key=lambda p: p[0])
        facts.append({"label": "Closest neighbours", "value": f"{d:.1f} km", "text": f"{a['name']} and {b['name']}"})
        north = max(mapped, key=lambda c: c["lat"])
        south = min(mapped, key=lambda c: c["lat"])
        facts.append({"label": "Furthest apart", "value": f"{round(league_map.km((north['lat'], north['lon']), (south['lat'], south['lon'])))} km",
                      "text": f"{north['name']} (north) to {south['name']} (south)"})
    ranked = [c for c in mapped if c.get("luck") is not None]
    if ranked:
        lucky = max(ranked, key=lambda c: c["luck"])
        facts.append({"label": "Riding their luck", "value": f"{lucky['luck']:+.1f}".replace("-", "−"),
                      "text": f"{lucky['name']}: goal difference above xG difference"})
    return facts


def lens_colours(clubs: list[dict]) -> None:
    """Ring colours per lens: table position, form rank, model attack rank,
    luck (green above xG, red below)."""
    count = len(clubs)
    by_form = sorted(clubs, key=lambda c: -c["form_points"])
    for rank, c in enumerate(by_form, 1):
        c["form_heat"] = _heat(rank, count) if c["form"] else "#94a3b8"
    for c in clubs:
        c["model_heat"] = _heat(c["attack_rank"], c["rated_count"] or count) if c["attack_rank"] else "#94a3b8"
        if c["luck"] is None:
            c["luck_heat"] = "#94a3b8"
        else:
            strength = min(1.0, abs(c["luck"]) / 8)
            light = round(62 - 24 * strength)
            c["luck_heat"] = f"hsl({140 if c['luck'] >= 0 else 0} 72% {light}%)"


def build(league: str, league_name: str, teams: list[dict], table: list[dict], season: dict | None,
          events: list[dict], priors: dict | None, aliases: dict) -> dict:
    path, proj = league_map.outline_path(league)
    clubs = club_rows(league, teams, table, season, events, priors, aliases, league_name)
    lens_colours(clubs)
    mapped = league_map.place_clubs([c for c in clubs if c.get("lat") is not None], proj)
    by_id = {c["id"]: c for c in mapped}
    fixtures = next_round(events)
    round_arcs = arcs(fixtures, by_id)
    first = _when(fixtures[0]["date"]).astimezone(EAT) if fixtures else None
    return {
        "outline": path, "height": proj.height, "width": proj.width, "crest": league_map.CREST,
        "clubs": clubs, "mapped": mapped, "missing": [c["name"] for c in clubs if c.get("lat") is None],
        "arcs": round_arcs, "round_label": first.strftime("%a %d %b") if first else None,
        "facts": fun_facts(clubs, round_arcs), "lenses": LENSES,
        "count": len(clubs), "country": league_map.outline(league)["country"],
    }
