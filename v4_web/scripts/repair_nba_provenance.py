"""Validate and optionally apply evidence-backed NBA provenance repairs."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import nba_db_path  # noqa: E402

DEFAULT_DB = nba_db_path()


def parse_utc(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def read_manifest(path: Path) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    records = payload.get("records")
    if not isinstance(records, list):
        raise ValueError("Evidence manifest must contain a records list")
    return records


def validate_record(record: dict) -> tuple[bool, str]:
    game_id = str(record.get("game_id") or "")
    if not game_id:
        return False, "missing_game_id"
    source = str(record.get("primary_source") or "").lower()
    if source != "nba.com":
        return False, "primary_source_must_be_nba.com"
    official_time = parse_utc(record.get("official_game_time_utc"))
    if not official_time:
        return False, "invalid_official_game_time_utc"
    primary_url = str(record.get("primary_url") or "")
    if not primary_url.startswith("https://www.nba.com/"):
        return False, "invalid_nba_primary_url"
    secondary_time = record.get("secondary_game_time_utc")
    if secondary_time and parse_utc(secondary_time) != official_time:
        return False, "primary_secondary_time_conflict"
    competition_type = str(record.get("competition_type") or "")
    if competition_type not in {
        "preseason",
        "regular_season",
        "playoffs",
        "international",
        "special_event",
        "all_star",
    }:
        return False, "invalid_competition_type"
    return True, "valid"


def apply_repairs(
    db_path: Path,
    records: list[dict],
    *,
    apply: bool,
    repair_prediction_provenance: bool,
) -> dict:
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    applied = []
    rejected = []
    try:
        if apply:
            connection.execute("BEGIN")
        for record in records:
            valid, reason = validate_record(record)
            if not valid:
                rejected.append({"game_id": record.get("game_id"), "reason": reason})
                continue
            row = connection.execute(
                "SELECT * FROM predictions WHERE league='nba' AND game_id=?",
                (str(record["game_id"]),),
            ).fetchone()
            if not row:
                rejected.append({
                    "game_id": record["game_id"],
                    "reason": "prediction_row_not_found",
                })
                continue
            existing_time = parse_utc(row["game_time_utc"])
            official_time = parse_utc(record["official_game_time_utc"])
            if existing_time and existing_time != official_time:
                rejected.append({
                    "game_id": record["game_id"],
                    "reason": "existing_game_time_conflict",
                })
                continue
            if existing_time:
                action = "already_verified"
            else:
                action = "repair_game_time"
                if apply:
                    connection.execute(
                        """UPDATE predictions SET
                           game_time_original_utc=game_time_utc,
                           game_time_utc=?,
                           game_time_source=?,
                           game_time_source_url=?,
                           game_time_evidence_at=?,
                           game_competition_type=?,
                           game_provenance_status=?
                           WHERE id=? AND league='nba'
                             AND (game_time_utc IS NULL OR game_time_utc='')""",
                        (
                            official_time.isoformat(),
                            "nba.com",
                            record["primary_url"],
                            record.get("evidence_retrieved_at")
                            or datetime.now(timezone.utc).isoformat(),
                            record["competition_type"],
                            "official_verified",
                            row["id"],
                        ),
                    )
            pregame_evidence = record.get("application_prediction_evidence")
            if pregame_evidence:
                if str(pregame_evidence.get("source", "")).startswith("application"):
                    if repair_prediction_provenance and apply:
                        connection.execute(
                            """UPDATE predictions SET
                               pregame_provenance_status=?,
                               pregame_evidence_source=?,
                               pregame_evidence_at=?
                               WHERE id=? AND league='nba'""",
                            (
                                "verified_from_application_evidence",
                                pregame_evidence["source"],
                                pregame_evidence.get("evidence_at")
                                or datetime.now(timezone.utc).isoformat(),
                                row["id"],
                            ),
                        )
                else:
                    rejected.append({
                        "game_id": record["game_id"],
                        "reason": "external_source_cannot_prove_prediction_time",
                    })
                    continue
            applied.append({"game_id": record["game_id"], "action": action})
        if apply:
            connection.commit()
    except Exception:
        if apply:
            connection.rollback()
        raise
    finally:
        connection.close()
    return {"apply": apply, "applied": applied, "rejected": rejected}


def quarantine_unresolved(
    db_path: Path,
    *,
    apply: bool,
    quarantine_pregame: bool,
) -> dict:
    """Mark unsupported provenance as quarantined without changing timestamps."""
    connection = sqlite3.connect(db_path)
    try:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(predictions)")
        }
        for column in (
            "game_time_original_utc",
            "game_time_source",
            "game_time_source_url",
            "game_time_evidence_at",
            "game_competition_type",
            "game_provenance_status",
            "pregame_provenance_status",
            "pregame_evidence_source",
            "pregame_evidence_at",
        ):
            if column not in columns:
                connection.execute(f"ALTER TABLE predictions ADD COLUMN {column} TEXT")
        rows = connection.execute(
            """SELECT id, game_id, game_time_utc, pregame_logged_at
               FROM predictions WHERE league='nba'"""
        ).fetchall()
        changes = []
        for row_id, game_id, game_time, pregame in rows:
            updates = []
            params = []
            if not game_time:
                updates.extend([
                    "game_provenance_status=?",
                    "game_competition_type=?",
                ])
                params.extend([
                    "quarantined_official_evidence_unavailable",
                    {
                        "001": "preseason",
                        "002": "regular_season",
                        "003": "all_star",
                        "004": "playoffs",
                    }.get(str(game_id or "")[:3], "special_event"),
                ])
            if quarantine_pregame and not pregame:
                updates.append("pregame_provenance_status=?")
                params.append("quarantined_application_timestamp_unavailable")
            if not updates:
                continue
            params.append(row_id)
            changes.append({"id": row_id, "game_id": game_id})
            if apply:
                connection.execute(
                    f"UPDATE predictions SET {', '.join(updates)} WHERE id=?",
                    params,
                )
        if apply:
            connection.commit()
        return {"apply": apply, "quarantined": changes}
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate/apply evidence-backed NBA provenance repairs."
    )
    parser.add_argument("--nba-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--evidence-json", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--repair-pregame-provenance", action="store_true")
    parser.add_argument("--quarantine-unresolved", action="store_true")
    parser.add_argument("--quarantine-pregame", action="store_true")
    args = parser.parse_args()

    if not args.evidence_json and not (
        args.quarantine_unresolved or args.quarantine_pregame
    ):
        parser.error("--evidence-json is required unless quarantining")
    evidence_records = (
        read_manifest(args.evidence_json) if args.evidence_json else []
    )
    result = apply_repairs(
        args.nba_db,
        evidence_records,
        apply=args.apply,
        repair_prediction_provenance=args.repair_pregame_provenance,
    )
    if args.quarantine_unresolved or args.quarantine_pregame:
        result["quarantine"] = quarantine_unresolved(
            args.nba_db,
            apply=args.apply,
            quarantine_pregame=args.quarantine_pregame,
        )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if not result["rejected"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
