"""Court replay timeline (NBA replay plan R1, 2026-12-05).

Turns ESPN's play-by-play into a compact list of events the match page can
animate: what kind of play it was, where on the full court it happened, who
was involved, the ten players on the floor, team fouls, timeouts left and an
estimated shot clock.

What is real and what is ours (plan section 2):
  real      play type, court spot (when ESPN sends one), players, clocks,
            score, substitutions, timeouts
  filled    spots for plays ESPN sends without one (free throws at the line,
            rebounds by the rim, fouls at the previous spot), and rebounds:
            ESPN copies the missed shot's coordinates onto almost every
            rebound, so those are placed between the rim and the shot ("est")
  estimated the shot clock: ESPN and NBA.com don't publish it. We restart it
            from the rules (24 on a change of possession, 14 after an
            offensive rebound or a defensive foul late in the clock). The page
            labels it "est." and shows it in replay only (owner decision D3).

Court frame: the same as the shot chart (nba_match_view.game_shots): 94 x 50
feet, the away team attacking the left basket and the home team the right.
"""

from __future__ import annotations

import re
from datetime import datetime

from nba_hub_view import COURT_W, RIM_FROM_BASELINE
from nba_match_view import FULL_COURT, elapsed

TIMEOUTS_PER_GAME = 7
FT_LINE_DEPTH = 19.0           # free-throw line, feet from the baseline
RIM_DEPTH = RIM_FROM_BASELINE + 1.5
DEFENSIVE_FOULS = ("personal", "shooting", "flagrant", "take", "loose")


def classify(p: dict) -> tuple[str, str | None]:
    """(kind, detail) for one parsed play."""
    t = (p.get("type") or "").lower()
    text = (p.get("text") or "").lower()
    if t == "jumpball":
        return "jump", None
    if t.startswith("free throw"):
        return "ft", "tech" if "technical" in t or "flagrant" in t else None
    if p.get("shooting"):
        if "alley oop" in t:
            return "shot", "oop_dunk" if "dunk" in t else "oop"
        for word, detail in (("dunk", "dunk"), ("layup", "layup"), ("finger roll", "layup"), ("tip", "tip"),
                             ("hook", "hook")):
            if word in t:
                return "shot", detail
        return "shot", "jumper"
    if "rebound" in t:
        return "reb", "off" if "offensive" in t else "def"
    if "timeout" in t:
        return "timeout", "official" if "official" in t or not p.get("team") else None
    if "substitution" in t:
        return "sub", None
    if "review" in t or "challenge" in t:
        return "review", "overturned" if "overturned" in t else "stands"
    if "goaltending" in t:
        return "violation", "goaltending"
    if "kicked ball" in t:
        return "violation", "kicked"
    if "ejection" in t or "ejected" in text:
        return "eject", None
    if t == "end period":
        return "qend", None
    if t == "end game":
        return "end", None
    if "technical" in t or "defensive 3" in t or "delay" in t:
        return "foul", "tech"
    if "flagrant" in t:
        return "foul", "flagrant"
    if "offensive foul turnover" in t or "offensive charge turnover" in t:
        return "to", "quiet"                  # the foul itself is its own play just before
    if "offensive foul" in t or "offensive charge" in t:
        return "foul", "offensive"
    if "turnover" in t or "traveling" in t or "violation" in t or "back court" in t:
        if "shot clock" in t:
            return "to", "shotclock"
        return "to", "travel" if "travel" in t else None
    if "foul" in t:
        if "shooting" in t:
            return "foul", "shooting"
        if "take" in t:
            return "foul", "take"
        if "loose ball" in t:
            return "foul", "loose"
        return "foul", "personal"
    return "other", None


def _side_of_code(teams: dict) -> dict:
    return {t["code"]: side for side, t in teams.items()}


def _other(side: str | None) -> str | None:
    return {"home": "away", "away": "home"}.get(side)


def place(x: float | None, y: float | None, end: str | None) -> tuple[float, float] | None:
    """ESPN's half-court spot (feet; x across, y out from the rim) on the full
    court, at the basket ``end`` attacks."""
    if x is None or y is None or end not in ("home", "away"):
        return None
    depth = min(max(y + RIM_FROM_BASELINE, 0.3), FULL_COURT / 2 - 0.5)
    across = min(max(x, 0), COURT_W)
    return (round(depth, 1), round(COURT_W - across, 1)) if end == "away" else \
        (round(FULL_COURT - depth, 1), round(across, 1))


def _spot(depth: float, across: float, end: str) -> tuple[float, float]:
    return (depth, COURT_W - across) if end == "away" else (FULL_COURT - depth, across)


def _ft_of(type_text: str) -> tuple[int, int] | None:
    m = re.search(r"(\d+) of (\d+)", type_text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def _wall(value) -> float | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def players_of(box: dict, teams: dict) -> dict:
    """{athlete id: {n, f, h, j, sd}} from the box score."""
    side_of = _side_of_code(teams)
    out = {}
    for code, block in (box or {}).items():
        side = side_of.get(code)
        for p in block.get("players") or []:
            if p.get("id"):
                out[p["id"]] = {"n": p.get("short") or p.get("name"), "f": p.get("name"), "h": p.get("headshot"),
                                "j": p.get("jersey"), "sd": side, "st": bool(p.get("starter")),
                                "pos": (p.get("position") or "F")[:1].upper()}
    return out


def _period_starters(plays: list[dict], kinds: list[tuple], players: dict, period: int,
                     before: dict) -> dict:
    """The five on the floor at the start of ``period`` for each side: players
    who show up in the period before being subbed in, topped up from the
    previous lineup."""
    found = {"home": [], "away": []}
    subbed_in = set()
    for p, (kind, _detail) in zip(plays, kinds):
        if p.get("period") != period:
            continue
        ids = [a for a in p.get("athletes") or [] if a]
        if kind == "sub" and len(ids) >= 2:
            incoming, outgoing = ids[0], ids[1]
            side = (players.get(outgoing) or {}).get("sd")
            if side and outgoing not in subbed_in and outgoing not in found[side] and len(found[side]) < 5:
                found[side].append(outgoing)
            subbed_in.add(incoming)
            continue
        if kind in ("jump",):
            ids = ids[:2]
        for a in ids:
            side = (players.get(a) or {}).get("sd")
            if side and a not in subbed_in and a not in found[side] and len(found[side]) < 5:
                found[side].append(a)
    for side in ("home", "away"):
        for a in before.get(side) or []:
            if len(found[side]) >= 5:
                break
            if a not in found[side] and a not in subbed_in:
                found[side].append(a)
    return found


def build(plays: list[dict], teams: dict, box: dict) -> dict | None:
    """The replay for one game, or None when there are no plays."""
    if not plays or set(teams or {}) != {"home", "away"}:
        return None
    side_of = _side_of_code(teams)
    players = players_of(box, teams)
    kinds = [classify(p) for p in plays]
    starters = {side: [a for a, v in players.items() if v["sd"] == side and v["st"]][:5] for side in ("home", "away")}

    events = []
    lineup = {side: list(v) for side, v in starters.items()}
    fouls = {"home": 0, "away": 0}
    timeouts = {"home": TIMEOUTS_PER_GAME, "away": TIMEOUTS_PER_GAME}
    h = a = 0
    period = None
    first_wall = next((w for w in (_wall(p.get("wall")) for p in plays) if w is not None), None)
    shot_reset_t, shot_reset_v = 0.0, 24.0
    last_spot = None
    last_shot = None
    tip_done = False
    personal: dict[str, int] = {}

    for i, (p, (kind, detail)) in enumerate(zip(plays, kinds)):
        q = int(p.get("period") or 1)
        clock_left = _clock_left(p.get("clock"))
        t = elapsed(q, p.get("clock"))
        new_period = q != period
        if new_period:
            period = q
            fouls = {"home": 0, "away": 0}
            inferred = _period_starters(plays, kinds, players, q, lineup)
            if q > 1:
                lineup = inferred
            else:                       # the box score's starters, when it lists five
                lineup = {s: lineup[s] if len(lineup[s]) == 5 else inferred[s] for s in lineup}
            shot_reset_t, shot_reset_v = elapsed(q, "12:00" if q <= 4 else "5:00"), 24.0
            last_spot = None

        side = side_of.get(p.get("team"))
        ids = [x for x in p.get("athletes") or [] if x]
        text = (p.get("text") or "").lower()
        ev = {"id": p.get("id"), "q": q, "c": clock_left, "t": round(t, 1), "k": kind, "d": detail,
              "sd": side, "txt": p.get("text") or p.get("type") or ""}
        if first_wall is not None and _wall(p.get("wall")) is not None:
            ev["w"] = round(_wall(p.get("wall")) - first_wall, 1)

        # Shot clock at the moment of this play (estimated; replay only).
        sc = max(0.0, shot_reset_v - (t - shot_reset_t))
        if kind == "to" and detail == "shotclock":
            sc = 0.0                              # the one moment we know it exactly
        ev["sc"] = round(min(sc, clock_left), 1)

        # Who did what.
        if kind == "jump":
            ev["who"] = ids[:2]
            if len(ids) > 2:
                ev["gain"] = ids[2]
            if not tip_done:
                ev["d"] = "tip"
                tip_done = True
        elif kind == "sub" and len(ids) >= 2:
            ev["in"], ev["out"] = ids[0], ids[1]
            s = (players.get(ids[1]) or players.get(ids[0]) or {}).get("sd") or side
            if s:
                ev["sd"] = s
                if ids[1] in lineup[s]:
                    lineup[s][lineup[s].index(ids[1])] = ids[0]
                elif ids[0] not in lineup[s] and len(lineup[s]) < 5:
                    lineup[s].append(ids[0])
        else:
            ev["who"] = ids[:2] if kind == "foul" and detail == "tech" else ids[:1]
            if kind == "shot" and len(ids) > 1:
                if "assist" in text:
                    ev["ast"] = ids[1]
                elif "block" in text:
                    ev["blk"] = ids[1]
            if kind == "to" and len(ids) > 1 and "steal" in text:
                ev["stl"] = ids[1]

        # Which basket the play happened at, and where.
        offense = side
        if kind == "reb" and detail == "def" or kind == "foul" and detail in DEFENSIVE_FOULS or kind == "violation":
            offense = _other(side)
        spot = place(p.get("x"), p.get("y"), offense) if kind in ("shot", "reb", "to", "foul", "violation") else None
        if kind == "reb" and spot and last_shot and spot == last_shot and offense:
            # ESPN copies the shot's coordinates onto the rebound (91 of 93 in one game), so
            # it is not where the ball was caught: ours, between the rim and the shot.
            rx, ry = _spot(RIM_FROM_BASELINE, COURT_W / 2, offense)
            spot = (round(rx + (spot[0] - rx) * 0.3, 1), round(ry + (spot[1] - ry) * 0.3, 1))
            ev["est"] = 1
        if spot is None and offense:
            if kind == "ft":
                spot = _spot(FT_LINE_DEPTH, COURT_W / 2, offense)
            elif kind == "reb":
                spot = _spot(RIM_DEPTH, COURT_W / 2, offense)
            elif kind in ("foul", "to") and last_spot:
                spot = last_spot
        if spot:
            ev["x"], ev["y"] = spot
            last_spot = spot
        if kind == "shot":
            last_shot = spot
        if kind == "jump":
            ev["x"], ev["y"] = FULL_COURT / 2, COURT_W / 2

        # Shots and free throws.
        if kind in ("shot", "ft"):
            ev["m"] = bool(p.get("scoring"))
            ev["v"] = p.get("value") or 0
            ev["th"] = bool(p.get("three"))
        if kind == "ft":
            n = _ft_of(p.get("type"))
            if n:
                ev["ftn"] = f"{n[0]} of {n[1]}"

        # Score after the play.
        if p.get("home") is not None and p.get("away") is not None:
            h, a = p["home"], p["away"]
        ev["h"], ev["a"] = h, a

        # Team fouls (defensive fouls, this period) and timeouts left.
        if kind == "foul" and detail in DEFENSIVE_FOULS and side:
            fouls[side] += 1
        if kind == "foul" and detail != "tech" and ev.get("who"):
            fouler = ev["who"][0]
            personal[fouler] = personal.get(fouler, 0) + 1
            ev["pf"] = personal[fouler]
        if kind == "timeout" and detail != "official" and side:
            timeouts[side] = max(0, timeouts[side] - 1)
        ev["tf"] = [fouls["away"], fouls["home"]]
        ev["tl"] = [timeouts["away"], timeouts["home"]]

        # Lineups where they change: the first play of a period and every substitution.
        if new_period or kind == "sub":
            ev["on"] = {"away": list(lineup["away"]), "home": list(lineup["home"])}

        # Restart the shot clock after the play.
        if kind == "shot" and ev["m"] or kind == "jump" or kind == "to" or kind == "reb" and detail == "def":
            shot_reset_t, shot_reset_v = t, 24.0
        elif kind == "reb" and detail == "off":
            shot_reset_t, shot_reset_v = t, 14.0
        elif kind == "ft" and ev.get("m") and ev.get("ftn") and ev["ftn"].split(" of ")[0] == ev["ftn"].split(" of ")[1]:
            shot_reset_t, shot_reset_v = t, 24.0
        elif (kind == "foul" and detail in ("personal", "loose", "take", "flagrant") or kind == "violation" and detail == "kicked") and sc < 14:
            shot_reset_t, shot_reset_v = t, 14.0
        # The shot clock just after the play, so the page can run it down to the next one.
        ev["sa"] = round(min(max(0.0, shot_reset_v - (t - shot_reset_t)), clock_left), 1)
        events.append(ev)

    return {
        "teams": {side: {"code": t["code"], "name": t.get("name"), "colour": t.get("colour"), "logo": t.get("logo"),
                         "id": t.get("id")} for side, t in teams.items()},
        "players": players,
        "events": events,
        "periods": sorted({e["q"] for e in events}),
    }


def _clock_left(clock) -> float:
    m = re.match(r"^(\d+):(\d+(?:\.\d+)?)$", str(clock or ""))
    if m:
        return round(int(m.group(1)) * 60 + float(m.group(2)), 1)
    try:
        return round(float(clock), 1)
    except (TypeError, ValueError):
        return 0.0
