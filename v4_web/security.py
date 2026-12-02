"""Small security helpers shared by the FastAPI application and routes."""

from __future__ import annotations

import secrets

from fastapi import HTTPException, Request

from config import get_env


def allowed_hosts() -> list[str]:
    """Return configured hostnames, with safe local-development defaults."""
    configured = get_env("ALLOWED_HOSTS")
    if configured:
        return [host.strip() for host in configured.split(",") if host.strip()]
    return ["localhost", "127.0.0.1", "testserver"]


def require_admin(request: Request) -> None:
    """Require a configured bearer token for operational endpoints."""
    expected = get_env("ADMIN_API_TOKEN")
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Administrative endpoints are not configured",
        )

    scheme, _, supplied = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not supplied or not secrets.compare_digest(
        supplied.strip(), expected
    ):
        raise HTTPException(
            status_code=401,
            detail="Administrative authorization required",
            headers={"WWW-Authenticate": "Bearer"},
        )


# ── Request protection (plan Phase 8, S2) ───────────────────────────────────

import threading
import time
from collections import deque
from urllib.parse import urlsplit

LOOPBACK = {"127.0.0.1", "::1", "localhost"}

# (bucket, max requests, window seconds). First match wins.
RATE_RULES: tuple[tuple[str, tuple[str, ...], tuple[str, ...], int, int], ...] = (
    # name,      methods,          path prefixes,                               limit, window
    ("simulate", ("POST",),         ("/api/simulate/",),                         3,   60),
    ("vote",     ("POST",),         ("/api/fan-vote/", "/nba/api/fan-vote/"),    10,  60),
    ("csp",      ("POST",),         ("/csp-report",),                            30,  60),
    ("crest",    ("GET", "HEAD"),   ("/crest/",),                                300, 60),
    ("json",     ("GET", "HEAD"),   ("/live/", "/nba/live/", "/nba/curve/", "/nba/flow/",
                                     "/nba/lineup/", "/api/", "/nba/api/"),      60,  60),
)
PAGE_RULE = ("page", 120, 60)
EXEMPT_PREFIXES = ("/static/", "/health")


def client_ip(request: Request) -> str:
    """The visitor's address. Behind the Cloudflare tunnel every request
    arrives from loopback with ``CF-Connecting-IP``; only then is it trusted."""
    peer = request.client.host if request.client else ""
    forwarded = request.headers.get("cf-connecting-ip", "").strip()
    if peer in LOOPBACK and forwarded:
        return forwarded
    return peer


def is_local_operator(request: Request) -> bool:
    """A direct request on this machine (not through the tunnel)."""
    peer = request.client.host if request.client else ""
    return peer in LOOPBACK and not request.headers.get("cf-connecting-ip")


def rate_bucket(method: str, path: str) -> tuple[str, int, int] | None:
    if path.startswith(EXEMPT_PREFIXES):
        return None
    for name, methods, prefixes, limit, window in RATE_RULES:
        if method in methods and path.startswith(prefixes):
            return name, limit, window
    if method in ("GET", "HEAD"):
        return PAGE_RULE
    return ("other", 30, 60)


class RateLimiter:
    """Sliding-window counter per (bucket, client). In-process and in-memory,
    which fits a single-server app; limits reset on restart."""

    def __init__(self, max_clients: int = 20_000):
        self._hits: dict[tuple[str, str], deque] = {}
        self._lock = threading.Lock()
        self._max_clients = max_clients

    def check(self, bucket: str, client: str, limit: int, window: int,
              now: float | None = None) -> int:
        """0 if allowed (and recorded), else seconds until a slot frees."""
        now = time.monotonic() if now is None else now
        key = (bucket, client)
        with self._lock:
            hits = self._hits.get(key)
            if hits is None:
                if len(self._hits) >= self._max_clients:
                    self._prune(now)
                hits = self._hits[key] = deque()
            while hits and now - hits[0] >= window:
                hits.popleft()
            if len(hits) >= limit:
                return max(1, int(window - (now - hits[0])) + 1)
            hits.append(now)
            return 0

    def _prune(self, now: float) -> None:
        stale = [k for k, h in self._hits.items() if not h or now - h[-1] > 300]
        for k in stale:
            del self._hits[k]


def origin_ok(request: Request, hosts: list[str]) -> bool:
    """POSTs must come from our own pages: Origin (or Referer) host must be
    this site's host or a configured allowed host."""
    source = request.headers.get("origin") or request.headers.get("referer") or ""
    if not source or source == "null":
        return False
    source_host = (urlsplit(source).hostname or "").lower()
    own = (request.headers.get("host") or "").split(":")[0].lower()
    allowed = {own, *(h.lower() for h in hosts if h and not h.startswith("*"))}
    wildcard = [h[1:].lower() for h in hosts if h.startswith("*.")]
    return source_host in allowed or any(source_host.endswith(w) for w in wildcard)


# Report-only first (plan S2): inline scripts and ~500 inline event handlers
# exist, so 'unsafe-inline' stays until they move to files; the policy still
# blocks third-party scripts, framing, plugins and foreign form targets.
CSP_IMAGE_HOSTS = (
    "https://cdn.nba.com", "https://crests.football-data.org", "https://flagcdn.com",
    "https://www.thesportsdb.com", "https://r2.thesportsdb.com", "https://a.espncdn.com",
    "https://api.bigballsdata.com", "https://resources.premierleague.com",
)


def content_security_policy() -> str:
    return "; ".join((
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: " + " ".join(CSP_IMAGE_HOSTS),
        "font-src 'self'",
        "connect-src 'self'",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "object-src 'none'",
        "report-uri /csp-report",
    ))
