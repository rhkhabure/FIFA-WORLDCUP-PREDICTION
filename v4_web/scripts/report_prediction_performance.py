"""Report rolling prediction performance for football and NBA.

The report is read-only and evaluates only settled, valid prediction records:

    python v4_web/scripts/report_prediction_performance.py
    python v4_web/scripts/report_prediction_performance.py --json-out report.json
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import football_db_path, nba_db_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
FOOTBALL_DB = football_db_path()
NBA_DB = nba_db_path()
WINDOWS = (7, 14, 30, 90)
LABELS = ("H", "D", "A")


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


def _probability(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) and 0 <= result <= 1 else None


def _football_probability(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) and 0 <= result <= 100 else None


def _calibration(records: list[dict]) -> list[dict]:
    bins = [
        {"lower": index / 10, "upper": (index + 1) / 10, "count": 0,
         "confidence_sum": 0.0, "correct": 0}
        for index in range(5, 10)
    ]
    for record in records:
        confidence = record["confidence"]
        index = min(int(confidence * 10), 9) - 5
        if index < 0:
            continue
        bucket = bins[index]
        bucket["count"] += 1
        bucket["confidence_sum"] += confidence
        bucket["correct"] += int(record["correct"])
    return [
        {
            "range": f"{bucket['lower']:.1f}-{bucket['upper']:.1f}",
            "count": bucket["count"],
            "mean_confidence": (
                round(bucket["confidence_sum"] / bucket["count"], 4)
                if bucket["count"] else None
            ),
            "accuracy": (
                round(bucket["correct"] / bucket["count"], 4)
                if bucket["count"] else None
            ),
        }
        for bucket in bins
        if bucket["count"]
    ]


def multiclass_metrics(records: list[dict]) -> dict:
    if not records:
        return {
            "count": 0, "accuracy": None, "brier": None,
            "log_loss": None, "calibration": [],
        }
    brier = 0.0
    log_loss = 0.0
    correct = 0
    scored = []
    for record in records:
        probabilities = record["probabilities"]
        total = sum(probabilities)
        probabilities = [min(max(value / total, 1e-6), 1.0) for value in probabilities]
        actual = LABELS.index(record["actual"])
        hit = max(range(3), key=probabilities.__getitem__) == actual
        brier += sum(
            (probability - int(index == actual)) ** 2
            for index, probability in enumerate(probabilities)
        )
        log_loss += -math.log(probabilities[actual])
        correct += int(hit)
        scored.append({
            "confidence": max(probabilities),
            "correct": hit,
        })
    count = len(records)
    return {
        "count": count,
        "accuracy": round(correct / count, 4),
        "brier": round(brier / count, 6),
        "log_loss": round(log_loss / count, 6),
        "calibration": _calibration(scored),
    }


def binary_metrics(records: list[dict]) -> dict:
    if not records:
        return {
            "count": 0, "accuracy": None, "brier": None,
            "log_loss": None, "calibration": [],
        }
    brier = 0.0
    log_loss = 0.0
    correct = 0
    scored = []
    for record in records:
        probability = min(max(record["probability"], 1e-6), 1 - 1e-6)
        actual = record["actual"]
        hit = (probability >= 0.5) == bool(actual)
        brier += (probability - actual) ** 2
        log_loss += -(
            actual * math.log(probability)
            + (1 - actual) * math.log(1 - probability)
        )
        correct += int(hit)
        scored.append({
            "confidence": max(probability, 1 - probability),
            "correct": hit,
        })
    count = len(records)
    return {
        "count": count,
        "accuracy": round(correct / count, 4),
        "brier": round(brier / count, 6),
        "log_loss": round(log_loss / count, 6),
        "calibration": _calibration(scored),
    }


def _windowed(records: list[dict], metric_fn, now: datetime) -> dict:
    report = {"all_time": metric_fn(records)}
    for days in WINDOWS:
        start = now - timedelta(days=days)
        report[f"{days}d"] = metric_fn([
            record for record in records
            if record["timestamp"] is not None and record["timestamp"] >= start
        ])
    return report


def football_records(rows: list[sqlite3.Row], mode: str) -> list[dict]:
    records = []
    for row in rows:
        actual = row["actual_result"]
        if actual not in LABELS:
            continue
        fields = (
            ("pre_dc_home", "pre_dc_draw", "pre_dc_away")
            if mode == "pre"
            else ("adj_home", "adj_draw", "adj_away")
        )
        probabilities = [_football_probability(row[field]) for field in fields]
        if any(value is None for value in probabilities):
            continue
        if sum(probabilities) > 1.5:
            probabilities = [value / 100 for value in probabilities]
        if sum(probabilities) <= 0:
            continue
        records.append({
            "actual": actual,
            "probabilities": probabilities,
            "timestamp": parse_timestamp(row["kickoff_utc"]),
            "league": row["league"] or "unknown",
        })
    return records


def audit_football_performance(path: Path, now: datetime) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions")
    settled_rows = [row for row in rows if row["actual_result"] is not None]
    report = {
        "total_predictions": len(rows),
        "settled_predictions": sum(row["actual_result"] in LABELS for row in rows),
        "excluded": {
            "unsettled": len(rows) - len(settled_rows),
            "invalid_results": sum(
                row["actual_result"] not in LABELS for row in settled_rows
            ),
        },
        "models": {},
        "by_league": {},
    }
    for mode in ("pre", "adjusted"):
        records = football_records(rows, mode)
        report["excluded"][f"{mode}_invalid_probabilities"] = sum(
            row["actual_result"] in LABELS
            and any(
                _football_probability(row[field]) is None
                for field in (
                    ("pre_dc_home", "pre_dc_draw", "pre_dc_away")
                    if mode == "pre"
                    else ("adj_home", "adj_draw", "adj_away")
                )
            )
            for row in rows
        )
        report["models"][mode] = _windowed(records, multiclass_metrics, now)
        for league in sorted({record["league"] for record in records}):
            league_records = [
                record for record in records if record["league"] == league
            ]
            report["by_league"].setdefault(league, {})[mode] = _windowed(
                league_records, multiclass_metrics, now
            )
    return report


def nba_records(rows: list[sqlite3.Row]) -> tuple[list[dict], int]:
    records = []
    unverified_completed = 0
    for row in rows:
        if row["home_score"] is None or row["away_score"] is None:
            continue
        kickoff = parse_timestamp(row["game_time_utc"])
        logged = parse_timestamp(row["pregame_logged_at"])
        probability = _probability(row["home_win_prob"])
        away_probability = _probability(row["away_win_prob"])
        verified = (
            kickoff is not None and logged is not None and logged < kickoff
            and probability is not None and away_probability is not None
            and abs(probability + away_probability - 1.0) <= 0.00011
        )
        if not verified:
            unverified_completed += 1
            continue
        records.append({
            "probability": probability,
            "actual": int(row["home_score"] > row["away_score"]),
            "timestamp": kickoff,
        })
    return records, unverified_completed


def audit_nba_performance(path: Path, now: datetime) -> dict:
    rows = read_rows(
        path,
        "SELECT * FROM predictions WHERE league='nba'",
    )
    records, unverified_completed = nba_records(rows)
    return {
        "total_predictions": len(rows),
        "completed_predictions": sum(
            row["home_score"] is not None and row["away_score"] is not None
            for row in rows
        ),
        "unverified_completed": unverified_completed,
        "verified_predictions": len(records),
        "performance": _windowed(records, binary_metrics, now),
    }


def build_report(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    return {
        "generated_at_utc": now.isoformat(),
        "football": audit_football_performance(football_path, now),
        "nba": audit_nba_performance(nba_path, now),
    }


def print_summary(report: dict) -> None:
    football = report["football"]
    nba = report["nba"]
    print("FOOTBALL")
    for mode, metrics in football["models"].items():
        all_time = metrics["all_time"]
        print(
            f"  {mode}: n={all_time['count']} "
            f"accuracy={all_time['accuracy']} "
            f"brier={all_time['brier']} log_loss={all_time['log_loss']}"
        )
    print("NBA")
    metrics = nba["performance"]["all_time"]
    print(
        f"  verified: n={metrics['count']} "
        f"accuracy={metrics['accuracy']} "
        f"brier={metrics['brier']} log_loss={metrics['log_loss']}"
    )
    print(f"  unverified_completed: {nba['unverified_completed']}")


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
