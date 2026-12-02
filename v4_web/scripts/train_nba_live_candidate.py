"""P6.5: retrain the NBA live network on features defined the way serving
computes them, and evaluate against the incumbent as served.

Offline only. Nothing here touches production models or databases.

Train/serve differences recorded in WS5 and what this candidate does about them:
  * walker: training emitted a row on every score-bearing action and used its
    own lead-change and possession rules; the candidate is trained on rows
    from the serving walker (nba_api_client._walk_pbp), so lead_changes_norm
    and possession are computed by the same code as in the live app;
  * is_playoffs: the true value (game id prefix 004); serving must pass it;
  * home/away_avail_delta: always 0 in training and serving; dropped;
  * Elo: the training replay rule (K 20, no home advantage in the update,
    2/3 carried into a new season, no margin of victory), from 1996-97 to the
    game. An ablation drops the Elo inputs entirely; if it is as good, serving
    needs no Elo state for the live model.

Seasons: train 2018-19..2023-24 (the incumbent's training seasons), validate
2024-25 (early stopping and temperature), test 2025-26 (unseen by both). The
incumbent "as served" uses the frozen elo_ratings_v3.json (the 2024-25 end
state the live app starts from), is_playoffs 0 and zero availability deltas.

Stages:
  features  (app Python; builds serving-walker rows from the Kaggle v57 files)
  train     (.venv-train, CUDA; trains, evaluates, writes report + candidate)
"""

from __future__ import annotations

import argparse
import json
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
ROOT = WEB_ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from rebuild_nba_training_features import (  # noqa: E402
    MODEL_DIR, OUT_DIR, _feature_frame, build_season, load_results, replay_elo,
)
from evaluate_nba_elo_candidates import (  # noqa: E402
    BAND_OVERCONFIDENCE_LIMIT, ECE_LIMIT, SLICE_MARGIN, metrics,
)

SERVING_ROWS = OUT_DIR / "nba_serving_rows_v57.parquet"
TRAIN = ("2018-19", "2019-20", "2020-21", "2021-22", "2022-23", "2023-24")
VAL = "2024-25"
TEST = "2025-26"
ELO_RULE = {"k": 20, "hca": 0, "carry": 0.67, "mov": False}   # WS5 fingerprint

FEATURES_16 = [
    "score_diff", "time_remaining_sec", "quarter", "quarter_time_elapsed_pct",
    "home_elo", "away_elo", "elo_diff", "is_playoffs", "is_overtime",
    "lead_changes_norm", "possession", "home_in_bonus", "away_in_bonus",
    "home_avail_delta", "away_avail_delta", "elo_prior_weight",
]
FEATURES_14 = [c for c in FEATURES_16 if c not in ("home_avail_delta", "away_avail_delta")]
FEATURES_11 = [c for c in FEATURES_14 if c not in ("home_elo", "away_elo", "elo_diff")]
CANDIDATES = {"serving_14": FEATURES_14, "serving_no_elo_11": FEATURES_11}
SEEDS = (42, 7, 2026)
QUARTER_SLICES = {"Q1": (1,), "Q2": (2,), "Q3": (3,), "Q4": (4,), "OT": tuple(range(5, 12))}


# ── Stage 1: serving-walker rows (app Python) ───────────────────────────────

def stage_features(workers: int) -> None:
    seasons = (*TRAIN, VAL, TEST)
    with ProcessPoolExecutor(max_workers=workers) as pool:
        frames = list(pool.map(build_season, seasons, [False] * len(seasons),
                               ["serving"] * len(seasons)))
    data = pd.concat(frames, ignore_index=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    data.to_parquet(SERVING_ROWS, index=False)
    print(f"[features] {len(data):,} serving-walker rows -> {SERVING_ROWS}")


# ── Feature frames ──────────────────────────────────────────────────────────

def candidate_frame(rows: pd.DataFrame, games: pd.DataFrame) -> pd.DataFrame:
    """Rows with training-rule replay Elo (pre-game) and true is_playoffs."""
    pre_home, pre_away, _ = replay_elo(games, **ELO_RULE)
    lookup = pd.DataFrame({"game_id": games["game_id"], "h": pre_home, "a": pre_away})
    joined = rows.merge(lookup, on="game_id", how="left")
    if joined["h"].isna().any():
        raise RuntimeError(f"{int(joined['h'].isna().sum())} rows have no Elo replay entry")
    return _feature_frame(joined, joined["h"], joined["a"])


def served_frame(frame: pd.DataFrame, frozen_elo: dict[str, float]) -> pd.DataFrame:
    """The same rows as the live app builds them for the incumbent."""
    home = frame["home_team_id"].astype(str).map(frozen_elo).fillna(1500.0)
    away = frame["away_team_id"].astype(str).map(frozen_elo).fillna(1500.0)
    out = _feature_frame(frame.drop(columns=["home_elo", "away_elo", "elo_diff",
                                             "home_avail_delta", "away_avail_delta",
                                             "elo_prior_weight"]), home, away)
    out["is_playoffs"] = 0
    return out


def score_time_table(train: pd.DataFrame, alpha: float = 1.0):
    """Naive live baseline: home-win rate by (score difference, time left)."""
    sd = np.clip(train.score_diff.to_numpy(), -25, 25).astype(int) + 25
    tb = np.clip(train.time_remaining_sec.to_numpy() // 240, 0, 11).astype(int)
    wins = np.full((51, 12), alpha)
    total = np.full((51, 12), 2 * alpha)
    np.add.at(wins, (sd, tb), train.home_team_won.to_numpy())
    np.add.at(total, (sd, tb), 1)
    rate = wins / total

    def predict(frame: pd.DataFrame) -> np.ndarray:
        s = np.clip(frame.score_diff.to_numpy(), -25, 25).astype(int) + 25
        t = np.clip(frame.time_remaining_sec.to_numpy() // 240, 0, 11).astype(int)
        return rate[s, t]
    return predict


def game_bootstrap(p_a, p_b, frame: pd.DataFrame, reps: int = 2000, seed: int = 7) -> dict:
    """Mean per-row Brier(a) - Brier(b), resampling whole games."""
    y = frame.home_team_won.to_numpy(float)
    diff = (p_a - y) ** 2 - (p_b - y) ** 2
    codes, _ = pd.factorize(frame.game_id)
    sums, counts = np.bincount(codes, weights=diff), np.bincount(codes)
    rng = np.random.default_rng(seed)
    draws = []
    for _ in range(reps):
        pick = rng.integers(0, len(sums), len(sums))
        draws.append(sums[pick].sum() / counts[pick].sum())
    return {"mean": float(diff.mean()), "games": int(len(sums)),
            "ci95": [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))]}


# ── Models (torch imported lazily) ──────────────────────────────────────────

def _net(n_features: int):
    from torch_models import WinProbNet
    return WinProbNet(n_features, [128, 64, 32], dropout=0.25, use_batchnorm=True)


def _sigmoid_t(logits: np.ndarray, t: float) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-logits / t))


def fit_temperature(logits: np.ndarray, y: np.ndarray) -> float:
    ts = np.linspace(0.5, 3.0, 101)
    nll = []
    for t in ts:
        p = np.clip(_sigmoid_t(logits, t), 1e-7, 1 - 1e-7)
        nll.append(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))
    return float(ts[int(np.argmin(nll))])


def train_candidate(train: pd.DataFrame, val: pd.DataFrame, features: list[str],
                    seed: int, device: str) -> dict:
    import torch
    import torch.nn as nn
    from sklearn.preprocessing import StandardScaler
    torch.manual_seed(seed)
    np.random.seed(seed)
    scaler = StandardScaler().fit(train[features].to_numpy("float32"))
    xtr = torch.tensor(scaler.transform(train[features].to_numpy("float32")), dtype=torch.float32, device=device)
    xva = torch.tensor(scaler.transform(val[features].to_numpy("float32")), dtype=torch.float32, device=device)
    ytr = torch.tensor(train.home_team_won.to_numpy("float32"), device=device)
    yva = torch.tensor(val.home_team_won.to_numpy("float32"), device=device)
    net = _net(len(features)).to(device)
    loss_fn = nn.BCEWithLogitsLoss()
    opt = torch.optim.Adam(net.parameters(), lr=1e-3, weight_decay=1e-5)
    gen = torch.Generator(device="cpu").manual_seed(seed)
    best, best_state, bad, epochs = float("inf"), None, 0, 0
    for epoch in range(1, 61):
        net.train()
        order = torch.randperm(len(xtr), generator=gen).to(device)
        for start in range(0, len(order), 4096):
            batch = order[start:start + 4096]
            opt.zero_grad()
            loss_fn(net.logits(xtr[batch]).squeeze(1), ytr[batch]).backward()
            opt.step()
        net.eval()
        with torch.no_grad():
            vl = float(loss_fn(net.logits(xva).squeeze(1), yva))
        epochs = epoch
        if vl < best - 1e-5:
            best, best_state, bad = vl, deepcopy(net.state_dict()), 0
        else:
            bad += 1
            if bad >= 6:
                break
    net.load_state_dict(best_state)
    net.eval()
    with torch.no_grad():
        val_logits = net.logits(xva).squeeze(1).cpu().numpy()
    yv = val.home_team_won.to_numpy(float)
    t = fit_temperature(val_logits, yv)
    pv = np.clip(_sigmoid_t(val_logits, t), 1e-7, 1 - 1e-7)
    val_ll = float(-np.mean(yv * np.log(pv) + (1 - yv) * np.log(1 - pv)))
    return {"net": net.cpu(), "scaler": scaler, "temperature": t, "features": features,
            "seed": seed, "epochs": epochs, "val_log_loss": val_ll}


def predict_net(model: dict, frame: pd.DataFrame) -> np.ndarray:
    import torch
    x = model["scaler"].transform(frame[model["features"]].to_numpy("float32")).astype("float32")
    with torch.no_grad():
        logits = model["net"].logits(torch.tensor(x)).squeeze(1).numpy()
    return _sigmoid_t(logits, model["temperature"])


def load_incumbent() -> dict:
    import torch
    config = json.loads((MODEL_DIR / "model_config.json").read_text(encoding="utf-8"))
    mc = config["model_config"]
    from torch_models import WinProbNet
    net = WinProbNet(mc["n_features"], mc["hidden_dims"], mc["dropout"], mc["use_batchnorm"])
    raw = torch.load(MODEL_DIR / "win_prob_net_v3.pth", map_location="cpu", weights_only=True)
    state = raw.get("state_dict", raw.get("model_state_dict", raw)) if isinstance(raw, dict) else raw
    net.load_state_dict(state)
    net.eval()
    with open(MODEL_DIR / "scaler_v3.pkl", "rb") as fh:
        scaler = pickle.load(fh)
    with open(MODEL_DIR / "calibration_t.pkl", "rb") as fh:
        t = pickle.load(fh)
    return {"net": net, "scaler": scaler, "features": config["feature_cols"],
            "temperature": float(t.get("T", 1.0)) if isinstance(t, dict) else float(t)}


# ── Evaluation ──────────────────────────────────────────────────────────────

def evaluate(frame: pd.DataFrame, systems: dict[str, np.ndarray]) -> dict:
    y = frame.home_team_won.to_numpy()
    out = {name: metrics(p, y) for name, p in systems.items()}
    out["games"] = int(frame.game_id.nunique())
    out["selected_minus_incumbent_served_brier"] = game_bootstrap(
        systems["selected"], systems["incumbent_served"], frame)
    out["selected_minus_score_time_brier"] = game_bootstrap(
        systems["selected"], systems["score_time_table"], frame)
    slices = {}
    for label, quarters in QUARTER_SLICES.items():
        mask = frame.quarter.isin(quarters).to_numpy()
        if mask.sum():
            slices[f"quarter:{label}"] = {n: metrics(systems[n][mask], y[mask])
                                          for n in ("selected", "incumbent_served")}
    for label, value in (("regular", 0), ("playoffs", 1)):
        mask = (frame.is_playoffs == value).to_numpy()
        if mask.sum():
            slices[f"game_type:{label}"] = {n: metrics(systems[n][mask], y[mask])
                                            for n in ("selected", "incumbent_served")}
    for s in slices.values():
        for m in s.values():
            m.pop("reliability", None)
    out["slices"] = slices
    sel = out["selected"]
    others = [o for o in ("incumbent_served", "incumbent_consistent", "score_time_table", "coin")
              if o in out]
    out["offline_gates"] = {
        "beats_all_on_brier_and_log_loss": all(
            sel["brier"] < out[o]["brier"] and sel["log_loss"] < out[o]["log_loss"] for o in others),
        "ece_ok": sel["ece"] <= ECE_LIMIT,
        "band_overconfidence_ok": sel["max_band_overconfidence_n30"] <= BAND_OVERCONFIDENCE_LIMIT,
        "no_slice_worse_than_incumbent": all(
            v["selected"]["brier"] <= v["incumbent_served"]["brier"] + SLICE_MARGIN
            for v in slices.values()),
    }
    return out


def stage_train(out_dir: Path, select: str | None) -> dict:
    import torch
    device = "cuda" if torch.cuda.is_available() else "cpu"
    rows = pd.read_parquet(SERVING_ROWS)
    games = load_results()
    games = games[games["start_year"] <= 2025].reset_index(drop=True)
    frame = candidate_frame(rows, games)
    train = frame[frame.season.isin(TRAIN)]
    val = frame[frame.season == VAL]
    test = frame[frame.season == TEST]
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "device": device,
              "torch": torch.__version__, "elo_rule": ELO_RULE,
              "rows": {"train": int(len(train)), "val": int(len(val)), "test": int(len(test))},
              "games": {"train": int(train.game_id.nunique()), "val": int(val.game_id.nunique()),
                        "test": int(test.game_id.nunique())},
              "candidates": {}}
    models = {}
    for name, features in CANDIDATES.items():
        runs = [train_candidate(train, val, features, seed, device) for seed in SEEDS]
        models[name] = runs
        report["candidates"][name] = {
            "features": features,
            "val_log_loss_by_seed": {r["seed"]: r["val_log_loss"] for r in runs},
            "val_log_loss_mean": float(np.mean([r["val_log_loss"] for r in runs])),
            "temperature_by_seed": {r["seed"]: r["temperature"] for r in runs},
            "epochs_by_seed": {r["seed"]: r["epochs"] for r in runs},
        }
        print(f"{name}: val log loss {report['candidates'][name]['val_log_loss_mean']:.4f}", flush=True)
    best_val = min(report["candidates"], key=lambda k: report["candidates"][k]["val_log_loss_mean"])
    report["best_on_validation"] = best_val
    selected_name = select or best_val
    report["selected"] = selected_name
    selected = models[selected_name][0]

    incumbent = load_incumbent()
    frozen = {str(k): float(v) for k, v in json.loads(
        (MODEL_DIR / "elo_ratings_v3.json").read_text(encoding="utf-8")).items()}
    naive = score_time_table(train)
    for name, block in (("validation_2024_25", val), ("test_2025_26", test)):
        systems = {
            "selected": predict_net(selected, block),
            "incumbent_served": predict_net(incumbent, served_frame(block, frozen)),
            "incumbent_consistent": predict_net(incumbent, block),
            "score_time_table": naive(block),
            "coin": np.full(len(block), 0.5),
        }
        for other, runs in models.items():
            if other != selected_name:
                systems[f"candidate:{other}"] = predict_net(runs[0], block)
        report[name] = evaluate(block, systems)
        print(f"{name}: selected {report[name]['selected']['brier']:.4f} vs incumbent served "
              f"{report[name]['incumbent_served']['brier']:.4f}; gates {report[name]['offline_gates']}",
              flush=True)

    out_dir.mkdir(parents=True, exist_ok=True)
    torch.save({"state_dict": selected["net"].state_dict(), "feature_cols": selected["features"],
                "model_config": {"n_features": len(selected["features"]), "hidden_dims": [128, 64, 32],
                                 "dropout": 0.25, "use_batchnorm": True},
                "temperature": selected["temperature"], "elo_rule": ELO_RULE,
                "walker": "nba_api_client._walk_pbp",
                "status": "candidate (not deployed)", "trained_at": report["generated_at"]},
               out_dir / "nba_live_candidate.pth")
    with open(out_dir / "nba_live_candidate_scaler.pkl", "wb") as fh:
        pickle.dump(selected["scaler"], fh)
    report["promotion_note"] = (
        "Offline gates only (Phase 7 criteria 1-3). Promotion also needs the serving Elo "
        "(if used) on the training rule, is_playoffs passed, the contract changed, "
        "provenance, a rollback snapshot, drift on >=30 games and 3 weeks of NBA monitoring.")
    return report


def markdown(report: dict) -> str:
    lines = [f"# P6.5 NBA live candidates ({report['generated_at'][:10]})", "",
             f"Device: {report['device']}. Selected: **{report['selected']}** "
             f"(best on validation: {report['best_on_validation']}).", "",
             "| Split | Rows | Games |", "|---|---|---|"]
    lines += [f"| {k} | {report['rows'][k]:,} | {report['games'][k]:,} |" for k in report["rows"]]
    lines += ["", "| Candidate | Val log loss (mean of seeds) |", "|---|---|"]
    lines += [f"| {k} | {v['val_log_loss_mean']:.4f} |" for k, v in report["candidates"].items()]
    for name in ("validation_2024_25", "test_2025_26"):
        b = report[name]
        lines += ["", f"## {name} ({b['games']:,} games)", "",
                  "| System | Brier | Log loss | ECE | Max band over-confidence |", "|---|---|---|---|---|"]
        for sys_name, m in b.items():
            if isinstance(m, dict) and "brier" in m:
                lines.append(f"| {sys_name} | {m['brier']:.4f} | {m['log_loss']:.4f} | "
                             f"{m['ece']:.3f} | {m['max_band_overconfidence_n30']:+.3f} |")
        ci = b["selected_minus_incumbent_served_brier"]
        lines.append(f"\nSelected − incumbent (served) Brier: {ci['mean']:+.4f} "
                     f"(95 % CI {ci['ci95'][0]:+.4f} to {ci['ci95'][1]:+.4f}, game bootstrap)")
        lines.append("Offline gates: " + ", ".join(
            f"{k} {'✓' if v else '✗'}" for k, v in b["offline_gates"].items()))
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stage", choices=("features", "train"), required=True)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--out-dir", type=Path)
    ap.add_argument("--select", choices=sorted(CANDIDATES))
    args = ap.parse_args()
    if args.stage == "features":
        stage_features(args.workers)
        return 0
    if not args.out_dir:
        ap.error("--out-dir is required for --stage train")
    report = stage_train(args.out_dir, args.select)
    (args.out_dir / "p6_5_nba_live_report.json").write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    (args.out_dir / "p6_5_nba_live_summary.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
