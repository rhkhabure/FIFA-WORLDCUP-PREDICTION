"""Sections of the NBA hub (NBA hub plan N1-N3), as pure functions.

Inputs: NBA.com games already enriched by routes.nba._enrich_game (pre-game
probability, saved verified pick), ESPN extras (espn_nba), NBA.com
standings, our Elo ratings and the prediction log's season summary.
"""

from __future__ import annotations

# Half court in feet. ESPN's shot coordinates: x 0-50 across the court,
# y measured from the rim (dunks at y 0, corner threes down to about -4), so
# the baseline is at y = -5.25. The chart draws baseline-up: court y = y + 5.25.
COURT_W, COURT_H = 50.0, 47.0
RIM_FROM_BASELINE = 5.25


def card(game: dict, espn: dict | None) -> dict:
    """One slate card: NBA.com game + our pick + ESPN extras."""
    home_p = float(game.get("home_win_prob") or 0.5)
    pick = "home" if home_p >= 0.5 else "away"
    status = game.get("status")
    out = {**game, "pick": pick, "pick_code": game.get(f"{pick}_tricode"), "pick_prob": round(100 * max(home_p, 1 - home_p)),
           "home_pct": round(100 * home_p), "away_pct": 100 - round(100 * home_p), "espn": espn}
    if status == "final" and game.get("home_score") is not None:
        winner = "home" if game["home_score"] > game["away_score"] else "away"
        out["winner"] = winner
        out["right"] = game.get("pregame_correct") if game.get("pregame_verified") else (pick == winner)
    if espn:
        top = None
        for side in ("home", "away"):
            pts = (espn[side]["leaders"] or {}).get("points")
            if pts and (top is None or float(pts["value"] or 0) > float(top[1]["value"] or 0)):
                top = (side, pts)
        out["top_scorer"] = {**top[1], "side": top[0]} if top else None
    return out


def game_of_the_night(cards: list[dict], elo) -> dict | None:
    """The strongest, closest game: high Elo for both sides, small gap."""
    candidates = [c for c in cards if c.get("status") in ("pre", "live")] or cards
    if not candidates:
        return None

    def score(c):
        h, a = elo(c.get("home_team_id")), elo(c.get("away_team_id"))
        return min(h, a) - abs(h - a) / 2
    best = max(candidates, key=score)
    return {**best, "home_elo": round(elo(best.get("home_team_id"))), "away_elo": round(elo(best.get("away_team_id")))}


def last_night(cards: list[dict]) -> dict:
    """Finished games with our call, the biggest upset and 30-point nights."""
    finals = [c for c in cards if c.get("status") == "final" and c.get("winner")]
    called = [c for c in finals if c.get("right") is not None]
    right = sum(1 for c in called if c["right"])
    upsets = [c for c in called if not c["right"]]
    upset = min(upsets, key=lambda c: 100 - c["pick_prob"], default=None)   # winner's probability = 100 - our pick's
    performances = []
    for c in finals:
        espn = c.get("espn") or {}
        for side in ("home", "away"):
            leaders = (espn.get(side) or {}).get("leaders") or {}
            pts = leaders.get("points")
            if pts and float(pts.get("value") or 0) >= 30:
                performances.append({**pts, "team": c.get(f"{side}_tricode"), "opp": c.get(f"{'away' if side == 'home' else 'home'}_tricode"),
                                     "rebounds": (leaders.get("rebounds") or {}).get("value") if (leaders.get("rebounds") or {}).get("id") == pts.get("id") else None,
                                     "assists": (leaders.get("assists") or {}).get("value") if (leaders.get("assists") or {}).get("id") == pts.get("id") else None,
                                     "event": espn.get("id")})
    performances.sort(key=lambda p: -float(p["value"]))
    return {"finals": finals, "called": len(called), "right": right, "upset": upset, "performances": performances[:6]}


def top_scorer(cards: list[dict]) -> dict | None:
    """The night's top scorer (for Night in shots)."""
    best = None
    for c in cards:
        espn = c.get("espn") or {}
        for side in ("home", "away"):
            pts = ((espn.get(side) or {}).get("leaders") or {}).get("points")
            if pts and (best is None or float(pts["value"]) > float(best["value"])):
                best = {**pts, "event": espn.get("id"), "team": c.get(f"{side}_tricode"),
                        "opp": c.get(f"{'away' if side == 'home' else 'home'}_tricode"),
                        "colour": (espn.get(side) or {}).get("colour")}
    return best


def shot_chart(shots: list[dict], athlete_id: str) -> dict | None:
    """Court points for one player's shots: made filled, missed hollow.
    ESPN's y can run past half court on heaves; those are clamped."""
    mine = [s for s in shots if s["athlete_id"] == athlete_id]
    if not mine:
        return None
    points = [{"x": round(min(max(s["x"], 0), COURT_W), 1),
               "y": round(min(max(s["y"] + RIM_FROM_BASELINE, 0.3), COURT_H - 0.5), 1),
               "made": s["made"], "three": s.get("attempted") == 3 or s.get("points") == 3,
               "title": f"Q{s.get('period')} {s.get('clock') or ''} · {s.get('text') or ''}"} for s in mine]
    made = sum(1 for p in points if p["made"])
    threes = [p for p in points if p["three"]]
    return {"points": points, "made": made, "attempts": len(points),
            "threes_made": sum(1 for p in threes if p["made"]), "threes": len(threes)}


def power_rankings(standings: dict, elo) -> list[dict]:
    rows = [r for conf in ("East", "West") for r in (standings or {}).get(conf, [])]
    ranked = sorted(rows, key=lambda r: -elo(r["team_id"]))
    if not ranked:
        return []
    top, bottom = elo(ranked[0]["team_id"]), elo(ranked[-1]["team_id"])
    span = max(1.0, top - bottom)
    return [{**r, "elo": round(elo(r["team_id"])), "power": i + 1,
             "width": round(15 + 85 * (elo(r["team_id"]) - bottom) / span),
             "conference": "East" if r in (standings or {}).get("East", []) else "West"}
            for i, r in enumerate(ranked)]


def playoff_race(standings: dict) -> list[dict]:
    """The two cut lines per conference: 6th v 7th (guaranteed playoff spot)
    and 10th v 11th (play-in)."""
    out = []
    for conf in ("East", "West"):
        rows = (standings or {}).get(conf, [])
        for above, below, label in ((5, 6, "Top-6 line"), (9, 10, "Play-in line")):
            if len(rows) > below:
                a, b = rows[above], rows[below]
                gap = ((a["wins"] - b["wins"]) + (b["losses"] - a["losses"])) / 2
                out.append({"conference": conf, "label": label, "above": a, "below": b, "gap": gap})
    return out


_NBA_IDS: dict | None = None


def nba_player_id(name: str | None) -> int | None:
    """NBA.com player id for an ESPN player name (the NBA player pages use
    NBA.com ids). Uses nba_api's offline active-player list; accent- and
    punctuation-insensitive."""
    global _NBA_IDS
    from espn_players import name_key

    if not name:
        return None
    if _NBA_IDS is None:
        try:
            from nba_api.stats.static import players
            _NBA_IDS = {name_key(p["full_name"]): p["id"] for p in players.get_active_players()}
        except Exception:
            _NBA_IDS = {}
    key = name_key(name)
    found = _NBA_IDS.get(key)
    if found is None and key.endswith((" jr", " sr", " ii", " iii")):
        found = _NBA_IDS.get(key.rsplit(" ", 1)[0])
    return found


def player_href(name: str | None) -> str | None:
    pid = nba_player_id(name)
    return f"/nba/player/{pid}" if pid else None


def night_players(cards: list[dict], minimum: int = 4, limit: int = 8) -> list[dict]:
    """Players of the night for the Night in shots carousel: every 30-point
    scorer, topped up with each game's leading scorer so there are at least
    ``minimum`` (when the night had that many games)."""
    scorers = []
    for c in cards:
        espn = c.get("espn") or {}
        for side in ("home", "away"):
            data = espn.get(side) or {}
            pts = (data.get("leaders") or {}).get("points")
            if pts and pts.get("id"):
                scorers.append({**pts, "event": espn.get("id"), "team": c.get(f"{side}_tricode"),
                                "opp": c.get(f"{'away' if side == 'home' else 'home'}_tricode"),
                                "colour": data.get("colour") or c.get(f"{side}_colour"),
                                "team_id": c.get(f"{side}_team_id")})
    scorers.sort(key=lambda s: -float(s["value"] or 0))
    chosen = [s for s in scorers if float(s["value"] or 0) >= 30]
    for s in scorers:
        if len(chosen) >= minimum:
            break
        if s not in chosen:
            chosen.append(s)
    return chosen[:limit]


def shot_zones(points: list[dict]) -> list[dict]:
    """Made/attempted by zone from court points (court feet, rim at 25, 5.25):
    paint (inside the key), mid-range (other twos), threes."""
    zones = {"Paint": [0, 0], "Mid-range": [0, 0], "Three": [0, 0]}
    for p in points:
        if p["three"]:
            key = "Three"
        elif 17 <= p["x"] <= 33 and p["y"] <= 19:
            key = "Paint"
        else:
            key = "Mid-range"
        zones[key][1] += 1
        zones[key][0] += int(p["made"])
    return [{"zone": z, "made": m, "att": a, "pct": round(100 * m / a) if a else None} for z, (m, a) in zones.items()]
