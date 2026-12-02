"""Football player data from ESPN's public soccer API (player page plan, F1).

The football player page used to look players up by name on TheSportsDB. This
module gives it stable ESPN athlete ids and the data behind each section:

  roster    site/v2/sports/soccer/{slug}/teams/{team}/roster
            squad with bio, status and season totals (apps, goals, saves...)
  athlete   common/v3/sports/soccer/{slug}/athletes/{id}          bio
  gamelog   common/v3/sports/soccer/{slug}/athletes/{id}/gamelog  this season
  stats     common/v3/sports/soccer/athletes/{id}/stats[?team=]   career rows,
            one request per club (the default covers only the current club)
  schedule  site/v2/sports/soccer/{slug}/teams/{team}/schedule?fixture=true
            the club's upcoming matches (next match; shared by the squad)

Only *parsed* results are persisted (provider_api_cache, keys prefixed with
CACHE_VERSION): the raw payloads are 20-300 KB each. A stale copy is served
while a background refresh runs; a failed fetch or an unexpected payload is
never cached and starts a FAILURE_COOLDOWN, during which the stale copy (or
None) is returned. ESPN does not provide minutes, xG or most footballers'
headshots, so nothing here pretends to.

The API is unofficial; parsers raise ShapeError on an unexpected payload and
callers get None or the last good copy, never an exception.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from difflib import SequenceMatcher
from urllib.parse import quote

from background_refresh import refresh_async, too_old
from espn_lineups import BASE as SITE, ESPN_SLUGS, MIN_NAME_SCORE, TEAMS_TTL, USER_AGENT, team_score
from http_resilience import urlopen_with_retry

WEB = "https://site.web.api.espn.com/apis/common/v3/sports/soccer"
CACHE_VERSION = "espnp1"
TTL = {
    "teams": TEAMS_TTL,
    "roster": 6 * 60 * 60,
    "athlete": 24 * 60 * 60,
    "gamelog": 15 * 60,
    "career": 24 * 60 * 60,
    "schedule": 60 * 60,
}
FAILURE_COOLDOWN = 60
MAX_CAREER_TEAMS = 12
POSITION_GROUPS = {"G": "Goalkeeper", "D": "Defender", "M": "Midfielder", "F": "Forward"}

_recent_failures: dict[str, float] = {}


class ShapeError(ValueError):
    """The ESPN payload did not have the expected structure."""


# ── Fetching and caching ────────────────────────────────────────────────────

def _fetch_json(url: str, opener=None) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
    with (opener or urlopen_with_retry)(req, timeout=10) as resp:
        return json.loads(resp.read().decode())


def _cache_get(key: str) -> dict | None:
    from predictions import get_provider_api_cache
    return get_provider_api_cache(key)


def _cache_set(key: str, fetched_at: float, payload: dict) -> None:
    from predictions import save_provider_api_cache
    save_provider_api_cache(key, fetched_at, payload)


def _cooling_down(key: str) -> bool:
    failed_at = _recent_failures.get(key)
    return failed_at is not None and time.time() - failed_at < FAILURE_COOLDOWN


def _cached_parsed(key: str, ttl, produce, fetch=None, block: bool = True) -> dict | None:
    """Parsed payload for ``key``: fresh copy, stale copy while refreshing in
    the background, or a synchronous ``produce(fetch)``. Failures are not
    cached; the stale copy (or None) is returned instead. With
    ``block=False`` a missing (or far too old) copy is fetched in the
    background and None is returned at once. ``ttl`` may be a function of
    the cached payload (e.g. shorter while a match is live)."""
    full_key = f"{CACHE_VERSION}:{key}"
    cached = _cache_get(full_key)

    def fetch_and_store() -> dict:
        try:
            payload = produce(fetch or _fetch_json)
        except Exception as exc:
            _recent_failures[full_key] = time.time()
            print(f"[espn players] {key} failed: {exc!r}")
            raise
        _recent_failures.pop(full_key, None)
        _cache_set(full_key, time.time(), payload)
        return payload

    if cached:
        age = time.time() - cached["fetched_at"]
        if callable(ttl):
            ttl = ttl(cached["payload"])
        if age < ttl:
            return cached["payload"]
        if _cooling_down(full_key):
            return cached["payload"]
        if not too_old(age, ttl):
            refresh_async(full_key, fetch_and_store)
            return cached["payload"]
    elif _cooling_down(full_key):
        return None
    if not block:
        refresh_async(full_key, fetch_and_store)
        return cached["payload"] if cached else None
    try:
        return fetch_and_store()
    except Exception:
        return cached["payload"] if cached else None


def _slug(league: str) -> str:
    slug = ESPN_SLUGS.get(league or "")
    if not slug:
        raise ValueError(f"unsupported league {league!r}")
    return slug


# ── Small parsing helpers ───────────────────────────────────────────────────

def _num(value):
    if value is None or value == "":
        return None
    try:
        number = float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return int(number) if number.is_integer() else number


def _logo(team: dict) -> str | None:
    if team.get("logo"):
        return team["logo"]
    for logo in team.get("logos") or []:
        if logo.get("href"):
            return logo["href"]
    return None


def _team(team: dict) -> dict:
    return {"id": str(team.get("id") or ""), "name": team.get("displayName") or team.get("name") or "",
            "abbr": team.get("abbreviation") or "", "logo": _logo(team),
            "color": team.get("color") or None}


def name_key(value: str) -> str:
    """Accent- and punctuation-insensitive form of a person's name."""
    text = unicodedata.normalize("NFKD", value or "")
    text = text.replace("ø", "o").replace("Ø", "O").replace("ß", "ss").replace("æ", "ae")
    text = text.encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", text).split())


def _height_cm(inches) -> int | None:
    value = _num(inches)
    return round(value * 2.54) if value else None


def _iso_date(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def season_label(year: int | None) -> str:
    return f"{year}/{(year + 1) % 100:02d}" if year else "—"


# ── League teams and rosters ────────────────────────────────────────────────

def parse_teams(payload: dict) -> list[dict]:
    try:
        teams = payload["sports"][0]["leagues"][0]["teams"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ShapeError("teams") from exc
    parsed = [_team(t.get("team") or {}) for t in teams]
    parsed = [t for t in parsed if t["id"] and t["name"]]
    if not parsed:
        raise ShapeError("no teams")
    return parsed


def league_teams(league: str, fetch=None, block: bool = True) -> list[dict] | None:
    slug = _slug(league)
    data = _cached_parsed(
        f"teams:{slug}", TTL["teams"],
        lambda f: {"teams": parse_teams(f(f"{SITE}/{slug}/teams"))}, fetch, block=block)
    return data["teams"] if data else None


def find_team(team_name: str, league: str, fetch=None, block: bool = True) -> dict | None:
    """The ESPN club in ``league`` best matching one of the app's team names."""
    from espn_lineups import _canonical

    teams = league_teams(league, fetch, block=block) or []
    wanted = _canonical(team_name)

    def rank(team):
        # team_score gives 1.0 to any containment ("Paris" in "Paris Saint-Germain",
        # "Milan" in "Internazionale Milano"); break ties on whole-name similarity.
        return (team_score(team_name, team["name"]),
                SequenceMatcher(None, wanted, _canonical(team["name"])).ratio())

    best = max(teams, key=rank, default=None)
    return best if best and rank(best)[0] >= MIN_NAME_SCORE else None


def _stat_map(athlete: dict) -> dict:
    stats = {}
    splits = (athlete.get("statistics") or {}).get("splits") or {}
    for category in splits.get("categories") or []:
        for stat in category.get("stats") or []:
            if stat.get("abbreviation"):
                stats[stat["abbreviation"]] = _num(stat.get("value"))
    return stats


def _injury(athlete: dict) -> dict | None:
    for injury in athlete.get("injuries") or []:
        status = injury.get("status") or (injury.get("type") or {}).get("description")
        detail = ((injury.get("details") or {}).get("type") or injury.get("shortComment")
                  or injury.get("longComment"))
        if status or detail:
            return {"status": status or "Injured", "detail": detail}
    return None


def parse_roster_player(athlete: dict) -> dict:
    position = athlete.get("position") or {}
    stats = _stat_map(athlete)
    apps, subs = stats.get("APP"), stats.get("SUB")
    return {
        "id": str(athlete.get("id") or ""),
        "name": athlete.get("displayName") or athlete.get("fullName") or "",
        "short_name": athlete.get("shortName") or "",
        "jersey": athlete.get("jersey") or None,
        "position_code": position.get("abbreviation") or None,
        "position": position.get("displayName") or position.get("name") or None,
        "group": POSITION_GROUPS.get(position.get("abbreviation") or "", "Other"),
        "age": _num(athlete.get("age")),
        "dob": (athlete.get("dateOfBirth") or "")[:10] or None,
        "height_cm": _height_cm(athlete.get("height")),
        "nationality": athlete.get("citizenship") or None,
        "flag": (athlete.get("flag") or {}).get("href"),
        "status": (athlete.get("status") or {}).get("name") or None,
        "injury": _injury(athlete),
        "has_stats": bool(stats),
        "stats": {
            "apps": apps, "subs": subs,
            "starts": apps - subs if apps is not None and subs is not None else None,
            "goals": stats.get("G"), "assists": stats.get("A"),
            "shots": stats.get("SHOT"), "on_target": stats.get("SOG"),
            "fouls": stats.get("FC"), "fouled": stats.get("FA"), "offsides": stats.get("OFF"),
            "yellow": stats.get("YC"), "red": stats.get("RC"), "own_goals": stats.get("OG"),
            "saves": stats.get("SV"), "shots_faced": stats.get("SHF"), "conceded": stats.get("GA"),
        },
    }


def parse_roster(payload: dict) -> dict:
    athletes = payload.get("athletes")
    if not isinstance(athletes, list) or not isinstance(payload.get("team"), dict):
        raise ShapeError("roster")
    players = [parse_roster_player(a) for a in athletes if isinstance(a, dict)]
    players = [p for p in players if p["id"] and p["name"]]
    if not players:
        raise ShapeError("empty roster")
    return {"team": _team(payload["team"]), "players": players}


def team_roster(team_id: str, league: str, fetch=None, block: bool = True) -> dict | None:
    slug = _slug(league)
    team_id = str(int(team_id))
    return _cached_parsed(
        f"roster:{slug}:{team_id}", TTL["roster"],
        lambda f: parse_roster(f(f"{SITE}/{slug}/teams/{team_id}/roster")), fetch, block=block)


def roster_player(roster: dict | None, athlete_id: str) -> dict | None:
    for player in (roster or {}).get("players", []):
        if player["id"] == str(athlete_id):
            return player
    return None


# ── Name -> athlete id ──────────────────────────────────────────────────────

def match_player(name: str, players: list[dict]) -> dict | None:
    """The one roster entry matching ``name``, or None if absent or ambiguous.

    Tries, in order: the full name, the short name ("M. Ødegaard"), a unique
    surname, then a close fuzzy match that is clearly better than the next."""
    wanted = name_key(name)
    if not wanted or not players:
        return None
    keyed = [(name_key(p["name"]), p) for p in players]
    exact = [p for k, p in keyed if k == wanted]
    if len(exact) == 1:
        return exact[0]
    short = [p for p in players if name_key(p.get("short_name", "")) == wanted]
    if len(short) == 1:
        return short[0]
    surname = wanted.split()[-1]
    by_surname = [p for k, p in keyed if k.split() and k.split()[-1] == surname]
    if len(by_surname) == 1 and (len(wanted.split()) == 1 or
                                  by_surname[0]["name"] and
                                  name_key(by_surname[0]["name"])[0] == wanted[0]):
        return by_surname[0]
    ranked = sorted(((SequenceMatcher(None, wanted, k).ratio(), p) for k, p in keyed),
                    key=lambda pair: pair[0], reverse=True)
    if ranked and ranked[0][0] >= 0.85 and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.08):
        return ranked[0][1]
    return None


def resolve_player(name: str, team_name: str, league: str, fetch=None) -> dict | None:
    """{"athlete_id", "team_id"} for a player named on one of our pages."""
    team = find_team(team_name, league, fetch) if team_name else None
    if not team:
        return None
    roster = team_roster(team["id"], league, fetch)
    player = match_player(name, (roster or {}).get("players", []))
    return {"athlete_id": player["id"], "team_id": team["id"]} if player else None


# ── Athlete bio ─────────────────────────────────────────────────────────────

def parse_athlete(payload: dict) -> dict:
    athlete = payload.get("athlete")
    if not isinstance(athlete, dict) or not athlete.get("id"):
        raise ShapeError("athlete")
    position = athlete.get("position") or {}
    dob = athlete.get("displayDOB") or ""
    try:
        dob = datetime.strptime(dob, "%d/%m/%Y").strftime("%Y-%m-%d") if dob else None
    except ValueError:
        dob = None
    return {
        "id": str(athlete["id"]),
        "name": athlete.get("displayName") or athlete.get("fullName") or "",
        "first_name": athlete.get("firstName") or "",
        "last_name": athlete.get("lastName") or "",
        "jersey": (athlete.get("displayJersey") or athlete.get("jersey") or "").lstrip("#") or None,
        "position": position.get("displayName") or position.get("name") or None,
        "position_code": position.get("abbreviation") or None,
        "team": _team(athlete.get("team") or {}) if athlete.get("team") else None,
        "dob": dob,
        "age": _num(athlete.get("age")),
        "height": athlete.get("displayHeight") or None,
        "weight": athlete.get("displayWeight") or None,
        "nationality": athlete.get("citizenship") or None,
        "flag": (athlete.get("flag") or {}).get("href"),
        "status": (athlete.get("status") or {}).get("name") or None,
        "headshot": (athlete.get("headshot") or {}).get("href"),
    }


def athlete_profile(athlete_id: str, league: str, fetch=None) -> dict | None:
    slug = _slug(league)
    athlete_id = str(int(athlete_id))
    return _cached_parsed(
        f"athlete:{slug}:{athlete_id}", TTL["athlete"],
        lambda f: parse_athlete(f(f"{WEB}/{slug}/athletes/{athlete_id}")), fetch)


# ── Game log ────────────────────────────────────────────────────────────────

GAMELOG_KEYS = {"G": "goals", "A": "assists", "SHOT": "shots", "SOG": "on_target",
                "FC": "fouls", "FA": "fouled", "OFF": "offsides", "YC": "yellow", "RC": "red",
                "CS": "clean_sheet", "SV": "saves", "GA": "conceded"}


def parse_gamelog(payload: dict) -> dict:
    labels, events = payload.get("labels"), payload.get("events")
    if not isinstance(labels, list) or not isinstance(events, dict):
        raise ShapeError("gamelog")
    keys = [GAMELOG_KEYS.get(label, label.lower()) for label in labels]
    matches = []
    for season_type in payload.get("seasonTypes") or []:
        for category in season_type.get("categories") or []:
            for row in category.get("events") or []:
                event = events.get(str(row.get("eventId")))
                if not event:
                    continue
                values = row.get("stats") or []
                home = event.get("atVs") == "vs"
                team_id = str((event.get("team") or {}).get("id") or "")
                home_score, away_score = _num(event.get("homeTeamScore")), _num(event.get("awayTeamScore"))
                for_score, against = ((home_score, away_score)
                                      if str(event.get("homeTeamId")) == team_id
                                      else (away_score, home_score))
                matches.append({
                    "event_id": str(event.get("id")),
                    "date": _iso_date(event.get("gameDate")),
                    "home": home,
                    "opponent": _team(event.get("opponent") or {}),
                    "team_id": team_id,
                    "result": event.get("gameResult") or None,
                    "score_for": for_score, "score_against": against,
                    "competition": event.get("leagueShortName") or event.get("leagueName") or None,
                    "stats": {k: _num(v) for k, v in zip(keys, values)},
                })
    matches.sort(key=lambda m: m["date"] or "", reverse=True)
    season = None
    for option in ((payload.get("filters") or [{}])[0].get("options") or []):
        if option.get("value") == (payload.get("filters") or [{}])[0].get("value"):
            season = option.get("displayValue")
    return {"labels": keys, "season": season, "matches": matches}


def athlete_gamelog(athlete_id: str, league: str, fetch=None) -> dict | None:
    slug = _slug(league)
    athlete_id = str(int(athlete_id))
    return _cached_parsed(
        f"gamelog:{slug}:{athlete_id}", TTL["gamelog"],
        lambda f: parse_gamelog(f(f"{WEB}/{slug}/athletes/{athlete_id}/gamelog")), fetch)


# ── Career by club and competition ──────────────────────────────────────────

CAREER_KEYS = {"STRT": "starts", "G": "goals", "A": "assists", "SHOT": "shots", "SOG": "on_target",
               "YC": "yellow", "RC": "red", "FC": "fouls", "FA": "fouled", "OFF": "offsides",
               "CS": "clean_sheets", "SV": "saves", "GA": "conceded"}


INTERNATIONAL_COMPETITIONS = ("fifa.", "uefa.euro", "uefa.nations", "uefa.worldq", "conmebol.",
                              "concacaf.", "caf.", "afc.asian", "olympics")


def _is_national(team_slug: str | None, team_name: str | None, league_slug: str | None) -> bool:
    """Senior or youth national team. Senior sides have dot-less slugs ("nor");
    youth sides ("Norway U20") look like clubs, so also check the name and the
    competition."""
    if "." not in (team_slug or "."):
        return True
    if re.search(r"\bU-?\d{2}\b", team_name or ""):
        return True
    return (league_slug or "").startswith(INTERNATIONAL_COMPETITIONS)


def _season_text(display_name: str | None, year) -> str:
    """Season from an ESPN name: "2024-25 English Premier League" gives "2024-25".
    Nations League group rows are named "League A", so fall back to the year."""
    found = re.match(r"\s*(\d{4}(?:-\d{2})?)(?!\d)", display_name or "")
    return found.group(1) if found else (str(year) if year else "—")


def parse_career_stats(payload: dict) -> dict:
    """Rows {team, competition, season, stats} plus the club filter options."""
    categories = payload.get("categories")
    if not isinstance(categories, list):
        raise ShapeError("stats")
    teams, leagues = payload.get("teams") or {}, payload.get("leagues") or {}
    rows: dict[tuple, dict] = {}
    for category in categories:
        labels = category.get("labels") or category.get("names") or []
        for line in category.get("statistics") or []:
            season = line.get("season") or {}
            year = _num(season.get("year"))
            key = (line.get("teamSlug"), line.get("leagueSlug"), year,
                   (season.get("type") or {}).get("id"))
            team = teams.get(line.get("teamSlug")) or {"id": line.get("teamId")}
            league = leagues.get(line.get("leagueSlug")) or {}
            row = rows.setdefault(key, {
                "team": _team(team),
                "national": _is_national(line.get("teamSlug"), team.get("displayName"),
                                         line.get("leagueSlug")),
                "competition": league.get("displayName") or league.get("name") or line.get("leagueSlug"),
                "competition_slug": line.get("leagueSlug"),
                "season_year": year,
                "season": _season_text(season.get("displayName"), year),
                "stats": {},
            })
            for label, value in zip(labels, line.get("stats") or []):
                row["stats"][CAREER_KEYS.get(label, label.lower())] = _num(value)
    club_filter = next((f for f in payload.get("filters") or [] if f.get("name") == "team"), {})
    options = [{"id": str(o.get("value")), "name": o.get("displayValue")}
               for o in club_filter.get("options") or [] if o.get("value")]
    return {"rows": list(rows.values()), "teams": options,
            "default_team": str(club_filter.get("value") or "")}


def _produce_career(athlete_id: str, fetch) -> dict:
    base = f"{WEB}/athletes/{athlete_id}/stats"
    first = parse_career_stats(fetch(base))
    others = [t for t in first["teams"] if t["id"] != first["default_team"]][:MAX_CAREER_TEAMS]
    rows = list(first["rows"])
    fetched = 0
    if others:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = pool.map(lambda t: _try_parse(fetch, f"{base}?team={quote(t['id'])}"), others)
            for result in results:
                if result:
                    fetched += 1
                    rows.extend(result["rows"])
    seen, unique = set(), []
    for row in rows:
        key = (row["team"]["id"], row["competition_slug"], row["season_year"], row["season"])
        if key not in seen:
            seen.add(key)
            unique.append(row)
    unique.sort(key=lambda r: (r["season_year"] or 0, not r["national"]), reverse=True)
    all_others = [t for t in first["teams"] if t["id"] != first["default_team"]]
    return {"rows": unique, "complete": fetched == len(all_others)}


def _try_parse(fetch, url):
    try:
        return parse_career_stats(fetch(url))
    except Exception as exc:
        print(f"[espn players] career part failed {url}: {exc!r}")
        return None


def athlete_career(athlete_id: str, fetch=None, block: bool = True) -> dict | None:
    """Career rows. ``block=False`` returns None at once when nothing is
    cached yet and loads it in the background (about 3 s for players with
    many clubs), so a first page view is not held up."""
    athlete_id = str(int(athlete_id))
    return _cached_parsed(f"career:{athlete_id}", TTL["career"],
                          lambda f: _produce_career(athlete_id, f), fetch, block=block)


def career_clubs(career: dict | None) -> list[dict]:
    """One entry per club (not national team), most recent first, with the
    seasons spanned and league totals - for the club timeline strip."""
    clubs: dict[str, dict] = {}
    for row in (career or {}).get("rows", []):
        if row["national"] or not row["team"]["id"]:
            continue
        club = clubs.setdefault(row["team"]["id"], {
            "team": row["team"], "first": row["season_year"], "last": row["season_year"],
            "starts": 0, "goals": 0, "assists": 0})
        year = row["season_year"] or 0
        club["first"] = min(club["first"] or year, year)
        club["last"] = max(club["last"] or year, year)
        for key in ("starts", "goals", "assists"):
            club[key] += row["stats"].get(key) or 0
    return sorted(clubs.values(), key=lambda c: (c["last"] or 0, c["first"] or 0), reverse=True)


# ── Next match (club schedule, shared by the whole squad) ───────────────────

def parse_schedule(payload: dict) -> dict:
    """{"upcoming": [...]} from a team schedule requested with fixture=true."""
    events = payload.get("events") if isinstance(payload, dict) else None
    if not isinstance(events, list):
        raise ShapeError("schedule")
    upcoming = []
    for event in events:
        competition = (event.get("competitions") or [{}])[0]
        state = ((competition.get("status") or {}).get("type") or {}).get("state")
        when = _iso_date(event.get("date"))
        sides = {c.get("homeAway"): _team(c.get("team") or {})
                 for c in competition.get("competitors") or []}
        if state not in (None, "pre") or not when or not {"home", "away"} <= set(sides):
            continue
        upcoming.append({
            "event_id": str(event.get("id")), "date": when,
            "home": sides["home"], "away": sides["away"],
            "competition": (event.get("league") or {}).get("abbreviation")
                           or (event.get("seasonType") or {}).get("name"),
            "venue": (competition.get("venue") or {}).get("fullName"),
        })
    upcoming.sort(key=lambda m: m["date"])
    return {"upcoming": upcoming}


def team_next_match(team_id: str, league: str, fetch=None, now: datetime | None = None) -> dict | None:
    slug = _slug(league)
    team_id = str(int(team_id))
    data = _cached_parsed(
        f"schedule:{slug}:{team_id}", TTL["schedule"],
        lambda f: parse_schedule(f(f"{SITE}/{slug}/teams/{team_id}/schedule?fixture=true")), fetch)
    now = now or datetime.now(timezone.utc)
    for match in (data or {}).get("upcoming", []):
        if datetime.fromisoformat(match["date"]) >= now:
            return match
    return None


# ── Everything a player page needs, fetched in parallel ─────────────────────

def player_bundle(athlete_id: str, league: str, team_id: str | None = None, fetch=None,
                  wait_for_career: bool = True) -> dict:
    """Bio, club roster entry, game log, career and next match for one player.

    With ``team_id`` all five lookups run at once; without it the bio is read
    first to learn the club. A cold page costs about the slowest single call
    (about 3 s for career), a warm one only cache reads. Missing parts are
    None; the page shows an explanation for each."""
    athlete_id = str(int(athlete_id))
    team_id = str(int(team_id)) if team_id else None
    _slug(league)
    bio = None
    if not team_id:
        bio = athlete_profile(athlete_id, league, fetch)
        team_id = ((bio or {}).get("team") or {}).get("id") or None
    jobs = {
        "gamelog": lambda: athlete_gamelog(athlete_id, league, fetch),
        "career": lambda: athlete_career(athlete_id, fetch, block=wait_for_career),
    }
    if bio is None:
        jobs["bio"] = lambda: athlete_profile(athlete_id, league, fetch)
    if team_id:
        jobs["roster"] = lambda: team_roster(team_id, league, fetch)
        jobs["next_match"] = lambda: team_next_match(team_id, league, fetch)
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(job) for name, job in jobs.items()}
        results = {}
        for name, future in futures.items():
            try:
                results[name] = future.result()
            except Exception as exc:  # validation errors are raised before this point
                print(f"[espn players] bundle part {name} failed: {exc!r}")
                results[name] = None
    bio = bio or results.get("bio")
    roster = results.get("roster")
    player = roster_player(roster, athlete_id)
    gamelog = results.get("gamelog")
    return {
        "athlete_id": athlete_id, "league": league, "team_id": team_id,
        "bio": bio, "roster_entry": player,
        "team": (roster or {}).get("team") or (bio or {}).get("team"),
        "gamelog": gamelog, "career": results.get("career"),
        "career_pending": results.get("career") is None and not wait_for_career,
        "clubs": career_clubs(results.get("career")),
        "next_match": results.get("next_match"),
        "summary": season_summary(player, gamelog),
    }


# ── Season summary (position-aware tiles) ───────────────────────────────────

def _ratio(numerator, denominator, digits=2):
    if numerator is None or not denominator:
        return None
    return round(numerator / denominator, digits)


def season_summary(player: dict | None, gamelog: dict | None = None) -> dict:
    """Headline tiles for "this season". Goalkeepers get saves, goals against,
    save percentage and clean sheets; everyone else gets goals, assists and
    shooting. Values ESPN does not have stay None (shown as a dash)."""
    if not player or not player.get("has_stats"):
        return {"available": False, "tiles": [], "goalkeeper": bool(player and player.get("position_code") == "G")}
    s = player["stats"]
    apps = s.get("apps")
    starts_note = (f"{s['starts']} starts · {s['subs']} off the bench"
                   if s.get("starts") is not None and s.get("subs") is not None else None)
    tiles = [{"label": "Appearances", "value": apps, "note": starts_note}]
    goalkeeper = player.get("position_code") == "G"
    if goalkeeper:
        saves, conceded = s.get("saves"), s.get("conceded")
        faced_on_target = (saves or 0) + (conceded or 0)
        clean_sheets = None
        if gamelog and "clean_sheet" in gamelog.get("labels", []):
            clean_sheets = sum(m["stats"].get("clean_sheet") or 0 for m in gamelog.get("matches", []))
        tiles += [
            {"label": "Saves", "value": saves, "note": None},
            {"label": "Goals conceded", "value": conceded, "note": None},
            {"label": "Save rate", "value": (f"{round(100 * saves / faced_on_target)}%"
                                             if saves is not None and faced_on_target else None),
             "note": "Saves ÷ shots on target faced"},
            {"label": "Clean sheets", "value": clean_sheets, "note": "League matches"},
        ]
    else:
        goals, assists = s.get("goals"), s.get("assists")
        involvement = None if goals is None and assists is None else (goals or 0) + (assists or 0)
        tiles += [
            {"label": "Goals", "value": goals, "note": None},
            {"label": "Assists", "value": assists, "note": None},
            {"label": "Shots", "value": s.get("shots"),
             "note": f"{s['on_target']} on target" if s.get("on_target") is not None else None},
            {"label": "G + A per appearance", "value": _ratio(involvement, apps),
             "note": "Goals plus assists ÷ appearances"},
        ]
    tiles.append({"label": "Cards", "value": (f"{s.get('yellow') or 0} Y · {s.get('red') or 0} R"
                                              if s.get("yellow") is not None or s.get("red") is not None
                                              else None), "note": None})
    return {"available": True, "tiles": tiles, "goalkeeper": goalkeeper}
