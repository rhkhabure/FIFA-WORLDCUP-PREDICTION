"""Sections of the NBA player page (NBA player page plan P2, 2026-12-05).

Pure functions over NBA.com stats (nba_player_stats), ESPN schedules and
our own data. Percentiles and ranks use qualified players: 10+ games and
15+ minutes a game (owner decision D1).
"""

from __future__ import annotations

from datetime import datetime

from nba_team_view import game_score

MIN_GP = 10
MIN_MIN = 15.0


# ── Pools, ranks and percentiles ──────────────────────────────────────────

def qualified(league: dict | None) -> dict:
    return {pid: r for pid, r in (league or {}).items() if (r.get("GP") or 0) >= MIN_GP and (r.get("MIN") or 0) >= MIN_MIN}


def standing(value, pool_values: list, higher_better: bool = True) -> dict | None:
    """Rank (1 = best) and percentile (share of the pool this value beats)."""
    vals = [v for v in pool_values if v is not None]
    if value is None or not vals:
        return None
    better = sum(1 for v in vals if (v > value if higher_better else v < value))
    worse = sum(1 for v in vals if (v < value if higher_better else v > value))
    return {"rank": better + 1, "pool": len(vals), "pct": round(100 * worse / max(1, len(vals) - 1)) if len(vals) > 1 else 100}


TILES = (("PTS", "Points", "a game", "#ff1f4b", True, "{:.1f}"), ("REB", "Rebounds", "a game", "#8b3dff", True, "{:.1f}"),
         ("AST", "Assists", "a game", "#2f6bff", True, "{:.1f}"), ("TS_PCT", "True shooting", "points per shot, threes and free throws counted", "#00b86b", True, "pct"),
         ("PLUS_MINUS", "Plus-minus", "a game with him on the floor", "#ffc21a", True, "{:+.1f}"))


def _fmt(value, fmt):
    if value is None:
        return "–"
    return f"{100 * value:.1f}%" if fmt == "pct" else fmt.format(value)


def rank_tiles(league: dict | None, pid) -> list[dict]:
    me = (league or {}).get(str(pid))
    pool = qualified(league)
    if not me:
        return []
    out = []
    for key, label, unit, colour, higher, fmt in TILES:
        st = standing(me.get(key), [r.get(key) for r in pool.values()], higher)
        out.append({"label": label, "unit": unit, "colour": colour, "value": _fmt(me.get(key), fmt), "st": st,
                    "qualified": str(pid) in pool})
    return out


DNA = (
    ("Scoring", "points a game", lambda r: r.get("PTS"), True, "{:.1f}"),
    ("Playmaking", "assists a game", lambda r: r.get("AST"), True, "{:.1f}"),
    ("Rebounding", "of available rebounds", lambda r: r.get("REB_PCT"), True, "pct"),
    ("Defence", "steals + blocks a game", lambda r: (r.get("STL") or 0) + (r.get("BLK") or 0), True, "{:.1f}"),
    ("Efficiency", "true shooting", lambda r: r.get("TS_PCT"), True, "pct"),
    ("Three volume", "three-point attempts a game", lambda r: r.get("FG3A"), True, "{:.1f}"),
    ("Three accuracy", "from three (2+ attempts a game)", lambda r: r.get("FG3_PCT") if (r.get("FG3A") or 0) >= 2 else None, True, "pct"),
    ("Getting to the line", "free throws per shot attempt", lambda r: (r.get("FTA") or 0) / r["FGA"] if r.get("FGA") else None, True, "pct"),
    ("Ball security", "turnovers per 100 plays he uses (lower is better)", lambda r: r.get("TM_TOV_PCT"), False, "{:.1f}"),
    ("Workload", "minutes a game", lambda r: r.get("MIN"), True, "{:.1f}"),
    ("Usage", "of team plays used while on the floor", lambda r: r.get("USG_PCT"), True, "pct"),
    ("Impact (PIE)", "share of game events he produces", lambda r: r.get("PIE"), True, "pct"),
)


def dna(league: dict | None, pid) -> list[dict]:
    me = (league or {}).get(str(pid))
    if not me:
        return []
    pool = list(qualified(league).values())
    out = []
    for label, unit, get, higher, fmt in DNA:
        value = get(me)
        st = standing(value, [get(r) for r in pool], higher)
        if st:
            out.append({"label": label, "unit": unit, "value": _fmt(value, fmt), "pct": st["pct"], "rank": st["rank"], "pool": st["pool"]})
    return out


# ── Tracking ──────────────────────────────────────────────────────────────

TRACK_CARDS = (
    ("Drives", "ti-steering-wheel", "Drives", [("DRIVES", "drives a game", "{:.1f}", True), ("DRIVE_FG_PCT", "FG% on drives", "pct", True),
                                              ("DRIVE_PTS", "points from drives", "{:.1f}", True)]),
    ("Catch and shoot", "ti-hand-grab", "CatchShoot", [("CATCH_SHOOT_FGA", "attempts a game", "{:.1f}", True),
                                                        ("CATCH_SHOOT_FG3_PCT", "from three", "pct", True), ("CATCH_SHOOT_EFG_PCT", "effective FG%", "pct", True)]),
    ("Pull-ups", "ti-arrow-big-up-line", "PullUpShot", [("PULL_UP_FGA", "attempts a game", "{:.1f}", True),
                                                        ("PULL_UP_FG3_PCT", "from three", "pct", True), ("PULL_UP_EFG_PCT", "effective FG%", "pct", True)]),
    ("Passing", "ti-arrows-split", "Passing", [("POTENTIAL_AST", "potential assists", "{:.1f}", True),
                                               ("AST_POINTS_CREATED", "points created by assists", "{:.1f}", True), ("PASSES_MADE", "passes a game", "{:.1f}", True)]),
    ("Rim protection", "ti-shield", "Defense", [("DEF_RIM_FGA", "shots defended at the rim", "{:.1f}", True),
                                               ("DEF_RIM_FG_PCT", "opponents' FG% at the rim (lower is better)", "pct", False), ("BLK", "blocks a game", "{:.1f}", True)]),
    ("Engine", "ti-run", "SpeedDistance", [("DIST_MILES", "miles a game", "{:.2f}", True), ("AVG_SPEED", "average speed (mph)", "{:.2f}", True),
                                           ("DIST_MILES_DEF", "miles on defence", "{:.2f}", True)]),
)


def tracking_cards(tracking: dict | None, league: dict | None, pid) -> list[dict]:
    me = (tracking or {}).get(str(pid))
    if not me:
        return []
    pool_ids = set(qualified(league))
    out = []
    for title, icon, measure, stats in TRACK_CARDS:
        row = me.get(measure)
        if not row:
            continue
        pool = [t[measure] for p, t in (tracking or {}).items() if p in pool_ids and measure in t]
        items = []
        for key, label, fmt, higher in stats:
            value = row.get(key)
            if value is None:
                continue
            st = standing(value, [r.get(key) for r in pool], higher)
            items.append({"label": label, "value": _fmt(value, fmt), "pct": st["pct"] if st else None})
        if items:
            out.append({"title": title, "icon": icon, "items": items})
    return out


# ── Shooting splits ───────────────────────────────────────────────────────

def shooting(split: dict | None) -> dict:
    if not split:
        return {}
    dist = [{"label": r["GROUP_VALUE"].replace(" ft.", " ft"), "m": r["FGM"], "a": r["FGA"], "pct": round(100 * r["FG_PCT"], 1)}
            for r in split.get("Shot5FTPlayerDashboard") or [] if r.get("FGA")]
    assisted = {r["GROUP_VALUE"]: r["FGM"] for r in split.get("AssitedShotPlayerDashboard") or []}
    made = sum(assisted.values()) or 0
    by = [{"name": " ".join(reversed(r["PLAYER_NAME"].split(", "))), "id": r["PLAYER_ID"], "fgm": r["FGM"], "fg3m": r["FG3M"]}
          for r in sorted(split.get("AssistedBy") or [], key=lambda r: -r["FGM"])[:5]]
    types = [{"label": r["GROUP_VALUE"], "m": r["FGM"], "a": r["FGA"], "pct": round(100 * r["FG_PCT"], 1)}
             for r in sorted(split.get("ShotTypeSummaryPlayerDashboard") or [], key=lambda r: -r["FGA"]) if r.get("FGA")]
    return {"distance": dist, "assisted": assisted.get("Assisted", 0), "unassisted": assisted.get("Unassisted", 0),
            "assisted_pct": round(100 * assisted.get("Assisted", 0) / made) if made else None, "assisted_by": by, "types": types[:8]}


# ── Game log and form ─────────────────────────────────────────────────────

def _date(text: str):
    try:
        return datetime.strptime(text, "%b %d, %Y")
    except (TypeError, ValueError):
        return None


def game_log(rows: list[dict] | None) -> dict:
    """Oldest first, with a five-game rolling scoring average, heat
    relative to his season average and the three best games."""
    games = sorted(rows or [], key=lambda r: _date(r["GAME_DATE"]) or datetime.min)
    if not games:
        return {"games": [], "best": [], "avg": None}
    avg = sum(g["PTS"] for g in games) / len(games)
    out = []
    for i, g in enumerate(games):
        window = games[max(0, i - 4): i + 1]
        matchup = g["MATCHUP"]
        home = " vs. " in matchup
        opp = matchup.split(" vs. " if home else " @ ")[-1].strip()
        line = {**g, "FGM": g["FGM"], "FGA": g["FGA"], "FTA": g["FTA"], "FTM": g["FTM"], "OREB": g["OREB"], "DREB": g["DREB"]}
        d = _date(g["GAME_DATE"])
        out.append({"id": g["Game_ID"], "date": d.strftime("%a %d %b") if d else g["GAME_DATE"], "us_date": d.strftime("%Y%m%d") if d else None,
                    "team": matchup[:3], "opp": opp, "home": home, "won": g["WL"] == "W",
                    "min": g["MIN"], "pts": g["PTS"], "reb": g["REB"], "ast": g["AST"], "stl": g["STL"], "blk": g["BLK"], "tov": g["TOV"],
                    "fg": f"{g['FGM']}-{g['FGA']}", "fg3": f"{g['FG3M']}-{g['FG3A']}", "ft": f"{g['FTM']}-{g['FTA']}",
                    "pm": g["PLUS_MINUS"], "gs": game_score(line), "roll": round(sum(w["PTS"] for w in window) / len(window), 1),
                    "heat": max(-2, min(2, round((g["PTS"] - avg) / max(4, avg * 0.25))))})
    best = sorted(out, key=lambda g: -g["gs"])[:3]
    return {"games": out, "best": [b["id"] for b in best], "avg": round(avg, 1), "max": max(g["pts"] for g in out)}


def form(lastn: dict | None) -> list[dict]:
    out = []
    for r in (lastn or {}).get("rows") or []:
        name = r.get("GROUP_SET")
        if name in ("Overall", "Last 5 Games", "Last 10 Games", "Last 20 Games") and r.get("GP"):
            gp = r["GP"]                       # NBA.com sends season totals here
            out.append({"label": "Season" if name == "Overall" else name.replace(" Games", ""), "gp": gp,
                        "pts": round(r["PTS"] / gp, 1), "reb": round(r["REB"] / gp, 1), "ast": round(r["AST"] / gp, 1),
                        "fg": round(100 * r["FG_PCT"], 1), "fg3": round(100 * r["FG3_PCT"], 1),
                        "pm": round(r["PLUS_MINUS"] / gp, 1)})
    return out


def splits(general: dict | None, clutch: dict | None) -> dict:
    rows = []
    wanted = (("Location", "Home", "At home"), ("Location", "Road", "On the road"), ("Wins/Losses", "Wins", "In wins"),
              ("Wins/Losses", "Losses", "In losses"), ("Starting Position", "Starters", "As a starter"),
              ("Starting Position", "Bench", "Off the bench"))
    by = {(r.get("GROUP_SET"), r.get("GROUP_VALUE")): r for r in (general or {}).get("rows") or []}
    for gs, gv, label in wanted:
        r = by.get((gs, gv))
        if r and r.get("GP"):
            rows.append(_split_row(label, r))
    for (gs, gv), r in by.items():
        if gs in ("Month", "Days Rest") and r.get("GP"):
            rows.append({**_split_row(gv, r), "minor": True})
    cl = next((r for r in (clutch or {}).get("rows") or [] if r.get("GROUP_SET") == "Last 5 MIN <= 5 PTS"), None)
    clutch_line = None
    if cl and cl.get("GP"):
        clutch_line = {"gp": cl["GP"], "pts": cl["PTS"], "fg": f"{cl['FGM']}-{cl['FGA']}",
                       "fg_pct": round(100 * cl["FG_PCT"], 1) if cl.get("FGA") else None, "pm": cl["PLUS_MINUS"],
                       "w": cl.get("W"), "l": cl.get("L"), "ast": cl["AST"], "tov": cl["TOV"]}
    return {"rows": rows, "clutch": clutch_line}


def _split_row(label, r):
    gp = r["GP"]                               # season totals: per game here
    per = lambda k: round((r.get(k) or 0) / gp, 1)
    return {"label": label, "gp": gp, "pts": per("PTS"), "reb": per("REB"), "ast": per("AST"),
            "fg": round(100 * r["FG_PCT"], 1) if r.get("FGA") else None, "pm": per("PLUS_MINUS")}


# ── With and without him ──────────────────────────────────────────────────

def with_without(player_games: list[dict], team_schedule: list[dict] | None, team_code: str) -> dict | None:
    """His team's record in games he played and games he missed, counted
    from his first game for this team (owner decision D4: simple records,
    not cause and effect)."""
    from espn_nba import us_date
    mine = [g for g in player_games if g["team"] == team_code]
    if not mine or not team_schedule:
        return None
    played_dates = {g["us_date"] for g in mine}
    first = min(played_dates)
    rows = {"with": [], "without": []}
    for g in team_schedule:
        if team_code not in (g["home"], g["away"]) or g["state"] != "post" or g.get("home_score") is None:
            continue
        d = us_date(g["date"])
        if d is None or d < first:
            continue
        home = g["home"] == team_code
        us, them = (g["home_score"], g["away_score"]) if home else (g["away_score"], g["home_score"])
        rows["with" if d in played_dates else "without"].append((us, them))

    def summary(rs):
        if not rs:
            return None
        w = sum(1 for us, them in rs if us > them)
        return {"gp": len(rs), "w": w, "l": len(rs) - w, "pct": round(100 * w / len(rs)),
                "pf": round(sum(us for us, _ in rs) / len(rs), 1), "pa": round(sum(t for _, t in rs) / len(rs), 1),
                "diff": round(sum(us - t for us, t in rs) / len(rs), 1)}
    return {"with": summary(rows["with"]), "without": summary(rows["without"])}


# ── Career ────────────────────────────────────────────────────────────────

def career(profile: dict | None, team_colour) -> dict:
    """Seasons with traded years combined (one line, the teams listed
    under it), a points-per-game chart, totals and highs."""
    rows = (profile or {}).get("SeasonTotalsRegularSeason") or []
    by_season: dict[str, list] = {}
    for r in rows:
        by_season.setdefault(r["SEASON_ID"], []).append(r)
    seasons = []
    for sid, rs in by_season.items():
        total = next((r for r in rs if r.get("TEAM_ABBREVIATION") == "TOT"), None)
        parts = [r for r in rs if r.get("TEAM_ABBREVIATION") != "TOT"]
        main = total or parts[0]
        gp = main["GP"] or 0
        last_team = parts[-1] if parts else main
        seasons.append({"season": sid, "teams": [p["TEAM_ABBREVIATION"] for p in parts],
                        "team_id": last_team.get("TEAM_ID"), "colour": team_colour(last_team.get("TEAM_ID")),
                        "gp": gp, "gs": main.get("GS"), "age": main.get("PLAYER_AGE"),
                        "ppg": round(main["PTS"] / gp, 1) if gp else 0, "rpg": round(main["REB"] / gp, 1) if gp else 0,
                        "apg": round(main["AST"] / gp, 1) if gp else 0, "mpg": round(main["MIN"] / gp, 1) if gp else 0,
                        "fg": round(100 * main["FG_PCT"], 1) if main.get("FG_PCT") is not None else None,
                        "fg3": round(100 * main["FG3_PCT"], 1) if main.get("FG3_PCT") is not None else None,
                        "parts": [{"team": p["TEAM_ABBREVIATION"], "gp": p["GP"], "ppg": round(p["PTS"] / p["GP"], 1) if p["GP"] else 0}
                                  for p in parts] if len(parts) > 1 else []})
    seasons.sort(key=lambda s: s["season"])
    totals = ((profile or {}).get("CareerTotalsRegularSeason") or [{}])[0]
    gp = totals.get("GP") or 0
    stints = []
    for s in seasons:
        for team in s["teams"]:
            if stints and stints[-1]["team"] == team:
                stints[-1]["to"] = s["season"]
            else:
                stints.append({"team": team, "from": s["season"], "to": s["season"]})
    playoff = ((profile or {}).get("CareerTotalsPostSeason") or [{}])[0]
    return {"seasons": seasons, "max_ppg": max((s["ppg"] for s in seasons), default=0), "stints": stints,
            "totals": {"gp": gp, "pts": totals.get("PTS"), "reb": totals.get("REB"), "ast": totals.get("AST"),
                       "ppg": round(totals["PTS"] / gp, 1) if gp else None, "rpg": round(totals["REB"] / gp, 1) if gp else None,
                       "apg": round(totals["AST"] / gp, 1) if gp else None} if gp else None,
            "playoffs": {"gp": playoff.get("GP"), "ppg": round(playoff["PTS"] / playoff["GP"], 1)} if playoff.get("GP") else None,
            "career_highs": _highs((profile or {}).get("CareerHighs")), "season_highs": _highs((profile or {}).get("SeasonHighs"))}


HIGH_LABELS = {"PTS": "Points", "REB": "Rebounds", "AST": "Assists", "STL": "Steals", "BLK": "Blocks", "FGM": "Field goals",
               "FG3M": "Threes", "FTM": "Free throws", "MIN": "Minutes", "OREB": "Off. rebounds", "DREB": "Def. rebounds"}


def _highs(rows) -> list[dict]:
    out = []
    seen = set()
    for r in rows or []:
        stat = r.get("STAT")
        if stat in HIGH_LABELS and stat not in seen:
            seen.add(stat)
            out.append({"label": HIGH_LABELS[stat], "value": r.get("STAT_VALUE"), "vs": r.get("VS_TEAM_ABBREVIATION"),
                        "date": (r.get("GAME_DATE") or "").title()})
    order = list(HIGH_LABELS)
    return sorted(out, key=lambda h: order.index(next(k for k, v in HIGH_LABELS.items() if v == h["label"])))


# ── Honours ───────────────────────────────────────────────────────────────

AWARD_ORDER = ("NBA Champion", "NBA Most Valuable Player", "NBA Finals Most Valuable Player", "All-NBA", "NBA All-Star",
               "All-Defensive Team", "NBA Rookie of the Year", "All-Rookie Team", "NBA Clutch Player of the Year",
               "NBA Sporting News Rookie of the Year", "NBA Player of the Month", "NBA Player of the Week",
               "NBA Rookie of the Month", "NBA In-Season Tournament All-Tournament", "NBA Cup All-Tournament Team")


def honours(awards: list[dict] | None) -> list[dict]:
    groups: dict[str, list] = {}
    for a in awards or []:
        desc = a.get("DESCRIPTION") or ""
        label = desc
        if desc == "All-NBA" and a.get("ALL_NBA_TEAM_NUMBER"):
            label = "All-NBA"
        groups.setdefault(label, []).append(a.get("SEASON"))
    out = []
    for label, seasons in groups.items():
        rank = next((i for i, k in enumerate(AWARD_ORDER) if k.lower() in label.lower()), len(AWARD_ORDER))
        out.append({"label": label, "count": len(seasons), "seasons": sorted({s for s in seasons if s}), "rank": rank,
                    "major": rank <= 6})
    out.sort(key=lambda h: (h["rank"], -h["count"]))
    return out


def big_nights(games: list[dict]) -> list[dict]:
    """His team's record on his big nights: 30+ and 40+ points, shooting
    50%+ (10+ attempts), a triple-double, and when he scores under 20."""
    def made_att(text):
        try:
            m, a = text.split("-")
            return int(m), int(a)
        except (ValueError, AttributeError):
            return 0, 0

    def triple(g):
        return sum(1 for k in ("pts", "reb", "ast", "stl", "blk") if (g.get(k) or 0) >= 10) >= 3
    rows = [("Scores 30+", [g for g in games if g["pts"] >= 30]), ("Scores 40+", [g for g in games if g["pts"] >= 40]),
            ("Shoots 50%+ (10+ shots)", [g for g in games if made_att(g["fg"])[1] >= 10 and made_att(g["fg"])[0] * 2 >= made_att(g["fg"])[1]]),
            ("Triple-double", [g for g in games if triple(g)]), ("Scores under 20", [g for g in games if g["pts"] < 20])]
    out = []
    for label, rs in rows:
        if rs:
            w = sum(1 for g in rs if g["won"])
            out.append({"label": label, "gp": len(rs), "w": w, "l": len(rs) - w, "pct": round(100 * w / len(rs))})
    return out
