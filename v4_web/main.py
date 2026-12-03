"""
main.py  —  V4.2 Quant Terminal
=================================
FastAPI app for the league football win-probability dashboard.

Architecture (confirmed by Phase 3 validation):
  PRE-GAME  ->  Dixon-Coles bivariate Poisson (v4_priors.json)
                draw_propensity = 0.10
  LIVE      ->  Neural net (football_v5.pth) once minute > 0
                Score + time features dominate mid-match

Data sources:
  Fixtures / scores  ->  football-data.org free tier (X-Auth-Token)
  Upcoming fixtures  ->  FPL API (no key, free, EAT timezone)

Run:  uvicorn main:app --reload --port 8000
"""

# ── Standard library ──────────────────────────────────────────────────────────
import concurrent.futures
import json
import pickle
import re
import sys
import time
import urllib.request as _urllib_req
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote, urlsplit
from config import get_env

_PROCESS_START = time.perf_counter()

# ── Third-party ───────────────────────────────────────────────────────────────
import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from scipy.stats import poisson
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import Response as _Response

_THIRD_PARTY_IMPORTS_READY = time.perf_counter()

# ── Project root ──────────────────────────────────────────────────────────────
ROOT = Path(__file__).resolve().parent
sys.path.append(str(ROOT.parent))

# ── Local modules — data sources ──────────────────────────────────────────────
from bbs import (
    get_match_detail as bbs_get_match_detail,
    get_today_matches as bbs_get_today_matches,
    get_upcoming_fixtures as bbs_get_upcoming_fixtures,
    has_key as bbs_ok,
)
from football_co_uk import get_team_results_historical, get_pl_standings_historical
from footballdata import (
    get_live_match_data,
    get_last_completed_pl_match,
    get_finished_match,
    find_finished_match_by_teams,
    get_upcoming_fixtures_fd,
    get_fixtures_by_date_fd,
    get_competition_teams_fd,
    get_team_details_fd,
    get_team_matches_fd,
    get_competition_standings_fd,
    _populate_finished_cache,
    PL_CODE,
    PD_CODE,
)
from fotmob import (
    get_lineup,
    get_live_xg,
    get_fotmob_match_id,
    get_match_status_from_date_cache,
    fotmob_to_fpl_team_name,
    has_key as fotmob_available,
    _lineup_cache,
    _refresh_date_cache_if_stale,
)
from fpl import (
    get_upcoming_fixtures,
    get_team_map,
    warm_cache as fpl_warm,
    _cache as fpl_cache,
    _CACHE_TTLS,
)
from lineup_adjustment import compute_lineup_adjusted_odds, get_absent_key_players
from prediction_job import run_prediction_job_sync
from predictions import (
    get_all_predictions,
    get_accuracy_stats,
    predicted_outcome,
    find_pregame_prediction,
    prediction_correct_for_score,
)
from scoreline_matrix import build_scoreline_svg
from simulate import simulate_cl_tournament, simulate_pl_season
from teamdata import (
    get_team_profile,
    get_team_season_results,
    get_next_fixture,
    get_last_n_results,
    get_standings,
    _flag_img,
)
from thesportsdb import search_player, get_career_history
from timeline import build_match_timeline_svg
from utils import (
    generate_pitch_svg_horizontal,
    generate_pitch_svg_vertical,
    get_theme_for_team,
    get_formation_for_team,
    get_squad_for_team,
    get_crest_url,
    get_crest_proxy_url,
    _CREST_IDS,
    _KITS_PUBLIC,
    TEAM_MANAGERS,
)
from v4_backend.feature_builder import DCStrengthLookup, TEAM_NAME_ALIASES
from routes.match import router as match_router, setup as match_setup, dc_pregame, get_effective_gamma
from routes.nba import router as nba_router, nba_setup
from nba_model import nba_model
from constants import EAT, DRAW_PROPENSITY, LEAGUE_FILTERS, LEAGUE_MAP, MATCH_LEAGUES
from football_player_stats import get_player_season_stats
from security import (
    RateLimiter, allowed_hosts, client_ip, content_security_policy, is_local_operator,
    origin_ok, rate_bucket, require_admin,
)
from monitoring import readiness_report, sqlite_probe
from database_migrations import NBA_MIGRATIONS, apply_migrations
from performance import record_request_timing
from model_contract import validate_football_contract

_PROJECT_IMPORTS_READY = time.perf_counter()

# ── Constants ─────────────────────────────────────────────────────────────────
# DRAW_PROPENSITY, EAT, LEAGUE_FILTERS, LEAGUE_MAP imported from constants.py
LEAGUE_KEY = "ENG-Premier League"   # default league for backward compat

# ── Paths ─────────────────────────────────────────────────────────────────────
_ARTIFACT_LOOKUP_START = time.perf_counter()
_FOOTBALL_MODEL_DIR = (
    ROOT.parent / "v4_backend" / "notebooks" / "v4_backend" / "models"
)
PRIORS_PATH = Path(get_env(
    "FOOTBALL_PRIORS_PATH",
    ROOT.parent / "v4_backend" / "v4_priors.json",
))
MODEL_PATH = Path(get_env(
    "FOOTBALL_MODEL_PATH", _FOOTBALL_MODEL_DIR / "football_v5.npz"
))
SCALER_PATH = Path(get_env(
    "FOOTBALL_SCALER_PATH", _FOOTBALL_MODEL_DIR / "scaler_v5.pkl"
))
_ARTIFACTS_RESOLVED_AT = time.perf_counter()

# ── Load DC priors ─────────────────────────────────────────────────────────────
if PRIORS_PATH.is_file():
    with open(PRIORS_PATH) as f:
        priors_db = json.load(f)
    dc_lookup = DCStrengthLookup(PRIORS_PATH)
else:
    priors_db = {}
    dc_lookup = None
    print("WARNING: v4_priors.json not found")

# ── Load neural net ────────────────────────────────────────────────────────────
# Served with NumPy (plan Phase 8, P2); weights exported from football_v5.pth
# by scripts/export_numpy_weights.py. PyTorch is not imported by the app.
from nn_numpy import NumpyMLP

nn_model, nn_scaler, nn_T = None, None, 1.0
if MODEL_PATH.is_file() and SCALER_PATH.is_file():
    nn_model = NumpyMLP.load(MODEL_PATH)
    nn_T = float(nn_model.meta.get("temperature", 1.0))
    with open(SCALER_PATH, "rb") as f:
        nn_scaler = pickle.load(f)
    validate_football_contract({
        "feature_cols": nn_model.meta["feature_cols"],
        "arch": nn_model.meta["arch"],
        "model_state": {"fc1.weight": nn_model.layers[0][1]},
    }, nn_scaler)
    print(f"Loaded {MODEL_PATH.name}  T={nn_T:.3f}")
else:
    print(f"WARNING: {MODEL_PATH.name} or scaler not found")

_BOOTSTRAP_COMPLETE = time.perf_counter()
print(
    "[startup] module timing: "
    f"third-party imports={_THIRD_PARTY_IMPORTS_READY - _PROCESS_START:.2f}s, "
    f"project imports={_PROJECT_IMPORTS_READY - _THIRD_PARTY_IMPORTS_READY:.2f}s, "
    f"artifact lookup={_ARTIFACTS_RESOLVED_AT - _ARTIFACT_LOOKUP_START:.3f}s, "
    f"artifact loading={_BOOTSTRAP_COMPLETE - _ARTIFACTS_RESOLVED_AT:.2f}s, "
    f"total module bootstrap={_BOOTSTRAP_COMPLETE - _PROCESS_START:.2f}s"
)

import asyncio
from contextlib import asynccontextmanager
from prediction_job import schedule_prediction_job
from fan_votes import (
    cast_vote,
    configured_retention_days,
    get_vote_summary,
    init_fan_votes,
)
from feature_provenance import capture_failure_counts
from db_paths import nba_db_path

NBA_PREDICTIONS_DB = nba_db_path()  # override with NBA_PREDICTIONS_DB_PATH
from predictions import (DB_PATH as FOOTBALL_PREDICTIONS_DB, init_db,
                         log_pre_lineup, log_post_lineup,
                         log_result, get_all_predictions,
                         save_match_snapshot, get_match_snapshot,
                         adjusted_logged_before_kickoff)

_nba_db = None

KEEP_WARM_SECONDS = 600


def _internal_request(path: str = "/", query: bytes = b"") -> Request:
    """A minimal local request for rendering pages off the request path."""
    return Request({
        "type": "http", "method": "GET", "path": path, "query_string": query,
        "headers": [(b"host", b"127.0.0.1")], "scheme": "http",
        "server": ("127.0.0.1", 8000), "client": ("127.0.0.1", 0),
        "app": app, "root_path": "",
    })


def warm_page_caches() -> float:
    """Render the provider-heavy pages once so their caches are filled.

    The home page needs ~18 football-data.org calls when cold (about 22 s,
    partly waiting out the 10 requests/minute limit). Doing this here means
    no visitor pays for it (plan P1). Returns the seconds spent.
    """
    started = time.perf_counter()
    try:
        hub(_internal_request())
    except Exception as exc:
        print(f"[keep-warm] home page warm failed: {exc}")
    try:
        from bbs import get_today_matches as _bbs_today, get_upcoming_fixtures as _bbs_upcoming
        _bbs_today("laliga")
        _bbs_upcoming("laliga", max_fixtures=50)
    except Exception as exc:
        print(f"[keep-warm] La Liga warm failed: {exc}")
    try:
        from nba_api_client import get_today_scoreboard, get_tomorrow_scoreboard
        get_today_scoreboard()
        get_tomorrow_scoreboard()
    except Exception as exc:
        print(f"[keep-warm] NBA scoreboard warm failed: {exc}")
    return time.perf_counter() - started


async def keep_warm_loop() -> None:
    """Warm the page caches at startup, then keep them warm (plan P1)."""
    await asyncio.sleep(5)
    while True:
        spent = await asyncio.to_thread(warm_page_caches)
        if spent > 2:
            print(f"[keep-warm] caches refreshed in {spent:.1f}s")
        await asyncio.sleep(KEEP_WARM_SECONDS)


XG_REFRESH_SECONDS = 6 * 60 * 60


def refresh_xg() -> tuple[int, int]:
    """Archive the last few days' finished league matches from ESPN and
    score any new ones with the Melios Dira xG model (player page plan F4)."""
    import football_xg

    archived = football_xg.refresh_recent()
    scored = football_xg.update()
    # Build each league's current season for the team pages now, so the
    # first visitor does not wait for it (team page plan T4).
    import team_season
    from espn_summary_archive import season_of
    current = season_of(datetime.now(timezone.utc).isoformat())
    for slug in football_xg.SLUGS:
        team_season.league_season(slug, current)
    return archived, scored


async def xg_loop() -> None:
    await asyncio.sleep(90)
    while True:
        try:
            archived, scored = await asyncio.to_thread(refresh_xg)
            if archived or scored:
                print(f"[xg] archived {archived} new matches, scored {scored}")
        except Exception as exc:
            print(f"[xg] refresh failed: {exc!r}")
        await asyncio.sleep(XG_REFRESH_SECONDS)


@asynccontextmanager
async def lifespan(app):
    """Initialize critical state, then run cache warming and jobs in background."""
    global _nba_db
    startup_started = time.perf_counter()
    phase_started = startup_started
    init_db()
    init_fan_votes(FOOTBALL_PREDICTIONS_DB, configured_retention_days())
    print(
        "[startup] football database initialized in "
        f"{time.perf_counter() - phase_started:.2f}s"
    )

    if priors_db:
        phase_started = time.perf_counter()
        try:
            from model_updates import refresh_football_ratings
            refresh_football_ratings(FOOTBALL_PREDICTIONS_DB, priors_db)
        except Exception:
            print("[startup] Football rating evaluation failed")
            import traceback
            traceback.print_exc()
        finally:
            print(
                "[startup] football rating restore/evaluation completed in "
                f"{time.perf_counter() - phase_started:.2f}s"
            )

    phase_started = time.perf_counter()
    match_setup(
        priors_db, nn_model, nn_scaler, nn_T, dc_lookup,
        templates, TEAM_NAME_ALIASES, LEAGUE_KEY, LEAGUE_CONTEXTS,
    )
    print(
        "[startup] football routes initialized in "
        f"{time.perf_counter() - phase_started:.2f}s"
    )

    phase_started = time.perf_counter()
    nba_model.setup()
    print(
        "[startup] NBA model setup completed in "
        f"{time.perf_counter() - phase_started:.2f}s"
    )

    phase_started = time.perf_counter()
    # Shared predictions DB — create table if it doesn't exist yet
    try:
        import sqlite3
        _nba_db = sqlite3.connect(str(NBA_PREDICTIONS_DB), check_same_thread=False)
        _nba_db.execute("""
            CREATE TABLE IF NOT EXISTS predictions (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                league        TEXT    NOT NULL DEFAULT 'football',
                game_id       TEXT,
                home_team     TEXT,
                away_team     TEXT,
                home_team_id  INTEGER,
                away_team_id  INTEGER,
                conference    TEXT,
                game_time_utc TEXT,
                model_version TEXT NOT NULL DEFAULT 'nba-elo-static-v0',
                pregame_logged_at TEXT,
                home_win_prob REAL,
                away_win_prob REAL,
                home_score    INTEGER,
                away_score    INTEGER,
                correct       INTEGER,
                brier         REAL,
                created_at    TEXT    DEFAULT (datetime('now'))
            )
        """)
        for column, definition in (
            ("game_time_utc", "TEXT"),
            ("model_version", "TEXT NOT NULL DEFAULT 'nba-elo-static-v0'"),
            ("pregame_logged_at", "TEXT"),
            ("game_time_original_utc", "TEXT"),
            ("game_time_source", "TEXT"),
            ("game_time_source_url", "TEXT"),
            ("game_time_evidence_at", "TEXT"),
            ("game_competition_type", "TEXT"),
            ("game_provenance_status", "TEXT"),
            ("pregame_provenance_status", "TEXT"),
            ("pregame_evidence_source", "TEXT"),
            ("pregame_evidence_at", "TEXT"),
        ):
            try:
                _nba_db.execute(
                    f"ALTER TABLE predictions ADD COLUMN {column} {definition}"
                )
            except sqlite3.OperationalError as exc:
                if "duplicate column name" not in str(exc).lower():
                    raise
        _nba_db.execute("CREATE INDEX IF NOT EXISTS idx_pred_league ON predictions(league)")
        _nba_db.execute("CREATE INDEX IF NOT EXISTS idx_pred_game   ON predictions(game_id)")
        apply_migrations(_nba_db, NBA_MIGRATIONS)
        _nba_db.commit()
        print("[startup] predictions.db ready")
    except Exception as e:
        print(f"[startup] predictions.db error: {e}")
        _nba_db = None
    nba_setup(nba_model, _nba_db)
    print(f"[startup] NBA model loaded: {nba_model.loaded}  "
          f"(AUC={nba_model.info().get('roc_auc','—')}  "
          f"Elo teams={nba_model.info().get('n_teams_elo','—')})")
    print(
        "[startup] NBA database and Elo setup completed in "
        f"{time.perf_counter() - phase_started:.2f}s"
    )

    async def warm_and_schedule_jobs():
        warm_started = time.perf_counter()
        try:
            await asyncio.to_thread(fpl_warm)
            print(
                "[startup] FPL cache warmed in "
                f"{time.perf_counter() - warm_started:.2f}s"
            )
        except Exception:
            print("[startup] FPL cache warm failed")
            import traceback
            traceback.print_exc()

        if get_env("PREDICTION_JOB_ENABLED", "1") == "0":
            # A second local copy (testing, audits) must not log predictions.
            print("[startup] Prediction job disabled (PREDICTION_JOB_ENABLED=0)")
        elif priors_db:
            print("[startup] Prediction logging job scheduled (every 30 min)")
            await schedule_prediction_job(
                priors_db, LEAGUE_KEY, interval_minutes=30
            )
        else:
            print("[startup] No priors loaded — prediction job skipped")

    background_task = asyncio.create_task(
        warm_and_schedule_jobs(), name="startup-background-jobs"
    )
    app.state.startup_background_task = background_task

    # Server-side live feature capture (plan WS4). Disable with
    # LIVE_CAPTURE_ENABLED=0 (for example when running a second local copy).
    capture_tasks = []
    if get_env("LIVE_CAPTURE_ENABLED", "1") != "0":
        from live_capture import (
            FOOTBALL_POLL_SECONDS, NBA_POLL_SECONDS, capture_loop,
        )
        capture_tasks = [
            asyncio.create_task(
                capture_loop("football_live", FOOTBALL_POLL_SECONDS),
                name="football-live-capture",
            ),
            asyncio.create_task(
                capture_loop("nba_live", NBA_POLL_SECONDS),
                name="nba-live-capture",
            ),
        ]
        print("[startup] Live feature capture scheduled (football 150 s, NBA 180 s)")
    if get_env("KEEP_WARM_ENABLED", "1") != "0":
        capture_tasks.append(asyncio.create_task(keep_warm_loop(), name="keep-warm"))
        print(f"[startup] Keep-warm loop scheduled (every {KEEP_WARM_SECONDS} s)")
    if get_env("XG_JOB_ENABLED", "1") != "0":
        capture_tasks.append(asyncio.create_task(xg_loop(), name="xg-refresh"))
        print("[startup] xG refresh scheduled (every 6 h)")
    print(
        "[startup] application ready in "
        f"{time.perf_counter() - startup_started:.2f}s"
    )

    try:
        yield
    finally:
        background_task.cancel()
        for task in capture_tasks:
            task.cancel()
        await asyncio.gather(background_task, *capture_tasks, return_exceptions=True)
        # SQLite handles its own flush.

from fastapi.staticfiles import StaticFiles

app = FastAPI(title="Melios Dira Odds", lifespan=lifespan)
app.state.metrics = {
    "started_at": datetime.now(timezone.utc).isoformat(),
    "requests": 0,
    "errors": 0,
    "duration_ms_total": 0.0,
    "duration_ms_max": 0.0,
    "slow_requests": 0,
    "status_counts": {},
    # Plan S2: rate-limited requests by bucket, rejected cross-site POSTs,
    # and Content-Security-Policy violation reports by directive and host.
    "security": {"rate_limited": {}, "origin_rejected": 0, "csp_reports": {}},
}
_rate_limiter = RateLimiter()
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.include_router(match_router)
app.include_router(nba_router, prefix="/nba")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
templates = Jinja2Templates(directory=ROOT / "templates")
from club_locations import LALIGA_CLUBS, PL_CLUBS, current_clubs, current_season_label
templates.env.globals["current_season_label"] = current_season_label
templates.env.globals["public_base_url"] = get_env(
    "PUBLIC_BASE_URL", "https://melios-dira-odds.onrender.com"
).rstrip("/")


@app.middleware("http")
async def log_slow_requests(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - started
    if elapsed >= 1.0:
        print(
            f"[request] {request.method} {request.url.path} "
            f"completed in {elapsed:.2f}s"
        )
    return response


@app.middleware("http")
async def request_guard(request: Request, call_next):
    """Per-client rate limits and same-origin POSTs (plan S2)."""
    security_stats = request.app.state.metrics["security"]
    path, method = request.url.path, request.method
    bucket = rate_bucket(method, path)
    if (bucket and get_env("RATE_LIMITS_ENABLED", "1") != "0"
            and not is_local_operator(request)):
        name, limit, window = bucket
        wait = _rate_limiter.check(name, client_ip(request), limit, window)
        if wait:
            security_stats["rate_limited"][name] = security_stats["rate_limited"].get(name, 0) + 1
            headers = {"Retry-After": str(wait), "Cache-Control": "no-store"}
            if name in ("page",):
                return _Response("Too many requests. Please wait a moment and try again.",
                                 status_code=429, media_type="text/plain", headers=headers)
            return JSONResponse({"error": "rate_limited", "retry_after": wait},
                                status_code=429, headers=headers)
    if (method in ("POST", "PUT", "PATCH", "DELETE") and path != "/csp-report"
            and not origin_ok(request, allowed_hosts())):
        security_stats["origin_rejected"] += 1
        return JSONResponse({"error": "cross_site_request"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    # Report-only while violations are reviewed; enforce after (plan S2).
    response.headers.setdefault("Content-Security-Policy-Report-Only", content_security_policy())
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    if request.url.path.startswith(("/api/", "/admin/")):
        response.headers.setdefault("Cache-Control", "no-store")
    elif request.url.path.startswith("/static/vendor/"):
        # Self-hosted fonts and icons change only when the vendor scripts run.
        response.headers.setdefault("Cache-Control", "public, max-age=2592000")
    elif request.url.path.startswith("/static/"):
        response.headers.setdefault("Cache-Control", "public, max-age=86400")
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )
    return response


@app.middleware("http")
async def collect_request_metrics(request: Request, call_next):
    metrics = request.app.state.metrics
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        metrics["errors"] += 1
        raise
    finally:
        metrics["requests"] += 1
        record_request_timing(metrics, time.perf_counter() - started)
    status = str(response.status_code)
    metrics["status_counts"][status] = (
        metrics["status_counts"].get(status, 0) + 1
    )
    return response


def _readiness():
    report = readiness_report(
        football_model_loaded=nn_model is not None,
        nba_model_loaded=nba_model.loaded,
        football_db_ready=sqlite_probe(FOOTBALL_PREDICTIONS_DB),
        nba_db_ready=_nba_db is not None and sqlite_probe(NBA_PREDICTIONS_DB),
    )
    return JSONResponse(report, status_code=200 if report["ready"] else 503)


def _football_final_matchdays(season: int) -> dict[str, str]:
    """Return local-time final matchday targets for the supported leagues."""
    year = season + 1
    dates = {
        "pl": (5, 30),
        "laliga": (5, 30),
        "bundesliga": (5, 22),
        "seriea": (5, 30),
        "ligue1": (5, 29),
    }
    return {
        league: datetime(year, month, day, tzinfo=EAT).isoformat()
        for league, (month, day) in dates.items()
    }


@app.get("/health")
async def health():
    return _readiness()


@app.get("/health/live")
async def health_live():
    return JSONResponse({"status": "alive"})


@app.get("/health/ready")
async def health_ready():
    return _readiness()


@app.get("/privacy", response_class=HTMLResponse)
async def privacy_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="privacy.html",
        context={
            "request": request,
            "title": "Privacy notice",
            "topbar_title": "Privacy",
        },
    )


@app.get("/about", response_class=HTMLResponse)
async def about_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="about.html",
        context={"request": request, "title": "About", "topbar_title": "About"},
    )


@app.get("/contact", response_class=HTMLResponse)
async def contact_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="contact.html",
        context={"request": request, "title": "Contact", "topbar_title": "Contact"},
    )


@app.get("/disclaimer", response_class=HTMLResponse)
async def disclaimer_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="disclaimer.html",
        context={
            "request": request,
            "title": "Disclaimer",
            "topbar_title": "Disclaimer",
        },
    )


@app.get("/terms", response_class=HTMLResponse)
async def terms_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="terms.html",
        context={"request": request, "title": "Terms of Use", "topbar_title": "Terms"},
    )


@app.get("/data-sources", response_class=HTMLResponse)
async def data_sources_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="data_sources.html",
        context={
            "request": request,
            "title": "Data sources",
            "topbar_title": "Data sources",
        },
    )


@app.get("/accessibility", response_class=HTMLResponse)
async def accessibility_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="accessibility.html",
        context={
            "request": request,
            "title": "Accessibility",
            "topbar_title": "Accessibility",
        },
    )


@app.post("/csp-report")
async def csp_report(request: Request):
    """Count Content-Security-Policy violation reports (report-only phase)."""
    try:
        body = await request.json()
    except Exception:
        return _Response(status_code=204)
    reports = body if isinstance(body, list) else [body]
    counts = request.app.state.metrics["security"]["csp_reports"]
    for item in reports[:20]:
        if not isinstance(item, dict):
            continue
        report = item.get("csp-report") or item.get("body") or {}
        if not isinstance(report, dict):
            continue
        directive = str(report.get("effective-directive") or report.get("violated-directive")
                        or report.get("effectiveDirective") or "?").split(" ")[0][:40]
        blocked = str(report.get("blocked-uri") or report.get("blockedURL") or "?")
        source = (urlsplit(blocked).hostname or blocked)[:80]
        key = f"{directive} {source}"
        if key in counts or len(counts) < 200:
            counts[key] = counts.get(key, 0) + 1
    return _Response(status_code=204)


@app.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt():
    base_url = get_env(
        "PUBLIC_BASE_URL", "https://melios-dira-odds.onrender.com"
    ).rstrip("/")
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /admin/\n"
        "Disallow: /api/\n"
        "Disallow: /nba/api/\n"
        "Disallow: /live/\n"
        "Disallow: /nba/live/\n"
        "Disallow: /nba/curve/\n"
        "Disallow: /nba/flow/\n"
        "Disallow: /nba/lineup/\n"
        "Disallow: /crest/\n"
        "Disallow: /csp-report\n"
        "Disallow: /nba/debug\n"
        f"Sitemap: {base_url}/sitemap.xml\n"
    )


@app.get("/sitemap.xml", response_class=PlainTextResponse)
async def sitemap_xml():
    base_url = get_env(
        "PUBLIC_BASE_URL", "https://melios-dira-odds.onrender.com"
    ).rstrip("/")
    paths = (
        "/",
        "/match",
        "/teams",
        "/teams/laliga",
        "/teams/seriea",
        "/history",
        "/nba/",
        "/nba/teams",
        "/nba/history",
        "/about",
        "/contact",
        "/disclaimer",
        "/privacy",
        "/terms",
        "/data-sources",
        "/accessibility",
    )
    urls = "\n".join(
        f"  <url><loc>{base_url}{path}</loc></url>" for path in paths
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}\n"
        "</urlset>\n"
    )


@app.get("/api/fan-vote/{match_id}")
async def fan_vote_summary(match_id: str, request: Request):
    voter_id = request.query_params.get("voter_id")
    return await asyncio.to_thread(
        get_vote_summary, FOOTBALL_PREDICTIONS_DB, match_id, voter_id
    )


@app.post("/api/fan-vote/{match_id}")
async def submit_fan_vote(match_id: str, request: Request):
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Expected a JSON vote payload") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Expected a JSON vote payload")

    result = await asyncio.to_thread(
        cast_vote,
        FOOTBALL_PREDICTIONS_DB,
        match_id,
        body.get("choice"),
        body.get("voter_id"),
    )
    if result["reason"] in ("invalid_choice", "invalid_voter"):
        raise HTTPException(status_code=422, detail=result["reason"])
    if result["reason"] == "unknown_match":
        raise HTTPException(status_code=404, detail="Match not found")
    if result["reason"] in ("invalid_kickoff", "poll_closed"):
        raise HTTPException(status_code=409, detail=result["reason"])
    if result["reason"] == "already_voted":
        raise HTTPException(
            status_code=409,
            detail={"reason": "already_voted", **result},
        )
    return result


# ── League context helper ──────────────────────────────────────────
LEAGUE_CONTEXTS = {
    "pl":         {"league": "pl",         "league_code": "PL",  "league_name": "Premier League"},
    "laliga":     {"league": "laliga",     "league_code": "LL",  "league_name": "La Liga"},
    "bundesliga": {"league": "bundesliga", "league_code": "BL",  "league_name": "Bundesliga"},
    "seriea":     {"league": "seriea",     "league_code": "SA",  "league_name": "Serie A"},
    "ligue1":     {"league": "ligue1",     "league_code": "L1",  "league_name": "Ligue 1"},
}

def league_ctx(league_key: str = "pl") -> dict:
    """Returns template context dict for the given league."""
    context = LEAGUE_CONTEXTS.get(league_key, LEAGUE_CONTEXTS["pl"])
    return context


def _team_navigation(
    league_key: str, team_names: set[str] | None = None
) -> tuple[list[dict], list[dict]]:
    if league_key == "pl":
        quick_teams = [
            ("Arsenal", 57),
            ("Liverpool", 64),
            ("Manchester City", 65),
            ("Manchester United", 66),
            ("Chelsea", 61),
            ("Tottenham", 73),
        ]
        all_teams = [
            ("Aston Villa", 58),
            ("Bournemouth", 1044),
            ("Brentford", 402),
            ("Brighton", 397),
            ("Crystal Palace", 354),
            ("Everton", 62),
            ("Fulham", 63),
            ("Ipswich", 349),
            ("Leeds", 341),
            ("Newcastle United", 67),
            ("Nottingham Forest", 351),
            ("Sunderland", 71),
            ("West Ham", 563),
            ("Wolverhampton Wanderers", 76),
        ]

        def pl_item(name: str, team_id: int) -> dict:
            return {
                "name": name,
                "colour": get_theme_for_team(name).get("primary", "#64748b"),
                "href": f"/team/{team_id}",
            }

        return (
            [
                pl_item(name, team_id)
                for name, team_id in sorted(quick_teams, key=lambda team: team[0].casefold())
            ],
            [
                pl_item(name, team_id)
                for name, team_id in sorted(all_teams, key=lambda team: team[0].casefold())
            ],
        )

    league_cfg = MATCH_LEAGUES.get(league_key)
    if not league_cfg:
        return [], []
    teams = priors_db.get(league_cfg["priors"], {}).get("teams", {})
    names = team_names if team_names is not None else set(teams)
    ranked = sorted(
        ((name, teams.get(name, {})) for name in names),
        key=lambda item: (-item[1].get("alpha", 0), item[0]),
    )
    quick_names = {name for name, _ in ranked[:6]}

    def item(name: str) -> dict:
        return {
            "name": name,
            "colour": get_theme_for_team(name).get("primary", "#64748b"),
            "href": f"/league-team?league={league_key}&team={quote(name)}",
        }

    quick = [item(name) for name in sorted(quick_names, key=str.casefold)]
    remaining = [item(name) for name in sorted(names - quick_names, key=str.casefold)]
    return quick, remaining


for _league_key, _context in LEAGUE_CONTEXTS.items():
    _quick, _all = _team_navigation(_league_key)
    _context["team_nav_quick"] = _quick
    _context["team_nav_all"] = _all
    _context["team_map_href"] = (
        "/teams/laliga" if _league_key == "laliga"
        else "/teams/seriea" if _league_key == "seriea"
        else None if _league_key == "bundesliga"
        else "/teams"
    )


def _set_current_league_roster(league_key: str, team_names: set[str]) -> None:
    if len(team_names) < 18:
        return
    quick, all_teams = _team_navigation(league_key, team_names)
    LEAGUE_CONTEXTS[league_key]["team_nav_quick"] = quick
    LEAGUE_CONTEXTS[league_key]["team_nav_all"] = all_teams


def _find_league_team_info(season_teams: list[dict], team_name: str) -> dict | None:
    return next(
        (
            candidate for candidate in season_teams
            if TEAM_NAME_ALIASES.get(candidate["name"], candidate["name"]) == team_name
        ),
        None,
    )


def _next_fixture_from_team_fixtures(
    fixtures: list[dict], team_name: str
) -> dict | None:
    if not fixtures:
        return None
    fixture = fixtures[0]
    home = fixture.get("home", "")
    is_home = fixture.get(
        "is_home",
        TEAM_NAME_ALIASES.get(home, home) == team_name,
    )
    return {
        "match_id": fixture.get("match_id"),
        "date": fixture.get("kickoff_eat") or fixture.get("date", ""),
        "opponent": fixture.get("away" if is_home else "home", ""),
        "is_home": is_home,
    }


_TEAM_PROFILE_FALLBACKS = {
    "Inter": {
        "id": 108,
        "venue": "San Siro",
        "founded": 1908,
        "colours": "Blue and black",
    },
}

_COMPETITION_CREST_CACHE: dict[str, str] = {}


def _crest_lookup_key(name: str) -> str:
    canonical = TEAM_NAME_ALIASES.get(name, name)
    key = re.sub(r"[^a-z0-9]", "", str(canonical).casefold())
    return re.sub(r"(calcio|footballclub|societa|1913)+$", "", key)


def _resolve_competition_crest(team_name: str) -> str:
    """Resolve a club crest from the cached competition team records."""
    direct_url = get_crest_url(team_name)
    if direct_url:
        return direct_url
    from footballdata import known_crests
    if known_crests.get(team_name):
        return known_crests[team_name]

    lookup_key = _crest_lookup_key(team_name)
    if lookup_key in _COMPETITION_CREST_CACHE:
        return _COMPETITION_CREST_CACHE[lookup_key]

    complete = True
    for league_cfg in MATCH_LEAGUES.values():
        try:
            teams = get_competition_teams_fd(league_cfg["comp"])
        except Exception as exc:
            print(f"[crest] {league_cfg['comp']} lookup error: {exc}")
            teams = []
        if not teams:
            complete = False
            continue
        for team in teams:
            if _crest_lookup_key(team.get("name", "")) == lookup_key:
                crest = team.get("crest", "") or ""
                _COMPETITION_CREST_CACHE[lookup_key] = crest
                return crest

    # Remember "no crest" only when every league's team list loaded; a
    # rate-limited lookup must not hide a crest until the next restart.
    if complete:
        _COMPETITION_CREST_CACHE[lookup_key] = ""
    return ""


# ── DC pre-game ───────────────────────────────────────────────────────────────

CREST_CACHE_DIR = ROOT / "data" / "crest_cache"
CREST_CACHE_SECONDS = 7 * 24 * 3600


def _crest_file(team_name: str) -> Path:
    import hashlib
    return CREST_CACHE_DIR / hashlib.sha256(team_name.encode("utf-8")).hexdigest()[:32]


def _fetch_crest(team_name: str) -> bytes | None:
    """Fetch a known team's crest and store it on disk; None if unavailable."""
    url = _resolve_competition_crest(team_name)
    if not url:
        return None
    req = _urllib_req.Request(url, headers={"User-Agent": "MeliosDira/4.2"})
    with _urllib_req.urlopen(req, timeout=5) as resp:
        data = resp.read(2_000_000)          # crests are small; cap the read
    CREST_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _crest_file(team_name).write_bytes(data)
    return data


@app.get("/crest/{team_name}")
def crest_proxy(team_name: str):
    """Serve a known team's crest from the disk cache (plan P1).

    Only crests resolvable for known teams are fetched (no open proxy). A cached
    crest is served immediately; one older than a week is refreshed in the
    background. Runs in the thread pool, so a slow crest host never blocks
    other requests.
    """
    from background_refresh import refresh_async

    path = _crest_file(team_name)
    data = None
    if path.is_file():
        data = path.read_bytes()
        if time.time() - path.stat().st_mtime > CREST_CACHE_SECONDS:
            refresh_async(f"crest:{team_name}", lambda: _fetch_crest(team_name))
    else:
        try:
            data = _fetch_crest(team_name)
        except Exception:
            data = None
    if not data:
        return _Response(status_code=404)
    media_type = "image/svg+xml" if data.lstrip().startswith((b"<svg", b"<?xml")) else "image/png"
    return _Response(content=data, media_type=media_type,
                     headers={"Cache-Control": "public, max-age=604800"})


@app.get("/teams", response_class=HTMLResponse)
def teams_hub(request: Request):
    """Teams hub — England map with all PL clubs plotted."""
    team_colours = {
        name: get_theme_for_team(name)["primary"]
        for name in _CREST_IDS
    }
    return templates.TemplateResponse(
        request=request, name="teams.html",
        context={
            "request"      : request,
            "team_colours" : team_colours,
            "clubs"        : current_clubs("pl", PL_CLUBS),
            "season_label" : current_season_label(),
            **league_ctx("pl"),
        }
    )


@app.get("/teams/laliga", response_class=HTMLResponse)
def teams_laliga(request: Request):
    """Spain map — all La Liga clubs with zoom tiers."""
    return templates.TemplateResponse(
        request=request, name="teams_laliga.html",
        context={
            "clubs": current_clubs("laliga", LALIGA_CLUBS),
            "season_label": current_season_label(),
            "request": request,
            **league_ctx("laliga"),
        }
    )


@app.get("/teams/seriea", response_class=HTMLResponse)
def teams_seriea(request: Request):
    """Stadium-location map and alphabetical Serie A club directory."""
    locations = {
        "AC Milan": ("Milan", "San Siro", 45.4781, 9.1240, -12, -12),
        "Atalanta": ("Bergamo", "Gewiss Stadium", 45.7091, 9.6808, 18, -8),
        "Bari": ("Bari", "Stadio San Nicola", 41.0840, 16.8400, 0, 0),
        "Bologna": ("Bologna", "Stadio Renato Dall'Ara", 44.4925, 11.3096, 0, 0),
        "Cagliari": ("Cagliari", "Unipol Domus", 39.1994, 9.1367, 0, 0),
        "Como": ("Como", "Stadio Giuseppe Sinigaglia", 45.8080, 9.0852, -14, -12),
        "Cremonese": ("Cremona", "Stadio Giovanni Zini", 45.1362, 10.0320, 0, 0),
        "Empoli": ("Empoli", "Stadio Carlo Castellani", 43.7262, 10.9470, 0, 0),
        "Fiorentina": ("Florence", "Stadio Artemio Franchi", 43.7808, 11.2820, 0, -15),
        "Frosinone": ("Frosinone", "Stadio Benito Stirpe", 41.6459, 13.3480, 0, 0),
        "Genoa": ("Genoa", "Stadio Luigi Ferraris", 44.4162, 8.9524, -12, -12),
        "Inter": ("Milan", "San Siro", 45.4781, 9.1240, 12, 12),
        "Juventus": ("Turin", "Allianz Stadium", 45.1096, 7.6413, -12, -12),
        "Lazio": ("Rome", "Stadio Olimpico", 41.9339, 12.4547, -12, -12),
        "Lecce": ("Lecce", "Stadio Via del Mare", 40.3515, 18.2084, 0, 0),
        "Monza": ("Monza", "U-Power Stadium", 45.5869, 9.2012, 12, -14),
        "Napoli": ("Naples", "Stadio Diego Armando Maradona", 40.8279, 14.1930, 0, 0),
        "Palermo": ("Palermo", "Stadio Renzo Barbera", 38.1260, 13.3500, 0, 0),
        "Parma": ("Parma", "Stadio Ennio Tardini", 44.7832, 10.3390, 0, 0),
        "Parma Calcio 1913": ("Parma", "Stadio Ennio Tardini", 44.7832, 10.3390, 0, 0),
        "Pisa": ("Pisa", "Arena Garibaldi", 43.7270, 10.3950, 0, 0),
        "Roma": ("Rome", "Stadio Olimpico", 41.9339, 12.4547, 12, 12),
        "Salernitana": ("Salerno", "Stadio Arechi", 40.6242, 14.8290, 0, 0),
        "Sampdoria": ("Genoa", "Stadio Luigi Ferraris", 44.4162, 8.9524, 12, 12),
        "Sassuolo": ("Reggio Emilia", "MAPEI Stadium", 44.7157, 10.6500, 0, 18),
        "Spezia": ("La Spezia", "Stadio Alberto Picco", 44.1080, 9.8600, 0, 0),
        "Torino": ("Turin", "Stadio Olimpico Grande Torino", 45.0417, 7.6500, 12, 12),
        "Udinese": ("Udine", "Bluenergy Stadium", 46.0819, 13.1990, 0, 0),
        "Venezia": ("Venice", "Stadio Pier Luigi Penzo", 45.4340, 12.3388, 0, 0),
        "Verona": ("Verona", "Stadio Marcantonio Bentegodi", 45.4352, 10.9686, 0, 0),
    }
    priors = priors_db.get(MATCH_LEAGUES["seriea"]["priors"], {}).get("teams", {})
    team_names = set(priors)
    team_crests = {}
    now = datetime.now(timezone.utc)
    current_season = now.year if now.month >= 7 else now.year - 1
    try:
        season_teams = get_competition_teams_fd("SA", current_season)
        team_crests = {
            team["name"]: team.get("crest", "")
            for team in season_teams
            if team.get("name") and team.get("crest")
        }
        if len(season_teams) >= 18:
            team_names = {team["name"] for team in season_teams}
            _set_current_league_roster("seriea", team_names)
    except Exception as e:
        print(f"[seriea map] team crest fetch error: {e}")
    try:
        fixtures = get_upcoming_fixtures_fd("SA", max_fixtures=50)
        current_names = {
            TEAM_NAME_ALIASES.get(fixture[side], fixture[side])
            for fixture in fixtures
            for side in ("home", "away")
            if fixture.get(side)
        }
        if len(current_names) >= 18:
            team_names = current_names
            _set_current_league_roster("seriea", current_names)
    except Exception as e:
        print(f"[seriea map] current team fetch error: {e}")

    team_list = []
    for index, name in enumerate(sorted(team_names, key=str.casefold), start=1):
        location = locations.get(name)
        point = None
        if location:
            city, stadium, latitude, longitude, offset_x, offset_y = location
            x = round(30 + (longitude - 6.0) * 39, 1)
            y = round(25 + (47.8 - latitude) * 54, 1)
            point = {
                "x": x,
                "y": y,
                "pin_x": round(x + offset_x, 1),
                "pin_y": round(y + offset_y, 1),
                "leader": bool(offset_x or offset_y),
                "city": city,
                "stadium": stadium,
            }
        team_list.append({
            "name": name,
            "index": index,
            "point": point,
            "map_key": f"club-{index}",
            "crest": team_crests.get(name) or get_crest_url(name),
            "colour": get_theme_for_team(name).get("primary", "#2563EB"),
            "href": f"/league-team?league=seriea&team={quote(name)}",
        })

    return templates.TemplateResponse(
        request=request,
        name="teams_seriea.html",
        context={
            "request": request,
            **league_ctx("seriea"),
            "teams": team_list,
            "mapped_count": sum(team["point"] is not None for team in team_list),
        },
    )


@app.get("/league-team", response_class=HTMLResponse)
def league_team_page(
    request: Request, league: str, team: str, season: int | None = None
):
    """League-specific team profile for clubs outside the FPL team directory."""
    league_key = league.lower()
    league_cfg = MATCH_LEAGUES.get(league_key)
    if not league_cfg:
        return HTMLResponse("Unknown league", status_code=404)
    if season is None or season >= TEAM_PAGE_FIRST_SEASON:
        page = _football_team_page(request, league_key, team, season)
        if page is not None:
            return page

    teams = priors_db.get(league_cfg["priors"], {}).get("teams", {})
    team_key = TEAM_NAME_ALIASES.get(team, team)
    params = teams.get(team_key)
    if not teams:
        return HTMLResponse("Team not found in this league's priors", status_code=404)

    league_data = priors_db[league_cfg["priors"]]
    team_estimated = params is None
    if team_estimated:
        params = {
            "alpha": float(np.percentile(
                [values["alpha"] for values in teams.values()], 25
            )),
            "beta": float(np.percentile(
                [values["beta"] for values in teams.values()], 75
            )),
        }
    mean_defence = float(np.mean([values["beta"] for values in teams.values()]))
    gamma = get_effective_gamma(
        league_data.get("meta", {}).get("gamma_home_advantage", 1.25)
    )
    if league_key in ("laliga", "seriea", "bundesliga", "ligue1"):
        now = datetime.now(timezone.utc)
        season = season or (now.year if now.month >= 7 else now.year - 1)
        season_teams = get_competition_teams_fd(league_cfg["comp"], season)
        team_info = _find_league_team_info(season_teams, team_key)
        if not team_info:
            team_info = _find_league_team_info(
                get_competition_teams_fd(league_cfg["comp"], season - 1),
                team_key,
            )
        if not team_info:
            fallback = _TEAM_PROFILE_FALLBACKS.get(team_key, {})
            team_info = {
                "id": fallback.get("id", _CREST_IDS.get(team_key)),
                "name": team_key,
                "short_name": "",
                "tla": "",
                "crest": "",
                "venue": fallback.get("venue", ""),
                "founded": fallback.get("founded"),
                "colours": fallback.get("colours", ""),
                "coach": "",
                "squad": [],
            }
        team_id = team_info.get("id")
        if team_info is not None:
            if team_id and not team_info.get("squad"):
                details = get_team_details_fd(team_id)
                team_info.update({
                    key: value for key, value in details.items()
                    if value
                })
            squad_by_position: dict[str, list[dict]] = {
                "Goalkeeper": [],
                "Defender": [],
                "Midfielder": [],
                "Forward": [],
            }
            pitch_players = []
            provider_squad = team_info.get("squad", [])
            for player in provider_squad:
                raw_position = (player.get("position") or "").lower()
                position = (
                    "Goalkeeper" if "goal" in raw_position
                    else "Defender" if any(
                        term in raw_position for term in ("def", "back")
                    )
                    else "Midfielder" if any(
                        term in raw_position for term in ("mid", "wing")
                    )
                    else "Forward" if any(
                        term in raw_position
                        for term in ("forward", "attack", "striker", "off")
                    )
                    else None
                )
                if not position:
                    continue
                nationality = player.get("nationality", "")
                age = ""
                date_of_birth = player.get("dateOfBirth", "")
                if date_of_birth:
                    try:
                        born = datetime.fromisoformat(date_of_birth).date()
                        age = str((datetime.now(timezone.utc).date() - born).days // 365)
                    except (TypeError, ValueError):
                        pass
                player_name = player.get("name", "")
                squad_by_position[position].append({
                    "id": player.get("id"),
                    "name": player_name,
                    "nationality": nationality,
                    "flag": _flag_img(nationality),
                    "age": age,
                    "position": position,
                })
            if not provider_squad:
                default_players = get_squad_for_team(team_key)
                if default_players and not all(
                    name == f"P{index + 1}"
                    for index, name in enumerate(default_players)
                ):
                    formation_positions = [
                        int(count) for count in (get_formation_for_team(team_key) or "")
                        .split("-") if count.isdigit()
                    ]
                    position_groups = ["Goalkeeper"]
                    position_groups.extend(
                        ["Defender"] * (formation_positions[0] if formation_positions else 4)
                    )
                    position_groups.extend(
                        ["Midfielder"] * (
                            formation_positions[1] if len(formation_positions) > 1 else 4
                        )
                    )
                    position_groups.extend(
                        ["Forward"] * (
                            sum(formation_positions[2:]) if len(formation_positions) > 2 else 2
                        )
                    )
                    for index, player_name in enumerate(default_players):
                        position = position_groups[min(index, len(position_groups) - 1)]
                        squad_by_position[position].append({
                            "id": None,
                            "name": player_name,
                            "nationality": "",
                            "flag": "",
                            "age": "",
                            "position": position,
                        })
            for position in ("Goalkeeper", "Defender", "Midfielder", "Forward"):
                pitch_players.extend(
                    player["name"] for player in squad_by_position[position]
                    if player["name"]
                )
            formation = get_formation_for_team(team_key)
            pitch_svg = generate_pitch_svg_vertical(
                formation=formation,
                team_color=get_theme_for_team(team_key)["primary"],
                players=pitch_players[:11],
                team_name=team_key,
                league=league_key,
                team_id=team_id,
            )
            profile = {
                **team_info,
                "name": team_key,
                "squad": squad_by_position,
            }
            theme = get_theme_for_team(team_key)
            matches = (
                get_team_matches_fd(team_id, league_cfg["comp"], season)
                if team_id else []
            )
            last_5 = [match for match in matches if match["result"]][:5]
            team_id = team_info.get("id") or team_id
            next_fixture = next(
                (
                    match for match in reversed(matches)
                    if match["status"] in ("SCHEDULED", "TIMED")
                ),
                None,
            )
            fixtures = [
                {
                    **match,
                    "match_id": str(match["match_id"]),
                }
                for match in matches
                if match["status"] in ("SCHEDULED", "TIMED", "IN_PLAY", "PAUSED")
            ]
            fixtures.sort(key=lambda match: match["utc_date"])
            next_fixture = next_fixture or _next_fixture_from_team_fixtures(
                fixtures, team_key
            )
            standings = get_competition_standings_fd(league_cfg["comp"], season)
            for row in standings:
                row["is_current"] = row["team_id"] == team_id
                row["team_href"] = (
                    f"/league-team?league={league_key}&team={quote(row['team_name'])}"
                )
            crest_url = team_info.get("crest") or get_crest_proxy_url(team_key)
            espn_squad, espn_squad_pending = _espn_squad(team_key, league_key)
            ctx = {
                "request": request,
                **league_ctx(league_key),
                **_espn_squad_context(team_key, league_key, espn_squad, espn_squad_pending),
                "profile": profile,
                "coach": profile.get("coach") or TEAM_MANAGERS.get(
                    team_key, "Not available"
                ),
                "team_colour": theme["primary"],
                "crest_url": crest_url,
                "formation": formation,
                "pitch_svg": pitch_svg,
                "pitch_player_count": min(len(pitch_players), 11),
                "squad_is_fallback": not bool(provider_squad),
                "dc_alpha": params["alpha"],
                "dc_beta": params["beta"],
                "xg_proj": round(params["alpha"] * mean_defence * gamma, 2),
                "dc_estimated": team_estimated,
                "all_results": matches,
                "last_5": last_5,
                "next_fixture": next_fixture,
                "standings": standings,
                "team_id": team_id,
                "current_season": season,
                "team_fixtures": fixtures[:5],
                "league_key": league_key,
                "season_options": [season, season - 1, season - 2],
                "team_estimated": team_estimated,
                "trained_seasons": ", ".join(
                    league_data.get("meta", {}).get("trained_on_seasons", [])
                ),
                "team_page_league": league_key,
                "match_data_available": bool(team_id),
                "league_name": league_cfg["name"],
            }
            return templates.TemplateResponse(
                request=request, name="team.html", context=ctx
            )
    return templates.TemplateResponse(
        request=request,
        name="league_team.html",
        context={
            "request": request,
            **league_ctx(league_key),
            "team_name": team_key,
            "team_alpha": round(params["alpha"], 3),
            "team_beta": round(params["beta"], 3),
            "home_xg": round(params["alpha"] * mean_defence * gamma, 2),
            "team_estimated": team_estimated,
            "trained_seasons": ", ".join(
                league_data.get("meta", {}).get("trained_on_seasons", [])
            ),
        },
    )


def _football_team_page(request: Request, league: str, team: str, season: int | None):
    """The redesigned team page (team page plan), or None to fall back to
    the older view (ESPN does not know the club, or it failed)."""
    if not team or len(team) > 80:
        return None
    try:
        ctx = _football_team_context(league, team, season)
    except Exception:
        import traceback
        print(f"[team page] failed for {team} ({league}):")
        traceback.print_exc()
        return None
    if ctx is None:
        return None
    return templates.TemplateResponse(request=request, name="football_team.html",
                                      context={"request": request, **league_ctx(league), **ctx})


@app.get("/team/{team_id}", response_class=HTMLResponse)
def team_profile(request: Request, team_id: int, season: int | None = None):
    """Team profile page — squad, ratings, form, season results.

    2023/24 onwards: the redesigned page from ESPN and the match archive.
    Earlier Premier League seasons: this reduced view (football-data.co.uk)."""
    if season is None or season >= TEAM_PAGE_FIRST_SEASON:
        name = next((n for n, known in _CREST_IDS.items() if known == team_id), None)
        page = _football_team_page(request, "pl", name, season) if name else None
        if page is not None:
            return page
    if season is None:
        now = datetime.now(timezone.utc)
        season = now.year if now.month >= 7 else now.year - 1

    profile  = get_team_profile(team_id)
    profile_data_available = bool(profile)
    if not profile:
        team_name = next(
            (name for name, known_id in _CREST_IDS.items() if known_id == team_id),
            None,
        )
        if not team_name:
            return HTMLResponse("<h1>Team not found</h1>", status_code=404)
        profile = {
            "id": team_id,
            "name": team_name,
            "short_name": team_name,
            "tla": "".join(part[0] for part in team_name.split())[:3].upper(),
            "crest": "",
            "venue": "",
            "founded": None,
            "coach": None,
        }

    team_name = profile["name"]

    # Coach: API often returns null -- fall back to our dict
    coach = profile.get("coach") or TEAM_MANAGERS.get(team_name, "Unknown")

    # Theme
    theme       = get_theme_for_team(team_name)
    team_colour = theme["primary"]
    crest_url   = get_crest_proxy_url(team_name) or profile.get("crest", "")

    # Formation + squad
    formation = get_formation_for_team(team_name)
    players   = get_squad_for_team(team_name)

    # Vertical pitch SVG
    pitch_svg = generate_pitch_svg_vertical(
        formation=formation,
        team_color=team_colour,
        players=players,
        team_name=team_name,
        league="pl",
        team_id=team_id,
    )

    # DC ratings
    dc_alpha = dc_beta = xg_proj = None
    dc_estimated = False
    if priors_db:
        league_data = priors_db.get(LEAGUE_KEY, {})
        teams_data  = league_data.get("teams", {})
        meta        = league_data.get("meta", {})
        all_alpha   = [v["alpha"] for v in teams_data.values()]
        all_beta    = [v["beta"]  for v in teams_data.values()]
        q25_alpha   = float(np.percentile(all_alpha, 25))
        q75_beta    = float(np.percentile(all_beta,  75))
        tkey        = TEAM_NAME_ALIASES.get(team_name, team_name)
        t_params    = teams_data.get(tkey)
        if t_params:
            dc_alpha = t_params["alpha"]
            dc_beta  = t_params["beta"]
            gamma    = get_effective_gamma(meta.get("gamma_home_advantage", 1.25))
            # xG projection = how many goals this team expects at home vs average defence
            avg_beta = float(np.mean(all_beta))
            xg_proj  = round(dc_alpha * avg_beta * gamma, 2)
        else:
            dc_alpha     = q25_alpha
            dc_beta      = q75_beta
            dc_estimated = True

    # Season results
    # Upcoming fixtures strip — filter to this team's games
    # FPL uses short names (e.g. "Man City", "Nott'm Forest") while
    # profile["name"] uses full names ("Manchester City", "Nottingham Forest")
    # Build a set of all name variants for this team to match against
    all_fixtures = get_upcoming_fixtures(max_fixtures=60)
    _fpl_short_map = {
        "Man City"      : "Manchester City",
        "Man United"    : "Manchester United",
        "Nott'm Forest" : "Nottingham Forest",
        "Spurs"         : "Tottenham",
        "Wolves"        : "Wolverhampton Wanderers",
        "Newcastle"     : "Newcastle United",
        "Leeds"         : "Leeds",
        "Leicester"     : "Leicester",
        "Brighton"      : "Brighton",
        "Brentford"     : "Brentford",
        "Bournemouth"   : "Bournemouth",
        "Fulham"        : "Fulham",
        "Everton"       : "Everton",
        "Burnley"       : "Burnley",
        "Sunderland"    : "Sunderland",
        "Ipswich"       : "Ipswich",
        "Coventry"      : "Coventry",
        "Hull"          : "Hull City",
    }
    # All FPL names that map to this team
    _this_team_fpl_names = {team_name} | {
        fpl for fpl, canonical in _fpl_short_map.items()
        if canonical == team_name
    }
    # Also add aliases from feature_builder
    _this_team_fpl_names |= {
        alias for alias, canonical in TEAM_NAME_ALIASES.items()
        if canonical == team_name
    }

    def _fixture_involves_team(f):
        home = f.get("home", "")
        away = f.get("away", "")
        return (
            home in _this_team_fpl_names or
            away in _this_team_fpl_names or
            # Fallback: partial match on first word
            team_name.split()[0].lower() in home.lower() or
            team_name.split()[0].lower() in away.lower()
        )

    team_fixtures = [f for f in all_fixtures if _fixture_involves_team(f)][:5]
    next_fixture = _next_fixture_from_team_fixtures(team_fixtures, team_name)

    # Season data — use fdco CSVs for historical, football-data.org for recent
    # football-data.org free tier: current + ~2 recent seasons
    # fdco: free CSVs back to 1888, we offer 2014-present
    USE_FDCO = season < 2023

    if USE_FDCO:
        all_results = get_team_results_historical(team_name, season)
        standings   = get_pl_standings_historical(season)
        # Map fdco standings team_id using our _CREST_IDS
        for row in standings:
            row["team_id"] = _CREST_IDS.get(row["team_name"])
    else:
        all_results = get_team_season_results(team_id, season=season)
        standings   = get_standings(season=season)

    last_5       = get_last_n_results(all_results, n=5)
    next_fixture = get_next_fixture(all_results) or next_fixture

    espn_squad, espn_squad_pending = _espn_squad(team_name, "pl")
    ctx = {
        "request"        : request,
        **_espn_squad_context(team_name, "pl", espn_squad, espn_squad_pending),
        "profile"        : profile,
        "coach"          : coach,
        "team_colour"    : team_colour,
        "crest_url"      : crest_url,
        "formation"      : formation,
        "pitch_svg"      : pitch_svg,
        "dc_alpha"       : dc_alpha,
        "dc_beta"        : dc_beta,
        "xg_proj"        : xg_proj,
        "dc_estimated"   : dc_estimated,
        "all_results"    : all_results,
        "last_5"         : last_5,
        "next_fixture"   : next_fixture,
        "standings"      : standings,
        "team_id"        : team_id,
        "current_season" : season,
        "team_fixtures"  : team_fixtures,
        "profile_data_available": profile_data_available,
    }
    return templates.TemplateResponse(
        request=request, name="team.html", context=ctx
    )


@app.get("/admin/run-predictions")
async def admin_run_predictions(request: Request):
    """Manually trigger the prediction job — useful for initial setup."""
    require_admin(request)
    try:
        await asyncio.to_thread(
            run_prediction_job_sync, priors_db, LEAGUE_KEY
        )
        stats = get_accuracy_stats()
        return JSONResponse({
            "status": "ok",
            "message": "Prediction job completed",
            "stats": stats,
        })
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)


@app.get("/admin/predictions-status")
def admin_predictions_status(request: Request):
    """Check what's in the predictions DB."""
    require_admin(request)
    try:
        preds = get_all_predictions()
        stats = get_accuracy_stats()
        return JSONResponse({
            "total": len(preds),
            "stats": stats,
            "recent": [
                {
                    "match_id"   : p["match_id"],
                    "home"       : p["home_team"],
                    "away"       : p["away_team"],
                    "kickoff"    : p["kickoff_utc"],
                    "pre_logged" : bool(p["pre_logged_at"]),
                    "adj_logged" : bool(p["adj_logged_at"]),
                    "result"     : p["actual_result"],
                }
                for p in preds[:20]
            ]
        })
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=500)


@app.get("/admin/cache-status")
def admin_cache_status(request: Request):
    """Check FPL cache state — what's cached and how stale it is."""
    require_admin(request)
    now = time.time()
    status = {}
    for key, (data, ts) in _cache.items():
        ttl     = _CACHE_TTLS.get(key, 3600)
        age_s   = int(now - ts)
        expires = max(0, ttl - age_s)
        size    = len(data) if isinstance(data, list) else len(str(data))
        status[key] = {
            "cached"         : True,
            "age_seconds"    : age_s,
            "expires_seconds": expires,
            "ttl_seconds"    : ttl,
            "size"           : size,
        }
    for key in _CACHE_TTLS:
        if key not in status:
            status[key] = {"cached": False}
    return JSONResponse({"cache": status})


@app.get("/admin/metrics")
def admin_metrics(request: Request):
    require_admin(request)
    metrics = request.app.state.metrics
    return JSONResponse({
        "started_at": metrics["started_at"],
        "requests": metrics["requests"],
        "errors": metrics["errors"],
        "duration_ms_total": round(metrics["duration_ms_total"], 2),
        "duration_ms_max": round(metrics["duration_ms_max"], 2),
        "slow_requests": metrics["slow_requests"],
        "status_counts": dict(metrics["status_counts"]),
        # Swallowed feature-provenance capture failures since start (WS2.6).
        "provenance_capture_failures": capture_failure_counts(),
        "security": {
            "rate_limited": dict(metrics["security"]["rate_limited"]),
            "origin_rejected": metrics["security"]["origin_rejected"],
            "csp_reports": dict(metrics["security"]["csp_reports"]),
        },
    })


@app.get("/player", response_class=HTMLResponse)
def player_page(request: Request):
    """Player profile — powered by TheSportsDB + DC priors."""
    name    = request.query_params.get("name", "").strip()
    team    = request.query_params.get("team", "").strip()
    league  = request.query_params.get("league", "pl").lower()
    selected_stats_season = request.query_params.get("stats_season") or None
    if league not in LEAGUE_CONTEXTS or league not in MATCH_LEAGUES:
        league = "pl"

    # Player page plan F2: name links go to the ESPN-backed page when the
    # player is found in the club's current ESPN squad; otherwise this older
    # TheSportsDB page is still shown.
    if name and team:
        import espn_players
        try:
            found = espn_players.resolve_player(name, team, league)
        except Exception as exc:
            print(f"[player] ESPN lookup failed: {exc!r}")
            found = None
        if found:
            return RedirectResponse(
                f"/football/player/{found['athlete_id']}?league={league}&team={found['team_id']}",
                status_code=302)

    # Resolve team_id for crest proxy
    team_id = request.query_params.get("team_id", "")
    if not team_id and team:
        team_id = str(_CREST_IDS.get(team, ""))

    # ── TheSportsDB: player profile + career history ───────────────────────
    tsdb_player  = None
    career       = []
    try:
        tsdb_player = search_player(name)
        if tsdb_player and tsdb_player.get("id"):
            career = get_career_history(tsdb_player["id"])
    except Exception as e:
        print(f"[player] TheSportsDB error: {e}")

    # ── DC priors for this player's team ──────────────────────────────────
    priors_key = MATCH_LEAGUES[league]["priors"]
    team_priors = {}
    try:
        league_data = priors_db.get(priors_key, {})
        teams_data  = league_data.get("teams", {})
        meta        = league_data.get("meta", {})
        # Try exact match then fuzzy
        team_key = TEAM_NAME_ALIASES.get(team, team)
        team_priors = teams_data.get(team_key, {})
        if not team_priors:
            team_lower = team.lower()
            for k, v in teams_data.items():
                if k.lower() in team_lower or team_lower in k.lower():
                    team_priors = v
                    break
    except Exception as e:
        print(f"[player] priors lookup error: {e}")

    alpha   = team_priors.get("alpha")
    beta    = team_priors.get("beta")
    gamma   = meta.get("gamma_home_advantage", 1.25) if 'meta' in dir() else 1.25
    try:
        gamma = priors_db.get(priors_key, {}).get("meta", {}).get("gamma_home_advantage", 1.25)
    except Exception:
        gamma = 1.25

    # α bar width: scale 0-2 range to 0-100%
    alpha_pct = round(min(100, (alpha / 2.0) * 100)) if alpha else 0
    beta_pct  = round(min(100, (beta  / 2.0) * 100)) if beta  else 0

    # ── Next match for this team from predictions DB ───────────────────────
    next_match = None
    try:
        now_str = datetime.now(timezone.utc).isoformat()
        season  = datetime.now(timezone.utc).year
        if datetime.now(timezone.utc).month < 8:
            season -= 1
        preds = get_all_predictions(season)
        upcoming = [
            p for p in preds
            if not p.get("actual_result")
            and p.get("kickoff_utc", "") > now_str
            and p.get("league", "pl") == league
            and (team.lower() in p.get("home_team","").lower()
                 or team.lower() in p.get("away_team","").lower())
        ]
        if upcoming:
            upcoming.sort(key=lambda x: x.get("kickoff_utc",""))
            p = upcoming[0]
            # Convert kickoff to EAT display
            ko_display = ""
            try:
                ko_dt = datetime.fromisoformat(p["kickoff_utc"].replace("Z","+00:00"))
                eat   = ko_dt.astimezone(EAT)
                ko_display = eat.strftime("%a %d %b · %H:%M EAT")
            except Exception:
                ko_display = p.get("kickoff_utc","")[:10]
            next_match = {
                "home"       : p.get("home_team",""),
                "away"       : p.get("away_team",""),
                "kickoff_eat": ko_display,
                "match_id"   : p.get("match_id",""),
                "dc_home"    : p.get("pre_dc_home"),
                "dc_draw"    : p.get("pre_dc_draw"),
                "dc_away"    : p.get("pre_dc_away"),
                "league"     : league,
            }
    except Exception as e:
        print(f"[player] next match error: {e}")

    # ── Kit for this team ──────────────────────────────────────────────────
    try:
        kit = _KITS_PUBLIC.get(team, {"fill": "#14b8a6", "stroke": "#fff", "abbr": team[:3].upper()})
    except Exception:
        kit = {"fill": "#14b8a6", "stroke": "#fff", "abbr": team[:3].upper() if team else "---"}

    league_display = MATCH_LEAGUES[league]["name"]
    stats_player_name = tsdb_player["name"] if tsdb_player else name
    player_stats = get_player_season_stats(
        stats_player_name,
        league,
        current_team=team,
        selected_season=selected_stats_season,
    )

    return templates.TemplateResponse(
        request=request, name="player.html",
        context={
            "request"       : request,
            "player_name"   : stats_player_name,
            "team_name"     : team,
            "team_id"       : team_id,
            "league"        : league,
            "league_display": league_display,
            "tsdb"          : tsdb_player,
            "career"        : career,
            "player_stats"  : player_stats,
            "alpha"         : round(alpha, 3) if alpha else None,
            "beta"          : round(beta,  3) if beta  else None,
            "gamma"         : round(gamma, 3),
            "alpha_pct"     : alpha_pct,
            "beta_pct"      : beta_pct,
            "kit"           : kit,
            "next_match"    : next_match,
            **league_ctx(league),
        }
    )


# ── Football player page (player page plan F2) ──────────────────────────────

def _football_team_link(team_name: str | None, league: str) -> str | None:
    """Our own team page for a club named by ESPN."""
    from espn_lineups import MIN_NAME_SCORE, team_score

    if not team_name:
        return None
    if league == "pl":
        score, team_id = max(((team_score(team_name, name), team_id)
                              for name, team_id in _CREST_IDS.items()), default=(0.0, None))
        return f"/team/{team_id}" if team_id and score >= MIN_NAME_SCORE else None
    teams = priors_db.get(MATCH_LEAGUES[league]["priors"], {}).get("teams", {})
    score, key = max(((team_score(team_name, name), name) for name in teams), default=(0.0, None))
    if key and score >= MIN_NAME_SCORE:
        return f"/league-team?league={league}&team={quote(key)}"
    return None


def _thesportsdb_backup(bio: dict | None) -> tuple[dict | None, list[dict]]:
    """TheSportsDB player and moves, only when it is the same person."""
    import football_player_view as view

    if not bio or not bio.get("name"):
        return None, []
    try:
        tsdb = search_player(bio["name"])
        if not view.same_person(bio, tsdb):
            return None, []
        return tsdb, get_career_history(tsdb["id"]) if tsdb.get("id") else []
    except Exception as exc:
        print(f"[football player] TheSportsDB backup failed: {exc!r}")
        return None, []


def _football_player_context(athlete_id: str, league: str, team_id: str | None) -> dict | None:
    import espn_players
    import football_player_view as view
    from espn_lineups import league_teams

    bio = espn_players.athlete_profile(athlete_id, league)
    team_id = team_id or ((bio or {}).get("team") or {}).get("id")
    if not bio and not team_id:
        return None  # unknown id (or ESPN down with nothing cached): nothing to show
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        bundle_job = pool.submit(espn_players.player_bundle, athlete_id, league, team_id,
                                 None, False)
        tsdb_job = pool.submit(_thesportsdb_backup, bio)
        clubs_job = pool.submit(league_teams, league)
        bundle = bundle_job.result()
        tsdb, tsdb_career = tsdb_job.result()
        current_clubs = clubs_job.result()
    bio = bundle["bio"] or bio
    entry = bundle["roster_entry"]
    if not bio and not entry:
        return None
    team = bundle["team"] or {}
    goalkeeper = ((entry or {}).get("position_code") or (bio or {}).get("position_code")) == "G"
    predictions = get_all_predictions()
    all_rows = view.form_rows(bundle["gamelog"], team.get("name", ""), league, predictions, goalkeeper,
                              limit=60)
    form = all_rows[:view.FORM_LIMIT]
    league_name = MATCH_LEAGUES[league]["name"]
    return {
        "athlete_id": athlete_id,
        "league": league,
        "league_display": league_name,
        "bio": bio or {},
        "entry": entry,
        "team": team,
        "team_link": _football_team_link(team.get("name"), league),
        "photo": view.photo_url(bio, tsdb),
        "summary": bundle["summary"],
        "season_label": ((bundle["gamelog"] or {}).get("season") or current_season_label()),
        "form": form,
        "form_chart": view.form_chart(form),
        "next_match": view.next_match_view(bundle["next_match"], predictions, league),
        "discipline": view.discipline_rows(entry),
        "splits": view.home_away_split(bundle["gamelog"], goalkeeper),
        "match_log": view.match_log(all_rows, goalkeeper),
        "career": view.career_tables(bundle["career"]),
        "career_pending": bundle["career_pending"],
        "clubs": view.annotate_moves(bundle["clubs"], tsdb_career),
        "model": view.model_card(team.get("name"),
                                 priors_db.get(MATCH_LEAGUES[league]["priors"], {}),
                                 TEAM_NAME_ALIASES, current_clubs, league_name),
        "used_thesportsdb": bool(tsdb),
        "xg": view.xg_view(_football_player_xg(athlete_id, league), goalkeeper),
        "updated": datetime.now(EAT).strftime("%d %b %Y, %H:%M EAT"),
    }


def _football_player_xg(athlete_id: str, league: str) -> dict | None:
    """This season's Melios Dira xG for a player, read from the local shot
    table (no provider call); None when the model or table is missing."""
    try:
        import football_xg
        from espn_lineups import ESPN_SLUGS
        from espn_summary_archive import season_of

        season = season_of(datetime.now(timezone.utc).isoformat())
        return football_xg.player_season(athlete_id, season, ESPN_SLUGS.get(league))
    except Exception as exc:
        print(f"[football player] xG lookup failed for {athlete_id}: {exc!r}")
        return None


def _football_player_league(league: str) -> str:
    from espn_lineups import ESPN_SLUGS

    league = (league or "pl").lower()
    if league not in MATCH_LEAGUES or league not in ESPN_SLUGS:
        raise HTTPException(status_code=404, detail="Unknown league")
    return league


def _espn_squad(team_name: str | None, league: str, block: bool = False) -> tuple[dict | None, bool]:
    """(squad grouped by position, pending) for a team page (plan F3).

    Non-blocking by default: when ESPN's club list or roster is not cached
    yet it is fetched in the background and ``pending`` is True, so the page
    loads the squad afterwards from /football/squad."""
    import espn_players
    import football_player_view as view
    from espn_lineups import ESPN_SLUGS

    if not team_name or league not in ESPN_SLUGS:
        return None, False
    if espn_players.league_teams(league, block=block) is None:
        return None, not block
    team = espn_players.find_team(team_name, league, block=block)
    if not team:
        return None, False
    roster = espn_players.team_roster(team["id"], league, block=block)
    if roster is None:
        return None, not block
    return view.squad_groups(roster, league), False


TEAM_PAGE_FIRST_SEASON = 2023   # the ESPN match archive starts in 2023/24
TEAM_SHOT_SIZE = 0.6            # a club takes 10x a player's shots: smaller circles


def _archive_results(matches: list[dict], club: str) -> list[dict]:
    """team_season matches in the espn_teams schedule shape (past seasons)."""
    return [{"event_id": m["event_id"], "date": m["date"], "venue": m["venue"], "stadium": None,
             "opponent": {**m["opponent"], "logo": None},
             "home": club if m["venue"] == "H" else m["opponent"]["name"],
             "away": m["opponent"]["name"] if m["venue"] == "H" else club,
             "goals_for": m["goals_for"], "goals_against": m["goals_against"], "result": m["result"],
             "completed": True, "state": "post"} for m in matches]


def _football_team_context(league: str, team_query: str, season: int | None) -> dict | None:
    """Everything the redesigned team page shows (team page plan T2/T3), or
    None when ESPN does not know the club in this league."""
    import espn_players
    import espn_teams
    import football_player_view as pview
    import football_team_view as view
    import football_xg
    import team_season
    from espn_lineups import ESPN_SLUGS, league_teams
    from espn_summary_archive import season_of

    slug = ESPN_SLUGS[league]
    current = season_of(datetime.now(timezone.utc).isoformat())
    season = current if season is None else season
    club = espn_players.find_team(team_query, league)
    if not club:
        return None
    team_id, name = club["id"], club["name"]
    is_current = season == current
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        jobs = {
            "info": pool.submit(espn_teams.team_info, team_id, league),
            "season": pool.submit(team_season.league_season, slug, season),
            "clubs": pool.submit(league_teams, league),
        }
        if is_current:
            jobs.update(table=pool.submit(espn_teams.standings, league),
                        results=pool.submit(espn_teams.team_results, team_id, league),
                        fixtures=pool.submit(espn_teams.team_fixtures, team_id, league),
                        squad=pool.submit(_espn_squad, name, league))
        done = {key: job.result() for key, job in jobs.items()}
    league_data = done["season"]
    teams = league_data["teams"]
    mine = teams.get(team_id, {"matches": [], "summary": {}})
    if is_current:
        table_rows = (done.get("table") or {}).get("rows") or []
        results = done.get("results") or _archive_results(mine["matches"], name)
        fixtures = done.get("fixtures") or []
        squad, squad_pending = done.get("squad") or (None, False)
    else:
        names = {row["team_id"]: row["team_name"] for row in ((espn_teams.standings(league, block=False) or {})
                                                                .get("rows") or [])}
        names[team_id] = name
        table_rows = view.standings_from_season(teams, names)
        results = _archive_results(mine["matches"], name)
        fixtures, squad, squad_pending = [], None, False
    table_row = next((r for r in table_rows if str(r["team_id"]) == str(team_id)), None)
    predictions = get_all_predictions()
    league_cfg = MATCH_LEAGUES[league]
    stadium = next((m.get("stadium") for m in reversed(results + fixtures)
                    if m.get("venue") == "H" and m.get("stadium")), None)
    since = f"{season}-07-01"
    until = f"{season + 1}-07-01"
    record = team_season.prediction_record(
        [p for p in predictions if (p.get("kickoff_utc") or "") < until], league,
        [name, team_query, club.get("short") or ""], since_iso=since)
    xi_last = team_season.last_xi(mine["matches"])
    xi_most = team_season.most_used_xi(mine["matches"])
    if xi_last:
        xi_last["caption"] = (f"Last match: {pview.eat_date(xi_last['date'])}, "
                              f"{'v' if xi_last['venue'] == 'H' else '@'} {xi_last['opponent']['name']}")
    if xi_most:
        xi_most["caption"] = f"Most-used XI: the {xi_most['formation']} used in {xi_most['matches']} matches"
    shots = football_xg.team_shots(team_id, [m["event_id"] for m in mine["matches"]])
    # Shirt numbers from the current squad; past seasons get plain shirts,
    # since numbers change between seasons.
    jerseys = ({player["id"]: player.get("jersey") for _, group in (squad or {}).get("groups", [])
                for player in group if player.get("jersey")} if is_current else {})
    return {
        "league": league, "league_display": league_cfg["name"], "season": season,
        "season_label": view.season_label(season), "current_season": current,
        "seasons": [s for s in range(current, TEAM_PAGE_FIRST_SEASON - 1, -1)],
        "older_seasons_href": (f"/team/{_CREST_IDS[TEAM_NAME_ALIASES.get(team_query, team_query)]}?season=2022"
                               if league == "pl" and _CREST_IDS.get(TEAM_NAME_ALIASES.get(team_query, team_query))
                               else None),
        "team_id": team_id, "team_name": name, "team_query": team_query,
        "head": view.header(done.get("info"), table_row, results, league_cfg["name"], stadium,
                            TEAM_MANAGERS.get(TEAM_NAME_ALIASES.get(team_query, team_query))),
        "next_fixtures": view.fixtures_view(fixtures, predictions, league),
        "tiles": view.season_tiles(mine.get("summary"), team_season.ranks(teams, team_id)),
        "played": (mine.get("summary") or {}).get("played", 0),
        "table": view.table_view(table_rows, team_id, league, season, current),
        "results": view.results_view(results, predictions, league),
        "model": pview.model_card(name, priors_db.get(league_cfg["priors"], {}), TEAM_NAME_ALIASES,
                                  done.get("clubs"), league_cfg["name"]) if is_current else None,
        "record": view.record_view(record, name, season),
        "xg_trend": view.xg_trend(mine["matches"]),
        "shots": ({"for": pview.shot_map_points(shots["for"], TEAM_SHOT_SIZE),
                   "against": pview.shot_map_points(shots["against"], TEAM_SHOT_SIZE),
                   **{k: shots[k] for k in ("xg_for", "xg_against", "goals_for", "goals_against")}}
                  if shots else None),
        "lineups": [x for x in (("last", view.lineup_view(xi_last, league, team_id, jerseys)),
                                ("most", view.lineup_view(xi_most, league, team_id, jerseys))) if x[1]],
        "leaders": view.leaders_view(team_season.leaders(mine["matches"], league_data["player_xg"],
                                                         league_data["player_xa"]), league, team_id),
        "timing": view.goal_timing_view(team_season.goal_timing(mine["matches"])),
        **_espn_squad_context(name, league, squad, squad_pending),
        "updated": datetime.now(EAT).strftime("%d %b %Y, %H:%M EAT"),
    }


def _espn_squad_context(team_name: str, league: str, squad: dict | None, pending: bool) -> dict:
    return {"espn_squad": squad, "espn_squad_pending": pending,
            "espn_squad_src": f"/football/squad?league={league}&team={quote(team_name or '')}"}


@app.get("/football/match-centre", response_class=HTMLResponse)
def football_match_centre_fragment(request: Request, league: str = "pl", event: str = ""):
    """Match centre (key events, team stats, commentary) for one ESPN event,
    loaded and refreshed by the match page."""
    import espn_match_centre
    from routes.match import match_centre_poll

    league = _football_player_league(league)
    if not event.isdigit() or len(event) > 12:
        raise HTTPException(status_code=404, detail="Match not found")
    data = espn_match_centre.match_centre(event, league)
    poll = match_centre_poll(data)
    return templates.TemplateResponse(
        request=request, name="partials/match_centre.html",
        context={"request": request, "centre": data, "poll": poll},
        # Live: no browser caching, or the 45 s refresh would show stale events.
        headers={"Cache-Control": "no-cache" if 0 < poll < 300 else "private, max-age=300"})


@app.get("/football/squad", response_class=HTMLResponse)
def football_squad_fragment(request: Request, league: str = "pl", team: str = ""):
    """A team's ESPN squad on its own, loaded by team pages when it was not
    cached yet (plan F3)."""
    league = _football_player_league(league)
    if not team or len(team) > 80:
        raise HTTPException(status_code=404, detail="Team not found")
    squad, _ = _espn_squad(team, league, block=True)
    return templates.TemplateResponse(
        request=request, name="partials/espn_squad.html",
        context={"request": request, "espn_squad": squad, "espn_squad_pending": False},
        headers={"Cache-Control": "private, max-age=300"})


@app.get("/football/player/{athlete_id}", response_class=HTMLResponse)
def football_player_page(request: Request, athlete_id: int, league: str = "pl",
                         team: str | None = None):
    """Football player profile from ESPN, by ESPN athlete id."""
    league = _football_player_league(league)
    if athlete_id <= 0:
        raise HTTPException(status_code=404, detail="Player not found")
    team_id = team if team and team.isdigit() else None
    context = _football_player_context(str(athlete_id), league, team_id)
    if context is None:
        return templates.TemplateResponse(
            request=request, name="football_player.html", status_code=404,
            context={"request": request, "not_found": True, "league": league,
                     "title": "Player not found", **league_ctx(league)})
    name = context["bio"].get("name") or (context["entry"] or {}).get("name") or "Player"
    return templates.TemplateResponse(
        request=request, name="football_player.html",
        context={"request": request, "not_found": False, "title": f"{name} · Football",
                 "topbar_title": name, **context, **league_ctx(league)})


@app.get("/football/player/{athlete_id}/career", response_class=HTMLResponse)
def football_player_career(request: Request, athlete_id: int, league: str = "pl"):
    """Career section on its own, loaded by the page when it was not cached."""
    import espn_players
    import football_player_view as view

    league = _football_player_league(league)
    if athlete_id <= 0:
        raise HTTPException(status_code=404, detail="Player not found")
    career = espn_players.athlete_career(str(athlete_id))
    tsdb, tsdb_career = _thesportsdb_backup(espn_players.athlete_profile(str(athlete_id), league))
    return templates.TemplateResponse(
        request=request, name="partials/football_player_career.html",
        context={"request": request, "career": view.career_tables(career),
                 "career_pending": False,
                 "clubs": view.annotate_moves(espn_players.career_clubs(career), tsdb_career)},
        headers={"Cache-Control": "private, max-age=300"})


@app.get("/tournament", response_class=HTMLResponse)
def tournament_page(request: Request):
    """Tournament simulator — CL knockout + PL season Monte Carlo."""

    # Build team list per league from priors
    all_teams: dict[str, list[dict]] = {}
    for league_key, league_name in [
        ("ENG-Premier League", "pl"),
        ("ESP-La Liga",        "laliga"),
        ("GER-Bundesliga",     "bundesliga"),
        ("ITA-Serie A",        "seriea"),
        ("FRA-Ligue 1",        "ligue1"),
    ]:
        data  = priors_db.get(league_key, {})
        teams = data.get("teams", {})
        ranked = sorted(teams.items(), key=lambda x: x[1]["alpha"], reverse=True)
        all_teams[league_name] = [
            {
                "name"  : t,
                "alpha" : round(v["alpha"], 3),
                "abbr"  : _KITS_PUBLIC.get(t, {}).get("abbr", t[:3].upper()),
                "fill"  : _KITS_PUBLIC.get(t, {}).get("fill", "#14b8a6"),
                "stroke": _KITS_PUBLIC.get(t, {}).get("stroke", "#fff"),
            }
            for t, v in ranked
        ]

    return templates.TemplateResponse(
        request=request, name="tournament.html",
        context={
            "request"  : request,
            "all_teams": json.dumps(all_teams),
            **league_ctx("pl"),
        }
    )



HISTORY_PAGE_SIZE = 50


def history_page_slice(finished: list, page_param: str | None) -> dict:
    """One page of finished predictions (plan P1: /history was 525 KB).

    Accuracy statistics are still computed from every row; only the table is
    paginated. Returns the template keys ``finished`` and ``history_page``.
    """
    total = len(finished)
    pages = max(1, -(-total // HISTORY_PAGE_SIZE))
    try:
        page = min(max(1, int(page_param or 1)), pages)
    except ValueError:
        page = 1
    start = (page - 1) * HISTORY_PAGE_SIZE
    return {"finished": finished[start:start + HISTORY_PAGE_SIZE],
            "history_page": {"page": page, "pages": pages, "total": total,
                             "first": start + 1 if total else 0,
                             "last": min(start + HISTORY_PAGE_SIZE, total)}}


@app.get("/history", response_class=HTMLResponse)
def history_page(request: Request):
    """Prediction history — model accuracy tracker, filterable by league."""

    # League filter from query param: ?league=pl|laliga|seriea|bundesliga|ligue1 / (all)
    league_filter = request.query_params.get("league", "all").lower()
    if league_filter not in ("all", "pl", "laliga", "seriea", "bundesliga", "ligue1"):
        league_filter = "all"

    try:
        season   = datetime.now(timezone.utc).year
        if datetime.now(timezone.utc).month < 8:
            season -= 1

        all_pred = get_all_predictions(season)
        for prediction in all_pred:
            prediction["pre_pred"] = predicted_outcome(
                prediction.get("pre_dc_home"),
                prediction.get("pre_dc_draw"),
                prediction.get("pre_dc_away"),
            )
            prediction["adj_pred"] = predicted_outcome(
                prediction.get("adj_home"),
                prediction.get("adj_draw"),
                prediction.get("adj_away"),
            )
            if prediction.get("actual_result"):
                prediction["pre_correct"] = (
                    int(prediction["pre_pred"] == prediction["actual_result"])
                    if prediction["pre_pred"] else None
                )
                # Adjusted snapshots saved at/after kickoff are not pregame
                # predictions; they are shown as unscored.
                prediction["adj_correct"] = (
                    int(prediction["adj_pred"] == prediction["actual_result"])
                    if prediction["adj_pred"]
                    and adjusted_logged_before_kickoff(prediction)
                    else None
                )

        # Apply league filter
        if league_filter == "pl":
            all_pred = [p for p in all_pred if p.get("league","pl") == "pl"]
        elif league_filter == "laliga":
            all_pred = [p for p in all_pred if p.get("league","pl") == "laliga"]
        elif league_filter == "seriea":
            all_pred = [p for p in all_pred if p.get("league","pl") == "seriea"]
        elif league_filter == "bundesliga":
            all_pred = [p for p in all_pred if p.get("league","pl") == "bundesliga"]
        elif league_filter == "ligue1":
            all_pred = [p for p in all_pred if p.get("league","pl") == "ligue1"]

        finished = [p for p in all_pred if p["actual_result"]]
        upcoming = [p for p in all_pred if not p["actual_result"]]

        # Per-league counts for tabs
        all_preds_all = get_all_predictions(season)
        pl_count  = sum(1 for p in all_preds_all if p.get("league","pl") == "pl")
        ll_count  = sum(1 for p in all_preds_all if p.get("league","pl") == "laliga")
        sa_count  = sum(1 for p in all_preds_all if p.get("league","pl") == "seriea")
        bl_count  = sum(1 for p in all_preds_all if p.get("league","pl") == "bundesliga")
        l1_count = sum(1 for p in all_preds_all if p.get("league","pl") == "ligue1")

        # Accuracy stats
        def _stats(preds):
            fin = [p for p in preds if p["actual_result"]]
            if not fin:
                return {"total_logged": len(preds), "total_finished": 0,
                        "pre_accuracy": 0, "pre_correct": 0, "pre_total": 0,
                        "adj_accuracy": 0, "adj_correct": 0, "adj_total": 0}
            pre_total   = len(fin)
            pre_correct = sum(1 for p in fin if p.get("pre_correct") == 1)
            adj_set     = [p for p in fin if p.get("adj_correct") is not None]
            adj_correct = sum(1 for p in adj_set if p.get("adj_correct") == 1)
            return {
                "total_logged"  : len(preds),
                "total_finished": pre_total,
                "pre_accuracy"  : round(pre_correct/pre_total*100,1) if pre_total else 0,
                "pre_correct"   : pre_correct,
                "pre_total"     : pre_total,
                "adj_accuracy"  : round(adj_correct/len(adj_set)*100,1) if adj_set else 0,
                "adj_correct"   : adj_correct,
                "adj_total"     : len(adj_set),
            }

        stats = _stats(all_pred)

        # Per-league stats for tab badges
        pl_preds  = [p for p in all_preds_all if p.get("league","pl") == "pl"]
        ll_preds  = [p for p in all_preds_all if p.get("league","pl") == "laliga"]
        sa_preds  = [p for p in all_preds_all if p.get("league","pl") == "seriea"]
        bl_preds  = [p for p in all_preds_all if p.get("league","pl") == "bundesliga"]
        l1_preds  = [p for p in all_preds_all if p.get("league","pl") == "ligue1"]
        pl_stats  = _stats(pl_preds)
        ll_stats  = _stats(ll_preds)
        sa_stats  = _stats(sa_preds)
        bl_stats  = _stats(bl_preds)
        l1_stats  = _stats(l1_preds)

        # Confidence band breakdown
        bands = {
            "High (>60%)"  : [],
            "Mid (40-60%)" : [],
            "Low (<40%)"   : [],
        }
        for p in finished:
            if p["pre_dc_home"] is None:
                continue
            conf = max(p["pre_dc_home"], p["pre_dc_draw"], p["pre_dc_away"])
            if conf > 60:   bands["High (>60%)"].append(p)
            elif conf >= 40: bands["Mid (40-60%)"].append(p)
            else:            bands["Low (<40%)"].append(p)

        band_stats = {}
        for label, games in bands.items():
            if not games:
                band_stats[label] = {"n": 0, "correct": 0, "pct": 0}
                continue
            correct = sum(1 for g in games if g["pre_correct"])
            band_stats[label] = {
                "n"      : len(games),
                "correct": correct,
                "pct"    : round(correct/len(games)*100, 1),
            }

        draws_actual    = sum(1 for p in finished if p["actual_result"] == "D")
        draws_predicted = sum(
            1 for p in finished
            if p["pre_dc_draw"] and
            p["pre_dc_draw"] > (p["pre_dc_home"] or 0) and
            p["pre_dc_draw"] > (p["pre_dc_away"] or 0)
        )

    except Exception as e:
        print(f"[history] error: {e}")
        stats = pl_stats = ll_stats = sa_stats = bl_stats = l1_stats = None
        finished = upcoming = []
        band_stats = {}
        draws_actual = draws_predicted = 0
        pl_count = ll_count = sa_count = bl_count = l1_count = 0
        league_filter = "all"

    return templates.TemplateResponse(
        request=request, name="history.html",
        context={
            "request"         : request,
            "stats"           : stats,
            "pl_stats"        : pl_stats,
            "ll_stats"        : ll_stats,
            "sa_stats"        : sa_stats,
            "bl_stats"        : bl_stats,
            "l1_stats"        : l1_stats,
            "pl_count"        : pl_count,
            "ll_count"        : ll_count,
            "sa_count"        : sa_count,
            "bl_count"        : bl_count,
            "l1_count"        : l1_count,
            "league_filter"   : league_filter,
            **history_page_slice(finished, request.query_params.get("page")),
            "upcoming"        : upcoming[:10],
            "band_stats"      : band_stats,
            "draws_actual"    : draws_actual,
            "draws_predicted" : draws_predicted,
            "season"          : season,
            **league_ctx(league_filter if league_filter in LEAGUE_CONTEXTS else "pl"),
        }
    )


def _stored_fixture_fallback(
    predictions: list[dict],
    league: str,
    date_from: str,
    date_to: str,
) -> list[dict]:
    """Build hub fixtures from logged predictions when the provider is unavailable."""
    fallback = []
    for prediction in predictions:
        if prediction.get("league", "pl") != league:
            continue
        kickoff_utc = prediction.get("kickoff_utc", "")
        try:
            kickoff = datetime.fromisoformat(
                kickoff_utc.replace("Z", "+00:00")
            ).astimezone(EAT)
        except (AttributeError, TypeError, ValueError):
            continue
        local_date = kickoff.date().isoformat()
        if not date_from <= local_date <= date_to:
            continue
        finished = bool(prediction.get("actual_result"))
        fallback.append({
            "match_id": str(prediction.get("match_id", "")),
            "home": prediction.get("home_team", ""),
            "away": prediction.get("away_team", ""),
            "kickoff_utc": kickoff_utc,
            "kickoff_eat": kickoff.strftime("%a %d %b · %H:%M"),
            "local_date": local_date,
            "gameweek": None,
            "status": "Finished" if finished else "Scheduled",
            "home_score": prediction.get("actual_hg") if finished else None,
            "away_score": prediction.get("actual_ag") if finished else None,
        })
    return sorted(fallback, key=lambda fixture: fixture["kickoff_utc"])


HUB_LEAGUES = {  # hub plan: the loud league cards keep their colours
    "pl": {"bg": "#3D185A", "accent": "#F9D000", "logo": "/static/logos/pl.svg", "country": "England",
           "href": "/match?league=pl", "colour_logo": False},
    "laliga": {"bg": "linear-gradient(135deg,#8B0000 0%,#C0392B 70%,#FF8C00 100%)", "accent": "#FFD700",
               "logo": "/static/logos/laliga.svg", "country": "Spain", "href": "/match?league=laliga",
               "colour_logo": False},
    "bundesliga": {"bg": "#1A1A1A", "accent": "#E74C3C", "logo": "/static/logos/bundesliga.svg",
                   "country": "Germany", "href": "/match?league=bundesliga", "colour_logo": True},
    "seriea": {"bg": "linear-gradient(135deg,#1A3A6B 0%,#2563EB 100%)", "accent": "#60A5FA",
               "logo": "/static/logos/seriea.svg", "country": "Italy", "href": "/match?league=seriea",
               "colour_logo": True},
    "ligue1": {"bg": "#003087", "accent": "#00A3E0", "logo": "/static/logos/ligue1.svg", "country": "France",
               "href": "/league/ligue1", "colour_logo": False},
}


def _hub_live_probs(row: dict) -> dict | None:
    """Our live model's probabilities for an in-play ESPN event."""
    from routes.match import _clock_minute, nn_live

    probs = nn_live(row["home"]["name"], row["away"]["name"], row["league"],
                    max(1, _clock_minute(row.get("clock"))), int(row["home"]["score"] or 0),
                    int(row["away"]["score"] or 0))
    return dict(zip(("home", "draw", "away"), probs)) if probs else None


_top_attack_cache: dict = {}


def _hub_top_attack(league: str, table: list[dict]) -> str | None:
    """The current club our Dixon-Coles model rates as the best attack
    (cached per league until the table's clubs or the priors change)."""
    from espn_lineups import MIN_NAME_SCORE, team_score

    key = (league, tuple(r["team_name"] for r in table), id(priors_db))
    if key in _top_attack_cache:
        return _top_attack_cache[key]
    teams = priors_db.get(MATCH_LEAGUES[league]["priors"], {}).get("teams", {}) if priors_db else {}
    best = None
    for row in table:
        key = max(((team_score(row["team_name"], k), k) for k in teams), default=(0.0, None))
        if key[1] and key[0] >= MIN_NAME_SCORE and (best is None or teams[key[1]]["alpha"] > best[0]):
            best = (teams[key[1]]["alpha"], row["team_name"])
    _top_attack_cache[(league, tuple(r["team_name"] for r in table), id(priors_db))] = best[1] if best else None
    return best[1] if best else None


def _hub_nba_tonight(now: datetime) -> dict | None:
    """NBA games tipping off in the next 24 hours, with our pre-game pick."""
    try:
        from nba_api_client import get_today_scoreboard, get_tomorrow_scoreboard
        from routes.nba import _enrich_game
    except Exception:
        return None
    games = []
    for game in (*get_today_scoreboard(), *get_tomorrow_scoreboard()):
        try:
            tip = datetime.fromisoformat(str(game.get("game_time_utc", "")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if not (now - timedelta(hours=3) <= tip <= now + timedelta(hours=24)):
            continue
        games.append(_enrich_game(game))
    if not games:
        return {"count": 0, "games": []}
    games.sort(key=lambda g: g.get("game_time_utc", ""))
    favourite = max(games, key=lambda g: abs(float(g.get("home_win_prob", 0.5)) - 0.5))
    fav_home = float(favourite.get("home_win_prob", 0.5)) >= 0.5
    return {"count": len(games), "games": games[:6],
            "first": games[0].get("tip_off_eat"),
            "favourite": {"name": favourite["home_full"] if fav_home else favourite["away_full"],
                          "opponent": favourite["away_full"] if fav_home else favourite["home_full"],
                          "prob": round(100 * (float(favourite["home_win_prob"]) if fav_home
                                               else float(favourite["away_win_prob"])))}}


def _hub_context() -> dict | None:
    """The redesigned hub (hub plan H2), or None to fall back to the old one
    when ESPN gives nothing at all."""
    import espn_scoreboard
    import espn_teams
    import hub_view
    import team_season
    from espn_lineups import ESPN_SLUGS
    from espn_summary_archive import season_of

    now = datetime.now(timezone.utc)
    season = season_of(now.isoformat())
    start, end = now - timedelta(days=10), now + timedelta(days=7)
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        boards = {lg: pool.submit(espn_scoreboard.window, lg, start, end) for lg in hub_view.LEAGUES}
        tables = {lg: pool.submit(espn_teams.standings, lg) for lg in hub_view.LEAGUES}
        seasons = {lg: pool.submit(team_season.league_season, ESPN_SLUGS[lg], season) for lg in hub_view.LEAGUES}
        nba = pool.submit(_hub_nba_tonight, now)
        boards = {lg: job.result() for lg, job in boards.items()}
        tables = {lg: ((job.result() or {}).get("rows") or []) for lg, job in tables.items()}
        seasons = {lg: job.result() for lg, job in seasons.items()}
        try:
            nba = nba.result()
        except Exception as exc:
            print(f"[hub] NBA tonight failed: {exc!r}")
            nba = None
    if all(board is None for board in boards.values()):
        return None
    predictions = get_all_predictions()
    rows = hub_view.all_events({lg: b or [] for lg, b in boards.items()}, predictions)
    since = f"{season}-07-01"
    form = {}
    for lg, data in seasons.items():
        for team_id, team in ((data or {}).get("teams") or {}).items():
            form[(lg, team_id)] = [m["result"] for m in team["matches"][-5:]]
    table_rows = {lg: [{**row, "form": form.get((lg, row["team_id"]), []),
                        "href": f"/league-team?league={lg}&team={quote(row['team_name'])}"} for row in rows_]
                  for lg, rows_ in tables.items()}
    europe = hub_view.across_europe(seasons)
    cards = [{**hub_view.league_card(lg, table_rows[lg], rows, hub_view.season_accuracy(predictions, lg, since),
                                     europe["league_scorers"].get(lg),
                                     _hub_top_attack(lg, table_rows[lg]), now, top=8 if lg == "pl" else 3),
              **HUB_LEAGUES[lg], "name": MATCH_LEAGUES[lg]["name"]} for lg in hub_view.LEAGUES]
    live = hub_view.live_now(rows, _hub_live_probs)
    todays = hub_view.today(rows, now)
    week = hub_view.week_forecasts(rows, now)
    return {
        "now_eat": now.astimezone(EAT).strftime("%A %d %B"),
        "season_label": f"{season}/{(season + 1) % 100:02d}",
        "cards": cards, "live": live, "today_rows": todays,
        "next_kickoff": next((r for r in rows if r["state"] == "pre" and r["date"] >= now.isoformat()[:16]), None),
        "week": week, "highlights": hub_view.results_highlights(rows, now),
        "featured": hub_view.match_of_the_day(rows, tables, now),
        "accuracy": hub_view.season_accuracy(predictions, None, since),
        "europe": europe,
        "tables": table_rows, "nba": nba,
        "football_countdowns": _football_final_matchdays(season),
        "league_names": {lg: MATCH_LEAGUES[lg]["name"] for lg in hub_view.LEAGUES},
        "league_solid": {"pl": "#3D185A", "laliga": "#C0392B", "bundesliga": "#D20515", "seriea": "#2563EB",
                         "ligue1": "#003087"},
        "updated": now.astimezone(EAT).strftime("%d %b %Y, %H:%M EAT"),
    }


@app.get("/hub/live", response_class=HTMLResponse)
def hub_live_fragment(request: Request):
    """The hub's live-now strip, polled every 45 s while matches are live."""
    import espn_scoreboard
    import hub_view

    now = datetime.now(timezone.utc)
    boards = {lg: espn_scoreboard.window(lg, now - timedelta(hours=4), now + timedelta(hours=1))
              for lg in hub_view.LEAGUES}
    rows = hub_view.all_events({lg: b or [] for lg, b in boards.items()}, get_all_predictions())
    live = hub_view.live_now(rows, _hub_live_probs)
    return templates.TemplateResponse(
        request=request, name="partials/hub_live.html",
        context={"request": request, "live": live, "league_names": {lg: MATCH_LEAGUES[lg]["name"]
                                                                    for lg in hub_view.LEAGUES}},
        headers={"Cache-Control": "no-cache"})


@app.get("/", response_class=HTMLResponse)
def hub(request: Request):
    try:
        ctx = _hub_context()
    except Exception:
        import traceback
        print("[hub] redesigned hub failed; using the older hub:")
        traceback.print_exc()
        ctx = None
    if ctx is not None:
        return templates.TemplateResponse(request=request, name="hub.html",
                                          context={"request": request, **league_ctx("pl"), **ctx})
    return _legacy_hub(request)


def _legacy_hub(request: Request):

    today_date = datetime.now(EAT).date()
    today = today_date.isoformat()

    season = today_date.year if today_date.month >= 7 else today_date.year - 1
    season_label = f"{season}/{str(season + 1)[-2:]}"
    league_stats = {}
    for league in ("pl", "laliga", "bundesliga", "seriea", "ligue1"):
        try:
            league_stats[league] = get_accuracy_stats(
                season=season, league=league
            )
        except Exception as e:
            print(f"[hub] {league} accuracy lookup error: {e}")
            league_stats[league] = None
    pl_stats = league_stats["pl"]
    ll_stats = league_stats["laliga"]
    bl_stats = league_stats["bundesliga"]
    sa_stats = league_stats["seriea"]
    l1_stats = league_stats["ligue1"]

    # Include today's games plus completed matches from the current/most recent
    # weekend so results remain visible after the final whistle.
    # Include recent matches (last 5 days) and upcoming weekend matches (next 5 days)
    # This guarantees we cover the previous weekend, today, and the upcoming weekend.
    weekend_start = (
        today_date + timedelta(days=5 - today_date.weekday())
        if today_date.weekday() < 5
        else today_date - timedelta(days=today_date.weekday() - 5)
    )
    weekend_end = weekend_start + timedelta(days=1)
    date_from = (today_date - timedelta(days=5)).isoformat()
    date_to = (today_date + timedelta(days=5)).isoformat()
    leagues = {
        "pl": {"colour": "#9B59B6"},
        "laliga": {"colour": "#E74C3C"},
        "bundesliga": {"colour": "#C0392B"},
        "seriea": {"colour": "#2563EB"},
        "ligue1": {"colour": "#00A3E0"},
    }
    fixtures_by_league = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(leagues)) as pool:
        requests = {
            pool.submit(
                get_fixtures_by_date_fd,
                MATCH_LEAGUES[league]["comp"],
                date_from,
                date_to,
            ): league
            for league in leagues
        }
        for future in concurrent.futures.as_completed(requests):
            league = requests[future]
            try:
                fixtures_by_league[league] = future.result()
            except Exception as e:
                print(f"[hub] {league} fixture fetch error: {e}")
                fixtures_by_league[league] = []

    try:
        saved_predictions = get_all_predictions()
    except Exception as e:
        print(f"[hub] saved prediction lookup error: {e}")
        saved_predictions = []

    # Provider requests can be rate-limited independently of the prediction
    # logger. Keep the hub useful by reusing the already stored fixture records
    # when a competition has no fresh provider response.
    for league in leagues:
        if fixtures_by_league.get(league):
            continue
        fallback = _stored_fixture_fallback(
            saved_predictions, league, date_from, date_to
        )
        if fallback:
            fixtures_by_league[league] = sorted(
                fallback, key=lambda fixture: fixture["kickoff_utc"]
            )
            print(
                f"[hub] {league}: using {len(fallback)} stored fixtures "
                "after provider response was unavailable"
            )

    today_matches = []
    for league, league_data in leagues.items():
        for fixture in fixtures_by_league.get(league, []):
            fixture_date = fixture.get("local_date", "")
            if fixture_date == today:
                pass
            elif weekend_start.isoformat() <= fixture_date <= weekend_end.isoformat():
                if fixture["status"] != "Finished":
                    continue
            else:
                continue

            prediction = find_pregame_prediction(
                saved_predictions,
                league=league,
                match_id=str(fixture.get("match_id", "")),
                home_team=str(fixture.get("home", "")),
                away_team=str(fixture.get("away", "")),
                kickoff_utc=str(fixture.get("kickoff_utc", "")),
                team_aliases=TEAM_NAME_ALIASES,
            )

            actual_pick_correct = None
            if prediction and fixture.get("status") == "Finished":
                actual_pick_correct = prediction_correct_for_score(
                    prediction.get("pre_dc_home"),
                    prediction.get("pre_dc_draw"),
                    prediction.get("pre_dc_away"),
                    fixture.get("home_score"),
                    fixture.get("away_score"),
                )

            today_matches.append({
                **fixture,
                "league": league,
                "league_name": MATCH_LEAGUES[league]["name"],
                "league_colour": league_data["colour"],
                "is_live": fixture["status"] in ("In Play", "Half Time"),
                "pregame_correct": actual_pick_correct,
            })

    live_matches = [fixture for fixture in today_matches if fixture["is_live"]]
    other_matches = [fixture for fixture in today_matches if not fixture["is_live"]]
    league_order = {league: index for index, league in enumerate(leagues)}

    def group_matches(matches, *, live_first=False):
        grouped = {}
        for fixture in matches:
            grouped.setdefault(fixture["league"], []).append(fixture)

        for fixtures in grouped.values():
            def fixture_order(fixture):
                try:
                    kickoff = datetime.fromisoformat(
                        fixture["kickoff_utc"].replace("Z", "+00:00")
                    ).timestamp()
                except (ValueError, TypeError):
                    kickoff = 0
                if fixture["status"] == "Finished":
                    return (1, -kickoff)
                if fixture["status"] in ("Postponed", "Cancelled"):
                    return (2, kickoff)
                return (0, kickoff)

            fixtures.sort(key=fixture_order)

        ordered_leagues = sorted(
            grouped,
            key=lambda league: (
                not any(fixture["is_live"] for fixture in grouped[league])
                if live_first else False,
                league_order[league],
            ),
        )
        return [
            {
                "league": league,
                "league_name": MATCH_LEAGUES[league]["name"],
                "league_colour": leagues[league]["colour"],
                "fixtures": grouped[league],
            }
            for league in ordered_leagues
        ]

    # Put every live match ahead of all other fixtures; within each league,
    # completed games are then shown newest-first.
    live_match_groups = group_matches(live_matches, live_first=True)
    today_match_groups = group_matches(other_matches)
    today_count_laliga = sum(
        1 for fixture in today_matches
        if fixture["league"] == "laliga" and fixture["local_date"] == today
    )
    today_counts = {
        league: sum(
            1 for fixture in today_matches
            if fixture["league"] == league and fixture["local_date"] == today
        )
        for league in leagues
    }
    live_counts = {
        league: sum(
            1 for fixture in today_matches
            if fixture["league"] == league and fixture["is_live"]
        )
        for league in leagues
    }

    # Fetch standings for hub page
    all_standings = {}
    for lg, code in [("pl", "PL"), ("laliga", "PD"), ("bundesliga", "BL1"), ("seriea", "SA"), ("ligue1", "FL1")]:
        try:
            st = get_competition_standings_fd(code)
            if lg == "pl" and not st:
                st = get_standings(season)
            all_standings[lg] = st
        except Exception as e:
            print(f"[hub] {lg} standings fetch error: {e}")
            all_standings[lg] = []

    def _team_key(name):
        return " ".join(
            str(TEAM_NAME_ALIASES.get(name, name)).casefold().split()
        )

    team_matches_cache = {}

    def _team_form_from_records(league, team, standings_row):
        team_id = standings_row.get("team_id") if standings_row else None
        competition = MATCH_LEAGUES[league].get("comp")
        if not team_id or not competition:
            return []
        cache_key = (league, team_id)
        if cache_key not in team_matches_cache:
            try:
                team_matches_cache[cache_key] = get_team_matches_fd(
                    int(team_id), competition, season=season
                )
            except Exception as e:
                print(f"[hub] {league} form lookup error for {team}: {e}")
                team_matches_cache[cache_key] = []
        return [
            match.get("result")
            for match in team_matches_cache[cache_key]
            if match.get("result") in ("W", "D", "L")
            and match.get("status") == "FINISHED"
        ][:5]

    def _fixture_form(league, team, standings_row):
        stored_form = _team_form_from_records(league, team, standings_row)
        if stored_form:
            return stored_form
        form = []
        for fixture in sorted(
            fixtures_by_league.get(league, []),
            key=lambda item: item.get("kickoff_utc", ""),
            reverse=True,
        ):
            if fixture.get("status") != "Finished":
                continue
            side = (
                "home" if _team_key(fixture.get("home", "")) == _team_key(team)
                else "away" if _team_key(fixture.get("away", "")) == _team_key(team)
                else None
            )
            if not side:
                continue
            home_score = fixture.get("home_score")
            away_score = fixture.get("away_score")
            if home_score is None or away_score is None:
                continue
            won = home_score > away_score if side == "home" else away_score > home_score
            drawn = home_score == away_score
            form.append("D" if drawn else "W" if won else "L")
            if len(form) == 5:
                break
        return form

    featured_by_league = {}
    for lg in leagues:
        candidates = fixtures_by_league.get(lg, [])
        if not candidates:
            continue
        upcoming = [
            fixture for fixture in candidates
            if fixture.get("status") not in ("Finished", "Postponed", "Cancelled")
        ]
        fixture = (upcoming or candidates)[0]
        standings_by_team = {
            _team_key(row.get("team_name", "")): row
            for row in all_standings.get(lg, [])
        }
        prediction = find_pregame_prediction(
            saved_predictions,
            league=lg,
            match_id=str(fixture.get("match_id", "")),
            home_team=str(fixture.get("home", "")),
            away_team=str(fixture.get("away", "")),
            kickoff_utc=str(fixture.get("kickoff_utc", "")),
            team_aliases=TEAM_NAME_ALIASES,
        )
        probabilities = (
            [prediction.get(key) for key in
             ("pre_dc_home", "pre_dc_draw", "pre_dc_away")]
            if prediction else None
        )
        if not probabilities or any(value is None for value in probabilities):
            try:
                probabilities = dc_pregame(
                    fixture["home"], fixture["away"], MATCH_LEAGUES[lg]["priors"]
                )
            except Exception as e:
                print(f"[hub] {lg} featured prediction error: {e}")
                probabilities = None
        if probabilities:
            total = sum(max(float(value), 0.0) for value in probabilities)
            probabilities = [
                round(max(float(value), 0.0) / total * 100, 1)
                for value in probabilities
            ] if total else [0.0, 0.0, 0.0]
            probabilities[-1] = round(100.0 - sum(probabilities[:-1]), 1)
        else:
            probabilities = [None, None, None]
        home_row = standings_by_team.get(_team_key(fixture.get("home", "")), {})
        away_row = standings_by_team.get(_team_key(fixture.get("away", "")), {})
        featured_by_league[lg] = {
            **fixture,
            "league": lg,
            "league_name": MATCH_LEAGUES[lg]["name"],
            "home_position": home_row.get("position"),
            "away_position": away_row.get("position"),
            "home_crest": home_row.get("crest", ""),
            "away_crest": away_row.get("crest", ""),
            "home_form": _fixture_form(
                lg, fixture.get("home", ""), home_row
            ),
            "away_form": _fixture_form(
                lg, fixture.get("away", ""), away_row
            ),
            "probabilities": probabilities,
            "odds": [
                round(100.0 / value, 2) if value else None
                for value in probabilities
            ],
        }

    return templates.TemplateResponse(
        request=request, name="index.html",
        context={
            "request"         : request,
            "league"          : "pl",
            "league_code"     : "PL",
            "season_label"    : season_label,
            "all_standings"   : all_standings,
            "featured_by_league": featured_by_league,
            "pl_stats"        : pl_stats,
            "ll_stats"        : ll_stats,
            "bl_stats"        : bl_stats,
            "sa_stats"        : sa_stats,
            "l1_stats"        : l1_stats,
            "today_matches"   : today_matches,
            "live_match_groups": live_match_groups,
            "today_match_groups": today_match_groups,
            "today"           : today,
            "today_count_laliga": today_count_laliga,
            "today_counts"     : today_counts,
            "live_counts"      : live_counts,
            "football_countdowns": _football_final_matchdays(season),
            "live_count"      : 0,
            "live_count_pl"   : 0,
        }
    )


@app.get("/league/{league_key}", response_class=HTMLResponse)
def league_page(request: Request, league_key: str):
    """
    League dashboard router.
    Premier League, La Liga, Serie A and Bundesliga share the match dashboard.
    Other leagues show their development status.
    """

    if league_key not in LEAGUE_CONTEXTS:
        return RedirectResponse(url="/")

    if league_key in MATCH_LEAGUES:
        return RedirectResponse(
            url=f"/match?league={league_key}",
            status_code=302,
        )
    return RedirectResponse(url="/", status_code=302)


async def football_league_dashboard(request: Request, league_key: str):
    """League overview with recent scores, today's fixtures and DC predictions."""
    league_cfg = MATCH_LEAGUES[league_key]
    priors = priors_db.get(league_cfg["priors"], {})
    teams = priors.get("teams", {})
    meta = priors.get("meta", {})
    today_date = datetime.now(EAT).date()
    yesterday_date = today_date - timedelta(days=1)

    recent_matches = []
    try:
        recent_matches = get_fixtures_by_date_fd(
            league_cfg["comp"],
            date_from=yesterday_date.isoformat(),
            date_to=today_date.isoformat(),
        )
    except Exception as e:
        print(f"[{league_key}] recent fixture fetch error: {e}")

    upcoming_raw = []
    try:
        upcoming_raw = get_upcoming_fixtures_fd(
            league_cfg["comp"], max_fixtures=50
        )
    except Exception as e:
        print(f"[{league_key}] upcoming fixture fetch error: {e}")

    current_team_names = {
        TEAM_NAME_ALIASES.get(fixture[side], fixture[side])
        for fixture in upcoming_raw
        for side in ("home", "away")
        if fixture.get(side)
    }
    _set_current_league_roster(league_key, current_team_names)

    def enrich_fixture(fixture):
        dc = dc_pregame(fixture["home"], fixture["away"], league_cfg["priors"])
        home_key = TEAM_NAME_ALIASES.get(fixture["home"], fixture["home"])
        away_key = TEAM_NAME_ALIASES.get(fixture["away"], fixture["away"])
        return {
            **fixture,
            "status": fixture.get("status", "Not Started"),
            "home_score": fixture.get("home_score"),
            "away_score": fixture.get("away_score"),
            "dc_home": dc[0] if dc else None,
            "dc_draw": dc[1] if dc else None,
            "dc_away": dc[2] if dc else None,
            "pred": (
                "H" if dc and dc[0] >= dc[1] and dc[0] >= dc[2]
                else "D" if dc and dc[1] >= dc[2]
                else "A"
            ) if dc else None,
            "home_has_prior": home_key in teams,
            "away_has_prior": away_key in teams,
        }

    yesterday_matches = [
        enrich_fixture(match) for match in recent_matches
        if match["local_date"] == yesterday_date.isoformat()
    ]
    today_by_id = {
        match["match_id"]: enrich_fixture(match)
        for match in recent_matches
        if match["local_date"] == today_date.isoformat()
    }
    for fixture in upcoming_raw:
        if (
            fixture.get("local_date") == today_date.isoformat()
            and fixture["match_id"] not in today_by_id
        ):
            today_by_id[fixture["match_id"]] = enrich_fixture(fixture)

    today_matches = sorted(
        today_by_id.values(), key=lambda fixture: fixture.get("kickoff_utc", "")
    )
    upcoming = [
        enrich_fixture(fixture) for fixture in upcoming_raw
        if fixture.get("local_date", "") > today_date.isoformat()
    ][:15]
    trained_seasons = meta.get("trained_on_seasons", [])

    return templates.TemplateResponse(
        request=request,
        name="league_dashboard.html",
        context={
            "request": request,
            **league_ctx(league_key),
            "league_key": league_key,
            "title": league_cfg["name"],
            "country": {
                "bundesliga": "Germany",
                "seriea": "Italy",
                "ligue1": "France",
            }.get(league_key, "England" if league_key == "pl" else "Spain"),
            "history_href": f"/history?league={league_key}",
            "today": today_date.isoformat(),
            "yesterday": yesterday_date.isoformat(),
            "today_matches": today_matches,
            "yesterday_matches": yesterday_matches,
            "upcoming": upcoming,
            "team_count": len(teams),
            "home_advantage": round(meta.get("gamma_home_advantage", 1.0), 3),
            "trained_seasons": ", ".join(trained_seasons),
            "fallback_fixture_count": sum(
                not (fixture["home_has_prior"] and fixture["away_has_prior"])
                for fixture in today_matches + yesterday_matches + upcoming
            ),
        },
    )


async def laliga_dashboard(request: Request):
    """
    La Liga dashboard — upcoming fixtures with DC odds,
    today's matches, accuracy stats, team map link.
    Fixture source: football-data.org /competitions/PD/matches
    DC odds: ESP-La Liga priors from v4_priors.json
    """

    LL_KEY = "ESP-La Liga"
    EAT    = timezone(timedelta(hours=3))
    today  = datetime.now(EAT).date().isoformat()

    # Recent fixtures include finished matches and scores; upcoming stays scheduled-only.
    yesterday_date = datetime.now(EAT).date() - timedelta(days=1)
    today_date = datetime.now(EAT).date()
    recent_matches = []
    try:
        recent_matches = get_fixtures_by_date_fd(
            PD_CODE,
            date_from=yesterday_date.isoformat(),
            date_to=today_date.isoformat(),
        )
    except Exception as e:
        print(f"[laliga] recent fixture fetch error: {e}")

    yesterday_matches = [
        match for match in recent_matches
        if match["local_date"] == yesterday_date.isoformat()
    ]
    today_matches = [
        match for match in recent_matches
        if match["local_date"] == today_date.isoformat()
    ]

    # Upcoming La Liga fixtures
    upcoming_raw = []
    try:
        upcoming_raw = get_upcoming_fixtures_fd(PD_CODE, max_fixtures=20)
    except Exception as e:
        print(f"[laliga] fixture fetch error: {e}")

    # Enrich with DC odds
    upcoming = []
    for f in upcoming_raw:
        dc = dc_pregame(f["home"], f["away"], LL_KEY)
        upcoming.append({
            **f,
            "dc_home": dc[0] if dc else None,
            "dc_draw": dc[1] if dc else None,
            "dc_away": dc[2] if dc else None,
            "pred"   : ("H" if dc and dc[0]>dc[1] and dc[0]>dc[2]
                        else "D" if dc and dc[1]>dc[2] else "A") if dc else None,
        })

    weekend_start = (
        today_date + timedelta(days=5 - today_date.weekday())
        if today_date.weekday() < 5
        else today_date - timedelta(days=today_date.weekday() - 5)
    )
    weekend_end = weekend_start + timedelta(days=1)
    future = [
        fixture for fixture in upcoming
        if today < fixture.get("local_date", fixture.get("kickoff_utc", "")[:10])
        and weekend_start.isoformat()
        <= fixture.get("local_date", fixture.get("kickoff_utc", "")[:10])
        <= weekend_end.isoformat()
    ]

    # La Liga accuracy from predictions DB (season=2025, league tagged laliga)
    ll_stats = None
    try:
        ll_stats = get_accuracy_stats(season=2025)
    except Exception:
        pass

    return templates.TemplateResponse(
        request=request, name="laliga_dashboard.html",
        context={
            "request"      : request,
            **league_ctx("laliga"),
            "today_matches": today_matches,
            "yesterday_matches": yesterday_matches,
            "upcoming"     : future[:15],
            "ll_stats"     : ll_stats,
            "today"        : today,
            "yesterday"    : yesterday_date.isoformat(),
        }
    )
