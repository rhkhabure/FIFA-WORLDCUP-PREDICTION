"""Compare persisted inference features with a versioned training summary."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from pathlib import Path


def quantile(values: list[float], probability: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def ks_statistic(left: list[float], right: list[float]) -> float | None:
    if not left or not right:
        return None
    points = sorted(set(left + right))
    return max(
        abs(
            sum(value <= point for value in left) / len(left)
            - sum(value <= point for value in right) / len(right)
        )
        for point in points
    )


def psi(expected: list[float], actual: list[float]) -> float | None:
    if not expected or not actual or len(expected) != len(actual):
        return None
    total = 0.0
    for expected_rate, actual_rate in zip(expected, actual):
        expected_rate = max(float(expected_rate), 1e-6)
        actual_rate = max(float(actual_rate), 1e-6)
        total += (actual_rate - expected_rate) * math.log(
            actual_rate / expected_rate
        )
    return total


def histogram_rates(values: list[float], bins: list[float]) -> list[float]:
    if not values or len(bins) < 2:
        return []
    counts = [0] * (len(bins) - 1)
    for value in values:
        index = next(
            (i for i in range(len(bins) - 1) if bins[i] <= value < bins[i + 1]),
            len(counts) - 1 if value >= bins[-1] else None,
        )
        if index is not None:
            counts[index] += 1
    total = sum(counts)
    return [count / total for count in counts] if total else []


def read_inference(path: Path) -> tuple[dict[str, list[float]], int]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT feature_values_json FROM feature_provenance "
            "WHERE status='complete'"
        ).fetchall()
    finally:
        connection.close()
    features: dict[str, list[float]] = {}
    for (raw,) in rows:
        try:
            values = json.loads(raw or "{}")
        except (TypeError, ValueError):
            continue
        for name, value in values.items():
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(number):
                features.setdefault(name, []).append(number)
    return features, len(rows)


def monitor(db_path: Path, baseline_path: Path) -> dict:
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    inference, inference_rows = read_inference(db_path)
    feature_reports = {}
    for name, expected in baseline.get("features", {}).items():
        observed = inference.get(name, [])
        observed_quantiles = {
            str(probability): quantile(observed, probability)
            for probability in (0.01, 0.05, 0.5, 0.95, 0.99)
        }
        expected_quantiles = expected.get("quantiles", {})
        feature_reports[name] = {
            "observations": len(observed),
            "missing_rate": 1.0 if not observed else 0.0,
            "observed_quantiles": observed_quantiles,
            "training_quantiles": expected_quantiles,
            "observed_min": min(observed) if observed else None,
            "observed_max": max(observed) if observed else None,
            "training_min": expected.get("min"),
            "training_max": expected.get("max"),
            "ks": ks_statistic(
                observed,
                expected.get("reference_samples", []),
            ),
            "psi": psi(
                expected.get("histogram", []),
                histogram_rates(observed, expected.get("bins", [])),
            ),
            "range_violation": bool(
                observed
                and (
                    (expected.get("min") is not None and min(observed) < expected["min"])
                    or (expected.get("max") is not None and max(observed) > expected["max"])
                )
            ),
        }
    minimum_observations = 30
    usable = bool(baseline.get("features")) and all(
        report["observations"] >= minimum_observations
        for report in feature_reports.values()
    )
    return {
        "status": "complete" if usable else "blocked",
        "baseline_version": baseline.get("version"),
        "baseline_source": baseline.get("source"),
        "inference_rows": inference_rows,
        "minimum_observations_per_feature": minimum_observations,
        "features": feature_reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor inference feature drift.")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--baseline-json", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()
    report = monitor(args.db, args.baseline_json)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
