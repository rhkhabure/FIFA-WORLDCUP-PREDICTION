"""Mobile layout audit with headless Chromium (plan Phase 8, M).

For each page and phone width, records:
  * horizontal overflow of the page and the elements that cause it
    (content inside a horizontally scrollable container is not counted);
  * visible text smaller than 12 px and 14 px;
  * tap targets (links, buttons, inputs, clickable elements) under 24 px
    (WCAG 2.2 AA minimum) and under 44 px (plan target);
  * Content-Security-Policy violations the browser reports (the policy is
    report-only, so they show up as console messages);
  * a full-page screenshot.

Run against the local app with the tooling venv (Playwright):
    .venv-train/Scripts/python v4_web/scripts/mobile_audit.py --out <dir>
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

WIDTHS = (360, 390, 430)
PAGES = (
    "/", "/match?league=pl", "/match?league=laliga", "/match?league=bundesliga",
    "/teams", "/teams/laliga", "/teams/seriea", "/history", "/tournament",
    "/nba", "/nba/teams", "/nba/history", "/nba/team/1610612738",
    # NBA match dashboard (match plan M5): a finished game; old links resolve by id.
    "/nba/match?game_id=0022600327",
    "/about", "/privacy", "/terms", "/disclaimer", "/data-sources", "/accessibility", "/contact",
    # Football player pages (player page plan F5): striker, midfielder,
    # goalkeeper, La Liga; and a team page with the ESPN squad card.
    "/player?name=Erling%20Haaland&team=Manchester%20City&league=pl",
    "/player?name=Xaver%20Schlager&team=Nottingham%20Forest&league=pl",
    "/player?name=David%20Raya&team=Arsenal&league=pl",
    "/player?name=Lamine%20Yamal&team=Barcelona&league=laliga",
    "/league-team?league=laliga&team=Barcelona",
)

PROBE = r"""
() => {
  const vw = window.innerWidth;
  const visible = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  // Inside a horizontally scrollable container, wide content is intended.
  const inScroller = el => { for (let p = el.parentElement; p; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll') return true; }
      return false; };
  const clippedBy = el => { for (let p = el.parentElement; p; p = p.parentElement) {
      const o = getComputedStyle(p).overflowX; if (o === 'auto' || o === 'scroll') return null;
      if (o === 'hidden' || o === 'clip') return p; }
      return null; };
  const label = el => { let s = el.tagName.toLowerCase(); if (el.id) s += '#' + el.id;
      if (el.className && typeof el.className === 'string') s += '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.');
      return s; };
  const over = new Set();
  for (const el of document.body.querySelectorAll('*')) {
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect();
    if (r.right > vw + 1 && !inScroller(el)) over.add(el);
  }
  // Content cut off by an overflow:hidden ancestor that itself sits inside
  // the viewport: the "compressed" look the page-level check cannot see.
  let clipped = 0; const clipEx = new Map();
  for (const el of document.body.querySelectorAll('*')) {
    if (!visible(el)) continue;
    const r = el.getBoundingClientRect(); const box = clippedBy(el);
    if (!box) continue;
    const b = box.getBoundingClientRect();
    if (r.right > b.right + 2 || r.left < b.left - 2) {
      clipped++; clipEx.set(label(box), (clipEx.get(label(box)) || 0) + 1); }
  }
  // keep the outermost offenders only (their children overflow with them)
  const outer = [...over].filter(el => !over.has(el.parentElement)).slice(0, 12)
      .map(el => { const r = el.getBoundingClientRect(); return {el: label(el), right: Math.round(r.right), w: Math.round(r.width)}; });
  let small12 = 0, small14 = 0; const smallEx = new Map();
  for (const el of document.body.querySelectorAll('*')) {
    const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim().length > 1);
    if (!own || !visible(el)) continue;
    const fs = parseFloat(getComputedStyle(el).fontSize);
    if (fs < 14) { small14++; if (fs < 12) { small12++; const k = label(el) + ' ' + fs + 'px'; smallEx.set(k, (smallEx.get(k) || 0) + 1); } }
  }
  let tap24 = 0, tap44 = 0; const tapEx = new Map();
  for (const el of document.body.querySelectorAll('a, button, input, select, textarea, [onclick], [role=button]')) {
    if (!visible(el)) continue;
    // A link stretched over its row with an absolute ::after (squad lists)
    // is tapped over the row's box, not its own.
    const stretched = getComputedStyle(el, '::after').position === 'absolute' && el.offsetParent;
    const r = (stretched ? el.offsetParent : el).getBoundingClientRect(); const m = Math.min(r.width, r.height);
    if (m < 44) { tap44++; if (m < 24) { tap24++; const k = label(el) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height);
        tapEx.set(k, (tapEx.get(k) || 0) + 1); } }
  }
  const top = m => [...m.entries()].sort((a, b) => b[1] - a[1]).slice(0, 8).map(([k, v]) => `${v}x ${k}`);
  return {scrollWidth: document.documentElement.scrollWidth, viewport: vw,
          overflow_px: Math.max(0, document.documentElement.scrollWidth - vw),
          overflow_elements: outer, clipped_elements: clipped, clipped_examples: top(clipEx), text_under_12: small12, text_under_14: small14, text_under_12_examples: top(smallEx),
          tap_under_24: tap24, tap_under_44: tap44, tap_under_24_examples: top(tapEx)};
}
"""


def slug(path: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", path.lower()).strip("_") or "home"


def main() -> int:
    from playwright.sync_api import sync_playwright

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--pages", nargs="*", default=list(PAGES))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    results = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for width in WIDTHS:
            context = browser.new_context(viewport={"width": width, "height": 800},
                                          device_scale_factor=2, is_mobile=True, has_touch=True)
            page = context.new_page()
            csp: list[str] = []
            page.on("console", lambda msg: csp.append(msg.text[:200])
                    if "Content Security Policy" in msg.text else None)
            for path in args.pages:
                try:
                    csp.clear()
                    page.goto(args.base + path, wait_until="networkidle", timeout=60000)
                    page.wait_for_timeout(400)
                    data = page.evaluate(PROBE)
                    shot = args.out / f"{slug(path)}_{width}.png"
                    page.screenshot(path=str(shot), full_page=True)
                    results.append({"page": path, "width": width, **data, "csp_violations": list(csp),
                                    "screenshot": shot.name})
                    print(f"{width}px {path}: overflow {data['overflow_px']}px, clipped {data['clipped_elements']}, text<12 {data['text_under_12']}, "
                          f"tap<24 {data['tap_under_24']}, tap<44 {data['tap_under_44']}, csp {len(csp)}", flush=True)
                except Exception as exc:
                    results.append({"page": path, "width": width, "error": str(exc)[:200]})
                    print(f"{width}px {path}: ERROR {exc}", flush=True)
            context.close()
        browser.close()
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "base": args.base, "results": results}
    (args.out / "mobile_audit.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
