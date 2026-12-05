"""Sections of the NBA team page (NBA team page plan G2, 2026-12-05).

Pure functions over NBA.com stats (nba_team_stats), ESPN standings,
schedules and scoreboards, and our own picks and history.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

EAT = timezone(timedelta(hours=3))
MIN_3PA_PER_GAME = 2.0
MIN_ZONE_ATTEMPTS = 25
MIN_FTA_PER_GAME = 1.5

# ── League ranks ──────────────────────────────────────────────────────────

TILES = (
    ("PTS", "Offence", "points a game", "ti-flame", "#ff1f4b"),
    ("OPP_PTS", "Defence", "points allowed a game", "ti-shield", "#2f6bff"),
    ("NET_RATING", "Net rating", "points per 100 possessions", "ti-plus-minus", "#00b86b"),
    ("FG3_PCT", "Three-point", "from deep", "ti-target-arrow", "#ffc21a"),
    ("REB", "Rebounding", "boards a game", "ti-arrow-bar-up", "#8b3dff"),
)
RANK_STRIP = (
    ("OFF_RATING", "Off. rating", "{:.1f}"), ("DEF_RATING", "Def. rating", "{:.1f}"), ("PACE", "Pace", "{:.1f}"),
    ("AST", "Assists", "{:.1f}"), ("TOV", "Turnovers", "{:.1f}"), ("STL", "Steals", "{:.1f}"), ("BLK", "Blocks", "{:.1f}"),
    ("FG_PCT", "FG%", "pct"), ("FT_PCT", "FT%", "pct"), ("FG3M", "Threes made", "{:.1f}"), ("OREB", "Off. boards", "{:.1f}"),
    ("OPP_FG3_PCT", "Opp. 3P%", "pct"),
)


def _fmt(value, fmt):
    if value is None:
        return "–"
    if fmt == "pct":
        return f"{100 * value:.1f}%"
    return fmt.format(value)


def tiles(league: dict | None, team_id: int) -> dict:
    row = (league or {}).get(str(team_id))
    if not row:
        return {}
    big = []
    for key, label, unit, icon, colour in TILES:
        value = row.get(key)
        shown = _fmt(value, "pct") if key.endswith("PCT") else (f"{value:+.1f}" if key == "NET_RATING" else _fmt(value, "{:.1f}"))
        sub = f"{row.get('FG3M', 0):.1f} threes a game" if key == "FG3_PCT" else None
        big.append({"key": key, "label": label, "unit": unit, "icon": icon, "colour": colour, "value": shown,
                    "rank": row.get(f"{key}_RANK"), "sub": sub})
    strip = [{"label": label, "value": _fmt(row.get(key), fmt), "rank": row.get(f"{key}_RANK")}
             for key, label, fmt in RANK_STRIP if row.get(key) is not None]
    return {"big": big, "strip": strip}


# ── Players: lines, MVP index, awards ─────────────────────────────────────

def game_score(r: dict) -> float:
    """Hollinger's Game Score; exact on per-game averages (a straight sum)."""
    return round(r["PTS"] + 0.4 * r["FGM"] - 0.7 * r["FGA"] - 0.4 * (r["FTA"] - r["FTM"]) + 0.7 * r["OREB"]
                 + 0.3 * r["DREB"] + r["STL"] + 0.7 * r["AST"] + 0.7 * r["BLK"] - 0.4 * r["PF"] - r["TOV"], 1)


def true_shooting(r: dict) -> float | None:
    tsa = 2 * (r["FGA"] + 0.44 * r["FTA"])
    return round(r["PTS"] / tsa, 3) if tsa else None


def player_lines(players: list[dict] | None, clutch_rows: list[dict] | None, roster: dict | None,
                 injuries: list[dict] | None, headshot) -> list[dict]:
    """One line per player: per-game stats, totals, Game Score, true
    shooting, clutch totals, roster facts and injury status."""
    clutch_by = {r["PLAYER_ID"]: r for r in clutch_rows or []}
    roster_by = {r.get("PLAYER_ID"): r for r in (roster or {}).get("players") or []}
    from espn_nba_league import name_key
    hurt = {name_key(i.get("name")): i.get("status") for i in injuries or []}
    lines = []
    for r in players or []:
        pid = r["PLAYER_ID"]
        c = clutch_by.get(pid) or {}
        ro = roster_by.get(pid) or {}
        lines.append({
            "id": pid, "name": r["PLAYER_NAME"], "headshot": headshot(pid, r["PLAYER_NAME"]), "gp": r["GP"], "min": r["MIN"],
            "pts": r["PTS"], "reb": r["REB"], "ast": r["AST"], "stl": r["STL"], "blk": r["BLK"], "tov": r["TOV"],
            "fg_pct": r["FG_PCT"], "fg3_pct": r["FG3_PCT"], "ft_pct": r["FT_PCT"], "fg3m": r["FG3M"], "fg3a": r["FG3A"],
            "fta": r["FTA"], "pm": r["PLUS_MINUS"], "pm_total": round(r["PLUS_MINUS"] * r["GP"]),
            "min_total": round(r["MIN"] * r["GP"]), "dd2": r.get("DD2"), "td3": r.get("TD3"),
            "gs": game_score(r), "ts": true_shooting(r),
            "clutch_pts": c.get("PTS") or 0, "clutch_pm": c.get("PLUS_MINUS") or 0, "clutch_gp": c.get("GP") or 0,
            "clutch_fg": f"{c.get('FGM', 0)}-{c.get('FGA', 0)}" if c else None,
            "num": ro.get("NUM"), "pos": ro.get("POSITION"), "height": ro.get("HEIGHT"), "age": ro.get("AGE") or r.get("AGE"),
            "exp": ro.get("EXP"), "school": ro.get("SCHOOL"),
            "injury": hurt.get(name_key(r["PLAYER_NAME"])),
        })
    lines.sort(key=lambda p: -p["pts"])
    return lines


def _scale(values: dict) -> dict:
    lo, hi = min(values.values()), max(values.values())
    return {k: (v - lo) / (hi - lo) if hi > lo else 0.5 for k, v in values.items()}


def mvp_race(lines: list[dict], team_gp: int, top: int = 3) -> list[dict]:
    """Owner decision D1: 60% average Game Score, 20% clutch (clutch points
    and clutch plus-minus a game), 20% accuracy (true shooting). Each part
    is scaled within the team; players need a third of the team's games."""
    eligible = [p for p in lines if p["gp"] >= max(1, team_gp / 3) and p["ts"] is not None]
    if not eligible:
        return []
    gs = _scale({p["id"]: p["gs"] for p in eligible})
    cl = _scale({p["id"]: (p["clutch_pts"] + p["clutch_pm"]) / max(p["gp"], 1) for p in eligible})
    ts = _scale({p["id"]: p["ts"] for p in eligible})
    out = []
    for p in eligible:
        index = 0.6 * gs[p["id"]] + 0.2 * cl[p["id"]] + 0.2 * ts[p["id"]]
        out.append({**p, "mvp": round(100 * index), "parts": {"gs": round(100 * gs[p["id"]]), "clutch": round(100 * cl[p["id"]]),
                                                               "ts": round(100 * ts[p["id"]])}})
    out.sort(key=lambda p: -p["mvp"])
    return out[:top]


def awards(lines: list[dict], zones_by_player: dict, team_gp: int) -> list[dict]:
    """The specialists, each with the deciding number."""
    regular = [p for p in lines if p["gp"] >= max(1, team_gp / 3)] or lines
    out = []

    def add(key, title, icon, pool, score, value, detail):
        pool = [p for p in pool if score(p) is not None]
        if pool:
            best = max(pool, key=score)
            out.append({"key": key, "title": title, "icon": icon, "player": best, "value": value(best), "detail": detail(best)})

    add("scorer", "Top scorer", "ti-flame", regular, lambda p: p["pts"], lambda p: f"{p['pts']:.1f}", lambda p: "points a game")
    add("playmaker", "Playmaker", "ti-arrows-split", regular, lambda p: p["ast"], lambda p: f"{p['ast']:.1f}", lambda p: "assists a game")
    add("glass", "Glass cleaner", "ti-arrow-bar-up", regular, lambda p: p["reb"], lambda p: f"{p['reb']:.1f}", lambda p: "rebounds a game")
    add("defence", "Defensive anchor", "ti-shield", regular, lambda p: p["stl"] + p["blk"], lambda p: f"{p['stl'] + p['blk']:.1f}",
        lambda p: f"steals + blocks a game ({p['stl']:.1f} + {p['blk']:.1f})")
    by_minutes = sorted(lines, key=lambda p: -p["min"])
    bench = by_minutes[5:]
    add("sixth", "Sixth man", "ti-armchair", [p for p in bench if p["gp"] >= max(1, team_gp / 3)] or bench,
        lambda p: p["pts"], lambda p: f"{p['pts']:.1f}", lambda p: "points a game off the bench")
    add("iron", "Iron man", "ti-clock-hour-4", lines, lambda p: p["min_total"], lambda p: f"{p['min_total']}",
        lambda p: f"minutes ({p['min']:.1f} a game)")
    add("plusminus", "Plus-minus king", "ti-plus-minus", lines, lambda p: p["pm_total"], lambda p: f"{p['pm_total']:+d}",
        lambda p: "points better with him on the floor")
    add("clutch", "Clutch player", "ti-hourglass-high", lines, lambda p: p["clutch_pts"] if p["clutch_pts"] else None,
        lambda p: f"{p['clutch_pts']}", lambda p: f"clutch points ({p['clutch_fg']} FG, {p['clutch_pm']:+d})")
    add("sharp", "Sharpshooter", "ti-target-arrow", [p for p in lines if p["fg3a"] >= MIN_3PA_PER_GAME],
        lambda p: p["fg3_pct"], lambda p: f"{100 * p['fg3_pct']:.1f}%", lambda p: f"from three ({p['fg3m']:.1f} of {p['fg3a']:.1f} a game)")
    add("ft", "Free-throw ace", "ti-circle-dot", [p for p in lines if p["fta"] >= MIN_FTA_PER_GAME],
        lambda p: p["ft_pct"], lambda p: f"{100 * p['ft_pct']:.1f}%", lambda p: f"at the line ({p['fta']:.1f} attempts a game)")
    for key, title, icon, zone_keys in (("paint", "Paint beast", "ti-ball-basketball", ("RA", "PAINT")),
                                        ("mid", "Mid-range maestro", "ti-chart-dots", ("MID_L", "MID_C", "MID_R"))):
        pool = []
        for p in lines:
            made = sum(zones_by_player.get(p["id"], {}).get(z, (0, 0))[0] for z in zone_keys)
            att = sum(zones_by_player.get(p["id"], {}).get(z, (0, 0))[1] for z in zone_keys)
            if att >= MIN_ZONE_ATTEMPTS:
                pool.append({**p, "_m": made, "_a": att})
        add(key, title, icon, pool, lambda p: p["_m"] / p["_a"], lambda p: f"{100 * p['_m'] / p['_a']:.1f}%",
            lambda p: f"{p['_m']} of {p['_a']} {'at the rim and in the paint' if key == 'paint' else 'from mid-range'}")
    return out


# ── Shots: zones and points ───────────────────────────────────────────────

ZONES = (
    ("RA", "Restricted area"), ("PAINT", "Paint"), ("MID_L", "Mid-range left"), ("MID_C", "Mid-range centre"),
    ("MID_R", "Mid-range right"), ("C3_L", "Left corner three"), ("C3_R", "Right corner three"), ("ATB", "Above-the-break three"),
)


def zone_of(basic: str, area: str) -> str | None:
    if basic == "Restricted Area":
        return "RA"
    if basic == "In The Paint (Non-RA)":
        return "PAINT"
    if basic == "Mid-Range":
        if area in ("Left Side(L)", "Left Side Center(LC)"):
            return "MID_L"
        if area in ("Right Side(R)", "Right Side Center(RC)"):
            return "MID_R"
        return "MID_C"
    if basic == "Left Corner 3":
        return "C3_L"
    if basic == "Right Corner 3":
        return "C3_R"
    if basic == "Above the Break 3" and area != "Back Court(BC)":
        return "ATB"
    return None


def zones(shot_data: dict | None, lines: list[dict]) -> tuple[list[dict], dict]:
    """Team made/attempted per zone against the league, the zone leader
    (best % with 25+ attempts, else most makes) and the top three; plus
    {player_id: {zone: (made, att)}} for the awards."""
    if not shot_data:
        return [], {}
    team = defaultdict(lambda: [0, 0])
    per_player: dict = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for s in shot_data.get("shots") or []:
        z = zone_of(s.get("SHOT_ZONE_BASIC"), s.get("SHOT_ZONE_AREA"))
        if not z:
            continue
        made = int(s.get("SHOT_MADE_FLAG") or 0)
        team[z][0] += made
        team[z][1] += 1
        per_player[s["PLAYER_ID"]][z][0] += made
        per_player[s["PLAYER_ID"]][z][1] += 1
    league = defaultdict(lambda: [0, 0])
    for r in shot_data.get("league") or []:
        z = zone_of(r.get("SHOT_ZONE_BASIC"), r.get("SHOT_ZONE_AREA"))
        if z:
            league[z][0] += r.get("FGM") or 0
            league[z][1] += r.get("FGA") or 0
    by_id = {p["id"]: p for p in lines}
    out = []
    for key, label in ZONES:
        m, a = team[key]
        lm, la = league[key]
        pct = m / a if a else None
        lpct = lm / la if la else None
        cands = [(pid, zs[key][0], zs[key][1]) for pid, zs in per_player.items() if zs[key][1]]
        qualified = [c for c in cands if c[2] >= MIN_ZONE_ATTEMPTS]
        ranked = sorted(qualified, key=lambda c: -(c[1] / c[2])) if qualified else sorted(cands, key=lambda c: -c[1])
        top = [{"player": by_id.get(pid) or {"id": pid, "name": str(pid)}, "made": mm, "att": aa,
                "pct": round(100 * mm / aa)} for pid, mm, aa in ranked[:3]]
        out.append({"key": key, "label": label, "made": m, "att": a, "pct": round(100 * pct, 1) if pct is not None else None,
                    "league": round(100 * lpct, 1) if lpct is not None else None,
                    "diff": round(100 * (pct - lpct), 1) if pct is not None and lpct is not None else None,
                    "share": round(100 * a / max(1, sum(v[1] for v in team.values()))), "top": top,
                    "qualified": bool(qualified)})
    return out, {pid: {z: tuple(v) for z, v in zs.items()} for pid, zs in per_player.items()}


def shot_points(shot_data: dict | None) -> list[list]:
    """Compact shots for the binned chart: [x, y, made, player_id] in court
    feet (half court, rim at 25, 5.25; LOC_X/LOC_Y are tenths of feet)."""
    out = []
    for s in (shot_data or {}).get("shots") or []:
        x, y = 25 + (s.get("LOC_X") or 0) / 10, 5.25 + (s.get("LOC_Y") or 0) / 10
        if 0 <= x <= 50 and 0 <= y <= 47:
            out.append([round(x, 1), round(y, 1), int(s.get("SHOT_MADE_FLAG") or 0), s.get("PLAYER_ID"),
                        s.get("ACTION_TYPE") or "", s.get("PERIOD") or 0])
    return out


# ── Games: log, upcoming, quarters, splits ────────────────────────────────

def days_off(earlier_iso: str | None, later_iso: str | None) -> int | None:
    """Full days off between two games, on US calendar dates (ESPN times
    are UTC; an evening tip can fall on the next UTC day)."""
    from espn_nba import us_date
    a, b = us_date(earlier_iso), us_date(later_iso)
    if not a or not b:
        return None
    gap = (datetime.strptime(b, "%Y%m%d") - datetime.strptime(a, "%Y%m%d")).days
    return max(0, gap - 1)


def _eat(iso: str | None, fmt: str = "%a %d %b") -> str:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(EAT).strftime(fmt)
    except (TypeError, ValueError):
        return ""


def game_log(schedule: list[dict], code: str, boards: dict, picks: dict, conf_of: dict) -> list[dict]:
    """Played games, oldest first: result, score, margin, top scorer,
    quarters (from the ESPN scoreboard of that date) and our pick."""
    from espn_nba import us_date
    out = []
    prev = None
    for g in schedule or []:
        if code not in (g["home"], g["away"]) or g["state"] != "post" or g.get("home_score") is None:
            continue
        home = g["home"] == code
        opp = g["away"] if home else g["home"]
        us, them = (g["home_score"], g["away_score"]) if home else (g["away_score"], g["home_score"])
        date = us_date(g["date"])
        board = next((b for b in boards.get(date) or [] if {b["home"]["code"], b["away"]["code"]} == {g["home"], g["away"]}), None)
        side = (board["home"] if board and board["home"]["code"] == code else board["away"]) if board else None
        other = (board["away"] if board and board["home"]["code"] == code else board["home"]) if board else None
        top = (side or {}).get("leaders", {}).get("points") if side else None
        rest = days_off(prev, g["date"]) if prev else None
        prev = g["date"]
        pick = picks.get((date, opp))
        out.append({"date": _eat(g["date"]), "iso": g["date"], "opp": opp, "home": home, "us": us, "them": them,
                    "won": us > them, "margin": us - them, "note": g.get("note"),
                    "top": {"name": top.get("short"), "value": top.get("value")} if top else None,
                    "quarters": side.get("quarters") if side else None, "opp_quarters": other.get("quarters") if other else None,
                    "rest": rest, "opp_conf": conf_of.get(opp), "pick": pick})
    return out


def upcoming(schedule: list[dict], code: str, predict, n: int = 5) -> list[dict]:
    out = []
    games = [g for g in schedule or [] if code in (g["home"], g["away"])]
    last_played = None
    for g in games:
        if g["state"] == "post":
            last_played = g["date"]
            continue
        home = g["home"] == code
        opp = g["away"] if home else g["home"]
        rest = days_off(last_played, g["date"]) if last_played else None
        p = predict(g["home"], g["away"])
        ours = (p if home else 1 - p) if p is not None else None
        out.append({"date": _eat(g["date"], "%a %d %b · %H:%M"), "iso": g["date"], "opp": opp, "home": home, "note": g.get("note"),
                    "rest": rest, "p": round(100 * ours) if ours is not None else None, "live": g["state"] == "in"})
        last_played = g["date"]
        if len(out) >= n:
            break
    return out


def quarter_profile(log: list[dict]) -> list[dict] | None:
    rows = [g for g in log if g.get("quarters") and g.get("opp_quarters")]
    if not rows:
        return None
    out = []
    for q in range(4):
        us = [g["quarters"][q] for g in rows if len(g["quarters"]) > q and g["quarters"][q] is not None]
        them = [g["opp_quarters"][q] for g in rows if len(g["opp_quarters"]) > q and g["opp_quarters"][q] is not None]
        if us and them:
            won = sum(1 for g in rows if len(g["quarters"]) > q and len(g["opp_quarters"]) > q
                      and (g["quarters"][q] or 0) > (g["opp_quarters"][q] or 0))
            out.append({"q": f"Q{q + 1}", "for": round(sum(us) / len(us), 1), "against": round(sum(them) / len(them), 1),
                        "won": won, "games": len(rows)})
    for row in out:
        row["net"] = round(row["for"] - row["against"], 1)
    if out:
        best = max(out, key=lambda r: r["net"])
        worst = min(out, key=lambda r: r["net"])
        best["best"] = True
        worst["worst"] = True
    return out


def game_states(log: list[dict]) -> dict | None:
    """Record when leading, trailing or tied after Q1, Q2 (half) and Q3,
    plus comeback wins and blown leads after three quarters and the
    biggest deficit overcome after any quarter."""
    rows = [g for g in log if g.get("quarters") and g.get("opp_quarters") and len(g["quarters"]) >= 3
            and len(g["opp_quarters"]) >= 3]
    if not rows:
        return None
    out = []
    best_comeback = None
    for q, label in ((1, "After Q1"), (2, "At half"), (3, "After Q3")):
        lead = {"ahead": [0, 0], "behind": [0, 0], "level": [0, 0]}
        for g in rows:
            us, them = sum(x or 0 for x in g["quarters"][:q]), sum(x or 0 for x in g["opp_quarters"][:q])
            key = "ahead" if us > them else "behind" if us < them else "level"
            lead[key][0 if g["won"] else 1] += 1
            if g["won"] and us < them and (best_comeback is None or them - us > best_comeback["deficit"]):
                best_comeback = {"deficit": them - us, "after": label, "opp": g["opp"], "date": g["date"]}
        out.append({"label": label, **{k: {"w": v[0], "l": v[1]} for k, v in lead.items()}})
    after_q3 = out[-1]
    return {"rows": out, "comebacks": after_q3["behind"]["w"], "blown": after_q3["ahead"]["l"],
            "best_comeback": best_comeback, "games": len(rows)}


def our_splits(log: list[dict], nba_splits: list[dict] | None) -> list[dict]:
    """Records by situation: NBA.com's groups plus ours from the game log."""
    def rec(rows):
        w = sum(1 for g in rows if g["won"])
        return {"w": w, "l": len(rows) - w, "pct": round(100 * w / len(rows)) if rows else None}
    groups = []
    by = {(r["GROUP_SET"], r["GROUP_VALUE"]): r for r in nba_splits or []}
    for gs, gv, label in (("Location", "Home", "At home"), ("Location", "Road", "On the road")):
        r = by.get((gs, gv))
        if r:
            groups.append({"label": label, "w": r["W"], "l": r["L"], "pct": round(100 * r["W_PCT"])})
    rows = [
        ("Close games (5 or fewer)", [g for g in log if abs(g["margin"]) <= 5]),
        ("Blowouts (15+)", [g for g in log if abs(g["margin"]) >= 15]),
        ("v Eastern teams", [g for g in log if g["opp_conf"] == "East"]),
        ("v Western teams", [g for g in log if g["opp_conf"] == "West"]),
        ("Back-to-backs", [g for g in log if g["rest"] == 0]),
        ("After a loss", [g for i, g in enumerate(log) if i and not log[i - 1]["won"]]),
        ("Scoring 120+", [g for g in log if g["us"] >= 120]),
        ("Held under 105", [g for g in log if g["them"] < 105]),
    ]
    for label, rs in rows:
        if rs:
            groups.append({"label": label, **rec(rs)})
    for gs, prefix in (("Month", ""), ("Days Rest", "")):
        for (g_set, gv), r in by.items():
            if g_set == gs and r["GP"]:
                groups.append({"label": gv, "w": r["W"], "l": r["L"], "pct": round(100 * r["W_PCT"]), "minor": True})
    return groups


def neighbours(table: dict, code: str, n: int = 3) -> tuple[str | None, list[dict]]:
    for conf, rows in (table or {}).items():
        codes = [r["code"] for r in rows]
        if code in codes:
            i = codes.index(code)
            return conf, rows[max(0, i - n): i + n + 1]
    return None, []


def history_chart(seasons: list[dict], current: dict | None) -> dict:
    rows = [{"season": s["season_year"], "w": s["wins"], "l": s["losses"],
             "pct": round(100 * s["wins"] / max(1, s["wins"] + s["losses"]), 1)} for s in seasons or []]
    rows.sort(key=lambda r: r["season"])
    if current and (current.get("wins") or current.get("losses")):
        rows.append({"season": "2026-27", "w": current["wins"], "l": current["losses"], "current": True,
                     "pct": round(100 * current["wins"] / max(1, current["wins"] + current["losses"]), 1)})
    if not rows:
        return {}
    full = [r for r in rows if not r.get("current")]
    best = max(full, key=lambda r: r["pct"]) if full else None
    worst = min(full, key=lambda r: r["pct"]) if full else None
    return {"rows": rows, "best": best, "worst": worst,
            "winning": sum(1 for r in full if r["pct"] > 50), "seasons": len(full)}
