"""Persistence helpers for inference feature provenance."""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from collections import Counter
from datetime import datetime, timezone
from typing import Mapping

SCHEMA_VERSION = "feature-provenance-v1"

log = logging.getLogger(__name__)
_failure_lock = threading.Lock()
_capture_failures: Counter = Counter()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_utc(value: str | datetime | None) -> str | None:
    """Return one canonical UTC format (``isoformat`` with ``+00:00``).

    Accepts ``...Z``, ``+00:00`` and other offsets. Naive values are treated as
    UTC. Unparseable values raise ValueError rather than being stored as-is.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat()


def note_capture_failure(snapshot_kind: str) -> None:
    """Count a swallowed provenance-capture failure (shown in /admin/metrics)."""
    with _failure_lock:
        _capture_failures[snapshot_kind] += 1


def capture_failure_counts() -> dict[str, int]:
    with _failure_lock:
        return dict(sorted(_capture_failures.items()))


def reset_capture_failures() -> None:
    with _failure_lock:
        _capture_failures.clear()


def ensure_feature_provenance_table(connection: sqlite3.Connection) -> None:
    connection.execute("""
        CREATE TABLE IF NOT EXISTS feature_provenance (
            provenance_id       INTEGER PRIMARY KEY AUTOINCREMENT,
            league              TEXT NOT NULL,
            prediction_id       TEXT NOT NULL,
            snapshot_kind       TEXT NOT NULL,
            model_version       TEXT,
            schema_version      TEXT NOT NULL,
            feature_schema_hash  TEXT NOT NULL,
            feature_values_json TEXT,
            source_metadata_json TEXT,
            captured_at         TEXT NOT NULL,
            generated_at        TEXT NOT NULL,
            cutoff_at            TEXT,
            status               TEXT NOT NULL,
            missing_flags_json  TEXT,
            fallback_flags_json TEXT
        )
    """)
    connection.execute(
        """CREATE INDEX IF NOT EXISTS idx_feature_provenance_prediction
           ON feature_provenance (league, prediction_id, snapshot_kind)"""
    )
    columns = {
        row[1] for row in connection.execute("PRAGMA table_info(feature_provenance)")
    }
    if "dedup_key" not in columns:
        connection.execute("ALTER TABLE feature_provenance ADD COLUMN dedup_key TEXT")
    # One live vector per game and time bucket (plan WS2.1).
    connection.execute(
        """CREATE UNIQUE INDEX IF NOT EXISTS idx_feature_provenance_dedup
           ON feature_provenance (snapshot_kind, prediction_id, dedup_key)
           WHERE dedup_key IS NOT NULL"""
    )


def record_feature_provenance(
    connection: sqlite3.Connection,
    *,
    league: str,
    prediction_id: str,
    snapshot_kind: str,
    model_version: str | None,
    feature_values: Mapping[str, object] | None,
    source_metadata: Mapping[str, object] | None = None,
    captured_at: str | None = None,
    generated_at: str | None = None,
    cutoff_at: str | None = None,
    missing_flags: Mapping[str, object] | None = None,
    fallback_flags: Mapping[str, object] | None = None,
    dedup_key: str | None = None,
) -> bool:
    """Insert one provenance row; returns False when a dedup_key already exists.

    Timestamps are stored in one canonical UTC format (plan WS2.8).
    """
    ensure_feature_provenance_table(connection)
    missing_flags = dict(missing_flags or {})
    try:
        cutoff_at = normalize_utc(cutoff_at)
    except (TypeError, ValueError):
        # Never lose the prediction over a malformed deadline; record the gap.
        cutoff_at = None
        missing_flags["cutoff_unparseable"] = True
    values = dict(feature_values or {})
    schema = list(values.keys())
    schema_hash = hashlib.sha256(
        json.dumps(schema, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    status = "complete" if values else "incomplete"
    verb = "INSERT OR IGNORE" if dedup_key is not None else "INSERT"
    cursor = connection.execute(
        f"""{verb} INTO feature_provenance
           (league, prediction_id, snapshot_kind, model_version,
            schema_version, feature_schema_hash, feature_values_json,
            source_metadata_json, captured_at, generated_at, cutoff_at,
            status, missing_flags_json, fallback_flags_json, dedup_key)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            league,
            str(prediction_id),
            snapshot_kind,
            model_version,
            SCHEMA_VERSION,
            schema_hash,
            json.dumps(values, sort_keys=True) if values else None,
            json.dumps(dict(source_metadata or {}), sort_keys=True),
            normalize_utc(captured_at) or _now(),
            normalize_utc(generated_at) or _now(),
            cutoff_at,
            status,
            json.dumps(missing_flags, sort_keys=True),
            json.dumps(dict(fallback_flags or {}), sort_keys=True),
            dedup_key,
        ),
    )
    return cursor.rowcount == 1


def record_capture_run(
    connection: sqlite3.Connection,
    *,
    capture_kind: str,
    started_at: str,
    finished_at: str,
    candidate_games: int,
    live_games: int,
    vectors_written: int,
    duplicates: int,
    errors: int,
    note: str | None = None,
) -> None:
    """Append one row to the capture uptime log (plan WS4).

    Every scheduled run is logged, including runs with no live games, so gaps
    (laptop asleep, app stopped) are distinguishable from provider failures.
    """
    connection.execute("""
        CREATE TABLE IF NOT EXISTS capture_runs (
            run_id          INTEGER PRIMARY KEY AUTOINCREMENT,
            capture_kind    TEXT NOT NULL,
            started_at      TEXT NOT NULL,
            finished_at     TEXT NOT NULL,
            candidate_games INTEGER NOT NULL,
            live_games      INTEGER NOT NULL,
            vectors_written INTEGER NOT NULL,
            duplicates      INTEGER NOT NULL,
            errors          INTEGER NOT NULL,
            note            TEXT
        )
    """)
    connection.execute(
        """INSERT INTO capture_runs
           (capture_kind, started_at, finished_at, candidate_games, live_games,
            vectors_written, duplicates, errors, note)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            capture_kind,
            normalize_utc(started_at),
            normalize_utc(finished_at),
            candidate_games,
            live_games,
            vectors_written,
            duplicates,
            errors,
            note,
        ),
    )
