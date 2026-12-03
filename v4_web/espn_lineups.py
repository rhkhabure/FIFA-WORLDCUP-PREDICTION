"""Pregame lineups from ESPN's public soccer API (plan P6.4 step 3).

Replaces FotMob via parse.bot as the primary lineup source: since about
2026-11-30 FotMob answers parse.bot's scraper with HTTP 401, so no fixture
could be mapped. ESPN needs no key. Two endpoints are used:

  scoreboard  /apis/site/v2/sports/soccer/{slug}/scoreboard?dates=YYYYMMDD
              finds the ESPN event for a fixture (one request per league-date,
              cached for DATE_TTL);
  summary     /apis/site/v2/sports/soccer/{slug}/summary?event={id}
              holds both rosters with a ``starter`` flag and the formation.

ESPN usually publishes lineups about an hour before kickoff. Lookups are
allowed only in the same windows as the FotMob client (lineup window before
kickoff, live window after), confirmed lineups are kept, and an empty roster
is retried after LINEUP_RETRY_TTL. get_lineup returns the FotMob client's
shape so the lineup adjustment code is unchanged.

The API is unofficial and may change without notice; parsing is defensive and
an unexpected payload yields None (logged as an attempt), never an exception.
"""

from __future__ import annotations

import json
import functools
import re
import time
import unicodedata
import urllib.request
from datetime import datetime, timedelta, timezone

from fotmob import _match_window_is_active, _parse_kickoff, lineup_window_is_open
from http_resilience import urlopen_with_retry

BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer"
USER_AGENT = "MeliosDira/4.2"
ESPN_SLUGS = {"pl": "eng.1", "laliga": "esp.1", "seriea": "ita.1",
              "bundesliga": "ger.1", "ligue1": "fra.1"}
DATE_TTL = 6 * 60 * 60
LINEUP_RETRY_TTL = 10 * 60
KICKOFF_TOLERANCE = timedelta(hours=3)
MIN_NAME_SCORE = 0.6
SOURCE = "espn"

_NOISE = {"fc", "cf", "afc", "sc", "ac", "as", "ssc", "us", "ss", "club", "de", "calcio",
          "fsv", "vfl", "vfb", "tsg", "rc", "sv", "ogc", "losc", "rcd", "ud", "cd", "ca",
          "sco", "hsc", "bc", "cfc", "the", "and", "y", "of"}


def _fetch_json(url: str, opener=None) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/json"})
    with (opener or urlopen_with_retry)(req, timeout=10) as resp:
        return json.loads(resp.read().decode())


def _cached(cache_key: str, url: str, ttl, fetch=None) -> dict | None:
    """Persisted fetch: reuse a stored payload younger than ``ttl(payload)``
    seconds; otherwise fetch and store. On a fetch error, the stale payload."""
    from predictions import get_provider_api_cache, save_provider_api_cache

    cached = get_provider_api_cache(cache_key)
    now = time.time()
    if cached and now - cached["fetched_at"] < ttl(cached["payload"]):
        return cached["payload"]
    try:
        payload = (fetch or _fetch_json)(url)
    except Exception as exc:
        print(f"[espn] fetch failed {url}: {exc}")
        return cached["payload"] if cached else None
    save_provider_api_cache(cache_key, now, payload)
    return payload


# ── Team matching ───────────────────────────────────────────────────────────

def _variants(name: str) -> set[str]:
    """The raw name and its app alias, normalised (either may match ESPN)."""
    from v4_backend.feature_builder import TEAM_NAME_ALIASES

    return {v for v in (_canonical(name), _canonical(TEAM_NAME_ALIASES.get(name, name))) if v}


def _canonical(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    tokens = re.sub(r"[^a-z0-9 ]", " ", text).split()
    kept = [t for t in tokens if t not in _NOISE and not t.isdigit()]
    return " ".join(kept or tokens)


_SHORT = {"man": "manchester", "utd": "united", "nott": "nottingham", "nottm": "nottingham",
          "m": "", "spurs": "tottenham", "wolves": "wolverhampton", "atl": "atletico"}


@functools.lru_cache(maxsize=50_000)
def team_score(a: str, b: str) -> float:
    """0..1 similarity of two club names (raw or aliased, noise removed)."""
    return max((_name_score(x, y) for x in _variants(a) for y in _variants(b)), default=0.0)


def _name_score(ca: str, cb: str) -> float:
    if not ca or not cb:
        return 0.0
    if ca == cb or ca in cb or cb in ca:
        return 1.0
    ta = {_SHORT.get(t, t) for t in ca.split()} - {""}
    tb = {_SHORT.get(t, t) for t in cb.split()} - {""}
    if ta and tb and (ta <= tb or tb <= ta):
        return 0.95
    from difflib import SequenceMatcher
    return max(len(ta & tb) / max(1, len(ta | tb)), SequenceMatcher(None, ca, cb).ratio())


def find_event(home: str, away: str, league: str, kickoff_utc: str | None,
               scoreboard: dict | None = None) -> dict | None:
    """The ESPN event for a fixture: {"id", "slug", "home", "away"} or None."""
    slug = ESPN_SLUGS.get(league or "pl")
    kickoff = _parse_kickoff(kickoff_utc)
    if not slug or not kickoff:
        return None
    if scoreboard is None:
        date = kickoff.strftime("%Y%m%d")
        scoreboard = _cached(f"espn:scoreboard:{slug}:{date}",
                             f"{BASE}/{slug}/scoreboard?dates={date}",
                             lambda _p: DATE_TTL) or {}
    best, best_score = None, 0.0
    for ev in scoreboard.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        teams = {t.get("homeAway"): t.get("team", {}).get("displayName", "")
                 for t in comp.get("competitors", [])}
        when = _parse_kickoff(ev.get("date"))
        if not when or abs(when - kickoff) > KICKOFF_TOLERANCE:
            continue
        score = min(team_score(home, teams.get("home", "")),
                    team_score(away, teams.get("away", "")))
        if score > best_score:
            best, best_score = {"id": str(ev.get("id")), "slug": slug,
                                "home": teams.get("home"), "away": teams.get("away")}, score
    return best if best_score >= MIN_NAME_SCORE else None


# ── League membership (keeps cup ties out of league logs) ───────────────────

TEAMS_TTL = 24 * 60 * 60


def league_teams(league: str, fetch=None) -> list[str] | None:
    """Current clubs in a league from ESPN (cached a day); None if unavailable."""
    slug = ESPN_SLUGS.get(league or "pl")
    if not slug:
        return None
    data = _cached(f"espn:teams:{slug}", f"{BASE}/{slug}/teams", lambda _p: TEAMS_TTL, fetch)
    try:
        teams = [t["team"]["displayName"] for t in data["sports"][0]["leagues"][0]["teams"]]
    except (KeyError, IndexError, TypeError):
        return None
    return teams or None


def is_league_fixture(home: str, away: str, league: str, teams: list[str] | None = None,
                      fetch=None) -> bool | None:
    """True if both clubs are in the league, False if either is not, None if
    the team list is unavailable (callers then fail open and record it)."""
    teams = teams if teams is not None else league_teams(league, fetch)
    if not teams:
        return None
    return all(max(team_score(side, t) for t in teams) >= MIN_NAME_SCORE for side in (home, away))


# ── Lineups ─────────────────────────────────────────────────────────────────

def _lineup_entry(player: dict) -> dict:
    athlete = player.get("athlete") or {}
    position = player.get("position") or {}
    return {"id": str(athlete.get("id") or "") or None, "name": athlete.get("displayName"),
            "jersey": player.get("jersey") or athlete.get("jersey") or None,
            "position": position.get("abbreviation") or position.get("displayName") or None,
            "starter": bool(player.get("starter")),
            "subbed_in": _did_sub(player.get("subbedIn")), "subbed_out": _did_sub(player.get("subbedOut"))}


def _did_sub(value) -> bool:
    """ESPN sends {"didSub": false}; any object is truthy, so read the flag.
    The summary is cached once the lineup is confirmed (before kickoff), so
    these reflect that moment and are not shown on the page."""
    if isinstance(value, dict):
        return bool(value.get("didSub"))
    return bool(value)


def parse_summary(summary: dict) -> dict | None:
    """FotMob-shaped lineup dict from an ESPN summary, or None without starters."""
    sides = {}
    details = {}
    for roster in summary.get("rosters") or []:
        side = roster.get("homeAway")
        players = roster.get("roster") or []
        details[side] = {"team_id": str((roster.get("team") or {}).get("id") or "") or None,
                         "players": [_lineup_entry(p) for p in players
                                     if (p.get("athlete") or {}).get("displayName")]}
        starters = [p.get("athlete", {}).get("displayName") for p in players if p.get("starter")]
        subs = [p.get("athlete", {}).get("displayName") for p in players if not p.get("starter")]
        sides[side] = {"starters": [s for s in starters if s], "subs": [s for s in subs if s],
                       "formation": roster.get("formation") or "4-3-3"}
    if not sides.get("home", {}).get("starters") or not sides.get("away", {}).get("starters"):
        return None
    comp = ((summary.get("header") or {}).get("competitions") or [{}])[0]
    status = (comp.get("status") or {}).get("type") or {}
    score = {t.get("homeAway"): int(t.get("score") or 0) for t in comp.get("competitors", [])
             if t.get("homeAway") in ("home", "away")}
    return {
        "home_formation": sides["home"]["formation"],
        "away_formation": sides["away"]["formation"],
        "home_players": sides["home"]["starters"],
        "away_players": sides["away"]["starters"],
        "home_subs": sides["home"]["subs"],
        "away_subs": sides["away"]["subs"],
        # Player page plan F3: ids for linking names to player pages.
        "home_team_id": details.get("home", {}).get("team_id"),
        "away_team_id": details.get("away", {}).get("team_id"),
        "home_lineup": details.get("home", {}).get("players", []),
        "away_lineup": details.get("away", {}).get("players", []),
        "match_status": {"pre": "scheduled", "in": "started", "post": "finished"}.get(
            status.get("state"), status.get("state") or ""),
        "live_minute": (comp.get("status") or {}).get("displayClock"),
        "score": {"home": score.get("home", 0), "away": score.get("away", 0)},
    }


def get_lineup(event: dict, kickoff_utc: str | None, fetch=None,
               any_time: bool = False) -> dict | None:
    """Confirmed lineup for an ESPN event.

    The prediction job only asks inside the lineup or live window. The match
    page passes ``any_time=True`` so finished matches show their lineups; a
    confirmed lineup is cached permanently, so that costs one call per match.
    """
    if not any_time and not (lineup_window_is_open(kickoff_utc)
                             or _match_window_is_active(kickoff_utc)):
        return None
    summary = _cached(
        f"espn:summary:{event['slug']}:{event['id']}",
        f"{BASE}/{event['slug']}/summary?event={event['id']}",
        lambda p: 365 * 24 * 3600 if parse_summary(p) else LINEUP_RETRY_TTL,
        fetch)
    return parse_summary(summary) if summary else None


def lineup_cache_age(event: dict) -> float | None:
    from predictions import get_provider_api_cache

    cached = get_provider_api_cache(f"espn:summary:{event['slug']}:{event['id']}")
    return time.time() - cached["fetched_at"] if cached else None
