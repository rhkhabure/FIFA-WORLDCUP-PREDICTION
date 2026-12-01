"""Persistence helpers for inference feature provenance."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from typing import Mapping

SCHEMA_VERSION = "feature-provenance-v1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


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
) -> None:
    ensure_feature_provenance_table(connection)
    values = dict(feature_values or {})
    schema = list(values.keys())
    schema_hash = hashlib.sha256(
        json.dumps(schema, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    status = "complete" if values else "incomplete"
    connection.execute(
        """INSERT INTO feature_provenance
           (league, prediction_id, snapshot_kind, model_version,
            schema_version, feature_schema_hash, feature_values_json,
            source_metadata_json, captured_at, generated_at, cutoff_at,
            status, missing_flags_json, fallback_flags_json)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            league,
            str(prediction_id),
            snapshot_kind,
            model_version,
            SCHEMA_VERSION,
            schema_hash,
            json.dumps(values, sort_keys=True) if values else None,
            json.dumps(dict(source_metadata or {}), sort_keys=True),
            captured_at or _now(),
            generated_at or _now(),
            cutoff_at,
            status,
            json.dumps(dict(missing_flags or {}), sort_keys=True),
            json.dumps(dict(fallback_flags or {}), sort_keys=True),
        ),
    )
