"""Create offline backups of the football and NBA SQLite databases.

Each backup uses SQLite's online backup API and is integrity-checked before it
is kept. Every run appends one line per database to ``backup-log.txt`` in the
output directory, so missed or failed days are visible. Backups older than
``--keep-days`` are pruned (only files this script created are touched).

Example:
    python v4_web/scripts/backup_databases.py --output-dir C:\\backups --keep-days 30

Run daily by Windows Task Scheduler; see register_backup_task.ps1.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database_maintenance import backup_database  # noqa: E402
from db_paths import football_db_path, nba_db_path  # noqa: E402

BACKUP_NAME = re.compile(r"^(football|nba)-predictions-(\d{8}T\d{6}Z)\.db$")
LOG_NAME = "backup-log.txt"


def prune_backups(output_dir: Path, keep_days: int, now: datetime) -> list[Path]:
    """Delete this script's backups older than keep_days; returns removed paths."""
    cutoff = now - timedelta(days=keep_days)
    removed = []
    for path in sorted(output_dir.glob("*-predictions-*.db")):
        match = BACKUP_NAME.match(path.name)
        if not match:
            continue
        taken = datetime.strptime(match.group(2), "%Y%m%dT%H%M%SZ").replace(
            tzinfo=timezone.utc
        )
        if taken < cutoff:
            path.unlink()
            removed.append(path)
    return removed


def run_backups(
    output_dir: Path,
    databases: dict[str, Path],
    keep_days: int,
    now: datetime | None = None,
) -> int:
    now = now or datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    output_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    lines = []
    for name, source in databases.items():
        destination = output_dir / f"{name}-predictions-{stamp}.db"
        try:
            backup_database(source, destination)
        except Exception as exc:  # keep going so one bad DB does not stop the other
            failures += 1
            lines.append(f"{now.isoformat()}\t{name}\tFAILED\t{source}\t{exc!r}")
            print(f"Backup FAILED for {name}: {exc!r}", file=sys.stderr)
            continue
        size = destination.stat().st_size
        lines.append(f"{now.isoformat()}\t{name}\tok\t{destination}\t{size} bytes")
        print(f"Backed up {name}: {destination}")
    # Prune only after a fully successful run, so failures never cost history.
    if failures == 0 and keep_days > 0:
        for path in prune_backups(output_dir, keep_days, now):
            lines.append(f"{now.isoformat()}\tprune\tok\t{path.name}\t")
    with (output_dir / LOG_NAME).open("a", encoding="utf-8") as log:
        log.write("\n".join(lines) + "\n")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory outside source control for backup files",
    )
    parser.add_argument(
        "--keep-days",
        type=int,
        default=30,
        help="Delete backups older than this many days (0 keeps everything)",
    )
    args = parser.parse_args()
    return run_backups(
        args.output_dir,
        {"football": football_db_path(), "nba": nba_db_path()},
        args.keep_days,
    )


if __name__ == "__main__":
    raise SystemExit(main())
