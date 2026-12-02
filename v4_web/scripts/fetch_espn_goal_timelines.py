"""Fetch real goal timelines for the five leagues from ESPN's public scoreboard.

Plan P6.3: the live football network was trained with every goal placed at
minute 44 or 75. Understat (the original source) is down, and soccerdata's
Understat match reader no longer parses the site. ESPN's scoreboard returns
each goal with its minute and the team credited (own goals are credited to the
team that benefits), one request per league per month.

Raw responses are cached in data/espn_scoreboards/ (git-ignored); a cached
month is not fetched again unless it is the current month or --refresh is
given. The parsed output is data/football_timelines/espn_matches.parquet with
one row per completed match.

Run with the app Python:
    python v4_web/scripts/fetch_espn_goal_timelines.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[2]
CACHE_DIR = REPO / "data" / "espn_scoreboards"
OUT_PATH = REPO / "data" / "football_timelines" / "espn_matches.parquet"

# matches_xg league name -> ESPN league slug
ESPN_LEAGUES = {
    "ENG-Premier League": "eng.1",
    "ESP-La Liga": "esp.1",
    "ITA-Serie A": "ita.1",
    "GER-Bundesliga": "ger.1",
    "FRA-Ligue 1": "fra.1",
}
URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard?dates={yyyymm}&limit=500"
USER_AGENT = "MeliosDira-research/1.0"
REQUEST_GAP_SECONDS = 1.5

_CLOCK = re.compile(r"^\s*(\d+)'?(?:\s*\+\s*(\d+)'?)?")


def parse_clock(display: str) -> tuple[int, int] | None:
    """"45'+2'" -> (45, 2); "87'" -> (87, 0). None if unparseable."""
    m = _CLOCK.match(display or "")
    if not m:
        return None
    return int(m.group(1)), int(m.group(2) or 0)


def months(start: str, end: str) -> list[str]:
    y, m = int(start[:4]), int(start[4:])
    out = []
    while f"{y:04d}{m:02d}" <= end:
        out.append(f"{y:04d}{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def fetch_month(slug: str, yyyymm: str, refresh: bool, opener=urllib.request.urlopen) -> dict:
    path = CACHE_DIR / f"{slug}_{yyyymm}.json"
    current = datetime.now(timezone.utc).strftime("%Y%m")
    if path.exists() and not refresh and yyyymm < current:
        return json.loads(path.read_text(encoding="utf-8"))
    req = urllib.request.Request(URL.format(slug=slug, yyyymm=yyyymm),
                                 headers={"User-Agent": USER_AGENT})
    data = json.load(opener(req, timeout=30))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    time.sleep(REQUEST_GAP_SECONDS)
    return data


def parse_events(data: dict, league: str) -> list[dict]:
    """One dict per completed match with its goal list."""
    rows = []
    for ev in data.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        if not comp.get("status", ev.get("status", {})).get("type", {}).get("completed"):
            continue
        sides, names, score = {}, {}, {}
        for team in comp.get("competitors", []):
            side = team.get("homeAway")
            sides[team.get("id")] = side
            names[side] = team.get("team", {}).get("displayName")
            score[side] = int(team.get("score") or 0)
        if set(score) != {"home", "away"}:
            continue
        goals, unparsed = [], 0
        for det in comp.get("details", []):
            if not det.get("scoringPlay"):
                continue
            clock = parse_clock(det.get("clock", {}).get("displayValue", ""))
            side = sides.get(det.get("team", {}).get("id"))
            if clock is None or side is None:
                unparsed += 1
                continue
            goals.append({"minute": clock[0], "added": clock[1], "side": side,
                          "own_goal": bool(det.get("ownGoal")),
                          "penalty": bool(det.get("penaltyKick"))})
        goals.sort(key=lambda g: (g["minute"], g["added"]))
        counted = {"home": sum(g["side"] == "home" for g in goals),
                   "away": sum(g["side"] == "away" for g in goals)}
        rows.append({
            "league": league, "espn_id": str(ev.get("id")),
            "date_utc": ev.get("date"), "home_team": names["home"],
            "away_team": names["away"], "home_goals": score["home"],
            "away_goals": score["away"], "goals_json": json.dumps(goals),
            "timeline_complete": counted == score and unparsed == 0,
        })
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--start", default="202107")
    ap.add_argument("--end", default=datetime.now(timezone.utc).strftime("%Y%m"))
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    rows, failures = [], []
    for league, slug in ESPN_LEAGUES.items():
        for yyyymm in months(args.start, args.end):
            try:
                rows += parse_events(fetch_month(slug, yyyymm, args.refresh), league)
            except Exception as exc:          # keep going; report at the end
                failures.append(f"{slug} {yyyymm}: {exc}")
        print(f"{league}: {sum(r['league'] == league for r in rows)} completed matches")
    frame = pd.DataFrame(rows).drop_duplicates("espn_id")
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(OUT_PATH, index=False)
    print(f"Saved {len(frame):,} matches ({(~frame.timeline_complete).sum()} with an "
          f"incomplete goal list) to {OUT_PATH}")
    for failure in failures:
        print("FAILED", failure)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
