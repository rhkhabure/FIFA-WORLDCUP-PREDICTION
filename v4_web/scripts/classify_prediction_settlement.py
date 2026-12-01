"""Build a read-only inventory of prediction settlement and provenance issues.

The inventory is intentionally separate from repair. It classifies records,
keeps bounded examples, and never writes to either production database.

    python v4_web/scripts/classify_prediction_settlement.py
    python v4_web/scripts/classify_prediction_settlement.py --json-out inventory.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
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
MAX_EXAMPLES = 20


def parse_timestamp(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    return (
        parsed.replace(tzinfo=timezone.utc)
        if parsed.tzinfo is None
        else parsed.astimezone(timezone.utc)
    )


def read_rows(path: Path, query: str) -> list[sqlite3.Row]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


def _examples() -> dict[str, list[dict]]:
    return {}


def add_example(examples: dict[str, list[dict]], category: str, value: dict) -> None:
    examples.setdefault(category, [])
    if len(examples[category]) < MAX_EXAMPLES:
        examples[category].append(value)


def _summary(row: sqlite3.Row, league: str) -> dict:
    if league == "football":
        return {
            "match_id": row["match_id"],
            "home_team": row["home_team"],
            "away_team": row["away_team"],
            "kickoff_utc": row["kickoff_utc"],
            "league": row["league"],
        }
    return {
        "id": row["id"],
        "game_id": row["game_id"],
        "home_team": row["home_team"],
        "away_team": row["away_team"],
        "game_time_utc": row["game_time_utc"],
        "league": row["league"],
    }


def _finish(report: dict, counts: Counter, examples: dict[str, list[dict]]) -> dict:
    report["categories"] = dict(sorted(counts.items()))
    report["examples"] = {
        key: examples[key] for key in sorted(examples)
    }
    return report


def classify_football(path: Path, now: datetime) -> dict:
    rows = read_rows(path, "SELECT * FROM predictions ORDER BY kickoff_utc")
    cutoff = now - timedelta(hours=STALE_HOURS)
    duplicate_keys = Counter(
        (row["home_team"], row["away_team"], row["kickoff_utc"])
        for row in rows
    )
    counts: Counter = Counter()
    examples: dict[str, list[dict]] = _examples()

    for row in rows:
        summary = _summary(row, "football")
        has_home = row["actual_hg"] is not None
        has_away = row["actual_ag"] is not None
        has_scores = has_home and has_away
        has_result = row["actual_result"] is not None
        kickoff = parse_timestamp(row["kickoff_utc"])
        pre_logged = parse_timestamp(row["pre_logged_at"])
        duplicate = duplicate_keys[
            (row["home_team"], row["away_team"], row["kickoff_utc"])
        ] > 1
        anomaly_categories = []

        if has_result and row["actual_result"] not in {"H", "D", "A"}:
            anomaly_categories.append("invalid_result")
        if has_scores and not has_result:
            anomaly_categories.append("scores_missing_result")
        if has_result and not has_scores:
            anomaly_categories.append("result_missing_scores")
        if has_home != has_away:
            anomaly_categories.append("partial_scores")
        if kickoff and pre_logged and pre_logged > kickoff:
            anomaly_categories.append("prediction_after_kickoff")
        if kickoff and kickoff < cutoff and not has_scores and not has_result:
            anomaly_categories.append("stale_unsettled")
        if row["pre_dc_home"] is None or row["pre_dc_draw"] is None or row["pre_dc_away"] is None:
            anomaly_categories.append("missing_pre_probabilities")
        if row["adj_home"] is None or row["adj_draw"] is None or row["adj_away"] is None:
            anomaly_categories.append("missing_adjusted_probabilities")
        if duplicate:
            anomaly_categories.append("duplicate_logical_fixture")

        if has_result and has_scores and row["actual_result"] in {"H", "D", "A"}:
            counts["valid_settled"] += 1
        elif not has_result and not has_scores:
            counts["unsettled"] += 1

        for category in anomaly_categories:
            counts[category] += 1
            add_example(examples, category, summary)

    return _finish(
        {
            "database": str(path),
            "total_records": len(rows),
            "stale_threshold_hours": STALE_HOURS,
        },
        counts,
        examples,
    )


def classify_nba(path: Path, now: datetime) -> dict:
    rows = read_rows(
        path,
        "SELECT * FROM predictions WHERE league='nba' ORDER BY game_time_utc",
    )
    cutoff = now - timedelta(hours=STALE_HOURS)
    duplicate_ids = Counter(row["game_id"] for row in rows)
    counts: Counter = Counter()
    examples: dict[str, list[dict]] = _examples()

    for row in rows:
        summary = _summary(row, "nba")
        has_home = row["home_score"] is not None
        has_away = row["away_score"] is not None
        has_scores = has_home and has_away
        kickoff = parse_timestamp(row["game_time_utc"])
        logged = parse_timestamp(row["pregame_logged_at"])
        duplicate = duplicate_ids[row["game_id"]] > 1
        anomaly_categories = []

        if has_home != has_away:
            anomaly_categories.append("partial_scores")
        if has_scores and row["correct"] is None:
            anomaly_categories.append("completed_missing_correct")
        if has_scores and row["brier"] is None:
            anomaly_categories.append("completed_missing_brier")
        if row["correct"] is not None and row["correct"] not in (0, 1):
            anomaly_categories.append("invalid_correct_value")
        if kickoff is None and has_scores:
            anomaly_categories.append("completed_missing_game_timestamp")
        if logged is None and has_scores:
            anomaly_categories.append("completed_missing_prediction_timestamp")
        if kickoff and logged and logged > kickoff:
            anomaly_categories.append("prediction_after_tipoff")
        if kickoff and kickoff < cutoff and not has_scores:
            anomaly_categories.append("stale_unsettled")
        if row["home_win_prob"] is None or row["away_win_prob"] is None:
            anomaly_categories.append("missing_probabilities")
        elif abs(float(row["home_win_prob"]) + float(row["away_win_prob"]) - 1.0) > 0.00011:
            anomaly_categories.append("non_complementary_probabilities")
        if duplicate:
            anomaly_categories.append("duplicate_game_id")

        verified = (
            has_scores
            and kickoff is not None
            and logged is not None
            and logged < kickoff
            and "missing_probabilities" not in anomaly_categories
            and "non_complementary_probabilities" not in anomaly_categories
        )
        if verified:
            counts["valid_verified_settled"] += 1
        elif has_scores:
            counts["completed_unverified"] += 1
        else:
            counts["unsettled"] += 1

        for category in anomaly_categories:
            counts[category] += 1
            add_example(examples, category, summary)

    return _finish(
        {
            "database": str(path),
            "total_records": len(rows),
            "stale_threshold_hours": STALE_HOURS,
        },
        counts,
        examples,
    )


def build_inventory(
    football_path: Path = FOOTBALL_DB,
    nba_path: Path = NBA_DB,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    return {
        "generated_at_utc": now.isoformat(),
        "read_only": True,
        "football": classify_football(football_path, now),
        "nba": classify_nba(nba_path, now),
    }


def print_summary(inventory: dict) -> None:
    for league in ("football", "nba"):
        report = inventory[league]
        print(f"{league.upper()} ({report['total_records']} records)")
        for category, count in report["categories"].items():
            print(f"  {category}: {count}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--football-db", type=Path, default=FOOTBALL_DB)
    parser.add_argument("--nba-db", type=Path, default=NBA_DB)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    inventory = build_inventory(args.football_db, args.nba_db)
    print_summary(inventory)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(inventory, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"JSON inventory: {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
