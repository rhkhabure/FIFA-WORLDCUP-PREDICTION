"""Lineup-adjusted forecast v2: data-driven absences (key-player plan K3).

Approved by the owner on 2026-12-03 after the K2 backtest
(docs/reports/K2_BACKTEST.md). Replaces the hand-written KEY_PLAYERS table.

For each club, from its last 20 archived league matches (espn_summary_archive)
before kickoff:
  * regular starter: started at least 6 of the last 10;
  * attacking share: goals + 0.7 x assists + 0.08 x shots, as a share of the
    team's total over the 20 matches;
  * usual role: goalkeeper, defender or other, from the starting position.

Absences are regulars missing from the confirmed XI. Expected goals change by
  lam' = lam x exp(b_att x home missing share + b_keeper x away keeper missing
                   + b_def x away share of regular defenders missing)
and the same for the away side; the coefficients come from
v4_web/football/lineup_v2.json, written by scripts/k2_backtest.py --write-model.
A club with fewer than 5 archived matches gets no adjustment (recorded as
"short_history"), never a guess.

The backtest imports the same helpers, so what was evaluated is what runs.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

WEB = Path(__file__).resolve().parent
MODEL_PATH = WEB / "football" / "lineup_v2.json"
MODEL_VERSION = "lineup-adjusted-v2"

HISTORY = 20          # team matches used for player shares
REGULAR_WINDOW = 10   # a regular started >= REGULAR_MIN of the last 10
REGULAR_MIN = 6
MIN_PRIOR = 5         # matches a club needs before it is adjusted
DEFENDER_ROLES = ("CD", "LB", "RB", "LWB", "RWB", "SW", "D")


# ── Shared with scripts/k2_backtest.py ─────────────────────────────────────

def role(position: str | None) -> str:
    if not position or position == "SUB":
        return "SUB"
    if position.startswith("G"):
        return "G"
    if position.startswith(DEFENDER_ROLES):
        return "D"
    return "O"


def involvement(stats: dict) -> float:
    return (stats.get("G") or 0) + 0.7 * (stats.get("A") or 0) + 0.08 * (stats.get("SHOT") or 0)


def side_record(players: list[dict]) -> dict:
    out = {}
    for p in players:
        if not p.get("id"):
            continue
        stats = p.get("stats") or {}
        out[p["id"]] = {"name": p.get("name"), "starter": p["starter"], "role": role(p.get("position")),
                        "played": bool(p["starter"] or p.get("subbed_in")), "inv": involvement(stats)}
    return out


class TeamHistory:
    def __init__(self):
        self.games = deque(maxlen=HISTORY)  # (goals for, goals against, {player_id: info})

    def strength(self, league_avg: float, shrink: float) -> tuple[float, float]:
        n = len(self.games)
        gf = sum(g[0] for g in self.games)
        ga = sum(g[1] for g in self.games)
        attack = (gf + shrink * league_avg) / (n + shrink) / league_avg
        defence = (ga + shrink * league_avg) / (n + shrink) / league_avg
        return attack, defence

    def players(self) -> dict:
        """Per player: starts in the last REGULAR_WINDOW, involvement share
        over HISTORY, usual starting role, name."""
        recent = list(self.games)[-REGULAR_WINDOW:]
        starts = Counter(pid for g in recent for pid, info in g[2].items() if info["starter"])
        inv, roles, names, played_recently = Counter(), defaultdict(Counter), {}, set()
        for g in self.games:
            for pid, info in g[2].items():
                inv[pid] += info["inv"]
                names[pid] = info["name"]
                if info["starter"]:
                    roles[pid][info["role"]] += 1
        for g in recent:
            played_recently.update(pid for pid, info in g[2].items() if info["played"])
        total = sum(inv.values()) or 1.0
        return {pid: {"name": names[pid], "starts": starts[pid], "share": inv[pid] / total,
                      "role": roles[pid].most_common(1)[0][0] if roles[pid] else "O",
                      "recent": pid in played_recently}
                for pid in names}


def absences(history: TeamHistory, starters: set[str], starter_names: list[str] | None = None) -> dict:
    """Missing regulars. ``starters`` are ESPN athlete ids; when none of them
    is known (a lineup from another provider), ``starter_names`` are matched
    accent-safely instead."""
    players = history.players()
    regulars = {pid: info for pid, info in players.items() if info["starts"] >= REGULAR_MIN}
    by_id = bool(starters) and any(pid in starters for pid in players)
    if by_id or not starter_names:
        missing = {pid: info for pid, info in regulars.items() if pid not in starters}
    else:
        missing = {pid: info for pid, info in regulars.items() if not _named(info["name"], starter_names)}
    defenders = [pid for pid, info in regulars.items() if info["role"] == "D"]
    return {
        "attack": min(1.0, sum(info["share"] for info in missing.values())),
        "keeper": float(any(info["role"] == "G" for info in missing.values())),
        "defence": (sum(1 for pid in defenders if pid in missing) / len(defenders)) if defenders else 0.0,
        "missing": [info["name"] for info in missing.values()],
        "squad": [info["name"] for info in players.values() if info["recent"]],
        "regulars": len(regulars),
    }


def adjust(lam: float, mu: float, home: dict, away: dict, coef) -> tuple[float, float]:
    """Expected goals after absences; ``coef`` = (attack, keeper, defence)."""
    b_att, b_keeper, b_def = coef
    lam = lam * math.exp(b_att * home["attack"] + b_keeper * away["keeper"] + b_def * away["defence"])
    mu = mu * math.exp(b_att * away["attack"] + b_keeper * home["keeper"] + b_def * home["defence"])
    return min(max(lam, 0.05), 12.0), min(max(mu, 0.05), 12.0)


def _named(name: str, names: list[str]) -> bool:
    from espn_players import name_key

    wanted = name_key(name)
    keys = [name_key(n) for n in names if n]
    if not wanted:
        return False
    if wanted in keys:
        return True
    surname = wanted.split()[-1]
    return sum(1 for k in keys if k and k.split()[-1] == surname) == 1


# ── Runtime ────────────────────────────────────────────────────────────────

_model_cache: dict = {}


def load_model(path: Path = MODEL_PATH) -> dict:
    """The fitted coefficients. Raises when the file is missing, so a lineup
    adjustment is never logged under v2 without them."""
    mtime = path.stat().st_mtime
    if _model_cache.get("mtime") != mtime:
        _model_cache.update(mtime=mtime, model=json.loads(path.read_text(encoding="utf-8")))
    return _model_cache["model"]


def team_history(slug: str, team_id: str, before_iso: str, root: Path | None = None) -> TeamHistory:
    import espn_summary_archive as archive

    history = TeamHistory()
    for event_id in archive.team_events(slug, team_id, before_iso, root)[-HISTORY:]:
        data = archive.load(slug, event_id, root)
        if not data:
            continue
        side = "home" if str(data["teams"]["home"]["id"]) == str(team_id) else "away"
        other = "away" if side == "home" else "home"
        players = (data.get("rosters") or {}).get(side, {}).get("players") or []
        if len(players) < 11:
            continue
        try:
            gf, ga = int(float(data["teams"][side]["score"])), int(float(data["teams"][other]["score"]))
        except (KeyError, TypeError, ValueError):
            continue
        history.games.append((gf, ga, side_record(players)))
    return history


def _side(team_name: str, team_id: str | None, league: str, slug: str, before_iso: str,
          xi_ids: list[str] | None, xi_names: list[str], refresh: bool, fetch, root) -> dict:
    import espn_players
    import espn_summary_archive as archive

    out = {"team_id": team_id, "status": "ok", "history_matches": 0,
           "attack": 0.0, "keeper": 0.0, "defence": 0.0, "missing": [], "regulars": 0}
    if not team_id:
        team = espn_players.find_team(team_name, league, fetch, block=refresh)
        team_id = team["id"] if team else None
        out["team_id"] = team_id
    if not team_id:
        out["status"] = "team_not_found"
        return out
    if refresh:
        try:
            out["archived_now"] = archive.refresh_team(slug, team_id, fetch, root)
        except Exception as exc:
            print(f"[lineup v2] archive refresh failed for {team_name}: {exc!r}")
    history = team_history(slug, team_id, before_iso, root)
    out["history_matches"] = len(history.games)
    if len(history.games) < MIN_PRIOR:
        out["status"] = "short_history"
        return out
    found = absences(history, set(xi_ids or []), xi_names)
    out.update({k: found[k] for k in ("attack", "keeper", "defence", "missing", "regulars")})
    return out


def compute_lineup_adjusted_odds_v2(home_name, away_name, home_lineup, away_lineup, base_lam, base_mu,
                                    league: str, rho: float = 0.0, home_ids=None, away_ids=None,
                                    home_team_id=None, away_team_id=None, kickoff_utc: str | None = None,
                                    refresh: bool = True, fetch=None, root: Path | None = None,
                                    model: dict | None = None):
    """Returns (probs, adj_lam, adj_mu, details). ``refresh=False`` (page
    renders) reads the archive only and never fetches summaries."""
    from espn_lineups import ESPN_SLUGS
    from lineup_adjustment import compute_lineup_adjusted_odds

    model = model or load_model()
    coef = (model["coef"]["attack"], model["coef"]["keeper"], model["coef"]["defence"])
    before = kickoff_utc or datetime.now(timezone.utc).isoformat()
    before = before.replace("+00:00", "Z")
    slug = ESPN_SLUGS.get(league)
    if slug:
        home = _side(home_name, home_team_id, league, slug, before, home_ids, home_lineup, refresh, fetch, root)
        away = _side(away_name, away_team_id, league, slug, before, away_ids, away_lineup, refresh, fetch, root)
    else:
        home = away = {"status": "league_not_covered", "attack": 0.0, "keeper": 0.0, "defence": 0.0,
                       "missing": [], "history_matches": 0, "regulars": 0, "team_id": None}
    lam, mu = adjust(float(base_lam), float(base_mu), home, away, coef)
    probs, adj_lam, adj_mu = compute_lineup_adjusted_odds("__none__", "__none__", [], [], lam, mu, rho=rho)
    return probs, adj_lam, adj_mu, {"home": home, "away": away, "coef": list(coef)}
