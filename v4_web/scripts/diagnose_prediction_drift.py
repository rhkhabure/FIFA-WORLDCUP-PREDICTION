"""Produce read-only data and performance drift diagnostics."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import football_db_path, nba_db_path  # noqa: E402

try:
    from .report_prediction_performance import (
        binary_metrics,
        football_records,
        multiclass_metrics,
        parse_timestamp,
    )
except ImportError:
    from report_prediction_performance import (
        binary_metrics,
        football_records,
        multiclass_metrics,
        parse_timestamp,
    )

ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
FOOTBALL_DB = football_db_path()
NBA_DB = nba_db_path()


def read_rows(path: Path, query: str) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


def nba_verified_records(rows: list[sqlite3.Row]) -> list[dict]:
    records = []
    for row in rows:
        kickoff = parse_timestamp(row["game_time_utc"])
        logged = parse_timestamp(row["pregame_logged_at"])
        probability = row["home_win_prob"]
        away_probability = row["away_win_prob"]
        verified = (
            row["home_score"] is not None
            and row["away_score"] is not None
            and kickoff is not None
            and logged is not None
            and logged < kickoff
            and probability is not None
            and away_probability is not None
            and abs(float(probability) + float(away_probability) - 1) <= 0.00011
        )
        if verified:
            records.append({
                "row": row,
                "probability": float(probability),
                "actual": int(row["home_score"] > row["away_score"]),
                "timestamp": kickoff,
            })
    return records


def grouped_binary(records: list[dict], field: str) -> dict:
    groups: dict[str, list[dict]] = defaultdict(list)
    for record in records:
        value = record["row"][field] or "unknown"
        groups[str(value)].append(record)
    return {
        key: binary_metrics([
            {
                "probability": item["probability"],
                "actual": item["actual"],
            }
            for item in values
        ])
        for key, values in sorted(groups.items())
    }


def nba_diagnostics(path: Path, now: datetime) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions WHERE league='nba'")
    verified = nba_verified_records(rows)
    completed = [
        row for row in rows
        if row["home_score"] is not None and row["away_score"] is not None
    ]
    recent_start = now - timedelta(days=14)
    recent = [
        {
            "probability": item["probability"],
            "actual": item["actual"],
        }
        for item in verified
        if item["timestamp"] >= recent_start
    ]
    probability_bins = Counter(
        f"{min(int(max(item['probability'], 1 - item['probability']) * 10), 9) / 10:.1f}"
        for item in verified
    )
    team_counts = Counter()
    for item in verified:
        row = item["row"]
        predicted_home = item["probability"] >= 0.5
        winning_team = row["home_team"] if item["actual"] else row["away_team"]
        predicted_team = row["home_team"] if predicted_home else row["away_team"]
        team_counts[(winning_team, winning_team == predicted_team)] += 1
    team_summary = {}
    for team in sorted({
        item["row"]["home_team"] for item in verified
    } | {
        item["row"]["away_team"] for item in verified
    }):
        games = sum(count for (name, _), count in team_counts.items() if name == team)
        correct = team_counts[(team, True)]
        team_summary[team] = {
            "games": games,
            "accuracy": round(correct / games, 4) if games else None,
        }
    return {
        "total": len(rows),
        "completed": len(completed),
        "verified_completed": len(verified),
        "unverified_completed": len(completed) - len(verified),
        "model_versions": dict(Counter(row["model_version"] or "unknown" for row in rows)),
        "conference": grouped_binary(verified, "conference"),
        "model_version_performance": grouped_binary(verified, "model_version"),
        "recent_14d": binary_metrics(recent),
        "probability_confidence_bins": dict(sorted(probability_bins.items())),
        "team_performance": team_summary,
    }


def football_diagnostics(path: Path) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions")
    pre = football_records(rows, "pre")
    adjusted = football_records(rows, "adjusted")
    by_league = {}
    for league in sorted({record["league"] for record in pre}):
        pre_records = [record for record in pre if record["league"] == league]
        adjusted_records = [
            record for record in adjusted if record["league"] == league
        ]
        by_league[league] = {
            "pre_count": len(pre_records),
            "adjusted_count": len(adjusted_records),
            "adjusted_coverage_of_pre": (
                round(len(adjusted_records) / len(pre_records), 4)
                if pre_records else None
            ),
            "pre_metrics": multiclass_metrics(pre_records),
            "adjusted_metrics": multiclass_metrics(adjusted_records),
        }
    return {
        "total": len(rows),
        "settled": sum(row["actual_result"] in {"H", "D", "A"} for row in rows),
        "pre_valid": len(pre),
        "adjusted_valid": len(adjusted),
        "adjusted_coverage_of_pre": round(len(adjusted) / len(pre), 4) if pre else None,
        "by_league": by_league,
    }


def build_report(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    return {
        "generated_at_utc": now.isoformat(),
        "read_only": True,
        "football": football_diagnostics(football_path),
        "nba": nba_diagnostics(nba_path, now),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--football-db", type=Path, default=FOOTBALL_DB)
    parser.add_argument("--nba-db", type=Path, default=NBA_DB)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    report = build_report(args.football_db, args.nba_db)
    print(json.dumps({
        "football": {
            "adjusted_coverage_of_pre": report["football"]["adjusted_coverage_of_pre"],
            "pre_valid": report["football"]["pre_valid"],
            "adjusted_valid": report["football"]["adjusted_valid"],
        },
        "nba": {
            "verified_completed": report["nba"]["verified_completed"],
            "unverified_completed": report["nba"]["unverified_completed"],
            "recent_14d": report["nba"]["recent_14d"],
        },
    }, indent=2, sort_keys=True))
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"Drift report: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
