"""Audit whether completed football and NBA predictions are settled correctly.

This command is read-only:

    python v4_web/scripts/audit_prediction_results.py
    python v4_web/scripts/audit_prediction_results.py --json-out report.json

It reports settlement gaps and timestamp anomalies. It does not repair rows or
call external providers.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import football_db_path, nba_db_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
FOOTBALL_DB = football_db_path()
NBA_DB = nba_db_path()


def parse_timestamp(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    return (
        parsed.replace(tzinfo=timezone.utc)
        if parsed.tzinfo is None
        else parsed.astimezone(timezone.utc)
    )


def read_rows(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query, params).fetchall()
    finally:
        connection.close()


def duplicate_count(rows: list[sqlite3.Row], keys: tuple[str, ...]) -> int:
    seen: set[tuple[object, ...]] = set()
    duplicates = 0
    for row in rows:
        key = tuple(row[key_name] for key_name in keys)
        if key in seen:
            duplicates += 1
        else:
            seen.add(key)
    return duplicates


def add_example(examples: dict[str, list[dict]], key: str, value: dict) -> None:
    if len(examples[key]) < 20:
        examples[key].append(value)


def row_value(row: sqlite3.Row, key: str, default=None):
    return row[key] if key in row.keys() else default


def audit_football(path: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    rows = read_rows(path, "SELECT * FROM predictions ORDER BY kickoff_utc")
    cutoff = now - timedelta(hours=48)
    report = {
        "database": str(path),
        "total_predictions": len(rows),
        "with_final_scores": 0,
        "with_actual_result": 0,
        "settled_scores_missing_result": 0,
        "result_missing_scores": 0,
        "partial_scores": 0,
        "invalid_actual_result": 0,
        "settled_missing_timestamp": 0,
        "settled_missing_correctness": 0,
        "prediction_after_kickoff": 0,
        "stale_unsettled": 0,
        "duplicate_logical_fixtures": duplicate_count(
            rows, ("home_team", "away_team", "kickoff_utc")
        ),
        "examples": {
            "settled_scores_missing_result": [],
            "result_missing_scores": [],
            "prediction_after_kickoff": [],
            "stale_unsettled": [],
        },
    }
    for row in rows:
        home_score = row["actual_hg"]
        away_score = row["actual_ag"]
        has_home = home_score is not None
        has_away = away_score is not None
        has_scores = has_home and has_away
        has_result = row["actual_result"] is not None
        report["with_final_scores"] += int(has_scores)
        report["with_actual_result"] += int(has_result)
        report["partial_scores"] += int(has_home != has_away)
        report["settled_scores_missing_result"] += int(has_scores and not has_result)
        report["result_missing_scores"] += int(has_result and not has_scores)
        summary = {
            "match_id": row_value(row, "match_id"),
            "home_team": row_value(row, "home_team"),
            "away_team": row_value(row, "away_team"),
            "kickoff_utc": row_value(row, "kickoff_utc"),
        }
        if has_scores and not has_result:
            add_example(report["examples"], "settled_scores_missing_result", summary)
        if has_result and not has_scores:
            add_example(report["examples"], "result_missing_scores", summary)
        report["invalid_actual_result"] += int(
            has_result and row["actual_result"] not in {"H", "D", "A"}
        )
        report["settled_missing_timestamp"] += int(
            has_result and row["result_logged_at"] is None
        )
        report["settled_missing_correctness"] += int(
            has_result
            and row["pre_correct"] is None
            and row["adj_correct"] is None
        )

        kickoff = parse_timestamp(row["kickoff_utc"])
        logged = parse_timestamp(row["pre_logged_at"])
        after_kickoff = kickoff is not None and logged is not None and logged > kickoff
        stale = (
            kickoff is not None
            and kickoff < cutoff
            and not has_scores
            and not has_result
        )
        report["prediction_after_kickoff"] += int(after_kickoff)
        report["stale_unsettled"] += int(stale)
        if after_kickoff:
            add_example(report["examples"], "prediction_after_kickoff", summary)
        if stale:
            add_example(report["examples"], "stale_unsettled", summary)
    return report


def audit_nba(path: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    rows = read_rows(
        path,
        "SELECT * FROM predictions WHERE league='nba' ORDER BY game_time_utc",
    )
    cutoff = now - timedelta(hours=48)
    report = {
        "database": str(path),
        "total_predictions": len(rows),
        "with_final_scores": 0,
        "partial_scores": 0,
        "completed_missing_correct": 0,
        "completed_missing_brier": 0,
        "invalid_correct_value": 0,
        "unverified_completed": 0,
        "prediction_after_tipoff": 0,
        "stale_unsettled": 0,
        "duplicate_game_ids": duplicate_count(rows, ("game_id",)),
        "examples": {
            "completed_missing_correct": [],
            "completed_missing_brier": [],
            "unverified_completed": [],
            "prediction_after_tipoff": [],
            "stale_unsettled": [],
        },
    }
    for row in rows:
        home_score = row["home_score"]
        away_score = row["away_score"]
        has_home = home_score is not None
        has_away = away_score is not None
        has_scores = has_home and has_away
        report["with_final_scores"] += int(has_scores)
        report["partial_scores"] += int(has_home != has_away)
        report["completed_missing_correct"] += int(
            has_scores and row["correct"] is None
        )
        report["completed_missing_brier"] += int(
            has_scores and row["brier"] is None
        )
        summary = {
            "game_id": row_value(row, "game_id"),
            "home_team": row_value(row, "home_team"),
            "away_team": row_value(row, "away_team"),
            "game_time_utc": row_value(row, "game_time_utc"),
        }
        if has_scores and row["correct"] is None:
            add_example(report["examples"], "completed_missing_correct", summary)
        if has_scores and row["brier"] is None:
            add_example(report["examples"], "completed_missing_brier", summary)
        report["invalid_correct_value"] += int(
            row["correct"] is not None and row["correct"] not in (0, 1)
        )

        kickoff = parse_timestamp(row["game_time_utc"])
        logged = parse_timestamp(row["pregame_logged_at"])
        verified = (
            kickoff is not None
            and logged is not None
            and logged < kickoff
            and row["home_win_prob"] is not None
            and row["away_win_prob"] is not None
        )
        unverified = has_scores and not verified
        after_tipoff = kickoff is not None and logged is not None and logged > kickoff
        stale = kickoff is not None and kickoff < cutoff and not has_scores
        report["unverified_completed"] += int(unverified)
        report["prediction_after_tipoff"] += int(after_tipoff)
        report["stale_unsettled"] += int(stale)
        if unverified:
            add_example(report["examples"], "unverified_completed", summary)
        if after_tipoff:
            add_example(report["examples"], "prediction_after_tipoff", summary)
        if stale:
            add_example(report["examples"], "stale_unsettled", summary)
    return report


def build_report(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
    now: datetime | None = None,
) -> dict:
    return {
        "generated_at_utc": (now or datetime.now(timezone.utc)).isoformat(),
        "football": audit_football(football_path, now=now),
        "nba": audit_nba(nba_path, now=now),
    }


def print_summary(report: dict) -> None:
    for league in ("football", "nba"):
        values = report[league]
        print(f"{league.upper()} ({values['total_predictions']} predictions)")
        for key, value in values.items():
            if key not in {"database", "total_predictions", "examples"} and value:
                print(f"  {key}: {value}")
        if not any(
            value
            for key, value in values.items()
            if key not in {"database", "total_predictions", "examples"}
        ):
            print("  no settlement anomalies detected")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--football-db", type=Path, default=FOOTBALL_DB)
    parser.add_argument("--nba-db", type=Path, default=NBA_DB)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()

    report = build_report(args.football_db, args.nba_db)
    print_summary(report)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"JSON report: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
