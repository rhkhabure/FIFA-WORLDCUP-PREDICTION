"""Check the "All ten" movement scripts against the rulebook's hard rules
(docs/REPLAY_PLAYER_LOGIC.md section 1 and 11).

Run from v4_web:  python scripts/check_replay_motion.py [espn_event_id ...]
Also used by tests/test_nba_replay_motion.py on the saved games.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB.parent))
sys.path.insert(0, str(WEB))

TICK = 0.05
SPEED_LIMIT = 28.0          # ft/s: a sprint plus a little


def seg(s):
    out = [s[0] * TICK, s[1] * TICK, s[2] / 2, s[3] / 2, s[4] / 2, s[5] / 2, s[6] * TICK]
    if len(s) > 7:
        out.append(s[7] * TICK)
    return out


def pos(segs, t, start=None):
    from nba_replay_motion import profile
    p = start
    for s in segs:
        if s[0] > t:
            break
        p = profile(s, t)
    return p


def ball_at(mv, t, tracks):
    cur = None
    for kf in mv["b"]:
        if kf[1] * TICK <= t + 1e-9:
            cur = kf
    if cur is None:
        return None, None
    if cur[0] == "h":
        return pos(tracks.get(cur[3], []), t), cur[3]
    if cur[0] == "d":
        return (cur[3] / 2, cur[4] / 2), None
    t0, t1 = cur[1] * TICK, cur[2] * TICK
    f = 1.0 if t1 <= t0 else min(1.0, max(0.0, (t - t0) / (t1 - t0)))
    return (cur[3] / 2 + (cur[5] - cur[3]) / 2 * f, cur[4] / 2 + (cur[6] - cur[4]) / 2 * f), None


def check(replay: dict) -> dict:
    events = replay["events"]
    report = {"events": len(events), "too_fast": [], "jumps": [], "ball_gaps": [], "bad_catch": [],
              "bad_throw": [], "off_spot": [], "holder_off_court": [], "max_speed": 0.0}
    prev_end = {}
    on = {}
    for i, e in enumerate(events):
        mv = e.get("mv")
        if not mv:
            continue
        if e.get("on"):
            on = set(e["on"]["away"]) | set(e["on"]["home"])
        dur = mv["d"] * TICK
        tracks = {pid: [seg(s) for s in segs] for pid, segs in mv["p"].items()}
        # speeds
        for pid, segs in tracks.items():
            for s in segs:
                T = s[1] - s[0]
                if T <= 0.02:
                    continue
                d = math.hypot(s[4] - s[2], s[5] - s[3])
                vmax = d / max(T - min(s[6], T / 2), 1e-6)
                report["max_speed"] = max(report["max_speed"], vmax)
                if vmax > SPEED_LIMIT and d > 1:
                    report["too_fast"].append((i, pid, round(vmax, 1), e["txt"][:40]))
        # continuity with the previous play
        for pid, segs in tracks.items():
            if pid in prev_end and segs:
                start = pos(segs, 0.0, None)
                if start is None:
                    start = (segs[0][2], segs[0][3])
                if math.hypot(start[0] - prev_end[pid][0], start[1] - prev_end[pid][1]) > 1.0 and e["k"] != "sub":
                    report["jumps"].append((i, pid, e["txt"][:40]))
        # ball: contiguous, holders on court, throws from the holder, catches by the receiver
        b = mv["b"]
        for a, c in zip(b, b[1:]):
            if abs(a[2] - c[1]) > 1:
                report["ball_gaps"].append((i, e["txt"][:40]))
        for n, kf in enumerate(b):
            if kf[0] == "h" and kf[3] not in on:
                report["holder_off_court"].append((i, kf[3], e["txt"][:40]))
            if kf[0] == "f":
                t0, t1 = kf[1] * TICK, kf[2] * TICK
                prior = b[n - 1] if n else None
                if prior and prior[0] == "h":
                    hp = pos(tracks.get(prior[3], []), t0)
                    if hp and math.hypot(hp[0] - kf[3] / 2, hp[1] - kf[4] / 2) > 2.0:
                        report["bad_throw"].append((i, e["txt"][:40]))
                nxt = b[n + 1] if n + 1 < len(b) else None
                if nxt and nxt[0] == "h":
                    rp = pos(tracks.get(nxt[3], []), t1)
                    if rp and math.hypot(rp[0] - kf[5] / 2, rp[1] - kf[6] / 2) > 2.0:
                        report["bad_catch"].append((i, e["txt"][:40], round(math.hypot(rp[0] - kf[5] / 2, rp[1] - kf[6] / 2), 1)))
        # shooter on ESPN's spot at the release
        if e["k"] == "shot" and "x" in e and e.get("who"):
            p = pos(tracks.get(e["who"][0], []), mv["a"] * TICK)
            if p and math.hypot(p[0] - e["x"], p[1] - e["y"]) > 1.5:
                report["off_spot"].append((i, e["txt"][:40], round(math.hypot(p[0] - e["x"], p[1] - e["y"]), 1)))
        prev_end = {pid: pos(segs, dur) or (segs[0][2], segs[0][3]) for pid, segs in tracks.items() if segs}
        for pid in tracks:
            if pid not in prev_end:
                pass
    return report


def summary(report: dict) -> str:
    keys = ("too_fast", "jumps", "ball_gaps", "bad_catch", "bad_throw", "off_spot", "holder_off_court")
    return f"{report['events']} plays, max speed {report['max_speed']:.1f} ft/s | " + \
        ", ".join(f"{k}: {len(report[k])}" for k in keys)


def main(ids):
    import espn_nba
    import nba_replay
    import nba_replay_motion
    for gid in ids or ["401909450", "401909451"]:
        sm = espn_nba.summary(gid)
        r = nba_replay.build(sm["plays"], sm["teams"], sm["box"])
        nba_replay_motion.plan(r)
        rep = check(r)
        print(gid, summary(rep))
        for k in ("too_fast", "jumps", "bad_catch", "bad_throw", "off_spot", "holder_off_court", "ball_gaps"):
            for row in rep[k][:4]:
                print("   ", k, row)


if __name__ == "__main__":
    main(sys.argv[1:])
