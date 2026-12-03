"""A club's season from the local match archive (team page plan T1).

Everything here is read from disk, so the team page makes no provider calls
for it:
  * espn_summary_archive: results, starting XIs and formations, player match
    stats, the ESPN box score, goal events;
  * football_xg: our xG for every shot (team totals include penalties at the
    model's learned rate; player figures exclude them, as on the player page).

``league_season`` builds every club in a league season at once, so each
figure can be ranked against the rest of the league. It is cached in memory
and rebuilt when the archive gains matches or the xG model changes.

``prediction_record`` summarises our logged pre-match forecasts for one club.
"""

from __future__ import annotations

import re
import sqlite3
import threading
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path

GOAL_BINS = ((1, 15, "1–15"), (16, 30, "16–30"), (31, 45, "31–45+"), (46, 60, "46–60"),
             (61, 75, "61–75"), (76, 90, "76–90+"))
# (key, label, higher is better)
METRICS = (
    ("goals_for", "Goals per match", True), ("goals_against", "Conceded per match", False),
    ("xg_for", "xG per match", True), ("xg_against", "xG against per match", False),
    ("possession", "Possession", True), ("pass_pct", "Pass accuracy", True),
    ("shots", "Shots per match", True), ("shots_against", "Shots faced per match", False),
    ("clean_sheets", "Clean sheets", True),
)

_lock = threading.Lock()
_cache: dict = {}


def _minute(text: str | None) -> int:
    found = re.match(r"\s*(\d+)", text or "")
    return int(found.group(1)) if found else 0


def goal_bin(minute: int, label: str | None = None) -> int:
    """Index into GOAL_BINS; stoppage time stays in its half ("45'+2'" -> 31-45+)."""
    if label and "+" in label:
        return 2 if minute <= 45 else 5
    for index, (start, end, _) in enumerate(GOAL_BINS):
        if start <= minute <= end:
            return index
    return 5 if minute > 90 else 0


def _float(value) -> float | None:
    try:
        return float(str(value).replace("%", ""))
    except (TypeError, ValueError):
        return None


def _is_goal(kind: str | None) -> bool:
    kind = kind or ""
    return kind.startswith("goal") or kind in ("penalty---scored", "own-goal")


def _xg_by_event(slug: str, season: int, db: Path | None) -> dict:
    """{(event_id, team_id): xG incl. penalties} and per-player sums."""
    import football_xg

    model = football_xg.load_model()
    path = db or football_xg.db_path()
    team, player, assist = {}, defaultdict(float), defaultdict(float)
    if not model or not path.exists():
        return {"team": team, "player": player, "assist": assist, "version": None}
    with closing(sqlite3.connect(path)) as conn:
        for event_id, team_id, xg in conn.execute(
                "SELECT event_id, team_id, SUM(xg) FROM xg_shots WHERE league=? AND season=? AND model_version=? "
                "GROUP BY event_id, team_id", (slug, season, model["version"])):
            team[(event_id, team_id)] = xg
        for pid, xg in conn.execute(
                "SELECT player_id, SUM(xg) FROM xg_shots WHERE league=? AND season=? AND model_version=? "
                "AND penalty=0 AND player_id IS NOT NULL GROUP BY player_id", (slug, season, model["version"])):
            player[pid] = xg
        for pid, xg in conn.execute(
                "SELECT assist_id, SUM(xg) FROM xg_shots WHERE league=? AND season=? AND model_version=? "
                "AND assist_id IS NOT NULL GROUP BY assist_id", (slug, season, model["version"])):
            assist[pid] = xg
    return {"team": team, "player": player, "assist": assist, "version": model["version"]}


def _match_side(data: dict, side: str, xg: dict) -> dict:
    other = "away" if side == "home" else "home"
    teams = data["teams"]
    us, them = teams[side], teams[other]
    gf, ga = int(float(us["score"])), int(float(them["score"]))
    stats = (data.get("team_stats") or {}).get(side) or {}
    opp_stats = (data.get("team_stats") or {}).get(other) or {}
    passes, accurate = _float(stats.get("totalPasses")), _float(stats.get("accuratePasses"))
    roster = (data.get("rosters") or {}).get(side) or {}
    goals = {"for": [0] * len(GOAL_BINS), "against": [0] * len(GOAL_BINS)}
    for event in data.get("events") or []:
        if not _is_goal(event.get("type")):
            continue
        key = "for" if str(event.get("team_id")) == str(us["id"]) else "against"
        goals[key][goal_bin(_minute(event.get("minute")), event.get("minute"))] += 1
    return {
        "event_id": str(data["event_id"]), "date": data["date"], "venue": "H" if side == "home" else "A",
        "opponent": {"id": str(them["id"]), "name": them.get("name") or ""},
        "goals_for": gf, "goals_against": ga, "result": "W" if gf > ga else "D" if gf == ga else "L",
        "xg_for": xg["team"].get((str(data["event_id"]), str(us["id"]))),
        "xg_against": xg["team"].get((str(data["event_id"]), str(them["id"]))),
        "possession": _float(stats.get("possessionPct")),
        "pass_pct": round(100 * accurate / passes, 1) if passes and accurate is not None else None,
        "shots": _float(stats.get("totalShots")), "shots_against": _float(opp_stats.get("totalShots")),
        "on_target": _float(stats.get("shotsOnTarget")),
        "formation": roster.get("formation"),
        "starters": [{"id": p.get("id"), "name": p.get("name"), "position": p.get("position")}
                     for p in roster.get("players") or [] if p.get("starter")],
        "players": roster.get("players") or [],
        "goal_bins": goals,
    }


def _summary(matches: list[dict]) -> dict:
    def mean(key):
        values = [m[key] for m in matches if m.get(key) is not None]
        return round(sum(values) / len(values), 2) if values else None
    out = {key: mean(key) for key in ("goals_for", "goals_against", "xg_for", "xg_against", "possession",
                                     "pass_pct", "shots", "shots_against")}
    out["clean_sheets"] = sum(1 for m in matches if m["goals_against"] == 0)
    out["played"] = len(matches)
    out["xg_matches"] = sum(1 for m in matches if m.get("xg_for") is not None)
    out["record"] = Counter(m["result"] for m in matches)
    return out


def league_season(slug: str, season: int, root: Path | None = None, db: Path | None = None) -> dict:
    """{"teams": {team_id: {"matches": [...], "summary": {...}}}, "player_xg": {...},
    "player_xa": {...}} for every club in the league season."""
    import espn_summary_archive as archive

    index = archive.index(slug, root)
    events = sorted((entry[0], event_id) for event_id, entry in index.items()
                    if archive.season_of(entry[0]) == season)
    xg_version = None
    try:
        import football_xg
        model = football_xg.load_model()
        xg_version = model and model.get("version")
    except Exception:
        pass
    key = (str(root), slug, season)
    stamp = (len(events), xg_version)
    with _lock:
        cached = _cache.get(key)
        if cached and cached["stamp"] == stamp:
            return cached["teams"]
    xg = _xg_by_event(slug, season, db)
    teams: dict[str, dict] = defaultdict(lambda: {"matches": []})
    for _, event_id in events:
        data = archive.load(slug, event_id, root)
        if not data:
            continue
        for side in ("home", "away"):
            try:
                record = _match_side(data, side, xg)
            except (KeyError, TypeError, ValueError):
                continue
            teams[str(data["teams"][side]["id"])]["matches"].append(record)
    for team in teams.values():
        team["summary"] = _summary(team["matches"])
    result = {"teams": dict(teams), "player_xg": dict(xg["player"]), "player_xa": dict(xg["assist"])}
    with _lock:
        _cache[key] = {"stamp": stamp, "teams": result}
    return result


def ranks(teams: dict, team_id: str) -> dict:
    """{metric: (rank, of)} for one club against the league (1 = best)."""
    out = {}
    for key, _, higher in METRICS:
        values = [(t["summary"].get(key), tid) for tid, t in teams.items() if t["summary"].get(key) is not None]
        mine = teams.get(str(team_id), {}).get("summary", {}).get(key)
        if mine is None or not values:
            continue
        better = sum(1 for v, _ in values if (v > mine if higher else v < mine))
        out[key] = (better + 1, len(values))
    return out


def leaders(matches: list[dict], player_xg: dict, player_xa: dict, limit: int = 5) -> dict:
    """Top players for goals, assists, xG (no penalties), xA and starts."""
    totals: dict[str, dict] = {}
    for match in matches:
        for p in match["players"]:
            pid = p.get("id")
            if not pid:
                continue
            row = totals.setdefault(pid, {"id": pid, "name": p.get("name"), "goals": 0, "assists": 0,
                                          "starts": 0, "apps": 0})
            stats = p.get("stats") or {}
            row["goals"] += int(stats.get("G") or 0)
            row["assists"] += int(stats.get("A") or 0)
            row["starts"] += int(bool(p.get("starter")))
            row["apps"] += int(bool(p.get("starter") or p.get("subbed_in")))
    for pid, row in totals.items():
        row["xg"] = round(player_xg.get(pid, 0.0), 1)
        row["xa"] = round(player_xa.get(pid, 0.0), 1)

    def top(key):
        rows = sorted((r for r in totals.values() if r[key]), key=lambda r: (-r[key], r["name"] or ""))
        return [{"id": r["id"], "name": r["name"], "value": r[key], "apps": r["apps"]} for r in rows[:limit]]
    return {key: top(key) for key in ("goals", "assists", "xg", "xa", "starts")}


def goal_timing(matches: list[dict]) -> dict:
    scored, conceded = [0] * len(GOAL_BINS), [0] * len(GOAL_BINS)
    for match in matches:
        for index in range(len(GOAL_BINS)):
            scored[index] += match["goal_bins"]["for"][index]
            conceded[index] += match["goal_bins"]["against"][index]
    return {"labels": [label for _, _, label in GOAL_BINS], "scored": scored, "conceded": conceded}


def last_xi(matches: list[dict]) -> dict | None:
    for match in reversed(matches):
        if len(match["starters"]) == 11:
            return {"formation": match["formation"], "players": match["starters"], "date": match["date"],
                    "opponent": match["opponent"], "venue": match["venue"]}
    return None


def most_used_xi(matches: list[dict]) -> dict | None:
    """The most-used formation, and for each of its positions the player
    with most starts there (each player once)."""
    full = [m for m in matches if len(m["starters"]) == 11 and m.get("formation")]
    if not full:
        return None
    formation, used = Counter(m["formation"] for m in full).most_common(1)[0]
    with_formation = [m for m in full if m["formation"] == formation]
    slots = [p["position"] for p in with_formation[-1]["starters"]]
    starts = Counter((p["position"], p["id"]) for m in with_formation for p in m["starters"])
    names = {p["id"]: p["name"] for m in with_formation for p in m["starters"]}
    chosen, players = set(), []
    for slot in slots:
        options = sorted(((count, pid) for (pos, pid), count in starts.items() if pos == slot and pid not in chosen),
                         reverse=True)
        if options:
            count, pid = options[0]
            chosen.add(pid)
            players.append({"id": pid, "name": names.get(pid), "position": slot, "starts": count})
        else:
            players.append({"id": None, "name": None, "position": slot, "starts": 0})
    return {"formation": formation, "matches": used, "players": players}


# ── Our forecasts for the club ──────────────────────────────────────────────

def _probs(row: dict) -> list[float] | None:
    values = [row.get("pre_dc_home"), row.get("pre_dc_draw"), row.get("pre_dc_away")]
    if any(v is None for v in values):
        return None
    total = sum(values) or 1.0
    return [v / total for v in values]


def prediction_record(predictions: list[dict], league: str, names: list[str], since_iso: str | None = None) -> dict:
    """Our settled pre-match forecasts on this club's matches: how many, how
    often the favourite won, and the mean Brier score against the league's
    over the same period."""
    from espn_lineups import MIN_NAME_SCORE, team_score

    def involves(row):
        return any(team_score(row.get(side) or "", name) >= MIN_NAME_SCORE
                   for side in ("home_team", "away_team") for name in names if name)

    def brier(row, probs):
        outcome = "HDA".index(row["actual_result"])
        return sum((p - (i == outcome)) ** 2 for i, p in enumerate(probs))

    club, league_scores = [], []
    for row in predictions or []:
        if row.get("league") != league or row.get("actual_result") not in ("H", "D", "A"):
            continue
        if since_iso and (row.get("kickoff_utc") or "") < since_iso:
            continue
        probs = _probs(row)
        if not probs:
            continue
        score = brier(row, probs)
        league_scores.append(score)
        if involves(row):
            favourite = "HDA"[max(range(3), key=lambda i: probs[i])]
            club.append((score, favourite == row["actual_result"]))
    if not club:
        return {"matches": 0}
    return {"matches": len(club),
            "favourite_right": sum(1 for _, right in club if right),
            "brier": round(sum(s for s, _ in club) / len(club), 3),
            "league_brier": round(sum(league_scores) / len(league_scores), 3) if league_scores else None,
            "league_matches": len(league_scores)}
