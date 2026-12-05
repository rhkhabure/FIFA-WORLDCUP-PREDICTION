"""Shared court geometry and line-ups for the "All ten" replay.

The planner itself is nba_replay_motion.py (docs/REPLAY_PLAYER_LOGIC.md); this
module keeps the court frame, attack spots, defensive shading and line-ups it
uses. History: it first held a per-play placement (replay plan section 11, T1).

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


