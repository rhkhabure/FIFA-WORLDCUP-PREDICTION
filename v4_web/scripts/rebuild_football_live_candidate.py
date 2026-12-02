"""P6.3: rebuild the football live dataset with real goal minutes, train
candidates on the GPU and evaluate them against the incumbent as served.

Offline only. Nothing here touches production models or databases.

What changes against the incumbent (football_v4.pth):
  * goal minutes come from ESPN (fetch_espn_goal_timelines.py) instead of
    putting every goal at minute 44 or 75;
  * lead_changes_norm uses one definition, feature_builder.lead_changes_from_goals,
    computed from the goal order;
  * is_knockout / is_neutral_venue are always 0 in league data, so candidates
    may drop them;
  * an ablation drops lead_changes_norm altogether, because serving only sees
    the score and cannot know the goal order without a timeline.

The incumbent is evaluated twice on the same snapshots: "as served" (the live
route's shortcut: lead change = 1 when both teams have scored) and with the
timeline definition.

Split: the incumbent's protocol (GroupShuffleSplit seed 42, 20 % test, then
25 % of the rest for validation), computed on the incumbent's original match
set so its internal test matches stay unseen by every model. Out-of-time tests:
2025/26 and 2026/27 so far.

Run with the training venv (CUDA):
    .venv-train/Scripts/python v4_web/scripts/rebuild_football_live_candidate.py \
        --out-dir C:/Users/rhkha/Documents/MeliosDira-backups/phase6/p6_3_football_live
"""

from __future__ import annotations

import argparse
import difflib
import json
import pickle
import re
import sys
import unicodedata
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

from v4_backend.feature_builder import DCStrengthLookup, lead_changes_from_goals  # noqa: E402
from evaluate_football_dc_priors import (  # noqa: E402
    BAND_MIN_N, ECE_LIMIT, SLICE_MARGIN, load_history, metrics,
)

ESPN_PATH = ROOT / "data" / "football_timelines" / "espn_matches.parquet"
WORK_DIR = ROOT / "data" / "football_live_rebuild"
PRIORS = ROOT / "v4_backend" / "v4_priors.json"
MODEL_DIR = ROOT / "v4_backend" / "notebooks" / "v4_backend" / "models"
INCUMBENT_MODEL = MODEL_DIR / "football_v4.pth"
INCUMBENT_SCALER = MODEL_DIR / "scaler_v4.pkl"

TRAIN_SEASONS = ("2122", "2223", "2324", "2425")
OOT_SEASON = "2526"
CURRENT_SEASON = "2627"
CURRENT_SEASON_START = pd.Timestamp("2026-07-01")
BAND_OVERCONFIDENCE_LIMIT = 0.05

FEATURES_11 = [
    "goal_diff", "minute_norm", "is_second_half",
    "home_rank_norm", "away_rank_norm", "rank_diff",
    "is_knockout", "lead_changes_norm",
    "is_neutral_venue", "score_state", "strength_x_time",
]
FEATURES_9 = [c for c in FEATURES_11 if c not in ("is_knockout", "is_neutral_venue")]
FEATURES_8 = [c for c in FEATURES_9 if c != "lead_changes_norm"]
CANDIDATES = {
    "timeline_11": {"features": FEATURES_11, "draw_weight": 1.0},
    "timeline_9": {"features": FEATURES_9, "draw_weight": 1.0},
    "no_lead_changes_8": {"features": FEATURES_8, "draw_weight": 1.0},
    "timeline_9_draw_weight_1.2": {"features": FEATURES_9, "draw_weight": 1.2},
}
SEEDS = (42, 7, 2026)
MINUTE_BUCKETS = ((0, 0), (1, 15), (16, 30), (31, 45), (46, 60), (61, 75), (76, 90))


# ── Matching ESPN timelines to matches_xg ───────────────────────────────────

_NOISE = {"fc", "cf", "afc", "sc", "ac", "as", "ssc", "us", "ss", "club", "de", "calcio",
          "fsv", "vfl", "vfb", "tsg", "rc", "sv", "ogc", "losc", "rcd", "ud", "cd", "ca",
          "sco", "hsc", "bc", "cfc", "1846", "1848", "1899", "1900", "1901", "1907",
          "1909", "1910", "1913", "04", "05", "29", "of", "the", "and", "y"}


def normalise_name(name: str) -> str:
    text = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode()
    tokens = re.sub(r"[^a-z0-9 ]", " ", text.lower()).split()
    kept = [t for t in tokens if t not in _NOISE and not re.fullmatch(r"\d+", t)]
    return " ".join(kept or tokens)


def name_similarity(a: str, b: str) -> float:
    na, nb = normalise_name(a), normalise_name(b)
    if not na or not nb:
        return 0.0
    if na == nb or na in nb or nb in na:
        return 1.0
    ta, tb = set(na.split()), set(nb.split())
    jaccard = len(ta & tb) / len(ta | tb)
    return max(jaccard, difflib.SequenceMatcher(None, na, nb).ratio())


def match_timelines(history: pd.DataFrame, espn: pd.DataFrame,
                    window_hours: float = 36, min_similarity: float = 0.45) -> pd.DataFrame:
    """Attach ESPN goal lists to matches_xg rows.

    A pair must be in the same league, within ``window_hours``, with the same
    final score; among those the best summed home+away name similarity wins.
    Each ESPN match is used at most once. Unmatched rows keep goals_json NaN.
    """
    espn = espn.copy()
    espn["when"] = pd.to_datetime(espn["date_utc"], utc=True).dt.tz_localize(None)
    out = history.copy()
    out["espn_id"] = None
    out["goals_json"] = None
    out["timeline_complete"] = False
    out["match_similarity"] = np.nan
    used: set[str] = set()
    window = pd.Timedelta(hours=window_hours)
    for league, rows in out.groupby("league"):
        pool = espn[espn.league == league]
        for idx, row in rows.iterrows():
            cand = pool[(pool.home_goals == row.home_goals) & (pool.away_goals == row.away_goals)
                        & ((pool.when - row.date).abs() <= window)]
            best, best_sim = None, -1.0
            for _, c in cand.iterrows():
                if c.espn_id in used:
                    continue
                sim = (name_similarity(row.home_team, c.home_team)
                       + name_similarity(row.away_team, c.away_team)) / 2
                if sim > best_sim:
                    best, best_sim = c, sim
            if best is not None and best_sim >= min_similarity:
                used.add(best.espn_id)
                out.loc[idx, ["espn_id", "goals_json", "timeline_complete", "match_similarity"]] = [
                    best.espn_id, best.goals_json, bool(best.timeline_complete), best_sim]
    return out


def espn_name_map(matched: pd.DataFrame, espn: pd.DataFrame) -> dict[tuple[str, str], str]:
    """(league, ESPN name) -> matches_xg name, by majority over matched pairs."""
    pairs = matched.dropna(subset=["espn_id"]).merge(
        espn[["espn_id", "home_team", "away_team"]], on="espn_id", suffixes=("", "_espn"))
    votes = pd.concat([
        pairs[["league", "home_team_espn", "home_team"]].set_axis(["league", "espn", "xg"], axis=1),
        pairs[["league", "away_team_espn", "away_team"]].set_axis(["league", "espn", "xg"], axis=1),
    ])
    top = votes.value_counts().reset_index().drop_duplicates(["league", "espn"])
    return {(r.league, r.espn): r.xg for r in top.itertuples()}


# ── Snapshots ───────────────────────────────────────────────────────────────

def snapshot_minute(goal: dict) -> int:
    """Base minute; first-half stoppage stays at 45 and later goals cap at 90."""
    return min(int(goal["minute"]), 90)


def served_lead_changes(home_score: int, away_score: int) -> int:
    """The live route's shortcut (routes/match.py live_feature_row)."""
    return 1 if (home_score > 0 and away_score > 0) else 0


def build_snapshots(row, dc: DCStrengthLookup) -> list[dict]:
    goals = json.loads(row.goals_json)
    home_goals, away_goals = int(row.home_goals), int(row.away_goals)
    outcome = 2 if home_goals > away_goals else (0 if home_goals < away_goals else 1)
    goal_minutes = [snapshot_minute(g) for g in goals]
    checkpoints = sorted(set([0, *range(5, 91, 5), *goal_minutes, 90]))
    match_id = f"{row.league}_{row.season}_{row.home_team}_{row.away_team}"
    out = []
    for minute in checkpoints:
        sides = [g["side"] for g, m in zip(goals, goal_minutes) if m <= minute]
        hs, as_ = sides.count("home"), sides.count("away")
        feat = dc.build_feature_row(
            home_team=row.home_team, away_team=row.away_team, league=row.league,
            minute=minute, home_score=hs, away_score=as_,
            lead_changes=lead_changes_from_goals(sides), goals_so_far=hs + as_,
            is_knockout=0, is_neutral_venue=0)
        snap = {"match_id": match_id, "league": row.league, "season": row.season,
                "minute": minute, **dict(zip(FEATURES_11, feat)), "outcome": outcome}
        snap["lead_changes_served_norm"] = served_lead_changes(hs, as_) / max(1, hs + as_)
        out.append(snap)
    return out


def snapshots_for(frame: pd.DataFrame, dc: DCStrengthLookup) -> pd.DataFrame:
    rows = [s for r in frame.itertuples() for s in build_snapshots(r, dc)]
    return pd.DataFrame(rows)


def incumbent_split(history: pd.DataFrame) -> dict[str, set[str]]:
    """The incumbent's train/val/test match ids (its original group set)."""
    from sklearn.model_selection import GroupShuffleSplit
    hist = history[history.season.isin(TRAIN_SEASONS)]
    # The incumbent dataset had ~20 rows per match; only the group set matters.
    groups = (hist.league + "_" + hist.season + "_" + hist.home_team + "_" + hist.away_team).to_numpy()
    x = np.zeros((len(groups), 1))
    tv, te = next(GroupShuffleSplit(n_splits=1, test_size=0.20, random_state=42).split(x, groups=groups))
    tr, va = next(GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42)
                  .split(x[tv], groups=groups[tv]))
    return {"train": set(groups[tv][tr]), "val": set(groups[tv][va]), "test": set(groups[te])}


# ── Baselines and metrics ───────────────────────────────────────────────────

def minute_bucket(minutes) -> np.ndarray:
    minutes = np.asarray(minutes)
    out = np.zeros(len(minutes), dtype=int)
    for i, (low, high) in enumerate(MINUTE_BUCKETS):
        out[(minutes >= low) & (minutes <= high)] = i
    return out


def score_state_table(train: pd.DataFrame, alpha: float = 1.0):
    """Naive live baseline: outcome frequency by (goal difference, minute bucket)."""
    gd = np.clip(train.goal_diff.to_numpy(), -3, 3).astype(int) + 3
    mb = minute_bucket(train.minute)
    counts = np.full((7, len(MINUTE_BUCKETS), 3), alpha)
    np.add.at(counts, (gd, mb, train.outcome.to_numpy()), 1)
    table = counts / counts.sum(axis=2, keepdims=True)

    def predict(frame: pd.DataFrame) -> np.ndarray:
        g = np.clip(frame.goal_diff.to_numpy(), -3, 3).astype(int) + 3
        return table[g, minute_bucket(frame.minute)]          # columns: away, draw, home
    return predict


def to_hda(p_adh: np.ndarray) -> np.ndarray:
    return np.asarray(p_adh)[:, [2, 1, 0]]


def results_hda(outcome) -> list[str]:
    return [("A", "D", "H")[int(o)] for o in outcome]


def match_bootstrap(p_a, p_b, frame: pd.DataFrame, reps: int = 2000, seed: int = 7) -> dict:
    """Mean per-snapshot Brier(a) - Brier(b), resampling whole matches."""
    y = np.eye(3)[frame.outcome.to_numpy()]
    diff = np.sum((p_a - y) ** 2, 1) - np.sum((p_b - y) ** 2, 1)
    codes, _ = pd.factorize(frame.match_id)
    sums = np.bincount(codes, weights=diff)
    counts = np.bincount(codes)
    rng = np.random.default_rng(seed)
    draws = []
    for _ in range(reps):
        pick = rng.integers(0, len(sums), len(sums))
        draws.append(sums[pick].sum() / counts[pick].sum())
    return {"mean": float(diff.mean()), "matches": int(len(sums)),
            "ci95": [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))]}


# ── Models (torch imported lazily so tests need no GPU) ─────────────────────

def _net(n_features: int):
    import torch.nn as nn

    class FootballWinProbNet(nn.Module):        # same shape as main.py's class
        def __init__(self, n_features=11, n_classes=3, h1=40, h2=20, dropout=0.30):
            super().__init__()
            self.fc1 = nn.Linear(n_features, h1)
            self.fc2 = nn.Linear(h1, h2)
            self.head = nn.Linear(h2, n_classes)
            self.drop = nn.Dropout(dropout)
            self.act = nn.ReLU()

        def forward(self, x):
            x = self.drop(self.act(self.fc1(x)))
            x = self.drop(self.act(self.fc2(x)))
            return self.head(x)
    return FootballWinProbNet(n_features)


def softmax_t(logits: np.ndarray, t: float) -> np.ndarray:
    z = logits / t
    z = z - z.max(1, keepdims=True)
    p = np.exp(z)
    return p / p.sum(1, keepdims=True)


def fit_temperature(logits: np.ndarray, y: np.ndarray) -> float:
    ts = np.linspace(0.5, 3.0, 101)
    nll = [-np.mean(np.log(np.clip(softmax_t(logits, t)[np.arange(len(y)), y], 1e-9, 1)))
           for t in ts]
    return float(ts[int(np.argmin(nll))])


def train_candidate(train: pd.DataFrame, val: pd.DataFrame, features: list[str],
                    draw_weight: float, seed: int, device: str) -> dict:
    import torch
    import torch.nn as nn
    from sklearn.preprocessing import StandardScaler
    torch.manual_seed(seed)
    np.random.seed(seed)
    scaler = StandardScaler().fit(train[features].to_numpy("float32"))
    xtr = torch.tensor(scaler.transform(train[features].to_numpy("float32")), dtype=torch.float32, device=device)
    xva = torch.tensor(scaler.transform(val[features].to_numpy("float32")), dtype=torch.float32, device=device)
    ytr = torch.tensor(train.outcome.to_numpy(), device=device)
    yva = torch.tensor(val.outcome.to_numpy(), device=device)
    net = _net(len(features)).to(device)
    loss_fn = nn.CrossEntropyLoss(weight=torch.tensor([1.0, draw_weight, 1.0], device=device))
    plain = nn.CrossEntropyLoss()
    opt = torch.optim.Adam(net.parameters(), lr=1e-3)
    gen = torch.Generator(device="cpu").manual_seed(seed)
    best, best_state, bad, epochs = float("inf"), None, 0, 0
    for epoch in range(1, 81):
        net.train()
        order = torch.randperm(len(xtr), generator=gen).to(device)
        for start in range(0, len(order), 512):
            batch = order[start:start + 512]
            opt.zero_grad()
            loss_fn(net(xtr[batch]), ytr[batch]).backward()
            opt.step()
        net.eval()
        with torch.no_grad():
            vl = float(plain(net(xva), yva))
        epochs = epoch
        if vl < best - 1e-4:
            best, best_state, bad = vl, deepcopy(net.state_dict()), 0
        else:
            bad += 1
            if bad >= 8:
                break
    net.load_state_dict(best_state)
    net.eval()
    with torch.no_grad():
        val_logits = net(xva).cpu().numpy()
    t = fit_temperature(val_logits, val.outcome.to_numpy())
    p_val = softmax_t(val_logits, t)
    val_ll = float(-np.mean(np.log(np.clip(p_val[np.arange(len(val)), val.outcome.to_numpy()], 1e-9, 1))))
    return {"net": net.cpu(), "scaler": scaler, "temperature": t, "features": features,
            "draw_weight": draw_weight, "seed": seed, "epochs": epochs, "val_log_loss": val_ll}


def predict_net(model: dict, frame: pd.DataFrame) -> np.ndarray:
    import torch
    x = model["scaler"].transform(frame[model["features"]].to_numpy("float32")).astype("float32")
    with torch.no_grad():
        logits = model["net"](torch.tensor(x)).numpy()
    return softmax_t(logits, model["temperature"])          # columns: away, draw, home


def load_incumbent() -> dict:
    import torch
    ckpt = torch.load(INCUMBENT_MODEL, map_location="cpu", weights_only=False)
    net = _net(ckpt["arch"]["n_features"])
    net.load_state_dict(ckpt["model_state"])
    net.eval()
    with open(INCUMBENT_SCALER, "rb") as fh:
        scaler = pickle.load(fh)
    return {"net": net, "scaler": scaler, "temperature": float(ckpt.get("temperature", 1.0)),
            "features": list(ckpt.get("feature_cols", FEATURES_11))}


# ── Evaluation ──────────────────────────────────────────────────────────────

def evaluate_block(frame: pd.DataFrame, systems: dict[str, np.ndarray]) -> dict:
    res = results_hda(frame.outcome)
    out = {name: metrics(to_hda(p), res) for name, p in systems.items()}
    for m in out.values():
        m.pop("reliability_detail", None)
    out["matches"] = int(frame.match_id.nunique())
    out["selected_minus_incumbent_served_brier"] = match_bootstrap(
        to_hda(systems["selected"]), to_hda(systems["incumbent_served"]),
        frame.assign(outcome=2 - frame.outcome))
    out["selected_minus_score_state_brier"] = match_bootstrap(
        to_hda(systems["selected"]), to_hda(systems["score_state"]),
        frame.assign(outcome=2 - frame.outcome))
    slices = {}
    for col, keys in (("league", sorted(frame.league.unique())),
                      ("minute_bucket", range(len(MINUTE_BUCKETS)))):
        values = frame.league.to_numpy() if col == "league" else minute_bucket(frame.minute)
        for key in keys:
            mask = values == key
            if mask.sum() == 0:
                continue
            label = key if col == "league" else "{}-{}".format(*MINUTE_BUCKETS[key])
            sub = [r for r, m in zip(res, mask) if m]
            slices[f"{col}:{label}"] = {
                name: metrics(to_hda(systems[name][mask]), sub)
                for name in ("selected", "incumbent_served")}
    out["slices"] = slices
    sel = out["selected"]
    others = [o for o in ("incumbent_served", "incumbent_timeline", "score_state", "uniform")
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


def build_datasets(log=print) -> tuple[dict, dict]:
    history = load_history()
    espn = pd.read_parquet(ESPN_PATH)
    matched = match_timelines(history, espn)
    info = {"history_rows": int(len(history)),
            "duplicates_removed": int(history.attrs.get("duplicates_removed", 0)),
            "espn_matches": int(len(espn))}
    coverage = matched.assign(ok=matched.timeline_complete.astype(bool)).groupby(
        ["league", "season"]).agg(matches=("ok", "size"), with_timeline=("ok", "sum"))
    info["coverage"] = {f"{lg} {s}": {"matches": int(r.matches), "with_timeline": int(r.with_timeline)}
                        for (lg, s), r in coverage.iterrows()}
    info["unmatched_or_incomplete"] = int((~matched.timeline_complete.astype(bool)).sum())
    log(f"Timelines: {int(matched.timeline_complete.sum()):,} of {len(matched):,} matches")

    # 2026/27 from ESPN, names mapped to matches_xg names through matched pairs.
    names = espn_name_map(matched, espn)
    current = espn[(pd.to_datetime(espn.date_utc, utc=True).dt.tz_localize(None) >= CURRENT_SEASON_START)
                   & espn.timeline_complete].copy()
    unmapped = sorted({f"{r.league}: {t}" for r in current.itertuples()
                       for t in (r.home_team, r.away_team) if (r.league, t) not in names})
    current["home_team"] = [names.get((lg, t), t) for lg, t in zip(current.league, current.home_team)]
    current["away_team"] = [names.get((lg, t), t) for lg, t in zip(current.league, current.away_team)]
    current["season"] = CURRENT_SEASON
    info["current_season_matches"] = int(len(current))
    info["current_season_unmapped_names"] = unmapped

    dc = DCStrengthLookup(PRIORS)
    usable = matched[matched.timeline_complete.astype(bool)]
    snaps = snapshots_for(pd.concat([usable, current], ignore_index=True), dc)
    split = incumbent_split(history)
    original = ROOT / "data" / "processed" / "features_v4.parquet"
    if original.exists():
        ids = set(pd.read_parquet(original, columns=["match_id"]).match_id)
        info["split_group_set_equals_incumbent_dataset"] = ids == set().union(*split.values())
    sets = {
        "train": snaps[snaps.match_id.isin(split["train"])],
        "val": snaps[snaps.match_id.isin(split["val"])],
        "internal_test": snaps[snaps.match_id.isin(split["test"])],
        "test_2025_26": snaps[snaps.season == OOT_SEASON],
        "test_2026_27": snaps[snaps.season == CURRENT_SEASON],
    }
    info["sets"] = {k: {"snapshots": int(len(v)), "matches": int(v.match_id.nunique())}
                    for k, v in sets.items()}
    fb = lambda frame: int(sum(dc.was_fallback(t, lg) for lg, t in  # noqa: E731
                               zip(np.r_[frame.league, frame.league],
                                   np.r_[frame.home_team, frame.away_team])))
    info["fallback_team_slots"] = {"2025_26": fb(usable[usable.season == OOT_SEASON]),
                                   "2026_27": fb(current)}
    return sets, info


def run(out_dir: Path, select: str | None = None, log=print) -> dict:
    import torch
    device = "cuda" if torch.cuda.is_available() else "cpu"
    sets, info = build_datasets(log)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    for name, frame in sets.items():
        frame.to_parquet(WORK_DIR / f"snapshots_{name}.parquet", index=False)

    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "device": device,
              "torch": torch.__version__, "data": info, "candidates": {}}
    models = {}
    for name, spec in CANDIDATES.items():
        runs = [train_candidate(sets["train"], sets["val"], spec["features"],
                                spec["draw_weight"], seed, device) for seed in SEEDS]
        models[name] = runs
        report["candidates"][name] = {
            "features": spec["features"], "draw_weight": spec["draw_weight"],
            "val_log_loss_by_seed": {r["seed"]: r["val_log_loss"] for r in runs},
            "val_log_loss_mean": float(np.mean([r["val_log_loss"] for r in runs])),
            "temperature_by_seed": {r["seed"]: r["temperature"] for r in runs},
        }
        log(f"{name}: val log loss {report['candidates'][name]['val_log_loss_mean']:.4f}")
    best_val = min(report["candidates"], key=lambda k: report["candidates"][k]["val_log_loss_mean"])
    report["best_on_validation"] = best_val
    # --select overrides the validation choice (recorded in the report).
    selected_name = select or best_val
    selected = models[selected_name][0]          # seed 42, the protocol seed
    report["selected"] = selected_name

    incumbent = load_incumbent()
    naive = score_state_table(sets["train"])
    for name in ("internal_test", "test_2025_26", "test_2026_27"):
        frame = sets[name]
        if frame.empty:
            continue
        served = frame.assign(lead_changes_norm=frame.lead_changes_served_norm)
        systems = {
            "selected": predict_net(selected, frame),
            "incumbent_served": predict_net(incumbent, served),
            "incumbent_timeline": predict_net(incumbent, frame),
            "score_state": naive(frame),
            "uniform": np.full((len(frame), 3), 1 / 3),
        }
        for other, runs in models.items():
            if other != selected_name:
                systems[f"candidate:{other}"] = predict_net(runs[0], frame)
        report[name] = evaluate_block(frame, systems)
        g = report[name]["offline_gates"]
        log(f"{name}: selected {report[name]['selected']['brier']:.4f} vs incumbent served "
            f"{report[name]['incumbent_served']['brier']:.4f}; gates {g}")

    out_dir.mkdir(parents=True, exist_ok=True)
    import torch as _t
    _t.save({"model_state": selected["net"].state_dict(), "feature_cols": selected["features"],
             "arch": {"n_features": len(selected["features"]), "n_classes": 3, "h1": 40, "h2": 20},
             "temperature": selected["temperature"], "strength_source": "dixon_coles_v4",
             "lead_change_definition": "feature_builder.lead_changes_from_goals",
             "status": "candidate (not deployed)", "trained_at": report["generated_at"]},
            out_dir / "football_live_candidate.pth")
    with open(out_dir / "scaler_live_candidate.pkl", "wb") as fh:
        pickle.dump(selected["scaler"], fh)
    report["promotion_note"] = (
        "Offline gates only (Phase 7 criteria 1-3). Promotion also needs the serving "
        "feature path changed to match, contracts, provenance, a rollback snapshot, drift "
        "on >=30 games and a 4-week football monitoring window.")
    return report


def markdown(report: dict) -> str:
    lines = [f"# P6.3 football live candidates ({report['generated_at'][:10]})", "",
             f"Device: {report['device']} (torch {report['torch']}). Selected: **{report['selected']}** "
             f"(best on validation: {report.get('best_on_validation', report['selected'])}).", ""]
    sets = report["data"]["sets"]
    lines.append("| Set | Snapshots | Matches |\n|---|---|---|")
    lines += [f"| {k} | {v['snapshots']:,} | {v['matches']:,} |" for k, v in sets.items()]
    lines.append("\n| Candidate | Val log loss (mean of seeds) |\n|---|---|")
    lines += [f"| {k} | {v['val_log_loss_mean']:.4f} |" for k, v in report["candidates"].items()]
    for name in ("internal_test", "test_2025_26", "test_2026_27"):
        if name not in report:
            continue
        b = report[name]
        lines.append(f"\n## {name} ({b['matches']:,} matches)\n")
        lines.append("| System | Brier | Log loss | ECE | Max band over-confidence |\n|---|---|---|---|---|")
        for sys_name, m in b.items():
            if isinstance(m, dict) and "brier" in m:
                lines.append(f"| {sys_name} | {m['brier']:.4f} | {m['log_loss']:.4f} | "
                             f"{m['ece']:.3f} | {m['max_band_overconfidence_n30']:+.3f} |")
        ci = b["selected_minus_incumbent_served_brier"]
        lines.append(f"\nSelected − incumbent (served) Brier: {ci['mean']:+.4f} "
                     f"(95 % CI {ci['ci95'][0]:+.4f} to {ci['ci95'][1]:+.4f}, match bootstrap)")
        lines.append("Offline gates: " + ", ".join(
            f"{k} {'✓' if v else '✗'}" for k, v in b["offline_gates"].items()))
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--select", choices=sorted(CANDIDATES),
                    help="evaluate this candidate as 'selected' instead of the validation best")
    args = ap.parse_args()
    report = run(args.out_dir, args.select)
    (args.out_dir / "p6_3_football_live_report.json").write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8")
    (args.out_dir / "p6_3_football_live_summary.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
