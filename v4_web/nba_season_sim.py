"""Playoff and title chances by simulation (NBA teams plan T2, 2026-12-04).

Each run plays the rest of the regular season with our Elo (+100 home
court), seeds both conferences with the NBA tiebreakers (as close as the
data allows, owner decision D6), plays the play-in and every best-of-seven
(2-2-1-1-1, home court to the higher seed; Finals to the better record).
Once the playoffs start, the bracket is played from the real series state.

Tiebreakers modelled
  two teams:   head-to-head, division leader, division record (same
               division), conference record, record against the
               conference's top ten, coin flip
  three+:      division leaders first, head-to-head among the tied teams,
               division record (all one division), conference record,
               record against the conference's top ten, coin flip;
               whenever a step splits the group, each part restarts
  not modelled: record against the other conference's playoff teams;
               point differential (a coin flip stands in)
"""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import numpy as np

HOME_ADV = 100.0
CACHE_FILE = Path(__file__).resolve().parent / "data" / "nba_season_sim.json"
_latest: dict | None = None
_lock = threading.Lock()
_running = False


def blend_rating(elo: float, diff_per_game: float | None, games: int) -> float:
    """Season-aware rating for the simulation: our Elo blended with this
    season's point differential (28 Elo points ~ 1 point a game). The
    season counts for more as games are played (Elo weight 20/(20+games)).
    Our Elo alone lags this season's form badly (e.g. PHI 18-5 rated below
    average on 4 Dec 2026), which would make the odds absurd."""
    if diff_per_game is None or not games:
        return float(elo)
    w = 20.0 / (20.0 + games)
    return w * float(elo) + (1 - w) * (1500.0 + 28.0 * float(diff_per_game))


def p_home(elo_home: float, elo_away: float) -> float:
    return 1.0 / (1.0 + 10 ** ((elo_away - (elo_home + HOME_ADV)) / 400.0))


# ── Series maths ──────────────────────────────────────────────────────────

HOME_PATTERN = (True, True, False, False, True, False, True)   # games at the higher seed's arena


def series_prob(p_at_home: float, p_on_road: float, wins_a: int = 0, wins_b: int = 0) -> float:
    """P(team A wins a best-of-seven) when A has home court; A wins each home
    game with ``p_at_home`` and each road game with ``p_on_road``."""
    @lru_cache(maxsize=None)
    def go(a: int, b: int) -> float:
        if a == 4:
            return 1.0
        if b == 4:
            return 0.0
        p = p_at_home if HOME_PATTERN[a + b] else p_on_road
        return p * go(a + 1, b) + (1 - p) * go(a, b + 1)
    return go(wins_a, wins_b)


def series_odds(elo: dict, high: str, low: str, wins_high: int = 0, wins_low: int = 0) -> float:
    """P(the higher seed wins the series) from Elo."""
    return series_prob(p_home(elo[high], elo[low]), 1 - p_home(elo[low], elo[high]), wins_high, wins_low)


# ── Seeding with tiebreakers ──────────────────────────────────────────────

class _Run:
    """Records of one simulated season, for the tiebreakers."""

    def __init__(self, wins, conf_w, conf_l, div_w, div_l, top_w, top_l, h2h, rng):
        self.wins, self.conf_w, self.conf_l, self.div_w, self.div_l = wins, conf_w, conf_l, div_w, div_l
        self.top_w, self.top_l, self.h2h, self.rng = top_w, top_l, h2h, rng


def _pct(w, l):
    return w / (w + l) if (w + l) else 0.5


def _order(group: list[int], run: _Run, div_of: list[str], leaders: set[int]) -> list[int]:
    """Order a group of teams tied on wins, best first."""
    if len(group) <= 1:
        return group
    two = len(group) == 2
    criteria = []
    if two:
        a, b = group
        criteria.append(lambda t: run.h2h(t, b if t == a else a))
    else:
        criteria.append(lambda t: 1 if t in leaders else 0)
        criteria.append(lambda t: sum(run.h2h(t, o) for o in group if o != t))
    if len({div_of[t] for t in group}) == 1:
        criteria.append(lambda t: _pct(run.div_w[t], run.div_l[t]))
    if two:
        criteria.insert(1, lambda t: 1 if t in leaders else 0)
    criteria.append(lambda t: _pct(run.conf_w[t], run.conf_l[t]))
    criteria.append(lambda t: _pct(run.top_w[t], run.top_l[t]))
    for crit in criteria:
        values = {t: crit(t) for t in group}
        if len(set(values.values())) > 1:
            out = []
            for v in sorted(set(values.values()), reverse=True):
                sub = [t for t in group if values[t] == v]
                out += _order(sub, run, div_of, leaders)
            return out
    shuffled = list(group)
    run.rng.shuffle(shuffled)
    return shuffled


def seed_conference(teams: list[int], run: _Run, div_of: list[str]) -> list[int]:
    """Team indices of one conference in seed order."""
    leaders = set()
    for div in {div_of[t] for t in teams}:
        members = [t for t in teams if div_of[t] == div]
        best = max(run.wins[t] for t in members)
        top = [t for t in members if run.wins[t] == best]
        leaders.add(_order(top, run, div_of, set())[0] if len(top) > 1 else top[0])
    out = []
    for w in sorted({run.wins[t] for t in teams}, reverse=True):
        out += _order([t for t in teams if run.wins[t] == w], run, div_of, leaders)
    return out


# ── The simulation ────────────────────────────────────────────────────────

def simulate(teams: dict, played: list[dict], remaining: list[dict], runs: int = 10000, seed: int | None = None,
             playoff_state: dict | None = None) -> dict:
    """teams: {code: {"conf", "div", "elo", "wins", "losses"}} (current
    records); played/remaining: regular-season games {"home", "away",
    "home_won"}. Returns per-team chances and the projected bracket."""
    rng = np.random.default_rng(seed)
    codes = sorted(teams)
    idx = {c: i for i, c in enumerate(codes)}
    T = len(codes)
    conf_of = [teams[c]["conf"] for c in codes]
    div_of = [teams[c]["div"] for c in codes]
    elo = {c: float(teams[c]["elo"]) for c in codes}
    rem = [g for g in remaining if g["home"] in idx and g["away"] in idx]
    G = len(rem)
    hi = np.array([idx[g["home"]] for g in rem], dtype=int)
    ai = np.array([idx[g["away"]] for g in rem], dtype=int)
    p = np.array([p_home(elo[g["home"]], elo[g["away"]]) for g in rem])

    # Base records from the games already played
    base_w = np.array([teams[c]["wins"] for c in codes], dtype=float)
    base = {k: np.zeros(T) for k in ("cw", "cl", "dw", "dl")}
    base_h2h = defaultdict(int)
    for g in played:
        if g["home"] not in idx or g["away"] not in idx:
            continue
        h, a = idx[g["home"]], idx[g["away"]]
        w, l = (h, a) if g["home_won"] else (a, h)
        base_h2h[(w, l)] += 1
        if conf_of[h] == conf_of[a]:
            base["cw"][w] += 1
            base["cl"][l] += 1
        if div_of[h] == div_of[a]:
            base["dw"][w] += 1
            base["dl"][l] += 1

    # Top-ten teams of each conference today (for the "good teams" tiebreaker)
    top_now = set()
    for conf in ("East", "West"):
        ranked = sorted((c for c in codes if teams[c]["conf"] == conf),
                        key=lambda c: -(teams[c]["wins"] - teams[c]["losses"]))
        top_now |= {idx[c] for c in ranked[:10]}
    base_tw, base_tl = np.zeros(T), np.zeros(T)
    for g in played:
        if g["home"] not in idx or g["away"] not in idx:
            continue
        h, a = idx[g["home"]], idx[g["away"]]
        w, l = (h, a) if g["home_won"] else (a, h)
        if conf_of[h] == conf_of[a]:
            if l in top_now:
                base_tw[w] += 1
            if w in top_now:
                base_tl[l] += 1

    out_home = rng.random((runs, G)) < p if G else np.zeros((runs, 0), dtype=bool)

    def tally(mask):
        """(wins, losses) per team and run, over the remaining games in mask."""
        Hm = np.zeros((G, T), dtype=np.float32)
        Am = np.zeros((G, T), dtype=np.float32)
        Hm[np.arange(G)[mask], hi[mask]] = 1
        Am[np.arange(G)[mask], ai[mask]] = 1
        o = out_home.astype(np.float32)
        wins = o @ Hm + (1 - o) @ Am
        losses = (1 - o) @ Hm + o @ Am
        return wins, losses

    every = np.ones(G, dtype=bool)
    same_conf = np.array([conf_of[h] == conf_of[a] for h, a in zip(hi, ai)], dtype=bool)
    same_div = np.array([div_of[h] == div_of[a] for h, a in zip(hi, ai)], dtype=bool)
    W, _ = tally(every)
    CW, CL = tally(same_conf)
    DW, DL = tally(same_div)
    top_mask_h = np.array([a in top_now for a in ai], dtype=bool) & same_conf   # home team beat a top team
    top_mask_a = np.array([h in top_now for h in hi], dtype=bool) & same_conf
    o = out_home.astype(np.float32)
    TW = np.zeros((runs, T), dtype=np.float32)
    TL = np.zeros((runs, T), dtype=np.float32)
    for g in range(G):
        if top_mask_h[g]:
            TW[:, hi[g]] += o[:, g]
            TL[:, hi[g]] += 1 - o[:, g]
        if top_mask_a[g]:
            TW[:, ai[g]] += 1 - o[:, g]
            TL[:, ai[g]] += o[:, g]
    pair_games = defaultdict(list)
    for g in range(G):
        pair_games[(min(hi[g], ai[g]), max(hi[g], ai[g]))].append(g)

    seed_counts = np.zeros((T, 16))
    stage = {k: np.zeros(T) for k in ("playoffs", "top6", "playin", "semis", "conf_finals", "finals", "title")}
    win_sum = np.zeros(T)
    py_rng = np.random.default_rng(None if seed is None else seed + 1)
    conf_teams = {conf: [i for i in range(T) if conf_of[i] == conf] for conf in ("East", "West")}
    series_cache: dict = {}

    def series(high, low, wins_total):
        key = (high, low)
        if key not in series_cache:
            series_cache[key] = series_odds(elo, codes[high], codes[low])
        return py_rng.random() < series_cache[key]

    def game(home, away):
        return py_rng.random() < p_home(elo[codes[home]], elo[codes[away]])

    for r in range(runs):
        wins = base_w + W[r]
        row = out_home[r]

        def h2h(t, o, row=row):
            a, b = min(t, o), max(t, o)
            won = base_h2h.get((t, o), 0)
            for g in pair_games.get((a, b), ()):
                if (hi[g] == t and row[g]) or (ai[g] == t and not row[g]):
                    won += 1
            return won
        run = _Run(wins, base["cw"] + CW[r], base["cl"] + CL[r], base["dw"] + DW[r], base["dl"] + DL[r],
                   base_tw + TW[r], base_tl + TL[r], h2h, py_rng)
        win_sum += wins
        champs = {}
        for conf, members in conf_teams.items():
            order = seed_conference(members, run, div_of)
            for s, t in enumerate(order, start=1):
                seed_counts[t, s] += 1
            for t in order[:6]:
                stage["top6"][t] += 1
            for t in order[6:10]:
                stage["playin"][t] += 1
            s7, s8, s9, s10 = order[6:10]
            w78 = s7 if game(s7, s8) else s8
            l78 = s8 if w78 == s7 else s7
            w910 = s9 if game(s9, s10) else s10
            last = l78 if game(l78, w910) else w910
            seeds = order[:6] + [w78, last]
            for t in seeds:
                stage["playoffs"][t] += 1
            # First round: 1v8, 4v5, 3v6, 2v7; then the halves meet
            def play(a, b):
                hi_seed, lo_seed = (a, b) if seeds.index(a) < seeds.index(b) else (b, a)
                return hi_seed if series(hi_seed, lo_seed, wins) else lo_seed
            r1 = [play(seeds[0], seeds[7]), play(seeds[3], seeds[4]), play(seeds[2], seeds[5]), play(seeds[1], seeds[6])]
            for t in r1:
                stage["semis"][t] += 1
            r2 = [play(r1[0], r1[1]), play(r1[2], r1[3])]
            for t in r2:
                stage["conf_finals"][t] += 1
            champ = play(r2[0], r2[1])
            stage["finals"][champ] += 1
            champs[conf] = champ
        e, w = champs["East"], champs["West"]
        high, low = (e, w) if wins[e] >= wins[w] else (w, e)
        stage["title"][high if series(high, low, wins) else low] += 1

    per_team = {}
    for c in codes:
        i = idx[c]
        per_team[c] = {k: round(float(100 * v[i] / runs), 1) for k, v in stage.items()}
        per_team[c]["miss"] = round(100 - per_team[c]["top6"] - per_team[c]["playin"], 1)
        per_team[c]["avg_wins"] = round(float(win_sum[i] / runs), 1)
        per_team[c]["avg_seed"] = round(float(sum(s * seed_counts[i, s] for s in range(1, 16)) / runs), 1)
    return {"teams": per_team, "runs": runs, "remaining_games": G,
            "generated": datetime.now(timezone.utc).isoformat(timespec="seconds")}


# ── The projected bracket ("if the season ended today") ──────────────────

def projected_bracket(table: dict, elo: dict) -> dict:
    """Seeds as ESPN ranks them today, with our odds for every pairing."""
    out = {}
    for conf, rows in table.items():
        seeds = [r["code"] for r in rows]
        if len(seeds) < 10:
            continue
        s7, s8, s9, s10 = seeds[6:10]
        playin = {"7v8": {"high": s7, "low": s8, "p_high": round(100 * p_home(elo[s7], elo[s8]))},
                  "9v10": {"high": s9, "low": s10, "p_high": round(100 * p_home(elo[s9], elo[s10]))}}
        pairs = [(1, 8), (4, 5), (3, 6), (2, 7)]
        first = [{"high": seeds[a - 1], "low": seeds[b - 1], "seed_high": a, "seed_low": b,
                  "p_high": round(100 * series_odds(elo, seeds[a - 1], seeds[b - 1])),
                  "low_from_playin": b >= 7} for a, b in pairs]
        out[conf] = {"seeds": seeds, "playin": playin, "first_round": first}
    return out


# ── Background refresh and cache ──────────────────────────────────────────

def latest() -> dict | None:
    global _latest
    if _latest is None and CACHE_FILE.exists():
        try:
            _latest = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _latest = None
    return _latest


def store(result: dict) -> None:
    global _latest
    with _lock:
        _latest = result
        try:
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            CACHE_FILE.write_text(json.dumps(result), encoding="utf-8")
        except OSError:
            pass


def refresh_async(build_inputs, max_age: float = 3600) -> None:
    """Rerun the simulation in a background thread when the stored result
    is older than ``max_age`` seconds. ``build_inputs()`` returns
    (teams, played, remaining) or None."""
    global _running
    current = latest()
    if current:
        try:
            age = time.time() - datetime.fromisoformat(current["generated"]).timestamp()
        except (KeyError, ValueError):
            age = max_age + 1
        if age < max_age:
            return
    with _lock:
        if _running:
            return
        _running = True

    def work():
        global _running
        try:
            inputs = build_inputs()
            if inputs:
                store(simulate(*inputs))
        except Exception as exc:   # never take the page down
            print(f"[nba sim] failed: {exc!r}")
        finally:
            _running = False
    threading.Thread(target=work, name="nba-season-sim", daemon=True).start()
