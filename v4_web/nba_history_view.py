"""NBA prediction history page (NBA history plan H1, 2026-12-05).

Pure functions over the prediction log. Every game is shown the way it was
really played: rows saved before 2026-12-03 have home and away swapped (the
corrected replay table lists them), so those rows are turned round here,
probability and score with them. Our pick is the same team either way.

Only picks saved before tip-off ("verified") count towards any number.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from constants import NBA_TEAMS, nba_primary_colour, nba_tricode

EAT = timezone(timedelta(hours=3))
BANDS = ((0.5, 0.6, "50–60%"), (0.6, 0.7, "60–70%"), (0.7, 0.8, "70–80%"), (0.8, 1.01, "80% +"))
COIN_FLIP_BRIER = 0.25
MIN_TEAM_GAMES = 5
MIN_WEEK_GAMES = 5


def _when(value) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _us_day(when: datetime) -> datetime:
    """The US calendar date an NBA game is played on (midnight, naive)."""
    d = (when.astimezone(timezone.utc) - timedelta(hours=5)).date()
    return datetime(d.year, d.month, d.day)


def games(rows: list[dict], replay: dict[str, dict], verified, now: datetime) -> list[dict]:
    """One dict per logged game, in real home/away orientation, newest first.

    rows: prediction rows (dicts). replay: {game_id: corrected replay row}.
    verified: function(row) -> bool (picks saved before tip-off).
    state: upcoming, pending (played, no result yet), right, wrong,
    unverified (older picks with no proof of when they were saved)."""
    out = []
    for r in rows:
        gid = str(r.get("game_id") or "")
        when = _when(r.get("game_time_utc")) or _when(r.get("created_at"))
        if not gid or when is None or not r.get("home_team_id") or not r.get("away_team_id"):
            continue
        try:
            p = float(r.get("home_win_prob"))
        except (TypeError, ValueError):
            continue
        rep = replay.get(gid)
        swapped = rep is not None
        home_id, away_id = (r["away_team_id"], r["home_team_id"]) if swapped else (r["home_team_id"], r["away_team_id"])
        p_home = round(1 - p, 4) if swapped else p
        hs, as_ = r.get("home_score"), r.get("away_score")
        if swapped:
            hs, as_ = as_, hs
        settled = hs is not None and as_ is not None
        pick_home = p_home >= 0.5
        ok = verified(r)
        if not ok:
            state = "unverified"
        elif not settled:
            state = "upcoming" if when > now else "pending"
        else:
            state = "right" if pick_home == (hs > as_) else "wrong"
        corrected = float(rep["corrected_home_prob"]) if swapped and rep.get("corrected_home_prob") is not None else p_home
        pick_p = p_home if pick_home else 1 - p_home
        out.append({
            "game_id": gid, "when": when, "day": _us_day(when),
            "eat": when.astimezone(EAT).strftime("%a %d %b · %H:%M"),
            "home": nba_tricode(home_id), "away": nba_tricode(away_id), "home_id": home_id, "away_id": away_id,
            "home_colour": nba_primary_colour(home_id), "away_colour": nba_primary_colour(away_id),
            "p_home": round(p_home, 4), "corrected_home": round(corrected, 4), "replayed": swapped,
            "pick": nba_tricode(home_id if pick_home else away_id), "pick_side": "home" if pick_home else "away",
            "pick_p": round(pick_p, 4), "home_score": hs, "away_score": as_,
            "home_won": (hs > as_) if settled else None, "state": state, "verified": ok,
            "confs": " ".join(sorted({(NBA_TEAMS.get(int(t)) or {}).get("conference", "") for t in (home_id, away_id)})),
            "brier": round((p_home - (1 if hs > as_ else 0)) ** 2, 4) if settled else None,
        })
    out.sort(key=lambda g: g["when"], reverse=True)
    return out


def scored(all_games: list[dict]) -> list[dict]:
    """Verified, settled games, oldest first."""
    return sorted((g for g in all_games if g["state"] in ("right", "wrong")), key=lambda g: g["when"])


def _brier(pairs) -> float | None:
    pairs = list(pairs)
    return round(sum((p - y) ** 2 for p, y in pairs) / len(pairs), 4) if pairs else None


def tiles(all_games: list[dict]) -> dict:
    """The four headline tiles: record, corrected model, form, Brier."""
    done = scored(all_games)
    n = len(done)
    if not n:
        return {"played": 0}
    right = sum(g["state"] == "right" for g in done)
    home_wins = sum(bool(g["home_won"]) for g in done)
    corr_right = sum((g["corrected_home"] >= 0.5) == g["home_won"] for g in done)
    brier = _brier((g["p_home"], int(g["home_won"])) for g in done)
    corr_brier = _brier((g["corrected_home"], int(g["home_won"])) for g in done)

    # Current run of right or wrong calls, newest backwards.
    run_state, run = done[-1]["state"], 0
    for g in reversed(done):
        if g["state"] != run_state:
            break
        run += 1
    # Weeks (Monday start, US dates) with enough games to judge.
    weeks = defaultdict(list)
    for g in done:
        weeks[g["day"] - timedelta(days=g["day"].weekday())].append(g["state"] == "right")
    every = [{"label": f"{w.day} {w.strftime('%b')}", "right": sum(v), "n": len(v), "pct": round(100 * sum(v) / len(v))}
             for w, v in sorted(weeks.items())]
    judged = [{"start": w, "label": f"week of {w.day} {w.strftime('%b')}", "right": sum(v), "n": len(v),
               "pct": round(100 * sum(v) / len(v))} for w, v in sorted(weeks.items()) if len(v) >= MIN_WEEK_GAMES]
    best = max(judged, key=lambda w: (w["pct"], w["n"])) if judged else None
    worst = min(judged, key=lambda w: (w["pct"], -w["n"])) if judged else None
    last10 = [g["state"] == "right" for g in done[-10:]]
    return {
        "played": n, "right": right, "wrong": n - right, "pct": round(100 * right / n, 1),
        "baseline": round(100 * home_wins / n, 1), "edge": round(100 * (right - home_wins) / n, 1),
        "corrected_right": corr_right, "corrected_pct": round(100 * corr_right / n, 1),
        "corrected_edge": round(100 * (corr_right - right) / n, 1),
        "replayed": sum(g["replayed"] for g in done),
        "run": run, "run_state": run_state, "last10": last10,
        "best_week": best, "worst_week": worst, "weeks": every,
        "brier": brier, "corrected_brier": corr_brier, "coin_flip": COIN_FLIP_BRIER,
        "brier_vs_coin": "better" if brier < COIN_FLIP_BRIER else "worse",
    }


def calibration(all_games: list[dict]) -> list[dict]:
    """Picks grouped by how sure we were: what we said against what happened."""
    out = []
    for lo, hi, label in BANDS:
        band = [g for g in scored(all_games) if lo <= g["pick_p"] < hi]
        if not band:
            out.append({"label": label, "n": 0, "said": None, "won": None, "gap": None})
            continue
        said = 100 * sum(g["pick_p"] for g in band) / len(band)
        won = 100 * sum(g["state"] == "right" for g in band) / len(band)
        out.append({"label": label, "n": len(band), "said": round(said), "won": round(won), "gap": round(won - said)})
    return out


def season_line(all_games: list[dict]) -> list[dict]:
    """Cumulative accuracy after each game day, live picks and the corrected
    replay on the same games."""
    by_day = defaultdict(list)
    for g in scored(all_games):
        by_day[g["day"]].append(g)
    out, n, right, corr = [], 0, 0, 0
    for day in sorted(by_day):
        for g in by_day[day]:
            n += 1
            right += g["state"] == "right"
            corr += (g["corrected_home"] >= 0.5) == g["home_won"]
        out.append({"day": day.strftime("%d %b"), "n": n, "pct": round(100 * right / n, 1),
                    "corrected": round(100 * corr / n, 1)})
    return out


def teams(all_games: list[dict]) -> dict:
    """How often our picks were right in games involving each team."""
    tally = defaultdict(lambda: [0, 0])
    for g in scored(all_games):
        for tid in (g["home_id"], g["away_id"]):
            tally[tid][1] += 1
            tally[tid][0] += g["state"] == "right"
    rows = [{"id": tid, "code": nba_tricode(tid), "colour": nba_primary_colour(tid), "right": r, "n": n,
             "pct": round(100 * r / n)} for tid, (r, n) in tally.items()]
    rows.sort(key=lambda t: (-t["pct"], -t["n"], t["code"]))
    judged = [t for t in rows if t["n"] >= MIN_TEAM_GAMES]
    return {"all": rows, "best": judged[:3], "worst": sorted(judged, key=lambda t: (t["pct"], -t["n"]))[:3]}


def best_and_worst(all_games: list[dict], k: int = 4) -> dict:
    """Most confident right calls and most confident misses (the upsets)."""
    done = scored(all_games)
    rank = lambda g: (-g["pick_p"], -g["when"].timestamp())  # noqa: E731
    return {"best": sorted((g for g in done if g["state"] == "right"), key=rank)[:k],
            "worst": sorted((g for g in done if g["state"] == "wrong"), key=rank)[:k]}


def days(all_games: list[dict]) -> list[dict]:
    """Played games (right, wrong or still pending) grouped by game day,
    newest day first, each with that day's record."""
    by_day = defaultdict(list)
    for g in all_games:
        if g["state"] in ("right", "wrong", "pending"):
            by_day[g["day"]].append(g)
    out = []
    for day in sorted(by_day, reverse=True):
        gs = sorted(by_day[day], key=lambda g: g["when"])
        right = sum(g["state"] == "right" for g in gs)
        settled = sum(g["state"] in ("right", "wrong") for g in gs)
        out.append({"label": f"{day.strftime('%A')} {day.day} {day.strftime('%B')}", "key": day.strftime("%Y%m%d"),
                    "games": gs, "right": right, "settled": settled})
    return out


def upcoming(all_games: list[dict]) -> list[dict]:
    return sorted((g for g in all_games if g["state"] == "upcoming"), key=lambda g: g["when"])


def unverified(all_games: list[dict]) -> list[dict]:
    return [g for g in all_games if g["state"] == "unverified"]


def build(rows: list[dict], replay: dict[str, dict], verified, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    gs = games(rows, replay, verified, now)
    return {"tiles": tiles(gs), "calibration": calibration(gs), "season_line": season_line(gs),
            "teams": teams(gs), "highlights": best_and_worst(gs), "days": days(gs),
            "upcoming": upcoming(gs), "unverified": unverified(gs),
            "team_codes": sorted({c for g in gs if g["state"] != "unverified" for c in (g["home"], g["away"])})}
