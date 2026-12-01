"""Fail-closed final validation for Phase 5 remediation."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from audit_data_feature_quality import build_report


def validate(football_db: Path, nba_db: Path, drift_report: Path | None) -> dict:
    report = build_report(football_db, nba_db)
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
        "drift_report_available": drift_report is not None and drift_report.is_file(),
    }
    if drift_report and drift_report.is_file():
        drift = json.loads(drift_report.read_text(encoding="utf-8"))
        gates["drift_report_complete"] = drift.get("status") == "complete"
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
    parser.add_argument("--drift-report", type=Path)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()
    result = validate(args.football_db, args.nba_db, args.drift_report)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
