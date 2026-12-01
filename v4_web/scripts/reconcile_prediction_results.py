"""Create a read-only evidence-backed settlement repair manifest.

Only local, persisted application evidence is used. The command proposes
changes but never writes prediction rows or calls external providers.

    python v4_web/scripts/reconcile_prediction_results.py
    python v4_web/scripts/reconcile_prediction_results.py --json-out manifest.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import football_db_path, nba_db_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
FOOTBALL_DB = football_db_path()
NBA_DB = nba_db_path()
STALE_HOURS = 48
MAX_PROPOSALS = 200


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


def result_from_scores(home: int, away: int) -> str:
    if home > away:
        return "H"
    if home < away:
        return "A"
    return "D"


def football_manifest(path: Path, now: datetime) -> dict:
    predictions = read_rows(
        path,
        "SELECT * FROM predictions ORDER BY kickoff_utc",
    )
    snapshots = {
        row["match_id"]: row
        for row in read_rows(path, "SELECT * FROM match_snapshots")
    }
    cutoff = now - timedelta(hours=STALE_HOURS)
    proposals = []
    unresolved = []

    for row in predictions:
        has_scores = row["actual_hg"] is not None and row["actual_ag"] is not None
        kickoff = parse_timestamp(row["kickoff_utc"])
        needs_settlement = (
            row["actual_result"] is not None and not has_scores
        ) or (
            row["actual_result"] is None
            and not has_scores
            and kickoff is not None
            and kickoff < cutoff
        )
        if not needs_settlement:
            continue

        snapshot = snapshots.get(row["match_id"])
        finished = snapshot and str(snapshot["status"]).lower() == "finished"
        has_snapshot_score = (
            finished
            and snapshot["h_score"] is not None
            and snapshot["a_score"] is not None
        )
        item = {
            "database": str(path),
            "match_id": row["match_id"],
            "home_team": row["home_team"],
            "away_team": row["away_team"],
            "kickoff_utc": row["kickoff_utc"],
            "current_result": row["actual_result"],
            "current_home_score": row["actual_hg"],
            "current_away_score": row["actual_ag"],
            "evidence": "match_snapshots" if has_snapshot_score else None,
            "evidence_timestamp": (
                snapshot["snapped_at"] if has_snapshot_score else None
            ),
        }
        if has_snapshot_score and len(proposals) < MAX_PROPOSALS:
            item.update({
                "status": "proposed",
                "proposed_home_score": snapshot["h_score"],
                "proposed_away_score": snapshot["a_score"],
                "proposed_result": result_from_scores(
                    snapshot["h_score"], snapshot["a_score"]
                ),
            })
            proposals.append(item)
        else:
            item["status"] = "unresolved"
            unresolved.append(item)

    return {
        "database": str(path),
        "source": "local match_snapshots only",
        "proposals": proposals,
        "unresolved": unresolved[:MAX_PROPOSALS],
        "proposal_count": len(proposals),
        "unresolved_count": len(unresolved),
    }


def nba_manifest(path: Path, now: datetime) -> dict:
    rows = read_rows(
        path,
        "SELECT * FROM predictions WHERE league='nba' ORDER BY game_time_utc",
    )
    cutoff = now - timedelta(hours=STALE_HOURS)
    unresolved = []
    for row in rows:
        has_scores = row["home_score"] is not None and row["away_score"] is not None
        kickoff = parse_timestamp(row["game_time_utc"])
        needs_review = (
            (not has_scores and kickoff is not None and kickoff < cutoff)
            or (has_scores and (kickoff is None or row["pregame_logged_at"] is None))
        )
        if needs_review:
            unresolved.append({
                "database": str(path),
                "id": row["id"],
                "game_id": row["game_id"],
                "home_team": row["home_team"],
                "away_team": row["away_team"],
                "game_time_utc": row["game_time_utc"],
                "current_home_score": row["home_score"],
                "current_away_score": row["away_score"],
                "status": "unresolved",
                "evidence": None,
                "reason": "No persisted authoritative result or timestamp evidence",
            })
    return {
        "database": str(path),
        "source": "no local authoritative NBA evidence configured",
        "proposals": [],
        "unresolved": unresolved[:MAX_PROPOSALS],
        "proposal_count": 0,
        "unresolved_count": len(unresolved),
    }


def build_manifest(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    return {
        "generated_at_utc": now.isoformat(),
        "read_only": True,
        "approval_required": True,
        "football": football_manifest(football_path, now),
        "nba": nba_manifest(nba_path, now),
    }


def print_summary(manifest: dict) -> None:
    for league in ("football", "nba"):
        report = manifest[league]
        print(
            f"{league.upper()}: proposals={report['proposal_count']} "
            f"unresolved={report['unresolved_count']}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--football-db", type=Path, default=FOOTBALL_DB)
    parser.add_argument("--nba-db", type=Path, default=NBA_DB)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    manifest = build_manifest(args.football_db, args.nba_db)
    print_summary(manifest)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"Repair manifest: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
