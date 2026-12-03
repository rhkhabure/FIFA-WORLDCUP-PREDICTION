"""Local archive of trimmed ESPN match summaries (data/espn_summaries/).

Filled once by scripts/collect_espn_summaries.py and kept current by the app:
before a lineup adjustment, ``refresh_team`` adds the club's newly finished
league matches from its ESPN results list. Used by the lineup-adjusted-v2
forecast (key-player plan K3) and the xG tables (player page plan F4).

Layout: {slug}/{event_id}.json.gz, plus {slug}/_index.json mapping each event
to (date, home team id, away team id) so a club's matches are found without
opening every file.
"""

from __future__ import annotations

import gzip
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

WEB = Path(__file__).resolve().parent
ARCHIVE = WEB.parent / "data" / "espn_summaries"
SITE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
SHOT_TYPES = ("shot", "goal", "penalty")
RESULTS_TTL = 3 * 60 * 60
MAX_FETCH_PER_REFRESH = 12

_lock = threading.Lock()
_indexes: dict[tuple[str, str], dict] = {}


def season_of(date_iso: str) -> int:
    """European season start year: matches from July belong to that season."""
    when = datetime.fromisoformat(date_iso.replace("Z", "+00:00"))
    return when.year if when.month >= 7 else when.year - 1


# ── Trimming (shared with the collector) ────────────────────────────────────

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


# ── Reading and writing ─────────────────────────────────────────────────────

def path_for(slug: str, event_id: str, root: Path | None = None) -> Path:
    return (root or ARCHIVE) / slug / f"{event_id}.json.gz"


def load(slug: str, event_id: str, root: Path | None = None) -> dict | None:
    try:
        with gzip.open(path_for(slug, event_id, root), "rt", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def save(trimmed: dict, root: Path | None = None) -> Path:
    target = path_for(trimmed["slug"], trimmed["event_id"], root)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as handle:
        json.dump(trimmed, handle, ensure_ascii=False, separators=(",", ":"))
    tmp.replace(target)
    _add_to_index(trimmed, root)
    return target


def _entry(data: dict) -> list | None:
    try:
        return [data["date"], str(data["teams"]["home"]["id"]), str(data["teams"]["away"]["id"])]
    except (KeyError, TypeError):
        return None


def index(slug: str, root: Path | None = None) -> dict:
    """{event_id: [date, home_id, away_id]} for every archived match, read
    from _index.json and topped up with any files it does not list."""
    root = root or ARCHIVE
    key = (str(root), slug)
    with _lock:
        cached = _indexes.get(key)
        folder = root / slug
        if not folder.exists():
            return {}
        names = {p.name[:-len(".json.gz")] for p in folder.glob("*.json.gz")}
        if cached is not None and names <= cached.keys():
            return cached
        idx_path = folder / "_index.json"
        if cached is None:
            try:
                cached = json.loads(idx_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cached = {}
        changed = False
        for event_id in names - cached.keys():
            data = load(slug, event_id, root)
            entry = _entry(data) if data else None
            if entry:
                cached[event_id] = entry
                changed = True
        if changed:
            idx_path.write_text(json.dumps(cached, separators=(",", ":")), encoding="utf-8")
        _indexes[key] = cached
        return cached


def _add_to_index(data: dict, root: Path | None) -> None:
    root = root or ARCHIVE
    entry = _entry(data)
    if not entry:
        return
    idx = index(data["slug"], root)
    with _lock:
        idx[str(data["event_id"])] = entry
        (root / data["slug"] / "_index.json").write_text(json.dumps(idx, separators=(",", ":")), encoding="utf-8")


def team_events(slug: str, team_id: str, before_iso: str | None = None, root: Path | None = None) -> list[str]:
    """Archived match ids for a club, oldest first, kicking off before ``before_iso``."""
    before = before_iso or "9999"
    rows = [(entry[0], event_id) for event_id, entry in index(slug, root).items()
            if str(team_id) in (entry[1], entry[2]) and entry[0] < before]
    return [event_id for _, event_id in sorted(rows)]


# ── Keeping a club current ──────────────────────────────────────────────────

def parse_results(payload: dict, slug: str) -> list[dict]:
    """Completed league matches from a team results schedule."""
    out = []
    for event in payload.get("events") or []:
        competition = (event.get("competitions") or [{}])[0]
        completed = ((competition.get("status") or {}).get("type") or {}).get("completed")
        league = (event.get("league") or {}).get("slug")
        if completed and event.get("id") and (league in (None, slug)):
            out.append({"id": str(event["id"]), "date": event.get("date")})
    return out


def refresh_team(slug: str, team_id: str, fetch=None, root: Path | None = None,
                 max_fetch: int = MAX_FETCH_PER_REFRESH) -> int:
    """Archive the club's finished league matches that are missing. Returns
    how many were added. Results list cached 3 h; failures are logged and
    leave the archive as it was."""
    import espn_players

    results = espn_players._cached_parsed(
        f"results:{slug}:{team_id}", RESULTS_TTL,
        lambda f: {"events": parse_results(f(f"{SITE}/{slug}/teams/{team_id}/schedule"), slug)}, fetch)
    if not results:
        return 0
    known = index(slug, root)
    added = 0
    for event in results["events"]:
        if event["id"] in known or added >= max_fetch:
            continue
        try:
            summary = (fetch or espn_players._fetch_json)(f"{SITE}/{slug}/summary?event={event['id']}")
            save(trim(summary, slug, event["id"]), root)
            added += 1
        except Exception as exc:
            print(f"[espn archive] {slug} {event['id']} failed: {exc!r}")
    return added
