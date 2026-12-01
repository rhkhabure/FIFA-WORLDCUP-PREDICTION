"""Build a versioned feature-distribution baseline from training data."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


QUANTILES = (0.01, 0.05, 0.5, 0.95, 0.99)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _histogram(values: np.ndarray) -> tuple[list[float], list[float]]:
    edges = np.unique(np.quantile(values, np.linspace(0, 1, 11)))
    if len(edges) < 2:
        value = float(values[0])
        edges = np.array([value - 0.5, value + 0.5])
    rates, bins = np.histogram(values, bins=edges)
    total = int(rates.sum())
    return bins.astype(float).tolist(), (
        (rates / total).astype(float).tolist() if total else []
    )


def build_baseline(
    source: Path,
    feature_cols: list[str],
    version: str,
    source_label: str,
) -> dict:
    if source.suffix.lower() == ".parquet":
        frame = pd.read_parquet(source)
    elif source.suffix.lower() in {".csv", ".txt"}:
        frame = pd.read_csv(source)
    else:
        raise ValueError(f"Unsupported training source format: {source.suffix}")

    missing = [column for column in feature_cols if column not in frame.columns]
    if missing:
        raise ValueError(f"Training source is missing feature columns: {missing}")

    features: dict[str, dict] = {}
    for column in feature_cols:
        values = pd.to_numeric(frame[column], errors="coerce").dropna().to_numpy(
            dtype=float
        )
        if not len(values) or not np.isfinite(values).all():
            raise ValueError(f"Feature {column!r} has no finite training values")
        bins, histogram = _histogram(values)
        features[column] = {
            "count": int(len(values)),
            "missing_rate": float(frame[column].isna().mean()),
            "min": float(values.min()),
            "max": float(values.max()),
            "quantiles": {
                str(probability): float(np.quantile(values, probability))
                for probability in QUANTILES
            },
            "bins": bins,
            "histogram": histogram,
            "reference_samples": values[:: max(1, len(values) // 2000)][:2000].tolist(),
        }

    return {
        "version": version,
        "source": source_label,
        "source_sha256": _sha256(source),
        "rows": int(len(frame)),
        "feature_columns": feature_cols,
        "features": features,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build a versioned feature baseline from training data."
    )
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--feature-cols", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--source-label", required=True)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()
    feature_cols = [value.strip() for value in args.feature_cols.split(",") if value.strip()]
    if not feature_cols:
        raise ValueError("--feature-cols must contain at least one column")
    baseline = build_baseline(
        args.source, feature_cols, args.version, args.source_label
    )
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(baseline, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(baseline, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
