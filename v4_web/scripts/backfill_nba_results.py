"""Settle every NBA prediction whose result was never saved (history plan H0).

Dry run by default: prints what it would save. With --apply it saves the
results and prints the record before and
after. Afterwards rerun scripts/replay_nba_corrected.py so the corrected
replay picks up the newly settled games.

Run from v4_web:  python scripts/backfill_nba_results.py [--apply]
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB.parent))
sys.path.insert(0, str(WEB))

import nba_predictions as pred_log  # noqa: E402
import nba_results_sweep  # noqa: E402
from db_paths import nba_db_path  # noqa: E402


def record(conn) -> str:
    pred_log.set_db(conn)
    s = pred_log.get_stats("all")
    return f"{s['correct']}/{s['played']} right ({s['accuracy']}%), Brier {s['avg_brier']}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="save the results (default: dry run)")
    args = ap.parse_args()
    with closing(sqlite3.connect(nba_db_path(), check_same_thread=False)) as conn:
        before = record(conn)
        report = nba_results_sweep.settle(conn, apply=args.apply)
        print(f"Checked {report['checked']} unsettled games")
        for line in report["settled"]:
            print(f"  {'saved' if args.apply else 'would save'} {line['game_id']}: "
                  f"{line['away']} {line['away_score']} @ {line['home']} {line['home_score']}")
        for key in ("not_final", "postponed", "not_found"):
            if report[key]:
                print(f"  {key.replace('_', ' ')}: {', '.join(report[key])}")
        print(f"Before: {before}")
        if args.apply:
            print(f"After:  {record(conn)}")
            print("Elo: the live app refreshes the ratings on its first results sweep after startup.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
