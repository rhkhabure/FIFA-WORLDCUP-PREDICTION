"""Drift tooling gates (plan WS3)."""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

WEB_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB_ROOT))
sys.path.insert(0, str(WEB_ROOT / "scripts"))

from feature_provenance import record_feature_provenance
from audit_data_feature_quality import feature_provenance_quality
from build_feature_baseline import build_baseline, select_split
from monitor_feature_drift import PSI_FAIL, PSI_WARN, _classify, monitor
from validate_phase5_remediation import cutoff_ordering_gate, drift_report_gate

KIND = "football_live_neural"
MODEL = "football-v4"
SPLIT = {
    "method": "group_shuffle_two_stage",
    "group_col": "match_id",
    "seed": 42,
    "test_size": 0.2,
    "val_size": 0.25,
    "subset": "train",
}


class DriftFixture(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self._dir.name)
        rng = np.random.default_rng(7)
        n = 6000
        frame = pd.DataFrame({
            "match_id": np.repeat(np.arange(n // 20), 20),
            "x": rng.normal(0.0, 1.0, n),
            "flag": np.zeros(n),
        })
        self.source = self.root / "train.csv"
        frame.to_csv(self.source, index=False)

    def tearDown(self):
        self._dir.cleanup()

    def baseline(self, known_skews=None):
        data = build_baseline(
            self.source, ["x", "flag"], "test-v1", "fixture",
            split_spec=SPLIT, known_skews=known_skews,
        )
        path = self.root / "baseline.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return path, data

    def db(self, x_values, *, games=40, flag=0.0, fallback_every=0):
        path = self.root / "runtime.db"
        path.unlink(missing_ok=True)
        connection = sqlite3.connect(path)
        for i, x in enumerate(x_values):
            record_feature_provenance(
                connection,
                league="pl",
                prediction_id=f"g{i % games}",
                snapshot_kind=KIND,
                model_version=MODEL,
                feature_values={"x": float(x), "flag": flag},
                fallback_flags=(
                    {"possession_default": True}
                    if fallback_every and i % fallback_every == 0 else {}
                ),
            )
        connection.commit()
        schema = connection.execute(
            "SELECT feature_schema_hash FROM feature_provenance LIMIT 1"
        ).fetchone()[0]
        connection.close()
        return path, schema

    def run_monitor(self, db, baseline, schema, **kwargs):
        return monitor(
            db, baseline, snapshot_kind=KIND, model_version=MODEL,
            schema_hash=schema, **kwargs,
        )


class BaselineTests(DriftFixture):
    def test_baseline_records_split_hash_and_subset_rows(self):
        _, data = self.baseline()
        frame = pd.read_csv(self.source)
        self.assertEqual(data["rows"], len(select_split(frame, SPLIT)))
        self.assertLess(data["rows"], data["source_rows"])
        self.assertEqual(len(data["split_sha256"]), 64)

    def test_unknown_known_skew_is_rejected(self):
        with self.assertRaises(ValueError):
            self.baseline(known_skews=["not_a_feature"])


class MonitorTests(DriftFixture):
    def test_same_distribution_passes(self):
        baseline, _ = self.baseline()
        db, schema = self.db(np.random.default_rng(1).normal(0, 1, 600))
        report = self.run_monitor(db, baseline, schema)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["distinct_games"], 40)
        self.assertTrue(report["features"]["flag"]["constant_in_training"])
        self.assertIsNone(report["features"]["flag"]["psi"])

    def test_drifted_distribution_fails(self):
        baseline, _ = self.baseline()
        db, schema = self.db(np.random.default_rng(1).normal(2.0, 1, 600))
        report = self.run_monitor(db, baseline, schema)
        self.assertEqual(report["features"]["x"]["status"], "fail")
        self.assertEqual(report["status"], "fail")

    def test_too_few_distinct_games_blocks(self):
        baseline, _ = self.baseline()
        db, schema = self.db(np.random.default_rng(1).normal(0, 1, 600), games=5)
        report = self.run_monitor(db, baseline, schema)
        self.assertEqual(report["features"]["x"]["status"], "insufficient")
        self.assertEqual(report["status"], "blocked")

    def test_live_vector_minimum_blocks(self):
        baseline, _ = self.baseline()
        db, schema = self.db(np.random.default_rng(1).normal(0, 1, 100))
        report = self.run_monitor(db, baseline, schema, min_vectors=200)
        self.assertEqual(report["status"], "blocked")

    def test_constant_feature_out_of_range_fails(self):
        baseline, _ = self.baseline()
        db, schema = self.db(np.random.default_rng(1).normal(0, 1, 600), flag=1.0)
        report = self.run_monitor(db, baseline, schema)
        self.assertEqual(report["features"]["flag"]["status"], "fail")

    def test_known_skew_reports_and_blocks_only_promotion(self):
        baseline, _ = self.baseline(known_skews=["x"])
        db, schema = self.db(np.random.default_rng(1).normal(2.0, 1, 600))
        report = self.run_monitor(db, baseline, schema)
        self.assertEqual(report["features"]["x"]["status"], "known_skew")
        self.assertEqual(report["status"], "pass_with_known_skews")
        self.assertEqual(report["promotion_blocked_by_known_skews"], ["x"])

    def test_fallback_vectors_excluded_by_default(self):
        baseline, _ = self.baseline()
        db, schema = self.db(
            np.random.default_rng(1).normal(0, 1, 600), fallback_every=3
        )
        report = self.run_monitor(db, baseline, schema)
        self.assertEqual(report["excluded_fallback_rows"], 200)
        self.assertEqual(report["vectors"], 400)

    def test_other_schema_is_not_pooled(self):
        baseline, _ = self.baseline()
        db, _ = self.db(np.random.default_rng(1).normal(0, 1, 600))
        report = self.run_monitor(db, baseline, "different-schema")
        self.assertEqual(report["vectors"], 0)
        self.assertEqual(report["status"], "blocked")

    def test_filters_are_required(self):
        baseline, _ = self.baseline()
        db, schema = self.db([0.0])
        with self.assertRaises(ValueError):
            monitor(db, baseline, snapshot_kind=KIND, model_version="", schema_hash=schema)

    def test_missing_rate_is_a_real_rate(self):
        baseline, _ = self.baseline()
        db, schema = self.db(np.random.default_rng(1).normal(0, 1, 600))
        connection = sqlite3.connect(db)
        connection.execute(
            "UPDATE feature_provenance SET feature_values_json='{\"flag\": 0.0, \"x\": null}' "
            "WHERE provenance_id <= 60"
        )
        connection.commit()
        connection.close()
        report = self.run_monitor(db, baseline, schema)
        self.assertAlmostEqual(report["features"]["x"]["missing_rate"], 0.1)


class ThresholdTests(unittest.TestCase):
    def _report(self, psi, violation_rate=0.0):
        return {
            "distinct_games": 40, "minimum_distinct_games": 30,
            "observations": 400, "minimum_vectors": 0,
            "range_violation_rate": violation_rate, "psi": psi,
        }

    def test_psi_bands(self):
        self.assertEqual(_classify(self._report(PSI_WARN - 0.001), False), "pass")
        self.assertEqual(_classify(self._report(PSI_WARN), False), "warn")
        self.assertEqual(_classify(self._report(PSI_FAIL), False), "warn")
        self.assertEqual(_classify(self._report(PSI_FAIL + 0.001), False), "fail")

    def test_range_violations_over_one_percent_fail(self):
        self.assertEqual(_classify(self._report(0.0, 0.01), False), "pass")
        self.assertEqual(_classify(self._report(0.0, 0.011), False), "fail")


class ValidatorGateTests(unittest.TestCase):
    def test_empty_provenance_is_not_measurable(self):
        gate = cutoff_ordering_gate({"status": "persisted", "cutoff_ordering_checked": 0})
        self.assertEqual(gate["status"], "not_measurable")

    def test_pregame_row_generated_before_kickoff_is_not_a_violation(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            path = Path(directory) / "p.db"
            connection = sqlite3.connect(path)
            for generated in ("2026-12-06T18:00:00+00:00", "2026-12-06T20:30:00+00:00"):
                record_feature_provenance(
                    connection, league="pl", prediction_id="m1",
                    snapshot_kind="football_pre_lineup", model_version="dc",
                    feature_values={"a": 1}, generated_at=generated,
                    cutoff_at="2026-12-06T20:00:00Z",
                )
            connection.commit()
            connection.close()
            quality = feature_provenance_quality(path)
        self.assertEqual(quality["cutoff_ordering_checked"], 2)
        self.assertEqual(quality["generated_after_cutoff_violations"], 1)
        self.assertEqual(cutoff_ordering_gate(quality)["status"], "fail")

    def test_unfiltered_or_blocked_drift_report_does_not_count(self):
        filters = {"snapshot_kind": KIND, "model_version": MODEL, "feature_schema_hash": "h"}
        self.assertTrue(drift_report_gate({"status": "pass", "filters": filters}))
        self.assertTrue(drift_report_gate({"status": "pass_with_known_skews", "filters": filters}))
        self.assertFalse(drift_report_gate({"status": "complete"}))
        self.assertFalse(drift_report_gate({"status": "blocked", "filters": filters}))
        self.assertFalse(drift_report_gate({"status": "fail", "filters": filters}))


if __name__ == "__main__":
    unittest.main()
