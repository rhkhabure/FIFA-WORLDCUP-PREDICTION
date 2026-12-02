"""Plan S2: rate limits, same-origin POSTs, CSP header and report counting,
simulation guard."""

import asyncio
import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from starlette.requests import Request
from starlette.responses import Response

import security


def make_request(path="/", method="GET", peer="203.0.113.5", headers=None, body=b""):
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    if not any(k == b"host" for k, _ in raw):
        raw.append((b"host", b"odds.example"))

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    import main
    return Request({"type": "http", "method": method, "path": path, "query_string": b"",
                    "headers": raw, "scheme": "https", "server": ("odds.example", 443),
                    "client": (peer, 5555), "app": main.app, "root_path": ""}, receive)


class RateLimiterTests(unittest.TestCase):
    def test_sliding_window(self):
        rl = security.RateLimiter()
        self.assertEqual([rl.check("b", "ip", 3, 60, now=t) for t in (0, 1, 2)], [0, 0, 0])
        self.assertGreater(rl.check("b", "ip", 3, 60, now=3), 0)
        self.assertEqual(rl.check("b", "other", 3, 60, now=3), 0)      # per client
        self.assertEqual(rl.check("b", "ip", 3, 60, now=61), 0)         # window moved

    def test_buckets(self):
        self.assertEqual(security.rate_bucket("POST", "/api/simulate/cl")[0], "simulate")
        self.assertEqual(security.rate_bucket("POST", "/nba/api/fan-vote/1")[0], "vote")
        self.assertEqual(security.rate_bucket("GET", "/nba/live/1")[0], "json")
        self.assertEqual(security.rate_bucket("GET", "/crest/Arsenal")[0], "crest")
        self.assertEqual(security.rate_bucket("GET", "/history")[0], "page")
        self.assertIsNone(security.rate_bucket("GET", "/static/theme.css"))
        self.assertIsNone(security.rate_bucket("GET", "/health/live"))


class ClientIdentityTests(unittest.TestCase):
    def test_cloudflare_header_trusted_only_from_loopback(self):
        tunnel = make_request(peer="127.0.0.1", headers={"CF-Connecting-IP": "198.51.100.7"})
        self.assertEqual(security.client_ip(tunnel), "198.51.100.7")
        self.assertFalse(security.is_local_operator(tunnel))
        spoofed = make_request(peer="203.0.113.5", headers={"CF-Connecting-IP": "1.1.1.1"})
        self.assertEqual(security.client_ip(spoofed), "203.0.113.5")
        self.assertTrue(security.is_local_operator(make_request(peer="127.0.0.1")))


class OriginTests(unittest.TestCase):
    def test_same_origin_only(self):
        self.assertTrue(security.origin_ok(make_request(headers={"Origin": "https://odds.example"}), []))
        self.assertTrue(security.origin_ok(make_request(headers={"Referer": "https://odds.example/match"}), []))
        self.assertFalse(security.origin_ok(make_request(headers={"Origin": "https://evil.example"}), []))
        self.assertFalse(security.origin_ok(make_request(), []))
        self.assertTrue(security.origin_ok(make_request(headers={"Origin": "https://a.trycloudflare.com"}),
                                           ["*.trycloudflare.com"]))


class MiddlewareTests(unittest.TestCase):
    def run_guard(self, request):
        import main

        async def ok(_):
            return Response("ok")
        return asyncio.run(main.request_guard(request, ok))

    def test_simulation_rate_limited_then_429(self):
        import main
        main._rate_limiter = security.RateLimiter()
        codes = [self.run_guard(make_request("/api/simulate/pl", "POST",
                                             headers={"Origin": "https://odds.example"})).status_code
                 for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 429])
        self.assertGreaterEqual(main.app.state.metrics["security"]["rate_limited"]["simulate"], 1)

    def test_cross_site_post_rejected_and_local_operator_not_limited(self):
        import main
        main._rate_limiter = security.RateLimiter()
        self.assertEqual(self.run_guard(make_request("/api/fan-vote/1", "POST",
                                                     headers={"Origin": "https://evil.example"})).status_code, 403)
        local = [self.run_guard(make_request("/history", peer="127.0.0.1")).status_code for _ in range(130)]
        self.assertEqual(set(local), {200})

    def test_csp_report_only_header_and_report_counting(self):
        import main

        async def ok(_):
            return Response("ok")
        response = asyncio.run(main.security_headers(make_request("/"), ok))
        policy = response.headers["content-security-policy-report-only"]
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertIn("script-src 'self'", policy)
        body = json.dumps({"csp-report": {"effective-directive": "script-src",
                                          "blocked-uri": "https://evil.example/x.js"}}).encode()
        main.app.state.metrics["security"]["csp_reports"].clear()
        asyncio.run(main.csp_report(make_request("/csp-report", "POST", body=body)))
        self.assertEqual(main.app.state.metrics["security"]["csp_reports"],
                         {"script-src evil.example": 1})


class SimulationGuardTests(unittest.TestCase):
    def test_cache_and_busy(self):
        from routes import match as m
        m._sim_cache.clear()
        calls = []
        first = m.run_simulation_guarded("k", lambda: calls.append(1) or {"ok": 1})
        second = m.run_simulation_guarded("k", lambda: calls.append(1) or {"ok": 2})
        self.assertEqual((first, second, len(calls)), (({"ok": 1}, 200), ({"ok": 1}, 200), 1))
        self.assertTrue(m._sim_slot.acquire(blocking=False))     # someone else is running
        try:
            self.assertEqual(m.run_simulation_guarded("other", lambda: {"ok": 3})[1], 429)
        finally:
            m._sim_slot.release()
        m.run_simulation_guarded("err", lambda: {"error": "x"})
        self.assertNotIn("err", m._sim_cache)                     # errors are not cached

    def test_cl_input_validation(self):
        from routes import match as m
        bad = make_request("/api/simulate/cl", "POST", body=json.dumps({"teams": ["A"] * 16}).encode())
        self.assertEqual(asyncio.run(m.api_simulate_cl(bad)).status_code, 400)


if __name__ == "__main__":
    unittest.main()
