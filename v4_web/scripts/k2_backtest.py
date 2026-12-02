"""Key-player plan K2b: does adjusting for absent players improve forecasts?

Reads the trimmed ESPN summaries (scripts/collect_espn_summaries.py) and, for
every league match, builds everything from earlier matches only:

  Base       a rolling, shrunk attack/defence model per team (last 20 league
             matches), giving pre-match expected goals. It stands in for the
             production Dixon-Coles prior, which was fitted on these seasons
             and would leak.
  A          the base forecast, no lineup adjustment.
  B          the hand-written KEY_PLAYERS table with the K1 rules (Premier
             League only; "current squad" = played for the club in its last
             10 matches).
  C          data-driven: each regular starter's share of the team's goals,
             assists and shots over its last 20 matches; the regular
             goalkeeper; regular defenders. Absences of regular starters
             scale expected goals with coefficients fitted by Poisson maximum
             likelihood on the training seasons.

Probabilities use the production scoring (lineup_adjustment's Poisson with
the 0.10 draw propensity) so the versions differ only in expected goals.

Train: seasons before --test-season. Test: --test-season (default 2025, i.e.
2025/26). The current season is reported separately. Writes a markdown
report (default docs/reports/K2_BACKTEST.md).

Run from v4_web:  python scripts/k2_backtest.py
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import sys
from collections import Counter, defaultdict, deque
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.optimize import minimize

WEB = Path(__file__).resolve().parents[1]
REPO = WEB.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(WEB))

from lineup_adjustment import KEY_PLAYERS, _key_table_for, _name_in, compute_lineup_adjusted_odds  # noqa: E402

DATA = REPO / "data" / "espn_summaries"
LEAGUES = {"eng.1": "pl", "esp.1": "laliga", "ger.1": "bundesliga", "ita.1": "seriea", "fra.1": "ligue1"}
HISTORY = 20          # team matches used for strength and player shares
REGULAR_WINDOW = 10   # a regular started >= REGULAR_MIN of the last 10
REGULAR_MIN = 6
MIN_PRIOR = 5         # matches a team needs before it is forecast
SHRINK = 6.0          # pseudo-matches of league average in team strength
NOTABLE = 0.25        # combined missing attacking share for the "notable absences" line
DEFENDER_ROLES = ("CD", "LB", "RB", "LWB", "RWB", "SW", "D")


def season_of(date_iso: str) -> int:
    when = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
    return when.year if when.month >= 7 else when.year - 1


def role(position: str | None) -> str:
    if not position or position == "SUB":
        return "SUB"
    if position.startswith("G"):
        return "G"
    if position.startswith(DEFENDER_ROLES):
        return "D"
    return "O"


def load_matches() -> list[dict]:
    matches = []
    for slug, league in LEAGUES.items():
        for path in (DATA / slug).glob("*.json.gz"):
            try:
                data = json.load(gzip.open(path, "rt", encoding="utf-8"))
                home, away = data["teams"]["home"], data["teams"]["away"]
                rosters = data["rosters"]
                hg, ag = int(float(home["score"])), int(float(away["score"]))
            except (KeyError, TypeError, ValueError, OSError):
                continue
            if len(rosters.get("home", {}).get("players", [])) < 11 or len(rosters.get("away", {}).get("players", [])) < 11:
                continue
            matches.append({"league": league, "date": data["date"], "season": season_of(data["date"]),
                            "home": home, "away": away, "hg": hg, "ag": ag, "rosters": rosters})
    matches.sort(key=lambda m: m["date"])
    return matches


class TeamHistory:
    def __init__(self):
        self.games = deque(maxlen=HISTORY)  # (gf, ga, {player_id: info})

    def strength(self, league_avg: float) -> tuple[float, float]:
        n = len(self.games)
        gf = sum(g[0] for g in self.games)
        ga = sum(g[1] for g in self.games)
        attack = (gf + SHRINK * league_avg) / (n + SHRINK) / league_avg
        defence = (ga + SHRINK * league_avg) / (n + SHRINK) / league_avg
        return attack, defence

    def players(self) -> dict:
        """Per player: starts in the last REGULAR_WINDOW, involvement share
        over HISTORY, usual starting role, name."""
        recent = list(self.games)[-REGULAR_WINDOW:]
        starts = Counter(pid for g in recent for pid, info in g[2].items() if info["starter"])
        involvement, roles, names, played_recently = Counter(), defaultdict(Counter), {}, set()
        for g in self.games:
            for pid, info in g[2].items():
                involvement[pid] += info["inv"]
                names[pid] = info["name"]
                if info["starter"]:
                    roles[pid][info["role"]] += 1
        for g in recent:
            played_recently.update(pid for pid, info in g[2].items() if info["played"])
        total = sum(involvement.values()) or 1.0
        return {pid: {"name": names[pid], "starts": starts[pid], "share": involvement[pid] / total,
                      "role": roles[pid].most_common(1)[0][0] if roles[pid] else "O",
                      "recent": pid in played_recently}
                for pid in names}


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


def absences(history: TeamHistory, starters: set[str]) -> dict:
    players = history.players()
    regulars = {pid: info for pid, info in players.items() if info["starts"] >= REGULAR_MIN}
    missing = {pid: info for pid, info in regulars.items() if pid not in starters}
    defenders = [pid for pid, info in regulars.items() if info["role"] == "D"]
    return {
        "attack": min(1.0, sum(info["share"] for info in missing.values())),
        "keeper": float(any(info["role"] == "G" for info in missing.values())),
        "defence": (sum(1 for pid in defenders if pid in missing) / len(defenders)) if defenders else 0.0,
        "missing": [info["name"] for info in missing.values()],
        "squad": [info["name"] for info in players.values() if info["recent"]],
    }


def table_adjustment(team: str, league: str, xi_names: list[str], squad: list[str]) -> tuple[float, float]:
    """K1 rules on the hand-written table (Premier League only)."""
    _, keys = _key_table_for(team, league)
    attack = defence = 0.0
    for player, (atk, dfc) in keys.items():
        if not _name_in(player, xi_names) and _name_in(player, squad):
            attack += atk
            defence += dfc
    return min(attack, 0.45), min(defence, 0.30)


def build_rows(matches: list[dict]) -> list[dict]:
    teams: dict[tuple, TeamHistory] = defaultdict(TeamHistory)
    league_goals: dict[str, deque] = defaultdict(lambda: deque(maxlen=600))
    rows = []
    for m in matches:
        lg = m["league"]
        hkey, akey = (lg, m["home"]["id"]), (lg, m["away"]["id"])
        h_hist, a_hist = teams[hkey], teams[akey]
        home_players = m["rosters"]["home"]["players"]
        away_players = m["rosters"]["away"]["players"]
        goals = league_goals[lg]
        if len(h_hist.games) >= MIN_PRIOR and len(a_hist.games) >= MIN_PRIOR and len(goals) >= 100:
            home_avg = sum(g[0] for g in goals) / len(goals)
            away_avg = sum(g[1] for g in goals) / len(goals)
            avg = (home_avg + away_avg) / 2
            h_att, h_def = h_hist.strength(avg)
            a_att, a_def = a_hist.strength(avg)
            h_xi = {p["id"] for p in home_players if p["starter"]}
            a_xi = {p["id"] for p in away_players if p["starter"]}
            h_abs, a_abs = absences(h_hist, h_xi), absences(a_hist, a_xi)
            h_names = [p["name"] for p in home_players if p["starter"]]
            a_names = [p["name"] for p in away_players if p["starter"]]
            rows.append({
                "league": lg, "season": m["season"], "date": m["date"],
                "home": m["home"]["name"], "away": m["away"]["name"], "hg": m["hg"], "ag": m["ag"],
                "lam": home_avg * h_att * a_def, "mu": away_avg * a_att * h_def,
                "h_abs": h_abs, "a_abs": a_abs,
                "h_table": table_adjustment(m["home"]["name"], lg, h_names, h_abs["squad"]),
                "a_table": table_adjustment(m["away"]["name"], lg, a_names, a_abs["squad"]),
            })
        h_hist.games.append((m["hg"], m["ag"], side_record(home_players)))
        a_hist.games.append((m["ag"], m["hg"], side_record(away_players)))
        goals.append((m["hg"], m["ag"]))
    return rows


# ── Adjusted expected goals ────────────────────────────────────────────────

def adjusted_c(row: dict, coef: np.ndarray) -> tuple[float, float]:
    b_att, b_keeper, b_def = coef
    h, a = row["h_abs"], row["a_abs"]
    lam = row["lam"] * math.exp(b_att * h["attack"] + b_keeper * a["keeper"] + b_def * a["defence"])
    mu = row["mu"] * math.exp(b_att * a["attack"] + b_keeper * h["keeper"] + b_def * h["defence"])
    return float(np.clip(lam, 0.05, 12)), float(np.clip(mu, 0.05, 12))


def adjusted_b(row: dict) -> tuple[float, float]:
    (h_atk, h_dfc), (a_atk, a_dfc) = row["h_table"], row["a_table"]
    return (float(np.clip(row["lam"] * (1 - h_atk) * (1 + a_dfc), 0.05, 12)),
            float(np.clip(row["mu"] * (1 - a_atk) * (1 + h_dfc), 0.05, 12)))


def fit(rows: list[dict]) -> np.ndarray:
    """Poisson MLE for the three absence coefficients on team goals."""
    def nll(coef):
        total = 0.0
        for r in rows:
            lam, mu = adjusted_c(r, coef)
            total += lam - r["hg"] * math.log(lam) + mu - r["ag"] * math.log(mu)
        return total
    result = minimize(nll, x0=np.zeros(3), method="L-BFGS-B", bounds=[(-2, 0.5), (-0.5, 1.5), (-0.5, 1.5)])
    return result.x


# ── Scoring ────────────────────────────────────────────────────────────────

def probs(lam: float, mu: float) -> list[float]:
    p, _, _ = compute_lineup_adjusted_odds("__none__", "__none__", [], [], lam, mu)
    return [x / 100 for x in p]


def outcome(row) -> int:
    return 0 if row["hg"] > row["ag"] else 1 if row["hg"] == row["ag"] else 2


def metrics(pred: list[list[float]], rows: list[dict]) -> np.ndarray:
    out = []
    for p, r in zip(pred, rows):
        y = outcome(r)
        out.append((-math.log(max(p[y], 1e-6)), sum((p[i] - (i == y)) ** 2 for i in range(3)),
                    float(max(range(3), key=lambda i: p[i]) == y)))
    return np.array(out)


def bootstrap_diff(a: np.ndarray, b: np.ndarray, n: int = 2000, seed: int = 7) -> tuple[float, float, float]:
    """Mean and 95% interval of (b - a) log loss per match."""
    rng = np.random.default_rng(seed)
    diff = b - a
    samples = [diff[rng.integers(0, len(diff), len(diff))].mean() for _ in range(n)]
    return float(diff.mean()), float(np.percentile(samples, 2.5)), float(np.percentile(samples, 97.5))


def calibration(pred: list[list[float]], rows: list[dict], bins: int = 5) -> list[tuple]:
    pairs = [(p[k], float(outcome(r) == k)) for p, r in zip(pred, rows) for k in range(3)]
    pairs.sort()
    out = []
    for chunk in np.array_split(np.array(pairs), bins):
        out.append((float(chunk[:, 0].mean()), float(chunk[:, 1].mean()), len(chunk)))
    return out


def evaluate(rows: list[dict], coef: np.ndarray) -> dict:
    preds = {"A": [probs(r["lam"], r["mu"]) for r in rows],
             "B": [probs(*adjusted_b(r)) for r in rows],
             "C": [probs(*adjusted_c(r, coef)) for r in rows]}
    scores = {k: metrics(v, rows) for k, v in preds.items()}
    return {"n": len(rows), "preds": preds, "scores": scores,
            "C_minus_A": bootstrap_diff(scores["A"][:, 0], scores["C"][:, 0]),
            "C_minus_B": bootstrap_diff(scores["B"][:, 0], scores["C"][:, 0]),
            "B_minus_A": bootstrap_diff(scores["A"][:, 0], scores["B"][:, 0])}


def report(rows, coef, test_season, out_path):
    train = [r for r in rows if r["season"] < test_season]
    test = [r for r in rows if r["season"] == test_season]
    current = [r for r in rows if r["season"] > test_season]
    lines = ["# K2 backtest: lineup absences and forecast quality", "",
             f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}. Matches with enough history: "
             f"{len(rows)} (train {len(train)}, test {len(test)} = {test_season}/{(test_season + 1) % 100:02d}, "
             f"current season {len(current)}).", "",
             "Caveat on B: the hand-written table was written in 2025/26, knowing which players "
             "mattered by then, so B's scores on earlier seasons are flattered by hindsight. B only "
             "covers the Premier League; elsewhere it equals A.", "",
             "## Fitted coefficients (training seasons)", "",
             f"- Missing attacking share: **{coef[0]:+.3f}** (expected goals × e^(coef × share); "
             f"a regular with 30% of the attack missing changes goals by {100 * (math.exp(coef[0] * 0.3) - 1):+.1f}%)",
             f"- Regular goalkeeper missing: **{coef[1]:+.3f}** (opponent goals × {math.exp(coef[1]):.3f})",
             f"- Share of regular defenders missing: **{coef[2]:+.3f}** (all missing: opponent goals × "
             f"{math.exp(coef[2]):.3f})", ""]
    for label, subset in (("Test season", test), ("Current season (also unseen)", current)):
        if not subset:
            continue
        ev = evaluate(subset, coef)
        lines += [f"## {label}: {ev['n']} matches", "",
                  "| Version | Log loss | Brier | Accuracy |", "|---|---|---|---|"]
        for key, name in (("A", "A · no adjustment"), ("B", "B · hand-written table, K1 rules (PL only)"),
                          ("C", "C · data-driven absences")):
            s = ev["scores"][key].mean(axis=0)
            lines.append(f"| {name} | {s[0]:.4f} | {s[1]:.4f} | {100 * s[2]:.1f}% |")
        for key, name in (("C_minus_A", "C − A"), ("C_minus_B", "C − B"), ("B_minus_A", "B − A")):
            mean, lo, hi = ev[key]
            lines.append(f"\n{name} log loss per match: {mean:+.4f} (95% interval {lo:+.4f} to {hi:+.4f}; "
                         f"negative = better)")
        lines += ["", "Per league (log loss A / B / C):", ""]
        for lg in LEAGUES.values():
            idx = [i for i, r in enumerate(subset) if r["league"] == lg]
            if idx:
                vals = [ev["scores"][k][idx, 0].mean() for k in "ABC"]
                lines.append(f"- {lg}: {len(idx)} matches · {vals[0]:.4f} / {vals[1]:.4f} / {vals[2]:.4f}")
        lines += ["", "Calibration of C (forecast vs observed frequency, 5 bins):", ""]
        for p, o, n in calibration(ev["preds"]["C"], subset):
            lines.append(f"- forecast {100 * p:.1f}% → happened {100 * o:.1f}% ({n} outcomes)")
        affected = [i for i, r in enumerate(subset) if r["h_abs"]["attack"] + r["a_abs"]["attack"] > NOTABLE]
        if affected:
            vals = [ev["scores"][k][affected, 0].mean() for k in "ABC"]
            lines += ["", f"Matches with notable absences (combined missing share > {NOTABLE}): {len(affected)} · "
                          f"log loss A {vals[0]:.4f} / B {vals[1]:.4f} / C {vals[2]:.4f}"]
        lines.append("")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--test-season", type=int, default=2025)
    parser.add_argument("--out", type=Path, default=REPO / "docs" / "reports" / "K2_BACKTEST.md")
    parser.add_argument("--min-train", type=int, default=200, help="smoke tests only: lower the floor")
    args = parser.parse_args()
    matches = load_matches()
    print(f"loaded {len(matches)} matches")
    rows = build_rows(matches)
    train = [r for r in rows if r["season"] < args.test_season]
    if len(train) < args.min_train:
        print(f"only {len(train)} training matches; collect more first")
        return 1
    coef = fit(train)
    print(report(rows, coef, args.test_season, args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
