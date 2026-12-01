"""Evaluate time-ordered probability calibration candidates without promotion."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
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
TEMPERATURES = tuple(round(0.5 + index * 0.1, 1) for index in range(26))


def read_rows(path: Path, query: str) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


def binary_transform(probability: float, temperature: float) -> float:
    probability = min(max(probability, 1e-6), 1 - 1e-6)
    logit = math.log(probability / (1 - probability))
    return 1 / (1 + math.exp(-logit / temperature))


def multiclass_transform(probabilities: list[float], temperature: float) -> list[float]:
    logits = [math.log(max(probability, 1e-6)) / temperature for probability in probabilities]
    maximum = max(logits)
    exponentials = [math.exp(value - maximum) for value in logits]
    total = sum(exponentials)
    return [value / total for value in exponentials]


def binary_log_loss(records: list[dict], temperature: float) -> float:
    if not records:
        return float("inf")
    total = 0.0
    for record in records:
        probability = binary_transform(record["probability"], temperature)
        total -= record["actual"] * math.log(probability)
        total -= (1 - record["actual"]) * math.log(1 - probability)
    return total / len(records)


def multiclass_log_loss(records: list[dict], temperature: float) -> float:
    if not records:
        return float("inf")
    total = 0.0
    labels = ("H", "D", "A")
    for record in records:
        probabilities = multiclass_transform(record["probabilities"], temperature)
        total -= math.log(probabilities[labels.index(record["actual"])])
    return total / len(records)


def split(records: list[dict]) -> tuple[list[dict], list[dict]]:
    ordered = sorted(
        records,
        key=lambda record: record.get("timestamp") or "",
    )
    split_at = max(1, int(len(ordered) * 0.7))
    return ordered[:split_at], ordered[split_at:]


def calibrate_binary(records: list[dict]) -> dict:
    train, holdout = split(records)
    temperature = min(
        TEMPERATURES,
        key=lambda candidate: binary_log_loss(train, candidate),
    )
    baseline = binary_metrics(holdout)
    calibrated = binary_metrics([
        {
            "probability": binary_transform(record["probability"], temperature),
            "actual": record["actual"],
        }
        for record in holdout
    ])
    return {
        "records": len(records),
        "train_records": len(train),
        "holdout_records": len(holdout),
        "method": "temperature_scaling",
        "temperature": temperature,
        "holdout_baseline": baseline,
        "holdout_calibrated": calibrated,
        "promoted": False,
    }


def calibrate_multiclass(records: list[dict]) -> dict:
    train, holdout = split(records)
    temperature = min(
        TEMPERATURES,
        key=lambda candidate: multiclass_log_loss(train, candidate),
    )
    baseline = multiclass_metrics(holdout)
    calibrated = multiclass_metrics([
        {
            "probabilities": multiclass_transform(
                record["probabilities"], temperature
            ),
            "actual": record["actual"],
        }
        for record in holdout
    ])
    return {
        "records": len(records),
        "train_records": len(train),
        "holdout_records": len(holdout),
        "method": "temperature_scaling",
        "temperature": temperature,
        "holdout_baseline": baseline,
        "holdout_calibrated": calibrated,
        "promoted": False,
    }


def nba_records(path: Path) -> list[dict]:
    records = []
    for row in read_rows(path, "SELECT * FROM predictions WHERE league='nba'"):
        kickoff = parse_timestamp(row["game_time_utc"])
        logged = parse_timestamp(row["pregame_logged_at"])
        if (
            row["home_score"] is None or row["away_score"] is None
            or kickoff is None or logged is None or logged >= kickoff
            or row["home_win_prob"] is None or row["away_win_prob"] is None
            or abs(row["home_win_prob"] + row["away_win_prob"] - 1) > 0.00011
        ):
            continue
        records.append({
            "probability": row["home_win_prob"],
            "actual": int(row["home_score"] > row["away_score"]),
            "timestamp": kickoff,
        })
    return records


def build_report(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
) -> dict:
    football_rows = read_rows(football_path, "SELECT * FROM predictions")
    return {
        "read_only": True,
        "promoted_artifacts": False,
        "football": {
            "pre": calibrate_multiclass(football_records(football_rows, "pre")),
            "adjusted": calibrate_multiclass(
                football_records(football_rows, "adjusted")
            ),
        },
        "nba": calibrate_binary(nba_records(nba_path)),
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
        print(f"Calibration report: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
