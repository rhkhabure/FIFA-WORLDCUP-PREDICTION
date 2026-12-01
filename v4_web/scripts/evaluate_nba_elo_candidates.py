"""Offline evaluation of NBA pregame Elo candidates (plan P6.1).

Walk-forward and leak-free: every prediction uses only results known before
that game. Candidate parameters are chosen on validation seasons only and then
reported on later test seasons.

Data
    games_index (Kaggle v57): 1996-97 to 2025-26, regular season, play-in and
    playoffs. App NBA database: settled 2026-27 regular-season games (read-only).

Compared on every test season
    incumbent     what the app does: elo_ratings_v3.json (end of 2024-25),
                  +100 home advantage, K 20 online updates only on games the
                  app logged (2026-27), no season regression
    logged        the app's own stored pregame probabilities (verified rows)
    coin          0.5
    home_rate     home-win rate of the three previous seasons
    same_params   incumbent settings, but replayed through every season
    selected      the grid point with the lowest validation log loss

Output: JSON report and a Markdown summary (outside the repo by default).

    python v4_web/scripts/evaluate_nba_elo_candidates.py --out-dir C:/.../phase6/p6_1
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
ROOT = WEB_ROOT.parent
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from db_paths import nba_db_path  # noqa: E402

STATS_DB = WEB_ROOT / "nba" / "sql" / "nba_stats.sqlite"
ELO_V3 = WEB_ROOT / "nba" / "model" / "elo_ratings_v3.json"
VALIDATION_SEASONS = ("2021-22", "2022-23", "2023-24")
TEST_SEASONS = ("2024-25", "2025-26", "2026-27")
GRID = {
    "k": (15, 20, 25, 30),
    "hca": (0, 25, 50, 75, 100),
    "carry": (0.6, 0.67, 0.7, 0.75, 0.8, 1.0),
    "mov": (False, True),
    # 0 = fixed home advantage; otherwise the home advantage is re-estimated
    # before each game from the home-win rate of the previous N games.
    "hca_window": (0, 400, 800, 1600),
}
INCUMBENT = {"k": 20, "hca": 100, "carry": 1.0, "mov": False, "hca_window": 0}
BANDS = ((0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.0001))
ECE_LIMIT = 0.03
BAND_OVERCONFIDENCE_LIMIT = 0.05
BAND_MIN_N = 30
SLICE_MARGIN = 0.005


def season_of(game_id: str) -> str:
    yy = int(game_id[3:5])
    start = 1900 + yy if yy >= 46 else 2000 + yy
    return f"{start}-{str(start + 1)[2:]}"


def load_games(nba_db: Path) -> pd.DataFrame:
    with sqlite3.connect(f"file:{STATS_DB.resolve().as_posix()}?mode=ro&immutable=1",
                         uri=True) as connection:
        hist = pd.read_sql_query(
            "SELECT game_id, game_date AS played_at, team_id_home AS home, "
            "team_id_away AS away, pts_home, pts_away FROM games_index "
            "WHERE game_id LIKE '002%' OR game_id LIKE '004%' OR game_id LIKE '005%'",
            connection,
        ).drop_duplicates("game_id")
    hist["source"] = "games_index"
    with sqlite3.connect(f"file:{nba_db.resolve().as_posix()}?mode=ro", uri=True) as connection:
        live = pd.read_sql_query(
            """SELECT game_id, COALESCE(game_time_utc, created_at) AS played_at,
                      home_team_id AS home,
                      away_team_id AS away, home_score AS pts_home, away_score AS pts_away,
                      CASE WHEN pregame_logged_at IS NOT NULL AND game_time_utc IS NOT NULL
                            AND julianday(pregame_logged_at) < julianday(game_time_utc)
                           THEN home_win_prob END AS logged_prob
               FROM predictions
               WHERE league='nba' AND game_id LIKE '00226%'
                 AND home_score IS NOT NULL AND away_score IS NOT NULL
                 AND home_team_id IS NOT NULL AND away_team_id IS NOT NULL""",
            connection,
        )
    live["source"] = "app_db"
    games = pd.concat([hist, live], ignore_index=True)
    games["season"] = games["game_id"].map(season_of)
    games["played_at"] = games["played_at"].astype(str).str[:19]
    games["home"] = games["home"].astype(int)
    games["away"] = games["away"].astype(int)
    games["home_won"] = (games["pts_home"] > games["pts_away"]).astype(int)
    games["game_type"] = games["game_id"].str[:3].map(
        {"002": "regular", "004": "playoffs", "005": "play_in"})
    return games.sort_values(["played_at", "game_id"]).reset_index(drop=True)


def _expected(home: float, away: float, hca: float) -> float:
    return 1.0 / (1.0 + 10 ** ((away - (home + hca)) / 400.0))


def _mov_multiplier(margin: int, winner_diff: float) -> float:
    return ((margin + 3) ** 0.8) / (7.5 + 0.006 * winner_diff)


def _rate_to_elo(rate: float) -> float:
    rate = min(max(rate, 0.35), 0.75)
    return 400.0 * math.log10(rate / (1.0 - rate))


def replay(games: pd.DataFrame, k: float, hca: float, carry: float, mov: bool,
           hca_window: int = 0,
           start: dict[int, float] | None = None,
           first_season: str | None = None) -> np.ndarray:
    """Pre-game home-win probability for every game (online, leak-free).

    With hca_window > 0 the home advantage before each game is the Elo
    equivalent of the home-win rate over the previous hca_window games
    (``hca`` is used until enough games exist).
    """
    from collections import deque

    ratings = dict(start or {})
    season = first_season
    probs = np.full(len(games), np.nan)
    recent = deque(maxlen=hca_window or 1)
    for i, g in enumerate(games.itertuples(index=False)):
        if hca_window and len(recent) == hca_window:
            hca = _rate_to_elo(sum(recent) / hca_window)
        if first_season and g.season < first_season:
            continue
        if g.season != season:
            if season is not None:
                ratings = {t: 1500.0 + carry * (r - 1500.0) for t, r in ratings.items()}
            season = g.season
        h = ratings.get(g.home, 1500.0)
        a = ratings.get(g.away, 1500.0)
        p = _expected(h, a, hca)
        probs[i] = p
        step = k
        if mov:
            margin = abs(int(g.pts_home) - int(g.pts_away))
            diff = (h + hca - a) if g.home_won else (a - h - hca)
            step = k * _mov_multiplier(margin, diff)
        delta = step * (g.home_won - p)
        ratings[g.home] = h + delta
        ratings[g.away] = a - delta
        if hca_window:
            recent.append(g.home_won)
    return probs


def incumbent_probs(games: pd.DataFrame) -> np.ndarray:
    """What the app produced: v3 ratings, frozen through 2025-26 (the app was
    not logging then), then K 20 online updates on its own 2026-27 regular-
    season games; +100 home advantage; no season regression."""
    ratings = {int(t): float(r) for t, r in
               json.loads(ELO_V3.read_text(encoding="utf-8")).items()}
    probs = np.full(len(games), np.nan)
    for i, g in enumerate(games.itertuples(index=False)):
        if g.season not in ("2025-26", "2026-27"):
            continue
        h = ratings.get(g.home, 1500.0)
        a = ratings.get(g.away, 1500.0)
        p = _expected(h, a, 100.0)
        probs[i] = p
        if g.season == "2026-27" and g.game_type == "regular":
            delta = 20.0 * (g.home_won - p)
            ratings[g.home] = h + delta
            ratings[g.away] = a - delta
    return probs


def metrics(p: np.ndarray, y: np.ndarray) -> dict:
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    y = np.asarray(y, float)
    conf = np.maximum(p, 1 - p)
    correct = ((p >= 0.5) == (y == 1)).astype(float)
    bands = []
    ece = 0.0
    for low, high in BANDS:
        mask = (conf >= low) & (conf < high)
        n = int(mask.sum())
        if not n:
            continue
        gap = float(conf[mask].mean() - correct[mask].mean())
        ece += n / len(p) * abs(gap)
        bands.append({"band": f"{low:.1f}-{min(high, 1.0):.1f}", "n": n,
                      "mean_confidence": float(conf[mask].mean()),
                      "favourite_win_rate": float(correct[mask].mean()),
                      "overconfidence": gap})
    worst = max((b["overconfidence"] for b in bands if b["n"] >= BAND_MIN_N), default=0.0)
    return {
        "n": int(len(p)),
        "brier": float(np.mean((p - y) ** 2)),
        "log_loss": float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))),
        "accuracy": float(correct.mean()),
        "ece": float(ece),
        "max_band_overconfidence_n30": float(worst),
        "reliability": bands,
    }


def paired_bootstrap(p_a, p_b, y, reps=2000, seed=7) -> dict:
    """Brier(a) - Brier(b) with a 95 % interval (negative favours a)."""
    rng = np.random.default_rng(seed)
    loss_a = (np.asarray(p_a) - y) ** 2
    loss_b = (np.asarray(p_b) - y) ** 2
    diff = loss_a - loss_b
    draws = [diff[rng.integers(0, len(diff), len(diff))].mean() for _ in range(reps)]
    return {"mean": float(diff.mean()), "ci95": [float(np.percentile(draws, 2.5)),
                                                 float(np.percentile(draws, 97.5))]}


def home_rate_probs(games: pd.DataFrame) -> np.ndarray:
    rates = games.groupby("season")["home_won"].mean()
    seasons = sorted(rates.index)
    probs = np.full(len(games), np.nan)
    for season in seasons:
        prior = [s for s in seasons if s < season][-3:]
        if prior:
            probs[(games["season"] == season).to_numpy()] = float(rates[prior].mean())
    return probs


def evaluate(nba_db: Path) -> dict:
    games = load_games(nba_db)
    y = games["home_won"].to_numpy()

    grid = []
    for k, hca, carry, mov, hca_window in itertools.product(*GRID.values()):
        probs = replay(games, k, hca, carry, mov, hca_window)
        mask = games["season"].isin(VALIDATION_SEASONS).to_numpy()
        m = metrics(probs[mask], y[mask])
        grid.append({"k": k, "hca": hca, "carry": carry, "mov": mov,
                     "hca_window": hca_window,
                     "validation_log_loss": m["log_loss"],
                     "validation_brier": m["brier"], "_probs": probs})
    grid.sort(key=lambda g: g["validation_log_loss"])
    selected = grid[0]
    same = next(g for g in grid if all(g[key] == INCUMBENT[key] for key in INCUMBENT))

    systems = {
        "selected": selected["_probs"],
        "same_params": same["_probs"],
        "incumbent": incumbent_probs(games),
        "coin": np.full(len(games), 0.5),
        "home_rate": home_rate_probs(games),
    }
    report_seasons = {}
    for season in TEST_SEASONS:
        mask = (games["season"] == season).to_numpy()
        if not mask.any():
            continue
        block = {}
        for name, probs in systems.items():
            if np.isnan(probs[mask]).any():
                continue
            block[name] = metrics(probs[mask], y[mask])
        block["regular_season_only"] = {
            name: metrics(probs[mask & (games["game_type"] == "regular").to_numpy()],
                          y[mask & (games["game_type"] == "regular").to_numpy()])
            for name, probs in systems.items()
            if not np.isnan(probs[mask]).any()
        }
        if "incumbent" in block:
            block["selected_minus_incumbent_brier"] = paired_bootstrap(
                systems["selected"][mask], systems["incumbent"][mask], y[mask])
        report_seasons[season] = block

    # The app's actual stored probabilities (verified pregame rows, 2026-27).
    logged_mask = games["logged_prob"].notna().to_numpy()
    logged = {}
    if logged_mask.any():
        logged = {
            "n": int(logged_mask.sum()),
            "logged": metrics(games.loc[logged_mask, "logged_prob"].to_numpy(), y[logged_mask]),
            "selected": metrics(systems["selected"][logged_mask], y[logged_mask]),
            "same_params": metrics(systems["same_params"][logged_mask], y[logged_mask]),
            "coin": metrics(np.full(logged_mask.sum(), 0.5), y[logged_mask]),
            "selected_minus_logged_brier": paired_bootstrap(
                systems["selected"][logged_mask],
                games.loc[logged_mask, "logged_prob"].to_numpy(), y[logged_mask]),
        }

    gates = {}
    for season, block in report_seasons.items():
        sel = block["selected"]
        others = [name for name in ("incumbent", "coin", "home_rate") if name in block]
        gates[season] = {
            "beats_all_on_brier_and_log_loss": all(
                sel["brier"] < block[o]["brier"] and sel["log_loss"] < block[o]["log_loss"]
                for o in others),
            "ece_ok": sel["ece"] <= ECE_LIMIT,
            "band_overconfidence_ok": sel["max_band_overconfidence_n30"] <= BAND_OVERCONFIDENCE_LIMIT,
            "no_slice_worse_than_incumbent": (
                "incumbent" not in block
                or sel["brier"] <= block["incumbent"]["brier"] + SLICE_MARGIN),
        }

    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True,
                            text=True, cwd=ROOT).stdout.strip()
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "code_commit": commit,
        "data": {
            "games": int(len(games)),
            "seasons": f"{games['season'].min()} .. {games['season'].max()}",
            "app_db_2026_27_games": int((games["source"] == "app_db").sum()),
            "app_db_verified_logged_rows": int(logged_mask.sum()),
        },
        "protocol": {
            "validation_seasons": VALIDATION_SEASONS,
            "test_seasons": TEST_SEASONS,
            "selection": "lowest validation log loss over the grid",
            "grid": {k: list(v) for k, v in GRID.items()},
            "incumbent": "elo_ratings_v3.json, +100 HCA, K 20 online on app-logged 2026-27 games, no regression",
        },
        "selected": {k: selected[k] for k in ("k", "hca", "carry", "mov", "hca_window",
                                              "validation_log_loss", "validation_brier")},
        "same_params": {k: same[k] for k in ("k", "hca", "carry", "mov", "hca_window",
                                             "validation_log_loss", "validation_brier")},
        "grid_top10": [{k: g[k] for k in g if k != "_probs"} for g in grid[:10]],
        "test": report_seasons,
        "app_logged_rows": logged,
        "offline_gates": gates,
        "promotion_note": (
            "Offline gates only (Phase 7 criteria 1-3). Promotion also needs contracts, "
            "provenance, a rollback snapshot, drift on >=30 games and a 3-week NBA "
            "monitoring window."),
    }


def markdown(report: dict) -> str:
    sel = report["selected"]
    lines = [
        "# P6.1 NBA pregame Elo — offline evaluation",
        "",
        f"Generated {report['generated_at']} (commit {report['code_commit'][:8]}).",
        f"Selected on {', '.join(report['protocol']['validation_seasons'])}: "
        f"K {sel['k']}, home advantage {sel['hca']}, season carry {sel['carry']}, "
        f"margin of victory {'on' if sel['mov'] else 'off'}, "
        f"home advantage {'fixed' if not sel['hca_window'] else 'adaptive over ' + str(sel['hca_window']) + ' games'}.",
        "",
    ]
    for season, block in report["test"].items():
        lines += [f"## {season}", "", "| System | n | Brier | Log loss | Accuracy | ECE | Worst band over-confidence |",
                  "|---|---|---|---|---|---|---|"]
        for name in ("selected", "same_params", "incumbent", "home_rate", "coin"):
            if name in block:
                m = block[name]
                lines.append(f"| {name} | {m['n']} | {m['brier']:.4f} | {m['log_loss']:.4f} | "
                             f"{m['accuracy']:.3f} | {m['ece']:.3f} | {m['max_band_overconfidence_n30']:+.3f} |")
        if "selected_minus_incumbent_brier" in block:
            b = block["selected_minus_incumbent_brier"]
            lines.append(f"\nSelected − incumbent Brier: {b['mean']:+.4f} "
                         f"(95 % CI {b['ci95'][0]:+.4f} to {b['ci95'][1]:+.4f}).")
        g = report["offline_gates"][season]
        lines.append("\nOffline gates: " + ", ".join(f"{k} {'✓' if v else '✗'}" for k, v in g.items()))
        lines.append("")
    if report["app_logged_rows"]:
        lg = report["app_logged_rows"]
        lines += ["## App's logged 2026-27 probabilities (verified rows)", "",
                  "| System | n | Brier | Log loss | ECE |", "|---|---|---|---|---|"]
        for name in ("selected", "same_params", "logged", "coin"):
            m = lg[name]
            lines.append(f"| {name} | {m['n']} | {m['brier']:.4f} | {m['log_loss']:.4f} | {m['ece']:.3f} |")
        b = lg["selected_minus_logged_brier"]
        lines.append(f"\nSelected − logged Brier: {b['mean']:+.4f} "
                     f"(95 % CI {b['ci95'][0]:+.4f} to {b['ci95'][1]:+.4f}).")
    lines += ["", report["promotion_note"], ""]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--nba-db", type=Path, default=nba_db_path())
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    report = evaluate(args.nba_db)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "p6_1_nba_elo_report.json").write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    (args.out_dir / "p6_1_nba_elo_summary.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
