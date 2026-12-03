"""Template-ready sections for the football team page (team page plan T2/T3).

Inputs come from espn_teams (ESPN club info, standings, schedule),
team_season (the season from the local archive and our xG) and the
prediction log. Pure functions, so they are tested without a server.
"""

from __future__ import annotations

import math

from football_player_view import eat_date, find_prediction, match_link, ordinal

SEASON_TILES = (  # (metric, label, format, note)
    ("goals_for", "Goals per match", "{:.2f}", None),
    ("goals_against", "Conceded per match", "{:.2f}", None),
    ("xg_for", "xG per match", "{:.2f}", "our xG model"),
    ("xg_against", "xG against per match", "{:.2f}", "our xG model"),
    ("possession", "Possession", "{:.0f}%", None),
    ("pass_pct", "Pass accuracy", "{:.0f}%", None),
    ("shots", "Shots per match", "{:.1f}", None),
    ("clean_sheets", "Clean sheets", "{:d}", None),
)


def season_label(season: int) -> str:
    return f"{season}/{(season + 1) % 100:02d}"


def team_href(league: str, name: str, season: int | None = None, current: int | None = None) -> str:
    from urllib.parse import quote

    href = f"/league-team?league={league}&team={quote(name)}"
    return href + (f"&season={season}" if season and season != current else "")


# ── Header ─────────────────────────────────────────────────────────────────

def league_phrase(league_name: str) -> str:
    """"the Premier League", "the Bundesliga", but "La Liga", "Serie A", "Ligue 1"."""
    return f"the {league_name}" if league_name in ("Premier League", "Bundesliga") else league_name


def form_chips(results: list[dict], limit: int = 5) -> list[dict]:
    done = [m for m in results if m.get("result")]
    return [{"result": m["result"],
             "title": f"{eat_date(m['date'])}: {'v' if m['venue'] == 'H' else '@'} {m['opponent']['name']} "
                      f"{m['goals_for']}–{m['goals_against']}"}
            for m in done[-limit:]]


def header(info: dict | None, table_row: dict | None, results: list[dict], league_name: str,
           stadium: str | None, manager: str | None) -> dict:
    position = None
    if table_row and table_row.get("position"):
        position = f"{ordinal(table_row['position'])} in {league_phrase(league_name)}"
    record = None
    if table_row:
        record = (f"P{table_row['played']} · W{table_row['won']} D{table_row['drawn']} L{table_row['lost']} · "
                  f"{table_row['goals_for']}–{table_row['goals_against']} · {table_row['points']} pts")
    return {"name": (info or {}).get("name") or (table_row or {}).get("team_name"),
            "logo": (info or {}).get("logo") or (table_row or {}).get("crest"),
            "colour": (info or {}).get("colour"), "position": position, "record": record,
            "form": form_chips(results), "stadium": stadium, "manager": manager}


# ── Fixtures and results with our forecasts ─────────────────────────────────

def _probs(row: dict | None) -> dict | None:
    if not row or row.get("pre_dc_home") is None:
        return None
    return {"home": row["pre_dc_home"], "draw": row["pre_dc_draw"], "away": row["pre_dc_away"]}


def fixtures_view(fixtures: list[dict], predictions: list[dict], league: str, limit: int = 5) -> list[dict]:
    rows = []
    for match in fixtures[:limit]:
        row = find_prediction(predictions, league, match["date"], match["home"], match["away"])
        rows.append({**match, "when": eat_date(match["date"], with_time=True), "probs": _probs(row),
                     "link": match_link(row)})
    return rows


def results_view(results: list[dict], predictions: list[dict], league: str) -> list[dict]:
    """Finished league matches, newest first, with the probability our
    pre-match forecast gave the result that happened."""
    rows = []
    for match in reversed([m for m in results if m.get("result")]):
        row = find_prediction(predictions, league, match["date"], match["home"], match["away"])
        probs = _probs(row)
        gave = None
        if probs:
            home_goals, away_goals = ((match["goals_for"], match["goals_against"]) if match["venue"] == "H"
                                      else (match["goals_against"], match["goals_for"]))
            outcome = "home" if home_goals > away_goals else "draw" if home_goals == away_goals else "away"
            gave = round(probs[outcome] / (sum(probs.values()) or 100) * 100)
        rows.append({**match, "date_label": eat_date(match["date"]),
                     "score": f"{match['goals_for']}–{match['goals_against']}", "gave": gave,
                     "link": match_link(row)})
    return rows


# ── Season in numbers ───────────────────────────────────────────────────────

def season_tiles(summary: dict | None, ranks: dict) -> list[dict]:
    if not summary or not summary.get("played"):
        return []
    tiles = []
    for key, label, fmt, note in SEASON_TILES:
        value = summary.get(key)
        if value is None:
            continue
        rank = ranks.get(key)
        tiles.append({"label": label, "value": fmt.format(value),
                      "rank": f"{ordinal(rank[0])} of {rank[1]}" if rank else None,
                      "top": bool(rank and rank[0] <= 3), "note": note})
    return tiles


def standings_from_season(teams: dict, names: dict | None = None) -> list[dict]:
    """A league table built from archived results (past seasons)."""
    rows = []
    for team_id, team in teams.items():
        won = drawn = lost = gf = ga = 0
        for m in team["matches"]:
            gf += m["goals_for"]
            ga += m["goals_against"]
            won += m["result"] == "W"
            drawn += m["result"] == "D"
            lost += m["result"] == "L"
        name = (names or {}).get(team_id)
        if not name:
            name = next((m2["opponent"]["name"] for t in teams.values() for m2 in t["matches"]
                         if m2["opponent"]["id"] == team_id), team_id)
        rows.append({"team_id": team_id, "team_name": name, "short": name, "crest": None,
                     "played": won + drawn + lost, "won": won, "drawn": drawn, "lost": lost,
                     "goals_for": gf, "goals_against": ga, "goal_difference": gf - ga,
                     "points": 3 * won + drawn, "zone": None, "zone_colour": None})
    rows.sort(key=lambda r: (-r["points"], -r["goal_difference"], -r["goals_for"], r["team_name"]))
    for position, row in enumerate(rows, 1):
        row["position"] = position
    return rows


def table_view(rows: list[dict], team_id: str, league: str, season: int, current: int) -> list[dict]:
    return [{**row, "current": str(row["team_id"]) == str(team_id),
             "href": team_href(league, row["team_name"], season, current)} for row in rows]


def record_view(record: dict, team_name: str, season: int) -> dict | None:
    """Plain-language summary of our forecasts on this club's matches."""
    if not record.get("matches"):
        return {"text": f"No settled forecasts on {team_name}'s matches in {season_label(season)} yet."}
    n, right = record["matches"], record["favourite_right"]
    text = (f"We forecast {n} of {team_name}'s finished league matches in {season_label(season)}. "
            f"The side we made favourite won {right} of them ({round(100 * right / n)}%).")
    comparison = None
    if record.get("league_brier") is not None:
        diff = record["brier"] - record["league_brier"]
        if abs(diff) < 0.02:
            comparison = "about as accurate as our forecasts across the league"
        elif diff < 0:
            comparison = "more accurate than our forecasts across the league"
        else:
            comparison = "less accurate than our forecasts across the league"
    return {"text": text, "comparison": comparison, "brier": record["brier"],
            "league_brier": record.get("league_brier"), "matches": n}


# ── Charts (T3) ─────────────────────────────────────────────────────────────

XG_W, XG_H, XG_PAD = 600.0, 180.0, 24.0


def xg_trend(matches: list[dict]) -> dict | None:
    """Per match xG for (up) and against (down) as bars, with a 5-match
    rolling xG difference line. Coordinates in a 600 x 180 viewBox."""
    rows = [m for m in matches if m.get("xg_for") is not None and m.get("xg_against") is not None]
    if len(rows) < 2:
        return None
    peak = max(max(m["xg_for"], m["xg_against"]) for m in rows)
    peak = max(2.0, math.ceil(peak))
    mid = XG_H / 2
    scale = (mid - XG_PAD / 2) / peak
    step = (XG_W - 2 * XG_PAD) / len(rows)
    width = max(3.0, step * 0.34)
    bars, line = [], []
    for i, m in enumerate(rows):
        cx = XG_PAD + step * (i + 0.5)
        window = rows[max(0, i - 4): i + 1]
        diff = sum(r["xg_for"] - r["xg_against"] for r in window) / len(window)
        line.append(f"{cx:.1f},{mid - diff * scale:.1f}")
        bars.append({"x_for": round(cx - width - 0.5, 1), "x_against": round(cx + 0.5, 1), "w": round(width, 1),
                     "h_for": round(m["xg_for"] * scale, 1), "h_against": round(m["xg_against"] * scale, 1),
                     "y_for": round(mid - m["xg_for"] * scale, 1), "cx": round(cx, 1), "result": m["result"],
                     "title": f"{eat_date(m['date'])} {'v' if m['venue'] == 'H' else '@'} {m['opponent']['name']}: "
                              f"{m['goals_for']}–{m['goals_against']}, xG {m['xg_for']:.2f}–{m['xg_against']:.2f}"})
    total_for = sum(m["xg_for"] for m in rows)
    total_against = sum(m["xg_against"] for m in rows)
    goals_for = sum(m["goals_for"] for m in rows)
    goals_against = sum(m["goals_against"] for m in rows)
    return {"bars": bars, "line": " ".join(line), "mid": mid, "peak": peak, "scale": scale,
            "w": XG_W, "h": XG_H, "pad": XG_PAD, "matches": len(rows),
            "xg_for": round(total_for, 1), "xg_against": round(total_against, 1),
            "goals_for": goals_for, "goals_against": goals_against,
            "verdict": _luck(goals_for - goals_against, total_for - total_against)}


def _luck(goal_diff: int, xg_diff: float) -> str:
    gap = goal_diff - xg_diff
    if gap >= 4:
        return "Results are running ahead of performance: goal difference is well above xG difference."
    if gap <= -4:
        return "Results are running behind performance: goal difference is well below xG difference."
    return "Results are in line with performance: goal difference is close to xG difference."


def goal_timing_view(timing: dict) -> dict | None:
    if not any(timing["scored"]) and not any(timing["conceded"]):
        return None
    peak = max(timing["scored"] + timing["conceded"] + [1])
    return {"rows": [{"label": label, "scored": s, "conceded": c,
                      "w_scored": round(100 * s / peak), "w_conceded": round(100 * c / peak)}
                     for label, s, c in zip(timing["labels"], timing["scored"], timing["conceded"])],
            "scored": sum(timing["scored"]), "conceded": sum(timing["conceded"])}


# ESPN position codes -> (x across 0-100, depth 0-100 from own goal line);
# the pitch is drawn attacking upwards.
POSITIONS = {
    "G": (50, 9), "SW": (50, 20),
    "CD-L": (37, 22), "CD": (50, 22), "CD-R": (63, 22), "LB": (13, 27), "RB": (87, 27),
    "LWB": (10, 40), "RWB": (90, 40),
    "DM": (50, 38), "DM-L": (38, 38), "DM-R": (62, 38),
    "CM-L": (33, 50), "CM": (50, 50), "CM-R": (67, 50), "LM": (15, 52), "RM": (85, 52),
    "AM-L": (25, 66), "AM": (50, 66), "AM-R": (75, 66), "LW": (16, 74), "RW": (84, 74),
    "CF-L": (39, 85), "F": (50, 86), "CF": (50, 86), "CF-R": (61, 85), "ST": (50, 86),
}


def formation_lines(formation: str | None) -> list[int] | None:
    """"4-2-3-1" -> [1, 4, 2, 3, 1] (goalkeeper first), or None."""
    try:
        lines = [int(n) for n in (formation or "").split("-")]
    except ValueError:
        return None
    return [1] + lines if lines and sum(lines) == 10 and all(n > 0 for n in lines) else None


def _place(players: list[dict], formation: str | None) -> list[tuple[float, float]]:
    """(x across, depth) per player, both 0-100. With a known formation the
    players fill its lines: ordered by how deep their ESPN position code
    sits, then left to right, so a "4-2-3-1" always draws as 4, 2, 3, 1
    (ESPN codes the double pivot "LM"/"RM", which would otherwise go wide).
    Without one, the codes are placed directly."""
    raw = [POSITIONS.get((p.get("position") or "").upper(), (50, 50)) for p in players]
    lines = formation_lines(formation)
    if not lines or len(players) != 11:
        return [(x, y) for x, y in raw]
    order = sorted(range(11), key=lambda i: (raw[i][1], raw[i][0]))
    depths = [9] + [24 + i * (62 / max(1, len(lines) - 2)) for i in range(len(lines) - 1)]
    placed: list[tuple[float, float]] = [(50.0, 50.0)] * 11
    start = 0
    for line, count in enumerate(lines):
        members = sorted(order[start:start + count], key=lambda i: raw[i][0])
        for k, i in enumerate(members):
            x = 50.0 if count == 1 else 12 + (76 * k / (count - 1)) if count >= 4 else 50 + (k - (count - 1) / 2) * 26
            placed[i] = (round(x, 1), round(depths[line], 1))
        start += count
    return placed


def lineup_view(xi: dict | None, league: str, team_id: str | None, jerseys: dict | None = None) -> dict | None:
    """Players placed on the pitch, each with a shirt number when the
    current ESPN squad knows it (``jerseys``: athlete id -> number)."""
    if not xi or not xi.get("players"):
        return None
    positions = _place(xi["players"], xi.get("formation"))
    placed = []
    for p, (x, y) in zip(xi["players"], positions):
        name = p.get("name") or ""
        href = (f"/football/player/{p['id']}?league={league}" + (f"&team={team_id}" if team_id else "")
                if p.get("id") else None)
        code = (p.get("position") or "").upper()
        placed.append({"x": x, "y": 100 - y, "name": name, "label": _short_name(name), "href": href,
                       "position": code, "starts": p.get("starts"), "keeper": code.startswith("G"),
                       "number": (jerseys or {}).get(p.get("id"))})
    return {"players": placed, "formation": xi.get("formation"), "caption": xi.get("caption")}


def _short_name(name: str) -> str:
    parts = name.split()
    if len(parts) <= 1:
        return name[:13]
    surname = " ".join(parts[1:]) if parts[0].lower() in ("de", "van", "di") else parts[-1]
    return surname if len(surname) <= 13 else surname[:12] + "…"


def leaders_view(leaders: dict, league: str, team_id: str | None) -> list[dict]:
    labels = (("goals", "Goals"), ("assists", "Assists"), ("xg", "xG (no penalties)"), ("xa", "xA"),
              ("starts", "Starts"))
    out = []
    for key, label in labels:
        rows = leaders.get(key) or []
        if not rows:
            continue
        peak = max(r["value"] for r in rows) or 1
        out.append({"key": key, "label": label, "rows": [
            {**r, "href": f"/football/player/{r['id']}?league={league}" + (f"&team={team_id}" if team_id else ""),
             "width": round(100 * r["value"] / peak)} for r in rows]})
    return out
