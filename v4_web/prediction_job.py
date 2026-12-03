"""
prediction_job.py  —  V4.2
===========================
Background prediction logging job.

Called on FastAPI startup and every 30 minutes via asyncio.

What it does each cycle:
  1. Fetch upcoming PL, La Liga, Serie A, Bundesliga, and Ligue 1 fixtures
  2. For each fixture:
       a. If not yet in DB → compute DC prior → log snapshot 1
       b. If snapshot 1 exists but not snapshot 2 → try FotMob lineup
          → if lineup confirmed → compute adjusted odds → log snapshot 2
  3. Fetch recent finished matches → fill in actual results

Runs in the background — never blocks the web server.
Credits used: get_matches_by_date (3) once per day, cached.
              get_match_lineup (1) per new confirmed lineup only.
Serie A history currently records pre-match priors and final results; lineup
adjustments remain disabled until that league's lineup path is verified.
"""

import asyncio
import json
import numpy as np
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

# Lazy imports to avoid circular at module level
def _imports():
    from fpl import get_upcoming_fixtures
    from footballdata import get_live_match_data
    from fotmob import (
        get_fotmob_match_id,
        get_lineup,
        get_lineup_cache_age,
        has_key as fotmob_ok,
    )
    from lineup_adjustment import compute_lineup_adjusted_odds, get_absent_key_players
    from predictions import (init_db, log_pre_lineup, log_post_lineup,
                             log_adjustment_attempt,
                             log_result, get_all_predictions)
    return (get_upcoming_fixtures, get_live_match_data,
            get_fotmob_match_id, get_lineup, fotmob_ok,
            get_lineup_cache_age,
            compute_lineup_adjusted_odds, get_absent_key_players,
            init_db, log_pre_lineup, log_post_lineup,
            log_result, get_all_predictions, log_adjustment_attempt)


def select_lineup_candidates(predictions: list[dict], now_utc: datetime):
    """Fixtures that should be checked for a confirmed lineup right now.

    Only fixtures inside the pregame lineup window qualify (from
    fotmob.LINEUP_LEAD_BEFORE_KICKOFF before kickoff until kickoff). Earlier
    fixtures are not attempted, so they do not flood the attempt log, and
    later ones are no longer pregame. Returns (prediction, YYYYMMDD) pairs,
    where the date is the fixture's own UTC kickoff date.
    """
    from fotmob import _parse_kickoff, lineup_window_is_open

    candidates = []
    for p in predictions:
        if not p.get("pre_logged_at") or p.get("adj_logged_at"):
            continue
        if p.get("actual_result"):
            continue
        if p.get("league", "pl") == "seriea":
            continue
        if not lineup_window_is_open(p.get("kickoff_utc"), now_utc):
            continue
        kickoff = _parse_kickoff(p.get("kickoff_utc"))
        candidates.append((p, kickoff.strftime("%Y%m%d")))
    return candidates


def resolve_lineup(p, fixture_date, espn, fotmob_ok, get_fotmob_match_id,
                   get_fotmob_lineup, get_fotmob_cache_age):
    """(source, provider_match_id, lineup, cache_age_seconds) for one fixture.

    ESPN first; FotMob only when ESPN cannot identify the match. source is
    None when neither provider knows the match.
    """
    kickoff_utc = p.get("kickoff_utc")
    event = espn.find_event(p["home_team"], p["away_team"], p.get("league", "pl"), kickoff_utc)
    if event:
        return (espn.SOURCE, event["id"], espn.get_lineup(event, kickoff_utc),
                espn.lineup_cache_age(event))
    if fotmob_ok():
        fotmob_id = get_fotmob_match_id(p["home_team"], p["away_team"], fixture_date)
        if fotmob_id:
            return ("fotmob", str(fotmob_id), get_fotmob_lineup(fotmob_id, kickoff_utc),
                    get_fotmob_cache_age(fotmob_id))
    return None, None, None, None


DRAW_PROPENSITY_PREGAME = 0.10


def _resolve_dc_inputs(
    home_name: str, away_name: str, priors_db: dict, league_key: str
) -> dict:
    """Resolve the Dixon-Coles inputs used for one fixture.

    Single source for both the prediction and its provenance record, so the
    logged inputs are exactly the ones the model used (plan WS2.3).
    """
    try:
        from v4_backend.feature_builder import TEAM_NAME_ALIASES
    except ModuleNotFoundError:
        # Keep fixture logging testable when this module is imported from v4_web.
        TEAM_NAME_ALIASES = {}
    from routes.match import get_effective_gamma

    league_data = priors_db.get(league_key, {})
    teams       = league_data.get("teams", {})
    meta        = league_data.get("meta", {})

    hk = TEAM_NAME_ALIASES.get(home_name, home_name)
    ak = TEAM_NAME_ALIASES.get(away_name, away_name)
    h  = teams.get(hk, {})
    a  = teams.get(ak, {})

    # Fallback: bottom-quartile estimates for promoted teams
    all_alpha = [v["alpha"] for v in teams.values()]
    all_beta  = [v["beta"]  for v in teams.values()]
    q25a = float(np.percentile(all_alpha, 25))
    q75b = float(np.percentile(all_beta,  75))

    return {
        "home_canonical": hk,
        "away_canonical": ak,
        "home_alpha": float(h.get("alpha", q25a)),
        "home_beta": float(h.get("beta", q75b)),
        "away_alpha": float(a.get("alpha", q25a)),
        "away_beta": float(a.get("beta", q75b)),
        "home_prior_fallback": "alpha" not in h or "beta" not in h,
        "away_prior_fallback": "alpha" not in a or "beta" not in a,
        "gamma": float(get_effective_gamma(meta.get("gamma_home_advantage", 1.25))),
        "rho": float(meta.get("rho_draw_correction", 0.0)),
        "draw_propensity": DRAW_PROPENSITY_PREGAME,
    }


def _priors_sha256(priors_path: Path) -> str | None:
    import hashlib

    if not priors_path.is_file():
        return None
    return hashlib.sha256(priors_path.read_bytes()).hexdigest()


def _dc_probs(home_name: str, away_name: str, priors_db: dict,
              league_key: str) -> tuple | None:
    """
    Compute DC pre-game probabilities for a fixture.
    Returns (home%, draw%, away%, lam, mu) or None if teams not in priors.
    """
    from model_updates import get_football_match_factors
    from scipy.stats import poisson

    inputs = _resolve_dc_inputs(home_name, away_name, priors_db, league_key)
    hk, ak = inputs["home_canonical"], inputs["away_canonical"]
    h_alpha, h_beta = inputs["home_alpha"], inputs["home_beta"]
    a_alpha, a_beta = inputs["away_alpha"], inputs["away_beta"]
    gamma = inputs["gamma"]
    rho   = inputs["rho"]
    dp    = inputs["draw_propensity"]

    from constants import MATCH_LEAGUES
    rating_league = next(
        (cfg["ctx_key"] for cfg in MATCH_LEAGUES.values()
         if cfg["priors"] == league_key),
        league_key,
    )
    rating_lam_factor, rating_mu_factor = get_football_match_factors(
        rating_league, hk, ak
    )
    lam = float(np.clip(
        h_alpha * a_beta * gamma * rating_lam_factor, 1e-5, 15.0
    ))
    mu  = float(np.clip(
        a_alpha * h_beta * rating_mu_factor, 1e-5, 15.0
    ))

    N  = 9
    hp = poisson.pmf(np.arange(N), lam)
    ap = poisson.pmf(np.arange(N), mu)
    j  = np.outer(hp, ap)

    j[0,0] *= max(1.0 - lam * mu * rho, 1e-5)
    j[1,0] *= max(1.0 + mu * rho,       1e-5)
    j[0,1] *= max(1.0 + lam * rho,      1e-5)
    j[1,1] *= max(1.0 - rho,            1e-5)
    j /= j.sum()

    ph  = float(np.tril(j,-1).sum())
    pd_ = float(np.trace(j))
    pa  = float(np.triu(j,+1).sum())

    tr  = dp / 2.0
    ph2 = max(ph - tr, 0.0)
    pa2 = max(pa - tr, 0.0)
    pd2 = pd_ + dp
    tot = ph2 + pd2 + pa2

    return (
        round(ph2/tot*100,1),
        round(pd2/tot*100,1),
        round(pa2/tot*100,1),
        round(lam,3),
        round(mu,3),
        rating_lam_factor,
        rating_mu_factor,
    )


def _dc_input_metadata(
    home_name: str,
    away_name: str,
    priors_db: dict,
    league_key: str,
) -> dict:
    """Describe alias and prior fallback decisions made for a prediction."""
    try:
        from v4_backend.feature_builder import TEAM_NAME_ALIASES
    except ModuleNotFoundError:
        TEAM_NAME_ALIASES = {}

    teams = priors_db.get(league_key, {}).get("teams", {})
    priors_path = Path(__file__).resolve().parents[1] / "v4_backend" / "v4_priors.json"
    priors_captured_at = (
        datetime.fromtimestamp(priors_path.stat().st_mtime, timezone.utc).isoformat()
        if priors_path.is_file()
        else None
    )
    home_canonical = TEAM_NAME_ALIASES.get(home_name, home_name)
    away_canonical = TEAM_NAME_ALIASES.get(away_name, away_name)
    try:
        resolved = _resolve_dc_inputs(home_name, away_name, priors_db, league_key)
        dc_inputs = {
            key: resolved[key]
            for key in (
                "home_alpha", "home_beta", "away_alpha", "away_beta",
                "gamma", "rho", "draw_propensity",
            )
        }
    except Exception:
        dc_inputs = None
    return {
        "source": "v4_priors",
        "league": league_key,
        "priors_sha256": _priors_sha256(priors_path),
        "dc_inputs": dc_inputs,
        "source_timestamps": {
            "priors_artifact": priors_captured_at,
        },
        "home": {
            "original": home_name,
            "canonical": home_canonical,
            "alias_used": home_canonical != home_name,
            "prior_fallback": home_canonical not in teams,
        },
        "away": {
            "original": away_name,
            "canonical": away_canonical,
            "alias_used": away_canonical != away_name,
            "prior_fallback": away_canonical not in teams,
        },
    }


def _log_fd_predictions(
    priors_db: dict,
    season: int,
    get_upcoming_fixtures_fd,
    log_pre_lineup,
) -> None:
    """Log new predictions for football-data.org-backed competitions."""
    from constants import MATCH_LEAGUES

    for league in ("seriea", "bundesliga", "ligue1"):
        league_cfg = MATCH_LEAGUES[league]
        try:
            league_fixtures = get_upcoming_fixtures_fd(
                league_cfg["comp"], max_fixtures=50
            )
        except Exception as e:
            print(
                f"[prediction_job] {league_cfg['name']} fixture fetch error: {e}"
            )
            continue
        league_logged = 0
        for fixture in league_fixtures:
            match_id = str(fixture.get("match_id", ""))
            home = fixture.get("home", "")
            away = fixture.get("away", "")
            kickoff = fixture.get("kickoff_utc", "")
            if not match_id or not home or not away or not kickoff:
                continue
            try:
                result = _dc_probs(home, away, priors_db, league_cfg["priors"])
            except Exception as e:
                print(
                    f"[prediction_job] {league_cfg['name']} DC error "
                    f"{home} v {away}: {e}"
                )
                continue
            if not result:
                continue
            ph, pd, pa, lam, mu, lam_factor, mu_factor = result
            try:
                log_pre_lineup(
                    match_id=match_id, home_team=home, away_team=away,
                    kickoff_utc=str(kickoff), season=season,
                    dc_home=ph, dc_draw=pd, dc_away=pa,
                    dc_lam=lam, dc_mu=mu,
                    league=league,
                    rating_lam_factor=lam_factor,
                    rating_mu_factor=mu_factor,
                    rating_version="dc-rating-v1" if (
                        lam_factor != 1.0 or mu_factor != 1.0
                    ) else "dc-static-v0",
                    input_metadata=_dc_input_metadata(
                        home, away, priors_db, league_cfg["priors"]
                    ),
                )
                league_logged += 1
            except Exception as e:
                print(
                    f"[prediction_job] log_pre {league_cfg['name']} "
                    f"error {match_id}: {e}"
                )
        if league_logged:
            print(
                f"[prediction_job] {league_cfg['name']}: "
                f"{league_logged} fixtures logged"
            )


async def run_prediction_job(priors_db: dict, league_key: str):
    """
    Main job cycle. Safe to call repeatedly — all writes are idempotent.
    Logs predictions for PL (FPL), La Liga (BBS), Serie A, Bundesliga, and
    Ligue 1.
    """
    (get_upcoming_fixtures, get_live_match_data,
     get_fotmob_match_id, get_lineup, fotmob_ok,
     get_lineup_cache_age,
     compute_lineup_adjusted_odds, get_absent_key_players,
     init_db, log_pre_lineup, log_post_lineup,
     log_result, get_all_predictions, log_adjustment_attempt) = _imports()

    init_db()
    now_utc = datetime.now(timezone.utc)
    season  = now_utc.year if now_utc.month >= 8 else now_utc.year - 1

    print(f"[prediction_job] cycle start {now_utc.strftime('%H:%M:%S UTC')}")

    # ── Step 1a: PL upcoming fixtures → snapshot 1 ────────────────────────
    try:
        upcoming = get_upcoming_fixtures(max_fixtures=50)
    except Exception as e:
        print(f"[prediction_job] FPL fetch error: {e}")
        upcoming = []

    for f in upcoming:
        mid     = str(f.get("match_id", ""))
        home    = f.get("home", "")
        away    = f.get("away", "")
        kickoff = f.get("kickoff_utc", f.get("kickoff_eat", ""))
        if not mid or not home or not away:
            continue
        try:
            result = _dc_probs(home, away, priors_db, "ENG-Premier League")
        except Exception as e:
            print(f"[prediction_job] DC error {home} v {away}: {e}")
            continue
        if not result:
            continue
        ph, pd, pa, lam, mu, lam_factor, mu_factor = result
        try:
            log_pre_lineup(
                match_id=mid, home_team=home, away_team=away,
                kickoff_utc=str(kickoff), season=season,
                dc_home=ph, dc_draw=pd, dc_away=pa,
                dc_lam=lam, dc_mu=mu,
                league="pl",
                rating_lam_factor=lam_factor,
                rating_mu_factor=mu_factor,
                rating_version="dc-rating-v1" if (
                    lam_factor != 1.0 or mu_factor != 1.0
                ) else "dc-static-v0",
                input_metadata=_dc_input_metadata(
                    home, away, priors_db, "ENG-Premier League"
                ),
            )
        except Exception as e:
            print(f"[prediction_job] log_pre PL error {mid}: {e}")

    # ── Step 1b: La Liga upcoming fixtures → snapshot 1 via BBS ───────────
    try:
        from bbs import get_upcoming_fixtures as bbs_fixtures, has_key as bbs_ok
        if bbs_ok():
            ll_upcoming = bbs_fixtures("laliga", max_fixtures=50)
            ll_logged = 0
            # BBS labels every match "La Liga" (cup ties included) and has no
            # competition field, so check both clubs against ESPN's current
            # La Liga list. If the list is unavailable, log and record that.
            import espn_lineups
            ll_teams = espn_lineups.league_teams("laliga")
            skipped = []
            for f in ll_upcoming:
                mid     = f"ll_{f.get('bbs_id','')}"
                home    = f.get("home", "")
                away    = f.get("away", "")
                kickoff = f.get("kickoff_utc", "")
                if not mid or not home or not away:
                    continue
                league_check = espn_lineups.is_league_fixture(home, away, "laliga", ll_teams)
                if league_check is False:
                    skipped.append(f"{home} v {away}")
                    continue
                try:
                    result = _dc_probs(home, away, priors_db, "ESP-La Liga")
                except Exception:
                    continue
                if not result:
                    continue
                ph, pd, pa, lam, mu, lam_factor, mu_factor = result
                try:
                    log_pre_lineup(
                        match_id=mid, home_team=home, away_team=away,
                        kickoff_utc=str(kickoff), season=season,
                        dc_home=ph, dc_draw=pd, dc_away=pa,
                        dc_lam=lam, dc_mu=mu,
                        league="laliga",
                        rating_lam_factor=lam_factor,
                        rating_mu_factor=mu_factor,
                        rating_version="dc-rating-v1" if (
                            lam_factor != 1.0 or mu_factor != 1.0
                        ) else "dc-static-v0",
                        input_metadata={
                            **_dc_input_metadata(home, away, priors_db, "ESP-La Liga"),
                            "competition_check": (
                                "espn_league_teams" if league_check else "unavailable"),
                        },
                    )
                    ll_logged += 1
                except Exception as e:
                    print(f"[prediction_job] log_pre LL error {mid}: {e}")
            if ll_logged:
                print(f"[prediction_job] La Liga: {ll_logged} fixtures logged")
            if skipped:
                print(f"[prediction_job] La Liga: skipped {len(skipped)} non-league "
                      f"fixtures (not both clubs in La Liga): {', '.join(skipped[:5])}")
    except Exception as e:
        print(f"[prediction_job] BBS fixtures error: {e}")

    # ── Step 1c: football-data.org fixtures → snapshot 1 ───────────────────
    try:
        from footballdata import get_upcoming_fixtures_fd
        _log_fd_predictions(
            priors_db, season, get_upcoming_fixtures_fd, log_pre_lineup
        )
    except Exception as e:
        print(f"[prediction_job] football-data.org fixtures error: {e}")

    # ── Step 1z: Correct logged kickoffs from ESPN's schedule ──────────────
    # Placeholder (midnight) and rescheduled kickoffs would put the lineup
    # window in the wrong place; fix them before Step 2 reads them.
    try:
        from fixture_times import reconcile_kickoffs
        from predictions import update_kickoff
        counts = reconcile_kickoffs(get_all_predictions(season), update_kickoff, now_utc)
        if counts.get("updated"):
            print(f"[prediction_job] kickoff check: {counts}")
    except Exception as e:
        print(f"[prediction_job] kickoff check error: {e}")

    # ── Step 2: Check for confirmed lineups → snapshot 2 ───────────────────
    # ESPN is the primary lineup source (no key; plan P6.4 step 3). FotMob via
    # parse.bot is tried only when ESPN cannot identify the match, so a dead
    # parse.bot feed does not spend credits on every cycle.
    import espn_lineups

    existing = get_all_predictions(season)
    for p, fixture_date in select_lineup_candidates(existing, now_utc):
        mid   = p["match_id"]
        home  = p["home_team"]
        away  = p["away_team"]
        source, provider_id = None, None
        attempt_started = time.perf_counter()

        try:
            source, provider_id, lineup, cache_age_seconds = resolve_lineup(
                p, fixture_date, espn_lineups,
                fotmob_ok, get_fotmob_match_id, get_lineup, get_lineup_cache_age)
            latency_ms = (time.perf_counter() - attempt_started) * 1000

            if source is None:
                log_adjustment_attempt(mid, "unavailable", "match_id_not_found",
                                       source="espn", latency_ms=latency_ms)
                continue
            if not lineup or not lineup.get("home_players"):
                log_adjustment_attempt(
                    mid, "unavailable", "lineup_not_confirmed", source=source,
                    provider_match_id=provider_id, latency_ms=latency_ms,
                    cache_age_seconds=cache_age_seconds,
                )
                continue

            # Has a confirmed lineup — compute adjusted odds. Key-player plan
            # K3 (approved 2026-12-03): lineup-adjusted-v2, absences of each
            # club's regular starters with coefficients fitted in the K2
            # backtest. Rollback: revert the switch commit (K1 and v1 stay in
            # lineup_adjustment.py).
            from lineup_v2 import MODEL_VERSION as V2_MODEL_VERSION, compute_lineup_adjusted_odds_v2

            def _starter_ids(side):
                return [x["id"] for x in lineup.get(f"{side}_lineup") or [] if x.get("starter") and x.get("id")]

            adj, adj_lam, adj_mu, v2 = compute_lineup_adjusted_odds_v2(
                home, away, lineup["home_players"], lineup["away_players"],
                p["pre_dc_lam"], p["pre_dc_mu"], league=p.get("league", "pl"),
                home_ids=_starter_ids("home"), away_ids=_starter_ids("away"),
                home_team_id=lineup.get("home_team_id"), away_team_id=lineup.get("away_team_id"),
                kickoff_utc=p.get("kickoff_utc"),
            )
            absent_h = v2["home"]["missing"]
            absent_a = v2["away"]["missing"]
            k1_snapshot = {
                "adj_home": adj[0], "adj_draw": adj[1], "adj_away": adj[2],
                "adj_lam": adj_lam, "adj_mu": adj_mu,
                "absent_home": absent_h, "absent_away": absent_a,
                "coef": v2["coef"],
                **{f"{key}_{side}": v2[side].get(key) for side in ("home", "away")
                   for key in ("status", "history_matches", "regulars", "attack", "keeper", "defence",
                               "team_id")},
            }

            written = log_post_lineup(
                match_id=mid,
                adj_home=adj[0], adj_draw=adj[1], adj_away=adj[2],
                adj_lam=adj_lam, adj_mu=adj_mu,
                absent_home=absent_h, absent_away=absent_a,
                source=source,
                provider_match_id=provider_id,
                latency_ms=latency_ms,
                cache_age_seconds=cache_age_seconds,
                feature_snapshot=k1_snapshot,
                model_version=V2_MODEL_VERSION,
            )
            if written:
                print(f"[prediction_job] lineup logged ({source}): {home} v {away}")

        except Exception as e:
            log_adjustment_attempt(
                mid,
                "error",
                type(e).__name__,
                source=source or "espn",
                provider_match_id=provider_id,
                latency_ms=(time.perf_counter() - attempt_started) * 1000,
            )
            print(f"[prediction_job] lineup error {mid}: {e}")

    # ── Step 3: Log results for finished matches ───────────────────────────
    from footballdata import find_finished_match_by_teams

    existing   = get_all_predictions(season)
    # Only check matches that kicked off at least 2 hours ago
    # (90 min game + ~30 min for fd.org to update scores on free tier)
    cutoff_utc = now_utc - timedelta(hours=2)

    def kicked_off_before_cutoff(kickoff_utc: str) -> bool:
        try:
            kickoff = datetime.fromisoformat(
                kickoff_utc.replace("Z", "+00:00")
            )
            if kickoff.tzinfo is None:
                kickoff = kickoff.replace(tzinfo=timezone.utc)
            return kickoff < cutoff_utc
        except (AttributeError, TypeError, ValueError):
            return False

    unresolved = sorted(
        [
            p for p in existing
            if p["pre_logged_at"] and not p["actual_result"]
            and p["kickoff_utc"]
            and kicked_off_before_cutoff(p["kickoff_utc"])
        ],
        key=lambda x: x["kickoff_utc"]   # oldest first so backlog clears in order
    )

    checked = 0
    MAX_RESULTS_PER_CYCLE = 11  # enough to clear a full GW in one pass
    for p in unresolved[:MAX_RESULTS_PER_CYCLE]:
        mid    = p["match_id"]
        home   = p["home_team"]
        away   = p["away_team"]
        league = p.get("league", "pl")
        try:
            if checked > 0:
                await asyncio.sleep(3)

            # La Liga: use BBS match detail
            if league == "laliga" and mid.startswith("ll_"):
                try:
                    from bbs import get_match_detail, has_key as bbs_ok
                    if not bbs_ok():
                        continue
                    bbs_uuid = mid[3:]  # strip "ll_" prefix
                    detail   = get_match_detail(bbs_uuid)
                    if not detail or not detail.get("is_finished"):
                        continue
                    hg = detail.get("h_score")
                    ag = detail.get("a_score")
                    if hg is None or ag is None:
                        continue
                    result = "H" if hg > ag else ("D" if hg == ag else "A")
                    log_result(mid, result, int(hg), int(ag))
                    try:
                        from predictions import save_match_snapshot
                        from utils import get_theme_for_team
                        save_match_snapshot(
                            match_id=mid,
                            home_team=home, away_team=away,
                            kickoff_utc=p["kickoff_utc"],
                            h_score=int(hg), a_score=int(ag),
                            status="Finished", minute=90,
                            home_colour=get_theme_for_team(home).get(
                                "primary", "#14b8a6"
                            ),
                            away_colour=get_theme_for_team(away).get(
                                "primary", "#f43f5e"
                            ),
                        )
                    except Exception as snap_e:
                        print(f"[prediction_job] snapshot error: {snap_e}")
                    print(f"[prediction_job] LL result: {home} {hg}-{ag} {away} → {result}")
                    checked += 1
                    continue
                except Exception as e:
                    print(f"[prediction_job] BBS result error {mid}: {e}")
                    continue

            # football-data.org finished cache, scoped to the prediction's league.
            from constants import MATCH_LEAGUES
            comp_code = MATCH_LEAGUES.get(league, MATCH_LEAGUES["pl"])["comp"]
            match_data = find_finished_match_by_teams(
                home, away, comp_code=comp_code
            )
            if not match_data or match_data.get("status") != "Finished":
                continue

            hg = match_data.get("h_score")
            ag = match_data.get("a_score")
            if hg is None or ag is None:
                continue

            result = "H" if hg > ag else ("D" if hg == ag else "A")
            log_result(mid, result, int(hg), int(ag))
            print(
                f"[prediction_job] {league} result: "
                f"{home} {hg}-{ag} {away} -> {result}"
            )

            try:
                from predictions import save_match_snapshot
                from utils import get_theme_for_team
                home_colour = get_theme_for_team(home).get("primary", "#14b8a6")
                away_colour = get_theme_for_team(away).get("primary", "#f43f5e")
                save_match_snapshot(
                    match_id=mid,
                    home_team=home, away_team=away,
                    kickoff_utc=p["kickoff_utc"],
                    h_score=int(hg), a_score=int(ag),
                    status="Finished", minute=90,
                    home_colour=home_colour,
                    away_colour=away_colour,
                )
                print(f"[prediction_job] snapshot saved: {home} vs {away}")
            except Exception as snap_e:
                print(f"[prediction_job] snapshot error: {snap_e}")

            checked += 1

        except Exception as e:
            print(f"[prediction_job] result error {mid}: {e}")

    try:
        from model_updates import refresh_football_ratings
        from predictions import DB_PATH
        update = refresh_football_ratings(DB_PATH, priors_db)
        accepted = [
            item["league"] for item in update.get("evaluations", [])
            if item["accepted"]
        ]
        if accepted:
            print(
                "[prediction_job] validated football rating updates: "
                + ", ".join(accepted)
            )
    except Exception as e:
        print(f"[prediction_job] football rating update failed: {e}")

    print(f"[prediction_job] cycle done — "
          f"{len(upcoming)} upcoming, "
          f"{len(unresolved)} awaiting results, "
          f"{checked} results logged this cycle")


def run_prediction_job_sync(priors_db: dict, league_key: str) -> None:
    """Run one async prediction cycle in a worker thread with its own loop."""
    asyncio.run(run_prediction_job(priors_db, league_key))


async def schedule_prediction_job(priors_db: dict, league_key: str,
                                   interval_minutes: int = 30):
    """
    Runs prediction job on startup then every interval_minutes.
    Call once from FastAPI lifespan or startup event.
    """
    while True:
        started = time.perf_counter()
        try:
            await asyncio.to_thread(
                run_prediction_job_sync, priors_db, league_key
            )
        except Exception as e:
            print(f"[prediction_job] unhandled error: {e}")
        print(
            "[prediction_job] background cycle finished in "
            f"{time.perf_counter() - started:.2f}s"
        )
        await asyncio.sleep(interval_minutes * 60)
