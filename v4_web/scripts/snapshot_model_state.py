"""Create a reproducible Phase 1 snapshot of production model state.

The destination should be outside source control:

    python v4_web/scripts/snapshot_model_state.py --output-dir backups

The snapshot contains copied model artifacts, integrity-checked prediction
databases, and a JSON manifest. It does not import the web application or
modify production databases.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database_maintenance import backup_database, integrity_check
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from db_paths import football_db_path, nba_db_path  # noqa: E402


ROOT = Path(__file__).resolve().parents[2]
WEB_ROOT = ROOT / "v4_web"
FOOTBALL_MODEL_DIR = ROOT / "v4_backend" / "notebooks" / "v4_backend" / "models"
NBA_MODEL_DIR = WEB_ROOT / "nba" / "model"

PRODUCTION_DATABASES = {
    "football_predictions": football_db_path(),
    "nba_predictions": nba_db_path(),
}


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_value(*args: str) -> str | None:
    try:
        return subprocess.check_output(
            ["git", *args],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def sqlite_inventory(path: Path) -> dict:
    result = {
        "integrity_ok": integrity_check(path),
        "tables": {},
    }
    if not result["integrity_ok"]:
        return result
    connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    try:
        tables = connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for (table,) in tables:
            quoted = '"' + table.replace('"', '""') + '"'
            result["tables"][table] = connection.execute(
                f"SELECT COUNT(*) FROM {quoted}"
            ).fetchone()[0]
    finally:
        connection.close()
    return result


def record_file(path: Path, relative_to: Path) -> dict:
    relative_path = path.relative_to(relative_to).as_posix()
    if not path.is_file():
        return {
            "path": relative_path,
            "exists": False,
        }
    return {
        "path": relative_path,
        "exists": True,
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def copy_artifacts(
    source_dir: Path,
    destination_dir: Path,
    relative_to: Path,
) -> list[dict]:
    records = []
    if not source_dir.is_dir():
        return records
    for source in sorted(path for path in source_dir.rglob("*") if path.is_file()):
        relative = source.relative_to(source_dir)
        destination = destination_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        records.append(record_file(source, relative_to))
    return records


def create_snapshot(output_dir: Path) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    snapshot_dir = output_dir / f"model-state-{timestamp}"
    snapshot_dir.mkdir(parents=True, exist_ok=False)

    manifest = {
        "snapshot_version": 1,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "repository": str(ROOT),
        "git": {
            "revision": git_value("rev-parse", "HEAD"),
            "branch": git_value("branch", "--show-current"),
            "status_porcelain": git_value("status", "--short"),
        },
        "artifacts": {
            "football": copy_artifacts(
                FOOTBALL_MODEL_DIR,
                snapshot_dir / "artifacts" / "football",
                ROOT,
            ),
            "nba": copy_artifacts(
                NBA_MODEL_DIR,
                snapshot_dir / "artifacts" / "nba",
                ROOT,
            ),
            "football_priors": [],
        },
        "databases": {},
    }

    priors = ROOT / "v4_backend" / "v4_priors.json"
    if priors.is_file():
        destination = snapshot_dir / "artifacts" / "football" / priors.name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(priors, destination)
        manifest["artifacts"]["football_priors"].append(record_file(priors, ROOT))

    for name, source in PRODUCTION_DATABASES.items():
        record = record_file(source, ROOT)
        record["sqlite"] = sqlite_inventory(source) if source.is_file() else {
            "integrity_ok": False,
            "tables": {},
        }
        if source.is_file():
            destination = snapshot_dir / "databases" / f"{name}.db"
            backup_database(source, destination)
            record["backup"] = record_file(destination, snapshot_dir)
            record["backup"]["sqlite"] = sqlite_inventory(destination)
        manifest["databases"][name] = record

    manifest_path = snapshot_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return snapshot_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory outside source control for the snapshot",
    )
    args = parser.parse_args()
    snapshot = create_snapshot(args.output_dir)
    print(f"Created model-state snapshot: {snapshot}")
    print(f"Manifest: {snapshot / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
