"""Dry-run or apply an explicitly approved settlement repair manifest.

The command is a dry run unless ``--apply`` is supplied. The manifest must
come from the read-only reconciliation command and every write is checked
against the captured current values inside one transaction.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def load_manifest(path: Path) -> dict:
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not manifest.get("read_only") or not manifest.get("approval_required"):
        raise ValueError("Manifest is not an approval-required reconciliation manifest")
    return manifest


def _prediction(value: object, fields: tuple[str, str, str]) -> str | None:
    if any(value.get(field) is None for field in fields):
        return None
    values = [float(value.get(field)) for field in fields]
    return ("H", "D", "A")[max(range(3), key=values.__getitem__)]


def apply_football(
    connection: sqlite3.Connection,
    proposals: list[dict],
    audit_id: str,
) -> int:
    changed = 0
    for proposal in proposals:
        row = connection.execute(
            "SELECT * FROM predictions WHERE match_id=?",
            (proposal["match_id"],),
        ).fetchone()
        if row is None:
            raise ValueError(f"Missing football match_id {proposal['match_id']}")
        if (
            row["actual_result"] != proposal["current_result"]
            or row["actual_hg"] != proposal["current_home_score"]
            or row["actual_ag"] != proposal["current_away_score"]
        ):
            raise ValueError(
                f"Current football values changed for {proposal['match_id']}"
            )
        pre_pred = _prediction(
            row,
            ("pre_dc_home", "pre_dc_draw", "pre_dc_away"),
        )
        adj_pred = _prediction(
            row,
            ("adj_home", "adj_draw", "adj_away"),
        )
        connection.execute(
            """UPDATE predictions
               SET actual_hg=?, actual_ag=?, actual_result=?,
                   result_logged_at=?, pre_correct=?, adj_correct=?
               WHERE match_id=?""",
            (
                proposal["proposed_home_score"],
                proposal["proposed_away_score"],
                proposal["proposed_result"],
                datetime.now(timezone.utc).isoformat(),
                int(pre_pred == proposal["proposed_result"])
                if pre_pred is not None
                else row["pre_correct"],
                int(adj_pred == proposal["proposed_result"])
                if adj_pred is not None
                else row["adj_correct"],
                proposal["match_id"],
            ),
        )
        connection.execute(
            """INSERT INTO settlement_repair_audit
               (audit_id, league, record_id, before_json, after_json, repaired_at)
               VALUES (?, 'football', ?, ?, ?, ?)""",
            (
                audit_id,
                proposal["match_id"],
                json.dumps({
                    "actual_result": proposal["current_result"],
                    "actual_hg": proposal["current_home_score"],
                    "actual_ag": proposal["current_away_score"],
                }, sort_keys=True),
                json.dumps({
                    "actual_result": proposal["proposed_result"],
                    "actual_hg": proposal["proposed_home_score"],
                    "actual_ag": proposal["proposed_away_score"],
                }, sort_keys=True),
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        changed += 1
    return changed


def apply_manifest(
    manifest: dict,
    football_db: Path,
    nba_db: Path,
    apply: bool = False,
) -> dict:
    football_proposals = manifest["football"]["proposals"]
    nba_proposals = manifest["nba"]["proposals"]
    if nba_proposals:
        raise ValueError("NBA proposals require a dedicated verified repair path")

    result = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "apply_requested": apply,
        "football_proposals": len(football_proposals),
        "nba_proposals": len(nba_proposals),
        "changed": 0,
    }
    if not apply:
        return result
    if not football_proposals:
        return result

    connection = sqlite3.connect(football_db)
    connection.row_factory = sqlite3.Row
    audit_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    try:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS settlement_repair_audit (
                audit_id TEXT NOT NULL,
                league TEXT NOT NULL,
                record_id TEXT NOT NULL,
                before_json TEXT NOT NULL,
                after_json TEXT NOT NULL,
                repaired_at TEXT NOT NULL
            )"""
        )
        result["changed"] = apply_football(
            connection, football_proposals, audit_id
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    result["audit_id"] = audit_id
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--football-db", type=Path, required=True)
    parser.add_argument("--nba-db", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--result-out", type=Path)
    args = parser.parse_args()
    result = apply_manifest(
        load_manifest(args.manifest),
        args.football_db,
        args.nba_db,
        apply=args.apply,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    if args.result_out:
        args.result_out.parent.mkdir(parents=True, exist_ok=True)
        args.result_out.write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
