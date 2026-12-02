"""Audit provider, mapping, feature, and model-contract quality read-only."""

from __future__ import annotations

import argparse
import json
import math
import pickle
import sqlite3
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import torch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import football_db_path, nba_db_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
FOOTBALL_DB = football_db_path()
NBA_DB = nba_db_path()
FOOTBALL_MODEL_DIR = ROOT / "v4_backend" / "notebooks" / "v4_backend" / "models"
FOOTBALL_PRIORS = ROOT / "v4_backend" / "v4_priors.json"
NBA_MODEL_DIR = WEB_ROOT / "nba" / "model"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(WEB_ROOT))


def parse_timestamp(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def read_rows(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query, params).fetchall()
    finally:
        connection.close()


def finite_probability(value: object) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    return math.isfinite(number) and 0 <= number <= 1


def classify_adjusted_gap(row: sqlite3.Row, now: datetime) -> str | None:
    """Classify a missing adjusted input without inferring an undocumented cause."""
    if not any(row[field] is None for field in ("adj_home", "adj_draw", "adj_away")):
        return None
    kickoff = parse_timestamp(row["kickoff_utc"])
    if kickoff is None:
        return "unknown_kickoff"
    if kickoff > now:
        return "fixture_not_started"
    return "historical_attempt_reason_not_persisted"


def _weight_input_width(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        raw = torch.load(path, map_location="cpu", weights_only=True)
        if isinstance(raw, dict):
            state = raw.get("state_dict", raw.get("model_state", raw))
        else:
            state = raw
        for key, value in state.items():
            if str(key).endswith(".weight") and hasattr(value, "shape") and len(value.shape) == 2:
                return int(value.shape[1])
    except Exception:
        return None
    return None


def _scaler_width(path: Path) -> int | None:
    if not path.is_file():
        return None
    try:
        with path.open("rb") as stream:
            scaler = pickle.load(stream)
        return int(getattr(scaler, "n_features_in_"))
    except Exception:
        return None


def _artifact_feature_cols(path: Path) -> list[str] | None:
    if not path.is_file():
        return None
    try:
        raw = torch.load(path, map_location="cpu", weights_only=True)
        if isinstance(raw, dict) and isinstance(raw.get("feature_cols"), list):
            return [str(name) for name in raw["feature_cols"]]
    except Exception:
        return None
    return None


def _artifact_feature_count(path: Path) -> int | None:
    cols = _artifact_feature_cols(path)
    return len(cols) if cols is not None else None


def artifact_contract() -> dict:
    from nba_model import FEATURE_COLS as nba_feature_cols
    from model_contract import FOOTBALL_FEATURE_COLS

    football_feature_cols = list(FOOTBALL_FEATURE_COLS)
    nba_feature_cols = list(nba_feature_cols)

    football_scaler = FOOTBALL_MODEL_DIR / "scaler_v5.pkl"
    football_weights = FOOTBALL_MODEL_DIR / "football_v5.pth"
    nba_config_path = NBA_MODEL_DIR / "model_config.json"
    nba_config = json.loads(nba_config_path.read_text(encoding="utf-8"))
    nba_declared = nba_config.get("model_config", {}).get("n_features")
    nba_feature_config = list(nba_config.get("feature_cols", []))
    football_artifact_cols = _artifact_feature_cols(football_weights)
    football_order_matches = football_artifact_cols == football_feature_cols
    contract = {
        "football": {
            "runtime_source": "model_contract.FOOTBALL_FEATURE_COLS",
            "runtime_feature_count": len(football_feature_cols),
            "artifact_feature_count": _artifact_feature_count(football_weights),
            "scaler_feature_count": _scaler_width(football_scaler),
            "weight_input_count": _weight_input_width(football_weights),
            "feature_order_matches_artifact": football_order_matches,
            "matches": football_order_matches and (
                len(football_feature_cols)
                == _artifact_feature_count(football_weights)
                == _scaler_width(football_scaler)
                == _weight_input_width(football_weights)
            ),
        },
        "nba": {
            "runtime_feature_count": len(nba_feature_cols),
            "config_feature_count": len(nba_feature_config),
            "declared_feature_count": nba_declared,
            "scaler_feature_count": _scaler_width(NBA_MODEL_DIR / "scaler_v3.pkl"),
            "weight_input_count": _weight_input_width(NBA_MODEL_DIR / "win_prob_net_v3.pth"),
            "feature_order_matches_config": nba_feature_cols == nba_feature_config,
            "matches": nba_feature_cols == nba_feature_config and (
                len(nba_feature_cols) == len(nba_feature_config)
                == nba_declared == _scaler_width(NBA_MODEL_DIR / "scaler_v3.pkl")
                == _weight_input_width(NBA_MODEL_DIR / "win_prob_net_v3.pth")
            ),
        },
    }
    return contract


def provider_cache_quality(path: Path, now: float) -> dict:
    rows = read_rows(path, "SELECT cache_key, fetched_at, payload FROM provider_api_cache")
    failures = 0
    successes = 0
    stale = 0
    providers = Counter()
    for row in rows:
        key = str(row["cache_key"])
        provider = key.split(":", 1)[0]
        providers[provider] += 1
        try:
            payload = json.loads(row["payload"])
        except (TypeError, ValueError):
            payload = {}
        failed = key.endswith(":failure") or payload.get("status") == "error"
        failures += int(failed)
        successes += int(not failed)
        try:
            stale += int(now - float(row["fetched_at"]) > 24 * 3600)
        except (TypeError, ValueError):
            stale += 1
    return {
        "total_entries": len(rows),
        "success_entries": successes,
        "failure_entries": failures,
        "stale_over_24h": stale,
        "by_provider": dict(sorted(providers.items())),
    }


def adjustment_attempt_quality(path: Path) -> dict:
    """Summarize persisted lineup-attempt telemetry without modifying the DB."""
    try:
        rows = read_rows(path, "SELECT * FROM adjustment_attempts")
    except sqlite3.OperationalError:
        return {"status": "not_persisted"}
    latency = [
        float(row["latency_ms"]) for row in rows
        if row["latency_ms"] is not None
    ]
    cache_age = [
        float(row["cache_age_seconds"]) for row in rows
        if row["cache_age_seconds"] is not None
    ]
    return {
        "status": "persisted",
        "attempts": len(rows),
        "by_status": dict(sorted(Counter(row["status"] for row in rows).items())),
        "by_reason": dict(sorted(Counter(row["reason"] for row in rows).items())),
        "by_source": dict(sorted(Counter(row["source"] for row in rows).items())),
        "latency_observations": len(latency),
        "latency_max_ms": max(latency) if latency else None,
        "cache_age_observations": len(cache_age),
        "cache_age_max_seconds": max(cache_age) if cache_age else None,
    }


def feature_provenance_quality(path: Path) -> dict:
    """Audit feature provenance coverage and cutoff ordering read-only."""
    try:
        rows = read_rows(path, "SELECT * FROM feature_provenance")
    except sqlite3.OperationalError:
        return {"status": "not_persisted"}
    # cutoff_at is the decision deadline (kickoff/tip for pregame snapshots,
    # the generation time for live ones). A vector generated after its
    # deadline is the violation.
    violations = 0
    checked = 0
    cutoff_missing = 0
    source_timestamp_observations = 0
    for row in rows:
        generated = parse_timestamp(row["generated_at"])
        cutoff = parse_timestamp(row["cutoff_at"])
        if not (cutoff and generated):
            cutoff_missing += 1
        else:
            checked += 1
            if generated > cutoff:
                violations += 1
        try:
            metadata = json.loads(row["source_metadata_json"] or "{}")
            timestamps = metadata.get("source_timestamps", {})
            source_timestamp_observations += sum(
                value is not None for value in timestamps.values()
            )
        except (TypeError, ValueError, AttributeError):
            pass
    return {
        "status": "persisted",
        "records": len(rows),
        "by_league": dict(sorted(Counter(row["league"] for row in rows).items())),
        "by_snapshot": dict(sorted(
            Counter(row["snapshot_kind"] for row in rows).items()
        )),
        "by_status": dict(sorted(Counter(row["status"] for row in rows).items())),
        "generated_after_cutoff_violations": violations,
        "cutoff_ordering_checked": checked,
        "cutoff_missing": cutoff_missing,
        "source_timestamp_observations": source_timestamp_observations,
        "missing_source_timestamp_flags": sum(
            '"source_timestamps": true' in (row["missing_flags_json"] or "")
            for row in rows
        ),
    }


def football_quality(path: Path) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions")
    now = datetime.now(timezone.utc)
    league_names = {
        "pl": "ENG-Premier League",
        "laliga": "ESP-La Liga",
        "bundesliga": "GER-Bundesliga",
        "seriea": "ITA-Serie A",
        "ligue1": "FRA-Ligue 1",
    }
    mapping = {
        "checked": 0,
        "fallbacks": 0,
        "alias_present_but_prior_missing": 0,
        "missing_prior_without_alias": 0,
        "examples": [],
    }
    try:
        from v4_backend.feature_builder import TEAM_NAME_ALIASES
        from v4_backend.feature_builder import DCStrengthLookup
        lookup = DCStrengthLookup(FOOTBALL_PRIORS)
        for row in rows:
            league = league_names.get(row["league"], row["league"])
            for team in (row["home_team"], row["away_team"]):
                mapping["checked"] += 1
                if lookup.was_fallback(team, league):
                    mapping["fallbacks"] += 1
                    canonical = TEAM_NAME_ALIASES.get(team, team)
                    if canonical != team:
                        mapping["alias_present_but_prior_missing"] += 1
                    else:
                        mapping["missing_prior_without_alias"] += 1
                    if len(mapping["examples"]) < 20:
                        mapping["examples"].append({
                            "team": team,
                            "canonical": canonical,
                            "classification": (
                                "missing_prior_without_alias"
                                if canonical == team else                                 "alias_present_but_prior_missing"
                            ),
                            "league": league,
                            "match_id": row["match_id"],
                        })
    except Exception as exc:
        mapping["error"] = str(exc)
    invalid_kickoff = sum(parse_timestamp(row["kickoff_utc"]) is None for row in rows)
    missing_pre = sum(
        any(row[field] is None for field in ("pre_dc_home", "pre_dc_draw", "pre_dc_away"))
        for row in rows
    )
    missing_adjusted = sum(
        any(row[field] is None for field in ("adj_home", "adj_draw", "adj_away"))
        for row in rows
    )
    adjusted_missing_reasons = Counter()
    for row in rows:
        category = classify_adjusted_gap(row, now)
        if category:
            adjusted_missing_reasons[category] += 1
    return {
        "total_predictions": len(rows),
        "invalid_kickoff_timestamps": invalid_kickoff,
        "missing_pregame_probabilities": missing_pre,
        "missing_adjusted_probabilities": missing_adjusted,
        "adjusted_missing_reason_groups": dict(sorted(adjusted_missing_reasons.items())),
        "complete_pregame_inputs": len(rows) - missing_pre,
        "complete_adjusted_inputs": len(rows) - missing_adjusted,
        "team_mapping": mapping,
    }


def nba_quality(path: Path) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions WHERE league='nba'")
    columns = set(rows[0].keys()) if rows else set()
    elo_path = NBA_MODEL_DIR / "elo_ratings_v3.json"
    elo_ids = set()
    if elo_path.is_file():
        elo_ids = {str(key) for key in json.loads(elo_path.read_text()).keys()}
    missing_ids = sum(row["home_team_id"] is None or row["away_team_id"] is None for row in rows)
    unknown_ids = sum(
        team_id not in elo_ids
        for row in rows
        for team_id in (str(row["home_team_id"]), str(row["away_team_id"]))
        if team_id != "None" and elo_ids
    )
    invalid_probabilities = sum(
        not finite_probability(row["home_win_prob"])
        or not finite_probability(row["away_win_prob"])
        or abs(float(row["home_win_prob"] or 0) + float(row["away_win_prob"] or 0) - 1) > 0.00011
        for row in rows
    )
    return {
        "total_predictions": len(rows),
        "missing_team_ids": missing_ids,
        "unknown_team_ids_against_elo_artifact": unknown_ids,
        "invalid_or_non_complementary_probabilities": invalid_probabilities,
        "missing_game_timestamps": sum(parse_timestamp(row["game_time_utc"]) is None for row in rows),
        "missing_prediction_timestamps": sum(parse_timestamp(row["pregame_logged_at"]) is None for row in rows),
        "game_provenance_status": dict(sorted(Counter(
            row["game_provenance_status"] or "unclassified"
            for row in rows
        ).items())) if "game_provenance_status" in columns else "not_persisted",
        "pregame_provenance_status": dict(sorted(Counter(
            row["pregame_provenance_status"] or "unclassified"
            for row in rows
        ).items())) if "pregame_provenance_status" in columns else "not_persisted",
        "conference_values": dict(Counter(row["conference"] or "unknown" for row in rows)),
        "model_versions": dict(Counter(row["model_version"] or "unknown" for row in rows)),
        "season_composition": {
            "game_id_prefixes": dict(Counter(str(row["game_id"] or "")[:3] for row in rows)),
            "elo_artifact_team_count": len(elo_ids),
        },
        "provider_fallback_rate": "not persisted; runtime NBA fallback metrics are not stored",
    }


def build_report(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
) -> dict:
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "artifact_contract": artifact_contract(),
        "football": football_quality(football_path),
        "nba": nba_quality(nba_path),
        "football_provider_cache": provider_cache_quality(
            football_path, time.time()
        ),
        "football_adjustment_attempts": adjustment_attempt_quality(football_path),
        "football_feature_provenance": feature_provenance_quality(football_path),
        "nba_feature_provenance": feature_provenance_quality(nba_path),
        "feature_distribution_drift": {
            "football": "not measurable: no persisted training-distribution summary or live feature snapshots",
            "nba": "not measurable: scaler statistics exist, but no persisted live feature vectors are available",
        },
        "post_match_feature_leakage": {
            "status": "not provable from current prediction tables",
            "required_change": "persist feature provenance and capture timestamps for training/inference inputs",
        },
        "incomplete_feature_generation": {
            "football": "represented by missing pre/adjusted probability inputs",
            "nba": "runtime builder supplies defaults for omitted live fields; omission counts are not persisted",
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
        print(f"Data-quality report: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
