"""Sections of the NBA match dashboard (NBA match plan M2), as pure functions.

Input is the parsed ESPN game summary (espn_nba.parse_summary): teams, box
score, team stats, plays, shots and the closing moneyline. Team keys are
NBA tricodes. Nothing here fetches; everything is testable from fixtures.
"""

from __future__ import annotations

import re

from nba_hub_view import COURT_W, RIM_FROM_BASELINE, shot_chart, shot_zones

FULL_COURT = 94.0

# Team comparison rows: (ESPN stat name, label, kind, higher is better)
COMPARISON = (
    ("fieldGoalPct", "Field goal %", "pct", True),
    ("threePointFieldGoalPct", "Three-point %", "pct", True),
    ("freeThrowPct", "Free throw %", "pct", True),
    ("totalRebounds", "Rebounds", "count", True),
    ("offensiveRebounds", "Offensive rebounds", "count", True),
    ("assists", "Assists", "count", True),
    ("totalTurnovers", "Turnovers", "count", False),
    ("steals", "Steals", "count", True),
    ("blocks", "Blocks", "count", True),
    ("pointsInPaint", "Points in the paint", "count", True),
    ("fastBreakPoints", "Fast-break points", "count", True),
    ("turnoverPoints", "Points off turnovers", "count", True),
    ("largestLead", "Largest lead", "count", True),
    ("leadPercentage", "% of the game led", "pct", True),
)
# Before tip-off ESPN's box score holds season averages instead.
SEASON_COMPARISON = (
    ("avgPoints", "Points per game", "count", True),
    ("avgPointsAgainst", "Points allowed", "count", False),
    ("fieldGoalPct", "Field goal %", "pct", True),
    ("threePointFieldGoalPct", "Three-point %", "pct", True),
    ("avgRebounds", "Rebounds", "count", True),
    ("avgAssists", "Assists", "count", True),
    ("avgSteals", "Steals", "count", True),
    ("avgBlocks", "Blocks", "count", True),
    ("avgTotalTurnovers", "Turnovers", "count", False),
)
BOX_COLUMNS = ("minutes", "points", "rebounds", "assists", "steals", "blocks", "turnovers", "fouls", "plus_minus")
LEADER_COLUMNS = ("points", "rebounds", "assists", "steals", "blocks", "plus_minus")


def _float(value) -> float | None:
    try:
        return float(str(value).replace("%", "").replace("+", ""))
    except (TypeError, ValueError):
        return None


# ── Probabilities ───────────────────────────────────────────────────────────

def american_to_prob(odds) -> float | None:
    """Raw implied probability of American odds (-161 → 0.617, +136 → 0.424)."""
    o = _float(odds)
    if o is None or -100 < o < 100:
        return None
    return -o / (-o + 100) if o < 0 else 100 / (o + 100)


def market_probability(odds: dict | None) -> dict | None:
    """The market's home/away win probability from the closing moneyline,
    with the bookmaker's margin removed (the two raw prices are scaled to
    sum to 100%)."""
    if not odds:
        return None
    home, away = american_to_prob(odds.get("home_ml")), american_to_prob(odds.get("away_ml"))
    if not home or not away:
        return None
    total = home + away
    return {"home": round(home / total, 4), "away": round(away / total, 4), "margin": round(total - 1, 4)}


# ── Team comparison and box score ───────────────────────────────────────────

def comparison(box: dict, home: str, away: str, spec=COMPARISON) -> list[dict]:
    """Mirrored bars: each side's share of the pair, the better side marked.
    ``spec`` is COMPARISON for a game, SEASON_COMPARISON before tip-off."""
    hs, as_ = (box.get(home) or {}).get("stats") or {}, (box.get(away) or {}).get("stats") or {}
    rows = []
    for key, label, kind, higher in spec:
        h, a = _float(hs.get(key)), _float(as_.get(key))
        if h is None or a is None:
            continue
        total = h + a
        better = None if h == a else ("home" if (h > a) == higher else "away")
        rows.append({"label": label, "home": h, "away": a,
                     "home_text": f"{h:g}%" if kind == "pct" else f"{h:g}",
                     "away_text": f"{a:g}%" if kind == "pct" else f"{a:g}",
                     "home_share": round(100 * h / total) if total else 50,
                     "away_share": round(100 * a / total) if total else 50,
                     "better": better})
    return rows


def _totals(players: list[dict]) -> dict:
    def made_att(key):
        m = a = 0
        for p in players:
            match = re.match(r"(\d+)-(\d+)", str(p.get(key) or ""))
            if match:
                m, a = m + int(match.group(1)), a + int(match.group(2))
        return f"{m}-{a}", (round(100 * m / a) if a else None)
    out = {c: sum(p.get(c) or 0 for p in players) for c in BOX_COLUMNS if c not in ("minutes", "plus_minus")}
    for key in ("fg", "threes", "ft"):
        out[key], out[f"{key}_pct"] = made_att(key)
    return out


def box_tables(box: dict, home: str, away: str) -> dict:
    """Both teams' box scores: starters, bench, did-not-play, totals; each
    stat column's game leader is flagged so it can be highlighted."""
    played = [p for code in (away, home) for p in (box.get(code) or {}).get("players", []) if not p.get("dnp")]
    best = {c: max((p.get(c) for p in played if p.get(c) is not None), default=None) for c in LEADER_COLUMNS}
    out = {}
    for side, code in (("away", away), ("home", home)):
        players = (box.get(code) or {}).get("players", [])
        rows = []
        for p in players:
            lead = {c for c in LEADER_COLUMNS if best[c] not in (None, 0) and p.get(c) == best[c] and not p.get("dnp")}
            rows.append({**p, "leads": sorted(lead)})
        active = [r for r in rows if not r["dnp"]]
        out[side] = {"code": code,
                     "starters": [r for r in active if r["starter"]],
                     "bench": sorted([r for r in active if not r["starter"]], key=lambda r: -(r.get("minutes") or 0)),
                     "dnp": [r for r in rows if r["dnp"]],
                     "totals": _totals(active)}
    return out if any(out[s]["starters"] or out[s]["bench"] for s in out) else {}


def performers(box: dict, shots: list[dict], code: str, team_id: str, n: int = 3) -> list[dict]:
    """The top scorers of one team with their game line and a mini shot chart."""
    players = [p for p in (box.get(code) or {}).get("players", []) if not p.get("dnp")]
    team_shots = [s for s in shots if s.get("team_id") == team_id]
    top = sorted(players, key=lambda p: (-(p.get("points") or 0), -(p.get("rebounds") or 0)))[:n]
    return [{**p, "chart": shot_chart(team_shots, p["id"])} for p in top]


# ── Shots on the full court ─────────────────────────────────────────────────

def game_shots(shots: list[dict], teams: dict) -> dict:
    """Every shot on one full court (94 x 50 ft, landscape). ESPN measures
    each shot from the shooting team's rim, so the away team is drawn
    attacking the left basket and the home team the right one."""
    side_of = {t["id"]: side for side, t in teams.items()}
    code_of = {t["id"]: t["code"] for t in teams.values()}
    points, by_side = [], {"home": [], "away": []}
    for s in shots:
        side = side_of.get(s.get("team_id"))
        if not side:
            continue
        depth = min(max(s["y"] + RIM_FROM_BASELINE, 0.3), FULL_COURT / 2 - 0.5)
        across = min(max(s["x"], 0), COURT_W)
        x = depth if side == "away" else FULL_COURT - depth
        y = COURT_W - across if side == "away" else across
        three = s.get("attempted") == 3 or s.get("points") == 3
        point = {"x": round(x, 1), "y": round(y, 1), "made": s["made"], "three": three, "side": side,
                 "team": code_of.get(s.get("team_id")), "athlete_id": s.get("athlete_id"),
                 "period": s.get("period"), "play_id": s.get("play_id"),
                 "title": f"Q{s.get('period')} {s.get('clock') or ''} · {s.get('text') or ''}"}
        points.append(point)
        by_side[side].append({"x": across, "y": depth, "made": s["made"], "three": three})
    zones = {side: shot_zones(pts) for side, pts in by_side.items()}
    periods = sorted({p["period"] for p in points if p["period"]})
    return {"points": points, "zones": zones, "periods": periods,
            "made": {side: sum(1 for p in pts if p["made"]) for side, pts in by_side.items()},
            "attempts": {side: len(pts) for side, pts in by_side.items()}}


# ── Time, margin, runs, moments and the play feed ───────────────────────────

def clock_seconds(clock: str | None) -> float:
    match = re.match(r"^(\d+):(\d+(?:\.\d+)?)$", str(clock or ""))
    if match:
        return int(match.group(1)) * 60 + float(match.group(2))
    try:
        return float(clock)
    except (TypeError, ValueError):
        return 0.0


def elapsed(period: int | None, clock: str | None) -> float:
    """Seconds since tip-off (4 x 12 min, then 5-min overtimes)."""
    p = int(period or 1)
    left = clock_seconds(clock)
    if p <= 4:
        return (p - 1) * 720 + (720 - left)
    return 2880 + (p - 5) * 300 + (300 - left)


def game_length(plays: list[dict]) -> float:
    last = max((int(p.get("period") or 1) for p in plays), default=4)
    return 2880 + max(0, last - 4) * 300


def _scored(plays: list[dict]) -> list[tuple[int, dict, int, int]]:
    """(index, play, home, away) for every play that changed the score."""
    out, h0, a0 = [], 0, 0
    for i, p in enumerate(plays):
        h, a = p.get("home"), p.get("away")
        if h is None or a is None:
            continue
        if (h, a) != (h0, a0):
            out.append((i, p, h, a))
            h0, a0 = h, a
    return out


def margin_worm(plays: list[dict]) -> dict:
    """Home-minus-away margin at the end of every minute of play."""
    if not plays:
        return {"bars": [], "max": 0, "quarters": []}
    length = game_length(plays)
    minutes = int(length // 60)
    marks, h, a = [], 0, 0
    for p in plays:
        if p.get("home") is not None and p.get("away") is not None:
            h, a = p["home"], p["away"]
        marks.append((elapsed(p.get("period"), p.get("clock")), h - a))
    bars, j, current = [], 0, 0
    last_time = marks[-1][0] if marks else 0
    for m in range(1, minutes + 1):
        while j < len(marks) and marks[j][0] <= m * 60:
            current = marks[j][1]
            j += 1
        if (m - 1) * 60 >= last_time and m > 1:
            break                                   # live game: not played yet
        bars.append({"minute": m, "margin": current})
    top = max((abs(b["margin"]) for b in bars), default=0)
    quarters = [{"label": f"Q{q}" if q <= 4 else f"OT{q - 4}" if q > 5 else "OT",
                 "start": (q - 1) * 12 if q <= 4 else 48 + (q - 5) * 5}
                for q in range(1, 1 + max(4, max((int(p.get("period") or 1) for p in plays), default=4)))]
    return {"bars": bars, "max": top, "minutes": minutes, "quarters": quarters}


def runs(plays: list[dict], minimum: int = 8) -> list[dict]:
    """Scoring runs: points by one team with no reply, at least ``minimum``."""
    out, team, pts, start, h_start, a_start = [], None, 0, None, 0, 0
    prev_h = prev_a = 0
    scored = _scored(plays)
    for idx, (i, p, h, a) in enumerate(scored):
        side = "home" if h > prev_h else "away"
        gained = (h - prev_h) + (a - prev_a)
        if side == team:
            pts += gained
        else:
            if team and pts >= minimum:
                out.append(_run(team, pts, start, scored[idx - 1][0], h_start, a_start, prev_h, prev_a, plays))
            team, pts, start, h_start, a_start = side, gained, i, prev_h, prev_a
        prev_h, prev_a = h, a
    if team and pts >= minimum and scored:
        out.append(_run(team, pts, start, scored[-1][0], h_start, a_start, prev_h, prev_a, plays))
    return out


def _run(side, pts, start, end, h0, a0, h1, a1, plays):
    return {"side": side, "points": pts, "start": start, "end": end,
            "from": (h0, a0), "to": (h1, a1),
            "period": plays[start].get("period"), "clock": plays[start].get("clock"),
            "end_period": plays[end].get("period"), "end_clock": plays[end].get("clock")}


def play_feed(plays: list[dict], teams: dict, run_list: list[dict] | None = None) -> list[dict]:
    """Every play with what the feed needs: who, the score after it, and
    flags for lead changes, ties and the team on a run."""
    code_side = {t["code"]: side for side, t in teams.items()}
    in_run = {}
    for r in run_list or []:
        for i in range(r["start"], r["end"] + 1):
            in_run[i] = r["side"]
    rows, leader, h0, a0 = [], 0, 0, 0
    for i, p in enumerate(plays):
        h, a = p.get("home"), p.get("away")
        h = h0 if h is None else h
        a = a0 if a is None else a
        changed = (h, a) != (h0, a0)
        now = (h > a) - (h < a)
        lead_change = changed and now != 0 and leader != 0 and now != leader
        tie = changed and now == 0
        if changed and now != 0:
            leader = now
        rows.append({**p, "i": i, "home": h, "away": a, "side": code_side.get(p.get("team")),
                     "lead_change": lead_change, "tie": tie, "run": in_run.get(i),
                     "sub": "substitution" in (p.get("type") or "").lower(),
                     "period_end": (p.get("type") or "").lower() in ("end period", "end game")})
        h0, a0 = h, a
    return rows


def key_moments(plays: list[dict], teams: dict, run_list: list[dict] | None = None, limit: int = 12) -> list[dict]:
    """8-12 turning points from the play-by-play, in game order."""
    if not plays:
        return []
    code = {side: t["code"] for side, t in teams.items()}
    feed = play_feed(plays, teams, run_list)
    picks: dict[int, dict] = {}

    def add(i, kind, title, priority):
        """One moment per play; a second reason for the same play is kept
        as a badge under the more important title."""
        also = []
        if i in picks:
            if picks[i]["priority"] <= priority:
                picks[i]["also"].append(title)
                return
            also = [picks[i]["title"], *picks[i]["also"]]
        row = feed[i]
        picks[i] = {"i": i, "kind": kind, "title": title, "priority": priority, "also": also,
                    "period": row.get("period"), "clock": row.get("clock"), "text": row.get("text"),
                    "t": elapsed(row.get("period"), row.get("clock")),
                    "home": row["home"], "away": row["away"], "side": row.get("side")}

    scored = _scored(plays)
    if scored:
        add(scored[0][0], "first", "First points", 5)
    for r in sorted(run_list or [], key=lambda r: -r["points"])[:3]:
        add(r["end"], "run", f"{code[r['side']]} {r['points']}–0 run", 1)
    for side, sign in (("home", 1), ("away", -1)):
        margins = [(sign * (row["home"] - row["away"]), row["i"]) for row in feed]
        best = max(margins, key=lambda m: (m[0], -m[1]))
        if best[0] > 0:
            add(best[1], "lead", f"{code[side]} largest lead: {best[0]}", 2)
    changes = [row for row in feed if row["lead_change"] or row["tie"]]
    late = [row for row in changes if (row.get("period") or 0) >= 4 and
            (row.get("period", 0) > 4 or clock_seconds(row.get("clock")) <= 300)]
    if changes and changes[-1]["lead_change"]:
        add(changes[-1]["i"], "go-ahead", "Go-ahead score", 0)
    for row in late[-4:]:
        add(row["i"], "late", "Late lead change" if row["lead_change"] else "Tied late", 3)
    for n, row in enumerate(feed):
        if row["period_end"] and not (n + 1 < len(feed) and (feed[n + 1].get("type") or "").lower() == "end game"):
            per = row.get("period") or 0
            add(row["i"], "quarter", "Final" if (row.get("type") or "").lower() == "end game"
                else f"End of {'Q' + str(per) if per <= 4 else 'OT'}", 4)
    chosen = sorted(picks.values(), key=lambda m: m["priority"])[:limit]
    return sorted(chosen, key=lambda m: m["i"])


# ── Win probability (our model) and the margin, as chart series ─────────────

def chart_bands(length: float) -> list[dict]:
    """Quarter bands for the win-probability chart, as fractions of the game."""
    bands, t, q = [], 0.0, 1
    while t < length:
        span = 720 if q <= 4 else 300
        bands.append({"label": f"Q{q}" if q <= 4 else ("OT" if q == 5 else f"OT{q - 4}"),
                      "start": round(t / length, 4), "end": round(min(t + span, length) / length, 4)})
        t += span
        q += 1
    return bands


def rest_days(last_five: list[dict], game_date: str | None) -> int | None:
    """Full days off before this game (0 = second night of a back-to-back)."""
    if not last_five or not game_date:
        return None
    try:   # both as US dates: ESPN timestamps are UTC, evening games roll past midnight
        this = espn_us_date(game_date)
        last = max(espn_us_date(g.get("when") or g["date"] + "T12:00Z") for g in last_five if g.get("when") or g.get("date"))
    except (ValueError, KeyError):
        return None
    return max(0, (this - last).days - 1)


def espn_us_date(utc_iso: str):
    """The US calendar date of an ESPN UTC timestamp (UTC-5)."""
    from datetime import datetime, timedelta

    when = datetime.fromisoformat(str(utc_iso).replace("Z", "+00:00"))
    return (when - timedelta(hours=5)).date()


def meetings(rows: list[dict]) -> list[dict]:
    """Season-series meetings with an EAT date label."""
    from datetime import datetime, timedelta, timezone

    out = []
    for r in rows or []:
        try:
            when = datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=3)))
            label = when.strftime("%a %d %b")
        except (ValueError, KeyError):
            label = ""
        out.append({**r, "label": label})
    return out


def _made_att(value) -> tuple[int, int]:
    match = re.match(r"(\d+)-(\d+)", str(value or ""))
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def game_score(p: dict) -> float:
    """Hollinger's Game Score: one number for a box-score line."""
    fgm, fga = _made_att(p.get("fg"))
    ftm, fta = _made_att(p.get("ft"))
    oreb = p.get("oreb") or 0
    dreb = p.get("dreb") or max(0, (p.get("rebounds") or 0) - oreb)
    return round((p.get("points") or 0) + 0.4 * fgm - 0.7 * fga - 0.4 * (fta - ftm) + 0.7 * oreb + 0.3 * dreb
                 + (p.get("steals") or 0) + 0.7 * (p.get("assists") or 0) + 0.7 * (p.get("blocks") or 0)
                 - 0.4 * (p.get("fouls") or 0) - (p.get("turnovers") or 0), 1)


def player_of_the_game(box: dict, shots: list[dict], teams: dict) -> dict | None:
    """The best Game Score of the night, with a shot chart."""
    best = None
    for side, team in teams.items():
        for p in (box.get(team["code"]) or {}).get("players", []):
            if p.get("dnp") or not p.get("minutes"):
                continue
            score = game_score(p)
            if best is None or score > best["game_score"]:
                best = {**p, "side": side, "code": team["code"], "team_id": team["id"], "game_score": score}
    if best:
        best["chart"] = shot_chart([s for s in shots if s.get("team_id") == best["team_id"]], best["id"])
    return best


def game_numbers(box: dict, feed: list[dict], run_list: list[dict], home: str, away: str) -> list[dict]:
    """Headline numbers of the game, both sides: bench points, biggest run,
    largest lead, paint and fast-break points, plus ties and lead changes."""
    def stat(code, key):
        return _float(((box.get(code) or {}).get("stats") or {}).get(key))

    def bench(code):
        return sum(p.get("points") or 0 for p in (box.get(code) or {}).get("players", []) if not p.get("starter"))

    def best_run(side):
        return max((r["points"] for r in run_list if r["side"] == side), default=0)

    rows = [("Bench points", bench(away), bench(home)), ("Biggest run", best_run("away"), best_run("home")),
            ("Largest lead", stat(away, "largestLead"), stat(home, "largestLead")),
            ("Paint points", stat(away, "pointsInPaint"), stat(home, "pointsInPaint")),
            ("Fast-break points", stat(away, "fastBreakPoints"), stat(home, "fastBreakPoints")),
            ("Points off turnovers", stat(away, "turnoverPoints"), stat(home, "turnoverPoints"))]
    out = [{"label": label, "away": a, "home": h, "kind": "pair"} for label, a, h in rows if a is not None and h is not None]
    out.append({"label": "Lead changes", "value": sum(1 for r in feed if r["lead_change"]), "kind": "single"})
    out.append({"label": "Times tied", "value": sum(1 for r in feed if r["tie"]), "kind": "single"})
    return out


def build(summary: dict, home: str, away: str) -> dict | None:
    """Every ESPN-based section of the match dashboard, or None when the
    summary is not this game (the codes must match NBA.com's sides)."""
    teams = summary.get("teams") or {}
    if set(teams) != {"home", "away"} or (teams["home"]["code"], teams["away"]["code"]) != (home, away):
        return None
    pre = summary.get("state") == "pre"
    plays, box, shots = summary.get("plays") or [], summary.get("box") or {}, summary.get("shots") or []
    run_list = runs(plays)
    feed = play_feed(plays, teams, run_list)
    length = game_length(plays) if plays else 2880
    form = {code: {"streak": (box.get(code) or {}).get("stats", {}).get("streak"),
                   "last10": (box.get(code) or {}).get("stats", {}).get("Last Ten Games")} for code in (home, away)}
    return {
        "state": summary.get("state"), "teams": teams, "info": summary.get("info") or {},
        "recap": summary.get("recap"), "series": summary.get("series"),
        "injuries": summary.get("injuries") or {}, "last_five": summary.get("last_five") or {},
        "form": form, "market": market_probability(summary.get("odds")),
        "comparison": comparison(box, home, away, SEASON_COMPARISON if pre else COMPARISON),
        "box": {} if pre else box_tables(box, home, away),
        "performers": {} if pre else {"away": performers(box, shots, away, teams["away"]["id"]),
                                      "home": performers(box, shots, home, teams["home"]["id"])},
        "shots": game_shots(shots, teams) if shots else None,
        "worm": margin_worm(plays), "runs": run_list,
        "moments": key_moments(plays, teams, run_list), "feed": feed,
        "feed_scoring": sum(1 for r in feed if r["scoring"]),
        "leaders": summary.get("leaders") or {}, "meetings": meetings(summary.get("meetings")),
        "potg": None if pre else player_of_the_game(box, shots, teams),
        "numbers": [] if pre or not plays else game_numbers(box, feed, run_list, home, away),
        "rest": {code: rest_days((summary.get("last_five") or {}).get(code) or [], summary.get("date"))
                 for code in (home, away)},
        "length": length, "bands": chart_bands(length),
        "replay": None if pre else _replay(plays, teams, box),
    }


def _replay(plays: list[dict], teams: dict, box: dict) -> dict | None:
    """The court replay timeline (NBA replay plan R1); imported here to
    avoid a circular import (nba_replay uses this module's court helpers)."""
    import nba_replay
    import nba_replay_motion
    replay = nba_replay.build(plays, teams, box)
    nba_replay_motion.plan(replay)         # all ten, illustrative (docs/REPLAY_PLAYER_LOGIC.md)
    return replay
