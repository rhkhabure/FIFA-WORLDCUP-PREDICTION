"""Presentation helpers for the football player page (player page plan, F2).

Pure functions over the espn_players bundle and our own prediction log, so
the page logic is testable without a server or network. Nothing here fetches.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from espn_lineups import MIN_NAME_SCORE, team_score
from espn_players import name_key

EAT = timezone(timedelta(hours=3))
FORM_LIMIT = 10


def _when(iso_value: str | None) -> datetime | None:
    if not iso_value:
        return None
    try:
        value = datetime.fromisoformat(str(iso_value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def eat_date(iso_value: str | None, with_time: bool = False) -> str:
    when = _when(iso_value)
    if not when:
        return "—"
    local = when.astimezone(EAT)
    return local.strftime("%a %d %b · %H:%M EAT" if with_time else "%d %b %Y")


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


# ── Our own fixtures and predictions ────────────────────────────────────────

def find_prediction(predictions: list[dict], league: str, kickoff_iso: str | None,
                    home: str, away: str, tolerance_hours: float = 36) -> dict | None:
    """Our logged prediction for an ESPN fixture: same league, both clubs
    matching by name, kickoff within ``tolerance_hours``."""
    kickoff = _when(kickoff_iso)
    if not kickoff:
        return None
    best, best_gap = None, None
    for row in predictions or []:
        if row.get("league") != league:
            continue
        logged = _when(row.get("kickoff_utc"))
        if not logged:
            continue
        gap = abs((logged - kickoff).total_seconds()) / 3600
        if gap > tolerance_hours:
            continue
        if (team_score(row.get("home_team", ""), home) >= MIN_NAME_SCORE and
                team_score(row.get("away_team", ""), away) >= MIN_NAME_SCORE):
            if best_gap is None or gap < best_gap:
                best, best_gap = row, gap
    return best


def match_link(row: dict | None) -> str | None:
    if not row or not row.get("match_id"):
        return None
    return f"/match?match_id={row['match_id']}&league={row.get('league') or 'pl'}"


# ── Sections ────────────────────────────────────────────────────────────────

def form_rows(gamelog: dict | None, team_name: str, league: str,
              predictions: list[dict], goalkeeper: bool, limit: int = FORM_LIMIT) -> list[dict]:
    """The last ``limit`` matches, newest first, ready for the template."""
    rows = []
    for match in ((gamelog or {}).get("matches") or [])[:limit]:
        opponent = match["opponent"]["name"]
        home, away = (team_name, opponent) if match["home"] else (opponent, team_name)
        stats = match["stats"]
        if goalkeeper:
            highlight = stats.get("saves")
            highlight_label = "saves"
        else:
            goals, assists = stats.get("goals"), stats.get("assists")
            highlight = None if goals is None and assists is None else (goals or 0) + (assists or 0)
            highlight_label = "goals + assists"
        rows.append({
            "date": eat_date(match["date"]),
            "opponent": match["opponent"],
            "venue": "H" if match["home"] else "A",
            "result": match.get("result"),
            "score": (f"{match['score_for']}–{match['score_against']}"
                      if match.get("score_for") is not None and match.get("score_against") is not None
                      else "—"),
            "stats": stats,
            "highlight": highlight,
            "highlight_label": highlight_label,
            "link": match_link(find_prediction(predictions, league, match["date"], home, away)),
        })
    return rows


def form_chart(rows: list[dict]) -> dict:
    """Bars for the form strip, oldest on the left."""
    ordered = list(reversed(rows))
    peak = max([r["highlight"] or 0 for r in ordered] + [1])
    return {
        "bars": [{"value": r["highlight"], "height": round(100 * (r["highlight"] or 0) / peak),
                  "result": r["result"], "label": f"{r['date']} v {r['opponent']['name']}"}
                 for r in ordered],
        "label": ordered[0]["highlight_label"] if ordered else "",
    }


def next_match_view(next_match: dict | None, predictions: list[dict], league: str) -> dict | None:
    if not next_match:
        return None
    row = find_prediction(predictions, league, next_match["date"],
                          next_match["home"]["name"], next_match["away"]["name"])
    probs = None
    if row and row.get("pre_dc_home") is not None:
        probs = {"home": row["pre_dc_home"], "draw": row["pre_dc_draw"], "away": row["pre_dc_away"]}
    return {**next_match, "when": eat_date(next_match["date"], with_time=True),
            "probs": probs, "link": match_link(row)}


def discipline_rows(entry: dict | None) -> list[dict]:
    if not entry or not entry.get("has_stats"):
        return []
    stats = entry["stats"]
    apps = stats.get("apps") or 0
    rows = []
    for label, key in (("Yellow cards", "yellow"), ("Red cards", "red"),
                       ("Fouls committed", "fouls"), ("Fouls won", "fouled"), ("Offsides", "offsides")):
        value = stats.get(key)
        if value is None:
            continue
        rows.append({"label": label, "value": value,
                     "per_app": round(value / apps, 2) if apps else None})
    peak = max([r["value"] for r in rows] + [1])
    for row in rows:
        row["width"] = round(100 * row["value"] / peak)
    return rows


def career_tables(career: dict | None) -> dict:
    rows = (career or {}).get("rows") or []
    return {"clubs": [r for r in rows if not r["national"]],
            "national": [r for r in rows if r["national"]],
            "complete": bool((career or {}).get("complete"))}


def annotate_moves(clubs: list[dict], tsdb_career: list[dict] | None) -> list[dict]:
    """Add TheSportsDB move types (Loan, Youth, Transfer...) to the ESPN club
    list where a club clearly matches. Callers pass a career only when the
    TheSportsDB player is the same person (same date of birth)."""
    annotated = []
    for club in clubs:
        move = None
        for entry in tsdb_career or []:
            if team_score(entry.get("team_name", ""), club["team"]["name"]) >= MIN_NAME_SCORE:
                move = entry.get("move_type") or None
                break
        annotated.append({**club, "move": move})
    return annotated


def same_person(bio: dict | None, tsdb: dict | None) -> bool:
    """TheSportsDB is a backup source only: use it when the date of birth
    matches ESPN's and the names agree."""
    if not bio or not tsdb or not bio.get("dob") or not tsdb.get("dob"):
        return False
    if str(tsdb["dob"])[:10] != bio["dob"]:
        return False
    espn, other = name_key(bio.get("name", "")), name_key(tsdb.get("name", ""))
    return bool(espn and other) and (espn.split()[-1] == other.split()[-1] or espn in other or other in espn)


def photo_url(bio: dict | None, tsdb: dict | None) -> str | None:
    if bio and bio.get("headshot"):
        return bio["headshot"]
    if same_person(bio, tsdb):
        return tsdb.get("photo_url") or tsdb.get("thumb_url") or None
    return None


def model_card(team_name: str | None, league_priors: dict | None, aliases: dict,
               current_clubs: list[str] | None, league_name: str) -> dict:
    """Plain-language club strength in our Dixon-Coles model, ranked among
    the clubs currently in the league (the priors also hold relegated clubs).
    Higher alpha = stronger attack; lower beta = stronger defence."""
    teams = (league_priors or {}).get("teams") or {}
    if not team_name or not teams:
        return {"rated": False, "text": None}

    def prior_key(name: str) -> str | None:
        alias = aliases.get(name, name)
        if alias in teams:
            return alias
        scored = max(((team_score(name, k), k) for k in teams), default=(0.0, None))
        return scored[1] if scored[0] >= MIN_NAME_SCORE else None

    members = {prior_key(c) for c in current_clubs or []} - {None} or set(teams)
    key = prior_key(team_name)
    if key is None or key not in members:
        return {"rated": False, "count": len(members),
                "text": (f"{team_name} has no rating in our model yet (newly promoted or new to the "
                         f"data), so predictions use an estimate for a lower-table {league_name} side.")}
    unrated = max(0, len(current_clubs or []) - len(members))
    attack = sorted(members, key=lambda k: teams[k]["alpha"], reverse=True).index(key) + 1
    defence = sorted(members, key=lambda k: teams[k]["beta"]).index(key) + 1

    def phrase(rank: int, what: str) -> str:
        return f"the best {what}" if rank == 1 else f"the {ordinal(rank)}-best {what}"

    return {"rated": True, "attack_rank": attack, "defence_rank": defence, "count": len(members),
            "unrated": unrated,
            "text": (f"{team_name} has {phrase(attack, 'attack')} and {phrase(defence, 'defence')} "
                     f"of the {len(members)} {league_name} clubs our model rates"
                     + (f" ({unrated} newly promoted {'club uses' if unrated == 1 else 'clubs use'} "
                        f"an estimate instead)." if unrated else "."))}


# ── Squad lists on team pages (player page plan F3) ─────────────────────────

SQUAD_GROUPS = ("Goalkeeper", "Defender", "Midfielder", "Forward", "Other")


def squad_groups(roster: dict | None, league: str) -> dict | None:
    """An ESPN roster grouped by position, each player linking to their page.
    Within a group: most appearances first, then shirt number."""
    if not roster or not roster.get("players"):
        return None
    team_id = (roster.get("team") or {}).get("id")
    groups = {name: [] for name in SQUAD_GROUPS}
    for player in roster["players"]:
        href = f"/football/player/{player['id']}?league={league}"
        if team_id:
            href += f"&team={team_id}"
        groups.setdefault(player["group"], []).append({**player, "href": href})

    def order(player):
        try:
            number = int(player.get("jersey") or 999)
        except ValueError:
            number = 999
        return (-(player["stats"].get("apps") or 0), number)

    return {"team": roster.get("team") or {},
            "groups": [(name, sorted(groups[name], key=order)) for name in SQUAD_GROUPS if groups.get(name)],
            "count": len(roster["players"])}


# ── Wide-screen extras: home/away split and full match log ──────────────────

LOG_COLUMNS = {
    False: (("goals", "G"), ("assists", "A"), ("shots", "Sh"), ("on_target", "SoT"),
            ("fouls", "FC"), ("fouled", "FW"), ("offsides", "Off"), ("yellow", "YC"), ("red", "RC")),
    True: (("clean_sheet", "CS"), ("saves", "Sv"), ("conceded", "GA"), ("fouls", "FC"),
           ("fouled", "FW"), ("yellow", "YC"), ("red", "RC")),
}


def home_away_split(gamelog: dict | None, goalkeeper: bool) -> list[dict]:
    """Home and away records in the matches the player featured in."""
    rows = []
    for label, at_home in (("Home", True), ("Away", False)):
        matches = [m for m in (gamelog or {}).get("matches") or [] if m["home"] == at_home]
        if not matches:
            continue

        def total(key):
            return sum(m["stats"].get(key) or 0 for m in matches)

        played = len(matches)
        record = {r: sum(1 for m in matches if m.get("result") == r) for r in ("W", "D", "L")}
        if goalkeeper:
            figures = [("Saves", total("saves")), ("Conceded", total("conceded")),
                       ("Clean sheets", total("clean_sheet"))]
        else:
            figures = [("Goals", total("goals")), ("Assists", total("assists")),
                       ("Shots per match", round(total("shots") / played, 1))]
        rows.append({"label": label, "played": played, "record": record, "figures": figures})
    return rows


def match_log(rows: list[dict], goalkeeper: bool) -> dict:
    """Every league match this season (form rows), with all stat columns."""
    return {"columns": LOG_COLUMNS[goalkeeper], "rows": rows}


# ── Shooting and expected goals (plan F4, Melios Dira xG) ──────────────────

PITCH_W, PITCH_HALF = 68.0, 52.5   # metres: width, half length (shot map, goal at the top)
MAP_DEPTH = 36.0                   # the map shows the attacking third-and-a-bit


def _signed(value: float) -> str:
    return f"{value:+.1f}".replace("-", "−")


def xg_view(stats: dict | None, goalkeeper: bool) -> dict | None:
    """Tiles, a sentence and shot-map points from football_xg.player_season.
    None hides the section (no model, or a goalkeeper); an empty season gets
    an empty-state sentence instead of a blank card."""
    if goalkeeper or stats is None:
        return None
    if not stats.get("shots") and not stats.get("key_passes"):
        return {"empty": True, "matches_scored": stats.get("matches_scored", 0)}
    diff = stats["goals_minus_xg"]
    if stats["np_shots"] < 10:
        verdict = "Too few shots yet to judge finishing."
    elif diff >= 1.5:
        verdict = f"Scoring more than the chances suggest: {_signed(diff)} goals above expectation."
    elif diff <= -1.5:
        verdict = f"Scoring fewer than the chances suggest: {_signed(diff)} goals against expectation."
    else:
        verdict = "Scoring about as many as the chances suggest."
    tiles = [
        {"label": "xG", "value": f"{stats['np_xg']:.1f}", "note": f"{stats['np_goals']} non-penalty goals"},
        {"label": "Goals − xG", "value": _signed(diff), "note": "finishing v expectation"},
        {"label": "xG per shot", "value": f"{stats['xg_per_shot']:.2f}" if stats["xg_per_shot"] is not None else "—",
         "note": f"{stats['np_shots']} shots, no penalties"},
        {"label": "Big chances", "value": stats["big_chances"], "note": "shots worth 0.3 xG or more"},
        {"label": "xA", "value": f"{stats['xa']:.1f}",
         "note": f"{stats['key_passes']} chance{'s' if stats['key_passes'] != 1 else ''} created"},
    ]
    if stats["penalties"]:
        tiles.append({"label": "Penalties", "value": f"{stats['penalty_goals']}/{stats['penalties']}",
                      "note": "scored / taken"})
    points = shot_map_points(stats.get("map") or [])
    return {"empty": False, "tiles": tiles, "verdict": verdict, "points": points,
            "mapped": len(points), "shots": stats["shots"], "matches_scored": stats["matches_scored"]}


def shot_map_points(shots: list[dict], size: float = 1.0) -> list[dict]:
    """Shot-map circles in pitch metres (goal at the top), sized by xG,
    goals drawn last so they sit on top. Shared by player and team pages."""
    points = []
    for shot in shots:
        if shot.get("nx") is None:
            continue
        points.append({
            "x": round(shot["ny"] * PITCH_W, 2),
            "y": round(min(shot["nx"] * PITCH_HALF * 2, MAP_DEPTH - 1), 2),  # long shots sit on the edge
            "r": round(size * (0.5 + 2.1 * math.sqrt(max(shot["xg"], 0.0))), 2),
            "goal": bool(shot["goal"]), "penalty": bool(shot["penalty"]),
            "title": f"{shot.get('date') or ''} {shot.get('minute') or ''} · {shot['xg']:.2f} xG"
                     f"{' · goal' if shot['goal'] else ''}{' · penalty' if shot['penalty'] else ''}"
                     f"{' · header' if shot.get('header') else ''}"
                     f"{' · ' + shot['player_name'] if shot.get('player_name') else ''}",
        })
    points.sort(key=lambda p: (p["goal"], -p["r"]))
    return points
