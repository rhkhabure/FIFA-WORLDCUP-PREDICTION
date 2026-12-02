"""Keep logged kickoff times correct using ESPN's schedule.

Fixtures are logged once (log_pre_lineup never overwrites), so a kickoff is
frozen at whatever the feed said first. Two problems follow:

  * providers publish "time to be confirmed" fixtures at midnight (BBS for La
    Liga, football-data.org for the Bundesliga), and the real time never
    replaces the placeholder;
  * rescheduled fixtures keep their old kickoff (six Premier League games
    moved from 7 to 8 November 2026 and kept 7 November 15:00).

The lineup window and the "logged before kickoff" checks both use the logged
kickoff, so a wrong one breaks the lineup adjustment. Each job cycle this
module looks up unsettled fixtures in the next LOOKAHEAD on ESPN (by teams,
within SEARCH_DAYS of the logged date) and corrects the kickoff when ESPN has
a confirmed time (``timeValid``) that differs. predictions.update_kickoff
refuses changes to started or settled matches and never moves a kickoff before
an already logged snapshot.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import espn_lineups

LOOKAHEAD = timedelta(days=10)
LOOKBACK = timedelta(days=1)        # catches today's midnight placeholders
SEARCH_DAYS = 3
SOURCE = "espn"
SKIP_STATUSES = {"STATUS_POSTPONED", "STATUS_CANCELED", "STATUS_SUSPENDED", "STATUS_ABANDONED"}


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def board_events(board: dict) -> list[dict]:
    """Flatten an ESPN scoreboard into {id, when, home, away, time_valid, status}."""
    out = []
    for ev in board.get("events", []) if board else []:
        comp = (ev.get("competitions") or [{}])[0]
        teams = {t.get("homeAway"): t.get("team", {}).get("displayName", "")
                 for t in comp.get("competitors", [])}
        out.append({"id": str(ev.get("id")), "when": _parse(ev.get("date")),
                    "home": teams.get("home", ""), "away": teams.get("away", ""),
                    "time_valid": comp.get("timeValid", True) is not False,
                    "status": ((ev.get("status") or {}).get("type") or {}).get("name", "")})
    return out


def find_kickoff(prediction: dict, events: list[dict]) -> dict | None:
    """The ESPN event for a logged fixture, matched on both teams within
    SEARCH_DAYS of the logged kickoff; nearest in time wins."""
    logged = _parse(prediction.get("kickoff_utc"))
    if logged is None:
        return None
    best, best_key = None, None
    for ev in events:
        if ev["when"] is None or abs(ev["when"] - logged) > timedelta(days=SEARCH_DAYS):
            continue
        score = min(espn_lineups.team_score(prediction["home_team"], ev["home"]),
                    espn_lineups.team_score(prediction["away_team"], ev["away"]))
        if score < espn_lineups.MIN_NAME_SCORE:
            continue
        key = (abs(ev["when"] - logged), -score)
        if best_key is None or key < best_key:
            best, best_key = ev, key
    return best


def due_for_check(predictions: list[dict], now: datetime) -> list[dict]:
    out = []
    for p in predictions:
        kickoff = _parse(p.get("kickoff_utc"))
        if p.get("actual_result") or kickoff is None:
            continue
        if now - LOOKBACK <= kickoff <= now + LOOKAHEAD and espn_lineups.ESPN_SLUGS.get(p.get("league") or "pl"):
            out.append(p)
    return out


def _default_board(slug: str, date: str) -> dict:
    return espn_lineups._cached(f"espn:scoreboard:{slug}:{date}",
                                f"{espn_lineups.BASE}/{slug}/scoreboard?dates={date}",
                                lambda _p: espn_lineups.DATE_TTL) or {}


def reconcile_kickoffs(predictions: list[dict], update, now: datetime | None = None,
                       board=_default_board) -> dict:
    """Correct logged kickoffs from ESPN. ``update(match_id, kickoff, source)``
    is predictions.update_kickoff. Returns counts per outcome."""
    now = now or datetime.now(timezone.utc)
    due = due_for_check(predictions, now)
    events: dict[str, list[dict]] = {}
    for p in due:
        slug = espn_lineups.ESPN_SLUGS[p.get("league") or "pl"]
        logged = _parse(p["kickoff_utc"])
        for offset in range(-SEARCH_DAYS, SEARCH_DAYS + 1):
            date = (logged + timedelta(days=offset)).strftime("%Y%m%d")
            key = f"{slug}:{date}"
            if key not in events:
                try:
                    events[key] = board_events(board(slug, date))
                except Exception as exc:
                    print(f"[fixture_times] scoreboard {key} failed: {exc}")
                    events[key] = []
    counts: dict[str, int] = {"checked": len(due)}
    for p in due:
        slug = espn_lineups.ESPN_SLUGS[p.get("league") or "pl"]
        pool = [ev for key, evs in events.items() if key.startswith(slug + ":") for ev in evs]
        ev = find_kickoff(p, pool)
        if ev is None:
            outcome = "not_found"
        elif ev["status"] in SKIP_STATUSES:
            outcome = "postponed_or_cancelled"
        elif not ev["time_valid"]:
            outcome = "time_not_confirmed"
        else:
            outcome = update(p["match_id"], ev["when"].strftime("%Y-%m-%dT%H:%M:%SZ"), SOURCE)
            if outcome == "updated":
                print(f"[fixture_times] kickoff {p['home_team']} v {p['away_team']}: "
                      f"{p['kickoff_utc']} -> {ev['when']:%Y-%m-%d %H:%M} UTC")
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts
