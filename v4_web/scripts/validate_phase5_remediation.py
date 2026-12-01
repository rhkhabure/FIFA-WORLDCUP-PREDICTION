"""Fail-closed final validation for Phase 5 remediation."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from audit_data_feature_quality import build_report
from monitor_feature_drift import PASSING_STATUSES


def cutoff_ordering_gate(provenance: dict) -> dict:
    """Zero checkable rows is not a pass: ordering is then not measurable."""
    if provenance.get("status") != "persisted":
        return {"status": "not_measurable", "reason": "table not persisted"}
    checked = int(provenance.get("cutoff_ordering_checked", 0))
    if checked == 0:
        return {"status": "not_measurable", "reason": "no rows with cutoff and generation times"}
    violations = int(provenance.get("generated_after_cutoff_violations", 0))
    return {
        "status": "pass" if violations == 0 else "fail",
        "checked": checked,
        "violations": violations,
    }


def drift_report_gate(report: dict) -> bool:
    """A drift report counts only if it was filtered and its status passes."""
    filters = report.get("filters") or {}
    filtered = all(
        filters.get(key)
        for key in ("snapshot_kind", "model_version", "feature_schema_hash")
    )
    return filtered and report.get("status") in PASSING_STATUSES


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
        "football_cutoff_ordering": cutoff_ordering_gate(
            report["football_feature_provenance"]
        )["status"] == "pass",
        "nba_cutoff_ordering": cutoff_ordering_gate(
            report["nba_feature_provenance"]
        )["status"] == "pass",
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
        gates["drift_reports_pass"] = all(
            drift_report_gate(drift) for drift in drift_reports_data
        )
        drift_statuses = {
            str(path): drift.get("status")
            for path, drift in zip(drift_reports, drift_reports_data)
        }
        promotion_blocks = sorted({
            name
            for drift in drift_reports_data
            for name in drift.get("promotion_blocked_by_known_skews", [])
        })
    else:
        gates["drift_reports_pass"] = False
        drift_statuses = {}
        promotion_blocks = []
    return {
        "status": "pass" if all(gates.values()) else "blocked",
        "gates": gates,
        "cutoff_ordering": {
            "football": cutoff_ordering_gate(report["football_feature_provenance"]),
            "nba": cutoff_ordering_gate(report["nba_feature_provenance"]),
        },
        "drift_report_statuses": drift_statuses,
        "promotion_blocked_by_known_skews": promotion_blocks,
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
