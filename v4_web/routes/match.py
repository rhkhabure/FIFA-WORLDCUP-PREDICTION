"""
routes/match.py  —  V4.2
=========================
Match route, live poll, and simulation API endpoints.
Extracted from main.py for maintainability.

Globals are accessed via module-level refs set by setup() during lifespan startup.
Helper functions (dc_pregame, nn_live) use these refs directly since they
don't receive a Request object.

Routes registered in main.py via:
    from routes.match import router as match_router, setup as match_setup
    app.include_router(match_router)
    match_setup(priors_db, nn_model, nn_scaler, nn_T, dc_lookup,
                templates, TEAM_NAME_ALIASES, LEAGUE_KEY, LEAGUE_CONTEXTS)
"""

# ── Standard library ──────────────────────────────────────────────────────────
import json
import logging
import threading
import time
from datetime import datetime, timezone, timedelta
from collections import defaultdict

# ── Third-party ───────────────────────────────────────────────────────────────
import numpy as np
from fastapi import APIRouter
from starlette.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.requests import Request
from scipy.stats import poisson
from config import get_env

# ── Local modules ─────────────────────────────────────────────────────────────
from bbs import (
    get_match_detail as bbs_get_match_detail,
    get_today_matches as bbs_get_today_matches,
    get_upcoming_fixtures as bbs_get_upcoming_fixtures,
    has_key as bbs_ok,
)
from constants import EAT, DRAW_PROPENSITY, LEAGUE_FILTERS, MATCH_LEAGUES
from footballdata import (
    get_live_match_data,
    get_finished_match,
    find_finished_match_by_teams,
    get_upcoming_fixtures_fd,
    get_fixtures_by_date_fd,
    get_competition_standings_fd,
    _populate_finished_cache,
    PL_CODE,
)
from fotmob import (
    get_lineup,
    get_live_xg,
    get_fotmob_match_id,
    get_match_details,
    get_match_status_from_date_cache,
    has_key as fotmob_available,
    _lineup_cache,
    _refresh_date_cache_if_stale,
)
from fpl import get_upcoming_fixtures, get_team_map
from lineup_adjustment import compute_lineup_adjusted_odds, get_absent_key_players
from predictions import (
    _conn,
    get_all_predictions,
    get_match_snapshot,
    save_match_snapshot,
)
from feature_provenance import note_capture_failure, record_feature_provenance
from model_contract import (FOOTBALL_FEATURE_COLS, FOOTBALL_LIVE_MODEL_VERSION,
                            football_runtime_vector)
from scoreline_matrix import build_scoreline_svg
from simulate import simulate_cl_tournament, simulate_pl_season
from timeline import build_match_timeline_svg
from utils import (
    generate_pitch_svg_horizontal,
    get_crest_proxy_url,
    get_theme_for_team,
    get_formation_for_team,
    _KITS_PUBLIC,
    _CREST_IDS,
)
from v4_backend.feature_builder import TEAM_NAME_ALIASES as _TEAM_NAME_ALIASES_DEFAULT

# ── Router ────────────────────────────────────────────────────────────────────
router = APIRouter()

# ── Module-level refs (set by setup() during lifespan) ───────────────────────
# These allow dc_pregame/nn_live to work without a Request object
priors_db        = {}
nn_model         = None
nn_scaler        = None
nn_T             = 1.0
dc_lookup        = None
templates        = None
TEAM_NAME_ALIASES= {}
LEAGUE_KEY       = "ENG-Premier League"
LEAGUE_CONTEXTS  = {}
log = logging.getLogger(__name__)


def setup(p_db, model, scaler, t, lookup, tmpl, aliases, lkey, lctx):
    """Called from main.py lifespan after all globals are initialised."""
    global priors_db, nn_model, nn_scaler, nn_T, dc_lookup
    global templates, TEAM_NAME_ALIASES, LEAGUE_KEY, LEAGUE_CONTEXTS
    priors_db        = p_db
    nn_model         = model
    nn_scaler        = scaler
    nn_T             = t
    dc_lookup        = lookup
    templates        = tmpl
    TEAM_NAME_ALIASES= aliases
    LEAGUE_KEY       = lkey
    LEAGUE_CONTEXTS  = lctx


def league_ctx(league_key: str = "pl") -> dict:
    """Returns template context dict for the given league."""
    return LEAGUE_CONTEXTS.get(league_key, LEAGUE_CONTEXTS.get("pl", {}))


def _find_open_vote_match_id(
    predictions: list[dict],
    match_id: str,
    league: str,
    home_team: str,
    away_team: str,
    now: datetime,
) -> str | None:
    """Find the stored prediction backing an upcoming fixture shown by a provider."""
    requested_id = str(match_id)
    id_aliases = {requested_id}
    if league == "laliga":
        if requested_id.startswith("bbs_"):
            id_aliases.add(f"ll_{requested_id[4:]}")
        elif requested_id.startswith("ll_"):
            id_aliases.add(f"bbs_{requested_id[3:]}")

    def team_key(name: str) -> str:
        return TEAM_NAME_ALIASES.get(name, name).casefold()

    expected_teams = (team_key(home_team), team_key(away_team))
    for prediction in predictions:
        if (
            prediction.get("league", "pl") != league
            or prediction.get("actual_result")
        ):
            continue
        id_matches = str(prediction.get("match_id", "")) in id_aliases
        teams_match = (
            team_key(str(prediction.get("home_team", ""))),
            team_key(str(prediction.get("away_team", ""))),
        ) == expected_teams
        if not id_matches and not teams_match:
            continue
        try:
            kickoff = datetime.fromisoformat(
                str(prediction.get("kickoff_utc", "")).replace("Z", "+00:00")
            )
            if kickoff.tzinfo is None or kickoff <= now:
                continue
        except (TypeError, ValueError):
            continue
        return str(prediction["match_id"])
    return None


def get_effective_gamma(gamma_calibrated: float, season_start_month: int = 8,
                        season_start_day: int = 21) -> float:
    """
    Decay home advantage with a 60% floor at season start, fully restored by GW6.

    Empirically validated on 2025/26 PL GW1-GW4 (30 games):
      - 60% floor: preserves GW1 home predictions (80% acc, unchanged from flat)
      - Moderate decay: correctly flips borderline GW2 predictions (+1 correct)
      - Full restore by GW6: mid-season predictions fully trust calibrated priors
      - Net result: +1 correct pick overall, log-loss improves at GW4

    Formula: gamma_eff = 1.0 + (gamma_cal - 1.0) * decay
    decay = 0.60 + 0.40 * min(gw / 6, 1.0)
    GW1: decay=0.67 → gamma≈1.157  (67% of full advantage)
    GW3: decay=0.80 → gamma≈1.189
    GW6: decay=1.00 → gamma=calibrated
    """
    now = datetime.now(timezone.utc)

    year = now.year if now.month >= season_start_month else now.year - 1
    season_start = datetime(year, season_start_month, season_start_day,
                            tzinfo=timezone.utc)

    days_elapsed = max(0, (now - season_start).days)
    gw_approx    = max(1, days_elapsed // 7 + 1)

    FLOOR   = 0.60
    GW_FULL = 6
    decay   = FLOOR + (1.0 - FLOOR) * min(gw_approx / GW_FULL, 1.0)

    return round(1.0 + (gamma_calibrated - 1.0) * decay, 4)


def dc_pregame(home_team: str, away_team: str, league: str) -> list | None:
    """
    Dixon-Coles bivariate Poisson with draw_propensity correction.
    Returns [p_home%, p_draw%, p_away%] rounded to 1 dp, or None.
    Uses bottom-quartile fallback for teams not in priors (promoted clubs etc.)
    Home advantage decays toward 1.0 at season start, recovering over 10 GWs.
    """
    if not priors_db:
        return None
    league_data = priors_db.get(league)
    if not league_data:
        return None
    teams  = league_data["teams"]
    meta   = league_data["meta"]

    home_key = TEAM_NAME_ALIASES.get(home_team, home_team)
    away_key = TEAM_NAME_ALIASES.get(away_team, away_team)

    all_alpha = [v["alpha"] for v in teams.values()]
    all_beta  = [v["beta"]  for v in teams.values()]
    q25_alpha = float(np.percentile(all_alpha, 25))
    q75_beta  = float(np.percentile(all_beta,  75))

    h = teams.get(home_key, {"alpha": q25_alpha, "beta": q75_beta})
    a = teams.get(away_key, {"alpha": q25_alpha, "beta": q75_beta})

    gamma_cal = meta.get("gamma_home_advantage", 1.25)
    gamma     = get_effective_gamma(gamma_cal)   # decayed for early season
    rho       = meta.get("rho_draw_correction",  0.0)

    from model_updates import get_football_match_factors
    rating_league = next(
        (cfg["ctx_key"] for cfg in MATCH_LEAGUES.values()
         if cfg["priors"] == league),
        "pl",
    )
    rating_lam_factor, rating_mu_factor = get_football_match_factors(
        rating_league, home_key, away_key
    )
    lam   = np.clip(
        h["alpha"] * a["beta"] * gamma * rating_lam_factor, 1e-5, 15.0
    )
    mu    = np.clip(
        a["alpha"] * h["beta"] * rating_mu_factor, 1e-5, 15.0
    )
    hp    = poisson.pmf(np.arange(9), lam)
    ap    = poisson.pmf(np.arange(9), mu)
    joint = np.outer(hp, ap)
    joint[0,0] *= max(1.0 - lam*mu*rho, 1e-5)
    joint[1,0] *= max(1.0 + mu*rho,     1e-5)
    joint[0,1] *= max(1.0 + lam*rho,    1e-5)
    joint[1,1] *= max(1.0 - rho,        1e-5)
    joint /= joint.sum()
    ph  = float(np.tril(joint,-1).sum())
    pd_ = float(np.trace(joint))
    pa  = float(np.triu(joint,+1).sum())
    tr  = DRAW_PROPENSITY / 2.0
    ph2 = max(ph - tr, 0.0)
    pa2 = max(pa - tr, 0.0)
    pd2 = pd_ + DRAW_PROPENSITY
    tot = ph2 + pd2 + pa2
    return [round(ph2/tot*100,1), round(pd2/tot*100,1), round(pa2/tot*100,1)]


# ── Neural net live ───────────────────────────────────────────────────────────
LIVE_CAPTURE_STATUSES = ("In Play", "Half Time")


def football_live_bucket(minute: int, status: str | None) -> int:
    """Training snapshot grid: 0, 5, ..., 90 (half time maps to 45)."""
    if status == "Half Time":
        return 45
    return max(0, min(90, (int(minute) // 5) * 5))


def capture_football_live_provenance(
    *, league, home_team, away_team, minute, status, feat, now=None,
    fallback_flags=None, source=None,
) -> bool:
    """Persist at most one live vector per match and minute bucket.

    Only in-progress matches are captured; finished or not-started views are
    not runtime observations (plan WS2.1/2.2). Failures are counted, not raised.
    Called by the server-side capture job (live_capture.py), not page views.
    """
    if status not in LIVE_CAPTURE_STATUSES:
        return False
    now = now or datetime.now(timezone.utc)
    generated_at = now.isoformat()
    bucket = football_live_bucket(minute, status)
    try:
        with _conn() as conn:
            inserted = record_feature_provenance(
                conn,
                league=league,
                prediction_id=(
                    f"football-live:{league}:{home_team}:{away_team}:"
                    f"{now.strftime('%Y-%m-%d')}"
                ),
                snapshot_kind="football_live_neural",
                model_version=FOOTBALL_LIVE_MODEL_VERSION,
                feature_values=dict(zip(FOOTBALL_FEATURE_COLS, feat)),
                source_metadata={
                    "provider": "live_scoreboard",
                    "source_timestamp_missing": True,
                    "home_team": home_team,
                    "away_team": away_team,
                    "minute": minute,
                    "status": status,
                    "minute_bucket": bucket,
                    "score_source": source,
                },
                captured_at=generated_at,
                generated_at=generated_at,
                cutoff_at=generated_at,
                missing_flags={"source_timestamp_missing": True},
                fallback_flags=fallback_flags or {},
                dedup_key=f"m{bucket:02d}",
            )
            conn.commit()
            return inserted
    except Exception:
        note_capture_failure("football_live_neural")
        log.exception("Football live feature provenance capture failed")
        return False


def live_feature_row(home_team, away_team, league, minute, home_score, away_score):
    """Build the live vector (model_contract.FOOTBALL_FEATURE_COLS) as served.

    The v5 contract needs only the score, minute and team strengths; the
    builder's lead-change and flag inputs are dropped by the projection.
    """
    if dc_lookup is None:
        return None
    try:
        return football_runtime_vector(dc_lookup.build_feature_row(
            home_team=home_team, away_team=away_team, league=league,
            minute=minute, home_score=home_score, away_score=away_score,
            lead_changes=0, goals_so_far=home_score + away_score,
            is_knockout=0, is_neutral_venue=0,
        ))
    except Exception as e:
        print(f"Feature build failed: {e}")
        return None


def nn_live(home_team, away_team, league, minute, home_score, away_score,
            status=None):
    # Page views no longer write provenance: their minute can be a provider
    # placeholder (football-data.org reports no live minute). Runtime vectors
    # come from the server-side capture job only (plan WS4).
    if nn_model is None or nn_scaler is None or dc_lookup is None:
        return None
    feat = live_feature_row(
        home_team, away_team, league, minute, home_score, away_score
    )
    if feat is None:
        return None
    X = nn_scaler.transform(np.array([feat], dtype="float32")).astype("float32")
    logits = nn_model.logits(X)[0]
    z = logits / nn_T; z -= z.max()
    p = np.exp(z); p /= p.sum()
    return [round(float(p[2])*100,1), round(float(p[1])*100,1), round(float(p[0])*100,1)]


# ── Routes ────────────────────────────────────────────────────────────────────
import urllib.request as _urllib_req
from fastapi.responses import Response as _Response, JSONResponse


@router.get("/live/{match_id}")
def live_poll(match_id: str, request: Request):
    """Live polling — returns score, minute from BBS (La Liga) or FotMob (PL)."""

    # BBS live poll for La Liga matches
    if str(match_id).startswith("bbs_"):
        try:
            bbs_uuid = str(match_id)[4:]
            detail   = bbs_get_match_detail(bbs_uuid)
            if not detail:
                return JSONResponse({"status": "no_data"})
            raw_st = detail.get("status", "Not Started")
            st_map = {"live": "In Play", "finished": "Finished",
                      "final": "Finished", "scheduled": "Not Started",
                      "In Play": "In Play", "Finished": "Finished",
                      "Not Started": "Not Started"}
            match_status = st_map.get(raw_st, raw_st)
            # Estimate minute from kickoff
            live_minute = None
            if match_status == "In Play":
                try:
                    ko_raw = detail.get("kickoff_utc", "")
                    if ko_raw:
                        ko_dt   = datetime.fromisoformat(ko_raw.replace("Z","+00:00"))
                        elapsed = (datetime.now(timezone.utc) - ko_dt).total_seconds() / 60
                        if elapsed > 60:
                            elapsed -= 15
                        live_minute = max(1, min(90, int(elapsed)))
                    else:
                        live_minute = 50
                except Exception:
                    live_minute = 50
            return JSONResponse({
                "status"      : "ok",
                "match_status": match_status,
                "home_score"  : detail.get("h_score", 0),
                "away_score"  : detail.get("a_score", 0),
                "live_minute" : live_minute,
                "minute_str"  : str(live_minute) if live_minute else "",
            })
        except Exception as e:
            print(f"[live] BBS poll error: {e}")
            return JSONResponse({"status": "no_data"})

    # ESPN first (FotMob via parse.bot has failed since 2026-11-30 and its
    # retries took ~30 s per poll). The page sends the teams and league.
    q = request.query_params
    if q.get("home") and q.get("away") and q.get("league"):
        espn_payload = espn_live_payload(q["home"][:80], q["away"][:80], q["league"].lower()[:20],
                                         q.get("kickoff_utc"))
        if espn_payload:
            return JSONResponse(espn_payload)

    if not fotmob_available():
        return _Response(status_code=204)

    fotmob_id = request.query_params.get("fotmob_id") or match_id
    kickoff_utc = request.query_params.get("kickoff_utc")

    # Match details are cooldown-limited and do not depend on refreshing the date feed.
    details = get_match_details(fotmob_id, kickoff_utc=kickoff_utc)
    fm = get_match_status_from_date_cache(fotmob_id)

    xg = get_live_xg(
        fotmob_id, max_age_seconds=300, kickoff_utc=kickoff_utc
    )

    if not fm and not details and not xg:
        return JSONResponse({"status": "no_data"})

    payload: dict = {"status": "ok"}

    if details:
        detail_status = (details.get("status") or "").lower()
        if "finished" in detail_status or "full time" in detail_status:
            match_status = "Finished"
        elif "half" in detail_status:
            match_status = "Half Time"
        elif detail_status in ("", "scheduled", "not started"):
            match_status = "Not Started"
        else:
            match_status = "In Play"
        score = details.get("score") or {}
        payload.update({
            "match_status": match_status,
            "live_minute": details.get("live_minute"),
            "minute_str": str(details.get("live_minute") or ""),
            "home_score": score.get("home", 0),
            "away_score": score.get("away", 0),
        })
    elif fm:
        if fm["finished"]:
            match_status = "Finished"
        elif fm["is_halftime"]:
            match_status = "Half Time"
        elif fm["ongoing"]:
            match_status = "In Play"
        else:
            match_status = "Not Started"

        payload.update({
            "match_status" : match_status,
            "live_minute"  : fm["minute_int"] if not fm["finished"] and not fm["is_halftime"] else None,
            "minute_str"   : fm["minute_str"],
            "home_score"   : fm["home_score"],
            "away_score"   : fm["away_score"],
        })

    if xg:
        payload.update({
            "home_xg"    : xg["home_xg"],
            "away_xg"    : xg["away_xg"],
            "home_xg_h1" : xg["home_xg_h1"],
            "away_xg_h1" : xg["away_xg_h1"],
            "home_xg_h2" : xg["home_xg_h2"],
            "away_xg_h2" : xg["away_xg_h2"],
        })

    return JSONResponse(payload)



# ── Simulation guard (plan S2) ─────────────────────────────────────────────
# Each run is 10,000 Monte Carlo simulations. Identical requests within
# SIM_CACHE_SECONDS reuse the result, and only one simulation runs at a time:
# a second request while one is running gets 429 (the client can retry).
SIM_CACHE_SECONDS = 600
_sim_cache: dict[str, tuple[dict, float]] = {}
_sim_slot = threading.Semaphore(1)


def run_simulation_guarded(cache_key: str, run):
    """Return (result, status). Cached result, a fresh run, or a busy answer."""
    hit = _sim_cache.get(cache_key)
    if hit and time.time() - hit[1] < SIM_CACHE_SECONDS:
        return hit[0], 200
    if not _sim_slot.acquire(blocking=False):
        return {"error": "simulation_busy", "retry_after": 5}, 429
    try:
        result = run()
    finally:
        _sim_slot.release()
    if isinstance(result, dict) and "error" not in result:
        _sim_cache[cache_key] = (result, time.time())
        if len(_sim_cache) > 200:
            oldest = min(_sim_cache, key=lambda k: _sim_cache[k][1])
            del _sim_cache[oldest]
    return result, 200


@router.post("/api/simulate/cl")
async def api_simulate_cl(request: Request):
    """
    Run CL knockout Monte Carlo simulation.
    Body: {"teams": ["Liverpool", "Barcelona", ...], "league_map": {"Liverpool": "ENG-Premier League", ...}}
    Returns: win_pct, sf_pct, qf_pct, most_likely bracket
    """
    body = await request.json()
    teams     = body.get("teams", [])
    league_map= body.get("league_map", {})

    if (not isinstance(teams, list) or len(teams) != 16
            or not all(isinstance(t, str) and 0 < len(t) <= 80 for t in teams)
            or len(set(teams)) != 16):
        return JSONResponse({"error": "Need 16 distinct team names"}, status_code=400)
    if not isinstance(league_map, dict):
        return JSONResponse({"error": "league_map must be an object"}, status_code=400)
    league_map = {t: str(league_map.get(t, ""))[:40] for t in teams}

    def run():
        try:
            return simulate_cl_tournament(teams=teams, league_map=league_map,
                                          priors_db=priors_db, n_runs=10_000)
        except Exception as e:
            log.exception("CL simulation failed")
            return {"error": "simulation_failed"}

    key = "cl:" + json.dumps(sorted(league_map.items()))
    result, status = await run_in_threadpool(run_simulation_guarded, key, run)
    return JSONResponse(result, status_code=500 if result.get("error") == "simulation_failed" else status,
                        headers={"Retry-After": "5"} if status == 429 else None)


@router.post("/api/simulate/pl")
def api_simulate_pl(request: Request):
    """
    Run PL season Monte Carlo simulation.
    Fetches current standings from fd.org, remaining fixtures from FPL.
    Returns: predicted table with title/top4/relegation probabilities.
    The result has no inputs from the client, so it is cached (plan S2).
    """
    result, status = run_simulation_guarded("pl-season", lambda: _simulate_pl_payload())
    code = status if status == 429 else (result.pop("_status", 200) if isinstance(result, dict) else 200)
    return JSONResponse(result, status_code=code,
                        headers={"Retry-After": "5"} if status == 429 else None)


def _simulate_pl_payload() -> dict:

    # Current standings: the cached football-data table (verified TLS, no
    # extra API call). Before plan S2 this used an unverified request and a
    # module without `import ssl`, so the simulator always failed.
    from v4_backend.feature_builder import TEAM_NAME_ALIASES as _ALIASES

    def canonical(name: str) -> str:
        return _ALIASES.get(name, name)

    current_table = [{
        "team": canonical(row["team_name"]),
        "played": row["played"], "won": row["won"], "drawn": row["draw"],
        "lost": row["lost"], "gf": row["gf"], "ga": row["ga"], "points": row["points"],
    } for row in get_competition_standings_fd(PL_CODE)]

    # Get remaining fixtures from FPL
    remaining = []
    try:
        fpl_fixtures = get_upcoming_fixtures(max_fixtures=500)
        from fpl import _cache as _fpl_cache, _CACHE_TTLS
        boot_entry = _fpl_cache.get("bootstrap")
        fpl_bootstrap = boot_entry[0] if boot_entry else {}
        fpl_teams    = {t["id"]: t["name"] for t in fpl_bootstrap.get("teams",[])}
        for f in fpl_fixtures:
            remaining.append({
                "home": canonical(f.get("home", "")),
                "away": canonical(f.get("away", "")),
            })
    except Exception as e:
        print(f"[simulate/pl] fixtures error: {e}")

    if not current_table:
        return {"error": "Could not load standings", "_status": 503}

    try:
        return simulate_pl_season(
            current_table=current_table,
            remaining_fixtures=remaining,
            priors_db=priors_db,
            n_runs=10_000,
        )
    except Exception:
        log.exception("PL simulation failed")
        return {"error": "simulation_failed", "_status": 500}


def _eat_clock(iso_value: str | None) -> str | None:
    """A logged UTC timestamp as an East Africa clock time, e.g. "21:59 EAT"."""
    if not iso_value:
        return None
    try:
        when = datetime.fromisoformat(str(iso_value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone(timedelta(hours=3))).strftime("%H:%M EAT")


def _json_list(value) -> list:
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def lineup_adjustment_view(match_id, stored_predictions, home_name, away_name,
                           home_players, away_players, priors_db, league_key) -> dict:
    """The lineup-adjusted forecast shown on the match page.

    The adjustment the prediction job logged before kickoff wins, so the page
    shows the same numbers that are recorded and scored. Without one, a
    confirmed lineup is turned into an estimate from the job's own inputs: the
    logged pre-match goal rates, else the Dixon-Coles inputs with the
    promoted-club fallback. The page used to read the priors directly and
    skipped every match involving a club missing from them (Sunderland, Hull
    City, Coventry City).
    """
    empty = {"prior": None, "lam": None, "mu": None, "absent_home": [], "absent_away": [],
             "origin": None, "logged_at": None, "source": None}
    row = next((p for p in stored_predictions or []
                if match_id and str(p.get("match_id")) == str(match_id)), None)
    if row and row.get("adj_status") == "complete" and row.get("adj_home") is not None:
        return {"prior": (row["adj_home"], row["adj_draw"], row["adj_away"]),
                "lam": row.get("adj_lam"), "mu": row.get("adj_mu"),
                "absent_home": _json_list(row.get("absent_home")),
                "absent_away": _json_list(row.get("absent_away")),
                "origin": "logged", "logged_at": row.get("adj_logged_at"),
                "source": (row.get("adj_source") or "").upper() or None}
    if not home_players or not away_players:
        return empty
    if row and row.get("pre_dc_lam") and row.get("pre_dc_mu"):
        base_lam, base_mu = float(row["pre_dc_lam"]), float(row["pre_dc_mu"])
    elif priors_db and priors_db.get(league_key, {}).get("teams"):
        from prediction_job import _resolve_dc_inputs

        inputs = _resolve_dc_inputs(home_name, away_name, priors_db, league_key)
        base_lam = float(np.clip(inputs["home_alpha"] * inputs["away_beta"] * inputs["gamma"], 1e-5, 15.0))
        base_mu = float(np.clip(inputs["away_alpha"] * inputs["home_beta"], 1e-5, 15.0))
    else:
        return empty
    try:
        # Same model the job logs (lineup-adjusted-v2), from the local
        # archive only: a page render never fetches match summaries.
        from lineup_v2 import compute_lineup_adjusted_odds_v2

        prior, lam, mu, details = compute_lineup_adjusted_odds_v2(
            home_name, away_name, home_players, away_players, base_lam, base_mu,
            league=_league_key_for_priors(league_key),
            kickoff_utc=(row or {}).get("kickoff_utc"), refresh=False)
    except Exception as exc:
        log.warning("lineup adjustment failed for %s v %s: %s", home_name, away_name, exc)
        return empty
    return {"prior": prior, "lam": lam, "mu": mu,
            "absent_home": details["home"]["missing"], "absent_away": details["away"]["missing"],
            "origin": "live", "logged_at": None, "source": None}


PRIORS_TO_LEAGUE = {"ENG-Premier League": "pl", "ESP-La Liga": "laliga", "GER-Bundesliga": "bundesliga",
                    "ITA-Serie A": "seriea", "FRA-Ligue 1": "ligue1"}


def _league_key_for_priors(priors_key: str) -> str:
    """lineup_adjustment_view receives the priors key; K1 needs the app key."""
    return PRIORS_TO_LEAGUE.get(priors_key, priors_key)


def _clock_minute(clock: str | None) -> int:
    """ESPN clock "45'+2'" or "67'" -> 45 / 67 (the base minute)."""
    import re as _re

    found = _re.match(r"\s*(\d+)", clock or "")
    return int(found.group(1)) if found else 0


def espn_live_state(home_name: str, away_name: str, league_key: str,
                    kickoff_utc: str | None) -> tuple | None:
    """(status, minute, home score, away score) from ESPN once the match has
    started, for the page header and the live model; None otherwise."""
    try:
        import espn_lineups
        import espn_match_centre

        if league_key not in espn_lineups.ESPN_SLUGS:
            return None
        event = espn_lineups.find_event(home_name, away_name, league_key, kickoff_utc)
        data = espn_match_centre.match_centre(event["id"], league_key) if event else None
    except Exception:
        log.exception("ESPN live state lookup failed")
        return None
    if not data or data["state"] not in ("in", "post"):
        return None
    home, away = data["home"].get("score") or 0, data["away"].get("score") or 0
    if data["state"] == "post":
        return "Finished", 90, home, away
    if "half" in (data.get("status") or "").lower() and "time" in (data.get("status") or "").lower():
        return "Half Time", 45, home, away
    return "In Play", max(1, _clock_minute(data.get("clock"))), home, away


def espn_live_payload(home_name: str, away_name: str, league_key: str,
                      kickoff_utc: str | None) -> dict | None:
    """The /live poll answer from ESPN, or None when ESPN does not know the
    match (the caller then tries FotMob)."""
    try:
        import espn_lineups
        import espn_match_centre

        if league_key not in espn_lineups.ESPN_SLUGS:
            return None
        event = espn_lineups.find_event(home_name, away_name, league_key, kickoff_utc or None)
        data = espn_match_centre.match_centre(event["id"], league_key) if event else None
    except Exception:
        log.exception("ESPN live poll failed")
        return None
    if not data:
        return None
    home, away = data["home"].get("score") or 0, data["away"].get("score") or 0
    status = (data.get("status") or "").lower()
    if data["state"] == "post":
        match_status, minute, minute_str = "Finished", None, "FT"
    elif data["state"] == "in" and "half" in status and "time" in status:
        match_status, minute, minute_str = "Half Time", None, "HT"
    elif data["state"] == "in":
        minute = max(1, _clock_minute(data.get("clock")))
        match_status, minute_str = "In Play", (data.get("clock") or f"{minute}'").replace("'", "")
    else:
        match_status, minute, minute_str = "Not Started", None, ""
    return {"status": "ok", "source": "espn", "match_status": match_status, "live_minute": minute,
            "minute_str": minute_str, "home_score": home, "away_score": away}


def match_centre_view(featured: dict | None, league_key: str) -> dict | None:
    """Key events, team stats and commentary for the featured match.

    Never waits on ESPN: a missing copy is fetched in the background and the
    page loads it from /football/match-centre. ``poll`` is how often (s) the
    page refreshes it: every 45 s live, every 5 min before kickoff, never
    after full time."""
    if not featured or not featured.get("home_name") or not featured.get("away_name"):
        return None
    try:
        import espn_lineups
        import espn_match_centre

        if league_key not in espn_lineups.ESPN_SLUGS:
            return None
        event = espn_lineups.find_event(featured["home_name"], featured["away_name"], league_key,
                                        featured.get("kickoff_utc") or None)
        if not event:
            return None
        data = espn_match_centre.match_centre(event["id"], league_key, block=False)
    except Exception:
        log.exception("match centre lookup failed")
        return None
    return {"data": data, "pending": data is None,
            "src": f"/football/match-centre?league={league_key}&event={event['id']}",
            "poll": match_centre_poll(data)}


def match_centre_poll(data: dict | None) -> int:
    state = (data or {}).get("state")
    return 0 if state == "post" else 45 if state == "in" else 300


def pitch_hrefs(lineup_links: dict | None) -> dict:
    """Full name -> player page, for the pitch graphic's shirts."""
    return {player["name"]: player["href"]
            for side in (lineup_links or {}).values()
            for player in side.get("starters", []) if player.get("href") and player.get("name")}


def lineup_link_lists(lineup: dict | None, league_key: str) -> dict | None:
    """Starters and bench for both sides, each player linking to their
    football player page (player page plan F3). None without ESPN ids."""
    if not lineup or not (lineup.get("home_lineup") or lineup.get("away_lineup")):
        return None
    sides = {}
    for side in ("home", "away"):
        team_id = lineup.get(f"{side}_team_id")
        players = []
        for player in lineup.get(f"{side}_lineup") or []:
            href = None
            if player.get("id") and str(player["id"]).isdigit():
                href = f"/football/player/{player['id']}?league={league_key}"
                if team_id and str(team_id).isdigit():
                    href += f"&team={team_id}"
            players.append({**player, "href": href})
        sides[side] = {"starters": [p for p in players if p["starter"]],
                       "bench": [p for p in players if not p["starter"]]}
    return sides


def espn_confirmed_lineup(home_name: str, away_name: str, league_key: str,
                          kickoff_utc: str | None) -> dict | None:
    """Confirmed starting XIs from ESPN for the match page, or None.

    Finished matches may load theirs too (any_time); confirmed lineups are
    cached permanently, so a match costs at most one ESPN call.
    """
    try:
        import espn_lineups
        event = espn_lineups.find_event(home_name, away_name, league_key, kickoff_utc)
        if event:
            lineup = espn_lineups.get_lineup(event, kickoff_utc, any_time=True)
            if lineup and lineup.get("home_players"):
                return lineup
    except Exception:
        log.exception("ESPN lineup lookup failed")
    return None


@router.get("/match", response_class=HTMLResponse)
def match(request: Request):
    match_id = request.query_params.get("match_id")
    lineup_source = None   # "ESPN"/"FotMob" when a confirmed XI is shown

    # ── League selection ────────────────────────────────────────────
    # URL: /match?match_id=X&league=laliga
    # Defaults to Premier League for all existing links.
    _league_param = request.query_params.get("league", "pl").lower()

    # Map URL param → priors key + competition code
    _lm = MATCH_LEAGUES.get(_league_param, MATCH_LEAGUES["pl"])
    active_league  = _lm["priors"]   # e.g. "ESP-La Liga"
    active_comp    = _lm["comp"]     # e.g. "PD"
    active_name    = _lm["name"]     # e.g. "La Liga"
    active_ctx_key = _lm["ctx_key"]  # e.g. "laliga"

    if not match_id:
        # Default: redirect to the most recent/current match for this league

        # For La Liga and other non-PL leagues: BBS API first, FotMob fallback
        if active_ctx_key != "pl":
            # Try BBS (Big Balls Sports Data) — primary La Liga live source
            try:
                if bbs_ok():
                    today_matches = bbs_get_today_matches(active_ctx_key)
                    if today_matches:
                        # Prefer live match, then most recent kickoff
                        live = [m for m in today_matches if m.get("is_live")]
                        target = live[0] if live else today_matches[0]
                        bbs_id = target.get("bbs_id", "")
                        if bbs_id:
                            return RedirectResponse(
                                url=f"/match?match_id=bbs_{bbs_id}&league={active_ctx_key}",
                                status_code=302
                            )
            except Exception as e:
                print(f"[match] BBS redirect error: {e}")

            # FotMob fallback
            if fotmob_available():
                try:
                    today_str = datetime.now(
                        timezone(timedelta(hours=3))
                    ).strftime("%Y%m%d")
                    _refresh_date_cache_if_stale(today_str)
                    cache_key = f"matches_{today_str}"
                    date_data = _lineup_cache.get(cache_key, {})
                    filters = LEAGUE_FILTERS.get(active_ctx_key, [])
                    for lg in date_data.get("data", {}).get("leagues", []):
                        if any(f in lg.get("name","").lower() for f in filters):
                            matches = lg.get("matches", [])
                            if matches:
                                first_id = matches[0].get("id")
                                if first_id:
                                    return RedirectResponse(
                                        url=f"/match?match_id=fm_{first_id}&league={active_ctx_key}",
                                        status_code=302
                                    )
                            break
                except Exception as e:
                    print(f"[match] FotMob redirect error: {e}")

        if active_ctx_key in ("laliga", "bundesliga", "seriea", "ligue1"):
            try:
                today = datetime.now(EAT).date()
                today_fixtures = get_fixtures_by_date_fd(
                    active_comp,
                    date_from=today.isoformat(),
                    date_to=today.isoformat(),
                )
                live = [
                    fixture for fixture in today_fixtures
                    if fixture.get("status") in ("In Play", "Half Time")
                ]
                target = live[0] if live else None
                if target is None:
                    upcoming = get_upcoming_fixtures_fd(
                        active_comp, max_fixtures=50
                    )
                    target = upcoming[0] if upcoming else None
                if target and target.get("match_id"):
                    return RedirectResponse(
                        url=(
                            f"/match?match_id={target['match_id']}"
                            f"&league={active_ctx_key}"
                        ),
                        status_code=302,
                    )
            except Exception as e:
                print(f"[match] {active_ctx_key} fixture redirect error: {e}")

        # FotMob unavailable or 429 — use fd.org finished cache for any league
        # This gives us real team names and DC odds even without live data
        if active_ctx_key != "pl":
            try:
                fd_cache = _populate_finished_cache(active_comp)
                if fd_cache:
                    last    = list(fd_cache.values())[-1]
                    last_id = last.get("fd_id")
                    if last_id:
                        return RedirectResponse(
                            url=f"/match?match_id={last_id}&league={active_ctx_key}",
                            status_code=302
                        )
            except Exception as e:
                print(f"[match] fd.org fallback redirect error: {e}")

        # PL: try FPL upcoming first, then FotMob today as fallback
        if active_ctx_key == "pl":
            # FPL upcoming (most reliable — gives next GW fixtures)
            try:
                upcoming = get_upcoming_fixtures(max_fixtures=1)
                if upcoming:
                    found_id = upcoming[0].get("match_id")
                    if found_id:
                        return RedirectResponse(
                            url=f"/match?match_id={found_id}",
                            status_code=302
                        )
            except Exception:
                pass

            # FPL failed — try FotMob today for any PL match
            if fotmob_available():
                try:
                    today_str = datetime.now(
                        timezone(timedelta(hours=3))
                    ).strftime("%Y%m%d")
                    _refresh_date_cache_if_stale(today_str)
                    date_data = _lineup_cache.get(f"matches_{today_str}", {})
                    for lg in date_data.get("data", {}).get("leagues", []):
                        lg_name = lg.get("name", "").lower()
                        if "premier league" in lg_name or "england" in lg_name:
                            matches = lg.get("matches", [])
                            if matches:
                                first_id = matches[0].get("id")
                                if first_id:
                                    return RedirectResponse(
                                        url=f"/match?match_id=fm_{first_id}",
                                        status_code=302
                                    )
                            break
                except Exception as e:
                    print(f"[match] FotMob PL fallback error: {e}")

        # Absolute fallback — empty match page
        ctx = {
            "request"        : request,
            "current_league" : active_name,
            "featured"       : {}, "prior": None, "posterior": None,
            "pitch_svg"      : "", "fixtures": [],
            "home_colour"    : "#14b8a6", "away_colour": "#f43f5e",
            "home_formation" : "", "away_formation": "",
            **league_ctx(active_ctx_key),
        }
        return templates.TemplateResponse(
            request=request, name="match.html", context=ctx
        )

    prior, posterior, featured = None, None, {}

    home_alpha, home_beta = None, None
    away_alpha, away_beta = None, None
    home_xg_proj, away_xg_proj = None, None
    league_gamma, league_rho = None, None
    home_alpha_estimated = False
    away_alpha_estimated = False
    vote_match_id = None
    pregame_pick_correct = None
    stored_predictions = []
    recorded_prediction = None


    pitch_svg    = ""
    timeline_svg = ""
    matrix_svg   = ""
    lineup_prior = None
    adj_lam      = None
    adj_mu       = None
    absent_home  = []
    absent_away  = []
    lineup_prior_post = None
    adjustment = None
    lineup_links = None
    home_colour  = "#14b8a6"
    away_colour  = "#f43f5e"
    home_formation = "4-3-3"
    away_formation = "4-3-3"

    # Check if this match_id is in FPL upcoming fixtures (PL only)
    all_upcoming = []
    if active_ctx_key == "pl":
        try:
            all_upcoming = get_upcoming_fixtures(max_fixtures=50)
        except Exception:
            pass
    stored_predictions = get_all_predictions() if match_id else []
    recorded_prediction = next(
        (p for p in stored_predictions
         if str(p["match_id"]) == str(match_id)
         and p.get("actual_result")
         and p.get("actual_hg") is not None
         and p.get("actual_ag") is not None),
        None,
    ) if match_id else None
    fpl_match = next(
        (f for f in all_upcoming if str(f.get("match_id")) == str(match_id)),
        None
    )
    if recorded_prediction:
        fpl_match = None

    # For matches not in upcoming list, try snapshot first
    # This makes finished games display correctly without any API calls
    if not fpl_match and match_id:
        snap = get_match_snapshot(match_id)
        if not snap and recorded_prediction:
            home_name = recorded_prediction["home_team"]
            away_name = recorded_prediction["away_team"]
            snap = {
                "home_team": home_name,
                "away_team": away_name,
                "h_score": recorded_prediction["actual_hg"],
                "a_score": recorded_prediction["actual_ag"],
                "status": "Finished",
                "minute": 90,
                "home_colour": "",
                "away_colour": "",
                "home_players": [],
                "away_players": [],
                "home_formation": "",
                "away_formation": "",
                "fotmob_id": "",
                "absent_home": [],
                "absent_away": [],
            }
        if snap and snap.get("status") in ("Finished", "In Play", "Half Time"):
            home_name   = snap["home_team"]
            away_name   = snap["away_team"]
            h_score     = snap["h_score"]
            a_score     = snap["a_score"]
            status      = snap["status"]
            minute      = snap["minute"]
            home_colour = snap["home_colour"] or get_theme_for_team(home_name)["primary"]
            away_colour = snap["away_colour"] or get_theme_for_team(away_name)["primary"]
            home_players = snap["home_players"] or None
            away_players = snap["away_players"] or None
            home_formation = snap["home_formation"] or get_formation_for_team(home_name)
            away_formation = snap["away_formation"] or get_formation_for_team(away_name)
            if home_players:
                lineup_source = "saved snapshot"
            else:
                espn_lineup = espn_confirmed_lineup(
                    home_name, away_name, active_ctx_key,
                    snap.get("kickoff_utc") or (recorded_prediction or {}).get("kickoff_utc"))
                if espn_lineup:
                    lineup_links = lineup_link_lists(espn_lineup, active_ctx_key)
                    home_players = espn_lineup["home_players"]
                    away_players = espn_lineup["away_players"]
                    home_formation = espn_lineup["home_formation"] or home_formation
                    away_formation = espn_lineup["away_formation"] or away_formation
                    lineup_source = "ESPN"
            fotmob_id   = snap.get("fotmob_id", "")

            featured = {
                "home_name" : home_name, "away_name": away_name,
                "minute"    : minute,    "status"   : status,
                "h_score"   : h_score,   "a_score"  : a_score,
                "h_xg"      : 0.0,       "a_xg"     : 0.0,
                "fixture_id": int(match_id) if str(match_id).isdigit() else 0,
                "fotmob_id" : fotmob_id,
                "kickoff_utc": snap.get("kickoff_utc", ""),
            }
            prior = dc_pregame(home_name, away_name, active_league)
            if recorded_prediction and all(
                recorded_prediction.get(key) is not None
                for key in ("pre_dc_home", "pre_dc_draw", "pre_dc_away")
            ):
                prior = [
                    float(recorded_prediction["pre_dc_home"]),
                    float(recorded_prediction["pre_dc_draw"]),
                    float(recorded_prediction["pre_dc_away"]),
                ]
            posterior = nn_live(home_name, away_name, active_league,
                               int(minute), h_score, a_score, status=status)
            absent_home = snap["absent_home"]
            absent_away = snap["absent_away"]

            pitch_svg = generate_pitch_svg_horizontal(
                home_formation=home_formation, away_formation=away_formation,
                home_color=home_colour, away_color=away_colour,
                home_team=home_name, away_team=away_name,
                league=active_ctx_key,
                player_hrefs=pitch_hrefs(lineup_links),
                home_players=home_players, away_players=away_players,
                home_crest_url=get_crest_proxy_url(home_name),
                away_crest_url=get_crest_proxy_url(away_name),
                h_score=h_score, a_score=a_score, status=status,
            )
            matrix_svg = build_scoreline_svg(
                home_name=home_name, away_name=away_name,
                league=active_league, priors_db=priors_db,
                home_colour=home_colour, away_colour=away_colour,
                max_goals=4, cell_size=38,
            )
            if status == "Finished":
                timeline_svg = build_match_timeline_svg(
                    home_name=home_name, away_name=away_name,
                    league=active_league, h_score=h_score, a_score=a_score,
                    home_colour=home_colour, away_colour=away_colour,
                    dc_lookup=dc_lookup, nn_model=nn_model,
                    nn_scaler=nn_scaler, nn_T=nn_T,
                )
            # Skip all further API calls — snapshot has everything
            snap = None  # clear so we don't enter elif block below

    if fpl_match:
        # Match found in FPL upcoming list
        home_name = fpl_match["home"]
        away_name = fpl_match["away"]
        kickoff   = fpl_match.get("kickoff_utc", "")

        # Check if kickoff has passed — if so, try football-data.org
        # for the actual status (it works for finished matches)
        now_utc   = datetime.now(timezone.utc)
        kicked_off = False
        if kickoff:
            try:
                ko_dt = datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
                kicked_off = now_utc > ko_dt
            except Exception:
                pass

        # For finished/live games: football-data.org has the result
        fd_data = None
        if kicked_off:
            fd_data = get_live_match_data(match_id)

        if fd_data and fd_data.get("status") in ("Finished", "In Play", "Half Time"):
            # Game has result — use football-data.org data
            h_score = fd_data.get("h_score", 0)
            a_score = fd_data.get("a_score", 0)
            status  = fd_data.get("status", "Finished")
            minute  = fd_data.get("current_minute", 90)
        else:
            h_score = 0
            a_score = 0
            status  = "Not Started"
            minute  = 0

        # football-data's free tier lags; ESPN knows within a minute that the
        # match has started (same summary as the match centre).
        if kicked_off and status == "Not Started":
            espn_live = espn_live_state(home_name, away_name, active_ctx_key, kickoff)
            if espn_live:
                status, minute, h_score, a_score = espn_live

        featured = {
            "home_name" : home_name,
            "away_name" : away_name,
            "minute"    : minute,
            "status"    : status,
            "h_score"   : h_score,
            "a_score"   : a_score,
            "h_xg"      : 0.0,
            "a_xg"      : 0.0,
            "fixture_id": fpl_match.get("match_id"),
            "kickoff_utc": kickoff,
        }
        prior = dc_pregame(home_name, away_name, active_league)
        if status not in ("Not Started",):
            posterior = nn_live(home_name, away_name, active_league,
                               int(minute), h_score, a_score, status=status)
        home_theme     = get_theme_for_team(home_name)
        away_theme     = get_theme_for_team(away_name)
        home_colour    = home_theme["primary"]
        away_colour    = away_theme["primary"]

        # Confirmed lineup: ESPN first (keyless; plan P6.4), FotMob only when
        # ESPN cannot identify the match. Finished matches may load their
        # lineup too; confirmed lineups are cached, so one call per match.
        fotmob_lineup, fotmob_id, lineup_source = None, None, None
        fotmob_lineup = espn_confirmed_lineup(home_name, away_name, active_ctx_key, kickoff)
        if fotmob_lineup:
            lineup_source = "ESPN"
            lineup_links = lineup_link_lists(fotmob_lineup, active_ctx_key)
        if not fotmob_lineup and fotmob_available():
            fotmob_id = get_fotmob_match_id(home_name, away_name)
            if fotmob_id:
                fotmob_lineup = get_lineup(fotmob_id, kickoff)
                featured["fotmob_id"] = fotmob_id
                if fotmob_lineup and fotmob_lineup.get("home_players"):
                    lineup_source = "FotMob"

        if fotmob_lineup and fotmob_lineup.get("home_players"):
            home_formation = fotmob_lineup["home_formation"]
            away_formation = fotmob_lineup["away_formation"]
            home_players   = fotmob_lineup["home_players"]
            away_players   = fotmob_lineup["away_players"]
        else:
            home_formation = get_formation_for_team(home_name)
            away_formation = get_formation_for_team(away_name)
            home_players   = None
            away_players   = None

        # Get live status from FotMob date cache (zero extra credits)
        # This is the authoritative source for score, minute, half-time, extra time
        if fotmob_id and fotmob_available():
            fm = get_match_status_from_date_cache(fotmob_id, home_name, away_name)
            if fm and fm["started"]:
                if fm["finished"]:
                    featured["status"]  = "Finished"
                    featured["minute"]  = 90
                elif fm["is_halftime"]:
                    featured["status"]  = "Half Time"
                    featured["minute"]  = 45
                elif fm["ongoing"]:
                    featured["status"]  = "In Play"
                    featured["minute"]  = fm["minute_int"]
                featured["h_score"] = fm["home_score"]
                featured["a_score"] = fm["away_score"]
                # Activate neural net
                if featured["status"] != "Not Started":
                    safe_min = int(featured["minute"])
                    posterior = nn_live(
                        home_name, away_name, active_league,
                        safe_min, featured["h_score"], featured["a_score"],
                        status=featured["status"],
                    )

        # Lineup-adjusted odds: the logged pre-kickoff adjustment, else an
        # estimate from the confirmed lineup (see lineup_adjustment_view).
        adjustment = lineup_adjustment_view(
            match_id, stored_predictions, home_name, away_name,
            home_players if fotmob_lineup else None, away_players if fotmob_lineup else None,
            priors_db, active_league)
        lineup_prior, adj_lam, adj_mu = adjustment["prior"], adjustment["lam"], adjustment["mu"]
        absent_home, absent_away = adjustment["absent_home"], adjustment["absent_away"]
        matrix_svg = build_scoreline_svg(
            home_name=home_name, away_name=away_name,
            league=active_league, priors_db=priors_db,
            home_colour=home_colour, away_colour=away_colour,
            max_goals=4, cell_size=38,
        )
        # Render pitch AFTER FotMob status check so score/status are correct
        _h_score = featured.get("h_score", 0) if featured else 0
        _a_score = featured.get("a_score", 0) if featured else 0
        _status  = featured.get("status", "Not Started") if featured else "Not Started"
        pitch_svg = generate_pitch_svg_horizontal(
            home_formation=home_formation,
            away_formation=away_formation,
            home_color=home_colour,
            away_color=away_colour,
            home_team=home_name,
            away_team=away_name,
            league=active_ctx_key,
                player_hrefs=pitch_hrefs(lineup_links),
            home_players=home_players,
            away_players=away_players,
            home_crest_url=get_crest_proxy_url(home_name),
            away_crest_url=get_crest_proxy_url(away_name),
            h_score=_h_score, a_score=_a_score,
            status=_status,
        )

        # Save snapshot whenever we have live/finished state
        if _status not in ("Not Started", "") and match_id:
            try:
                save_match_snapshot(
                    match_id=str(match_id),
                    home_team=home_name, away_team=away_name,
                    kickoff_utc=fpl_match.get("kickoff_utc", ""),
                    h_score=_h_score, a_score=_a_score,
                    status=_status,
                    minute=int(featured.get("minute", 0) or 0),
                    home_formation=home_formation,
                    away_formation=away_formation,
                    home_players=home_players or [],
                    away_players=away_players or [],
                    absent_home=absent_home or [],
                    absent_away=absent_away or [],
                    home_colour=home_colour,
                    away_colour=away_colour,
                    fotmob_id=str(featured.get("fotmob_id", "") or ""),
                )
            except Exception as _e:
                print(f"[snapshot] save failed: {_e}")

    elif match_id and not featured:
        # Match not in FPL upcoming. Strategy:
        # 1. Check if this is a football-data.org match ID (6 digits)
        #    → look up directly in finished match cache
        # 2. Get team names from predictions DB (logged at announcement)
        # 3. Fall back to FotMob date cache for live matches

        fd_home = fd_away = ""
        live_data = None
        home_players   = None
        away_players   = None
        home_formation = None
        away_formation = None

        if (
            active_ctx_key in ("laliga", "seriea", "bundesliga")
            and str(match_id).isdigit()
        ):
            try:
                match_data = get_live_match_data(match_id)
                if match_data and match_data.get("home_team") != "Unknown Home":
                    live_data = match_data
                    fd_home = match_data.get("home_team", "")
                    fd_away = match_data.get("away_team", "")
            except Exception as e:
                print(f"[match] {active_name} match detail error: {e}")

        # Step 0a: BBS ID (bbs_UUID) — La Liga live matches
        if str(match_id).startswith("bbs_"):
            bbs_uuid = str(match_id)[4:]
            try:
                detail = bbs_get_match_detail(bbs_uuid)
                if detail:
                    fd_home = detail.get("home", "")
                    fd_away = detail.get("away", "")
                    live_data = {
                        "home_team"     : fd_home,
                        "away_team"     : fd_away,
                        "h_score"       : detail.get("h_score", 0),
                        "a_score"       : detail.get("a_score", 0),
                        "status"        : ("Finished" if detail.get("is_finished")
                                          else "In Play" if detail.get("is_live")
                                          else "Not Started"),
                        "current_minute": 90 if detail.get("is_finished") else 0,
                        "referee"       : "",
                        "venue"         : "",
                    }
                    print(f"[bbs] match detail: {fd_home} vs {fd_away} "
                          f"{detail.get('h_score')}-{detail.get('a_score')} "
                          f"{detail.get('status')}")
            except Exception as e:
                print(f"[match] BBS detail error: {e}")

        # Step 0b: FotMob ID (fm_XXXXX) — fallback for other leagues
        raw_fotmob_id = None
        if str(match_id).startswith("fm_"):
            raw_fotmob_id = str(match_id)[3:]  # strip "fm_" prefix
            if fotmob_available():
                try:
                    today_str = datetime.now(
                        timezone(timedelta(hours=3))
                    ).strftime("%Y%m%d")
                    _refresh_date_cache_if_stale(today_str)
                    cache_key = f"matches_{today_str}"
                    date_data = _lineup_cache.get(cache_key, {})
                    leagues   = date_data.get("data", {}).get("leagues", [])
                    for lg in leagues:
                        for m in lg.get("matches", []):
                            if str(m.get("id","")) == raw_fotmob_id:
                                fd_home = m.get("home", {}).get("name", "")
                                fd_away = m.get("away", {}).get("name", "")
                                st      = m.get("status", {}) or {}
                                score   = st.get("scoreStr","0 - 0") or "0 - 0"
                                hg = ag = 0
                                if " - " in score:
                                    parts = score.split(" - ")
                                    try: hg,ag = int(parts[0]),int(parts[1])
                                    except: pass
                                live_data = {
                                    "home_team"     : fd_home,
                                    "away_team"     : fd_away,
                                    "h_score"       : hg,
                                    "a_score"       : ag,
                                    "status"        : ("Finished" if st.get("finished")
                                                      else "In Play" if st.get("ongoing")
                                                      else "Not Started"),
                                    "current_minute": 90 if st.get("finished") else 0,
                                }
                                break
                        if fd_home: break
                except Exception as e:
                    print(f"[match] FotMob fm_ lookup error: {e}")

        # Step 1: fd.org cache lookup — runs for ALL match IDs including fm_ ones
        # When FotMob is 429ing, this provides the team names from last season's
        # La Liga data so the DC charts still render with real teams
        if not fd_home:
            try:
                fd_cache = _populate_finished_cache(active_comp)
                # For fm_ IDs: scan all cached matches for today's teams
                # For numeric IDs: direct lookup by fd_id
                if not str(match_id).startswith("fm_"):
                    if str(match_id) in fd_cache:
                        live_data = fd_cache[str(match_id)]
                        fd_home   = live_data.get("home_team", "")
                        fd_away   = live_data.get("away_team", "")
                else:
                    # FotMob failed — use most recent finished match from fd.org
                    # so charts render with real La Liga teams
                    if fd_cache:
                        last      = list(fd_cache.values())[-1]
                        fd_home   = last.get("home_team", "")
                        fd_away   = last.get("away_team", "")
                        live_data = last
            except Exception:
                pass

        # Step 2: predictions DB (for FPL match codes — 7-digit IDs)
        if not fd_home:
            preds = get_all_predictions()
            pred  = next((p for p in preds
                          if str(p["match_id"]) == str(match_id)), None)
            if pred:
                fd_home = pred["home_team"]
                fd_away = pred["away_team"]

        # Step 3: if still no team names, scan FPL fixtures cache
        if not fd_home:
            # FPL stores 'code' = FPL match code in bootstrap
            try:
                req = _urllib_req.Request(
                    "https://fantasy.premierleague.com/api/fixtures/",
                    headers={"User-Agent": "Mozilla/5.0"}
                )
                with _urllib_req.urlopen(req, timeout=8) as resp:
                    all_fx = json.loads(resp.read())
                team_map = get_team_map()
                for fx in all_fx:
                    if str(fx.get("code")) == str(match_id):
                        fd_home = team_map.get(fx.get("team_h"), "")
                        fd_away = team_map.get(fx.get("team_a"), "")
                        break
            except Exception:
                pass

        home_name = fd_home or "Unknown Home"
        away_name = fd_away or "Unknown Away"

        # Step 3: find finished match data by team name if no detail source worked.
        bbs_live_data = live_data if str(match_id).startswith("bbs_") else None
        if fd_home and fd_away and not live_data:
            live_data = find_finished_match_by_teams(
                fd_home, fd_away, comp_code=active_comp
            )
            if not live_data or live_data.get("home_team") == "Unknown Home":
                live_data = None

        # Step 4: FotMob date cache — check today AND yesterday for recent finished matches
        fotmob_id = None
        fm        = None
        if fotmob_available() and fd_home and fd_away:
            fotmob_id = get_fotmob_match_id(fd_home, fd_away)
            if not fotmob_id:
                # Try yesterday's cache for recently finished matches
                yest_str = (datetime.now(EAT) - timedelta(days=1)).strftime("%Y%m%d")
                _refresh_date_cache_if_stale(yest_str)
                fotmob_id = get_fotmob_match_id(fd_home, fd_away, date_str=yest_str)
            fm = get_match_status_from_date_cache(
                fotmob_id or "0", fd_home, fd_away
            )

        # Build status/score
        # BBS live data takes priority when we have it
        if bbs_live_data:
            h_score = bbs_live_data.get("h_score", 0) or 0
            a_score = bbs_live_data.get("a_score", 0) or 0
            raw_st  = bbs_live_data.get("status", "Not Started")
            status  = {"In Play": "In Play", "Finished": "Finished",
                       "Not Started": "Not Started", "live": "In Play",
                       "finished": "Finished", "final": "Finished",
                       "scheduled": "Not Started"}.get(raw_st, raw_st)
            # Estimate minute from kickoff time — BBS doesn't provide a clock
            if status == "In Play":
                try:
                    ko_raw = bbs_live_data.get("kickoff_utc", "")
                    if ko_raw:
                        ko_dt  = datetime.fromisoformat(ko_raw.replace("Z","+00:00"))
                        elapsed = (datetime.now(timezone.utc) - ko_dt).total_seconds() / 60
                        # Account for 15-min halftime break after 45 min
                        if elapsed > 60:
                            elapsed -= 15
                        minute = max(1, min(90, int(elapsed)))
                    else:
                        minute = 50  # safe midpoint fallback
                except Exception:
                    minute = 50
            elif status == "Finished":
                minute = 90
            else:
                minute = 0
        elif live_data and live_data.get("status") == "Finished":
            h_score = live_data.get("h_score", 0) or 0
            a_score = live_data.get("a_score", 0) or 0
            status  = "Finished"
            minute  = 90
        elif live_data and live_data.get("status") in ("In Play", "Half Time"):
            h_score = live_data.get("h_score", 0) or 0
            a_score = live_data.get("a_score", 0) or 0
            status = live_data["status"]
            minute = 45 if status == "Half Time" else live_data.get("current_minute", 0)
        elif fm and fm["started"]:
            h_score = fm["home_score"]
            a_score = fm["away_score"]
            if fm["finished"]:
                status = "Finished"; minute = 90
            elif fm["is_halftime"]:
                status = "Half Time"; minute = 45
            elif fm["ongoing"]:
                status = "In Play"; minute = fm["minute_int"]
            else:
                status = "Not Started"; minute = 0
        elif live_data:
            h_score = live_data.get("h_score", 0)
            a_score = live_data.get("a_score", 0)
            status  = live_data.get("status", "Unknown")
            minute  = live_data.get("current_minute", 0)
        else:
            h_score = a_score = 0
            status  = "Not Started"
            minute  = 0

        if home_name not in (None, "Unknown Home", ""):
            # Handle bbs_ and fm_ prefixes in match_id
            try:
                _clean_id = str(match_id).replace("fm_","").replace("bbs_","")
                # UUIDs can't convert to int — use 0
                fixture_id_int = int(_clean_id) if _clean_id.isdigit() else 0
            except (ValueError, TypeError):
                fixture_id_int = 0

            featured = {
                "home_name" : home_name,
                "away_name" : away_name,
                "minute"    : minute,
                "status"    : status,
                "h_score"   : h_score,
                "a_score"   : a_score,
                "h_xg"      : 0.0,
                "a_xg"      : 0.0,
                "fixture_id": fixture_id_int,
                "fotmob_id" : fotmob_id or "",
                "kickoff_utc": (live_data or {}).get("kickoff_utc", ""),
                "venue"     : live_data.get("venue", "") if live_data else "",
                "referee"   : live_data.get("referee", "") if live_data else "",
            }

            prior = dc_pregame(home_name, away_name, active_league)
            home_theme     = get_theme_for_team(home_name)
            away_theme     = get_theme_for_team(away_name)
            home_colour    = home_theme["primary"]
            away_colour    = away_theme["primary"]
            home_formation = get_formation_for_team(home_name)
            away_formation = get_formation_for_team(away_name)

            if status not in ("Not Started", "Unknown", ""):
                safe_min = int(minute) if minute else 0
                posterior = nn_live(
                    home_name, away_name, active_league,
                    safe_min, h_score, a_score, status=status,
                )

        # Always try football-data.org — works for FINISHED matches
        # Returns 400 for live/upcoming, so errors are expected during games
        if not live_data:
            live_data = get_live_match_data(match_id)
            if live_data and not fd_home:
                fd_home   = live_data.get("home_team", "")
                fd_away   = live_data.get("away_team", "")
                home_name = fd_home or home_name
                away_name = fd_away or away_name

        # For finished games: football-data.org is authoritative
        if live_data and live_data.get("status") == "Finished":
            h_score = live_data.get("h_score", 0) or 0
            a_score = live_data.get("a_score", 0) or 0
            status  = "Finished"
            minute  = 90
            # Override fm result with definitive football-data.org data
            featured["h_score"] = h_score
            featured["a_score"] = a_score
            featured["status"]  = status
            featured["minute"]  = minute

        # Lineup from predictions DB (has cached lineup from match day)
        # Fall back to FotMob if available, then DEFAULT_SQUADS
        if not home_players and fotmob_id and fotmob_available():
            fotmob_lineup_post = get_lineup(
                fotmob_id, featured.get("kickoff_utc")
            )
            if fotmob_lineup_post and fotmob_lineup_post.get("home_players"):
                home_formation = fotmob_lineup_post["home_formation"]
                away_formation = fotmob_lineup_post["away_formation"]
                home_players   = fotmob_lineup_post["home_players"]
                away_players   = fotmob_lineup_post["away_players"]
                featured["home_name"] = home_name
                featured["away_name"] = away_name

        # Also compute lineup-adjusted odds if we have lineups
        adjustment = lineup_adjustment_view(
            match_id, stored_predictions, home_name, away_name,
            home_players, away_players, priors_db, active_league)
        lineup_prior_post = adjustment["prior"]
        if adjustment["origin"] == "logged":
            adj_lam, adj_mu = adjustment["lam"], adjustment["mu"]
            absent_home, absent_away = adjustment["absent_home"], adjustment["absent_away"]

        # Pitch SVG — always generate when we have team names
        # home_players/away_players may be None for historical matches
        # (pitch shows formation dots without player names)
        if featured and home_name not in ("Unknown Home", "", None):
            # Colours must be set before pitch generation
            home_colour    = home_colour or get_theme_for_team(home_name)["primary"]
            away_colour    = away_colour or get_theme_for_team(away_name)["primary"]
            home_formation = home_formation or get_formation_for_team(home_name)
            away_formation = away_formation or get_formation_for_team(away_name)

            pitch_svg = generate_pitch_svg_horizontal(
                home_formation=home_formation,
                away_formation=away_formation,
                home_color=home_colour,
                away_color=away_colour,
                home_team=home_name,
                away_team=away_name,
                league=active_ctx_key,
                player_hrefs=pitch_hrefs(lineup_links),
                home_players=home_players,
                away_players=away_players,
                home_crest_url=get_crest_proxy_url(home_name),
                away_crest_url=get_crest_proxy_url(away_name),
                h_score=h_score, a_score=a_score, status=status,
            )

            safe_minute_int = 0
            try:
                safe_minute_int = int(str(minute).replace("'","").strip())
            except (ValueError, TypeError):
                pass
            try:
                safe_minute = int(str(minute).replace("'","").strip())
            except (ValueError, TypeError):
                pass

            if status not in ("Not Started","","") and safe_minute > 0:
                posterior = nn_live(home_name, away_name, active_league,
                                    safe_minute, h_score, a_score,
                                    status=status)

            # Scoreline probability matrix (always shown -- pre-game prediction)
            matrix_svg = build_scoreline_svg(
                home_name=home_name, away_name=away_name,
                league=active_league, priors_db=priors_db,
                home_colour=home_colour, away_colour=away_colour,
                max_goals=4, cell_size=38,
            )

            # Win probability timeline
            timeline_svg = ""
            if status in ("Finished", "FT") and (h_score + a_score) > 0:
                try:
                    timeline_svg = build_match_timeline_svg(
                        home_name=home_name,
                        away_name=away_name,
                        league=active_league,
                        h_score=h_score,
                        a_score=a_score,
                        home_colour=home_colour,
                        away_colour=away_colour,
                        dc_lookup=dc_lookup,
                        nn_model=nn_model,
                        nn_scaler=nn_scaler,
                        nn_T=nn_T,
                    )
                except Exception as e:
                    print(f"[match] timeline_svg error: {e}")
                    timeline_svg = ""

    # Team ratings for the right panel
    home_alpha = home_beta = away_alpha = away_beta = None
    home_xg_proj = away_xg_proj = 0.0
    league_gamma = league_rho = None
    home_alpha_estimated = away_alpha_estimated = False

    if featured and priors_db:
        league_data = priors_db.get(active_league, {})
        teams = league_data.get("teams", {})
        meta  = league_data.get("meta", {})
        hk = TEAM_NAME_ALIASES.get(home_name if featured else "", "")
        ak = TEAM_NAME_ALIASES.get(away_name if featured else "", "")
        if not hk: hk = home_name if featured else ""
        if not ak: ak = away_name if featured else ""

        # Bottom-quartile fallback for promoted/cup sides not in priors
        all_alpha = [v["alpha"] for v in teams.values()]
        all_beta  = [v["beta"]  for v in teams.values()]
        q25_alpha = float(np.percentile(all_alpha, 25))
        q75_beta  = float(np.percentile(all_beta,  75))

        h_params = teams.get(hk)
        a_params = teams.get(ak)

        if h_params:
            home_alpha = h_params.get("alpha")
            home_beta  = h_params.get("beta")
        else:
            home_alpha = q25_alpha
            home_beta  = q75_beta
            home_alpha_estimated = True

        if a_params:
            away_alpha = a_params.get("alpha")
            away_beta  = a_params.get("beta")
        else:
            away_alpha = q25_alpha
            away_beta  = q75_beta
            away_alpha_estimated = True

        if home_alpha and away_beta:
            gamma = get_effective_gamma(meta.get("gamma_home_advantage", 1.25))
            home_xg_proj = round(home_alpha * away_beta * gamma, 2)
        if away_alpha and home_beta:
            away_xg_proj = round(away_alpha * home_beta, 2)
        league_gamma = meta.get("gamma_home_advantage")
        league_rho   = meta.get("rho_draw_correction")

    # Fixture strip — source depends on league
    fixtures = []
    if active_ctx_key == "pl":
        try:
            fixtures = get_upcoming_fixtures(max_fixtures=10)
        except Exception:
            pass
    elif active_ctx_key in ("laliga", "bundesliga", "seriea"):
        # Dated fixtures include live games that no longer appear as scheduled.
        today = datetime.now(EAT).date()
        weekend_start = (
            today + timedelta(days=5 - today.weekday())
            if today.weekday() < 5
            else today - timedelta(days=today.weekday() - 5)
        )
        weekend_end = weekend_start + timedelta(days=1)
        try:
            dated_fixtures = get_fixtures_by_date_fd(
                active_comp,
                date_from=today.isoformat(),
                date_to=weekend_end.isoformat(),
            )
            for fixture in dated_fixtures:
                fixture_date = datetime.fromisoformat(fixture["local_date"]).date()
                if fixture_date != today and not weekend_start <= fixture_date <= weekend_end:
                    continue
                status = fixture["status"]
                if fixture["home_score"] is not None and fixture["away_score"] is not None:
                    label = (
                        f"🔴 {fixture['home_score']}-{fixture['away_score']}"
                        if status == "In Play"
                        else f"HT {fixture['home_score']}-{fixture['away_score']}"
                        if status == "Half Time"
                        else f"FT {fixture['home_score']}-{fixture['away_score']}"
                        if status == "Finished"
                        else fixture["kickoff_eat"]
                    )
                else:
                    label = fixture["kickoff_eat"]
                fixtures.append({
                    "match_id": fixture["match_id"],
                    "home": fixture["home"],
                    "away": fixture["away"],
                    "kickoff_eat": label,
                })
        except Exception as e:
            print(f"[match] {active_name} date-range fixture error: {e}")
    else:
        # Non-PL: BBS primary, FotMob fallback, fd.org last resort
        # BBS: get today's matches + upcoming
        try:
            if bbs_ok():
                # Get today's matches with live scores + upcoming fixtures
                # Use today matches for status, upcoming for future games
                # Merge them deduplicating by bbs_id
                seen_ids = set()

                today = bbs_get_today_matches(active_ctx_key)
                for m in today:
                    bid = m.get("bbs_id", "")
                    if bid in seen_ids:
                        continue
                    seen_ids.add(bid)
                    if m.get("is_live"):
                        sc = f"🔴 {m['h_score']}-{m['a_score']}"
                    elif m.get("is_finished"):
                        sc = f"FT {m['h_score']}-{m['a_score']}"
                    else:
                        sc = m.get("kickoff_eat", "Today")
                    fixtures.append({
                        "match_id"   : f"bbs_{bid}",
                        "home"       : m["home"],
                        "away"       : m["away"],
                        "kickoff_eat": sc,
                    })

                upcoming = bbs_get_upcoming_fixtures(active_ctx_key, max_fixtures=10)
                for m in upcoming:
                    bid = m.get("bbs_id", "")
                    if bid in seen_ids:
                        continue
                    seen_ids.add(bid)
                    fixtures.append({
                        "match_id"   : f"bbs_{bid}",
                        "home"       : m["home"],
                        "away"       : m["away"],
                        "kickoff_eat": m["kickoff_eat"],
                    })
        except Exception as e:
            print(f"[match] BBS fixture strip error: {e}")

        # FotMob — only run if BBS returned nothing
        if not fixtures:
            try:
                today_str = datetime.now(EAT).strftime("%Y%m%d")
                failed_key = f"matches_{today_str}_failed"
                failed_ts  = f"matches_{today_str}_failed_ts"
                fail_time  = _lineup_cache.get(failed_ts, 0)
                if _lineup_cache.get(failed_key) and (time.time() - fail_time) > 300:
                    _lineup_cache.pop(failed_key, None)
                    _lineup_cache.pop(failed_ts, None)
                    print(f"[match] FotMob backoff expired — retrying")
                _refresh_date_cache_if_stale(today_str)
                cache_key = f"matches_{today_str}"
                date_data = _lineup_cache.get(cache_key, {})
                filters = LEAGUE_FILTERS.get(active_ctx_key, [])
                for lg in date_data.get("data", {}).get("leagues", []):
                    lg_name = lg.get("name", "").lower()
                    if any(f in lg_name for f in filters):
                        for m in lg.get("matches", []):
                            st      = m.get("status", {}) or {}
                            score   = st.get("scoreStr", "")
                            is_fin  = st.get("finished", False)
                            is_live = st.get("ongoing",  False)
                            utc_raw = st.get("utcTime", "")
                            kickoff_display = ""
                            if utc_raw:
                                try:
                                    ko = datetime.fromisoformat(
                                        utc_raw.replace("Z", "+00:00")
                                    ).astimezone(EAT)
                                    kickoff_display = ko.strftime("%H:%M EAT")
                                except Exception:
                                    kickoff_display = utc_raw[:5]
                            label = (f"FT {score}" if is_fin
                                     else f"🔴 {score}" if is_live
                                     else kickoff_display or "Today")
                            fixtures.append({
                                "match_id"   : f"fm_{m.get('id','')}",
                                "home"       : m.get("home", {}).get("name", ""),
                                "away"       : m.get("away", {}).get("name", ""),
                                "kickoff_eat": label,
                            })
                        break
            except Exception as e:
                print(f"[match] fixture strip FotMob error: {e}")

        # FotMob empty (still 429) — fall back to fd.org PD finished cache
        if not fixtures:
            try:
                fd_cache = _populate_finished_cache(active_comp)
                # Take the last 10 finished matches — most recent first
                recent = list(fd_cache.values())[-10:]
                recent.reverse()
                for m in recent:
                    h  = m.get("home_team", "") or m.get("home", "")
                    a  = m.get("away_team", "") or m.get("away", "")
                    hg = m.get("h_score",   m.get("home_score", ""))
                    ag = m.get("a_score",   m.get("away_score", ""))
                    score_str = f"{hg}-{ag}" if hg != "" else ""
                    fixtures.append({
                        "match_id"   : str(m.get("fd_id", m.get("fixture_id", ""))),
                        "home"       : h,
                        "away"       : a,
                        "kickoff_eat": f"FT {score_str}" if score_str else "Finished",
                    })
            except Exception as e:
                print(f"[match] fixture strip fd.org fallback error: {e}")

    # Include completed predictions in the same strip as live and upcoming
    # fixtures, so a result recorded in history is immediately navigable here.
    recent_results = []
    if active_ctx_key != "laliga":
        try:
            now_utc = datetime.now(timezone.utc)
            season = now_utc.year if now_utc.month >= 8 else now_utc.year - 1
            league_predictions = [
                p for p in get_all_predictions(season)
                if p.get("league", "pl") == active_ctx_key
                and p.get("actual_result")
                and p.get("actual_hg") is not None
                and p.get("actual_ag") is not None
            ]
            seen_teams = {
                (str(f.get("home", "")).casefold(), str(f.get("away", "")).casefold())
                for f in fixtures
            }
            for p in league_predictions:
                teams = (
                    str(p.get("home_team", "")).casefold(),
                    str(p.get("away_team", "")).casefold(),
                )
                if teams in seen_teams:
                    continue
                seen_teams.add(teams)
                recent_results.append({
                    "match_id": p["match_id"],
                    "home": p["home_team"],
                    "away": p["away_team"],
                    "kickoff_eat": f"FT {p['actual_hg']}-{p['actual_ag']}",
                })
                if len(recent_results) == 10:
                    break
        except Exception as e:
            print(f"[match] completed prediction lookup error: {e}")
        fixtures = recent_results + fixtures

    vote_match_id = None
    pregame_pick_correct = (
        bool(recorded_prediction["pre_correct"])
        if recorded_prediction
        and recorded_prediction.get("pre_correct") is not None
        else None
    )
    displayed_home = str(featured.get("home_name", ""))
    displayed_away = str(featured.get("away_name", ""))
    if displayed_home and displayed_away and active_ctx_key in (
        "pl", "laliga", "bundesliga", "seriea"
    ):
        vote_match_id = _find_open_vote_match_id(
            stored_predictions,
            match_id,
            active_ctx_key,
            displayed_home,
            displayed_away,
            datetime.now(timezone.utc),
        )

    match_centre_ctx = match_centre_view(featured, active_ctx_key)
    ctx = {
        "match_centre": match_centre_ctx,
        "request"          : request,
        "current_league"   : active_name,
        **league_ctx(active_ctx_key),
        "featured"         : featured,
        "prior"            : prior,
        "pregame_pick_correct": pregame_pick_correct,
        "vote_match_id"    : vote_match_id,
        "posterior"        : posterior,
        "pitch_svg"        : pitch_svg,
        "lineup_source"    : lineup_source,
        "lineup_links"     : lineup_links,
        "timeline_svg"     : timeline_svg,
        "matrix_svg"       : matrix_svg,
        "fixtures"         : fixtures,
        "home_colour"      : home_colour,
        "away_colour"      : away_colour,
        "home_formation"   : home_formation,
        "away_formation"   : away_formation,
        "home_alpha"              : home_alpha,
        "home_beta"               : home_beta,
        "away_alpha"              : away_alpha,
        "away_beta"               : away_beta,
        "home_xg_proj"            : home_xg_proj,
        "away_xg_proj"            : away_xg_proj,
        "league_gamma"            : league_gamma,
        "league_rho"              : league_rho,
        "home_alpha_estimated"    : home_alpha_estimated,
        "away_alpha_estimated"    : away_alpha_estimated,
        "fotmob_available"        : fotmob_available(),
        "lineup_prior"            : lineup_prior or lineup_prior_post,
        "adj_origin"              : (adjustment or {}).get("origin"),
        "adj_logged_eat"          : _eat_clock((adjustment or {}).get("logged_at")),
        "adj_source"              : (adjustment or {}).get("source"),
        "adj_lam"                 : adj_lam,
        "adj_mu"                  : adj_mu,
        "absent_home"             : absent_home,
        "absent_away"             : absent_away,
        "home_team_id"            : _CREST_IDS.get(home_name if featured else "", 0),
        "away_team_id"            : _CREST_IDS.get(away_name if featured else "", 0),
        "home_crest_url"          : (
            get_crest_proxy_url(featured.get("home_name", "")) if featured else ""
        ),
        "away_crest_url"          : (
            get_crest_proxy_url(featured.get("away_name", "")) if featured else ""
        ),
    }
    if active_ctx_key != "pl":
        print(f"[match] {active_name} match_id={match_id} featured={bool(featured)} "
              f"home={featured.get('home_name','') if featured else ''} "
              f"away={featured.get('away_name','') if featured else ''} "
              f"prior={prior} pitch={bool(pitch_svg)} matrix={bool(matrix_svg)} "
              f"fixtures={len(fixtures)} home_alpha={home_alpha}")

    return templates.TemplateResponse(request=request, name="match.html", context=ctx)


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)