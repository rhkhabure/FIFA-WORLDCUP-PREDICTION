"""Melios Dira xG: our own expected-goals model (player page plan F4).

The model is a logistic regression on ESPN's shot commentary and pitch
coordinates, built and gated by scripts/build_xg_model.py, which imports the
feature code below so the model that passed its checks is the one that runs.
Coefficients: v4_web/football/xg_model.json (written only when every gate
passed; see the plan, section 6a).

Serving: ``update`` scores every archived match (espn_summary_archive) once
per model version into a local SQLite table, so the player page reads xG
without calling any provider. The app runs ``update`` after its daily archive
top-up (``refresh_recent``). Display only: this xG does not feed any
match forecast.
"""

from __future__ import annotations

import json
import math
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

WEB = Path(__file__).resolve().parent
MODEL_PATH = WEB / "football" / "xg_model.json"
DEFAULT_DB = WEB / "data" / "football_xg.sqlite"
SLUGS = ("eng.1", "esp.1", "ger.1", "ita.1", "fra.1")

ZONES = (  # (feature, phrase) checked in order; first match wins
    ("very_close", "from very close range"),
    ("six_yard", "six yard box"),
    ("difficult_angle", "difficult angle"),
    ("long_range", "long range"),
    ("very_long", "more than 35 yards"),
    ("very_long", "more than 40 yards"),
    ("centre_box", "from the centre of the box"),
    ("side_box", "side of the box"),
    ("outside_box", "from outside the box"),
)
ASSISTS = (("cross", "with a cross"), ("through_ball", "through ball"), ("headed_pass", "headed pass"),
           ("corner", "following a corner"), ("fast_break", "fast break"),
           ("set_piece", "following a set piece situation"))
FEATURES = ("very_close", "six_yard", "difficult_angle", "long_range", "very_long", "centre_box", "side_box",
            "outside_box", "header", "free_kick", "cross", "through_ball", "headed_pass", "corner",
            "fast_break", "set_piece", "assisted", "log_dist", "angle", "coords_missing")


# ── Features (shared with scripts/build_xg_model.py) ────────────────────────

PITCH_LENGTH, PITCH_WIDTH = 105.0, 68.0


def shot_position(x, y) -> tuple[float, float] | None:
    """(metres from the goal line being attacked, across-pitch fraction 0-1).

    ESPN has two formats, checked against the shot zones in the commentary
    (six-yard box within 5.5 m, the box edge at 16.5 m):
      * to 2025/26: x is 0-1, the distance from the goal line as a share of
        HALF the pitch (52.5 m); y is 0-1 across the width;
      * from 2026/27: x and y are 0-100 over the whole pitch, attacking
        towards x = 100.
    """
    if x is None or y is None:
        return None
    x, y = float(x), float(y)
    if x > 1.5 or y > 1.5:
        return max(0.0, (100.0 - x) / 100.0 * PITCH_LENGTH), y / 100.0
    return x * PITCH_LENGTH / 2, y


def geometry(x, y):
    """Distance (m) and goal-mouth angle (rad) from ESPN coordinates."""
    position = shot_position(x, y)
    if position is None:
        return None
    dx, across = position
    dy = (across - 0.5) * PITCH_WIDTH
    dist = math.hypot(dx, dy)
    angle = math.atan2(7.32 * dx, dx * dx + dy * dy - 3.66 ** 2)
    if angle < 0:
        angle += math.pi
    return max(dist, 0.5), angle


def shot_features(shot: dict) -> dict | None:
    """Feature dict for one shot, or None for own goals and non-shots. Adds
    "penalty" and "goal" keys."""
    kind = shot.get("type") or ""
    if "own-goal" in kind or kind.startswith("var") or not kind:
        return None
    text = (shot.get("text") or "").lower()
    goal = kind.startswith("goal") or kind == "penalty---scored"
    penalty = kind.startswith("penalty") or "penalty" in text and "from the penalty spot" in text
    row = {f: 0.0 for f in FEATURES}
    for feature, phrase in ZONES:
        if phrase in text:
            row[feature] = 1.0
            break
    row["header"] = float("header" in text and "headed pass" not in text.split("header")[0][-30:])
    row["free_kick"] = float("direct free kick" in text or kind == "goal---free-kick")
    for feature, phrase in ASSISTS:
        if phrase in text:
            row[feature] = 1.0
    row["assisted"] = float("assisted by" in text)
    geo = geometry(shot.get("x"), shot.get("y"))
    if geo:
        row["log_dist"], row["angle"] = math.log(geo[0]), geo[1]
    else:
        row["coords_missing"] = 1.0
    row["penalty"] = float(penalty)
    row["goal"] = float(goal)
    return row


def matrix(rows):
    return np.array([[r[f] for f in FEATURES] for r in rows]), np.array([r["goal"] for r in rows])


def predict(model, rows):
    """Open-play probabilities for feature rows (penalties excluded)."""
    if not rows:
        return np.zeros(0)
    X, _ = matrix(rows)
    means = np.array([model["means"][f] for f in FEATURES])
    coef = np.array([model["coef"][f] for f in FEATURES])
    z = model["intercept"] + (X - means) @ coef
    return 1 / (1 + np.exp(-z))


def shot_xg(model: dict, row: dict) -> float:
    if row.get("penalty"):
        return model["penalty_rate"]
    return float(predict(model, [row])[0])


# ── Model file ──────────────────────────────────────────────────────────────

_model_cache: dict = {}


def load_model(path: Path = MODEL_PATH) -> dict | None:
    """The gated model, or None when the file is missing or did not pass."""
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    if _model_cache.get("mtime") != mtime:
        model = json.loads(path.read_text(encoding="utf-8"))
        _model_cache.update(mtime=mtime, model=model if model.get("passed") else None)
    return _model_cache["model"]


# ── Shot table ──────────────────────────────────────────────────────────────

def db_path() -> Path:
    from config import get_env

    value = get_env("FOOTBALL_XG_DB_PATH")
    return Path(value).expanduser() if value else DEFAULT_DB


def _connect(db: Path | None = None) -> sqlite3.Connection:
    path = db or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS xg_shots (
            event_id TEXT NOT NULL, league TEXT NOT NULL, season INTEGER NOT NULL, date TEXT,
            team_id TEXT, player_id TEXT, player_name TEXT, assist_id TEXT, assist_name TEXT,
            minute TEXT, nx REAL, ny REAL, xg REAL NOT NULL, goal INTEGER NOT NULL,
            penalty INTEGER NOT NULL, header INTEGER NOT NULL, kind TEXT, model_version TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS xg_shots_player ON xg_shots (player_id, season);
        CREATE INDEX IF NOT EXISTS xg_shots_assist ON xg_shots (assist_id, season);
        CREATE INDEX IF NOT EXISTS xg_shots_event ON xg_shots (event_id);
        CREATE TABLE IF NOT EXISTS xg_events (
            event_id TEXT PRIMARY KEY, league TEXT, season INTEGER, model_version TEXT, built_at TEXT);
    """)
    return conn


def pitch_point(x, y) -> tuple[float, float] | None:
    """(depth from the goal line as a share of the pitch length, across
    0-1) for the shot map, attacking goal at depth 0."""
    position = shot_position(x, y)
    if position is None:
        return None
    depth, across = position
    return round(depth / PITCH_LENGTH, 4), round(across, 4)


def match_shots(data: dict, model: dict) -> list[dict]:
    """Scored shots for one archived match, with ESPN ids for the shooter
    and the assister (matched by name within the match rosters)."""
    from espn_players import name_key
    from espn_summary_archive import season_of

    teams = data.get("teams") or {}
    side_of_team = {(teams.get(s) or {}).get("name"): s for s in ("home", "away")}
    ids = {}
    for side in ("home", "away"):
        for p in ((data.get("rosters") or {}).get(side) or {}).get("players") or []:
            ids.setdefault(side, {})[name_key(p.get("name") or "")] = p.get("id")

    def lookup(name, side):
        key = name_key(name or "")
        if not key:
            return None
        for s in (side, "away" if side == "home" else "home"):
            if key in ids.get(s, {}):
                return ids[s][key]
        return None

    out = []
    for shot in data.get("shots") or []:
        feats = shot_features(shot)
        if feats is None:
            continue
        side = side_of_team.get(shot.get("team"))
        names = shot.get("participants") or []
        shooter = names[0] if names else None
        assister = names[1] if len(names) > 1 and feats["assisted"] else None
        point = pitch_point(shot.get("x"), shot.get("y"))
        out.append({
            "team_id": str((teams.get(side) or {}).get("id")) if side else None,
            "player_id": lookup(shooter, side), "player_name": shooter,
            "assist_id": lookup(assister, side) if assister else None, "assist_name": assister,
            "minute": shot.get("minute"), "nx": point[0] if point else None, "ny": point[1] if point else None,
            "xg": shot_xg(model, feats), "goal": int(feats["goal"]), "penalty": int(feats["penalty"]),
            "header": int(feats["header"]), "kind": shot.get("type"),
            "season": season_of(data["date"]), "date": data["date"],
        })
    return out


def update(root: Path | None = None, db: Path | None = None, model: dict | None = None,
           slugs=SLUGS) -> int:
    """Score archived matches not yet scored with this model version.
    Returns the number of matches added."""
    import espn_summary_archive as archive

    model = model or load_model()
    if not model:
        return 0
    version = model.get("version", "unknown")
    added = 0
    with closing(_connect(db)) as conn:
        done = {r[0] for r in conn.execute("SELECT event_id FROM xg_events WHERE model_version=?", (version,))}
        for slug in slugs:
            for event_id in archive.index(slug, root):
                if event_id in done:
                    continue
                data = archive.load(slug, event_id, root)
                if not data or not data.get("date"):
                    continue
                shots = match_shots(data, model)
                with conn:
                    conn.execute("DELETE FROM xg_shots WHERE event_id=?", (event_id,))
                    conn.executemany(
                        """INSERT INTO xg_shots (event_id, league, season, date, team_id, player_id, player_name,
                               assist_id, assist_name, minute, nx, ny, xg, goal, penalty, header, kind,
                               model_version)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        [(event_id, slug, s["season"], s["date"], s["team_id"], s["player_id"], s["player_name"],
                          s["assist_id"], s["assist_name"], s["minute"], s["nx"], s["ny"], s["xg"], s["goal"],
                          s["penalty"], s["header"], s["kind"], version) for s in shots])
                    conn.execute("INSERT OR REPLACE INTO xg_events VALUES (?,?,?,?,?)",
                                 (event_id, slug, archive.season_of(data["date"]), version,
                                  datetime.now(timezone.utc).isoformat(timespec="seconds")))
                added += 1
    return added


# ── Player figures ──────────────────────────────────────────────────────────

def player_season(player_id: str, season: int, league: str | None = None, db: Path | None = None) -> dict | None:
    """Season xG figures for one player, or None without the model or shots."""
    model = load_model()
    if not model or not player_id:
        return None
    path = db or db_path()
    if not path.exists():
        return None
    where = "season=? AND model_version=?" + (" AND league=?" if league else "")
    args = [season, model["version"]] + ([league] if league else [])
    with closing(_connect(path)) as conn:
        shots = [dict(r) for r in conn.execute(
            f"SELECT * FROM xg_shots WHERE player_id=? AND {where} ORDER BY date, minute", [str(player_id), *args])]
        assisted = conn.execute(
            f"SELECT COUNT(*), COALESCE(SUM(xg), 0), COALESCE(SUM(goal), 0) FROM xg_shots "
            f"WHERE assist_id=? AND {where}", [str(player_id), *args]).fetchone()
        matches = conn.execute(f"SELECT COUNT(DISTINCT event_id) FROM xg_events WHERE {where}",
                               args).fetchone()[0]
    if not shots and not assisted[0]:
        return {"shots": 0, "key_passes": 0, "matches_scored": matches, "season": season}
    open_play = [s for s in shots if not s["penalty"]]
    np_xg = sum(s["xg"] for s in open_play)
    np_goals = sum(s["goal"] for s in open_play)
    pens = [s for s in shots if s["penalty"]]
    return {
        "season": season, "matches_scored": matches,
        "shots": len(shots), "np_shots": len(open_play),
        "xg": round(np_xg + sum(s["xg"] for s in pens), 2), "np_xg": round(np_xg, 2),
        "goals": sum(s["goal"] for s in shots), "np_goals": np_goals,
        "penalties": len(pens), "penalty_goals": sum(s["goal"] for s in pens),
        "xg_per_shot": round(np_xg / len(open_play), 3) if open_play else None,
        "goals_minus_xg": round(np_goals - np_xg, 2),
        "key_passes": int(assisted[0]), "xa": round(float(assisted[1]), 2), "assists_from_shots": int(assisted[2]),
        "headers": sum(s["header"] for s in open_play),
        "big_chances": sum(1 for s in open_play if s["xg"] >= 0.3),
        "map": [{"nx": s["nx"], "ny": s["ny"], "xg": round(s["xg"], 3), "goal": bool(s["goal"]),
                 "penalty": bool(s["penalty"]), "header": bool(s["header"]), "minute": s["minute"],
                 "date": (s["date"] or "")[:10]}
                for s in shots if s["nx"] is not None],
        "model_version": model["version"],
    }


def team_shots(team_id: str, event_ids: list[str], db: Path | None = None) -> dict | None:
    """Shots taken ("for") and allowed ("against") by a club in the given
    matches, for the team page shot maps."""
    model = load_model()
    path = db or db_path()
    if not model or not path.exists() or not event_ids:
        return None
    marks = ",".join("?" * len(event_ids))
    with closing(_connect(path)) as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT event_id, team_id, player_name, minute, date, nx, ny, xg, goal, penalty, header "
            f"FROM xg_shots WHERE model_version=? AND event_id IN ({marks})", [model["version"], *event_ids])]
    for row in rows:
        row["date"] = (row["date"] or "")[:10]
    mine = [r for r in rows if r["team_id"] == str(team_id)]
    theirs = [r for r in rows if r["team_id"] != str(team_id)]

    def total(shots):
        return round(sum(r["xg"] for r in shots), 1)
    return {"for": mine, "against": theirs, "xg_for": total(mine), "xg_against": total(theirs),
            "goals_for": sum(r["goal"] for r in mine), "goals_against": sum(r["goal"] for r in theirs)}


def refresh_recent(days: int = 4, fetch=None, root: Path | None = None) -> int:
    """Archive finished league matches from the last ``days`` days (league
    scoreboards), then score new matches. Returns matches archived."""
    import espn_players
    import espn_summary_archive as archive

    today = datetime.now(timezone.utc)
    start = datetime.fromtimestamp(today.timestamp() - days * 86400, timezone.utc)
    added = 0
    for slug in SLUGS:
        url = f"{archive.SITE}/{slug}/scoreboard?dates={start:%Y%m%d}-{today:%Y%m%d}"
        try:
            board = (fetch or espn_players._fetch_json)(url)
        except Exception as exc:
            print(f"[xg] scoreboard {slug} failed: {exc!r}")
            continue
        known = archive.index(slug, root)
        for event in board.get("events") or []:
            status = ((event.get("status") or {}).get("type") or {})
            event_id = str(event.get("id") or "")
            if not event_id or not status.get("completed") or event_id in known:
                continue
            try:
                summary = (fetch or espn_players._fetch_json)(f"{archive.SITE}/{slug}/summary?event={event_id}")
                archive.save(archive.trim(summary, slug, event_id), root)
                added += 1
            except Exception as exc:
                print(f"[xg] summary {slug} {event_id} failed: {exc!r}")
            time.sleep(0.5)
    return added
