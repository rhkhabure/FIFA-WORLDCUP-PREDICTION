"""Fail-closed validation for runtime model and scaler contracts."""

from __future__ import annotations

from collections.abc import Mapping

# Order of the values returned by DCStrengthLookup.build_feature_row.
FOOTBALL_BUILDER_COLS = (
    "goal_diff", "minute_norm", "is_second_half", "home_rank_norm",
    "away_rank_norm", "rank_diff", "is_knockout", "lead_changes_norm",
    "is_neutral_venue", "score_state", "strength_x_time",
)

# Live football network v5 (P6.3, promoted 2026-12-02). Drops
# lead_changes_norm (serving cannot see the goal order) and the two flags that
# are always 0 in league data. v4 used all of FOOTBALL_BUILDER_COLS.
FOOTBALL_FEATURE_COLS = (
    "goal_diff", "minute_norm", "is_second_half", "home_rank_norm",
    "away_rank_norm", "rank_diff", "score_state", "strength_x_time",
)
FOOTBALL_LIVE_MODEL_VERSION = "football-neural-live-v5"

_FOOTBALL_PROJECTION = tuple(FOOTBALL_BUILDER_COLS.index(c) for c in FOOTBALL_FEATURE_COLS)


def football_runtime_vector(builder_row) -> list[float]:
    """Project a build_feature_row result onto the runtime feature contract."""
    if len(builder_row) != len(FOOTBALL_BUILDER_COLS):
        raise ValueError(f"Expected {len(FOOTBALL_BUILDER_COLS)} builder values, "
                         f"got {len(builder_row)}")
    return [builder_row[i] for i in _FOOTBALL_PROJECTION]


def _scaler_width(scaler) -> int | None:
    value = getattr(scaler, "n_features_in_", None)
    return int(value) if value is not None else None


def _state_dict_width(state_dict: Mapping) -> int | None:
    for key, value in state_dict.items():
        shape = getattr(value, "shape", ())
        if str(key).endswith(".weight") and len(shape) == 2:
            return int(shape[1])
    return None


def validate_football_contract(checkpoint: Mapping, scaler) -> None:
    artifact_features = tuple(checkpoint.get("feature_cols", ()))
    runtime_features = tuple(FOOTBALL_FEATURE_COLS)
    architecture = checkpoint.get("arch", {})
    declared = architecture.get("n_features")
    scaler_width = _scaler_width(scaler)
    state_width = _state_dict_width(checkpoint.get("model_state", {}))
    values = {
        "runtime": len(runtime_features),
        "artifact": len(artifact_features),
        "declared": declared,
        "scaler": scaler_width,
        "weights": state_width,
    }
    if (
        artifact_features != runtime_features
        or any(value != len(runtime_features) for value in values.values())
    ):
        raise ValueError(f"Football model contract mismatch: {values}")


def validate_nba_contract(config: Mapping, state_dict: Mapping, scaler, runtime_features) -> None:
    model_config = config.get("model_config", {})
    configured_features = tuple(config.get("feature_cols", ()))
    runtime_features = tuple(runtime_features)
    declared = model_config.get("n_features")
    scaler_width = _scaler_width(scaler)
    state_width = _state_dict_width(state_dict)
    values = {
        "runtime": len(runtime_features),
        "config": len(configured_features),
        "declared": declared,
        "scaler": scaler_width,
        "weights": state_width,
    }
    if (
        configured_features != runtime_features
        or any(value != len(runtime_features) for value in values.values())
    ):
        raise ValueError(f"NBA model contract mismatch: {values}")
