"""Offline evaluation of football Dixon-Coles prior candidates (plan P6.2).

Season walk-forward, leak-free:
    validation  fit 2021/22-2023/24 -> predict 2024/25 (choose decay, promoted
                rule and draw propensity by log loss)
    test 1      fit 2021/22-2024/25 -> predict 2025/26
    test 2      fit 2021/22-2025/26 -> predict settled 2026/27 matches from the
                app's football database, and compare with the probabilities
                the app actually logged before kickoff

The fit is the one in ``v4_backend/notebooks/train_v4_prior.py`` (xG Poisson
likelihood, Dixon-Coles rho on goals, exponential time decay, mean attack 1).
2025/26 rows in ``matches_xg`` are stored twice and are de-duplicated here.

Output: JSON report, Markdown summary and the selected candidate priors JSON
(not deployed) in --out-dir.
"""

from __future__ import annotations

import argparse
import itertools
import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.stats import poisson

WEB_ROOT = Path(__file__).resolve().parents[1]
ROOT = WEB_ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(WEB_ROOT))

from db_paths import football_db_path  # noqa: E402

HIST_DB = ROOT / "v4_historical_data.sqlite"
PRIORS = ROOT / "v4_backend" / "v4_priors.json"
SEASONS = ("2122", "2223", "2324", "2425", "2526")
DECAYS = (0.0018, 0.0036)
RULES = ("quartile", "relegated_mean", "bottom3_mean")
DRAW_PROPENSITIES = (0.0, 0.05, 0.10, 0.15)
INCUMBENT = {"decay": 0.0018, "rule": "quartile", "dp": 0.10}
BANDS = ((0.0, 0.4), (0.4, 0.5), (0.5, 0.6), (0.6, 0.7), (0.7, 1.0001))
ECE_LIMIT = 0.04
BAND_OVERCONFIDENCE_LIMIT = 0.05
BAND_MIN_N = 30
SLICE_MARGIN = 0.01
OUTCOMES = ("H", "D", "A")

# Name fixes found in P6.2 (provider name -> priors name). Applied to the
# candidate only; the incumbent is evaluated with the mapping it really used.
ALIAS_FIXES = {
    "Racing Club de Lens": "Lens",
    "Lille OSC": "Lille",
    "Stade Rennais FC 1901": "Rennes",
    "Paris": "Paris FC",
    "ES Troyes AC": "Troyes",
    "FC Schalke 04": "Schalke 04",
}


# ── Data ─────────────────────────────────────────────────────────────────────

def load_history() -> pd.DataFrame:
    with sqlite3.connect(f"file:{HIST_DB.resolve().as_posix()}?mode=ro", uri=True) as c:
        frame = pd.read_sql_query("SELECT * FROM matches_xg", c, parse_dates=["date"])
    before = len(frame)
    frame = frame.drop_duplicates(["league", "date", "home_team", "away_team"])
    frame.attrs["duplicates_removed"] = before - len(frame)
    frame["result"] = np.select(
        [frame.home_goals > frame.away_goals, frame.home_goals == frame.away_goals],
        ["H", "D"], "A")
    return frame.reset_index(drop=True)


# ── Fit (same objective as train_v4_prior.py) ───────────────────────────────

def _nll(params, h_idx, a_idx, xg_h, xg_a, g_h, g_a, weights, n, gamma):
    alphas, betas, rho = params[:n], params[n:2 * n], params[2 * n]
    lam = np.clip(alphas[h_idx] * betas[a_idx] * gamma, 1e-5, 15.0)
    mu = np.clip(alphas[a_idx] * betas[h_idx], 1e-5, 15.0)
    ll = xg_h * np.log(lam) - lam + xg_a * np.log(mu) - mu
    tau = np.ones(len(lam))
    m00 = (g_h == 0) & (g_a == 0)
    m10 = (g_h == 1) & (g_a == 0)
    m01 = (g_h == 0) & (g_a == 1)
    m11 = (g_h == 1) & (g_a == 1)
    tau[m00] = 1 - lam[m00] * mu[m00] * rho
    tau[m10] = 1 + mu[m10] * rho
    tau[m01] = 1 + lam[m01] * rho
    tau[m11] = 1 - rho
    ll = ll + np.log(np.clip(tau, 1e-10, None))
    return -np.sum(weights * ll)


def fit_league(args) -> dict:
    league, frame, decay = args
    teams = sorted(set(frame.home_team) | set(frame.away_team))
    n = len(teams)
    index = {t: i for i, t in enumerate(teams)}
    days = (frame.date.max() - frame.date).dt.days.to_numpy()
    gamma = frame.home_xg.sum() / max(frame.away_xg.sum(), 1.0)
    res = minimize(
        _nll, np.concatenate([np.ones(2 * n), [0.0]]),
        args=(frame.home_team.map(index).to_numpy(), frame.away_team.map(index).to_numpy(),
              frame.home_xg.to_numpy(), frame.away_xg.to_numpy(),
              frame.home_goals.to_numpy().astype(int), frame.away_goals.to_numpy().astype(int),
              np.exp(-decay * days), n, gamma),
        method="SLSQP", bounds=[(0.1, 3.5)] * (2 * n) + [(-0.25, 0.25)],
        constraints={"type": "eq", "fun": lambda p: np.mean(p[:n]) - 1.0},
        options={"maxiter": 300, "ftol": 1e-9},
    )
    if not res.success:
        raise RuntimeError(f"{league}: {res.message}")
    return {
        "league": league,
        "teams": {t: {"alpha": float(res.x[i]), "beta": float(res.x[i + n])}
                  for i, t in enumerate(teams)},
        "meta": {"gamma_home_advantage": float(gamma), "rho_draw_correction": float(res.x[2 * n]),
                 "decay_rate": decay, "trained_on_seasons": sorted(frame.season.unique().tolist()),
                 "n_matches": int(len(frame))},
    }


def fit_all(history: pd.DataFrame, seasons, decay, pool) -> dict:
    train = history[history.season.isin(seasons)]
    jobs = [(lg, g, decay) for lg, g in train.groupby("league")]
    return {r["league"]: r for r in pool.map(fit_league, jobs)}


# ── Prediction (same maths as prediction_job._dc_probs, without the app's
#    online rating factors) ──────────────────────────────────────────────────

def promoted_params(priors: dict, rule: str, relegated: list[str]) -> tuple[float, float]:
    teams = priors["teams"]
    alphas = np.array([v["alpha"] for v in teams.values()])
    betas = np.array([v["beta"] for v in teams.values()])
    if rule == "relegated_mean" and relegated:
        chosen = [teams[t] for t in relegated if t in teams]
        if chosen:
            return (float(np.mean([v["alpha"] for v in chosen])),
                    float(np.mean([v["beta"] for v in chosen])))
    if rule in ("bottom3_mean", "relegated_mean"):
        strength = sorted(teams.items(), key=lambda kv: kv[1]["alpha"] / kv[1]["beta"])[:3]
        return (float(np.mean([v["alpha"] for _, v in strength])),
                float(np.mean([v["beta"] for _, v in strength])))
    return float(np.percentile(alphas, 25)), float(np.percentile(betas, 75))


def dc_probs(h, a, gamma, rho, dp) -> np.ndarray:
    lam = float(np.clip(h["alpha"] * a["beta"] * gamma, 1e-5, 15.0))
    mu = float(np.clip(a["alpha"] * h["beta"], 1e-5, 15.0))
    hp, ap = poisson.pmf(np.arange(9), lam), poisson.pmf(np.arange(9), mu)
    j = np.outer(hp, ap)
    j[0, 0] *= max(1 - lam * mu * rho, 1e-5)
    j[1, 0] *= max(1 + mu * rho, 1e-5)
    j[0, 1] *= max(1 + lam * rho, 1e-5)
    j[1, 1] *= max(1 - rho, 1e-5)
    j /= j.sum()
    ph, pd_, pa = np.tril(j, -1).sum(), np.trace(j), np.triu(j, 1).sum()
    ph2, pa2, pd2 = max(ph - dp / 2, 0.0), max(pa - dp / 2, 0.0), pd_ + dp
    total = ph2 + pd2 + pa2
    return np.array([ph2, pd2, pa2]) / total


def predict(fixtures: pd.DataFrame, fits: dict, rule: str, dp: float,
            relegated: dict[str, list[str]], aliases: dict | None = None) -> tuple[np.ndarray, int]:
    out = np.zeros((len(fixtures), 3))
    fallbacks = 0
    for i, f in enumerate(fixtures.itertuples(index=False)):
        priors = fits[f.league]
        default = promoted_params(priors, rule, relegated.get(f.league, []))
        sides = []
        for name in (f.home_team, f.away_team):
            key = (aliases or {}).get(name, name)
            if key in priors["teams"]:
                sides.append(priors["teams"][key])
            else:
                fallbacks += 1
                sides.append({"alpha": default[0], "beta": default[1]})
        out[i] = dc_probs(sides[0], sides[1], priors["meta"]["gamma_home_advantage"],
                          priors["meta"]["rho_draw_correction"], dp)
    return out, fallbacks


# ── Metrics ─────────────────────────────────────────────────────────────────

def metrics(p: np.ndarray, results) -> dict:
    p = np.clip(np.asarray(p, float), 1e-6, 1)
    p = p / p.sum(axis=1, keepdims=True)
    y = np.zeros_like(p)
    y[np.arange(len(p)), [OUTCOMES.index(r) for r in results]] = 1
    conf = p.max(axis=1)
    correct = (p.argmax(axis=1) == y.argmax(axis=1)).astype(float)
    bands, ece = [], 0.0
    for low, high in BANDS:
        mask = (conf >= low) & (conf < high)
        if mask.any():
            gap = float(conf[mask].mean() - correct[mask].mean())
            ece += mask.sum() / len(p) * abs(gap)
            bands.append({"band": f"{low:.1f}-{min(high, 1):.1f}", "n": int(mask.sum()),
                          "mean_confidence": float(conf[mask].mean()),
                          "hit_rate": float(correct[mask].mean()), "overconfidence": gap})
    cum_p, cum_y = np.cumsum(p, axis=1)[:, :2], np.cumsum(y, axis=1)[:, :2]
    return {
        "n": int(len(p)),
        "brier": float(np.mean(np.sum((p - y) ** 2, axis=1))),
        "log_loss": float(-np.mean(np.log(np.sum(p * y, axis=1)))),
        "rps": float(np.mean(np.sum((cum_p - cum_y) ** 2, axis=1) / 2)),
        "accuracy": float(correct.mean()),
        "ece": float(ece),
        "max_band_overconfidence_n30": float(max(
            (b["overconfidence"] for b in bands if b["n"] >= BAND_MIN_N), default=0.0)),
        "reliability": bands,
    }


def paired_bootstrap(p_a, p_b, results, reps=2000, seed=7) -> dict:
    """Brier(a) - Brier(b) per match with a 95 % interval (negative favours a)."""
    y = np.zeros((len(results), 3))
    y[np.arange(len(results)), [OUTCOMES.index(r) for r in results]] = 1
    diff = np.sum((np.asarray(p_a) - y) ** 2, axis=1) - np.sum((np.asarray(p_b) - y) ** 2, axis=1)
    rng = np.random.default_rng(seed)
    draws = [diff[rng.integers(0, len(diff), len(diff))].mean() for _ in range(reps)]
    return {"mean": float(diff.mean()),
            "ci95": [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))]}


def base_rates(history: pd.DataFrame, seasons) -> dict:
    train = history[history.season.isin(seasons)]
    return {lg: np.array([(g.result == o).mean() for o in OUTCOMES])
            for lg, g in train.groupby("league")}


def relegated_between(history: pd.DataFrame, prev: str, nxt_teams: dict) -> dict:
    out = {}
    for lg, g in history[history.season == prev].groupby("league"):
        before = set(g.home_team)
        out[lg] = sorted(before - nxt_teams.get(lg, set()))
    return out


def teams_in(frame: pd.DataFrame, aliases=None) -> dict:
    aliases = aliases or {}
    out = {}
    for lg, g in frame.groupby("league"):
        out[lg] = {aliases.get(t, t) for t in set(g.home_team) | set(g.away_team)}
    return out


# ── 2026/27 from the app database ───────────────────────────────────────────

def load_app_2627(db: Path) -> pd.DataFrame:
    from constants import MATCH_LEAGUES
    try:
        from v4_backend.feature_builder import TEAM_NAME_ALIASES
    except ModuleNotFoundError:
        TEAM_NAME_ALIASES = {}
    with sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True) as c:
        frame = pd.read_sql_query(
            """SELECT match_id, league, home_team, away_team, kickoff_utc, actual_result,
                      pre_dc_home, pre_dc_draw, pre_dc_away, pre_logged_at
               FROM predictions
               WHERE actual_result IN ('H','D','A') AND kickoff_utc >= '2026-08-01'""", c)
    frame["league"] = frame["league"].fillna("pl").map(lambda k: MATCH_LEAGUES[k]["priors"])
    # The app resolves provider names through TEAM_NAME_ALIASES first.
    frame["home_team"] = frame["home_team"].map(lambda t: TEAM_NAME_ALIASES.get(t, t))
    frame["away_team"] = frame["away_team"].map(lambda t: TEAM_NAME_ALIASES.get(t, t))
    frame["result"] = frame["actual_result"]
    kickoff = pd.to_datetime(frame.kickoff_utc, utc=True, errors="coerce")
    logged = pd.to_datetime(frame.pre_logged_at, utc=True, errors="coerce", format="mixed")
    frame["logged_verified"] = logged.notna() & kickoff.notna() & (logged < kickoff) \
        & frame[["pre_dc_home", "pre_dc_draw", "pre_dc_away"]].notna().all(axis=1)
    return frame


# ── Main evaluation ─────────────────────────────────────────────────────────

def evaluate(app_db: Path, workers: int) -> tuple[dict, dict]:
    history = load_history()
    report = {"generated_at": datetime.now(timezone.utc).isoformat(),
              "code_commit": subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                                            text=True, cwd=ROOT).stdout.strip(),
              "data": {"matches": int(len(history)),
                       "duplicates_removed_2526": int(history.attrs["duplicates_removed"])}}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        fits = {(s, d): fit_all(history, SEASONS[:SEASONS.index(s)], d, pool)
                for s in ("2425", "2526") for d in DECAYS}
        final = {d: fit_all(history, SEASONS, d, pool) for d in DECAYS}

    # Reproducibility: fit on 2122-2425 with decay 0.0018 vs v4_priors.json.
    deployed = json.loads(PRIORS.read_text(encoding="utf-8"))
    diffs = [abs(fits[("2526", 0.0018)][lg]["teams"][t][k] - v[k])
             for lg, ld in deployed.items() for t, v in ld["teams"].items()
             for k in ("alpha", "beta") if t in fits[("2526", 0.0018)][lg]["teams"]]
    report["reproduces_deployed_priors_max_abs_diff"] = float(max(diffs))

    # Validation on 2024/25.
    val = history[history.season == "2425"]
    relegated_val = relegated_between(history, "2324", teams_in(val))
    grid = []
    for d, rule, dp in itertools.product(DECAYS, RULES, DRAW_PROPENSITIES):
        p, _ = predict(val, fits[("2425", d)], rule, dp, relegated_val)
        m = metrics(p, val.result)
        grid.append({"decay": d, "rule": rule, "dp": dp, "log_loss": m["log_loss"],
                     "brier": m["brier"]})
    grid.sort(key=lambda g: g["log_loss"])
    selected = grid[0]
    report["selection"] = {"selected": selected, "grid_top10": grid[:10],
                           "incumbent_on_validation": next(
                               g for g in grid if all(g[k] == INCUMBENT[k] for k in INCUMBENT))}

    def systems_for(fixtures, fitset_sel, fitset_inc, relegated, train_seasons, aliases=None):
        rates = base_rates(history, train_seasons)
        sel, sel_fb = predict(fixtures, fitset_sel, selected["rule"], selected["dp"], relegated, aliases)
        inc, inc_fb = predict(fixtures, fitset_inc, INCUMBENT["rule"], INCUMBENT["dp"], relegated)
        # Ablations: change one component of the incumbent at a time.
        rule_only, _ = predict(fixtures, fitset_inc, selected["rule"], INCUMBENT["dp"], relegated, aliases)
        dp_only, _ = predict(fixtures, fitset_inc, INCUMBENT["rule"], selected["dp"], relegated)
        return {
            "selected": sel, "incumbent": inc,
            "ablation_rule_and_aliases_only": rule_only,
            "ablation_draw_propensity_only": dp_only,
            "uniform": np.full((len(fixtures), 3), 1 / 3),
            "league_base_rate": np.vstack([rates[lg] for lg in fixtures.league]),
        }, {"selected": sel_fb, "incumbent": inc_fb}

    def block(fixtures, systems, fallbacks):
        out = {name: metrics(p, fixtures.result) for name, p in systems.items()}
        out["fallback_team_slots"] = fallbacks
        out["selected_minus_incumbent_brier"] = paired_bootstrap(
            systems["selected"], systems["incumbent"], list(fixtures.result))
        if "logged" in systems:
            out["incumbent_vs_logged_max_abs_diff"] = float(
                np.max(np.abs(systems["incumbent"] - systems["logged"])))
        out["by_league"] = {
            lg: {name: metrics(p[(fixtures.league == lg).to_numpy()],
                               fixtures.result[fixtures.league == lg])
                 for name, p in systems.items() if name in ("selected", "incumbent")}
            for lg in sorted(fixtures.league.unique())}
        sel = out["selected"]
        others = [o for o in ("incumbent", "uniform", "league_base_rate", "logged") if o in out]
        out["offline_gates"] = {
            "beats_all_on_brier_and_log_loss": all(
                sel["brier"] < out[o]["brier"] and sel["log_loss"] < out[o]["log_loss"]
                for o in others),
            "ece_ok": sel["ece"] <= ECE_LIMIT,
            "band_overconfidence_ok": sel["max_band_overconfidence_n30"] <= BAND_OVERCONFIDENCE_LIMIT,
            "no_league_worse_than_incumbent": all(
                v["selected"]["brier"] <= v["incumbent"]["brier"] + SLICE_MARGIN
                for v in out["by_league"].values()),
        }
        return out

    test1 = history[history.season == "2526"]
    rel1 = relegated_between(history, "2425", teams_in(test1))
    systems, fb = systems_for(test1, fits[("2526", selected["decay"])],
                              fits[("2526", INCUMBENT["decay"])], rel1, SEASONS[:4])
    report["test_2025_26"] = block(test1, systems, fb)

    app = load_app_2627(app_db)
    rel2 = relegated_between(history, "2526", teams_in(app, ALIAS_FIXES))
    systems, fb = systems_for(app, final[selected["decay"]], fits[("2526", INCUMBENT["decay"])],
                              rel2, SEASONS, ALIAS_FIXES)
    report["test_2026_27"] = block(app, systems, fb)
    verified = app["logged_verified"].to_numpy()
    if verified.any():
        logged = app.loc[verified, ["pre_dc_home", "pre_dc_draw", "pre_dc_away"]].to_numpy() / 100.0
        sub = app[verified]
        vsys = {name: p[verified] for name, p in systems.items()}
        vsys["logged"] = logged
        report["test_2026_27_verified_logged"] = block(sub, vsys, {})
    report["relegated_used_for_2026_27"] = rel2
    report["alias_fixes"] = ALIAS_FIXES
    report["promotion_note"] = ("Offline gates only (Phase 7 criteria 1-3). Promotion also needs "
                                "contracts, provenance, a rollback snapshot, drift on >=30 games "
                                "and a 4-week football monitoring window.")

    candidate = {lg: {"teams": f["teams"], "meta": {
        **f["meta"], "promoted_rule": selected["rule"], "draw_propensity": selected["dp"],
        "relegated_2526": rel2.get(lg, []), "holdout_season": None,
        "trained_at": report["generated_at"], "status": "candidate (not deployed)"}}
        for lg, f in final[selected["decay"]].items()}
    return report, candidate


def markdown(report: dict) -> str:
    sel = report["selection"]["selected"]
    lines = ["# P6.2 Football Dixon-Coles priors — offline evaluation", "",
             f"Generated {report['generated_at']} (commit {report['code_commit'][:8]}). "
             f"{report['data']['duplicates_removed_2526']} duplicated 2025/26 rows removed. "
             f"Refit reproduces the deployed priors to within "
             f"{report['reproduces_deployed_priors_max_abs_diff']:.2e}.", "",
             f"Selected on 2024/25: decay {sel['decay']}, promoted rule `{sel['rule']}`, "
             f"draw propensity {sel['dp']}.", ""]
    for key, title in (("test_2025_26", "2025/26 (fit 2021/22-2024/25)"),
                       ("test_2026_27", "2026/27 so far (fit through 2025/26)"),
                       ("test_2026_27_verified_logged", "2026/27, rows the app logged before kickoff")):
        if key not in report:
            continue
        b = report[key]
        lines += [f"## {title}", "", "| System | n | Brier | Log loss | RPS | Accuracy | ECE | Worst band |",
                  "|---|---|---|---|---|---|---|---|"]
        for name in ("selected", "ablation_rule_and_aliases_only", "ablation_draw_propensity_only",
                     "incumbent", "logged", "league_base_rate", "uniform"):
            if name in b:
                m = b[name]
                lines.append(f"| {name} | {m['n']} | {m['brier']:.4f} | {m['log_loss']:.4f} | "
                             f"{m['rps']:.4f} | {m['accuracy']:.3f} | {m['ece']:.3f} | "
                             f"{m['max_band_overconfidence_n30']:+.3f} |")
        ci = b["selected_minus_incumbent_brier"]
        lines.append(f"\nSelected − incumbent Brier: {ci['mean']:+.4f} "
                     f"(95 % CI {ci['ci95'][0]:+.4f} to {ci['ci95'][1]:+.4f}).")
        if "incumbent_vs_logged_max_abs_diff" in b:
            lines.append(f"Recomputed incumbent vs logged probabilities: max abs diff "
                         f"{b['incumbent_vs_logged_max_abs_diff']:.4f}.")
        if b.get("fallback_team_slots"):
            lines.append(f"\nFallback team slots: {b['fallback_team_slots']}.")
        lines.append("\nOffline gates: " + ", ".join(
            f"{k} {'✓' if v else '✗'}" for k, v in b["offline_gates"].items()))
        lines.append("")
    lines += [report["promotion_note"], ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--app-db", type=Path, default=football_db_path())
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=10)
    args = parser.parse_args()
    report, candidate = evaluate(args.app_db, args.workers)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "p6_2_football_dc_report.json").write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    (args.out_dir / "p6_2_football_dc_summary.md").write_text(markdown(report), encoding="utf-8")
    (args.out_dir / "v4_priors_candidate.json").write_text(
        json.dumps(candidate, indent=2), encoding="utf-8")
    print(markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
