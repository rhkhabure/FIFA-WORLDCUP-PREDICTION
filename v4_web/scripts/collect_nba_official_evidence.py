"""Collect NBA.com game-time evidence without modifying prediction data."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import nba_db_path  # noqa: E402

DEFAULT_DB = nba_db_path()
DEFAULT_ENDPOINT = (
    "https://cdn.nba.com/static/json/liveData/boxscore/{game_id}_boxscore.json"
)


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


def read_targets(path: Path) -> list[dict]:
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            """SELECT game_id, home_team, away_team, game_time_utc
               FROM predictions
               WHERE league='nba' AND (game_time_utc IS NULL OR game_time_utc='')
               ORDER BY game_id"""
        ).fetchall()
    finally:
        connection.close()
    return [dict(row) for row in rows]


def extract_game_time(payload: dict) -> str | None:
    game = payload.get("game", payload)
    if not isinstance(game, dict):
        return None
    for key in ("gameTimeUTC", "game_time_utc"):
        parsed = parse_utc(game.get(key))
        if parsed:
            return parsed.isoformat()
    return None


def competition_type(game_id: str) -> str:
    prefix = game_id[:3]
    return {
        "001": "preseason",
        "002": "regular_season",
        "003": "all_star",
        "004": "playoffs",
    }.get(prefix, "special_event")


def fetch_json(url: str, timeout: float = 20.0) -> tuple[dict | None, str | None]:
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "FIFA-WORLDCUP-PREDICTION provenance audit",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read()
        return json.loads(body.decode("utf-8")), body.decode("utf-8")
    except (HTTPError, URLError, TimeoutError, ValueError, UnicodeDecodeError):
        return None, None


def collect(
    db_path: Path,
    output_dir: Path,
    *,
    limit: int | None = None,
    delay_seconds: float = 1.0,
    fetch: bool = False,
) -> dict:
    targets = read_targets(db_path)
    if limit is not None:
        targets = targets[:limit]
    output_dir.mkdir(parents=True, exist_ok=True)
    records = []
    for index, target in enumerate(targets):
        game_id = str(target["game_id"])
        url = DEFAULT_ENDPOINT.format(game_id=game_id)
        record = {
            "game_id": game_id,
            "home_team": target["home_team"],
            "away_team": target["away_team"],
            "primary_source": "nba.com",
            "primary_url": f"https://www.nba.com/game/{game_id}",
            "request_url": url,
            "competition_type": competition_type(game_id),
            "evidence_retrieved_at": datetime.now(timezone.utc).isoformat(),
            "status": "not_fetched",
        }
        if fetch:
            payload, raw = fetch_json(url)
            if payload is None or raw is None:
                record["status"] = "fetch_failed"
            else:
                game_time = extract_game_time(payload)
                raw_path = output_dir / f"{game_id}.json"
                raw_path.write_text(raw, encoding="utf-8")
                record.update({
                    "status": "verified" if game_time else "missing_game_time",
                    "official_game_time_utc": game_time,
                    "raw_response_path": str(raw_path),
                    "raw_response_sha256": hashlib.sha256(
                        raw.encode("utf-8")
                    ).hexdigest(),
                })
            if index + 1 < len(targets):
                time.sleep(max(0.0, delay_seconds))
        records.append(record)
    return {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "source": "nba.com",
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect NBA.com evidence for missing NBA game times."
    )
    parser.add_argument("--nba-db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--delay-seconds", type=float, default=1.0)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--evidence-json", type=Path, required=True)
    args = parser.parse_args()

    manifest = collect(
        args.nba_db,
        args.output_dir,
        limit=args.limit,
        delay_seconds=args.delay_seconds,
        fetch=args.fetch,
    )
    args.evidence_json.parent.mkdir(parents=True, exist_ok=True)
    args.evidence_json.write_text(
        json.dumps(manifest, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    print(json.dumps({
        "read_only": True,
        "records": len(manifest["records"]),
        "fetched": sum(
            record["status"] != "not_fetched"
            for record in manifest["records"]
        ),
        "verified": sum(
            record["status"] == "verified"
            for record in manifest["records"]
        ),
        "output": str(args.evidence_json),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
