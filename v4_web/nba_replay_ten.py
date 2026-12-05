"""All ten players on the court, illustratively (NBA replay plan section 11, T1).

For every play of a replay timeline (nba_replay.build) this places all ten
players on the floor and plans the ball's path into the play. Only the
player in the play is at a real spot (ESPN's); the other nine are placed by
basketball rules, which the page says plainly (owner decision E2):

  attack     five spots at the attacking end; guards at the top and slots,
             forwards on the wings and corners, centres at the dunker spots
             and elbows; each player keeps close to where he was
  defence    guard on guard, big on big; each defender between his man and
             the rim, tighter on the ball, sagging into the paint far from it
  rebounds   everyone crashes towards the rim
  free throw the NBA line-up: shooter at the line, lane spots, rest outside
  jump ball  the centre-circle alignment
  stoppages  timeouts and quarter ends: players walk to their bench side (E3)

Court frame as nba_replay: 94 x 50 ft, away attacking the left basket.
Positions are sent in half-feet (integers) to keep the page small.
"""

from __future__ import annotations

import math

COURT_W, FULL = 50.0, 94.0
POS_ORDER = {"G": 0, "F": 1, "C": 2}
SLOTS = {
    "top": (31, 25), "lslot": (27, 13), "rslot": (27, 37), "lwing": (21, 5), "rwing": (21, 45),
    "lcorner": (3, 3), "rcorner": (3, 47), "ldunk": (5, 17), "rdunk": (5, 33), "lelbow": (19, 18), "relbow": (19, 32),
}
PREF = {
    "G": ["top", "lslot", "rslot", "lwing", "rwing"],
    "F": ["lwing", "rwing", "lcorner", "rcorner", "lslot", "rslot", "lelbow", "relbow"],
    "C": ["ldunk", "rdunk", "lelbow", "relbow", "lwing", "rwing"],
}
RIM_DEPTH = 5.25
HELP = (14, 25)
FT_SPOTS = {"def": [(7, 17), (7, 33), (13, 17)], "off": [(10, 17), (10, 33)], "out_off": [(31, 25), (26, 8)],
            "out_def": [(27, 25)]}
JUMP = {"away": [(41, 17), (41, 33), (36, 25), (50, 9)], "home": [(53, 17), (53, 33), (58, 25), (44, 41)]}
HUDDLE = {"away": (33.0, 5.0), "home": (61.0, 5.0)}
DEFENSIVE_FOULS = ("personal", "shooting", "flagrant", "take", "loose")


def other(side):
    return {"home": "away", "away": "home"}.get(side)


def court(depth: float, across: float, end: str) -> tuple[float, float]:
    """A spot at the basket ``end`` attacks, in the same mirror as nba_replay.place."""
    return (depth, COURT_W - across) if end == "away" else (FULL - depth, across)


def rim(end: str) -> tuple[float, float]:
    return court(RIM_DEPTH, 25, end)


def dist(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def toward(a, b, f) -> tuple[float, float]:
    return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f)


def clamp(p) -> tuple[float, float]:
    return (min(max(p[0], 0.5), FULL - 0.5), min(max(p[1], 0.5), COURT_W - 0.5))


def offence_of(ev: dict, held: str | None) -> str | None:
    """The team with the ball at the moment of this play."""
    k, d, sd = ev["k"], ev.get("d"), ev.get("sd")
    if k in ("shot", "ft", "to"):
        return sd or held
    if k == "reb":
        return sd if d == "off" else other(sd) or held
    if k == "foul":
        if d == "offensive":
            return sd or held
        if d in DEFENSIVE_FOULS:
            return other(sd) or held
        return held
    if k == "violation":
        return other(sd) or held
    return held


def _guard_first(ids: list, players: dict) -> list:
    return sorted(ids, key=lambda i: (POS_ORDER.get((players.get(i) or {}).get("pos", "F"), 1), ids.index(i)))


def attack(ids: list, players: dict, end: str, prev: dict, actor: str | None, spot) -> dict:
    """Five attackers at ``end``: the actor at his real spot, the rest in the
    preferred free slots, staying close to where they were."""
    out = {}
    taken = set()
    if actor in ids and spot:
        out[actor] = spot
    order = sorted([i for i in ids if i not in out],
                   key=lambda i: -POS_ORDER.get((players.get(i) or {}).get("pos", "F"), 1))   # bigs pick first
    for pid in order:
        pos = (players.get(pid) or {}).get("pos", "F")
        prefs = PREF.get(pos, PREF["F"])
        best, best_cost = None, None
        for name, (dep, acr) in SLOTS.items():
            if name in taken:
                continue
            p = court(dep, acr, end)
            if spot and dist(p, spot) < 9:
                continue
            rank = prefs.index(name) if name in prefs else 9
            cost = rank * 6 + (dist(prev[pid], p) * 0.25 if pid in prev else 0)
            if best_cost is None or cost < best_cost:
                best, best_cost = name, cost
        taken.add(best)
        out[pid] = court(*SLOTS[best], end)
    return out


def defend(def_ids: list, att_pos: dict, att_ids: list, players: dict, end: str, ball) -> dict:
    """Guard on guard, big on big; between the man and the rim."""
    r = rim(end)
    help_spot = court(*HELP, end)
    pairs = zip(_guard_first(def_ids, players), _guard_first(att_ids, players))
    out = {}
    for d, a in pairs:
        man = att_pos.get(a)
        if man is None:
            continue
        on_ball = ball is not None and dist(man, ball) < 3
        p = toward(man, r, 0.2 if on_ball else 0.34)
        if ball is not None and dist(man, ball) > 22:
            p = toward(p, help_spot, 0.3)
        out[d] = clamp(p)
    return out


def scenes(replay: dict) -> None:
    """Add to every event: ``tp`` (all ten positions at the play, half-feet),
    ``o`` (the team with the ball) and, for shots and turnovers, ``bp``
    (the ball's path into the play)."""
    if not replay:
        return
    players = replay.get("players") or {}
    on = {"away": [], "home": []}
    pos: dict = {}
    held = None
    ball = (47.0, 25.0)
    holder, restart = None, None
    first_ball = {}
    for ev in replay.get("events") or []:
        if ev["q"] not in first_ball and ev["k"] in ("shot", "to", "foul", "reb", "ft"):
            first_ball[ev["q"]] = offence_of(ev, None)
    period = None
    for ev in replay.get("events") or []:
        if ev["q"] != period:
            period = ev["q"]
            if period > 1:      # quarters after the first start with a sideline inbound at half court
                ball, holder, restart = (47.0, -1.5), None, ("sideline", first_ball.get(period))
        if ev.get("on"):
            on = ev["on"]
        ev["bl"] = [round(ball[0] * 2), round(ball[1] * 2)]       # where the ball is as the play starts
        k = ev["k"]
        actor = (ev.get("who") or [None])[0]
        spot = (ev["x"], ev["y"]) if "x" in ev else None
        o = offence_of(ev, held)
        new = {}

        if k == "jump":
            for jumper in (ev.get("who") or [])[:2]:
                s = (players.get(jumper) or {}).get("sd")
                if s:
                    new[jumper] = (45.8 if s == "away" else 48.2, 25.0)
            for side in ("away", "home"):
                rest = [i for i in on.get(side, []) if i not in new]
                for pid, p in zip(rest, JUMP[side]):
                    new[pid] = p
        elif k in ("timeout", "qend", "end"):
            for side in ("away", "home"):
                cx, cy = HUDDLE[side]
                for n, pid in enumerate(on.get(side, [])):
                    ang = n / 5 * 2 * math.pi
                    new[pid] = (cx + 2.6 * math.cos(ang), cy + 2.2 * math.sin(ang) + 1)
        elif k == "ft" and o:
            shooter = actor
            att = [i for i in on.get(o, []) if i != shooter]
            dfn = list(on.get(other(o), []))
            if shooter:
                new[shooter] = court(19, 25, o)
            spots_off = FT_SPOTS["off"] + FT_SPOTS["out_off"]
            for pid, p in zip(_guard_first(att, players)[::-1], spots_off):
                new[pid] = court(*p, o)
            spots_def = FT_SPOTS["def"] + FT_SPOTS["out_def"] + [(24, 42)]
            for pid, p in zip(_guard_first(dfn, players)[::-1], spots_def):
                new[pid] = court(*p, o)
        elif k == "sub" and ev.get("in") and ev.get("out"):
            new = dict(pos)
            if ev["out"] in new:
                new[ev["in"]] = new.pop(ev["out"])
        elif o and (k in ("shot", "reb", "to", "foul", "violation")):
            att_ids, def_ids = list(on.get(o, [])), list(on.get(other(o), []))
            att_actor = actor if actor in att_ids else None
            a_pos = attack(att_ids, players, o, pos, att_actor, spot if att_actor else None)
            focus = spot or ball
            d_pos = defend(def_ids, a_pos, att_ids, players, o, focus)
            if actor in def_ids and spot:
                d_pos[actor] = spot
            new = {**a_pos, **d_pos}
            if k == "reb":
                r = rim(o)
                new = {pid: (p if pid == actor else toward(p, r, 0.35)) for pid, p in new.items()}
        else:
            new = dict(pos)

        # Anyone on the floor without a spot yet (a gap in the data): their side's huddle.
        for side in ("away", "home"):
            for pid in on.get(side, []):
                if pid not in new:
                    new[pid] = pos.get(pid) or HUDDLE[side]
        new = {pid: clamp(p) for pid, p in new.items() if pid in on.get("away", []) + on.get("home", [])}

        # The ball's path into the play, each step with the player carrying it
        # (owner feedback 2026-12-05: no ball without a player, inbounds after baskets).
        if k in ("shot", "to") and o and (spot or k == "shot"):
            path = _carry(ev, o, on, players, new, ball, holder, restart, actor, spot)
            if len(path) > 1:
                ev["bp"] = [[round(x * 2), round(y * 2), pid or ""] for x, y, pid in path]
        elif k == "reb" and spot:
            ev["bp"] = [[round(ball[0] * 2), round(ball[1] * 2), ""], [round(spot[0] * 2), round(spot[1] * 2), actor or ""]]

        # Where the ball is after the play, who has it, and how play restarts.
        if k == "shot" and o:
            if ev.get("m"):
                ball, holder, restart = court(3.0, 25, o), None, ("inbound", other(o))     # through the net; the other team inbounds
            else:
                ball, holder, restart = toward(rim(o), spot or rim(o), 0.25), None, None
        elif k == "ft" and o:
            last = (ev.get("ftn") or "1 of 1").split(" of ")
            if ev.get("m") and last[0] == last[-1]:
                ball, holder, restart = court(3.0, 25, o), None, ("inbound", other(o))
            else:
                ball, holder, restart = rim(o), None, None
        elif k == "reb" and spot:
            ball, holder = spot, actor
            restart = ("outlet", other(o)) if ev.get("d") == "def" and actor else None
        elif k == "to":
            if ev.get("stl"):
                holder = ev["stl"]
                last = ev.get("bp", [])[-1:] or None
                ball = (last[0][0] / 2, last[0][1] / 2) if last else (spot or ball)
                restart = ("steal", other(o))
            else:
                ball, holder, restart = spot or ball, None, ("sideline", other(o))
        elif k == "jump":
            ball, holder, restart = (47.0, 25.0), ev.get("gain"), None

        ev["tp"] = {pid: [round(x * 2), round(y * 2)] for pid, (x, y) in new.items()}
        ev["o"] = o
        pos = new
        held = o


def _carry(ev, o, on, players, new, ball, holder, restart, actor, spot) -> list:
    """The ball's way into a shot or turnover as (x, y, carrier) steps:
    the restart (inbound, outlet, steal), the bring-up, the assist, the play."""
    own = on.get(o, [])
    by_pos = _guard_first(own, players)
    pg = by_pos[0] if by_pos else None
    big = by_pos[-1] if by_pos else None
    defending = other(o)                                     # the basket the attack starts from
    steps = [(ball[0], ball[1], holder if holder in own else None)]
    entry = court(34, 18 if (pg and new.get(pg, (0, 25))[1] < 25) else 32, o)

    if restart and restart[1] == o and restart[0] in ("inbound", "sideline"):
        if restart[0] == "inbound":
            out_spot = court(-1.5, 21, defending)                # behind the baseline the other team scored on
            catch = court(13, 13, defending)
        else:
            out_spot = (min(max(ball[0], 6), 88), -1.5 if ball[1] < 25 else 51.5)   # from the nearer sideline
            catch = toward(out_spot, (47, 25), 0.25)
        inbounder = big if big != pg else (by_pos[1] if len(by_pos) > 1 else None)
        steps.append((ball[0], ball[1], inbounder))               # he picks the ball up where it lies
        steps.append((out_spot[0], out_spot[1], inbounder))       # carries it out
        steps.append((catch[0], catch[1], pg))
        steps.append((entry[0], entry[1], pg))
        holder = pg
    elif restart and restart[1] == o and restart[0] == "outlet" and holder in own:
        outlet = court(24, 6 if ball[1] > 25 else 44, defending)
        if pg and pg != holder:
            steps.append((outlet[0], outlet[1], pg))
        steps.append((entry[0], entry[1], pg or holder))
        holder = pg or holder
    elif restart and restart[1] == o and restart[0] == "steal" and holder in own:
        steps.append((entry[0], entry[1], holder))
    elif holder not in own and own:
        # A loose ball: the nearest teammate goes and gets it, then the handler sets up.
        pick = min((p for p in own if p in new), key=lambda p: dist(new[p], ball), default=None)
        if pick:
            steps.append((ball[0], ball[1], pick))
            if pg and pg != pick and pg in new:
                steps.append((new[pg][0], new[pg][1], pg))
        holder = pg or pick

    if ev["k"] == "to" and ev.get("stl") in new and spot:
        stl = ev["stl"]
        if "pass" in (ev.get("txt") or "").lower():          # intercepted: he steps into the passing lane
            if actor in own and actor in new:                # the ball gets to the passer first
                steps.append((new[actor][0], new[actor][1], actor))
            steps.append((spot[0], spot[1], stl))
        else:                                                # stripped off the dribble
            if actor in own:
                steps.append((spot[0], spot[1], actor))
            toward_x = 1.5 if defending == "home" else -1.5   # the stealer's team attacks ``defending``'s basket
            steps.append((spot[0] + toward_x, spot[1], stl))
        return _dedupe_steps(steps)

    ast = ev.get("ast")
    if ast and ast in new:
        steps.append((new[ast][0], new[ast][1], ast))
    target = spot or (new.get(actor) if actor else None)
    if target and actor:
        steps.append((target[0], target[1], actor))
    return _dedupe_steps(steps)


def _dedupe_steps(steps):
    out = []
    for s in steps:
        if not out or dist(out[-1][:2], s[:2]) > 1.5 or out[-1][2] != s[2]:
            out.append(s)
    return out


def _dedupe(path):
    out = []
    for p in path:
        if not out or dist(out[-1], p) > 1.5:
            out.append(p)
    return out
