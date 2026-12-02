# ⚽🏀 Melios Dira Odds — V4.2 Football & NBA Prediction Terminal

> A multi-sport prediction dashboard combining Dixon-Coles football modelling with an NBA win-probability model. It serves football leagues and NBA live scores, predictions, team pages, player profiles, and historical statistics through a FastAPI dashboard.

---

## What it does

The football system predicts match outcomes using two different models:

- **Pre-game:** Dixon–Coles scoreline probabilities from fitted xG-based team priors. A separate bounded attack/concession factor can adapt to settled results, but only when per-league walk-forward checks improve both Brier score and log-loss.
- **Live (in-game):** An 8→40→20→3 PyTorch classifier (live network v5, in use since 2026-12-02) using score, minute and normalized team-strength features. It was trained on real goal minutes. It does **not** consume xG; its role is live state prediction, not pre-match forecasting.

See [`FOOTBALL_MODEL.md`](FOOTBALL_MODEL.md) for the equations, exact inputs,
training and validation procedure, current adaptive-rating status and known
limitations. The application-level reference is
[`DOCUMENTATION.md`](DOCUMENTATION.md).

The NBA dashboard uses Elo for pregame probabilities and a 14-feature neural
network (live network v4, in use since 2026-12-02) for live probabilities. The
live network's Elo inputs come from a separate feature Elo kept on its training
rule. See [`NBA_MODEL.md`](NBA_MODEL.md) for the
features, probability calculations, training artifacts and temporal test
folds, result-driven Elo adjustment, current evaluation, and provenance
limitations. Historical NBA statistics are queried from local SQLite files;
current schedules, rosters, player information, and live game state come from
the NBA data feeds.

The application is a FastAPI server with Jinja2 templates, a dark-mode UI, football pitches, and an SVG basketball court.

Public information pages are available at `/about`, `/contact`, `/privacy`,
`/terms`, `/disclaimer`, `/data-sources`, and `/accessibility`. The footer
includes the Melios Dira copyright notice and links to these pages.

Key page transitions and long-running simulations use a shared sports loader:
football pages animate a ball across a pitch, while NBA pages animate a
basketball across a half-court. The loader is delayed briefly to avoid
flickering on fast requests and respects reduced-motion browser preferences.

---

## Seven-phase diagnostic and retraining status

The prediction-quality work follows a seven-phase, fail-closed program. It
preserves production state, quarantines unsupported historical repairs, and
keeps candidate model artifacts separate from production until the evidence
gates pass.

### Phase 1 - Preserve the production baseline - complete

Model artifacts, scalers, priors, calibration files, prediction databases,
Git metadata, hashes, SQLite integrity checks and table counts were captured
before diagnostic work. The snapshot remains the comparison and rollback
reference.

### Phase 2 - Verify settlement and provenance - complete

Completed-game settlement, scores, duplicate identifiers, stale rows and
prediction timing were audited. Football post-kickoff predictions and NBA
rows without verified pregame timestamps were excluded from trusted metrics,
not silently repaired.

Primary evidence is the official league, UEFA, club or competition match
centre for football and NBA.com for NBA schedule/game-time/result facts.
ESPN is secondary corroboration. Only application logs or database timestamps
can prove when this application generated a prediction.

### Phase 3 - Measure performance and calibration - complete

Accuracy, Brier score, log loss, calibration, confidence bands, league
breakdowns and rolling performance were measured. The findings were recent NBA
degradation with overconfidence and incomplete football adjusted coverage.
Calibration candidates were diagnostic only and were not promoted.

### Phase 4 - Audit the learning loop - complete

Post-kickoff football rows were removed from feedback metrics, NBA acceptance
was restricted to verified pregame rows, and stale football rating/NBA Elo
state was identified for controlled chronological refresh. Neural weights
remain offline artifacts. An NBA calibration candidate improved one evaluation
while football calibration regressed; neither was promoted.

### Phase 5 - Repair data quality and provenance - conditionally complete

Remediation is in place:
- fail-closed model contracts;
- immutable provider-attempt telemetry;
- feature provenance with deduplication and canonical UTC timestamps;
- server-side live capture (football and NBA), with an uptime log;
- versioned drift baselines;
- daily integrity-checked database backups.

The NBA training rows were rebuilt from Kaggle v57 and verified against the
recorded scaler fingerprint. The remaining closure check (WS7) is drift on at
least 30 distinct games of runtime vectors per model, which is accumulating
now.

### Phase 6 - Candidate retraining and evaluation - first runs complete

| Item | Result | Decision |
|---|---|---|
| P6.1 NBA pregame Elo | Candidate clearly better, fails the 2026-27 calibration gate | Keep the incumbent and the pregame caveat; re-run every two weeks |
| P6.2 Football Dixon–Coles priors | Gain is from dropping the +0.10 draw boost; fails the 2026/27 calibration gate | Keep the incumbent; six team-name aliases fixed |
| P6.3 Football live network | Old network gave 100 % after any 1–0 lead; candidate passes all offline gates | **Promoted as v5** |
| P6.4 Lineups | FotMob blocks parse.bot | ESPN is now the primary lineup source; logged kickoffs are corrected from ESPN's schedule |
| P6.5 NBA live network | Candidate beats the incumbent as served on unseen 2025-26 | **Promoted as v4** |

### Phase 7 - Safe promotion and monitoring - in progress

Football live v5 and NBA live v4 were promoted on 2026-12-02. In both cases
the owner chose to switch first and finish the drift check and monitoring
window afterwards. Each has a rollback snapshot and rollback criteria written
before its promotion commit.

`v4_web/scripts/monitor_promotions.py` checks those criteria daily, as the
scheduled task "MeliosDira promotion monitor". The windows end on
2026-12-30 (football) and 2026-12-23 (NBA).

The full record is in
[`docs/PHASE5_CLOSURE_AND_PHASE6_PLAN.md`](docs/PHASE5_CLOSURE_AND_PHASE6_PLAN.md).
The application runs on the owner's laptop, which is the evidence environment;
hosted deployment is shelved.

---

## Quick start

```bash
# 1. Install all repository dependencies (Python 3.11 recommended)
pip install -r requirements.txt

# 2. Set up environment variables
cp .env.example .env
# Edit .env and fill in:
#   FOOTBALLDATA_ORG_KEY=<your key from football-data.org>
#   BBS_API_KEY=<your Big Balls Sports key>
#   PARSE_BOT_KEY=<your parse.bot key — optional, used for FotMob lineups>

# 3. Run the dashboard
cd v4_web
python -m uvicorn main:app --reload

# 4. Open in browser
# http://localhost:8000
```

## Continuous integration

Every push and pull request runs the CI workflow in
`.github/workflows/ci.yml`. The workflow uses Python 3.11, installs the
declared dependencies, compiles the Python sources, validates all Jinja
templates, and runs the application test suite.

Run the same core checks locally from the repository root:

```bash
python -m compileall -q v4_backend v4_web
python -c "from pathlib import Path; from jinja2 import Environment, FileSystemLoader; env = Environment(loader=FileSystemLoader('v4_web/templates')); [env.get_template(path.name) for path in Path('v4_web/templates').glob('*.html')]; print('All templates compiled successfully')"
PYTHONPATH=v4_web python -m unittest discover -s v4_web/tests -p "test_*.py"
```

## Security baseline

The application validates request hosts, adds standard security response
headers, disables caching for API and administrative responses, and protects
administrative/debug endpoints with the `ADMIN_API_TOKEN` bearer token.
Configure `ALLOWED_HOSTS` with the deployed hostname and never use a real
administrative token in source control.

Health probes are available at `/health/live` for process liveness and
`/health/ready` for local model/database readiness. Operational request
counters are available at `/admin/metrics` with administrative authorization.

External read-only provider requests use bounded retries for transient
transport and server/rate-limit failures. Existing in-memory or SQLite-backed
caches serve stale data where supported, so temporary provider outages degrade
data freshness rather than taking down page rendering.

## Database backups

The application uses local SQLite files for prediction history and fan votes.
Create an integrity-checked backup outside the repository with:

```bash
python v4_web/scripts/backup_databases.py --output-dir /path/to/private/backups
```

Schedule this command on the host and copy the resulting files to durable
off-host storage. The application does not expose database backups over HTTP.

## Performance checks

Responses larger than 1 KiB are gzip-compressed when the client supports it.
The protected `/admin/metrics` endpoint reports aggregate request duration and
slow-request counts for operational monitoring.

With the server running, execute a deterministic local smoke load test:

```bash
python v4_web/scripts/load_test.py --url http://127.0.0.1:8000/health/live
```

Use the output p95 latency and failure count as a baseline before changing
deployment resources or provider timeouts. This utility is not a substitute
for a production load test with representative traffic.

## Privacy and fan voting

Fan voting is optional. The browser does not create its random voting
identifier until the visitor enables the feature and reviews the linked
[`/privacy`](http://localhost:8000/privacy) notice. The server stores only a
one-way hash, the selected outcome, the event identifier, and a timestamp.
Vote rows are deleted after `FAN_VOTE_RETENTION_DAYS` (90 by default).

Before deployment, complete the privacy notice with the operator's legal
identity and contact channel, confirm GDPR and Kenya Data Protection Act
responsibilities, configure hosting-log retention, and document the process
for data-subject requests. This repository provides an engineering baseline,
not legal advice.

## SEO and sharing metadata

HTML pages include descriptions, canonical URLs, Open Graph/Twitter metadata,
and `WebSite` structured data. `robots.txt` and `sitemap.xml` expose only
public navigational pages; API, admin, and debug paths are excluded. Set
`PUBLIC_BASE_URL` to the final HTTPS hostname before deployment so generated
canonical and sitemap URLs are correct.

The social preview uses `v4_web/static/social-preview.png`, a 1200×630 PNG
compatible with common sharing clients. The Tabler icon font is pinned to
version 2.47.0. Tailwind utilities are compiled ahead of time into
`v4_web/static/tailwind.css`; the browser no longer runs the Tailwind CDN
compiler.

The shared layout includes a solid keyboard focus outline, improved light-mode
text contrast, decorative images with empty alternative text, tabular numeric
figures, and polling that pauses while a browser tab is hidden. To rebuild the
Tailwind asset locally, download the v3.4.17 standalone executable as
`v4_web/tailwindcss.exe` and run:

```bash
cd v4_web
./tailwindcss.exe -c tailwind.config.js -i tailwind.input.css -o static/tailwind.css --minify
```

Navigation is presented as a responsive top bar across the application. On
narrow screens, the navigation row scrolls horizontally so all league and team
links remain available without reducing the main content to a narrow sidebar.
The header uses a compact sports-broadcast layout with the sport switcher,
page context, live state, and clock sharing one identity row; privacy and model
details are kept in the page footer.
The identity row uses the NBA league mark on NBA pages and the active
competition crest on Football pages, alongside a high-contrast page title.
NBA and Football dashboard countdowns are rendered by the shared calendar
countdown component in the base layout.
The Football Hub uses a summary strip, balanced league-card grid, featured
fixture panel, standings leader snapshot, fixture list, and model-performance
panel to make better use of wide screens.
On NBA pages, the Conferences control reveals Eastern and Western links on
hover or keyboard focus; selecting one jumps to that conference's team list.
On Football pages, the Leagues control reveals all five supported leagues on
hover or keyboard focus; selecting one opens that league's dashboard.
The dropdown uses the matching league crest rather than a colour-only marker.
Quick Teams and All Teams use the same hover/focus dropdown pattern; All Teams
is scrollable to keep the navigation usable on smaller screens.
NBA team cards also show each team's current position within its conference.
The NBA Teams page presents the Western and Eastern Conferences side by side
with a central court-and-playoff trophy panel on wide screens.
The Eastern panel mirrors the Western panel's card flow and heading alignment,
and the centre uses a dedicated local playoff trophy illustration.
The trophy illustration is the Larry O'Brien Championship Trophy icon by
Xander89, used under CC BY-SA 3.0 from Wikimedia Commons.

## About, contact, and disclaimer

The site includes `/about`, `/contact`, and `/disclaimer` pages. It provides
information only, takes no bets, is intended for adults 18+, and links users
to help resources. The NBA hub shows a projected playoff countdown and season status, a nightly
slate summary, featured closest matchup, playoff/play-in picture, team streaks,
and recent results; football league cards show countdowns to each league's
final matchday.

## Deployment and rollback

Hosted deployment is shelved: the app and its evidence databases run on the
owner's laptop (decision D1, 2026-12-01). The steps below apply when hosting is
resumed. Model rollback procedures are separate, in
[`docs/PHASE5_CLOSURE_AND_PHASE6_PLAN.md`](docs/PHASE5_CLOSURE_AND_PHASE6_PLAN.md)
under P6.3 and P6.5.

Before deploying, run the full checks above, create an off-host database
backup, verify all provider/admin secrets, and confirm `ALLOWED_HOSTS` and
`PUBLIC_BASE_URL`. Render uses `/health/ready` as its deployment health check.
After release, verify the public endpoints with:

```bash
python v4_web/scripts/release_check.py --base-url https://your-public-host
```

For rollback, first preserve a backup of the current databases and record the
failing release commit. Redeploy the last known-good commit through the hosting
provider, then rerun the release check. Do not roll back application code
across a database migration unless the old code supports the newer schema;
restore a compatible database backup only after preserving the current copy.
Rotate any credentials exposed during the incident and document the event.

---

## Project structure

```
FIFA-WORLDCUP-PREDICTION/
├── v4_backend/
│   ├── v4_priors.json               # Fitted DC priors by league and team
│   ├── historical_scraper.py        # Scrapes 4 seasons of xG from Understat → SQLite
│   ├── build_v4_dataset.py          # Builds live-model snapshots from match history
│   ├── import_player_stats.py       # Imports historical Understat player-season stats
│   ├── dixon_coles_xg.py            # DC MLE optimiser (SLSQP, draw correction)
│   ├── feature_builder.py           # DC strength lookup + TEAM_NAME_ALIASES
│   ├── likelihood_adjustment.py     # Lineup delta → adjusted λ/μ
│   └── notebooks/
│       ├── train_v4_priors.ipynb    # Fits static DC priors
│       ├── train_v4_neural.ipynb    # Trains the live classifier
│       └── v4_backend/models/
│           ├── football_v5.pth      # Live neural-network checkpoint (8 features)
│           ├── football_v5.npz      # NumPy export the app serves (scripts/export_numpy_weights.py)
│           ├── scaler_v5.pkl        # Its training-fitted feature scaler
│           ├── football_v4.pth      # Previous checkpoint (rollback reference)
│           └── scaler_v4.pkl
│
├── v4_web/                          # The running application
│   ├── nba/                         # NBA model artifacts and historical datasets
│   │   ├── model/                   # Trained model, scaler and calibration artifacts
│   │   ├── sql/                     # Historical SQLite files and setup notes
│   │   └── csv/                     # Audited source CSV exports
│   ├── main.py                      # FastAPI app and route registration
│   ├── constants.py                 # EAT, DRAW_PROPENSITY, LEAGUE_FILTERS, LEAGUE_MAP
│   ├── routes/
│   │   ├── match.py                 # Football match dashboard and API routes
│   │   └── nba.py                   # NBA hub, match, history, team and player routes
│   ├── bbs.py                       # Big Balls Sports API client (La Liga)
│   ├── footballdata.py              # football-data.org client (FD competition fixtures/results)
│   ├── espn_lineups.py              # ESPN pregame lineups (primary lineup source)
│   ├── fixture_times.py             # Corrects logged kickoffs from ESPN's schedule
│   ├── fotmob.py                    # FotMob via parse.bot (lineup fallback, live xG)
│   ├── fpl.py                       # FPL API client (PL fixtures, team map)
│   ├── thesportsdb.py               # TheSportsDB client (player photos, career)
│   ├── predictions.py               # SQLite predictions DB (log + retrieve)
│   ├── model_updates.py             # Walk-forward evaluation and bounded team factors
│   ├── prediction_job.py            # Background job — logs predictions + results
│   ├── nba_api_client.py            # NBA schedules, live scores, rosters and player data
│   ├── nba_model.py                 # NBA win-probability model and Elo ratings
│   ├── nba_feature_elo.py           # Training-rule Elo inputs for the NBA live network
│   ├── nn_numpy.py                  # NumPy inference for both live networks (no PyTorch at runtime)
│   ├── torch_models.py              # PyTorch network definitions (training and export only)
│   ├── live_capture.py              # Server-side live feature capture (football + NBA)
│   ├── feature_provenance.py        # Feature provenance records and capture-run log
│   ├── model_contract.py            # Fail-closed feature contracts
│   ├── db_paths.py                  # Prediction database locations (env overridable)
│   ├── nba_predictions.py            # NBA prediction and result history
│   ├── historical_nba.py             # Read-only queries for local NBA history
│   ├── simulate.py                  # Monte Carlo engines (CL knockout + PL season)
│   ├── lineup_adjustment.py         # Applies roster delta to DC λ/μ
│   ├── scoreline_matrix.py          # SVG scoreline probability heatmap
│   ├── timeline.py                  # SVG match event timeline
│   ├── utils.py                     # Pitch SVG, kit definitions, crest proxy
│   ├── teamdata.py                  # PL team profiles
│   ├── laliga_teamdata.py           # La Liga team metadata
│   ├── templates/                   # Jinja2 HTML templates
│   │   ├── base.html                # Sidebar, nav, dark theme
│   │   ├── index.html               # Hub page
│   │   ├── match.html               # Main match prediction page
│   │   ├── nba_hub.html             # NBA schedule and predictions
│   │   ├── nba_match.html           # NBA match dashboard and court
│   │   ├── nba_team.html            # NBA roster and team history
│   │   ├── nba_player.html          # NBA player profile and statistics
│   │   ├── history.html             # Prediction history + accuracy stats
│   │   ├── tournament.html          # CL simulator + PL season simulator
│   │   ├── player.html              # Player profile page
│   │   ├── team.html                # Team profile page
│   │   ├── teams.html               # PL team map
│   │   └── teams_laliga.html        # La Liga team map
│   └── scripts/                     # Audits, evaluations, rebuilds and utilities (not part of the app)
│       ├── monitor_promotions.py    # Daily rollback-criteria check for promoted models
│       ├── backup_databases.py      # Daily database backup (scheduled task)
│       ├── weekend_odds.py          # Weekend fixture/odds utility
│       └── backfill_history.py      # One-time predictions DB backfill
│
├── v4_historical_data.sqlite        # Understat xG match data — training set
├── app.py, common.py                # Legacy Streamlit World Cup app (pre-V4); not used by v4_web
├── docs/                            # Phase 5–7 plan and decision record
├── .env                             # API keys (not committed)
├── README.md                        # This file
├── USER_MANUAL.md                   # Step-by-step setup and usage guide
├── DOCUMENTATION.md                 # Application and integration reference
├── FOOTBALL_MODEL.md                # Football model equations, training and status
└── NBA_MODEL.md                     # NBA model equations, features, training evidence and status
```

---

## Pages

| URL | Description |
|-----|-------------|
| `/` | Hub — today's fixtures with DC odds across both leagues |
| `/match` | PL match prediction — DC pre-game, pitch, scoreline matrix, fixture strip |
| `/match?league=laliga` | La Liga match prediction — same layout, BBS data source (`bundesliga`, `seriea` and `ligue1` work the same way with football-data.org) |
| `/teams` | PL team map — DC strength heatmap |
| `/teams/laliga` | La Liga team map |
| `/team/{id}` | Team profile — form, DC rating, head-to-head |
| `/player?name=X&team=Y` | Player profile — TheSportsDB photo + career history |
| `/history` | Prediction history — accuracy by confidence band, per league |
| `/tournament` | CL knockout simulator + PL season Monte Carlo (10,000 runs) |
| `/league/laliga` | La Liga recent results, current fixtures and predictions |
| `/league/seriea` | Serie A fixtures and Dixon-Coles pre-match predictions |
| `/teams/seriea` | Serie A club map and directory |
| `/league/bundesliga` | Bundesliga fixtures and Dixon-Coles pre-match predictions (opens `/match?league=bundesliga`) |
| `/league/ligue1` | Ligue 1 fixtures and Dixon-Coles pre-match predictions (opens `/match?league=ligue1`) |
| `/nba` | NBA hub — EAT-day live games, today's schedule, tomorrow's fixtures and predictions |
| `/nba/match?game_id=X` | NBA Game Centre — scoreboard, live probability, court lineup, box-score leaders, quarter flow, and post-game review |
| `/nba/history` | NBA prediction history, results, accuracy and Brier score |
| `/nba/teams` | All 30 NBA teams grouped by conference |
| `/nba/team/{team_id}` | Current roster, Elo, prediction history and historical team records |
| `/nba/player/{player_id}` | Player profile, current stats and historical game/shot analysis |

---

## Football league expansion and reliability updates

The football dashboard has also been extended beyond the original Premier League focus:

| Change | Why it was made | Impact |
|--------|----------------|--------|
| La Liga fixture views now include recent results with scores and restrict upcoming fixtures to the relevant current-day/weekend window. Match detail uses the selected fixture's current data where available. | Old fixtures were lingering in widgets, and games could be missing or inconsistently marked live when switching views. | Fixture lists stay focused on recent, current and near-term matches, with fewer stale results and more consistent score/status display. |
| Prediction history uses normalized team/result matching and derives the predicted outcome from the stored probabilities. Verified missing results were added to the history database. | Team-name variants and mismatched result handling made some correct predictions appear wrong or left completed games out of history. | Displayed outcomes are consistent with the saved prediction probabilities and confirmed scores; corrected historical rows remain in the database. |
| The main hub now gathers fixtures across the supported football competitions, groups them by league and gives live matches priority. Fixture links retain their league context. | The home screen was limited to Premier League fixtures, and multi-league navigation could open the wrong competition context. | One hub presents the available league fixtures and sends each selection to the matching dashboard. |
| The Football Hub now links its league-table selection to a per-league featured fixture with table positions, the last five results from the existing season match records, implied odds, and a 100% home/draw/away probability bar. League cards use one shared live/today/upcoming status rule and preserve native crest colors. The Premier League table also has a fallback standings provider. | The featured panel was fixed to the first mixed-league fixture, duplicated model-performance values, league badges differed by card, some crests were incorrectly forced white, and form was limited to the hub's short fixture window. | Selecting a league updates its table, fixtures, and featured match together, while card statuses, crest artwork, and team form remain consistent across competitions. |
| Added a Serie A dashboard and prediction-history integration, league-aware team navigation, and a club map/directory. | Serie A was the first vertical slice in a staged expansion to more leagues; its teams, IDs and data feeds differ from Premier League conventions. | Serie A fixtures and model estimates have their own overview/history context, with club pages reachable from the sidebar and map. Missing priors or unavailable club data are identified instead of being presented as verified facts. |

---

## NBA: what changed, why, and impact

NBA support was built as a separate basketball experience rather than adapting football pages and assumptions. This keeps basketball scoring, schedules, teams, predictions, and court rendering independent while reusing the site's shared navigation, styling, and prediction database.

| Change | Why it was made | Impact |
|--------|----------------|--------|
| Added NBA model artifacts, team/conference metadata, and NBA-specific routes and pages. | NBA games need basketball-specific inputs and outputs; football match logic does not apply. | The app now has a dedicated NBA hub, match dashboard, prediction history, team directory, and linked team/player profiles. |
| Added EAT-aware schedule retrieval for both the NBA schedule date and the preceding date, then filtered games by their actual EAT tip-off date. | NBA schedule dates are published in U.S. time zones, so an evening U.S. game may start on the next calendar day in East Africa. | Games are assigned to the correct local day instead of disappearing from "today" or appearing under the wrong date. |
| Added a separate tomorrow schedule that remains visible after today's games finish, plus a tomorrow fallback when today is empty. | Previously, a non-empty list of completed games prevented tomorrow's upcoming games from being requested or displayed. | Users can see completed/current-day games and the next day's fixtures together, and can open tomorrow's match pages directly. |
| Added periodic score/status refresh and cached schedule retrieval. | Live states and scores change during a game, while repeatedly fetching the same schedule can add latency and provider load. | The hub and match views can refresh current game information without requiring a manual page reload. |
| Added home-team-specific local NBA Cup court images under `v4_web/static/Court images/`, alongside local crests, live probability history, and lineup markers. The lineup endpoint uses NBA live box-score data and falls back to confirmed ESPN starters when that feed has no usable lineup. | The original court was decorative and looked like generic wood, while lineup fields may be absent or delayed in the live feed. | Home games now display the matching local court image without hotlinked court imagery; player markers identify their source, and unannounced future lineups remain blank rather than being guessed. |
| Added ESPN player-stat fallback parsing for Top Performers when the primary NBA box-score feed is unavailable. | Rate limits and provider failures previously left the section with no player rows even after the game had finished. | The page can show points, rebounds, assists, and minutes from ESPN summary data while retaining an explicit unavailable state when neither provider has player statistics. |
| Added current team rosters and linked player profiles, then expanded profiles with headline and season statistics. | The team and player pages needed usable current information, not only model ratings. | Team rosters lead to profiles with NBA-sourced bio/stat data, including the provider's PIE (Player Impact Estimate) headline value. |
| Audited the uploaded historical CSV/SQLite datasets and added read-only historical queries. | Re-fetching old seasons from live endpoints adds rate-limit risk and does not make historical career analysis reliable. | Historical player/team pages query local indexed SQLite data; no importer, API mirror, or write-time database synchronization is required. |
| Split data by freshness: local regular-season history through 2024–25; NBA API data for 2025–26 and 2026–27. | The local dataset is historical and its latest season is incomplete for some event-level data. | Current/near-current season information remains provider-backed while older stats are available without live historical API calls. |
| Added historical regular-season totals, recent game logs, team history, single-game highs, and shot profiles. | Box scores and play-by-play answer different questions: box scores provide game stats while event data allows shot-type calculations. | Profiles show historical regular-season production, calculated career highs, most-attempted shot category, and make accuracy where the dataset supports it. |
| Added historical regular-season records to NBA team profiles. | Season-by-season team context should remain available independently of the live roster API. | Team pages can show local wins, losses, games, points for, and points against through 2024–25. |
| Added NBA prediction logging and settlement to the shared prediction database. | NBA predictions need the same durable audit/history trail as football predictions. | A game is logged once, then its final score, correctness, and Brier score are filled in when it finishes. |
| Improved NBA team pages with the team's conference standings and clickable team links, larger recent-form markers, and consistent green win/red loss colors. Updated the NBA match probability history to render as SVG and improved text contrast across NBA and football dashboards. | Team context and game history were difficult to scan, the probability graph could appear blank, and team-colored labels were not always legible. | Standings are easier to navigate, W/L form colors mean the same thing for every team, the chart renders without relying on Chart.js, and key labels remain readable. |
| Expanded NBA player profiles with side-by-side bio/experience information, objective seasons-played tiers, season-level team history, and NBA Stats awards. Clarified favorite vs. best shot (non-dunk, minimum 25 attempts), and moved detailed season tables lower on the page. | Important context was buried, career honors and team movement were missing, and shot preference was conflated with accuracy. | Player tenure, NBA championships and regular-season MVPs are presented separately from current production; badges and one-franchise indicators are shown only when supporting history is available. |
| Kept large NBA history datasets out of Git and documented local dataset setup. | Historical box scores, odds and play-by-play data exceed GitHub's file-size limits and should not be bundled into application history. | The repository stays cloneable; NBA historical pages and shot-profile features use separately provisioned local files. See [`v4_web/nba/sql/README.md`](v4_web/nba/sql/README.md). |

### NBA data boundaries and known limitations

- The historical stats database contains regular-season player and team box scores, game results, schedule data, and odds. Historical NBA queries use read-only SQLite connections and bounded in-process caches.
- The play-by-play file contains shot events used for broad shot-category summaries. Historical shot labels are grouped into broad categories; the calculated "favorite shot" means the most attempted category, not the most accurate one.
- Historical career highs are the largest single-game regular-season values available in this dataset. They are not independently verified NBA all-time records.
- Play-by-play coverage is incomplete for 2025–26 and does not cover every game in the companion game index. The app therefore excludes 2025–26 from local shot profiles and uses API-backed data for that season.
- The uploaded 2025–26 schedule contains uncompleted Finals placeholders; it should not be used to determine that season's champion. Completed Finals results should be derived from the game-results dataset when complete.
- NBA starters may not be available before a game. The ESPN fallback supplies confirmed starters only after a provider publishes them; it does not create projected lineups.
- Player honors and full season-by-season NBA career records use NBA Stats `PlayerAwards` and `PlayerCareerStats` through `nba_api`. Championship and regular-season MVP counts are deduplicated by season; Finals MVP is not included in the MVP count. The experience tier counts distinct regular seasons with games played. The team timeline is season-level, and a one-franchise badge is withheld unless career-season data is available, covers at least three played seasons, and lists one team.
- Player shot profiles call the most-attempted shot type the favorite. “Best shot” is the highest-accuracy non-dunk type with at least 25 attempts; if none qualifies, the page reports that there is not enough data.
- Local historical database paths can be overridden with `NBA_HISTORY_DB_PATH` and `NBA_PBP_DB_PATH`. The defaults are `v4_web/nba/sql/nba_stats.sqlite` and `v4_web/nba/sql/nba_stats_pbp.sqlite`.

---

## Data sources

| Source | Used for | Key |
|--------|----------|-----|
| football-data.org | PL, Serie A, Bundesliga and Ligue 1 fixtures/results | `FOOTBALLDATA_ORG_KEY` in `.env` |
| FPL API | PL upcoming fixtures, team names | None (free) |
| Big Balls Sports | La Liga live scores, fixtures | `BBS_API_KEY` in `.env` |
| ESPN public soccer endpoints | Pregame lineups (primary since 2026-12-02), kickoff-time corrections, historical goal timelines for live-model training | No key |
| FotMob via parse.bot | Lineup fallback only; FotMob has rejected parse.bot's scraper since about 2026-11-30 | `PARSE_BOT_KEY` in `.env` |
| TheSportsDB | Player photos, career history | None (key `3`, free) |
| Understat via SoccerData | Historical player-season aggregates for the football profile | Local import; see [`v4_web/football/sql/README.md`](v4_web/football/sql/README.md) |
| NBA stats/live feeds (`nba_api`) | Current NBA scoreboard, live game state, rosters and player profiles; hourly results sync for the live network's feature Elo | No application key; provider availability/rate limits apply |
| ESPN public NBA endpoints | Confirmed starter fallback when NBA live lineup data is unavailable | No application key; only returns lineups after publication |
| Local NBA SQLite datasets | Historical regular-season box scores, game history and play-by-play shot analysis | Local files; see [`v4_web/nba/sql/README.md`](v4_web/nba/sql/README.md) |

---

## Football model performance and status

Recorded validation shows why the system uses Dixon–Coles before kickoff and
the neural network for live score/time updates. The current per-league
result-driven rating layer is selectively promoted only after a minimum-sample
and proper-scoring-rule gate. Detailed validation numbers and the dated local
status are maintained in [`FOOTBALL_MODEL.md`](FOOTBALL_MODEL.md); those
short-window figures are not a guarantee of future performance.

The live network v5 was evaluated on real goal timelines. Its Brier scores
were:

| Test set | v5 | Previous network |
|---|---|---|
| Matches held out from training | 0.423 | 0.497 |
| 2025/26 | 0.447 | 0.516 |
| 2026/27 so far | 0.415 | 0.483 |

Its calibration error (ECE) is 0.01–0.02. How it performs as served is
tracked by `monitor_promotions.py`.

## Model diagnostic baseline

Before diagnosing degraded accuracy or retraining, preserve the current
production state:

```powershell
python v4_web/scripts/snapshot_model_state.py --output-dir C:\path\outside\repo\backups
```

The Phase 1 snapshot stores the football and NBA model artifacts, football
priors, prediction databases, SHA-256 hashes, Git revision, SQLite integrity
checks, and application-table row counts in `manifest.json`. It is designed
to be compared with later diagnostic and retraining snapshots and does not
modify the live databases.

Phase 2 audits whether completed games are visible and settled correctly:

```powershell
python v4_web/scripts/audit_prediction_results.py `
  --json-out C:\path\outside\repo\phase2-settlement-audit.json
```

The report is read-only and flags missing scores/results, incomplete NBA
metrics, post-kickoff predictions, stale games, duplicate fixtures, and
unverified pregame timestamps. It includes bounded examples for investigating
the affected records.

Phase 3 measures settled prediction quality without changing production data:

```powershell
python v4_web/scripts/report_prediction_performance.py `
  --json-out C:\path\outside\repo\phase3-performance-report.json
```

The report includes football pre-lineup and adjusted multiclass accuracy,
Brier score, log loss, confidence calibration, league breakdowns, and rolling
7/14/30/90-day windows. NBA metrics use only verified pregame rows and report
the excluded completed rows separately. Invalid and unsettled records are
excluded explicitly; no model artifacts or database rows are modified.

Phase 4 begins with a read-only settlement inventory:

```powershell
python v4_web/scripts/classify_prediction_settlement.py `
  --json-out C:\path\outside\repo\phase4-settlement-inventory.json
```

This classifies valid settled records, unresolved games, missing scores,
missing timestamps, post-kickoff predictions, missing adjusted probabilities,
duplicate identifiers, and other provenance issues. It does not repair or
rewrite any database row. Repairs require a later evidence-backed manifest.

The main diagnostic Phase 4 audits the result-driven learning loop:

```powershell
python v4_web/scripts/audit_learning_feedback.py `
  --json-out C:\path\outside\repo\phase4-learning-feedback-audit.json
```

Football rating updates now exclude settled rows whose predictions were logged
after kickoff. NBA Elo still replays finalized regular-season results, but
its acceptance metrics use only verified pregame predictions. Neural-network
weights remain offline artifacts and are not retrained automatically from
settled results.

Phase 4 settlement and provenance tools are also read-only by default:

```powershell
python v4_web/scripts/reconcile_prediction_results.py `
  --json-out C:\path\outside\repo\phase4-repair-manifest.json

python v4_web/scripts/verify_prediction_timestamps.py `
  --json-out C:\path\outside\repo\phase4-timestamp-report.json

python v4_web/scripts/diagnose_prediction_drift.py `
  --json-out C:\path\outside\repo\phase4-drift-report.json

python v4_web/scripts/evaluate_probability_calibration.py `
  --json-out C:\path\outside\repo\phase4-calibration-report.json
```

Settlement repair requires an evidence-backed manifest and an explicit
`--apply` flag:

```powershell
python v4_web/scripts/apply_settlement_repairs.py `
  --manifest C:\path\outside\repo\phase4-repair-manifest.json `
  --football-db v4_web\data\predictions.db `
  --nba-db v4_web\predictions.db `
  --apply
```

The current reconciliation produced no approved proposals, so no production
rows were changed. Neural retraining and artifact promotion remain blocked
until a larger verified, time-ordered evaluation/training set is available.

Phase 5 audits input and feature quality before any retraining:

```powershell
python v4_web/scripts/audit_data_feature_quality.py `
  --json-out C:\path\outside\repo\phase5-data-feature-quality.json
```

The audit checks provider-cache failures and staleness, football team-prior
fallbacks, NBA team IDs and season prefixes, kickoff/prediction timestamps,
probability completeness, feature-count contracts, and whether feature or
provider provenance is observable. At the time of that audit the artifacts
matched their declared 11-feature football and 16-feature NBA contracts (the
live contracts are 8 and 14 features since 2026-12-02), but feature-distribution
drift and post-match leakage cannot be proven from the data currently stored.
New football prediction rows now record canonical-name and prior-fallback
metadata, while lineup attempts record an explicit adjusted-input status and
reason instead of silently appearing as missing probabilities. The current
fallback inventory is canonical missing-prior data rather than an alias
mismatch; missing adjusted inputs are separated into not-started fixtures and
historical rows lacking legacy attempt reasons.

Historical adjusted-input provenance can be exported without changing the
database:

```powershell
python v4_web/scripts/classify_adjusted_input_provenance.py `
  --json-out C:\path\outside\repo\adjusted-input-provenance.json
```

Official league, UEFA, or club match centres are primary football evidence;
ESPN and other providers are secondary corroboration. Unsupported legacy
causes remain quarantined and are excluded from adjusted evaluation.

NBA timestamp provenance is exported separately with
`classify_nba_provenance.py`. NBA.com schedule and box-score records are
primary evidence for game times, ESPN is secondary corroboration, and the
application's own logs/database remain authoritative for prediction-generation
timestamps. Missing evidence is quarantined rather than inferred.

New predictions also persist feature provenance, including the model and
feature-schema hash, captured/generated/cutoff metadata, source details, and
missing-input flags. Legacy predictions without provenance remain excluded
from trusted leakage and drift analysis.

Phase 5 drift monitoring requires a versioned training-feature summary and
fails closed when one or more sports lack a trusted baseline or at least 30
runtime observations per feature. The final validator checks model contracts,
timestamp quarantine, adjusted-input classification, cutoff ordering, and
all supplied drift reports before production promotion. Phase 6 preparation and
offline evaluation may proceed while this operational gate is deferred.

Evidence-backed repairs are dry-run by default:

```powershell
python v4_web/scripts/repair_nba_provenance.py `
  --evidence-json C:\path\outside\repo\nba-evidence.json
```

Use `--apply` only after reviewing the manifest. The tool accepts only
NBA.com-backed game times and never derives application prediction timestamps
from external websites.

Official evidence collection is separate and read-only:

```powershell
python v4_web/scripts/collect_nba_official_evidence.py `
  --output-dir C:\path\outside\repo\nba-raw `
  --evidence-json C:\path\outside\repo\nba-evidence.json `
  --fetch
```

It targets only missing game times, rate-limits requests, stores raw-response
hashes, and does not modify the prediction database.
---

## Environment variables (`.env`)

Copy [`.env.example`](.env.example) to `.env` for local development. The
application loads this file only as a convenience; deployment environments
should provide secrets through their secret manager or environment settings.
Existing environment variables always take precedence.

```
FOOTBALLDATA_ORG_KEY=your_key_here
BBS_API_KEY=your_bbs_key_here
PARSE_BOT_KEY=your_parsebot_key_here   # optional
SOFASCORE_RAPIDAPI_KEY=your_rapidapi_key_here   # legacy v3 sync only
NBA_HISTORY_DB_PATH=v4_web/nba/sql/nba_stats.sqlite       # optional override
NBA_PBP_DB_PATH=v4_web/nba/sql/nba_stats_pbp.sqlite      # optional override
FOOTBALL_PREDICTIONS_DB_PATH=v4_web/data/predictions.db   # optional override
NBA_PREDICTIONS_DB_PATH=v4_web/predictions.db             # optional override
LIVE_CAPTURE_ENABLED=1        # 0 disables the server-side live capture loops
ADMIN_API_TOKEN=...           # required for /admin/* endpoints
```

Never commit `.env` or real credentials. Any credential that was previously
committed must be revoked and replaced at its provider before production use.
