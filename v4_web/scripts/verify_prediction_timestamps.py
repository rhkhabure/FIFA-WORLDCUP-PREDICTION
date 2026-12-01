"""Classify prediction timestamps without inventing or changing values."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import football_db_path, nba_db_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
FOOTBALL_DB = football_db_path()
NBA_DB = nba_db_path()
MAX_EXAMPLES = 20


def parse_timestamp(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def read_rows(path: Path, query: str) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


def add_example(examples: dict, category: str, value: dict) -> None:
    examples.setdefault(category, [])
    if len(examples[category]) < MAX_EXAMPLES:
        examples[category].append(value)


def verify_football(path: Path) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions ORDER BY kickoff_utc")
    counts: Counter = Counter()
    examples: dict[str, list[dict]] = {}
    for row in rows:
        kickoff = parse_timestamp(row["kickoff_utc"])
        logged = parse_timestamp(row["pre_logged_at"])
        if logged is None:
            category = "timestamp_unknown"
        elif kickoff is None:
            category = "kickoff_unknown"
        elif logged < kickoff:
            category = "verified_pregame"
        elif logged > kickoff:
            category = "verified_postkickoff"
        else:
            category = "timestamp_equal_to_kickoff"
        counts[category] += 1
        if category != "verified_pregame":
            add_example(examples, category, {
                "match_id": row["match_id"],
                "kickoff_utc": row["kickoff_utc"],
                "pre_logged_at": row["pre_logged_at"],
                "actual_result": row["actual_result"],
            })
    return {
        "database": str(path),
        "total_records": len(rows),
        "categories": dict(sorted(counts.items())),
        "examples": examples,
    }


def verify_nba(path: Path) -> dict:
    rows = read_rows(
        path,
        "SELECT * FROM predictions WHERE league='nba' ORDER BY game_time_utc",
    )
    counts: Counter = Counter()
    examples: dict[str, list[dict]] = {}
    for row in rows:
        kickoff = parse_timestamp(row["game_time_utc"])
        logged = parse_timestamp(row["pregame_logged_at"])
        if kickoff is None:
            category = "game_time_unknown"
        elif logged is None:
            category = "prediction_timestamp_unknown"
        elif logged < kickoff:
            category = "verified_pregame"
        elif logged > kickoff:
            category = "verified_posttipoff"
        else:
            category = "timestamp_equal_to_tipoff"
        counts[category] += 1
        if category != "verified_pregame":
            add_example(examples, category, {
                "id": row["id"],
                "game_id": row["game_id"],
                "game_time_utc": row["game_time_utc"],
                "pregame_logged_at": row["pregame_logged_at"],
                "has_final_score": (
                    row["home_score"] is not None
                    and row["away_score"] is not None
                ),
            })
    return {
        "database": str(path),
        "total_records": len(rows),
        "categories": dict(sorted(counts.items())),
        "examples": examples,
    }


def build_report(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
) -> dict:
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "football": verify_football(football_path),
        "nba": verify_nba(nba_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--football-db", type=Path, default=FOOTBALL_DB)
    parser.add_argument("--nba-db", type=Path, default=NBA_DB)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    report = build_report(args.football_db, args.nba_db)
    for league in ("football", "nba"):
        print(league.upper(), report[league]["categories"])
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"Timestamp report: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
