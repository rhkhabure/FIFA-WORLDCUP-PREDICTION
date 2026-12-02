# Phase 8 plan — security, performance, information pages, mobile and distribution

Status: **approved with owner decisions D1–D6 (2026-12-02, see §9)**. Steps run as reviewed batches.


Phases 1–7 are complete as engineering work. What is still running needs data
and time rather than code:
- **WS7 closure check:** drift measured on at least 30 games of live vectors.
- **Phase 7 monitoring windows:** NBA live v4 to 23 December and football live
  v5 to 30 December, checked daily by the scheduled monitor.
- **Re-runs:** the P6.1 and P6.2 evaluations, from about 16 December.

This plan runs alongside them.

---

## 1. What we measured first (2026-12-02, laptop, warm server)

| Finding | Evidence | Why it matters |
|---|---|---|
| Home page is slow on every request | `/` first byte 2.1–2.2 s warm, 6–25 s cold; `/match?league=laliga` 2.1 s; `/match?league=pl` 0.04–0.10 s; `/nba` 0.03 s | Something in the home and La Liga paths waits on an upstream call on every request. The BBS client alone is cached, so the slow call has not been identified yet. |
| Crest proxy blocks the server | `/crest/{team}` uses blocking `urllib` inside an `async` route, with a 5 s timeout and no server-side cache; about 20 crests per match page | While it waits, every other request waits too. This is a likely cause of "parts appear after the page loads". |
| Images load late | Home: 120 images, 107 hot-linked from external hosts, 6 lazy. NBA hub: 109 external images | Images pop in, and layout shifts while they do. |
| Third-party fonts and icons | Every page loads Google Fonts and the Tabler icon font from jsDelivr | They block rendering, so icons appear late. They also send each visitor's IP address to Google and jsDelivr. |
| `/history` is heavy | 522 KB of HTML in one response | Slow on phones. |
| Simulation endpoints are open | `POST /api/simulate/cl` and `/api/simulate/pl` run 10,000 Monte Carlo simulations with no limit or authentication | A few requests a second can saturate the CPU. |
| Existing security controls | Trusted-host check; headers (`nosniff`, `DENY` framing, referrer policy, permissions policy, HSTS on https); bearer token on `/admin/*`; gzip; Jinja autoescape | A good base. Missing: Content-Security-Policy, rate limiting, bot controls and encryption at rest. |
| Secrets | `.env` with real keys is in pushed git history (commits `cb06c90`, `279ebfb`) | The keys must be treated as public until rotated. |
| Server runs with `--reload` | The running app reloaded half-edited code during P6.5 | That is a development mode; normal running needs a separate command. |
| Information pages are thin | About 32, Contact 20, Disclaimer 24, Accessibility 32, Data sources 49, Privacy 69 and Terms 70 lines of template | They read as placeholders. |
| Little mobile-specific CSS | `theme.css` has 7 media queries; some tables and strips are dense on phones | Matches the "too compressed on phone" report. |
| Size of a bundled app | torch (CPU) is about 1 GB installed; the NBA Kaggle databases are 6.4 GB | Both affect whether an .exe is practical. |

---

## 2. Scope (what is in, what is out)

**In scope**
- Protecting our own data (prediction and evidence databases, backups,
  secrets) and the running site against common web attacks, abuse and bulk
  scraping.
- Speed: server response, page rendering and model inference.
- The seven information pages: content and design.
- Mobile layout from 360 to 430 px wide.
- How the app reaches people: a desktop app (.exe), an installable web app,
  or the site served from the laptop.

**Out of scope for this phase**
- New prediction features or model changes (Phase 7 monitoring continues
  separately).
- Paid infrastructure, unless the owner approves it (see the decisions in §9).
- Legal sign-off: we draft the Terms, Privacy and Disclaimer pages; a lawyer
  should review them before wide public launch.
- Native mobile apps (App Store or Play Store).

**Threat model.** These are what we defend against, in this order:
1. **Leaked or stolen secrets:** the API keys, the admin token, and a
   laptop backup copied off the machine.
2. **Abuse of open endpoints:** CPU-heavy simulation calls, the crest proxy,
   the JSON live endpoints polled by bots, and fan-vote stuffing.
3. **Bulk scraping:** someone copying predictions at scale.
4. **Web attacks:**
   - XSS through any reflected parameter;
   - CSRF on the POST endpoints;
   - host-header and open-redirect tricks;
   - dependency vulnerabilities.
5. **Data loss or tampering:** disk failure, accidental overwrite, a bad
   migration.

We do not try to stop a determined, well-funded attacker or a nation-state.
Scraping can be made expensive and noticeable, not impossible: anything a
browser can see, a scraper can see.

---

## 3. Workstreams

Each item states what we do, why, and how.

### S — Security and data protection

**S0. Urgent hygiene (first; small).**
- **Rotate keys.** Rotate all keys found in git history: `FOOTBALLDATA_ORG_KEY`,
  `API_FOOTBALL_KEY`, `PARSE_BOT_KEY` and `BBS_API_KEY`. Only the owner can do
  this at each provider. *Why:* leaked keys are the cheapest attack.
- **History rewrite (decision D5).** Purging the history removes the copies.
  It changes every commit hash, so the owner decides; rotating is enough
  security on its own.
- **Separate dev and run modes.** Add `run_app.ps1`, which runs uvicorn
  without `--reload`, binds to `127.0.0.1`, and is used for normal running.
  `--reload` stays for development only.
- **`/nba/debug`.** Move it behind the admin token (it returns 503 today
  because no token is set).

**S1. Data at rest.**
- **Disk encryption.** Check whether Windows Device Encryption or BitLocker is
  on for `C:`. If not, turn it on: it protects the databases, backups and
  `.env` if the laptop is lost. *Why:* it is the biggest gain for the least
  work, and covers everything.
- **Off-laptop backups.** Encrypt any backup copy that leaves the laptop
  (cloud or USB) with AES-256 (7-Zip, or `age`). Add an `--encrypt` option to
  `backup_databases.py`. *Why:* backups are full copies of the evidence.
- **No database-level encryption (SQLCipher).** We do not plan it: with disk
  encryption it adds a key-management problem for little gain on a single
  machine. We revisit it if the databases ever live on a server.
- **Secrets.** Keep secrets in `.env` (git-ignored). Add a pre-commit secret
  scan (`gitleaks`) and a CI check so a key cannot be committed again.

**S2. Application hardening.**
- **Rate limiting** per IP (a small in-process limiter, or `slowapi`):
  - simulations: 3/min;
  - fan votes: 10/min;
  - live JSON endpoints: 60/min;
  - pages: 120/min.

  The limiter answers `429` with `Retry-After`.
- **Simulation cache:** reuse the result for the same inputs for 10 minutes,
  and cap concurrent simulation runs at 1.
- **Content-Security-Policy.** Allow scripts only from our own host (inline
  scripts move to files or get a nonce) and images only from our host plus
  the crest cache. This becomes practical after P1 self-hosts the fonts and
  icons.
- **CSRF and origin checks** on every POST: check the `Origin` header and
  require JSON content type.
- **Crest proxy:** the allow-list stays (only known team crests). It moves to
  a disk cache (see P1) so it can no longer be used for bandwidth abuse.
- **Error pages** never show stack traces; check that 404 and 500 pages are
  plain.
- **Dependency audit:** `pip-audit` in CI, with fixes for anything high.
- **Security log:** count 4xx/429 responses and admin access, and show them
  in `/admin/metrics`.

**S1 + S2 results (2026-12-02).**
- **TLS verification restored.** Six clients had certificate checks switched
  off while sending API keys: `bbs.py`, `fpl.py`, `thesportsdb.py`,
  `football_co_uk.py`, `laliga_teamdata.py` and the PL simulator. All hosts
  verify correctly, so the workaround was removed, and
  `tests/test_tls_verification.py` blocks its return.
- **Rate limits** (`security.py`, `request_guard` middleware), per client IP
  and sliding window:

  | Endpoint group | Limit |
  |---|---|
  | Simulations | 3/min |
  | Fan votes | 10/min |
  | CSP reports | 30/min |
  | Crests | 300/min |
  | JSON endpoints | 60/min |
  | Pages | 120/min |

  - Limited requests get `429` with `Retry-After`.
  - `CF-Connecting-IP` is trusted only from loopback (the tunnel).
  - Direct requests on the laptop are not limited.
  - `RATE_LIMITS_ENABLED=0` turns limits off.
- **Same-origin POSTs:** the `Origin` or `Referer` host must be this site.
  Cross-site POSTs get `403`.
- **Content-Security-Policy, report-only:**
  - It allows self, the listed image hosts and inline script and style. The
    pages have 39 inline scripts and 496 inline handlers, so inline stays
    until those move to files.
  - It blocks third-party scripts, framing, plugins and foreign form
    targets.
  - Violations are counted at `/csp-report` and shown in `/admin/metrics`.
  - Enforce it after a week of clean reports.
- **Simulations:**
  - results are cached for 10 minutes, and only one runs at a time (a
    second request gets `429`);
  - CL input is validated, and the CL run moved off the event loop;
  - errors no longer echo exception text;
  - the PL season simulator was found broken since the routes were split
    (`ssl` was never imported, and FPL names did not match). It now uses the
    cached standings with canonical names and works: 7.4 s first run,
    0.003 s cached.
- **`robots.txt`** also disallows `/live/`, `/nba/live/`, `/nba/curve|flow|lineup/`,
  `/nba/api/`, `/crest/` and `/csp-report`.
- **Dependencies:** `pip-audit` found advisories in the pinned jinja2,
  python-multipart and starlette (through fastapi) and in pillow and lxml.
  - The web runtime pins now match the versions the app runs and is tested
    on (fastapi 0.141.1 with starlette 1.3.1, jinja2 3.1.6,
    python-multipart 0.0.32, uvicorn 0.52.1). `v4_web/requirements.txt`
    audits clean.
  - Pillow 12.3.0 in the global Python is used only by python-pptx and
    Streamlit, not the web app; upgrading it is left to the owner.
  - torch is not on PyPI, so it is not audited.
- **Secrets:** `scripts/check_secrets.py` runs in CI and as a local
  pre-commit hook (installed). It blocks `.env` files, real values for the
  app's key variables and common token formats.
- **CI:** a new `security` job runs the secret scan and `pip-audit`.
- **Disk:** BitLocker/Device Encryption is on for `C:` (checked), which covers
  the databases, local backups and `.env`.
- **Off-laptop copies:** `scripts/export_encrypted_backup.py` writes AES-256-GCM
  files with a scrypt key from a passphrase. It runs in `.venv-train`, which
  has `cryptography`. A round trip on the real backups passed SQLite's
  integrity check.

**S3. Bots and scraping.**
- **`robots.txt`:** keep it, and disallow `/api/`, `/live/`, `/nba/live/` and
  `/crest/`.
- **Rate limits** (S2) on the JSON endpoints, which are what scrapers use.
- **Edge protection:** if the site is published through a Cloudflare Tunnel
  (X3), turn on Cloudflare's free bot controls, a rate-limiting rule and the
  WAF managed rules. *Why:* bots are blocked before they reach the laptop.
- **Honeypot link:** an invisible link (hidden from people and excluded in
  `robots.txt`); any client that follows it is flagged in the security log.
- **Caching:** cache public HTML at the edge for 30–60 s, so scraping does
  not cost model time.

**Expected results (S).**
- No secret in git or in CI logs.
- Lost-laptop and backup theft are covered by encryption.
- A burst of 100 simulation requests gets 429s and the CPU stays under 50 %.
- securityheaders.com grade A on the published site.
- `pip-audit` clean of high severity.

### P — Performance (server, page, model)

**P1. Fix the lag (first in P).**
1. **Find the 2 s request path.** Profile `/` and `/match?league=laliga` with
   `pyinstrument`, then move that call out of the request into the
   background refresh, and serve the cached value.
   *Target:* `/` under 300 ms warm.
2. **Stop blocking calls in async routes.** Move blocking calls (crest proxy,
   provider clients) to `run_in_threadpool` or to background refresh.
   *Why:* one slow upstream call should never stall other users.
3. **Crest cache.** Download each known crest once to `static/crests/` (or
   the DB cache), serve it from disk with a long cache lifetime, and
   refresh it weekly.
4. **Self-host fonts and icons.** Serve the Inter, JetBrains Mono and Tabler
   icon files from `/static`, with `font-display: swap` and a preload of the
   main font. This removes render-blocking third-party requests and the
   privacy leak.
5. **Images:**
   - `loading="lazy"` and `decoding="async"` below the fold;
   - explicit `width` and `height` on every image, to stop layout shift;
   - NBA player and team images cached locally, like crests.
6. **`/history`:** paginate the history (50 rows per page, with server-side
   filters).
7. **Static asset caching:** fingerprinted static files with
   `Cache-Control: immutable`.
8. **Placeholders for late sections:** sections that legitimately load later
   (live probability, fan votes, NBA curve) get fixed-size placeholders, so
   nothing jumps.

**P1 results (2026-12-02).**

| Measure | Before | After |
|---|---|---|
| Home, warm | 2.2 s | 0.04–0.17 s |
| Home, first request after a restart | 6–25 s | 0.17 s (keep-warm) |
| La Liga page | 2.2 s | 0.01 s |
| `/history` | 525 KB | 140 KB, 50 rows per page |
| Fonts and icons | Google and jsDelivr, ~980 KB of icon CSS and font | Self-hosted; 27-icon subset, 8 KB |
| Crests | Hot-linked from external hosts; proxy blocked the event loop | Same-origin, disk-cached, lazy-loaded |

**Root causes found:**
- `get_fixtures_by_date_fd` was the one football-data.org call without a
  cache. Every home view made 5 or more calls and spent the free tier's 10
  requests a minute.
- Errors were cached as data: an empty standings or team list was kept for an
  hour, and "no crest" was kept forever.
- Football routes did blocking I/O inside `async def`.

**Fixes:**
- 120 s fixture cache.
- Serve-stale-while-refreshing for BBS and every football-data cache
  (`background_refresh.py`).
- Errors are never cached as data; failed calls cool down for 60 s and keep
  the last good copy.
- Crest URLs are remembered from responses already loaded.
- A keep-warm loop runs every 10 minutes and at startup
  (`KEEP_WARM_ENABLED=0` turns it off).
- Blocking football routes are now sync `def`, so they run in the thread
  pool.
- Cache-Control headers: 30 days for vendor files, 1 day for other static
  files.

**Dev-mode note:** every reload of the `--reload` server reruns the keep-warm
(about 18 football-data calls), so rapid edits can use up the quota for a
minute. Normal runs (`run_app.ps1`) do not have this problem.

Not yet done in P1: placeholders for late-loading sections, and the Lighthouse
and layout-shift baseline. Both move to the P3 measurement step.

**P2. Model runtime.**
- **NumPy inference.** The live networks are tiny multilayer perceptrons:
  football is 8→40→20→3 and NBA is 14→128→64→32→1 with batch-norm. Inference
  can be a NumPy forward pass using weights exported from the checkpoints. A
  parity test against torch must match to 1e-6.
- *Why:* it removes the ~1 GB torch dependency from the app (training keeps
  `.venv-train`), cuts start-up time and memory, and is what makes an .exe
  small (X2).
- **Cache DC odds:** pregame DC odds and scoreline matrices are pure functions
  of their inputs, so cache them per fixture until the inputs change.

**P2 results (2026-12-02).**
- `nn_numpy.NumpyMLP` serves both live networks.
- `scripts/export_numpy_weights.py` writes `football_v5.npz` (14 KB) and
  `win_prob_net_v4.npz` (114 KB) from the checkpoints. Each file records its
  source checkpoint's SHA-256.
- **Parity:** across 5,000 random inputs per model, the largest logit
  difference against PyTorch is 2e-6 and the largest probability difference
  4e-7. Served football probabilities equal the numbers recorded at
  promotion (for example 20′ 1–0: 71.8 / 18.7 / 9.4).
- **App:** the app and the NBA model load without importing PyTorch.
  - Import time went from 2.4–2.6 s to 1.8–2.1 s.
  - Memory went from 376 MB to 208 MB.
  - PyTorch moved from `v4_web/requirements.txt` to the root (development)
    requirements.
  - The PyTorch classes live in `torch_models.py`, for training and export
    only.
- **Guard tests** (`tests/test_numpy_inference.py`) check that each export
  matches its current checkpoint, that NumPy matches PyTorch within 1e-5, and
  that the app loads without PyTorch.
- **DC odds caching:** dropped. A pregame DC computation takes 0.23 ms, so a
  cache would not help.

**P3. Measure and keep it fast.**
- A `scripts/perf_check.py` that times the main pages and fails if a budget
  is exceeded.
- Lighthouse runs (mobile profile) on five key pages, before and after.
- **Budgets:**
  - server time under 300 ms warm;
  - Largest Contentful Paint (LCP) under 2.5 s on mobile;
  - Cumulative Layout Shift (CLS) under 0.1;
  - no third-party request blocking render.

**Expected results (P).**
- Home warm under 300 ms, down from 2.2 s, and cold under 2 s, down from
  6–25 s.
- No visible pop-in of icons.
- CLS under 0.1 on the home, match, NBA hub, history and an info page.
- Lighthouse performance at least 90 on mobile for those five pages.
- App memory down by about 1 GB, with start-up time measured before and
  after.

### I — Information pages (About, Contact, Privacy, Terms, Disclaimer, Data sources, Accessibility)

**Why:** these pages are where users decide whether to trust the site, and
some of them, such as Privacy and Terms, carry legal weight. Today they are
short and plain.

**How:**
- **Shared design.** One information-page layout:
  - a page header with a short summary and a "last updated" date;
  - a table of contents that stays visible on desktop and folds on mobile;
  - section cards, call-out boxes, and consistent icons;
  - links between related pages.

  It is the same visual language as the dashboard (league colours, dark
  theme).
- **Content, written for users:**
  - **About:** what Melios Dira is, who runs it, how the predictions work in
    plain language (pre-match vs live models), and how we check ourselves
    (the evaluation and monitoring story, with real numbers and links to the
    model pages). It also says what the site is *not*: not betting advice,
    and no bets taken.
  - **Contact:** how to reach us, expected response time, and what to
    include for corrections or data requests. A form is a decision (D3):
    email only is safest; a form needs rate limiting, a honeypot field and
    storage.
  - **Privacy:** an accurate inventory of what we store:
    - fan votes (hashed voter id, 90-day retention);
    - server logs;
    - no accounts and no tracking cookies (to confirm);
    - third parties: after P1, none for fonts and icons;
    - provider images, until cached.

    It also covers user rights and requests, and where the data lives (the
    owner's laptop).
  - **Terms:** acceptable use, including the no-scraping clause that S3
    enforces; no warranty; intellectual property and attribution; changes.
  - **Disclaimer:** information only; probabilities are not certainties;
    18+; responsible-gambling help lines for the owner's jurisdiction (D2).
  - **Data sources:** a table of every provider, what we use it for, its
    licence or terms and how often it refreshes, plus model training data
    (Understat, Kaggle CC0 NBA data, ESPN). Attribution as each licence
    requires.
  - **Accessibility:** WCAG 2.2 AA target, what we have done, known gaps,
    and how to report a problem.
- Each page passes an accessibility check (axe) and works at 360 px.

**I results (2026-12-02).**
- **Shared layout** (`templates/info_base.html`):
  - a hero with kicker, title, summary, operator (Richard Howard, Kenya,
    email) and "last updated" date;
  - a table of contents, sticky on desktop and a foldable list on phones;
  - section cards, call-outs and fact tiles;
  - links to the other six pages.

  Styles are in the `theme.css` "information pages" block.
- **Contents of the seven pages:**
  - **About:** what the site does, who runs it, how each model works, how
    predictions are checked (with real test numbers), the known NBA pregame
    weakness, and what the site is not.
  - **Contact:** email only, what to include per request type, reply time.
  - **Privacy:** written from the code:
    - no cookies, accounts or analytics;
    - fan votes stored as a hash of a browser code, kept 90 days;
    - IP addresses held in memory only for rate limits;
    - the exact browser storage keys;
    - the image hosts the browser contacts, and Cloudflare when reached
      online;
    - the data location;
    - rights under Kenya's Data Protection Act 2019 and the ODPC;
    - how to find and delete one's own votes.
  - **Terms:** 18+; acceptable use, including no scraping or automated
    access (matching the S2 limits); the source is public but not licensed
    for reuse; availability; liability; Kenyan law.
  - **Disclaimer:** what a probability means, known limits, BCLB, NACADA
    1192, and emergency numbers 999 and 112.
  - **Data sources:** a table of every provider (use, freshness, and whether
    the server or the browser fetches it), the training datasets, credits
    (fonts, icons, trophy CC BY-SA) and trademarks.
  - **Accessibility:** WCAG 2.2 AA target, partly met; what works; honest
    known gaps (charts, live announcements, some small labels, no
    screen-reader test yet); how to report.
- **Checks:** all pages pass the mobile audit (0 clipped) after giving grid
  items `min-width: 0`.
- **Owner to confirm:**
  - the legal drafts (a lawyer review is advised before wide launch);
  - helpline accuracy;
  - whether to add a licence to the public repository.

**Expected results (I).** Seven pages that are complete, accurate to how
the app really works, designed and readable on phones. Their claims match
the code: for example, the Privacy page names no third parties we do not
call.

### M — Mobile

**Why:** the site is used on phones, and dense tables and strips are
compressed there.

**How:**
1. **Audit first.** Take automated screenshots of about 15 key pages at 360,
   390 and 430 px (Playwright), and list each problem with its page and
   element:
   - horizontal overflow;
   - text under 14 px;
   - tap targets under 44 px;
   - overlapping or clipped content.
2. **Fix by pattern, not page by page:**
   - wide tables become stacked cards, or keep a sticky first column with
     horizontal scroll;
   - fixture strips scroll horizontally with snap points;
   - SVGs (pitch, court, scoreline matrix) scale with the viewport and have
     a minimum label size;
   - the navigation is checked at 360 px;
   - charts get simplified labels on small screens.
3. Re-run the screenshot audit and Lighthouse (mobile); keep the screenshots
   as a regression check.

**M results (2026-12-02).**
- **Audit tool:** `scripts/mobile_audit.py` (Playwright and Chromium in
  `.venv-train`) checks 20 pages at 360, 390 and 430 px and saves full-page
  screenshots. Baseline and after reports are in
  `MeliosDira-backups/phase8/mobile-{baseline,after}-20261202/`.
- **Finding:** no page scrolled sideways. The "compressed" look came from
  desktop grids that kept their columns on phones, with content cut off
  inside containers that hide overflow. The audit now counts that clipping
  separately; it was 44 elements on the match page alone.
- **Fixes:**
  - `theme.css` phone patterns: `.mobile-stack` (one column) and
    `.mobile-two`, applied to the match, history, tournament, La Liga
    dashboard and NBA match grids.
  - Home grid tracks use `minmax(0,1fr)`.
  - The `/teams` header row wraps.
  - The tournament results stay hidden until a run (`display:none;display:grid`
    bug).
  - Tap targets reach 44 px for nav, footer and voting buttons; the sport
    ball halves reach the WCAG AA 24 px minimum.
  - Text minimums on phones: 7–9 px utilities become 11 px and 10–11 px
    become 12 px. NBA schedule names and scores are 12 px and probability
    labels 11 px. The NBA schedule row no longer forces a 560 px width, so
    both teams fit from 360 px.
  - The NBA league logo is self-hosted (`static/logos/nba/league.svg`).
  - The footer model labels are updated (NBA V4, football V5).
- **Totals across 20 pages × 3 widths:**

  | Measure | Before | After |
  |---|---|---|
  | Clipped elements | match page alone 44 | 0 on every page |
  | Tap targets under 24 px | 906 | about 370 |
  | Tap targets under 44 px | 1,999 | about 990 |
  | Text under 12 px | 5,549 | about 4,700 |

  Most remaining small text is SVG chart and pitch labels (they scale with
  the chart), team-initial badges behind logos, and table captions.
- **Follow-ups found:**
  - The match page's lineup panel still uses FotMob ("Live lineups require
    paid API") although ESPN is now the lineup source.
  - The `/teams` heading says "Premier League 2025/26".

**Expected results (M).**
- No horizontal page overflow at 360 px.
- All tap targets at least 44 px.
- Body text at least 14 px.
- Lighthouse accessibility at least 95 on mobile for the five key pages.

### X — Distribution: an .exe, or another way to ship

**The question:** can we skip web hosting and ship a downloadable app?

**What an .exe can and cannot do**
- **Feasible for the owner, or a few trusted people.** Package the same
  FastAPI app with an embedded Python and open it in a native window
  (`pywebview`). Use a Windows installer (Inno Setup) with Start-menu
  shortcuts, and optionally a tray icon to keep the background jobs running.
  - With P2 (no torch) the install is about 150–300 MB; with torch, about
    1.3 GB.
  - The 6.4 GB NBA Kaggle databases cannot reasonably ship. The historical
    NBA profile pages would need a smaller extract or an optional download.
- **Not a fit for public distribution on its own.** Every copy would need the
  provider API keys:
  - keys inside an .exe can be extracted, so they would leak again;
  - every copy would share one key's rate limits (football-data.org allows
    10 requests a minute per key);
  - each copy would build its own prediction log, so there would be no
    single evidence record and no shared history or monitoring.

  Public distribution still needs one central server that holds the keys and
  runs the jobs, which brings hosting back.
- **Unsigned .exe:** Windows SmartScreen warns on unsigned installers. A
  code-signing certificate costs roughly USD 100–400 a year (decision D4).

**Alternatives that address "web deployment has been an issue"**
- **X1. Installable web app (PWA).** Add a manifest, icons and a small service
  worker (an offline shell plus cached static assets). Users "install" the
  site from the browser on Windows, Android and iOS. It gets its own window
  and icon, with no installer, no signing and no keys on users' machines.
  Combined with M, it also covers phones.
- **X2. Desktop app for the owner.** The pywebview window plus installer
  described above, using the laptop's own data. It is useful as a personal
  "terminal", and needs P2 to be a reasonable size.
- **X3. Serve the site from the laptop through a Cloudflare Tunnel.** It is
  free: there is no inbound port and no hosting. Cloudflare provides HTTPS,
  DDoS absorption, bot controls, the WAF and caching (feeding S3). The laptop
  stays the evidence environment (D1).
  - *Limit:* the site is up only while the laptop is on and online.
  - *Option:* a small always-on machine later, such as a mini-PC or
    Raspberry Pi 5.

**Recommendation:**
- **Public audience:** X3 plus X1 (tunnel plus installable web app). Not a
  public .exe.
- **Personal use:** add X2 after P2. It is optional.
- Decision D1 sets this.

**Expected results (X).**
- **Path A (public):** a public HTTPS URL served from the laptop behind
  Cloudflare. The app is installable on desktop and phone, and keeps working
  offline for the last-loaded pages. Security headers grade A, and bot
  traffic is visible in Cloudflare.
- **Path B (personal .exe):** an installer under 300 MB that opens the
  dashboard in its own window and runs the jobs in the background.

---

## 4. Order and why

| Step | Work | Why this position |
|---|---|---|
| 1 | **S0** (key rotation, run mode, debug route) | Leaked keys are live risk today; this is small and unblocks everything |
| 2 | **P1** (find the 2 s path, non-blocking I/O, crest cache, self-hosted fonts and icons, images, history pagination) | Fixes the lag you see, and is a prerequisite for CSP (S2), mobile tuning (M) and a good PWA (X1) |
| 3 | **S2 + S1** (rate limits, CSP, CSRF, simulation throttle, audit; disk and backup encryption) | Must be in place before anything is published (X3) |
| 4 | **P2** (NumPy inference, odds caching) | Independent of the UI, and makes the .exe option feasible |
| 5 | **M** (mobile audit and fixes) | Done after P1 so the image and layout changes are not redone |
| 6 | **I** (information pages) | Uses the final layout from M; content needs your inputs (D2, D3) and Privacy needs the final third-party list from P1 |
| 7 | **X** (tunnel plus PWA, and/or the owner .exe) | Last, because it exposes the site: security, speed and mobile must already be done |
| 8 | **S3 edge rules** | Only after X3 puts Cloudflare in front |

Each step is a batch. You review it, then it is committed. The Phase 7
monitoring keeps running in the background throughout.

---

## 5. Measurement before and after

Before starting P1, a baseline report is saved to
`MeliosDira-backups/phase8/`. It covers:
- server times per page, cold and warm;
- Lighthouse mobile and desktop for five pages;
- request counts and third-party hosts per page;
- 360 px screenshots;
- security-header results;
- `pip-audit` output.

The same report is re-run after each step, so every claim of improvement is
measured.

---

## 6. Risks

| Risk | Mitigation |
|---|---|
| CSP breaks inline scripts or SVG | Run CSP in report-only mode for a week first, then enforce |
| NumPy inference differs from torch | A parity test on stored vectors (1e-6); keep torch as a fallback flag for one release |
| Rate limits hit real users behind a shared IP (mobile carriers) | Generous page limits; strict limits only on simulations and JSON endpoints; limits set in configuration |
| Cloudflare Tunnel: the site is down when the laptop sleeps | Power settings, auto-start of the tunnel and app, a status page; consider a mini-PC later |
| Legal pages are not legal advice | Drafts are marked for review; jurisdiction-specific items come from the owner (D2) |
| Changing pages during the Phase 7 monitoring windows | No model or feature changes in this phase; the P2 parity test guarantees identical outputs |

---

## 7. Expected outcome of Phase 8

- **Data:** secrets rotated and guarded, the disk and off-laptop backups
  encrypted, and an audit trail for admin and abuse events.
- **Site:** pages respond in under 300 ms, with no third-party
  render-blocking requests, stable layout and no lag between sections.
- **Abuse:** CPU-heavy and JSON endpoints are rate-limited, scraping is
  visible and throttled, and the site sits behind an edge WAF once
  published.
- **Information pages:** seven complete, accurate and well-designed pages.
- **Mobile:** no overflow, readable text, and usable tap targets at 360 px.
- **Distribution:** a decided route that works, either a public site from
  the laptop via a tunnel, installable as an app, or a personal desktop
  .exe, with honest limits documented.

---

## 8. Effort (rough)

| Workstream | Size |
|---|---|
| S0 | small (plus owner actions at providers) |
| P1 | medium |
| S1 + S2 | medium |
| P2 | small–medium |
| M | medium (depends on the audit) |
| I | medium (content drafting plus layout) |
| X1 + X3 | small–medium |
| X2 (.exe) | medium |
| S3 | small |

---

## 9. Owner decisions (2026-12-02)

| # | Decision | Effect on the plan |
|---|---|---|
| D1 | **Semi-public:** mainly close friends, plus anyone who finds the public GitHub repo | Use X3 (laptop + Cloudflare) and X1 (installable web app). The in-app protections (S2) matter, because the repo is public and shows how the app works |
| D2 | Operator details for the legal and contact pages | Richard Howard, Kenya, `rhkhabure@gmail.com` (confirmed 2026-12-02); Kenyan law and help lines apply (Data Protection Act 2019, BCLB) |
| D3 | **Email only**, no contact form | No form, storage or spam handling needed |
| D4 | **.exe and any spending on hold** | X2 (owner .exe) is deferred and there is no code signing. P2 (NumPy inference) stays for speed and memory |
| D5 | **Purge `.env` from git history.** Keys were already rotated, so no rotation step | S0 adds a history rewrite (see S0a). Keys stay rotated |
| D6 | **Free Cloudflare is acceptable; no domain owned** | See X3 below: without a domain, only a *quick tunnel* is possible |

**S0a. Purging `.env` from history (D5).**
1. Make a mirror backup of the repository (`git clone --mirror`) to
   `MeliosDira-backups/git-mirror-<date>`, so nothing is lost if the rewrite
   goes wrong.
2. Scan every commit for the old key values. The script reads them from the
   historical `.env` and prints only file paths, never the values. This finds
   any copy outside `.env` (logs, notebooks, docs).
3. Run `git filter-repo --invert-paths --path .env`. Add `--replace-text` for
   any other occurrence found in step 2. Rewrite all three branches.
4. Verify:
   - no `.env` blob in any commit;
   - no key value anywhere in history;
   - tests pass on the rewritten branch;
   - the working tree is unchanged.
5. **Force-push** `arena/019fa8e2-fifa-worldcup-prediction`, `main` and
   `master`. This is the one irreversible, outward-facing step, so it waits
   for the owner's go-ahead at that moment.
6. **After the push:**
   - every other clone must be re-cloned; old clones would bring the history
     back;
   - commit hashes in docs and memory change, so a mapping file is kept;
   - GitHub may still serve old commits by hash from caches or forks until
     its garbage collection runs. Full removal of cached views needs a GitHub
     support request. Because the keys are rotated, this is clean-up rather
     than active risk.

**S0 done (2026-12-02).**
- **`run_app.ps1`:** runs the app without auto-reload; `-Dev` turns reload
  on. `/nba/debug` already required the admin token.
- **History purge.**
  - **Scope:** only `arena/019fa8e2-fifa-worldcup-prediction` contained
    `.env` and the old keys. `main` and `master` were clean and untouched.
  - **Second copy:** the old football-data key was also in older versions of
    `v4_backend/notebooks/scrape_2526.ipynb`.
  - **Rewrite:** `git filter-repo --refs <arena> --invert-paths --path .env
    --replace-text`, with the four values replaced by `***REMOVED***`. After
    it, no `.env` and no old key value remain in the branch, and the working
    tree is identical.
  - **Push:** force-pushed with lease, so GitHub moved from `20eff48` to
    `a58714b`.
- **Two failed attempts first.** A stale filter-repo marker made the tool
  wait for console input. Then a run over all refs, including the local-only
  backup refs that hold 1–3 GB CSV and SQLite files, crashed `fast-import`.
  That left a corrupt pack, which was moved out of the repository. The branch
  was reset to its original tip and rewritten cleanly, and `git fsck --full`
  is clean.
- **Backups and mapping:** `MeliosDira-backups/git-mirror-20261202` (full
  pre-purge mirror) and `git-commit-map-purge-20261202.txt` (old → new commit
  IDs). The rollback notes were updated: football v5 is now `74c0703`, NBA v4
  is `5ee4d21`.
- **Still open:** GitHub still serves old commit `279ebfb` by its ID from its
  cache. Removing cached views needs a GitHub Support request ("remove
  sensitive data"). Low priority, because the keys are rotated.
- **Local backup refs:** `refs/backup/pre-publish-cleanup-20261103` and
  `refs/original/...` still contain the old `.env`. They are local-only and
  never pushed, and are left as the owner's backups.

**X3 without a domain (D6).** Cloudflare's named tunnels, WAF rules, bot
controls and rate-limit rules all need a domain on Cloudflare. Without one:
- **Now:** use a quick tunnel (`cloudflared tunnel --url
  http://127.0.0.1:8000`). It is free, gives HTTPS and Cloudflare's network
  in front, and needs no account setup.
  - *Limits:* the URL is random and changes on every restart, there are no
    WAF or bot rules, and Cloudflare calls it a testing tool.
  - A launcher script starts the app and the tunnel, and writes the current
    URL to a local file so it can be shared with friends.
- **Protection:** abuse protection comes from the app itself (S2: rate
  limits, CSP, origin checks, simulation throttling).
- **Later:** if a domain is bought (about USD 10 a year at Cloudflare's
  registrar, when budget allows), switch to a named tunnel. That gives a
  stable URL, and S3's edge rules (WAF, bot controls, rate-limiting rules)
  turn on.

**Updated order:**
1. S0, including S0a;
2. P1;
3. S2 + S1;
4. P2;
5. M;
6. I (needs the D2 name and country);
7. X1 + X3 (quick tunnel and installable web app).

S3 edge rules wait for a domain, and X2 waits for D4.

## 9a. Original decision list (as asked)

- **D1 — Audience.** Who is the app for: the public, only you and a few
  people, or both? This sets X (tunnel plus PWA vs a personal .exe) and how
  far S3 goes.
- **D2 — Operator identity and jurisdiction** for the legal pages: operator
  name, contact email, country (for gambling-help lines and privacy law, e.g.
  the Kenya Data Protection Act 2019 if Kenya).
- **D3 — Contact form or email only.**
- **D4 — Budget** for a code-signing certificate (only if an .exe goes to
  others) and for any paid tier (none is needed for the recommended path).
- **D5 — Git history:** rotate keys only (recommended minimum), or also purge
  `.env` from history (rewrites commit hashes; any clone must be re-cloned).
- **D6 — Cloudflare:** is creating a free Cloudflare account and moving a
  domain's DNS to it acceptable (needed for X3 and S3)? Do you own a domain?
