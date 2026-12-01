"""Rebuild the NBA live-model training features from Kaggle play-by-play (plan WS5).

The original training code is not in the repository. The row rule was
recovered from the data: one row per play-by-play action carrying a score,
which reproduces the recorded 2022-23 fold size (171,070) exactly. That rule
differs from the live app's walker (see ``walk_training_rule``); pass
``--walker serving`` to build the serving-rule rows for skew comparison.
Elo features come from a separate chronological replay (``--stage elo``).

Stages
------
features   Walk every game of the requested seasons and write one Parquet file
           of Elo-free snapshot rows plus the home-win label.
elo        Replay Elo from the earliest season over a parameter grid, join the
           pre-game ratings to the rows, and compare the result with the
           scaler_v3 fingerprint (row counts, fold sizes, per-feature mean/std)
           and with elo_ratings_v3.json. Writes a JSON report.

Read-only on the source databases. Nothing here touches the live app.

Example:
    python v4_web/scripts/rebuild_nba_training_features.py --stage features
    python v4_web/scripts/rebuild_nba_training_features.py --stage elo
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import pickle
import sqlite3
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
ROOT = WEB_ROOT.parent
sys.path.insert(0, str(WEB_ROOT))

PBP_DB = WEB_ROOT / "nba" / "sql" / "nba_stats_pbp.sqlite"
STATS_DB = WEB_ROOT / "nba" / "sql" / "nba_stats.sqlite"
MODEL_DIR = WEB_ROOT / "nba" / "model"
OUT_DIR = ROOT / "data" / "nba_rebuild"
FEATURES_FILE = OUT_DIR / "nba_snapshot_rows_v57.parquet"

TRAIN_SEASONS = ("2018-19", "2019-20", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25")
FOLD_TESTS = {"2022-23": 171_070, "2023-24": 167_957, "2024-25": 166_954}
SCALER_ROWS = 962_871
ELO_START = 1500.0


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro&immutable=1", uri=True)


def season_code(season: str) -> str:
    """'2018-19' -> '18' (game ids are 00<type><yy><nnnnn>)."""
    return season[2:4]


def season_of(game_id: str) -> str:
    yy = int(game_id[3:5])
    start = 1900 + yy if yy >= 46 else 2000 + yy
    return f"{start}-{str(start + 1)[2:]}"


# ── Stage 1: features ────────────────────────────────────────────────────────

def _games_for_season(season: str, include_play_in: bool) -> pd.DataFrame:
    prefixes = ["002", "004"] + (["005"] if include_play_in else [])
    yy = season_code(season)
    with _ro(STATS_DB) as connection:
        frame = pd.read_sql_query(
            "SELECT game_id, game_date, team_id_home, team_id_away, pts_home, pts_away "
            "FROM games_index WHERE " + " OR ".join(
                f"game_id LIKE '{p}{yy}%'" for p in prefixes
            ),
            connection,
        )
    return frame.drop_duplicates("game_id")


def walk_training_rule(actions: list[dict], home_team_id: int) -> list[dict]:
    """Recovered Phase 1 training rule (verified against scaler_v3 / fold sizes).

    - one row per action that carries a score (scoring plays *and* other
      score-bearing events such as period start/end markers);
    - lead_changes_norm divides by the number of such rows;
    - possession is set on every such row: 1 if the action's team is home,
      else 0 (team-less events therefore count as 0);
    - team fouls reset each period and count every "Foul" event.

    This differs from the serving walker (``nba_api_client._walk_pbp``),
    which emits on score changes only, divides by scoring plays and keeps the
    last scorer through team-less events: a train/serve skew recorded in WS5.
    """
    from nba_api_client import _parse_clock, _time_remaining

    home_fouls = away_fouls = 0
    prev_period = None
    possession = 0.5
    lead_changes = 0
    prev_leader = 0
    score_rows = 0
    rows = []
    for action in actions:
        period = int(action.get("period") or 1)
        team = action.get("teamId")
        if period != prev_period:
            home_fouls = away_fouls = 0
            prev_period = period
        if str(action.get("actionType", "")).lower() == "foul":
            if team == home_team_id:
                home_fouls += 1
            elif team:
                away_fouls += 1
        score_home, score_away = action.get("scoreHome"), action.get("scoreAway")
        if score_home is None or score_away is None or pd.isna(score_home):
            continue
        home, away = int(score_home), int(score_away)
        score_rows += 1
        possession = 1.0 if team == home_team_id else 0.0
        leader = 1 if home > away else (-1 if home < away else 0)
        if leader != 0 and leader != prev_leader and prev_leader != 0:
            lead_changes += 1
        prev_leader = leader
        clock_sec = _parse_clock(str(action.get("clock", "")))
        period_len = 300.0 if period >= 5 else 720.0
        rows.append({
            "score_diff": home - away,
            "time_remaining_sec": _time_remaining(period, clock_sec),
            "quarter": period,
            "quarter_time_elapsed_pct": 1.0 - min(clock_sec / period_len, 1.0),
            "is_overtime": int(period >= 5),
            "lead_changes_norm": lead_changes / max(score_rows, 1),
            "possession": possession,
            "home_in_bonus": int(away_fouls >= 5),
            "away_in_bonus": int(home_fouls >= 5),
        })
    return rows


def walk_serving_rule(actions: list[dict], home_team_id: int) -> list[dict]:
    """Rows as the live app's walker would produce them (for skew comparison)."""
    from nba_api_client import _time_remaining, _walk_pbp

    rows = []
    for state in _walk_pbp(actions, home_team_id):
        period = state["period"]
        period_len = 300.0 if period >= 5 else 720.0
        rows.append({
            "score_diff": state["home_score"] - state["away_score"],
            "time_remaining_sec": _time_remaining(period, state["clock_sec"]),
            "quarter": period,
            "quarter_time_elapsed_pct": 1.0 - min(state["clock_sec"] / period_len, 1.0),
            "is_overtime": int(period >= 5),
            "lead_changes_norm": state["lead_changes_norm"],
            "possession": state["possession"],
            "home_in_bonus": state["home_in_bonus"],
            "away_in_bonus": state["away_in_bonus"],
        })
    return rows


WALKERS = {"training": walk_training_rule, "serving": walk_serving_rule}


def build_season(season: str, include_play_in: bool = False,
                 walker: str = "training") -> pd.DataFrame:
    games = _games_for_season(season, include_play_in)
    meta = games.set_index("game_id")
    yy = season_code(season)
    query = (
        "SELECT game_id, action_number, action_type, subtype, description, team_id, "
        "period, clock, score_home, score_away FROM play_by_play "
        "WHERE game_id >= ? AND game_id < ? ORDER BY game_id, action_number"
    )
    out = []
    missing_pbp = 0
    with _ro(PBP_DB) as connection:
        for prefix in ("002", "004") + (("005",) if include_play_in else ()):
            low, high = f"{prefix}{yy}00000", f"{prefix}{yy}99999~"
            frame = pd.read_sql_query(query, connection, params=(low, high))
            for game_id, group in frame.groupby("game_id", sort=False):
                if game_id not in meta.index:
                    continue
                info = meta.loc[game_id]
                actions = [
                    {
                        "actionType": r.action_type or "",
                        "subType": r.subtype or "",
                        "description": r.description or "",
                        "teamId": int(r.team_id) if r.team_id else None,
                        "period": r.period,
                        "clock": r.clock or "",
                        "scoreHome": None if pd.isna(r.score_home) else r.score_home,
                        "scoreAway": None if pd.isna(r.score_away) else r.score_away,
                    }
                    for r in group.itertuples(index=False)
                ]
                rows = WALKERS[walker](actions, int(info.team_id_home))
                for row in rows:
                    row.update(
                        game_id=game_id,
                        season=season,
                        game_date=str(info.game_date)[:10],
                        is_playoffs=int(game_id.startswith("004")),
                        is_play_in=int(game_id.startswith("005")),
                        home_team_id=int(info.team_id_home),
                        away_team_id=int(info.team_id_away),
                        home_team_won=int(info.pts_home > info.pts_away),
                    )
                out.extend(rows)
    found = {row["game_id"] for row in out}
    missing_pbp = len(set(meta.index) - found)
    print(f"[features] {season}: {len(found)} games, {len(out)} rows, "
          f"{missing_pbp} games without play-by-play", flush=True)
    return pd.DataFrame(out)


def stage_features(include_play_in: bool, workers: int, walker: str) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    n = len(TRAIN_SEASONS)
    with ProcessPoolExecutor(max_workers=workers) as pool:
        frames = list(pool.map(build_season, TRAIN_SEASONS, [include_play_in] * n, [walker] * n))
    data = pd.concat(frames, ignore_index=True)
    target = FEATURES_FILE if walker == "training" else FEATURES_FILE.with_name(
        FEATURES_FILE.stem + f"_{walker}.parquet")
    data.to_parquet(target, index=False)
    print(f"[features] wrote {len(data):,} rows to {target}")


# ── Stage 2: Elo replay and fingerprint comparison ──────────────────────────

def load_results() -> pd.DataFrame:
    with _ro(STATS_DB) as connection:
        games = pd.read_sql_query(
            "SELECT game_id, game_date, team_id_home, team_id_away, pts_home, pts_away "
            "FROM games_index WHERE game_id LIKE '002%' OR game_id LIKE '004%' "
            "OR game_id LIKE '005%'",
            connection,
        ).drop_duplicates("game_id")
    games["season"] = games["game_id"].map(season_of)
    games["start_year"] = games["season"].str[:4].astype(int)
    return games.sort_values(["game_date", "game_id"]).reset_index(drop=True)


def replay_elo(games: pd.DataFrame, k: float, hca: float, carry: float, mov: bool):
    """Pre-game ratings for every game; season start regresses toward 1500."""
    ratings: dict[int, float] = {}
    season = None
    pre_home = np.empty(len(games))
    pre_away = np.empty(len(games))
    for i, g in enumerate(games.itertuples(index=False)):
        if g.season != season:
            season = g.season
            ratings = {t: ELO_START + carry * (r - ELO_START) for t, r in ratings.items()}
        h = ratings.get(g.team_id_home, ELO_START)
        a = ratings.get(g.team_id_away, ELO_START)
        pre_home[i], pre_away[i] = h, a
        expected = 1.0 / (1.0 + 10 ** ((a - (h + hca)) / 400.0))
        won = 1.0 if g.pts_home > g.pts_away else 0.0
        step = k
        if mov:
            margin = abs(g.pts_home - g.pts_away)
            diff = (h + hca - a) if won else (a - h - hca)
            step = k * ((margin + 3) ** 0.8) / (7.5 + 0.006 * diff)
        delta = step * (won - expected)
        ratings[g.team_id_home] = h + delta
        ratings[g.team_id_away] = a - delta
    return pre_home, pre_away, ratings


def _feature_frame(rows: pd.DataFrame, home: pd.Series, away: pd.Series) -> pd.DataFrame:
    from scipy.special import expit

    frame = rows.copy()
    frame["home_elo"] = home.to_numpy()
    frame["away_elo"] = away.to_numpy()
    frame["elo_diff"] = frame["home_elo"] - frame["away_elo"]
    frame["home_avail_delta"] = 0.0
    frame["away_avail_delta"] = 0.0
    frame["elo_prior_weight"] = (
        expit(frame["time_remaining_sec"] / 2880.0)
        * expit(1.0 / (frame["score_diff"].abs() + 1.0))
    )
    return frame


def compare_to_scaler(frame: pd.DataFrame, scaler, feature_cols) -> dict:
    report = {}
    for name, mean, scale in zip(feature_cols, scaler.mean_, scaler.scale_):
        values = frame[name].astype(float)
        d_mean = float(values.mean() - mean)
        std = float(values.std(ddof=0))
        constant = scale == 1.0 and abs(mean) < 1e-12
        report[name] = {
            "rebuilt_mean": float(values.mean()),
            "scaler_mean": float(mean),
            "rebuilt_std": std,
            "scaler_std": float(scale),
            "mean_ok": abs(d_mean) <= 0.05 * float(scale),
            "std_ok": constant and std < 1e-12 or abs(std - scale) <= 0.05 * float(scale),
        }
    return report


def stage_elo() -> None:
    from nba_model import FEATURE_COLS

    rows = pd.read_parquet(FEATURES_FILE)
    scaler = pickle.load((MODEL_DIR / "scaler_v3.pkl").open("rb"))
    target_elo = {int(k): float(v) for k, v in json.loads(
        (MODEL_DIR / "elo_ratings_v3.json").read_text(encoding="utf-8")).items()}
    # The v3 artifacts were trained through 2024-25: stop the replay there so
    # the end state is comparable with elo_ratings_v3.json.
    games = load_results()
    games = games[games["start_year"] <= 2024].reset_index(drop=True)

    season_rows = rows.groupby("season").size().to_dict()
    folds = {
        season: {"rebuilt": int(season_rows.get(season, 0)), "recorded": recorded,
                 "within_0_5pct": abs(season_rows.get(season, 0) - recorded) <= 0.005 * recorded}
        for season, recorded in FOLD_TESTS.items()
    }
    # Which season subset matches the scaler's row count?
    subsets = {}
    for n in range(1, len(TRAIN_SEASONS) + 1):
        for combo in itertools.combinations(TRAIN_SEASONS, n):
            if list(combo) != sorted(combo):
                continue
            total = sum(season_rows.get(s, 0) for s in combo)
            subsets[",".join(combo)] = total
    closest = sorted(subsets.items(), key=lambda kv: abs(kv[1] - SCALER_ROWS))[:5]
    subset_seasons = closest[0][0].split(",")
    subset_rows = rows[rows["season"].isin(subset_seasons)]

    grid = []
    for k, hca, carry, mov in itertools.product(
        (10, 15, 20, 25, 30), (0, 50, 100), (0.5, 0.6, 0.67, 0.75, 0.8, 0.9, 1.0), (False, True)
    ):
        pre_home, pre_away, final = replay_elo(games, k, hca, carry, mov)
        lookup = pd.DataFrame({"game_id": games["game_id"], "h": pre_home, "a": pre_away})
        joined = subset_rows[["game_id"]].merge(lookup, on="game_id", how="left")
        shared = [t for t in target_elo if t in final]
        rmse = math.sqrt(np.mean([(final[t] - target_elo[t]) ** 2 for t in shared]))
        corr = float(np.corrcoef([final[t] for t in shared],
                                 [target_elo[t] for t in shared])[0, 1])
        grid.append({
            "k": k, "hca": hca, "carry": carry, "mov": mov,
            "final_rmse_vs_elo_v3": rmse,
            "final_corr_vs_elo_v3": corr,
            "final_std": float(np.std([final[t] for t in shared])),
            "row_home_elo_mean": float(joined["h"].mean()),
            "row_home_elo_std": float(joined["h"].std(ddof=0)),
            "row_elo_diff_std": float((joined["h"] - joined["a"]).std(ddof=0)),
        })
    target_std = float(scaler.scale_[FEATURE_COLS.index("home_elo")])
    target_diff_std = float(scaler.scale_[FEATURE_COLS.index("elo_diff")])
    for item in grid:
        item["fingerprint_distance"] = (
            abs(item["row_home_elo_std"] - target_std) / target_std
            + abs(item["row_elo_diff_std"] - target_diff_std) / target_diff_std
        )
    best = min(grid, key=lambda g: g["fingerprint_distance"])

    pre_home, pre_away, _ = replay_elo(games, best["k"], best["hca"], best["carry"], best["mov"])
    lookup = pd.DataFrame({"game_id": games["game_id"], "h": pre_home, "a": pre_away})
    joined = rows.merge(lookup, on="game_id", how="left")
    frame = _feature_frame(joined, joined["h"], joined["a"])
    subset = frame[frame["season"].isin(subset_seasons)]
    features = compare_to_scaler(subset, scaler, FEATURE_COLS)

    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                            cwd=ROOT).stdout.strip()
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "code_commit": commit,
        "source": "kaggle chevronronson/nba-stats-dataset v57",
        "features_file": str(FEATURES_FILE),
        "features_sha256": hashlib.sha256(FEATURES_FILE.read_bytes()).hexdigest(),
        "rows_total": int(len(rows)),
        "games_total": int(rows["game_id"].nunique()),
        "rows_by_season": {k: int(v) for k, v in season_rows.items()},
        "fold_test_rows": folds,
        "scaler_rows": SCALER_ROWS,
        "closest_season_subsets": closest,
        "elo_grid_best": best,
        "elo_grid_top10": sorted(grid, key=lambda g: g["fingerprint_distance"])[:10],
        "elo_grid_closest_end_state": sorted(grid, key=lambda g: g["final_rmse_vs_elo_v3"])[:5],
        "elo_v3_file_std": float(np.std(list(target_elo.values()))),
        "features_vs_scaler_on_closest_subset": features,
        "all_features_within_tolerance": all(
            v["mean_ok"] and v["std_ok"] for v in features.values()
        ),
    }
    out = OUT_DIR / "nba_rebuild_fingerprint_report.json"
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: report[k] for k in (
        "rows_total", "games_total", "rows_by_season", "fold_test_rows",
        "closest_season_subsets", "elo_grid_best", "all_features_within_tolerance")},
        indent=2, default=str))
    print(f"[elo] report: {out}")


TRAINING_FILE = OUT_DIR / "nba_training_features_v57.parquet"
MANIFEST_FILE = OUT_DIR / "nba_training_manifest_v57.json"


def stage_export() -> None:
    """Write the 16-feature training table and its dataset manifest (WS5 step 5).

    Uses the Elo settings that best reproduced the scaler fingerprint in the
    last ``--stage elo`` report.
    """
    from nba_model import FEATURE_COLS

    report = json.loads((OUT_DIR / "nba_rebuild_fingerprint_report.json").read_text(encoding="utf-8"))
    best = report["elo_grid_best"]
    rows = pd.read_parquet(FEATURES_FILE)
    games = load_results()
    games = games[games["start_year"] <= 2024].reset_index(drop=True)
    pre_home, pre_away, _ = replay_elo(games, best["k"], best["hca"], best["carry"], best["mov"])
    lookup = pd.DataFrame({"game_id": games["game_id"], "h": pre_home, "a": pre_away})
    joined = rows.merge(lookup, on="game_id", how="left")
    if joined["h"].isna().any():
        raise RuntimeError("Some rows have no Elo replay entry")
    frame = _feature_frame(joined, joined["h"], joined["a"])
    columns = ["game_id", "season", "game_date", "is_play_in", "home_team_id",
               "away_team_id", *FEATURE_COLS, "home_team_won"]
    frame[columns].to_parquet(TRAINING_FILE, index=False)

    def sha(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(8 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()

    manifest = {
        "dataset": "nba-live-training-features-rebuild",
        "version": "v57-rebuild-1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "code_commit": report["code_commit"],
        "script": "v4_web/scripts/rebuild_nba_training_features.py",
        "source": {
            "kaggle": "chevronronson/nba-stats-dataset",
            "version": 57,
            "licence": "CC0",
            "nba_stats_pbp.sqlite_sha256": sha(PBP_DB),
            "nba_stats.sqlite_sha256": sha(STATS_DB),
        },
        "row_rule": "one row per play-by-play action carrying a score (walk_training_rule)",
        "game_types": "regular season (002) and playoffs (004); play-in excluded",
        "label": "home_team_won from games_index points",
        "elo": {
            "replay_from": "1996-97, games_index regular season, play-in and playoffs",
            "k": best["k"], "home_advantage_in_update": best["hca"],
            "season_carry": best["carry"], "margin_of_victory": best["mov"],
            "end_state_rmse_vs_elo_ratings_v3": best["final_rmse_vs_elo_v3"],
            "end_state_corr_vs_elo_ratings_v3": best["final_corr_vs_elo_v3"],
        },
        "seasons": list(TRAIN_SEASONS),
        "rows_by_season": report["rows_by_season"],
        "games_total": report["games_total"],
        "rows_total": int(len(frame)),
        "splits": {
            "scaler_v3_fit": {"seasons": TRAIN_SEASONS[:6], "rows": int(frame["season"].isin(TRAIN_SEASONS[:6]).sum()),
                              "recorded_rows": SCALER_ROWS},
            "walk_forward_tests": report["fold_test_rows"],
        },
        "fingerprint": {
            "all_features_within_tolerance": report["all_features_within_tolerance"],
            "tolerance": "|mean diff| <= 0.05 x scale; |std diff| <= 5%",
        },
        "files": {TRAINING_FILE.name: sha(TRAINING_FILE)},
        "known_train_serve_differences": [
            "Serving walker emits on score changes only; training emits on every score-bearing action.",
            "lead_changes_norm: serving divides by scoring plays, training by score-bearing actions.",
            "possession: training sets 0 on team-less score-bearing events; serving keeps the last scorer.",
            "Elo: training uses season-regressed replay ratings; serving uses elo_ratings_v3 (unregressed since 2024-25).",
            "is_playoffs: serving always supplies 0.",
            "home_avail_delta / away_avail_delta: constant 0 in training and serving.",
        ],
    }
    MANIFEST_FILE.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[export] {len(frame):,} rows -> {TRAINING_FILE}")
    print(f"[export] manifest -> {MANIFEST_FILE}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--stage", choices=("features", "elo", "export"), required=True)
    parser.add_argument("--include-play-in", action="store_true")
    parser.add_argument("--workers", type=int, default=len(TRAIN_SEASONS))
    parser.add_argument("--walker", choices=tuple(WALKERS), default="training")
    args = parser.parse_args()
    if args.stage == "features":
        stage_features(args.include_play_in, args.workers, args.walker)
    elif args.stage == "elo":
        stage_elo()
    else:
        stage_export()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
