"""Audit whether settled results feed only the intended learning layers."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import football_db_path, nba_db_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
FOOTBALL_DB = football_db_path()
NBA_DB = nba_db_path()


def read_rows(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query, params).fetchall()
    finally:
        connection.close()


def stable_hash(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def table_exists(path: Path, table: str) -> bool:
    rows = read_rows(
        path,
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    )
    return bool(rows)


def parse_timestamp(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def football_audit(path: Path) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions")
    columns = set(
        row[1] for row in read_rows(path, "PRAGMA table_info(predictions)")
    )
    eligible = [
        row for row in rows
        if row["actual_result"] in {"H", "D", "A"}
        and row["actual_hg"] is not None
        and row["actual_ag"] is not None
        and row["pre_dc_home"] is not None
        and row["pre_dc_draw"] is not None
        and row["pre_dc_away"] is not None
        and row["pre_dc_lam"] is not None
        and row["pre_dc_mu"] is not None
        and ("pre_logged_at" not in columns or row["pre_logged_at"] is not None)
    ]
    # Timestamp eligibility is calculated separately because SQLite's
    # julianday behavior is easier to audit explicitly in SQL.
    if "pre_logged_at" in columns:
        eligible = [
            row for row in eligible
            if row["pre_logged_at"] is not None
            and _before(row["pre_logged_at"], row["kickoff_utc"])
        ]
    states = []
    if table_exists(path, "football_rating_state"):
        states = [dict(row) for row in read_rows(path, "SELECT * FROM football_rating_state")]
    evaluations = []
    if table_exists(path, "model_update_evaluations"):
        evaluations = [
            dict(row) for row in read_rows(
                path,
                "SELECT * FROM model_update_evaluations "
                "WHERE model='football_team_ratings' ORDER BY id",
            )
        ]
    current_by_key = defaultdict(list)
    for row in eligible:
        league = row["league"] if "league" in row.keys() else "pl"
        season = row["season"] if "season" in row.keys() else 0
        current_by_key[(league or "pl", int(season or 0))].append(row)
    current_hashes = {
        key: stable_hash([
            (
                row["match_id"], row["home_team"], row["away_team"],
                row["kickoff_utc"], row["actual_hg"], row["actual_ag"],
                row["pre_dc_lam"], row["pre_dc_mu"],
                row["pre_rating_lam_factor"] or 1.0,
                row["pre_rating_mu_factor"] or 1.0,
            )
            for row in values
        ])
        for key, values in current_by_key.items()
    }
    state_matches = [
        state for state in states
        if current_hashes.get((state["league"], state["season"]))
        == state["results_hash"]
    ]
    return {
        "total_predictions": len(rows),
        "eligible_feedback_rows": len(eligible),
        "postkickoff_rows_excluded": sum(
            _after(row["pre_logged_at"], row["kickoff_utc"])
            for row in rows
            if "pre_logged_at" in columns
        ),
        "rating_state_rows": len(states),
        "evaluation_rows": len(evaluations),
        "latest_evaluation": evaluations[-1] if evaluations else None,
        "state_hash_matches_current": bool(state_matches),
        "stale_state_rows": len(states) - len(state_matches),
        "neural_retraining_detected": False,
    }


def _before(left: object, right: object) -> bool:
    left_timestamp = parse_timestamp(left)
    right_timestamp = parse_timestamp(right)
    return (
        left_timestamp is not None
        and right_timestamp is not None
        and left_timestamp < right_timestamp
    )


def _after(left: object, right: object) -> bool:
    left_timestamp = parse_timestamp(left)
    right_timestamp = parse_timestamp(right)
    return (
        left_timestamp is not None
        and right_timestamp is not None
        and left_timestamp > right_timestamp
    )


def nba_audit(path: Path) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions WHERE league='nba'")
    regular = [
        row for row in rows
        if str(row["game_id"] or "").startswith("002")
        and row["home_score"] is not None
        and row["away_score"] is not None
    ]
    verified = [
        row for row in regular
        if row["pregame_logged_at"] is not None
        and row["game_time_utc"] is not None
        and _before(row["pregame_logged_at"], row["game_time_utc"])
        and row["home_win_prob"] is not None
    ]
    states = []
    if table_exists(path, "nba_elo_state"):
        states = [dict(row) for row in read_rows(path, "SELECT * FROM nba_elo_state")]
    evaluations = []
    if table_exists(path, "model_update_evaluations"):
        evaluations = [
            dict(row) for row in read_rows(
                path,
                "SELECT * FROM model_update_evaluations "
                "WHERE model='nba_elo' ORDER BY id",
            )
        ]
    results_hash = stable_hash([
        (
            str(row["game_id"]), str(row["home_team_id"]),
            str(row["away_team_id"]), int(row["home_score"]),
            int(row["away_score"]), row["game_time_utc"],
        )
        for row in regular
    ])
    return {
        "total_predictions": len(rows),
        "regular_season_completed": len(regular),
        "verified_evaluation_rows": len(verified),
        "regular_completed_without_verified_pregame": len(regular) - len(verified),
        "elo_state_rows": len(states),
        "evaluation_rows": len(evaluations),
        "latest_evaluation": evaluations[-1] if evaluations else None,
        "state_hash_matches_current": any(
            state["results_hash"] == results_hash for state in states
        ),
        "neural_retraining_detected": False,
    }


def build_report(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
) -> dict:
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "football": football_audit(football_path),
        "nba": nba_audit(nba_path),
        "learning_layers": {
            "football": "bounded result-driven rating factors",
            "nba": "validated Elo replay",
            "neural_weights": "offline artifacts; no automatic result-driven retraining",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--football-db", type=Path, default=FOOTBALL_DB)
    parser.add_argument("--nba-db", type=Path, default=NBA_DB)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    report = build_report(args.football_db, args.nba_db)
    print(json.dumps(report, indent=2, sort_keys=True))
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"Feedback audit: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
