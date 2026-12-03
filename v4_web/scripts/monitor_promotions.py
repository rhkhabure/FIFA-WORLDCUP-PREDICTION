"""Check promoted models against their written rollback criteria.

Models (plan P6.3 / P6.5, promoted 2026-12-02):
  football-neural-live-v5  window to 2026-12-30  (4 weeks)
  nba-neural-live-v2       window to 2026-12-23  (3 weeks)
  lineup-adjusted-v2       window to 2027-01-02  (30 days; key-player plan K3,
                           switched on 2026-12-03)

For each model this reads the live vectors that were actually served
(feature_provenance), recomputes the served probability from the stored
vector, joins the final result, and reports per model:
  * settled distinct games and vectors (criteria need >= 30 games);
  * Brier / log loss / ECE / band over-confidence of the served model;
  * the same for the naive baseline built from the model's own training data
    (football: outcome rate by goal difference and minute; NBA: home-win rate
    by score difference and time left), with a game-bootstrap interval;
  * the drift monitor's verdict on the same vectors;
  * NBA only: whether the feature Elo is still being updated.

Verdict: "insufficient_data" (< 30 settled games), "ok", or
"rollback_criteria_met" with the criteria that failed. Read-only.

Run with the app Python:
    python v4_web/scripts/monitor_promotions.py
    python v4_web/scripts/monitor_promotions.py --build-baselines   # once
"""

from __future__ import annotations

import argparse
import json
import pickle
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
ROOT = WEB_ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from db_paths import football_db_path, nba_db_path  # noqa: E402

BACKUPS = Path.home() / "Documents" / "MeliosDira-backups"
BASELINES = BACKUPS / "baselines"
MIN_GAMES = 30
BAND_LIMIT = 0.05
FOOTBALL = {"model_version": "football-neural-live-v5", "snapshot_kind": "football_live_neural",
            "window_end": "2026-12-30", "ece_limit": 0.04,
            "drift_baseline": "football-v5-training-feature-summary.json",
            "naive": "football-v5-score-state-table.json"}
NBA = {"model_version": "nba-neural-live-v2", "snapshot_kind": "nba_live",
       "window_end": "2026-12-23", "ece_limit": 0.03,
       "drift_baseline": "nba-live-v4-training-feature-summary.json",
       "naive": "nba-v4-score-time-table.json", "elo_stale_days": 3}
LINEUP_V2 = {"model_version": "lineup-adjusted-v2", "snapshot_kind": "football_post_lineup",
             "window_end": "2027-01-02"}
FOOTBALL_MINUTE_BUCKETS = ((0, 0), (1, 15), (16, 30), (31, 45), (46, 60), (61, 75), (76, 90))


# ── Naive baselines (built once from the models' training data) ─────────────

def football_bucket(minutes) -> np.ndarray:
    minutes = np.asarray(minutes)
    out = np.zeros(len(minutes), dtype=int)
    for i, (low, high) in enumerate(FOOTBALL_MINUTE_BUCKETS):
        out[(minutes >= low) & (minutes <= high)] = i
    return out


def build_football_table(train: pd.DataFrame, alpha: float = 1.0) -> list:
    gd = np.clip(train.goal_diff.to_numpy(), -3, 3).astype(int) + 3
    counts = np.full((7, len(FOOTBALL_MINUTE_BUCKETS), 3), alpha)
    np.add.at(counts, (gd, football_bucket(train.minute), train.outcome.to_numpy()), 1)
    return (counts / counts.sum(axis=2, keepdims=True)).tolist()     # away, draw, home


def football_naive(table, frame: pd.DataFrame) -> np.ndarray:
    t = np.asarray(table)
    gd = np.clip(frame.goal_diff.to_numpy(), -3, 3).astype(int) + 3
    minutes = np.rint(frame.minute_norm.to_numpy() * 90).astype(int)
    return t[gd, football_bucket(minutes)][:, [2, 1, 0]]                 # home, draw, away


def build_nba_table(train: pd.DataFrame, alpha: float = 1.0) -> list:
    sd = np.clip(train.score_diff.to_numpy(), -25, 25).astype(int) + 25
    tb = np.clip(train.time_remaining_sec.to_numpy() // 240, 0, 11).astype(int)
    wins, total = np.full((51, 12), alpha), np.full((51, 12), 2 * alpha)
    np.add.at(wins, (sd, tb), train.home_team_won.to_numpy())
    np.add.at(total, (sd, tb), 1)
    return (wins / total).tolist()


def nba_naive(table, frame: pd.DataFrame) -> np.ndarray:
    t = np.asarray(table)
    sd = np.clip(frame.score_diff.to_numpy(), -25, 25).astype(int) + 25
    tb = np.clip(frame.time_remaining_sec.to_numpy() // 240, 0, 11).astype(int)
    return t[sd, tb]


def build_baselines() -> None:
    football = pd.read_parquet(ROOT / "data" / "football_live_rebuild" / "snapshots_train.parquet")
    nba = pd.read_parquet(ROOT / "data" / "nba_rebuild" / "nba_live_v4_train.parquet")
    for name, table, rows, desc in (
            (FOOTBALL["naive"], build_football_table(football), len(football),
             "P(away, draw, home) by goal difference (clipped +-3) x minute bucket"),
            (NBA["naive"], build_nba_table(nba), len(nba),
             "P(home win) by score difference (clipped +-25) x 240-second time-left bucket")):
        (BASELINES / name).write_text(json.dumps(
            {"description": desc, "training_rows": rows, "alpha": 1.0, "table": table}), encoding="utf-8")
        print(f"wrote {BASELINES / name} ({rows:,} training rows)")


# ── Reading served vectors ──────────────────────────────────────────────────

def served_vectors(db: Path, kind: str, version: str) -> pd.DataFrame:
    with closing(sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)) as c:
        rows = c.execute(
            "SELECT prediction_id, feature_values_json, fallback_flags_json, feature_schema_hash, "
            "captured_at FROM feature_provenance WHERE status='complete' AND snapshot_kind=? "
            "AND model_version=?", (kind, version)).fetchall()
    records = []
    for pid, values, flags, schema, captured in rows:
        rec = json.loads(values or "{}")
        rec.update(prediction_id=str(pid), schema_hash=schema, captured_at=captured,
                   fallback=bool({k for k, v in json.loads(flags or "{}").items() if v}))
        records.append(rec)
    return pd.DataFrame(records)


def football_outcomes(db: Path, vectors: pd.DataFrame) -> pd.Series:
    """Final result (H/D/A) per football prediction_id, matched to logged fixtures."""
    from espn_lineups import MIN_NAME_SCORE, team_score

    with closing(sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)) as c:
        fixtures = pd.read_sql_query(
            "SELECT league, home_team, away_team, kickoff_utc, actual_result FROM predictions "
            "WHERE actual_result IS NOT NULL", c)
    fixtures["day"] = pd.to_datetime(fixtures.kickoff_utc, utc=True, errors="coerce", format="mixed").dt.date
    out = {}
    for pid in vectors.prediction_id.unique():
        parts = pid.split(":")
        if len(parts) < 5:
            continue
        league, home, away, day = parts[1], parts[2], ":".join(parts[3:-1]), date.fromisoformat(parts[-1])
        pool = fixtures[(fixtures.league == league)
                        & fixtures.day.apply(lambda d: d is not None and abs((d - day).days) <= 1)]
        best, best_score = None, 0.0
        for f in pool.itertuples():
            score = min(team_score(home, f.home_team), team_score(away, f.away_team))
            if score > best_score:
                best, best_score = f.actual_result, score
        if best is not None and best_score >= MIN_NAME_SCORE:
            out[pid] = best
    return pd.Series(out, dtype=object)


def nba_outcomes(db: Path, vectors: pd.DataFrame) -> pd.Series:
    """1 if the home team won, per game id (official scoreboard result first)."""
    with closing(sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)) as c:
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        official = (pd.read_sql_query("SELECT game_id, home_score, away_score FROM nba_game_results", c)
                    if "nba_game_results" in tables else pd.DataFrame(columns=["game_id", "home_score", "away_score"]))
        logged = pd.read_sql_query(
            "SELECT game_id, home_score, away_score FROM predictions WHERE league='nba' "
            "AND home_score IS NOT NULL AND away_score IS NOT NULL", c)
    both = pd.concat([official, logged]).drop_duplicates("game_id", keep="first")
    both = both[both.home_score != both.away_score]
    return pd.Series((both.home_score > both.away_score).astype(int).to_numpy(),
                     index=both.game_id.astype(str))


# ── Served probabilities from stored vectors ────────────────────────────────

def football_probs(frame: pd.DataFrame) -> np.ndarray:
    """Served football v5 probabilities, computed exactly as the app does."""
    from model_contract import FOOTBALL_FEATURE_COLS
    from nn_numpy import NumpyMLP, softmax

    models = ROOT / "v4_backend" / "notebooks" / "v4_backend" / "models"
    net = NumpyMLP.load(models / "football_v5.npz")
    with (models / "scaler_v5.pkl").open("rb") as fh:
        scaler = pickle.load(fh)
    x = scaler.transform(frame[list(FOOTBALL_FEATURE_COLS)].to_numpy("float32")).astype("float32")
    p = softmax(net.logits(x), float(net.meta.get("temperature", 1.0)))
    return p[:, [2, 1, 0]]                                              # home, draw, away


def nba_probs(frame: pd.DataFrame) -> np.ndarray:
    """Served NBA v4 probabilities, computed exactly as the app does."""
    from nba_model import FEATURE_COLS, SCALER_PATH, WEIGHTS_PATH
    from nn_numpy import NumpyMLP, sigmoid

    net = NumpyMLP.load(WEIGHTS_PATH)
    with open(SCALER_PATH, "rb") as fh:
        scaler = pickle.load(fh)
    temp = float(net.meta.get("temperature", 1.0))
    x = scaler.transform(frame[FEATURE_COLS].to_numpy("float32")).astype("float32")
    return np.clip(sigmoid(net.logits(x)[:, 0] / temp), 0.001, 0.999)


def game_bootstrap_brier(loss_a: np.ndarray, loss_b: np.ndarray, games, reps=2000, seed=7) -> dict:
    diff = loss_a - loss_b
    codes, _ = pd.factorize(pd.Series(list(games)))
    sums, counts = np.bincount(codes, weights=diff), np.bincount(codes)
    rng = np.random.default_rng(seed)
    draws = [sums[p].sum() / counts[p].sum() for p in
             (rng.integers(0, len(sums), len(sums)) for _ in range(reps))]
    return {"mean": float(diff.mean()),
            "ci95": [float(np.percentile(draws, 2.5)), float(np.percentile(draws, 97.5))]}


# ── Per-model checks ────────────────────────────────────────────────────────

def _drift(db: Path, spec: dict, vectors: pd.DataFrame) -> dict:
    from monitor_feature_drift import monitor
    baseline = BASELINES / spec["drift_baseline"]
    if vectors.empty or not baseline.exists():
        return {"status": "blocked", "note": "no vectors" if vectors.empty else f"missing {baseline}"}
    schema = vectors.schema_hash.mode().iloc[0]
    report = monitor(db, baseline, snapshot_kind=spec["snapshot_kind"],
                     model_version=spec["model_version"], schema_hash=schema, min_vectors=200)
    return {"status": report["status"], "distinct_games": report["distinct_games"],
            "vectors": report["vectors"],
            "failing_features": sorted(k for k, v in report["features"].items() if v["status"] == "fail")}


def _verdict(spec: dict, games: int, served: dict, naive: dict, drift: dict, extra: list[str]) -> dict:
    if games < MIN_GAMES:
        return {"verdict": "insufficient_data", "failed": [],
                "note": f"{games} of {MIN_GAMES} settled games needed"}
    failed = list(extra)
    if served["brier"] > naive["brier"]:
        failed.append("brier_worse_than_naive_baseline")
    if served["ece"] > spec["ece_limit"]:
        failed.append(f"ece_above_{spec['ece_limit']}")
    if served["max_band_overconfidence_n30"] > BAND_LIMIT:
        failed.append("band_overconfident_over_5_points")
    if drift.get("status") == "fail":
        failed.append("drift_fail")
    return {"verdict": "rollback_criteria_met" if failed else "ok", "failed": failed}


def check_football(db: Path) -> dict:
    from evaluate_football_dc_priors import metrics
    spec = FOOTBALL
    vectors = served_vectors(db, spec["snapshot_kind"], spec["model_version"])
    report = {"model_version": spec["model_version"], "window_end": spec["window_end"],
              "vectors_served": int(len(vectors))}
    if vectors.empty:
        report.update(settled_games=0, **_verdict(spec, 0, {}, {}, {}, []))
        return report
    outcomes = football_outcomes(db, vectors)
    settled = vectors[vectors.prediction_id.isin(outcomes.index)].reset_index(drop=True)
    report["settled_games"] = int(settled.prediction_id.nunique())
    report["settled_vectors"] = int(len(settled))
    report["minute_estimated_vectors"] = int(settled.get("fallback", pd.Series(dtype=bool)).sum())
    drift = _drift(db, spec, vectors)
    report["drift"] = drift
    if settled.empty:
        report.update(_verdict(spec, 0, {}, {}, drift, []))
        return report
    results = list(outcomes.loc[settled.prediction_id])
    table = json.loads((BASELINES / spec["naive"]).read_text(encoding="utf-8"))["table"]
    p_model, p_naive = football_probs(settled), football_naive(table, settled)
    served, naive = metrics(p_model, results), metrics(p_naive, results)
    y = np.eye(3)[["HDA".index(r) for r in results]]
    report["served"] = {k: v for k, v in served.items() if k != "reliability"}
    report["naive_score_state"] = {k: v for k, v in naive.items() if k != "reliability"}
    report["served_minus_naive_brier"] = game_bootstrap_brier(
        ((p_model - y) ** 2).sum(1), ((p_naive - y) ** 2).sum(1), settled.prediction_id)
    report.update(_verdict(spec, report["settled_games"], served, naive, drift, []))
    return report


def check_nba(db: Path, now: datetime) -> dict:
    from evaluate_nba_elo_candidates import metrics
    spec = NBA
    vectors = served_vectors(db, spec["snapshot_kind"], spec["model_version"])
    report = {"model_version": spec["model_version"], "window_end": spec["window_end"],
              "vectors_served": int(len(vectors))}
    extra = []
    with closing(sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)) as c:
        try:
            last = c.execute("SELECT MAX(game_time_utc), COUNT(*) FROM nba_game_results").fetchone()
        except sqlite3.OperationalError:
            last = (None, 0)
    report["feature_elo_results"] = {"games": last[1], "latest": last[0]}
    if last[0]:
        age = now - datetime.fromisoformat(str(last[0]).replace("Z", "+00:00"))
        report["feature_elo_results"]["age_days"] = round(age.total_seconds() / 86400, 2)
        if age > timedelta(days=spec["elo_stale_days"]):
            extra.append("feature_elo_not_updating")
    else:
        extra.append("feature_elo_not_updating")
    if vectors.empty:
        report.update(settled_games=0, **_verdict(spec, 0, {}, {}, {}, extra))
        report["stale_elo_flag"] = "feature_elo_not_updating" in extra
        return report
    outcomes = nba_outcomes(db, vectors)
    settled = vectors[vectors.prediction_id.isin(outcomes.index)].reset_index(drop=True)
    report["settled_games"] = int(settled.prediction_id.nunique())
    report["settled_vectors"] = int(len(settled))
    report["fallback_vectors"] = int(settled.fallback.sum()) if not settled.empty else 0
    drift = _drift(db, spec, vectors)
    report["drift"] = drift
    if settled.empty:
        report.update(_verdict(spec, 0, {}, {}, drift, extra))
        return report
    y = outcomes.loc[settled.prediction_id].to_numpy()
    table = json.loads((BASELINES / spec["naive"]).read_text(encoding="utf-8"))["table"]
    p_model, p_naive = nba_probs(settled), nba_naive(table, settled)
    served, naive = metrics(p_model, y), metrics(p_naive, y)
    report["served"] = {k: v for k, v in served.items() if k != "reliability"}
    report["naive_score_time"] = {k: v for k, v in naive.items() if k != "reliability"}
    report["served_minus_naive_brier"] = game_bootstrap_brier(
        (p_model - y) ** 2, (p_naive - y) ** 2, settled.prediction_id)
    report.update(_verdict(spec, report["settled_games"], served, naive, drift, extra))
    return report


def check_lineup_v2(db: Path) -> dict:
    """Finished matches with a v2 lineup adjustment: its log loss and Brier
    against the pre-match forecast of the same matches. Rollback criterion:
    the 95 % match-bootstrap interval of (v2 - pre-match) Brier lies wholly
    above zero, i.e. v2 is clearly worse than not adjusting."""
    spec = LINEUP_V2
    report = {"model_version": spec["model_version"], "window_end": spec["window_end"]}
    with closing(sqlite3.connect(f"file:{db.resolve().as_posix()}?mode=ro", uri=True)) as c:
        try:
            rows = c.execute(
                """SELECT p.match_id, p.pre_dc_home, p.pre_dc_draw, p.pre_dc_away,
                          p.adj_home, p.adj_draw, p.adj_away, p.actual_result
                   FROM predictions p
                   JOIN feature_provenance f
                     ON f.prediction_id = p.match_id AND f.snapshot_kind = ? AND f.model_version = ?
                   WHERE p.actual_result IN ('H', 'D', 'A') AND p.adj_home IS NOT NULL
                     AND p.pre_dc_home IS NOT NULL""",
                (spec["snapshot_kind"], spec["model_version"])).fetchall()
        except sqlite3.OperationalError:
            rows = []
    rows = list({r[0]: r for r in rows}.values())
    report["settled_games"] = len(rows)
    if len(rows) < MIN_GAMES:
        report.update(verdict="insufficient_data", failed=[],
                      note=f"{len(rows)} of {MIN_GAMES} settled games needed")
        return report
    pre = np.array([r[1:4] for r in rows], dtype=float)
    adj = np.array([r[4:7] for r in rows], dtype=float)
    pre, adj = pre / pre.sum(1, keepdims=True), adj / adj.sum(1, keepdims=True)
    y = np.eye(3)[["HDA".index(r[7]) for r in rows]]
    brier_pre, brier_adj = ((pre - y) ** 2).sum(1), ((adj - y) ** 2).sum(1)
    ll_pre = -np.log(np.clip((pre * y).sum(1), 1e-6, 1))
    ll_adj = -np.log(np.clip((adj * y).sum(1), 1e-6, 1))
    report["pre_match"] = {"brier": float(brier_pre.mean()), "log_loss": float(ll_pre.mean())}
    report["lineup_v2"] = {"brier": float(brier_adj.mean()), "log_loss": float(ll_adj.mean())}
    diff = game_bootstrap_brier(brier_adj, brier_pre, [r[0] for r in rows])
    report["v2_minus_pre_brier"] = diff
    failed = ["brier_clearly_worse_than_pre_match"] if diff["ci95"][0] > 0 else []
    report.update(verdict="rollback_criteria_met" if failed else "ok", failed=failed)
    return report


def markdown(report: dict) -> str:
    lines = [f"# Promotion monitoring ({report['generated_at'][:16]} UTC)", ""]
    for key, title in (("football", "Football live v5"), ("nba", "NBA live v4")):
        r = report[key]
        lines += [f"## {title} — **{r['verdict']}**", "",
                  f"- Window ends {r['window_end']}; vectors served {r['vectors_served']}, "
                  f"settled games {r.get('settled_games', 0)} (need {MIN_GAMES})."]
        if r.get("failed"):
            lines.append(f"- Failed: {', '.join(r['failed'])}")
        if "served" in r:
            naive = r.get("naive_score_state") or r.get("naive_score_time")
            ci = r["served_minus_naive_brier"]
            lines.append(f"- Brier {r['served']['brier']:.4f} vs naive {naive['brier']:.4f} "
                         f"(diff {ci['mean']:+.4f}, 95 % CI {ci['ci95'][0]:+.4f} to {ci['ci95'][1]:+.4f}); "
                         f"ECE {r['served']['ece']:.3f}; worst band {r['served']['max_band_overconfidence_n30']:+.3f}")
        if "drift" in r:
            lines.append(f"- Drift: {r['drift'].get('status')} "
                         f"({r['drift'].get('distinct_games', 0)} games)")
        if "feature_elo_results" in r:
            fe = r["feature_elo_results"]
            lines.append(f"- Feature Elo results: {fe['games']} games, latest {fe['latest']}")
        lines.append("")
    if "lineup_v2" in report:
        r = report["lineup_v2"]
        lines += [f"## Lineup adjustment v2 — **{r['verdict']}**", "",
                  f"- Window ends {r['window_end']}; settled games {r.get('settled_games', 0)} (need {MIN_GAMES})."]
        if r.get("failed"):
            lines.append(f"- Failed: {', '.join(r['failed'])}")
        if "v2_minus_pre_brier" in r:
            ci = r["v2_minus_pre_brier"]
            lines.append(f"- Brier v2 {r['lineup_v2']['brier']:.4f} vs pre-match {r['pre_match']['brier']:.4f} "
                         f"(diff {ci['mean']:+.4f}, 95 % CI {ci['ci95'][0]:+.4f} to {ci['ci95'][1]:+.4f}); "
                         f"log loss {r['lineup_v2']['log_loss']:.4f} vs {r['pre_match']['log_loss']:.4f}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build-baselines", action="store_true")
    ap.add_argument("--out-dir", type=Path, default=BACKUPS / "monitoring")
    args = ap.parse_args()
    if args.build_baselines:
        build_baselines()
        return 0
    now = datetime.now(timezone.utc)
    report = {"generated_at": now.isoformat(),
              "football": check_football(Path(football_db_path())),
              "nba": check_nba(Path(nba_db_path()), now),
              "lineup_v2": check_lineup_v2(Path(football_db_path()))}
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"promotion-monitor-{now:%Y%m%d-%H%M}"
    (args.out_dir / f"{stem}.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (args.out_dir / f"{stem}.md").write_text(markdown(report), encoding="utf-8")
    print(markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
