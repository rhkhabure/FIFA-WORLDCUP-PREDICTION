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


SPLIT_METHODS = ("group_shuffle_two_stage", "season_subset")


def select_split(frame: pd.DataFrame, spec: dict) -> np.ndarray:
    """Return the row positions of the requested subset of a training split.

    ``group_shuffle_two_stage`` reproduces the training notebooks: a
    GroupShuffleSplit holds out ``test_size`` of groups, then a second one
    holds out ``val_size`` of the remainder for validation.
    """
    from sklearn.model_selection import GroupShuffleSplit

    method = spec.get("method")
    if method not in SPLIT_METHODS:
        raise ValueError(f"Unsupported split method: {method!r}")
    if method == "season_subset":
        # Chronological splits (NBA walk-forward): keep the listed seasons.
        seasons = set(spec["seasons"])
        mask = frame[spec.get("season_col", "season")].isin(seasons).to_numpy()
        if not mask.any():
            raise ValueError("season_subset selected no rows")
        return np.flatnonzero(mask)
    subset = spec.get("subset", "train")
    if subset not in ("train", "val", "test"):
        raise ValueError(f"Unsupported split subset: {subset!r}")
    groups = frame[spec["group_col"]].to_numpy()
    positions = np.arange(len(frame))
    seed = int(spec["seed"])
    first = GroupShuffleSplit(
        n_splits=1, test_size=float(spec["test_size"]), random_state=seed
    )
    trainval, test = next(first.split(positions, groups=groups))
    if subset == "test":
        return test
    second = GroupShuffleSplit(
        n_splits=1, test_size=float(spec["val_size"]), random_state=seed
    )
    train_rel, val_rel = next(second.split(trainval, groups=groups[trainval]))
    return trainval[train_rel] if subset == "train" else trainval[val_rel]


def _positions_sha256(positions: np.ndarray) -> str:
    ordered = np.sort(np.asarray(positions, dtype=np.int64))
    return hashlib.sha256(ordered.tobytes()).hexdigest()


def build_baseline(
    source: Path,
    feature_cols: list[str],
    version: str,
    source_label: str,
    split_spec: dict | None = None,
    known_skews: list[str] | None = None,
) -> dict:
    if source.suffix.lower() == ".parquet":
        frame = pd.read_parquet(source)
    elif source.suffix.lower() in {".csv", ".txt"}:
        frame = pd.read_csv(source)
    else:
        raise ValueError(f"Unsupported training source format: {source.suffix}")
    source_rows = int(len(frame))
    split_sha256 = None
    if split_spec is not None:
        positions = select_split(frame, split_spec)
        split_sha256 = _positions_sha256(positions)
        frame = frame.iloc[positions]
    known_skews = list(known_skews or [])
    unknown = [name for name in known_skews if name not in feature_cols]
    if unknown:
        raise ValueError(f"Known skews are not baseline features: {unknown}")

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
        "source_rows": source_rows,
        "rows": int(len(frame)),
        "split_spec": split_spec,
        "split_sha256": split_sha256,
        "feature_columns": feature_cols,
        "known_skews": known_skews,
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
    parser.add_argument(
        "--split-spec",
        type=Path,
        help="JSON split definition; the baseline covers only that subset.",
    )
    parser.add_argument(
        "--allow-full-source",
        action="store_true",
        help="Build from every row (no split). Not valid for drift gates.",
    )
    parser.add_argument(
        "--known-skews",
        default="",
        help="Comma-separated features with documented train/serve skew.",
    )
    args = parser.parse_args()
    if not args.split_spec and not args.allow_full_source:
        parser.error("--split-spec is required (or pass --allow-full-source)")
    split_spec = (
        json.loads(args.split_spec.read_text(encoding="utf-8"))
        if args.split_spec else None
    )
    known_skews = [v.strip() for v in args.known_skews.split(",") if v.strip()]
    feature_cols = [value.strip() for value in args.feature_cols.split(",") if value.strip()]
    if not feature_cols:
        raise ValueError("--feature-cols must contain at least one column")
    baseline = build_baseline(
        args.source, feature_cols, args.version, args.source_label,
        split_spec=split_spec, known_skews=known_skews,
    )
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(baseline, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(baseline, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
