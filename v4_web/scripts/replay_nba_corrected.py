"""NBA corrected replay (owner decision B, 2026-12-03).

Until 2026-12-03 the ScoreboardV3 parser swapped home and away, so every NBA
pre-game forecast this season gave the +100 Elo home advantage to the AWAY
team. The logged forecasts are immutable and stay as they are. This script
replays them with the correct sides and stores the result separately, as a
clearly labelled "corrected replay".

Method (exact for the Elo-only pre-game model):
  logged p   = P(row home wins) = 1 / (1 + 10^((E_away - (E_home + 100)) / 400))
  => d       = E_rowhome - E_rowaway = 400 * log10(p / (1 - p)) - 100
  The row's "home" team was really the away team, so the true home team's
  Elo edge is -d, and with home advantage on the right side:
  corrected P(true home wins) = 1 / (1 + 10^((d - 100) / 400))
The 15 rows that saved their Elo inputs check the inversion.

Only rows ESPN confirms as swapped (same game, sides reversed) are replayed.
Writes table nba_corrected_replay in the NBA database (the predictions table
is not touched) and docs/reports/NBA_CORRECTED_REPLAY.md.

Run from v4_web:  python scripts/replay_nba_corrected.py [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB.parent))
sys.path.insert(0, str(WEB))

from constants import nba_tricode  # noqa: E402
from db_paths import nba_db_path  # noqa: E402
from nba_model import HOME_ADVANTAGE  # noqa: E402

REPORT = WEB.parent / "docs" / "reports" / "NBA_CORRECTED_REPLAY.md"
SEASON_START = "2026-10-01"
METHOD = "elo-inversion-v1"


def logged_gap(p: float) -> float:
    """Elo(row home) - Elo(row away) implied by a logged home probability."""
    p = min(max(p, 1e-6), 1 - 1e-6)
    return 400 * math.log10(p / (1 - p)) - HOME_ADVANTAGE


def corrected_home_prob(p_logged_row_home: float) -> float:
    """P(true home wins) with home advantage on the true home team."""
    d = logged_gap(p_logged_row_home)
    return 1 / (1 + 10 ** ((d - HOME_ADVANTAGE) / 400))


def metrics(rows: list[tuple[float, int]]) -> dict:
    """rows: (P(team A wins), 1 if team A won). Accuracy, Brier, log loss,
    calibration in 5 bins of the favourite's probability, and 70%+ check."""
    n = len(rows)
    if not n:
        return {"n": 0}
    acc = sum(1 for p, y in rows if (p >= 0.5) == bool(y)) / n
    brier = sum((p - y) ** 2 for p, y in rows) / n
    ll = -sum(math.log(max(p if y else 1 - p, 1e-9)) for p, y in rows) / n
    fav = [(max(p, 1 - p), int((p >= 0.5) == bool(y))) for p, y in rows]
    bins = defaultdict(list)
    for prob, won in fav:
        bins[min(4, int((prob - 0.5) / 0.1))].append((prob, won))
    calib = [{"range": f"{50 + 10 * b}–{60 + 10 * b}%", "n": len(v),
              "said": round(100 * sum(x[0] for x in v) / len(v), 1),
              "won": round(100 * sum(x[1] for x in v) / len(v), 1)} for b, v in sorted(bins.items())]
    conf = [x for x in fav if x[0] >= 0.70]
    return {"n": n, "accuracy": round(100 * acc, 1), "brier": round(brier, 4), "log_loss": round(ll, 4),
            "calibration": calib,
            "confident": len(conf), "confident_said": round(100 * sum(x[0] for x in conf) / len(conf), 1) if conf else None,
            "confident_won": round(100 * sum(x[1] for x in conf) / len(conf), 1) if conf else None}


def main() -> int:
    import espn_nba

    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    db = nba_db_path()
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute(
            "SELECT game_id, home_team_id, away_team_id, home_win_prob, home_score, away_score, game_time_utc, "
            "pregame_logged_at FROM predictions WHERE league='nba' AND game_time_utc >= ? AND home_win_prob "
            "BETWEEN 0 AND 1 AND pregame_logged_at IS NOT NULL AND julianday(pregame_logged_at) < julianday(game_time_utc) "
            "ORDER BY game_time_utc", (SEASON_START,)).fetchall()
        prov = {r[0]: json.loads(r[1] or "{}") for r in conn.execute(
            "SELECT prediction_id, feature_values_json FROM feature_provenance WHERE snapshot_kind='nba_pregame'")}

    # Check the inversion on rows that saved their Elo inputs.
    checks = []
    for game_id, *_rest in rows:
        f = prov.get(game_id) or {}
        if "elo_diff" in f:
            p = next(r[3] for r in rows if r[0] == game_id)
            # Bug-era rows saved the Elo gap from the true home side; a game whose venue
            # changed after saving (NBA Cup knockouts) saved it from the row's side.
            d = float(f["elo_diff"])
            checks.append(min(abs(logged_gap(p) - d), abs(logged_gap(p) + d)))
    print(f"inversion check on {len(checks)} rows with saved Elo: max error {max(checks, default=0):.2f} Elo points")

    boards: dict[str, list] = {}
    replay, as_logged, corrected, skipped = [], [], [], defaultdict(int)
    for game_id, home_id, away_id, p, hs, as_, when, logged_at in rows:
        date = espn_nba.us_date(when)
        if date not in boards:
            boards[date] = espn_nba.scoreboard(date) or []
        h, a = nba_tricode(home_id), nba_tricode(away_id)
        swapped = any(g["home"]["code"] == a and g["away"]["code"] == h for g in boards[date])
        straight = any(g["home"]["code"] == h and g["away"]["code"] == a for g in boards[date])
        if not swapped:
            skipped["sides already correct" if straight else "no ESPN match"] += 1
            continue
        true_home, true_away = away_id, home_id
        p_true_home = corrected_home_prob(float(p))
        settled = hs is not None and as_ is not None
        true_home_won = (as_ > hs) if settled else None          # row scores follow the row's (swapped) sides
        replay.append({"game_id": game_id, "true_home_team_id": true_home, "true_away_team_id": true_away,
                       "logged_row_home_prob": float(p), "corrected_home_prob": round(p_true_home, 4),
                       "true_home_won": None if true_home_won is None else int(true_home_won),
                       "game_time_utc": when})
        if settled:
            # As logged: P(row home = true away wins); outcome: did true away win?
            as_logged.append((float(p), int(not true_home_won)))
            corrected.append((p_true_home, int(true_home_won)))

    m_logged, m_corr = metrics(as_logged), metrics(corrected)
    print(f"replayed {len(replay)} games ({len(corrected)} settled); skipped {dict(skipped)}")
    print("as logged:        ", {k: m_logged.get(k) for k in ("n", "accuracy", "brier", "log_loss", "confident", "confident_said", "confident_won")})
    print("corrected replay: ", {k: m_corr.get(k) for k in ("n", "accuracy", "brier", "log_loss", "confident", "confident_said", "confident_won")})

    if not args.dry_run:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS nba_corrected_replay (
                game_id TEXT PRIMARY KEY, true_home_team_id INTEGER, true_away_team_id INTEGER,
                logged_row_home_prob REAL, corrected_home_prob REAL, true_home_won INTEGER,
                game_time_utc TEXT, method TEXT, replayed_at TEXT)""")
            conn.executemany(
                "INSERT OR REPLACE INTO nba_corrected_replay VALUES (?,?,?,?,?,?,?,?,?)",
                [(r["game_id"], r["true_home_team_id"], r["true_away_team_id"], r["logged_row_home_prob"],
                  r["corrected_home_prob"], r["true_home_won"], r["game_time_utc"], METHOD, now) for r in replay])
        write_report(m_logged, m_corr, len(replay), dict(skipped), checks)
        print(f"wrote nba_corrected_replay ({len(replay)} rows) and {REPORT}")
    return 0


def write_report(m_logged: dict, m_corr: dict, replayed: int, skipped: dict, checks: list) -> None:
    lines = ["# NBA corrected replay (option B)", "",
             f"Generated {datetime.now().strftime('%Y-%m-%d %H:%M')}.", "",
             "Until 2026-12-03 the NBA.com date-scoreboard parser swapped home and away, so this season's "
             "pre-game forecasts gave the +100 Elo home advantage to the away team. The logged forecasts are "
             "unchanged. This replay recomputes each one with the correct sides, by inverting the Elo formula "
             f"(exact for the Elo-only model; checked on {len(checks)} games that saved their Elo inputs, max error "
             f"{max(checks, default=0):.2f} Elo points).", "",
             f"Games replayed: {replayed}. Skipped: {skipped or 'none'}.", "",
             "| | Games | Picks right | Brier | Log loss | 70%+ favourites: said / won |",
             "|---|---|---|---|---|---|"]
    for label, m in (("As logged (swapped)", m_logged), ("Corrected replay", m_corr)):
        if m.get("n"):
            lines.append(f"| {label} | {m['n']} | {m['accuracy']}% | {m['brier']} | {m['log_loss']} | "
                         f"{m['confident_said']}% / {m['confident_won']}% ({m['confident']}) |")
    lines += ["", "Calibration of the favourite (said → won):", ""]
    for label, m in (("As logged", m_logged), ("Corrected replay", m_corr)):
        if m.get("n"):
            lines.append(f"- **{label}:** " + "; ".join(f"{c['range']}: {c['said']}% → {c['won']}% ({c['n']})"
                                                      for c in m["calibration"]))
    lines += ["", "The replay is an evaluation of what the model would have said with the right sides, not a "
              "forecast made before the games; it is labelled as such wherever it is shown."]
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
