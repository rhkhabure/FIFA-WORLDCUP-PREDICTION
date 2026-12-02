"""Collect trimmed ESPN match summaries for the five leagues (key-player plan
K2a; also the data for the F4 xG model).

Match ids come from the monthly scoreboards already cached by
fetch_espn_goal_timelines.py (data/espn_scoreboards/). For every completed
league match from --from-season on, the summary is fetched once, trimmed to
what the backtest and the xG model need, and written gzipped to
data/espn_summaries/{slug}/{event}.json.gz (git-ignored):

  header    date, status, both teams (id, name) and the score
  rosters   every player: id, name, position, starter, sub flags, match stats
  shots     every shot or goal play: text, type, minute, period, team,
            participants, field and goal coordinates
  events    key events (goals, cards, substitutions)
  team_stats ESPN box score per team

Polite and resumable: one request per --gap seconds (default 1.0), files
already on disk are skipped, a run stops after repeated refusals (HTTP
403/429), and progress is printed and appended to the log file.

Run from v4_web:  python scripts/collect_espn_summaries.py --from-season 2023
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SCOREBOARDS = REPO / "data" / "espn_scoreboards"
OUT = REPO / "data" / "espn_summaries"
LOG = OUT / "collect.log"
SLUGS = ("eng.1", "esp.1", "ger.1", "ita.1", "fra.1")
URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/summary?event={event}"
USER_AGENT = "MeliosDira-research/1.0"
SHOT_TYPES = ("shot", "goal", "penalty")


def season_of(date_iso: str) -> int:
    """European season start year: matches from July belong to that season."""
    when = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
    return when.year if when.month >= 7 else when.year - 1


def completed_events(slug: str, from_season: int) -> list[dict]:
    events = {}
    for path in sorted(SCOREBOARDS.glob(f"{slug}_*.json")):
        try:
            board = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for event in board.get("events") or []:
            status = ((event.get("status") or {}).get("type") or {})
            date = event.get("date")
            if not date or not status.get("completed"):
                continue
            if season_of(date) >= from_season:
                events[str(event["id"])] = {"id": str(event["id"]), "date": date}
    return sorted(events.values(), key=lambda e: e["date"])


def _stats(player: dict) -> dict:
    return {s.get("abbreviation"): s.get("value") for s in player.get("stats") or [] if s.get("abbreviation")}


def _flag(value) -> bool:
    return bool(value.get("didSub")) if isinstance(value, dict) else bool(value)


def trim(summary: dict, slug: str, event_id: str) -> dict:
    competition = summary["header"]["competitions"][0]
    teams = {}
    for c in competition.get("competitors") or []:
        team = c.get("team") or {}
        teams[c.get("homeAway")] = {"id": str(team.get("id") or c.get("id")), "name": team.get("displayName"),
                                     "score": c.get("score")}
    rosters = {}
    for roster in summary.get("rosters") or []:
        side = roster.get("homeAway")
        rosters[side] = {
            "team_id": str((roster.get("team") or {}).get("id") or ""),
            "formation": roster.get("formation"),
            "players": [{
                "id": str((p.get("athlete") or {}).get("id") or ""),
                "name": (p.get("athlete") or {}).get("displayName"),
                "position": (p.get("position") or {}).get("abbreviation"),
                "starter": bool(p.get("starter")),
                "subbed_in": _flag(p.get("subbedIn")), "subbed_out": _flag(p.get("subbedOut")),
                "stats": _stats(p),
            } for p in roster.get("roster") or []],
        }
    shots = []
    for item in summary.get("commentary") or []:
        play = item.get("play") or {}
        kind = (play.get("type") or {}).get("type") or ""
        if not any(word in kind for word in SHOT_TYPES):
            continue
        shots.append({
            "type": kind, "text": play.get("text") or item.get("text"),
            "period": (play.get("period") or {}).get("number"),
            "clock": (play.get("clock") or {}).get("value"),
            "minute": (play.get("clock") or {}).get("displayValue"),
            "team": (play.get("team") or {}).get("displayName"),
            "participants": [(x.get("athlete") or {}).get("displayName") for x in play.get("participants") or []],
            "x": play.get("fieldPositionX"), "y": play.get("fieldPositionY"),
            "x2": play.get("fieldPosition2X"), "y2": play.get("fieldPosition2Y"),
            "goal_y": play.get("goalPositionY"), "goal_z": play.get("goalPositionZ"),
        })
    events = [{"type": (e.get("type") or {}).get("type"), "minute": (e.get("clock") or {}).get("displayValue"),
               "team_id": str((e.get("team") or {}).get("id") or ""), "text": e.get("text")}
              for e in summary.get("keyEvents") or []]
    team_stats = {t.get("homeAway"): {s.get("name"): s.get("displayValue") for s in t.get("statistics") or []}
                  for t in (summary.get("boxscore") or {}).get("teams") or []}
    return {"event_id": event_id, "slug": slug, "date": competition.get("date"),
            "status": ((competition.get("status") or {}).get("type") or {}).get("name"),
            "teams": teams, "rosters": rosters, "shots": shots, "events": events, "team_stats": team_stats,
            "collected_at": datetime.now(timezone.utc).isoformat()}


def log(message: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat(timespec='seconds')} {message}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--from-season", type=int, default=2023)
    parser.add_argument("--leagues", nargs="*", default=list(SLUGS))
    parser.add_argument("--gap", type=float, default=1.0, help="seconds between requests")
    parser.add_argument("--limit", type=int, default=0, help="stop after this many fetches (0 = all)")
    args = parser.parse_args()

    OUT.mkdir(parents=True, exist_ok=True)
    todo = []
    for slug in args.leagues:
        events = completed_events(slug, args.from_season)
        missing = [e for e in events if not (OUT / slug / f"{e['id']}.json.gz").exists()]
        log(f"{slug}: {len(events)} completed matches since {args.from_season}, {len(missing)} to fetch")
        todo += [(slug, e) for e in missing]
    log(f"total to fetch: {len(todo)} (about {len(todo) * (args.gap + 0.6) / 3600:.1f} h)")

    fetched = failures = refusals = 0
    started = time.time()
    for index, (slug, event) in enumerate(todo, 1):
        if args.limit and fetched >= args.limit:
            break
        request = urllib.request.Request(URL.format(slug=slug, event=event["id"]),
                                         headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                summary = json.loads(response.read().decode())
            trimmed = trim(summary, slug, event["id"])
            target = OUT / slug / f"{event['id']}.json.gz"
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            with gzip.open(tmp, "wt", encoding="utf-8") as handle:
                json.dump(trimmed, handle, ensure_ascii=False, separators=(",", ":"))
            tmp.replace(target)
            fetched += 1
            refusals = 0
        except urllib.error.HTTPError as exc:
            failures += 1
            if exc.code in (403, 429):
                refusals += 1
                log(f"refused ({exc.code}) on {slug} {event['id']}; backing off 60 s")
                if refusals >= 5:
                    log("stopping: ESPN refused 5 requests in a row")
                    return 2
                time.sleep(60)
            else:
                log(f"HTTP {exc.code} on {slug} {event['id']}")
        except Exception as exc:  # network blips, unexpected shapes
            failures += 1
            log(f"failed {slug} {event['id']}: {exc!r}")
        if index % 100 == 0:
            rate = fetched / max(1.0, time.time() - started)
            log(f"progress {index}/{len(todo)} fetched={fetched} failures={failures} "
                f"({rate * 3600:.0f}/h, about {(len(todo) - index) / max(rate, 0.01) / 60:.0f} min left)")
        time.sleep(args.gap)
    log(f"done: fetched={fetched} failures={failures}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
