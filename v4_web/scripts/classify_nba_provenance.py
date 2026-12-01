"""Create a read-only NBA timestamp provenance manifest."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import nba_db_path  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = nba_db_path()


def parse_timestamp(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed


def read_rows(path: Path) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(
            "SELECT * FROM predictions WHERE league='nba' ORDER BY game_id"
        ).fetchall()
    finally:
        connection.close()


def source_urls(game_id: object, game_time: object) -> dict:
    game = str(game_id or "")
    date = str(game_time or "")[:10]
    return {
        "nba_primary_box_score": f"https://www.nba.com/game/{game}",
        "nba_primary_schedule": f"https://www.nba.com/schedule?date={date}",
        "espn_secondary": f"https://www.espn.com/nba/game/_/gameId/{game}",
    }


def classify(row: sqlite3.Row, now: datetime) -> dict:
    game_time = parse_timestamp(row["game_time_utc"])
    prediction_time = parse_timestamp(row["pregame_logged_at"])
    if not game_time:
        game_status = "quarantined"
        game_reason = "official_game_time_required"
    else:
        game_status = "verified"
        game_reason = "persisted_game_time_present"

    if not prediction_time:
        prediction_status = "quarantined"
        prediction_reason = "application_prediction_timestamp_missing"
    elif game_time and prediction_time < game_time:
        prediction_status = "verified"
        prediction_reason = "prediction_precedes_game_time"
    else:
        prediction_status = "quarantined"
        prediction_reason = "prediction_time_not_verified_pregame"

    return {
        "game_id": row["game_id"],
        "home_team": row["home_team"],
        "away_team": row["away_team"],
        "game_time_utc": row["game_time_utc"],
        "pregame_logged_at": row["pregame_logged_at"],
        "game_time_status": game_status,
        "game_time_reason": game_reason,
        "prediction_time_status": prediction_status,
        "prediction_time_reason": prediction_reason,
        "source_urls": source_urls(row["game_id"], row["game_time_utc"]),
        "safe_for_feedback_evaluation": (
            game_status == "verified"
            and prediction_status == "verified"
        ),
        "generated_at_utc": now.isoformat(),
    }


def build_manifest(path: Path, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    records = [classify(row, now) for row in read_rows(path)]
    return {
        "generated_at_utc": now.isoformat(),
        "read_only": True,
        "source_policy": {
            "game_time_primary": "NBA.com official schedule or box score",
            "secondary_corroboration": "ESPN",
            "prediction_time_primary": "application logs and persisted application timestamps",
        },
        "total_records": len(records),
        "game_time_groups": dict(sorted(
            Counter(
                f"{item['game_time_status']}:{item['game_time_reason']}"
                for item in records
            ).items()
        )),
        "prediction_time_groups": dict(sorted(
            Counter(
                f"{item['prediction_time_status']}:{item['prediction_time_reason']}"
                for item in records
            ).items()
        )),
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Create a read-only NBA timestamp provenance manifest."
    )
    parser.add_argument("--nba-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--json-out", type=Path, required=True)
    args = parser.parse_args()

    manifest = build_manifest(args.nba_db)
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print(json.dumps({
        "read_only": True,
        "total_records": manifest["total_records"],
        "game_time_groups": manifest["game_time_groups"],
        "prediction_time_groups": manifest["prediction_time_groups"],
        "output": str(args.json_out),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
