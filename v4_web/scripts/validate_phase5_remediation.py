"""Fail-closed final validation for Phase 5 remediation."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from audit_data_feature_quality import build_report


def validate(
    football_db: Path, nba_db: Path, drift_reports: list[Path]
) -> dict:
    report = build_report(football_db, nba_db)
    football = report["football"]
    adjusted_groups = football.get("adjusted_missing_reason_groups", {})
    adjusted_missing = int(football.get("missing_adjusted_probabilities", 0))
    gates = {
        "football_contract": report["artifact_contract"]["football"]["matches"],
        "nba_contract": report["artifact_contract"]["nba"]["matches"],
        "cutoff_ordering": (
            report["football_feature_provenance"].get(
                "cutoff_after_generation_violations", 0
            ) == 0
            if report["football_feature_provenance"].get("status") == "persisted"
            else False
        ),
        "nba_unverified_timestamps_quarantined": (
            report["nba"].get("game_provenance_status") != "not_persisted"
            and report["nba"].get("pregame_provenance_status") != "not_persisted"
        ),
        "adjusted_gaps_classified": (
            adjusted_missing
            == sum(int(value) for value in adjusted_groups.values())
        ),
        "drift_report_available": bool(drift_reports)
        and all(path.is_file() for path in drift_reports),
    }
    if gates["drift_report_available"]:
        drift_reports_data = [
            json.loads(path.read_text(encoding="utf-8")) for path in drift_reports
        ]
        gates["drift_report_complete"] = all(
            report.get("status") == "complete" for report in drift_reports_data
        )
    else:
        gates["drift_report_complete"] = False
    return {
        "status": "pass" if all(gates.values()) else "blocked",
        "gates": gates,
        "read_only": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate Phase 5 remediation gates.")
    parser.add_argument("--football-db", type=Path, required=True)
    parser.add_argument("--nba-db", type=Path, required=True)
    parser.add_argument("--drift-report", type=Path, action="append")
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()
    result = validate(args.football_db, args.nba_db, args.drift_report or [])
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
