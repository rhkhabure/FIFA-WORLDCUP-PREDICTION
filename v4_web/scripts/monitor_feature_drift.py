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


# Gate thresholds (plan WS3.2-3.4). KS is reported but never gated: live
# vectors from one game are autocorrelated, so KS p-values would mislead.
MIN_DISTINCT_GAMES = 30
PSI_WARN = 0.10
PSI_FAIL = 0.25
RANGE_VIOLATION_FAIL_RATE = 0.01
PASSING_STATUSES = ("pass", "warn", "pass_with_known_skews")


def _truthy_flags(raw: str | None) -> list[str]:
    try:
        flags = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return ["unparseable_fallback_flags"]
    if not isinstance(flags, dict):
        return ["unparseable_fallback_flags"]
    return sorted(name for name, value in flags.items() if value)


def read_inference(
    path: Path,
    snapshot_kind: str,
    model_version: str,
    schema_hash: str,
    include_fallback: bool = False,
) -> dict:
    """Read complete vectors for exactly one snapshot kind, model and schema."""
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    try:
        rows = connection.execute(
            "SELECT prediction_id, feature_values_json, fallback_flags_json "
            "FROM feature_provenance "
            "WHERE status='complete' AND snapshot_kind=? AND model_version=? "
            "AND feature_schema_hash=?",
            (snapshot_kind, model_version, schema_hash),
        ).fetchall()
    finally:
        connection.close()

    vectors: list[tuple[str, dict]] = []
    excluded_fallback = 0
    for prediction_id, raw_values, raw_flags in rows:
        if not include_fallback and _truthy_flags(raw_flags):
            excluded_fallback += 1
            continue
        try:
            values = json.loads(raw_values or "{}")
        except (TypeError, ValueError):
            values = {}
        vectors.append((str(prediction_id), values if isinstance(values, dict) else {}))
    return {
        "vectors": vectors,
        "matched_rows": len(rows),
        "excluded_fallback_rows": excluded_fallback,
    }


def _feature_values(vectors: list[tuple[str, dict]], name: str):
    values: list[float] = []
    games: set[str] = set()
    missing = 0
    for prediction_id, row in vectors:
        try:
            number = float(row[name])
        except (KeyError, TypeError, ValueError):
            missing += 1
            continue
        if not math.isfinite(number):
            missing += 1
            continue
        values.append(number)
        games.add(prediction_id)
    return values, games, missing


def _classify(report: dict, constant: bool) -> str:
    if report["distinct_games"] < report["minimum_distinct_games"]:
        return "insufficient"
    if report["observations"] < report["minimum_vectors"]:
        return "insufficient"
    if report["range_violation_rate"] > RANGE_VIOLATION_FAIL_RATE:
        return "fail"
    if constant:
        return "pass"
    value = report["psi"]
    if value is None:
        return "insufficient"
    if value > PSI_FAIL:
        return "fail"
    if value >= PSI_WARN:
        return "warn"
    return "pass"


def monitor(
    db_path: Path,
    baseline_path: Path,
    *,
    snapshot_kind: str,
    model_version: str,
    schema_hash: str,
    min_distinct_games: int = MIN_DISTINCT_GAMES,
    min_vectors: int = 0,
    include_fallback: bool = False,
) -> dict:
    if not (snapshot_kind and model_version and schema_hash):
        raise ValueError(
            "snapshot_kind, model_version and schema_hash are all required"
        )
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    known_skews = set(baseline.get("known_skews", []))
    inference = read_inference(
        db_path, snapshot_kind, model_version, schema_hash, include_fallback
    )
    vectors = inference["vectors"]
    all_games = {prediction_id for prediction_id, _ in vectors}

    feature_reports = {}
    for name, expected in baseline.get("features", {}).items():
        observed, games, missing = _feature_values(vectors, name)
        low, high = expected.get("min"), expected.get("max")
        constant = low is not None and low == high
        violations = sum(
            1 for value in observed
            if (low is not None and value < low) or (high is not None and value > high)
        )
        report = {
            "observations": len(observed),
            "distinct_games": len(games),
            "minimum_distinct_games": min_distinct_games,
            "minimum_vectors": min_vectors,
            "missing_rate": (missing / len(vectors)) if vectors else 1.0,
            "constant_in_training": constant,
            "observed_quantiles": {
                str(probability): quantile(observed, probability)
                for probability in (0.01, 0.05, 0.5, 0.95, 0.99)
            },
            "training_quantiles": expected.get("quantiles", {}),
            "observed_min": min(observed) if observed else None,
            "observed_max": max(observed) if observed else None,
            "training_min": low,
            "training_max": high,
            "ks": None if constant else ks_statistic(
                observed, expected.get("reference_samples", [])
            ),
            "psi": None if constant else psi(
                expected.get("histogram", []),
                histogram_rates(observed, expected.get("bins", [])),
            ),
            "range_violations": violations,
            "range_violation_rate": (violations / len(observed)) if observed else 0.0,
        }
        status = _classify(report, constant)
        if name in known_skews and status in ("warn", "fail"):
            status = "known_skew"
        report["status"] = status
        feature_reports[name] = report

    statuses = [report["status"] for report in feature_reports.values()]
    if not vectors or not feature_reports or "insufficient" in statuses:
        overall = "blocked"
    elif "fail" in statuses:
        overall = "fail"
    elif "known_skew" in statuses:
        overall = "pass_with_known_skews"
    elif "warn" in statuses:
        overall = "warn"
    else:
        overall = "pass"
    return {
        "status": overall,
        "filters": {
            "snapshot_kind": snapshot_kind,
            "model_version": model_version,
            "feature_schema_hash": schema_hash,
            "include_fallback": include_fallback,
        },
        "thresholds": {
            "min_distinct_games": min_distinct_games,
            "min_vectors": min_vectors,
            "psi_warn": PSI_WARN,
            "psi_fail": PSI_FAIL,
            "range_violation_fail_rate": RANGE_VIOLATION_FAIL_RATE,
            "ks": "reported, not gated",
        },
        "baseline_version": baseline.get("version"),
        "baseline_source": baseline.get("source"),
        "baseline_split_sha256": baseline.get("split_sha256"),
        "matched_rows": inference["matched_rows"],
        "excluded_fallback_rows": inference["excluded_fallback_rows"],
        "vectors": len(vectors),
        "distinct_games": len(all_games),
        "known_skews": sorted(known_skews),
        "promotion_blocked_by_known_skews": sorted(
            name for name, report in feature_reports.items()
            if report["status"] == "known_skew"
        ),
        "features": feature_reports,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Monitor inference feature drift.")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--baseline-json", type=Path, required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    parser.add_argument("--snapshot-kind", required=True)
    parser.add_argument("--model-version", required=True)
    parser.add_argument("--schema-hash", required=True)
    parser.add_argument("--min-distinct-games", type=int, default=MIN_DISTINCT_GAMES)
    parser.add_argument(
        "--min-vectors", type=int, default=0,
        help="Use 200 for live models (plan WS3.2).",
    )
    parser.add_argument("--include-fallback", action="store_true")
    args = parser.parse_args()
    report = monitor(
        args.db,
        args.baseline_json,
        snapshot_kind=args.snapshot_kind,
        model_version=args.model_version,
        schema_hash=args.schema_hash,
        min_distinct_games=args.min_distinct_games,
        min_vectors=args.min_vectors,
        include_fallback=args.include_fallback,
    )
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["status"] in PASSING_STATUSES else 2


if __name__ == "__main__":
    raise SystemExit(main())
