"""NBA benchmark report: us vs ESPN vs the market (NBA match plan 3.12).

Private: nothing here is shown on the site. Steps:
  1. Backfill nba_benchmarks for this season's settled games that have no
     row yet: ESPN's projection is gone after tip-off, so the first point of
     ESPN's in-game line stands in (espn_source 'first-play'); the market is
     the closing moneyline. Our number is the official logged pick, turned
     to the true home team (rows logged before the 2026-12-03 fix had the
     sides swapped); the corrected replay is reported alongside.
  2. Settle results (home_won) from the prediction log.
  3. Pre-game comparison on the games all three have: picks right, Brier,
     log loss, calibration of the favourite.
  4. Live comparison on the last --live N finished games: our live model's
     curve (rebuilt from NBA.com's play-by-play, as on the match page) vs
     ESPN's in-game line, Brier score per play, overall and by quarter.

Writes docs/reports/NBA_BENCHMARK.md.
Run from v4_web:  python scripts/nba_benchmark_report.py [--live 20] [--no-backfill]
"""

from __future__ import annotations

import argparse
import math
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB.parent))
sys.path.insert(0, str(WEB))

from constants import nba_tricode  # noqa: E402
from db_paths import nba_db_path  # noqa: E402

REPORT = WEB.parent / "docs" / "reports" / "NBA_BENCHMARK.md"
SEASON_START = "2026-10-01"


def metrics(rows):
    """rows: (P(home wins), home won 0/1)."""
    n = len(rows)
    if not n:
        return None
    acc = sum((p >= 0.5) == bool(y) for p, y in rows) / n
    brier = sum((p - y) ** 2 for p, y in rows) / n
    ll = -sum(math.log(max(p if y else 1 - p, 1e-9)) for p, y in rows) / n
    bins = defaultdict(list)
    for p, y in rows:
        fav = max(p, 1 - p)
        bins[min(4, int((fav - 0.5) / 0.1))].append((fav, int((p >= 0.5) == bool(y))))
    calib = "; ".join(f"{50 + 10 * b}–{60 + 10 * b}%: said {100 * sum(x[0] for x in v) / len(v):.0f}% → "
                      f"won {100 * sum(x[1] for x in v) / len(v):.0f}% ({len(v)})" for b, v in sorted(bins.items()))
    return {"n": n, "acc": 100 * acc, "brier": brier, "ll": ll, "calib": calib}


def backfill(conn) -> int:
    import espn_nba
    import nba_benchmark

    nba_benchmark.ensure_table(conn)
    have = {r[0] for r in conn.execute("SELECT game_id FROM nba_benchmarks")}
    rows = conn.execute(
        "SELECT game_id, home_team_id, away_team_id, home_win_prob, game_time_utc FROM predictions "
        "WHERE league='nba' AND game_time_utc >= ? AND home_score IS NOT NULL AND home_win_prob BETWEEN 0 AND 1 "
        "AND pregame_logged_at IS NOT NULL AND julianday(pregame_logged_at) < julianday(game_time_utc)",
        (SEASON_START,)).fetchall()
    added = 0
    for game_id, row_home, row_away, p, when in rows:
        if game_id in have:
            continue
        h, a = nba_tricode(row_home), nba_tricode(row_away)
        found = espn_nba.find_game(h, a, when)
        swapped = False
        if not found:
            found, swapped = espn_nba.find_game(a, h, when), True
        if not found:
            continue
        summary = espn_nba.summary(found["id"])
        if not summary:
            continue
        espn, source, market = nba_benchmark.espn_numbers(summary)
        if source == "projection":
            source = "projection-late"      # should not happen after tip-off; kept distinct
        ours = (1 - float(p)) if swapped else float(p)
        home, away = (a, h) if swapped else (h, a)
        nba_benchmark.upsert(conn, {"game_id": game_id, "game_time_utc": when, "home_code": home, "away_code": away,
                                    "our_home_prob": ours, "espn_home_prob": espn,
                                    "espn_source": f"backfill-{source}" if source else None,
                                    "market_home_prob": market, "home_won": None}, overwrite=False)
        added += 1
    return added


def settle(conn) -> None:
    """home_won for the true home team, from the scoreboard-oriented log."""
    for game_id, home_code in conn.execute("SELECT game_id, home_code FROM nba_benchmarks WHERE home_won IS NULL").fetchall():
        r = conn.execute("SELECT home_team_id, home_score, away_score FROM predictions WHERE game_id=? AND league='nba' "
                         "AND home_score IS NOT NULL", (game_id,)).fetchone()
        if not r:
            continue
        row_home_won = r[1] > r[2]
        won = row_home_won if nba_tricode(r[0]) == home_code else not row_home_won
        conn.execute("UPDATE nba_benchmarks SET home_won=? WHERE game_id=?", (int(won), game_id))
    conn.commit()


def live_comparison(conn, limit: int):
    """Brier per play: our live curve vs ESPN's line on the same plays."""
    import espn_nba
    import nba_match_view as mv
    from nba_api_client import build_snapshot_series, get_scheduled_game
    from nba_model import nba_model

    nba_model.setup()
    if not nba_model.loaded:
        return None
    games = conn.execute("SELECT b.game_id, b.game_time_utc, b.home_code, b.away_code, b.home_won FROM nba_benchmarks b "
                         "WHERE b.home_won IS NOT NULL ORDER BY b.game_time_utc DESC LIMIT ?", (limit,)).fetchall()
    ours_all, espn_all = defaultdict(list), defaultdict(list)
    used = 0
    for game_id, when, home, away, home_won in games:
        game = get_scheduled_game(game_id, game_date=str(when)[:10])
        found = espn_nba.find_game(home, away, when)
        summary = espn_nba.summary(found["id"]) if found else None
        if not game or not summary or game.get("home_tricode") != home:
            continue
        inputs = nba_model.live_inputs(game_id, game["home_team_id"], game["away_team_id"])
        series = build_snapshot_series(game_id, game["home_team_id"], home_elo=inputs["home_elo"],
                                       away_elo=inputs["away_elo"], is_playoffs=inputs["is_playoffs"],
                                       game=game, every_event=True)
        if not series:
            continue
        preds = nba_model.predict_live_batch([s["snapshot"] for s in series])
        curve = sorted((s["elapsed_sec"], p["home_win_prob"]) for s, p in zip(series, preds))
        j, ours = 0, curve[0][1]
        for play in summary.get("plays") or []:
            if play.get("espn_wp") is None:
                continue
            t = mv.elapsed(play.get("period"), play.get("clock"))
            while j < len(curve) and curve[j][0] <= t:
                ours = curve[j][1]
                j += 1
            q = min(int(play.get("period") or 1), 5)
            ours_all[q].append((ours - home_won) ** 2)
            espn_all[q].append((play["espn_wp"] - home_won) ** 2)
        used += 1
    if not used:
        return None
    out = {"games": used, "by_q": {}}
    for q in sorted(ours_all):
        out["by_q"][q] = (sum(ours_all[q]) / len(ours_all[q]), sum(espn_all[q]) / len(espn_all[q]), len(ours_all[q]))
    o = [x for v in ours_all.values() for x in v]
    e = [x for v in espn_all.values() for x in v]
    out["overall"] = (sum(o) / len(o), sum(e) / len(e), len(o))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", type=int, default=20, help="finished games for the live comparison (0 to skip)")
    ap.add_argument("--no-backfill", action="store_true")
    args = ap.parse_args()
    with closing(sqlite3.connect(nba_db_path())) as conn:
        import nba_benchmark
        nba_benchmark.ensure_table(conn)
        if not args.no_backfill:
            print(f"backfilled {backfill(conn)} games")
        settle(conn)
        rows = conn.execute("SELECT game_id, our_home_prob, espn_home_prob, espn_source, market_home_prob, home_won "
                            "FROM nba_benchmarks WHERE home_won IS NOT NULL").fetchall()
        replay = {r[0]: r[1] for r in conn.execute("SELECT game_id, corrected_home_prob FROM nba_corrected_replay")} \
            if conn.execute("SELECT name FROM sqlite_master WHERE name='nba_corrected_replay'").fetchone() else {}
        common = [r for r in rows if r[1] is not None and r[2] is not None and r[4] is not None]
        live = live_comparison(conn, args.live) if args.live else None

    sets = {
        "Us (official logged pick)": [(r[1], r[5]) for r in common],
        "Us (corrected replay where the sides were swapped)": [(replay.get(r[0], r[1]), r[5]) for r in common],
        "ESPN": [(r[2], r[5]) for r in common],
        "Market (closing line)": [(r[4], r[5]) for r in common],
    }
    sources = defaultdict(int)
    for r in common:
        sources[r[3]] += 1
    lines = ["# NBA benchmark: us vs ESPN vs the market (private)", "",
             f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}. Not shown on the site (owner decision D2).", "",
             f"Settled games with all three numbers: {len(common)} (ESPN source: {dict(sources)}). "
             "'first-play' means ESPN's projection was no longer available and the first point of its in-game "
             "line was used instead.", "",
             "## Pre-game", "",
             "| | Games | Picks right | Brier (lower is better) | Log loss |", "|---|---|---|---|---|"]
    for label, data in sets.items():
        m = metrics(data)
        if m:
            lines.append(f"| {label} | {m['n']} | {m['acc']:.1f}% | {m['brier']:.4f} | {m['ll']:.4f} |")
    lines += ["", "Calibration of the favourite (said → won):", ""]
    for label, data in sets.items():
        m = metrics(data)
        if m:
            lines.append(f"- **{label}:** {m['calib']}")
    lines += ["", "## In-game (live model)", ""]
    if live:
        lines += [f"Last {live['games']} finished games; Brier score averaged over every play ESPN rates. Our curve is "
                  "rebuilt after the game with today's team ratings and the correct sides, so it is a replay, not "
                  "what the page showed live (which, before 3 December, had home and away swapped).", "",
                  "| Period | Plays | Us | ESPN |", "|---|---|---|---|"]
        for q, (o, e, n) in live["by_q"].items():
            lines.append(f"| {'Q' + str(q) if q <= 4 else 'OT'} | {n} | {o:.4f} | {e:.4f} |")
        o, e, n = live["overall"]
        lines.append(f"| **All** | {n} | **{o:.4f}** | **{e:.4f}** |")
    else:
        lines.append("Not run (use --live N).")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf-8"))   # Windows consoles are not UTF-8
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
