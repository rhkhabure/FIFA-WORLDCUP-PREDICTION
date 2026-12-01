"""Create a read-only evidence manifest for missing football adjustments."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(WEB_ROOT))
from db_paths import football_db_path  # noqa: E402

DEFAULT_DB = football_db_path()

from scripts.audit_data_feature_quality import parse_timestamp


PRIMARY_SOURCES = {
    "pl": "https://www.premierleague.com/",
    "laliga": "https://www.laliga.com/en-GB",
    "bundesliga": "https://www.bundesliga.com/en/bundesliga",
    "seriea": "https://www.legaseriea.it/en",
    "ligue1": "https://www.ligue1.com/",
    "uefa": "https://www.uefa.com/",
}


def read_rows(path: Path, query: str, params: tuple = ()) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query, params).fetchall()
    finally:
        connection.close()


def latest_attempts(path: Path) -> dict[str, sqlite3.Row]:
    try:
        rows = read_rows(
            path,
            """SELECT a.*
               FROM adjustment_attempts a
               JOIN (
                 SELECT match_id, MAX(attempt_id) AS attempt_id
                 FROM adjustment_attempts
                 GROUP BY match_id
               ) latest ON latest.attempt_id = a.attempt_id""",
        )
    except sqlite3.OperationalError:
        return {}
    return {str(row["match_id"]): row for row in rows}


def classify_row(
    row: sqlite3.Row,
    attempt: sqlite3.Row | None,
    now: datetime,
) -> dict:
    competition_source = PRIMARY_SOURCES.get(
        str(row["league"] or "").lower(),
        "official competition or club match centre",
    )
    if attempt:
        status = str(attempt["status"])
        reason = str(attempt["reason"])
        evidence = {
            "source": attempt["source"],
            "provider_match_id": attempt["provider_match_id"],
            "source_at": attempt["source_at"],
            "observed_at": attempt["observed_at"],
        }
        confidence = "application_telemetry"
    elif row["adj_status"]:
        status = str(row["adj_status"])
        reason = str(row["adj_reason"] or "reason_not_recorded")
        evidence = {
            "source": row["adj_source"],
            "source_at": row["adj_source_at"],
        }
        confidence = "application_status"
    else:
        kickoff = parse_timestamp(row["kickoff_utc"])
        if kickoff is None:
            status = "quarantined"
            reason = "unknown_kickoff"
        elif kickoff > now:
            status = "pending"
            reason = "fixture_not_started"
        else:
            status = "quarantined"
            reason = "legacy_reason_unavailable"
        evidence = {}
        confidence = "none"

    return {
        "match_id": row["match_id"],
        "league": row["league"],
        "home_team": row["home_team"],
        "away_team": row["away_team"],
        "kickoff_utc": row["kickoff_utc"],
        "status": status,
        "reason": reason,
        "confidence": confidence,
        "official_competition_source": competition_source,
        "evidence": evidence,
        "safe_for_adjusted_evaluation": status == "complete",
    }


def build_manifest(path: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    rows = read_rows(path, "SELECT * FROM predictions")
    attempts = latest_attempts(path)
    records = []
    for row in rows:
        missing = any(
            row[field] is None for field in ("adj_home", "adj_draw", "adj_away")
        )
        if missing:
            records.append(
                classify_row(row, attempts.get(str(row["match_id"])), now)
            )
    counts = Counter(
        f"{record['status']}:{record['reason']}" for record in records
    )
    return {
        "generated_at_utc": now.isoformat(),
        "read_only": True,
        "source_policy": {
            "fixture_identity_and_schedule": "official league/UEFA/club source",
            "lineup_evidence": "official club or competition source when available",
            "secondary_corroboration": "ESPN or reputable provider",
            "prediction_timestamp": "application logs and persisted application timestamps",
        },
        "total_missing_adjustments": len(records),
        "summary": dict(sorted(counts.items())),
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a read-only adjusted-input provenance manifest."
    )
    parser.add_argument("--football-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()

    manifest = build_manifest(args.football_db)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print(json.dumps({
        "read_only": True,
        "total_missing_adjustments": manifest["total_missing_adjustments"],
        "summary": manifest["summary"],
        "output": str(args.json_out),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
