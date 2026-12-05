"""Court replay, "All ten": the player and ball planner (docs/REPLAY_PLAYER_LOGIC.md, L1–L5).

For every play this writes a timed **script**: where each of the ten players
moves (with walking, jogging, running and sprinting speeds and acceleration)
and what the ball does (held, in flight, loose, dead), from the end of the
previous play to the end of this one. The page only plays the script back,
so every rule here can be tested.

Priorities (rulebook section 1): the facts (who, where, when) > the ball is
always somewhere real > time > bodies > basketball sense.

Frame: 94 x 50 ft, away team attacking the left basket (as the shot chart).
Output per event, key ``mv`` (compact: times in 1/20 s, positions in half-feet):
  d     script length          a    the moment of the play (shot release, catch…)
  p     {player: [[t0, t1, x0, y0, x1, y1, k], …]}  runs; k = time spent speeding
        up (and slowing down) in 1/20 s; position follows a trapezoid profile
  b     ball: [["h", t0, t1, player, dribbling], ["f", t0, t1, x0, y0, x1, y1, arc],
              ["l", t0, t1, x0, y0, x1, y1], ["d", t0, t1, x, y]]
  j     [[player, t]] jumps          hit  ball reaches the rim (shots)
  idle  [[t0, t1]] stretches Quick may fast-forward       tag, egg
"""

from __future__ import annotations

import hashlib
import math

from nba_replay_ten import (DEFENSIVE_FOULS, FT_SPOTS, HUDDLE, JUMP, POS_ORDER, SLOTS, PREF, attack, clamp,
                            court, dist, other, rim, toward)

WALK, JOG, RUN, SPRINT = 5.0, 11.0, 20.0, 26.0   # feet a second
ACCEL = 12.0                                       # feet a second, per second
PASS_SPEED, LOB_SPEED = 40.0, 25.0
TICK = 0.05
CATCH_SHOOT = 0.35                                 # catch to release
TABLE = (47.0, -1.5)                               # scorer's table: substitutions


def _pos_of(players, pid):
    return (players.get(pid) or {}).get("pos", "F")


def _hash01(text: str) -> float:
    return int(hashlib.md5(text.encode()).hexdigest()[:6], 16) / 0xFFFFFF


def travel(d: float, v: float) -> tuple[float, float]:
    """(time, time spent speeding up) to cover d feet, top speed v, from and to a stop."""
    if d < 0.05:
        return 0.0, 0.0
    ta = v / ACCEL
    if d >= v * ta:
        return d / v + ta, ta
    t = 2 * math.sqrt(d / ACCEL)
    return t, t / 2


def profile(seg, t):
    """Position on a run at time t (trapezoid speed: speed up for k, cruise, slow down for k).
    An 8th value, if present, is when the run was cut short: he stops there."""
    if len(seg) > 7 and t > seg[7]:
        t = seg[7]
    t0, t1, x0, y0, x1, y1, k = seg[:7]
    if t <= t0:
        return x0, y0
    if t >= t1:
        return x1, y1
    T = t1 - t0
    k = min(k, T / 2)
    u = t - t0
    if k <= 1e-6:
        f = u / T
    else:
        vmax = 1.0 / (T - k)                       # distance normalised to 1
        if u < k:
            f = vmax * u * u / (2 * k)
        elif u <= T - k:
            f = vmax * (k / 2 + (u - k))
        else:
            r = T - u
            f = 1 - vmax * r * r / (2 * k)
    return x0 + (x1 - x0) * f, y0 + (y1 - y0) * f


class Track:
    """One player's runs within a script (time 0 = the start of the script)."""

    def __init__(self, start, carry=None):
        self.start = start
        self.segs = list(carry or [])

    def pos(self, t):
        p = self.start
        for s in self.segs:
            if s[0] > t:
                break
            p = profile(s, t)
        return p

    def busy_until(self):
        return _end(self.segs[-1]) if self.segs else 0.0

    def cut(self, t):
        """Stop whatever he's doing at t; positions before t are unchanged."""
        keep = []
        for s in self.segs:
            if s[0] >= t:
                continue
            if _end(s) > t:
                s = list(s[:7]) + [t]
            keep.append(s)
        self.segs = keep

    def go(self, t, target, v):
        """Run to target from time t at top speed v; returns arrival time."""
        self.cut(t)
        p = self.pos(t)
        d = dist(p, target)
        T, k = travel(d, v)
        if T > 0:
            self.segs.append([t, t + T, p[0], p[1], target[0], target[1], k])
        return t + T

    def arrive(self, t, target, when, vmax=SPRINT):
        """Leave at t and arrive at ``when`` if a body can; otherwise as soon as
        possible at vmax. Returns the actual arrival time."""
        self.cut(t)
        p = self.pos(t)
        d = dist(p, target)
        if d < 0.05:
            return t
        T = max(when - t, 0.05)
        disc = T * T - 4 * d / ACCEL
        if disc >= 0:
            k = (T - math.sqrt(disc)) / 2
            if d / (T - k) <= vmax:
                self.segs.append([t, t + T, p[0], p[1], target[0], target[1], k])
                return t + T
        return self.go(t, target, vmax)

    def place(self, t, target):
        """Stand somewhere from t (used for walk-ons from the table)."""
        self.cut(t)
        self.segs.append([t, t + 0.01, target[0], target[1], target[0], target[1], 0])


class Script:
    def __init__(self, world, event):
        self.w = world
        self.e = event
        self.tracks = {pid: Track(world.pos[pid], world.carry.get(pid)) for pid in world.on_court()}
        self.ball = []
        self.jumps, self.idle = [], []
        self.hit = None
        self.a = 0.0
        self.tag = None
        self.egg = None
        self.locked = set()            # players with a job in this play (stealer…): defence leaves them
        bs = world.ball
        if bs[0] == "h":
            self.ball.append(["h", 0.0, 0.0, bs[1], bs[2]])
        elif bs[0] in ("d", "l"):
            self.ball.append(["d", 0.0, 0.0, bs[1][0], bs[1][1]])

    # ── ball ────────────────────────────────────────────────────────────
    def _push(self, kf):
        if self.ball:
            self.ball[-1][2] = kf[1]
        self.ball.append(kf)

    def hold(self, t, pid, dribble=True):
        self._push(["h", t, t, pid, 1 if dribble else 0])

    def fly(self, t0, t1, p0, p1, arc):
        self._push(["f", t0, t1, p0[0], p0[1], p1[0], p1[1], arc])

    def loose(self, t0, t1, p0, p1):
        self._push(["l", t0, t1, p0[0], p0[1], p1[0], p1[1]])

    def dead(self, t, p):
        self._push(["d", t, t, p[0], p[1]])

    def ball_state(self, t):
        cur = self.ball[-1] if self.ball else None
        for kf in self.ball:
            if kf[1] <= t:
                cur = kf
        return cur

    def ball_pos(self, t):
        kf = self.ball_state(t)
        if kf is None:
            return (47.0, 25.0)
        if kf[0] == "h":
            return self.at(kf[3], t)
        if kf[0] == "d":
            return (kf[3], kf[4])
        if kf[0] in ("f", "l"):
            f = 1.0 if kf[2] <= kf[1] else min(1.0, max(0.0, (t - kf[1]) / (kf[2] - kf[1])))
            return (kf[3] + (kf[5] - kf[3]) * f, kf[4] + (kf[6] - kf[4]) * f)
        return (47.0, 25.0)

    def ball_free(self, pid):
        """When ``pid`` is last done with the ball in this script so far (holding or throwing)."""
        last = 0.0
        for n, kf in enumerate(self.ball):
            if kf[0] == "h" and kf[3] == pid:
                nxt = self.ball[n + 1] if n + 1 < len(self.ball) else None
                last = max(last, nxt[1] if nxt else kf[1])
        return last

    def holder(self, t):
        kf = self.ball_state(t)
        return kf[3] if kf and kf[0] == "h" else None

    # ── players ─────────────────────────────────────────────────────────
    def at(self, pid, t):
        tr = self.tracks.get(pid)
        return tr.pos(t) if tr else self.w.pos.get(pid, (47.0, 25.0))

    def go(self, pid, t, target, v):
        return self.tracks[pid].go(t, clamp_out(target), v) if pid in self.tracks else t

    def arrive(self, pid, t, target, when, vmax=SPRINT):
        return self.tracks[pid].arrive(t, clamp_out(target), when, vmax) if pid in self.tracks else when

    def pass_ball(self, t, frm, to, target, lob=False, lead_run=SPRINT):
        """``frm`` (holding) passes to ``to``, who gets to ``target`` for the catch.
        The pass leaves at t at the earliest, and waits for the receiver."""
        speed = LOB_SPEED if lob else PASS_SPEED
        p0 = self.at(frm, t)
        flight = max(0.25, dist(p0, target) / speed)
        t_rx = self.arrive(to, t, target, t + flight, lead_run)     # receiver's run
        launch = max(t, t_rx - flight)
        p0 = self.at(frm, launch)
        flight = max(0.25, dist(p0, target) / speed)
        land = launch + flight
        if t_rx > land:                     # he can't quite get there: the pass leads him
            land = t_rx
            launch = land - flight
        self.fly(launch, land, p0, target, 1.0 if lob else 0.35)
        self.hold(land, to)
        return land

    def dribble_to(self, pid, t, target, v):
        self.hold(t, pid, True)
        return self.go(pid, t, target, v)

    def finish(self, dur):
        out = {}
        carry = {}
        for pid, tr in self.tracks.items():
            segs = []
            for s in tr.segs:
                if _end(s) > dur and s[0] < dur:       # still running when the script ends: carry on
                    c = [s[0] - dur, s[1] - dur, s[2], s[3], s[4], s[5], s[6]]
                    if len(s) > 7:
                        c.append(s[7] - dur)
                    carry[pid] = [c]
                segs.append(s)
            out[pid] = segs
        if self.ball:
            self.ball[-1][2] = max(self.ball[-1][2], dur)
        return out, carry


def _end(s):
    """When a run really ends (cut short, or as planned)."""
    return min(s[1], s[7]) if len(s) > 7 else s[1]


def clamp_out(p):
    """Inside the court, or just outside it (inbounds, the table)."""
    return (min(max(p[0], -2.5), 96.5), min(max(p[1], -2.5), 52.5))


def _enc_t(t):
    return int(round(t / TICK))


def _enc_p(v):
    return int(round(v * 2))


class World:
    def __init__(self, players):
        self.players = players
        self.on = {"away": [], "home": []}
        self.pos = {}
        self.carry = {}
        self.ball = ("d", (47.0, 25.0))
        self.offense = None
        self.restart = None            # ("inbound"|"sideline"|"live"|"ft", team)
        self.poss_t = 0.0
        self.poss_kind = "jump"
        self.tail = 0.0                # script time already spent after the last play
        self.last_t = 0.0

    def on_court(self):
        return list(self.on.get("away", [])) + list(self.on.get("home", []))

    def team(self, side):
        return list(self.on.get(side, []))

    def by_pos(self, side):
        ids = self.team(side)
        return sorted(ids, key=lambda i: (POS_ORDER.get(_pos_of(self.players, i), 1), ids.index(i)))


# ── shot styles from ESPN's wording (rulebook 5.1) ─────────────────────────

def shot_style(e, prev):
    text = (e.get("txt") or "").lower()
    d = e.get("d") or ""
    near = e.get("x") is not None and dist((e["x"], e["y"]), rim(e["sd"])) < 6
    if e["k"] == "ft":
        return "ft"
    if "putback" in text or d == "tip" or (prev and prev.get("k") == "reb" and prev.get("d") == "off"
                                           and (prev.get("who") or [None])[0] == (e.get("who") or [None])[0]
                                           and e["t"] - prev["t"] <= 3 and near):
        return "putback"
    if d.startswith("oop"):
        return "oop"
    if "cutting" in text:
        return "cut"
    if "hook" in text or "turnaround" in text or "post" in text:
        return "post"
    if "driving" in text or "running" in text or (near and not e.get("ast")):
        return "drive"
    if e.get("ast"):
        return "catch"
    return "pullup"


def _possession_type(world, e):
    since = e["t"] - world.poss_t
    if world.poss_kind == "live" and since <= 4.5:
        return "breakaway", "BREAKAWAY"
    if world.poss_kind == "live" and since <= 7.5:
        return "fast", "FAST BREAK"
    if since <= 12:
        return "early", "EARLY OFFENSE"
    return "half", "HALF COURT"


def _out_dir(spot, end):
    """Unit vector from the rim out through the spot (towards the top if at the rim)."""
    r = rim(end)
    dx, dy = spot[0] - r[0], spot[1] - r[1]
    n = math.hypot(dx, dy)
    if n < 2:
        dx, dy = (1.0, 0.0) if end == "away" else (-1.0, 0.0)
        n = 1.0
    return dx / n, dy / n


def _along(spot, end, feet):
    ux, uy = _out_dir(spot, end)
    return clamp((spot[0] + ux * feet, spot[1] + uy * feet))


# ── the planner ────────────────────────────────────────────────────────────

class Planner:
    def __init__(self, replay):
        self.r = replay
        self.events = replay.get("events") or []
        self.players = replay.get("players") or {}
        self.w = World(self.players)

    def run(self):
        period = None
        for i, e in enumerate(self.events):
            if e.get("on"):
                self._lineup(e["on"])
            if e["q"] != period:
                period = e["q"]
                self._period_start(i, e)
            gap = max(0.0, e["t"] - self.w.last_t) if e["q"] == (self.events[i - 1]["q"] if i else e["q"]) else 0.0
            sc = Script(self.w, e)
            dur = self._plan(sc, i, e, gap)
            tracks, carry = sc.finish(dur)
            e["mv"] = self._encode(sc, tracks, dur)
            # Carry the world into the next play.
            self.w.pos = {pid: sc.at(pid, dur) for pid in sc.tracks}
            self.w.carry = carry
            kf = sc.ball_state(dur)
            if kf is None:
                pass
            elif kf[0] == "h":
                self.w.ball = ("h", kf[3], kf[4])
            else:
                self.w.ball = ("l" if kf[0] in ("l", "f") else "d", sc.ball_pos(dur))
            self.w.tail = max(0.0, dur - sc.a)
            self.w.last_t = e["t"]

    # ── bookkeeping ────────────────────────────────────────────────────
    def _lineup(self, on):
        old = set(self.w.on_court())
        self.w.on = {"away": list(on.get("away", [])), "home": list(on.get("home", []))}
        for pid in self.w.on_court():
            if pid not in self.w.pos:
                self.w.pos[pid] = TABLE
        if self.w.ball[0] == "h" and self.w.ball[1] not in self.w.on_court():
            # The player holding a dead ball was substituted: it stays where he was.
            self.w.ball = ("d", self.w.pos.get(self.w.ball[1], (47.0, 25.0)))
        for pid in list(self.w.pos):
            if pid not in self.w.on_court():
                self.w.pos.pop(pid, None)
                self.w.carry.pop(pid, None)
        return old

    def _period_start(self, i, e):
        if e["q"] == 1:
            for side in ("away", "home"):
                for pid, p in zip(self.w.team(side), [(45.8 if side == "away" else 48.2, 25.0)] + JUMP[side]):
                    self.w.pos[pid] = p
            self.w.ball = ("d", (47.0, 25.0))
            return
        first = next((x for x in self.events[i:] if x["k"] in ("shot", "to", "foul", "reb", "ft")), None)
        team = None
        if first:
            from nba_replay_ten import offence_of
            team = offence_of(first, None)
        self.w.ball = ("d", (47.0, -1.0))
        self.w.restart = ("sideline", team)
        self.w.poss_kind, self.w.poss_t = "dead", e["t"]
        self.w.carry = {}

    def _encode(self, sc, tracks, dur):
        p = {pid: [[_enc_t(s[0]), _enc_t(s[1]), _enc_p(s[2]), _enc_p(s[3]), _enc_p(s[4]), _enc_p(s[5]), _enc_t(s[6])]
                   + ([_enc_t(s[7])] if len(s) > 7 and s[7] < s[1] else [])
                   for s in segs] for pid, segs in tracks.items()}
        b = []
        for kf in sc.ball:
            if kf[0] == "h":
                b.append(["h", _enc_t(kf[1]), _enc_t(kf[2]), kf[3], kf[4]])
            elif kf[0] == "f":
                b.append(["f", _enc_t(kf[1]), _enc_t(kf[2]), _enc_p(kf[3]), _enc_p(kf[4]), _enc_p(kf[5]), _enc_p(kf[6]), round(kf[7], 2)])
            elif kf[0] == "l":
                b.append(["l", _enc_t(kf[1]), _enc_t(kf[2]), _enc_p(kf[3]), _enc_p(kf[4]), _enc_p(kf[5]), _enc_p(kf[6])])
            else:
                b.append(["d", _enc_t(kf[1]), _enc_t(kf[2]), _enc_p(kf[3]), _enc_p(kf[4])])
        out = {"d": _enc_t(dur), "a": _enc_t(sc.a), "p": p, "b": b}
        if sc.jumps:
            out["j"] = [[pid, _enc_t(t)] for pid, t in sc.jumps]
        if sc.hit is not None:
            out["hit"] = _enc_t(sc.hit)
        if sc.idle:
            out["idle"] = [[_enc_t(a), _enc_t(b)] for a, b in sc.idle if b - a > 0.3]
        if sc.tag:
            out["tag"] = sc.tag
        if sc.egg:
            out["egg"] = sc.egg
        return out

    # ── dispatch ───────────────────────────────────────────────────────
    def _plan(self, sc, i, e, gap):
        k = e["k"]
        nxt = self.events[i + 1] if i + 1 < len(self.events) else None
        prev = self.events[i - 1] if i else None
        if k in ("shot",) or (k == "to" and e.get("d") != "quiet") or (k == "foul" and e.get("d") == "offensive"):
            return self._action(sc, i, e, gap, prev, nxt)
        if k == "reb":
            return self._rebound(sc, i, e, nxt)
        if k == "ft":
            return self._free_throw(sc, i, e, prev, nxt)
        if k == "foul":
            return self._foul(sc, i, e, nxt)
        if k in ("timeout", "qend", "end"):
            return self._huddle(sc, e)
        if k == "sub":
            return self._sub(sc, e)
        if k == "jump":
            return self._jump(sc, e)
        if k == "violation":
            return self._whistle(sc, e)
        return self._still(sc, 1.2)

    # ── restarts (rulebook 3.1) ────────────────────────────────────────
    def _restart(self, sc, O, t, ptype):
        w = self.w
        D = other(O)
        guards = w.by_pos(O)
        pg = guards[0] if guards else None
        quick = ptype in ("breakaway", "fast")
        pace = RUN if quick else JOG
        kind = w.restart[0] if w.restart and w.restart[1] == O else None
        holder = sc.holder(t)
        if kind == "inbound" or (kind == "sideline" and holder not in w.team(O)):
            ball = sc.ball_pos(t)
            if kind == "inbound":
                out_spot = court(-1.8, 21 if ball[1] < 25 else 29, D)
                catch = court(12, 12 if ball[1] < 25 else 38, D)
            else:
                out_spot = (min(max(ball[0], 4), 90), -1.5 if ball[1] < 25 else 51.5)
                catch = toward(out_spot, (47, 25), 0.22)
            big = guards[-1] if guards else None
            inbounder = big if big != pg else (guards[1] if len(guards) > 1 else pg)
            if kind == "inbound":
                t_pick = sc.go(inbounder, t, ball, pace)                   # walks to the ball under the net
                sc.hold(t_pick, inbounder, False)
                t_out = sc.go(inbounder, t_pick + 0.2, out_spot, WALK if not quick else JOG)
            else:
                t_out = sc.go(inbounder, t, out_spot, pace)                # to the sideline spot
                if ball != out_spot:
                    sc.loose(t, min(t_out, t + 0.8), ball, out_spot)       # the ball goes out to him
                    sc.dead(min(t_out, t + 0.8), out_spot)
                sc.hold(t_out, inbounder, False)
            receiver = pg if pg != inbounder else (guards[1] if len(guards) > 1 else pg)
            t_in = sc.pass_ball(t_out + 0.4, inbounder, receiver, catch, lead_run=pace)
            sc.go(inbounder, t_in + 0.1, court(20, 25, D), pace)            # and steps back in
            w.restart = None
            return t_in, receiver
        if holder in w.team(O):
            w.restart = None
            if kind == "live" and holder != pg and pg and _pos_of(self.players, holder) != "G" and ptype != "breakaway":
                # A big's defensive rebound: outlet to the point guard on the wing.
                outlet = court(22, 6 if sc.at(holder, t)[1] < 25 else 44, D)
                t = sc.pass_ball(t + 0.35, holder, pg, outlet, lead_run=RUN)
                return t, pg
            return t, holder
        w.restart = None
        # A loose ball: the nearest attacker goes and gets it.
        ball = sc.ball_pos(t)
        pick = min(w.team(O), key=lambda p: dist(sc.at(p, t), ball), default=None)
        if pick:
            t_p = sc.go(pick, t, ball, RUN)
            sc.hold(t_p, pick)
            return t_p, pick
        return t, None

    # ── a possession that ends in a shot, turnover or offensive foul ────
    def _action(self, sc, i, e, gap, prev, nxt):
        w = self.w
        O = e["sd"] if e["k"] != "foul" else e["sd"]
        if O not in ("home", "away"):
            return self._still(sc, 1.0)
        D = other(O)
        if w.offense != O and w.restart is None:      # possession changed without a known restart
            w.restart = ("sideline", O)
            w.poss_kind, w.poss_t = "dead", w.last_t
        w.offense = O
        ptype, tag = _possession_type(w, e)
        sc.tag = tag
        actor = (e.get("who") or [None])[0]
        ast = e.get("ast")
        spot = (e["x"], e["y"]) if "x" in e else None
        avail = max(0.0, gap - w.tail)                # script time this possession has, per the clock

        t, handler = self._restart(sc, O, 0.0, ptype)
        if handler is None:
            return self._still(sc, 1.0)
        style = shot_style(e, prev) if e["k"] == "shot" else e["k"]
        if e["k"] == "shot" and ptype in ("breakaway", "fast") and spot and dist(spot, rim(O)) < 8 and style not in ("putback", "oop"):
            style = "run"

        guards = w.by_pos(O)
        pg = guards[0] if guards else handler
        pace = {"breakaway": SPRINT, "fast": RUN, "early": RUN, "half": JOG}[ptype]

        # Where the action starts and who needs the ball there (rulebook 5.1/5.2).
        start_holder, act_time = self._action_needs(e, style, actor, ast, spot, O)

        # Bring-up: the handler takes it over half court (in transition, straight at the action).
        in_back = (sc.at(handler, t)[0] > 47) == (O == "away")
        entry = court(31, 25 + (-8 if (spot and spot[1] < 25) else 8), O)
        if in_back and style not in ("run",):
            t = sc.dribble_to(handler, t, entry, pace)
        # Teammates to their spacing spots (lanes in transition), keeping the action spots free.
        self._space(sc, O, 0.0, spot, (handler,), ptype)

        # Set-up with the time the clock gives: swing the ball, then hold (Quick skips it).
        needed = t + act_time
        spare = avail - needed
        if spare > 2.5 and ptype in ("half", "early"):
            t = self._swing(sc, O, t, handler, spare, (actor, ast))
        handler = sc.holder(t) or handler

        # The action itself, ending at the release.
        rel = self._do_action(sc, e, style, O, t, handler, actor, ast, spot, ptype, i, nxt)
        sc.a = rel
        self._defend(sc, O, rel, e)
        tail = self._after(sc, e, O, rel, actor, spot, i, nxt)
        if e["k"] == "to" and e.get("stl"):
            w.offense, w.restart = D, ("live", D)
            w.poss_kind, w.poss_t = "live", e["t"]
        elif e["k"] in ("to", "foul"):
            w.offense, w.restart = D, ("sideline", D)
            w.poss_kind, w.poss_t = "dead", e["t"]
        return max(rel + tail, 0.3)

    def _action_needs(self, e, style, actor, ast, spot, O):
        times = {"drive": 1.6, "pullup": 1.0, "catch": 1.0, "cut": 1.4, "oop": 1.4, "post": 1.8,
                 "putback": 0.5, "run": 1.2, "to": 1.0, "foul": 1.0}
        return (ast if style in ("catch", "cut", "oop") else actor), times.get(style, 1.0)

    def _space(self, sc, O, t, spot, busy, ptype):
        w = self.w
        ids = [p for p in w.team(O) if p not in busy]
        if not ids:
            return
        pos = {p: sc.at(p, t) for p in w.team(O)}
        slots = attack(w.team(O), self.players, O, pos, None, spot)
        v = JOG if ptype == "half" else RUN
        for p in ids:
            t = max(0.0, sc.tracks[p].busy_until(), sc.ball_free(p)) if p in sc.tracks else 0.0   # after his restart and ball duties
            target = slots.get(p)
            if ptype in ("breakaway", "fast"):        # lanes: wide and ahead, trailer behind
                lane = 5 if pos[p][1] < 25 else 45
                big = _pos_of(self.players, p) == "C"
                target = court(30, 25, O) if big else court(16, lane, O)
            if target:
                sc.go(p, t, target, v)
            t = 0.0

    def _swing(self, sc, O, t, handler, spare, busy):
        """Ball movement while the clock allows: swing passes around the perimeter."""
        w = self.w
        t0 = t
        perim = [p for p in w.team(O) if p not in busy and _pos_of(self.players, p) != "C" and p != handler]
        swings = min(3, int(spare // 3.5), len(perim))
        cur = handler
        for n in range(swings):
            rx = perim[n % len(perim)]
            target = sc.at(rx, t + 0.8)
            t = sc.pass_ball(t + 0.8, cur, rx, target, lead_run=JOG)
            cur = rx
        hold_to = t0 + spare - 0.5
        if hold_to > t:
            sc.idle.append((t, hold_to))
            t = hold_to
        return t

    def _feed(self, sc, t, frm, to, target, lob=False, run=RUN):
        """Get the ball from the holder to ``to`` at ``target``; returns catch time."""
        if frm == to:
            return sc.dribble_to(to, t, target, run)
        return sc.pass_ball(t, frm, to, target, lob=lob, lead_run=run)

    def _do_action(self, sc, e, style, O, t, handler, actor, ast, spot, ptype, i, nxt):
        w = self.w
        players = self.players
        r = rim(O)
        if spot is None:
            spot = sc.at(actor, t) if actor else sc.ball_pos(t)
        k = e["k"]
        if k == "to":
            return self._turnover(sc, e, O, t, handler, actor, spot)
        if k == "foul":                                   # offensive foul: he drives into a set defender
            t = self._feed(sc, t, handler, actor, _along(spot, O, 10), run=JOG)
            return sc.dribble_to(actor, t, spot, RUN)
        egg_curry = (style == "catch" and e.get("th") and e.get("m") and
                     (players.get(actor) or {}).get("f") == "Stephen Curry" and self.r["teams"][O]["code"] == "GSW")
        if egg_curry:
            return self._elevator(sc, O, t, handler, actor, ast, spot)
        if style == "putback":
            if sc.holder(t) != actor:
                t = self._feed(sc, t, handler, actor, spot)
            rel = t + 0.35
        elif style == "drive":
            start = _along(spot, O, 16)
            t = self._feed(sc, t, handler, actor, start)
            rel = sc.dribble_to(actor, t, spot, RUN) + 0.1
        elif style == "run":
            if handler == actor:
                rel = sc.dribble_to(actor, t, spot, SPRINT)
            else:                                         # the ahead pass to the runner
                lead = _along(spot, O, 10)
                t = sc.pass_ball(t, handler, actor, lead, lead_run=SPRINT)
                rel = sc.dribble_to(actor, t, spot, SPRINT) + 0.05
        elif style == "pullup":
            start = _along(spot, O, 8)
            t = self._feed(sc, t, handler, actor, start, run=JOG)
            rel = sc.dribble_to(actor, t, spot, RUN) + 0.2
        elif style == "post":
            block = court(7, 18 if spot[1] < 25 else 32, O)
            feeder = ast or handler
            if feeder != handler and handler != actor:
                t = self._feed(sc, t, handler, feeder, sc.at(feeder, t))
            t = self._feed(sc, t, sc.holder(t) or feeder, actor, block)
            rel = sc.dribble_to(actor, t + 0.6, spot, WALK) + 0.25
        elif style in ("cut", "oop"):
            feeder = ast or handler
            perch = court(26, 25 if style == "oop" else (12 if spot[1] < 25 else 38), O)
            if feeder != handler:
                t = self._feed(sc, t, handler, feeder, perch)
            elif dist(sc.at(feeder, t), perch) > 3:
                t = sc.dribble_to(feeder, t, perch, JOG)
            wing = court(18, 4 if spot[1] < 25 else 46, O) if style == "cut" else court(16, 44 if spot[1] < 25 else 6, O)
            sc.go(actor, t, wing, RUN)
            t_ready = sc.tracks[actor].busy_until() if actor in sc.tracks else t
            rel = sc.pass_ball(max(t, t_ready - 0.6), feeder, actor, spot, lob=(style == "oop"), lead_run=SPRINT) + 0.1
        else:                                              # catch and shoot
            feeder = ast or handler
            if feeder != handler:
                t = self._feed(sc, t, handler, feeder, sc.at(feeder, t))
            corner = spot[0] < 14 or spot[0] > 80
            if corner and feeder:                          # drive and kick
                t = sc.dribble_to(feeder, t, court(12, 25, O), RUN)
            rel = sc.pass_ball(t, feeder, actor, spot, lead_run=RUN) + CATCH_SHOOT
        return rel

    def _elevator(self, sc, O, t, handler, actor, ast, spot):
        """Easter egg: Golden State's elevator doors for Stephen Curry's three."""
        sc.egg = "elevator"
        sc.tag = "ELEVATOR DOORS"
        w = self.w
        door_mid = _along(spot, O, -7)
        ux, uy = _out_dir(spot, O)
        px, py = -uy, ux
        doors = [p for p in w.team(O) if p not in (actor, ast, handler)][:2]
        if len(doors) < 2:
            doors = [p for p in w.team(O) if p != actor][:2]
        for n, p in enumerate(doors):
            sgn = -1 if n == 0 else 1
            sc.go(p, t, (door_mid[0] + px * 3.2 * sgn, door_mid[1] + py * 3.2 * sgn), RUN)
        below = _along(spot, O, -14)
        t_set = max(sc.go(actor, t, below, RUN), max(sc.tracks[p].busy_until() for p in doors if p in sc.tracks))
        t_through = sc.go(actor, t_set + 0.3, spot, SPRINT)
        for n, p in enumerate(doors):                       # the doors close behind him
            sgn = -1 if n == 0 else 1
            sc.go(p, t_set + 0.55, (door_mid[0] + px * 0.9 * sgn, door_mid[1] + py * 0.9 * sgn), JOG)
        feeder = ast or handler
        if feeder != handler:
            self._feed(sc, t, handler, feeder, sc.at(feeder, t))
        rel = sc.pass_ball(max(t, t_through - 0.7), feeder, actor, spot, lead_run=SPRINT) + CATCH_SHOOT
        return rel

    def _turnover(self, sc, e, O, t, handler, actor, spot):
        text = (e.get("txt") or "").lower()
        stl = e.get("stl")
        if actor and actor != handler and sc.holder(t) != actor:
            t = self._feed(sc, t, handler, actor, _along(spot, O, 6))
        actor = actor or handler
        if stl:
            sc.locked.add(stl)
        if stl and "pass" in text and stl in sc.tracks:
            # Intercepted: he steps into the lane in front of the receiver.
            t_s = sc.arrive(stl, t, spot, t + 0.9)
            launch = max(t, t_s - max(0.25, dist(sc.at(actor, t), spot) / PASS_SPEED))
            sc.fly(launch, t_s, sc.at(actor, launch), spot, 0.35)
            sc.hold(t_s, stl)
            return t_s
        if stl and stl in sc.tracks:
            # Stripped off the dribble.
            t_a = sc.dribble_to(actor, t, spot, JOG)
            t_s = sc.arrive(stl, t, (spot[0] + 1.5, spot[1] + 1.0), t_a)
            sc.loose(t_s, t_s + 0.3, spot, (spot[0] + 1.5, spot[1] + 1.0))
            sc.hold(t_s + 0.3, stl)
            return t_s
        t_a = sc.dribble_to(actor, t, spot, JOG)
        sc.dead(t_a, spot)                                   # whistle: dead ball
        return t_a

    def _defend(self, sc, O, rel, e):
        """Man-to-man (rulebook 7): each defender shadows his man at key moments,
        a beat behind; tight on the ball, deny one pass away, help two away;
        close-out on the shooter; first back protects the rim in transition."""
        w = self.w
        D = other(O)
        att = w.by_pos(O)
        dfn = w.by_pos(D)
        r = rim(O)
        help_spot = court(13, 25, O)
        keys = sorted({0.0, rel * 0.35, rel * 0.7, max(0.0, rel - 0.35), rel})
        shooter = (e.get("who") or [None])[0]
        fouler = None
        if e["k"] == "foul":
            fouler = None
        for d_id, a_id in zip(dfn, att):
            if d_id not in sc.tracks or d_id in sc.locked:
                continue
            for kt in keys:
                man = sc.at(a_id, kt)
                ball = sc.ball_pos(kt)
                has = sc.holder(kt) == a_id
                if has:
                    target = toward(man, r, 3.5 / max(dist(man, r), 3.5))
                elif dist(man, ball) < 22:
                    target = toward(toward(man, r, 0.25), ball, 0.18)
                else:
                    target = toward(toward(man, r, 0.35), help_spot, 0.4)
                if a_id == shooter and kt == rel:
                    gap = 6 if e.get("m") else 3.5        # late on makes, a hand up on misses
                    target = toward(man, r, gap / max(dist(man, r), gap))
                if e.get("blk") == d_id and kt == rel:
                    target = toward(man, r, 2.0 / max(dist(man, r), 2.0))
                sc.arrive(d_id, kt, clamp(target), kt + 0.35)

    def _after(self, sc, e, O, rel, actor, spot, i, nxt):
        """What follows the play: the shot's flight and the scramble, or nothing."""
        if e["k"] != "shot":
            return 0.3
        r = rim(O)
        sdist = dist(spot or r, r)
        if actor:
            sc.jumps.append((actor, rel))
        p0 = sc.at(actor, rel) if actor else (spot or r)
        flight = 0.55 + sdist * 0.025
        if e.get("blk"):
            pop = toward(p0, (47, 25 if p0[1] < 25 else 25), 0.15)
            pop = (pop[0], min(48, max(2, pop[1] + (6 if p0[1] >= 25 else -6))))
            sc.fly(rel, rel + 0.25, p0, toward(p0, r, 0.2), 0.3)
            sc.loose(rel + 0.25, rel + 0.95, toward(p0, r, 0.2), pop)
            sc.dead(rel + 0.95, pop)
            self.w.ball = ("l", pop)
            self._scramble(sc, O, rel, pop, i, nxt, rel + 0.95)
            return 1.0
        sc.fly(rel, rel + flight, p0, r, 1.5)
        sc.hit = rel + flight
        if e.get("m"):
            under = court(2.5, 25, O)
            sc.loose(rel + flight, rel + flight + 0.5, r, under)
            sc.dead(rel + flight + 0.5, under)
            self.w.restart = ("inbound", other(O))
            self.w.poss_kind, self.w.poss_t = "made", e["t"]
            return flight + 0.6
        # A miss: the ball comes off the rim (longer shots, longer bounces).
        h = _hash01(str(e.get("id")))
        bounce = min(16.0, 6 + 0.3 * sdist) * (0.8 + 0.4 * h)
        ang = math.atan2(p0[1] - r[1], p0[0] - r[0]) + math.pi + (h - 0.5) * 1.6
        land = clamp((r[0] + math.cos(ang) * bounce, r[1] + math.sin(ang) * bounce))
        if (O == "away" and land[0] < 1) or (O == "home" and land[0] > 93):
            land = (r[0] + (4 if O == "away" else -4), land[1])
        sc.loose(rel + flight, rel + flight + 0.7, r, land)
        self.w.ball = ("l", land)
        self._scramble(sc, O, rel, land, i, nxt, rel + flight + 0.7)
        return flight + 0.75

    def _scramble(self, sc, O, rel, land, i, nxt, t_land):
        """Rebound fight (rulebook 4.2): bigs crash, defenders box out, one guard
        stays back; the player ESPN says got it heads for the ball; a teammate
        who scores on the break leaks out."""
        w = self.w
        D = other(O)
        r = rim(O)
        reb = (nxt.get("who") or [None])[0] if nxt and nxt["k"] == "reb" else None
        att = w.by_pos(O)
        for n, p in enumerate(att):
            if p == reb:
                continue
            if n == 0:
                sc.go(p, rel + 0.2, court(32, 25, O), JOG)            # floor balance
            elif _pos_of(self.players, p) in ("C", "F"):
                sc.go(p, rel + 0.15, toward(sc.at(p, rel), r, 0.5), RUN)
        for d_id, a_id in zip(w.by_pos(D), att):
            if d_id == reb or d_id not in sc.tracks:
                continue
            man = sc.at(a_id, rel + 0.4)
            sc.arrive(d_id, rel + 0.2, toward(man, r, 2.5 / max(dist(man, r), 2.5)), rel + 0.9)   # box out
        if reb and reb in sc.tracks:                         # he goes for the ball, arriving as it comes down
            sc.arrive(reb, rel + 0.2, land, t_land, SPRINT)
        # Leak-out: if the rebound is the other team's and their next play is a quick finish.
        if nxt and nxt["k"] == "reb" and nxt.get("d") == "def":
            j = i + 2
            nn = self.events[j] if j < len(self.events) else None
            if nn and nn["k"] == "shot" and nn.get("sd") == D and nn["t"] - nxt["t"] <= 6:
                runner = (nn.get("who") or [None])[0]
                if runner and runner != reb and runner in sc.tracks:
                    sc.go(runner, rel + 0.25, court(28, 25 + (8 if sc.at(runner, rel)[1] > 25 else -8), D), RUN)

    # ── rebounds ───────────────────────────────────────────────────────
    def _rebound(self, sc, i, e, nxt):
        w = self.w
        who = (e.get("who") or [None])[0]
        side = e.get("sd")
        ball = sc.ball_pos(0.0)
        if who and who in sc.tracks:
            t = sc.go(who, 0.0, ball, SPRINT)
            sc.hold(max(t, 0.25), who, False)
            sc.a = max(t, 0.25)
            dur = sc.a + 0.3
        else:                                                    # team rebound: the ball goes dead
            out = (ball[0], -1.5 if ball[1] < 25 else 51.5)
            sc.loose(0.0, 0.7, ball, out)
            sc.dead(0.7, out)
            sc.a = 0.3
            dur = 0.9
        if e.get("d") == "def" and side:
            w.offense = side
            if who:
                w.restart = ("live", side)
                w.poss_kind, w.poss_t = "live", e["t"]
            else:
                w.restart = ("sideline", side)
                w.poss_kind, w.poss_t = "dead", e["t"]
        elif side:
            w.offense = side
            w.restart = None if who else ("sideline", side)
        return dur

    # ── free throws (rulebook 8) ───────────────────────────────────────
    def _free_throw(self, sc, i, e, prev, nxt):
        w = self.w
        O = e.get("sd")
        shooter = (e.get("who") or [None])[0]
        sc.tag = "FREE THROWS"
        if O not in ("home", "away") or shooter not in sc.tracks:
            return self._still(sc, 1.5)
        D = other(O)
        first = not (prev and prev["k"] == "ft" and (prev.get("who") or [None])[0] == shooter)
        t = 0.0
        if first:
            att = [p for p in w.by_pos(O) if p != shooter][::-1]
            dfn = w.by_pos(D)[::-1]
            sc.go(shooter, 0.0, court(19, 25, O), JOG)
            for p, s in zip(att, FT_SPOTS["off"] + FT_SPOTS["out_off"]):
                sc.go(p, 0.0, court(*s, O), WALK)
            for p, s in zip(dfn, FT_SPOTS["def"] + FT_SPOTS["out_def"] + [(24, 42)]):
                sc.go(p, 0.0, court(*s, O), WALK)
            t = max(sc.tracks[p].busy_until() for p in sc.tracks)
            sc.idle.append((0.6, max(0.6, t - 0.4)))
        if sc.holder(t) != shooter:                              # the ball comes to the shooter (the referee, later)
            p0 = sc.ball_pos(t)
            sc.fly(t, t + 0.5, p0, sc.at(shooter, t + 0.5), 0.6)
            sc.hold(t + 0.5, shooter, False)
            t += 0.5
        rel = t + 1.0                                            # his routine
        sc.a = rel
        sc.jumps.append((shooter, rel))
        r = rim(O)
        sc.fly(rel, rel + 0.9, sc.at(shooter, rel), r, 1.2)
        sc.hit = rel + 0.9
        last = (e.get("ftn") or "1 of 1").split(" of ")
        is_last = last[0] == last[-1] and e.get("d") != "tech"
        if e.get("m"):
            if is_last:
                under = court(2.5, 25, O)
                sc.loose(rel + 0.9, rel + 1.4, r, under)
                sc.dead(rel + 1.4, under)
                w.restart = ("inbound", D)
                w.poss_kind, w.poss_t = "made", e["t"]
            else:
                sc.loose(rel + 0.9, rel + 1.4, r, court(3, 25, O))
                sc.dead(rel + 1.4, court(3, 25, O))
            return rel + 1.5
        if is_last:
            land = court(9, 25 + (6 if _hash01(str(e.get("id"))) > 0.5 else -6), O)
            sc.loose(rel + 0.9, rel + 1.5, r, land)
            self._scramble(sc, O, rel, land, i, nxt, rel + 1.5)
            return rel + 1.55
        sc.loose(rel + 0.9, rel + 1.4, r, court(3, 25, O))
        sc.dead(rel + 1.4, court(3, 25, O))
        return rel + 1.5

    # ── fouls, whistles, stoppages ─────────────────────────────────────
    def _foul(self, sc, i, e, nxt):
        w = self.w
        fouler = (e.get("who") or [None])[0]
        side = e.get("sd")
        if e.get("d") == "tech" or side not in ("home", "away"):
            return self._still(sc, 1.0)
        O = other(side)
        victim = sc.holder(0.0)
        if victim not in w.team(O):
            if nxt and nxt["k"] == "ft":
                victim = (nxt.get("who") or [None])[0]
        if victim not in sc.tracks:
            victim = min(w.team(O), key=lambda p: dist(sc.at(p, 0.0), (e.get("x", 47), e.get("y", 25))), default=None)
        spot = (e["x"], e["y"]) if "x" in e else (sc.at(victim, 0.0) if victim else (47.0, 25.0))
        t = 0.0
        if victim in sc.tracks:
            if sc.holder(0.0) == victim:
                t = sc.dribble_to(victim, 0.0, spot, JOG)
            else:
                t = sc.go(victim, 0.0, spot, RUN)
        if fouler in sc.tracks:
            t = max(t, sc.arrive(fouler, 0.0, (spot[0] + 1.2, spot[1] + 0.8), t))
        sc.a = t
        sc.dead(t, sc.ball_pos(t))
        if nxt and nxt["k"] == "ft":
            w.restart = ("ft", O)
        else:
            w.restart = ("sideline", O)
            w.poss_kind, w.poss_t = "dead", e["t"]
        w.offense = O
        return t + 0.8

    def _whistle(self, sc, e):
        sc.dead(0.0, sc.ball_pos(0.0))
        side = e.get("sd")
        if side in ("home", "away"):
            self.w.restart = ("sideline", other(side))
            self.w.poss_kind, self.w.poss_t = "dead", e["t"]
        return 1.0

    def _huddle(self, sc, e):
        t = 0.0
        sc.dead(0.0, sc.ball_pos(0.0))
        for side in ("away", "home"):
            cx, cy = HUDDLE[side]
            for n, pid in enumerate(self.w.team(side)):
                ang = n / 5 * 2 * math.pi
                t = max(t, sc.go(pid, 0.2, (cx + 2.6 * math.cos(ang), cy + 2.2 * math.sin(ang) + 1), WALK))
        sc.idle.append((min(t, 1.0), t))
        sc.a = 0.0
        sc.tag = {"timeout": "TIMEOUT", "qend": "END OF QUARTER", "end": "FINAL"}.get(e["k"])
        return t + 0.8 if e["k"] != "end" else 1.0

    def _sub(self, sc, e):
        """Out to the table, in from the table to where the other player was."""
        inc, out = e.get("in"), e.get("out")
        was = self.w.pos.get(out, TABLE) if out else TABLE
        if inc in sc.tracks:
            sc.tracks[inc] = Track(TABLE)
            sc.go(inc, 0.0, was, WALK)
        sc.a = 0.0
        return 1.0

    def _jump(self, sc, e):
        w = self.w
        who = (e.get("who") or [])[:2]
        gain = e.get("gain")
        t = 0.0
        for jumper in who:
            side = (self.players.get(jumper) or {}).get("sd")
            if jumper in sc.tracks and side:
                t = max(t, sc.go(jumper, 0.0, (45.8 if side == "away" else 48.2, 25.0), WALK))
        for side in ("away", "home"):
            rest = [p for p in w.team(side) if p not in who]
            for p, s in zip(rest, JUMP[side]):
                t = max(t, sc.go(p, 0.0, s, WALK))
        sc.dead(0.0, (47.0, 25.0))
        toss = t + 0.4
        sc.a = toss
        for jumper in who:
            if jumper in sc.tracks:
                sc.jumps.append((jumper, toss + 0.35))
        if gain in sc.tracks:
            gp = sc.at(gain, toss)
            sc.fly(toss, toss + 0.9, (47.0, 25.0), gp, 2.2)
            sc.hold(toss + 0.9, gain)
            side = (self.players.get(gain) or {}).get("sd")
            w.offense = side
            w.restart = ("live", side)
            w.poss_kind, w.poss_t = "live", e["t"]
        sc.tag = "TIP-OFF" if e.get("d") == "tip" else "JUMP BALL"
        return toss + 1.2

    def _still(self, sc, dur):
        sc.a = 0.0
        return dur


def plan(replay: dict) -> None:
    """Add a movement script (``mv``) to every event of a replay timeline."""
    if replay and replay.get("events"):
        Planner(replay).run()
