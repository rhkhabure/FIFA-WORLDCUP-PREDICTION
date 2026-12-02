"""Side-by-side check of the K1 lineup-adjustment candidate (read-only).

For every prediction whose lineup adjustment was logged from ESPN, rebuild
the confirmed XIs from the cached ESPN summary, recompute v1 (today's live
code) and the K1 candidate from the same pre-match goal rates, and print
both, with scores for finished matches. Nothing is written to the database.

Usage (from v4_web):  python scripts/compare_lineup_k1.py [--markdown OUT.md]
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB.parent))
sys.path.insert(0, str(WEB))

import espn_lineups  # noqa: E402
from lineup_adjustment import compute_lineup_adjusted_odds, compute_lineup_adjusted_odds_k1  # noqa: E402
from predictions import DB_PATH, get_provider_api_cache  # noqa: E402

RESULT_INDEX = {"H": 0, "D": 1, "A": 2}


def score(probs, result):
    idx = RESULT_INDEX[result]
    p = [x / 100 for x in probs]
    return (sum((p[i] - (1 if i == idx else 0)) ** 2 for i in range(3)),
            -math.log(max(p[idx], 1e-6)))


def lineups_for(row):
    event = espn_lineups.find_event(row["home_team"], row["away_team"], row["league"], row["kickoff_utc"])
    if not event:
        return None
    cached = get_provider_api_cache(f"espn:summary:{event['slug']}:{event['id']}")
    return espn_lineups.parse_summary(cached["payload"]) if cached else None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    connection = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        """SELECT * FROM predictions WHERE adj_status='complete' AND adj_source='espn'
           AND pre_dc_lam IS NOT NULL ORDER BY kickoff_utc""").fetchall()

    lines = ["| Match | Logged v1 (H/D/A) | Recomputed v1 | K1 | v1 absent | K1 absent | K1 ignored (left club) | Result |",
             "|---|---|---|---|---|---|---|---|"]
    totals = {"n": 0, "v1": [0.0, 0.0], "k1": [0.0, 0.0], "base": [0.0, 0.0]}
    for row in rows:
        lineup = lineups_for(row)
        if not lineup:
            lines.append(f"| {row['home_team']} v {row['away_team']} | lineup not cached | | | | | | |")
            continue
        base = (row["pre_dc_lam"], row["pre_dc_mu"])
        v1, _, _ = compute_lineup_adjusted_odds(row["home_team"], row["away_team"], lineup["home_players"],
                                                lineup["away_players"], *base)
        k1, _, _, details = compute_lineup_adjusted_odds_k1(
            row["home_team"], row["away_team"], lineup["home_players"], lineup["away_players"],
            *base, league=row["league"])
        logged = [row["adj_home"], row["adj_draw"], row["adj_away"]]
        v1_absent = json.loads(row["absent_home"] or "[]") + json.loads(row["absent_away"] or "[]")
        k1_absent = details["home"]["absent"] + details["away"]["absent"]
        departed = details["home"]["departed"] + details["away"]["departed"]
        unchecked = details["home"]["unchecked"] + details["away"]["unchecked"]
        result = row["actual_result"] if row["actual_result"] in RESULT_INDEX else None
        if result:
            totals["n"] += 1
            for key, probs in (("v1", logged), ("k1", k1),
                               ("base", [row["pre_dc_home"], row["pre_dc_draw"], row["pre_dc_away"]])):
                brier, logloss = score(probs, result)
                totals[key][0] += brier
                totals[key][1] += logloss
        fmt = lambda p: "/".join(f"{x:.1f}" for x in p)  # noqa: E731
        lines.append(
            f"| {row['home_team']} v {row['away_team']} ({row['kickoff_utc'][:10]}) | {fmt(logged)} | {fmt(v1)} | "
            f"{fmt(k1)} | {', '.join(v1_absent) or '—'} | {', '.join(k1_absent) or '—'} | "
            f"{', '.join(departed) or '—'}{' (squad unavailable: ' + ', '.join(unchecked) + ')' if unchecked else ''} | "
            f"{result or 'not played'} |")

    n = totals["n"]
    summary = [f"Matches with a logged ESPN adjustment: {len(rows)}; finished: {n}."]
    if n:
        for key, label in (("base", "No adjustment"), ("v1", "v1 (live)"), ("k1", "K1 candidate")):
            summary.append(f"- {label}: Brier {totals[key][0] / n:.4f}, log loss {totals[key][1] / n:.4f}")
        summary.append("Too few finished matches to judge; this checks the mechanics, not the benefit.")
    report = "\n".join(summary + [""] + lines)
    print(report)
    if args.markdown:
        args.markdown.write_text(report + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
