"""Sections of the NBA Teams page (NBA teams plan T3/T4), as pure functions.

Inputs: ESPN standings and the league schedule (espn_nba_league), our Elo
(``elo_fn(nba_team_id)``), the stored simulation (nba_season_sim) and the
injury lists. Everything is keyed by NBA tricode.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from constants import NBA_CONFERENCES, NBA_TEAMS
from nba_season_sim import blend_rating, p_home, projected_bracket, series_odds

EAT = timezone(timedelta(hours=3))
CODE_TO_ID = {t["tricode"]: tid for tid, t in NBA_TEAMS.items()}


def _eat(iso: str | None, fmt: str = "%a %d %b · %H:%M") -> str:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(EAT).strftime(fmt)
    except (TypeError, ValueError):
        return ""


def regular_games(schedule: list[dict]) -> list[dict]:
    """Regular-season games (the Cup final does not count in the standings)."""
    return [g for g in schedule or [] if g.get("season_type") == 2 and "Championship" not in (g.get("note") or "")]


def ratings(table: dict, elo_fn) -> dict:
    """Simulation rating per team code: Elo blended with point differential."""
    out = {}
    for rows in (table or {}).values():
        for r in rows:
            if not r.get("team_id"):
                continue
            games = (r.get("wins") or 0) + (r.get("losses") or 0)
            out[r["code"]] = blend_rating(elo_fn(r["team_id"]), r.get("diff"), games)
    return out


def sim_inputs(table: dict, schedule: list[dict], elo_fn):
    """(teams, played, remaining) for nba_season_sim.simulate."""
    rate = ratings(table, elo_fn)
    teams = {}
    for conf, rows in (table or {}).items():
        for r in rows:
            if r.get("team_id") in NBA_TEAMS:
                teams[r["code"]] = {"conf": conf, "div": NBA_TEAMS[r["team_id"]]["division"], "elo": rate[r["code"]],
                                    "wins": r.get("wins") or 0, "losses": r.get("losses") or 0}
    reg = regular_games(schedule)
    played = [{"home": g["home"], "away": g["away"], "home_won": (g["home_score"] or 0) > (g["away_score"] or 0)}
              for g in reg if g["state"] == "post" and g.get("home_score") is not None]
    remaining = [g for g in reg if g["state"] != "post"]
    return teams, played, remaining


def form_and_next(schedule: list[dict], code: str, n: int = 10) -> tuple[list[dict], dict | None]:
    """Last ``n`` results (oldest first) and the next game of one team."""
    mine = [g for g in schedule or [] if code in (g["home"], g["away"])]
    done = [g for g in mine if g["state"] == "post" and g.get("home_score") is not None]
    form = []
    for g in done[-n:]:
        home = g["home"] == code
        us, them = (g["home_score"], g["away_score"]) if home else (g["away_score"], g["home_score"])
        form.append({"result": "W" if us > them else "L", "opp": g["away"] if home else g["home"],
                     "at": "vs" if home else "@", "score": f"{us}-{them}", "date": _eat(g["date"], "%d %b")})
    upcoming = next((g for g in mine if g["state"] != "post"), None)
    nxt = None
    if upcoming:
        home = upcoming["home"] == code
        nxt = {"opp": upcoming["away"] if home else upcoming["home"], "home": home, "when": _eat(upcoming["date"]),
               "date": upcoming["date"], "note": upcoming.get("note"), "live": upcoming["state"] == "in"}
    return form, nxt


def cup_bracket(schedule: list[dict], rate: dict) -> dict | None:
    """The NBA Cup knockout rounds (quarterfinals, semifinals, final)."""
    rounds = {"Quarterfinals": [], "Semifinals": [], "Championship": []}
    for g in schedule or []:
        note = g.get("note") or ""
        if not note.startswith("NBA Cup"):
            continue
        for name in rounds:
            if name in note:
                rounds[name].append(_cup_game(g, rate))
    if not any(rounds.values()):
        return None
    conf = {t["tricode"]: t["conference"] for t in NBA_TEAMS.values()}
    qf = rounds["Quarterfinals"]
    return {"east": [g for g in qf if conf.get(g["home"]) == "East"], "west": [g for g in qf if conf.get(g["home"]) == "West"],
            "semis": rounds["Semifinals"], "final": rounds["Championship"],
            "east_semi": [g for g in rounds["Semifinals"] if conf.get(g["home"]) == "East"],
            "west_semi": [g for g in rounds["Semifinals"] if conf.get(g["home"]) == "West"]}


def _cup_game(g: dict, rate: dict) -> dict:
    ph = p_home(rate.get(g["home"], 1500), rate.get(g["away"], 1500)) if g["home"] in rate and g["away"] in rate else None
    winner = None
    if g["state"] == "post" and g.get("home_score") is not None:
        winner = g["home"] if g["home_score"] > g["away_score"] else g["away"]
    return {**g, "when": _eat(g["date"]), "p_home": round(100 * ph) if ph is not None else None, "winner": winner}


ROUND_RE = re.compile(r"^(.*?)\s*-\s*Game\s*\d+", re.I)


def playoff_series(schedule: list[dict], rate: dict) -> list[dict] | None:
    """Real play-in games and playoff series once the post-season starts
    (ESPN season types 3 and 5), grouped by round, each with the series
    score and our chance of winning it from here."""
    post = [g for g in schedule or [] if g.get("season_type") in (3, 5)]
    if not post:
        return None
    series: dict = {}
    for g in post:
        note = g.get("note") or ""
        match = ROUND_RE.match(note)
        round_name = match.group(1) if match else (note or "Playoffs")
        key = (round_name, frozenset((g["home"], g["away"])))
        s = series.setdefault(key, {"round": round_name, "teams": sorted((g["home"], g["away"])), "games": [],
                                    "wins": {g["home"]: 0, g["away"]: 0}, "first_home": g["home"]})
        s["games"].append(g)
        if g["state"] == "post" and g.get("home_score") is not None:
            s["wins"][g["home"] if g["home_score"] > g["away_score"] else g["away"]] += 1
    out = []
    for s in series.values():
        a, b = s["teams"]
        high = s["first_home"]                                  # game 1 is at the higher seed
        low = b if high == a else a
        wh, wl = s["wins"][high], s["wins"][low]
        best_of = 1 if "Play-In" in s["round"] else 7
        done = max(wh, wl) >= (1 if best_of == 1 else 4)
        if high in rate and low in rate:
            p = (p_home(rate[high], rate[low]) if best_of == 1 else series_odds(rate, high, low, wh, wl))
        else:
            p = None
        leader = high if wh > wl else low if wl > wh else None
        status = ("won" if done else "leads") if leader else "tied"
        out.append({"round": s["round"], "high": high, "low": low, "wins_high": wh, "wins_low": wl, "best_of": best_of,
                    "done": done, "leader": leader, "status": status,
                    "p_high": round(100 * p) if p is not None and not done else None,
                    "next": next((_eat(g["date"]) for g in s["games"] if g["state"] != "post"), None)})
    order = ["Play-In", "1st Round", "First Round", "Conference Semifinals", "Semifinals", "Conference Finals", "Finals"]
    out.sort(key=lambda s: next((i for i, k in enumerate(order) if k.lower() in s["round"].lower()), 99))
    return out


def team_cards(table: dict, elo_fn, sim: dict | None, schedule: list[dict], injuries: dict) -> dict:
    """Everything one team card shows, keyed by NBA team id."""
    rows = {r["code"]: (conf, r) for conf, rs in (table or {}).items() for r in rs}
    power = sorted(CODE_TO_ID, key=lambda c: -elo_fn(CODE_TO_ID[c]))
    cards = {}
    for code, tid in CODE_TO_ID.items():
        conf, r = rows.get(code, (NBA_TEAMS[tid]["conference"], {}))
        form, nxt = form_and_next(schedule, code)
        chances = (sim or {}).get("teams", {}).get(code)
        cards[tid] = {**NBA_TEAMS[tid], "team_id": tid, "code": code, "conf": conf, "row": r,
                      "seed": r.get("seed"), "elo": round(elo_fn(tid)), "power": power.index(code) + 1,
                      "form": form, "next": nxt, "chances": chances,
                      "injured": len((injuries or {}).get(code) or []),
                      "out": [i["name"] for i in (injuries or {}).get(code) or [] if (i.get("status") or "").lower() == "out"][:3]}
    return cards


def headline_tiles(table: dict, sim: dict | None) -> dict:
    rows = [r for rs in (table or {}).values() for r in rs if r.get("wins") is not None]
    if not rows:
        return {}
    best = max(rows, key=lambda r: (r["wins"] - r["losses"], r["wins"]))
    second = sorted(rows, key=lambda r: -(r["wins"] - r["losses"]))[1]

    def streak_len(r):
        s = str(r.get("streak") or "")
        return int(s[1:]) if s[:1] == "W" and s[1:].isdigit() else 0
    hot = max(rows, key=streak_len)
    diff = max(rows, key=lambda r: r.get("diff") or -99)
    fav = None
    if sim and sim.get("teams"):
        code, chances = max(sim["teams"].items(), key=lambda kv: kv[1]["title"])
        top5 = sorted(sim["teams"].items(), key=lambda kv: -kv[1]["title"])[:5]
        fav = {"code": code, "title": chances["title"], "top5": [{"code": c, "title": v["title"]} for c, v in top5]}
    race = None
    for conf, rs in (table or {}).items():
        for above, below, label in ((5, 6, "top-6 line"), (9, 10, "play-in line")):
            if len(rs) > below:
                a, b = rs[above], rs[below]
                gap = ((a["wins"] - b["wins"]) + (b["losses"] - a["losses"])) / 2
                if race is None or gap < race["gap"]:
                    race = {"conf": conf, "label": label, "above": a, "below": b, "gap": gap}
    return {"best": best, "best_lead": ((best["wins"] - second["wins"]) + (second["losses"] - best["losses"])) / 2,
            "hot": hot if streak_len(hot) else None, "hot_len": streak_len(hot), "diff": diff, "fav": fav, "race": race}


def division_layout() -> dict:
    return NBA_CONFERENCES


def bracket(table: dict, rate: dict, sim: dict | None) -> dict:
    """The projected bracket, with each seed's simulated title chance."""
    b = projected_bracket(table, rate)
    title = {c: v["title"] for c, v in ((sim or {}).get("teams") or {}).items()}
    for conf in b.values():
        conf["title"] = {c: title.get(c) for c in conf["seeds"][:10]}
    return b
