# 📐 DOCUMENTATION.md — V4.2 Technical Reference

Full technical documentation for the Melios Dira Odds V4.2 football and NBA
prediction system. Covers the mathematical models, data pipelines, API
integrations, architecture decisions, and known limitations.

---

## Table of contents

1. [System overview](#1-system-overview)
2. [Models (summary)](#2-models-summary)
3. [Data pipeline](#3-data-pipeline)
4. [API integrations](#4-api-integrations)
5. [Application architecture](#5-application-architecture)
6. [Pages and routes](#6-pages-and-routes)
7. [Database schema](#7-database-schema)
8. [Key constants and configuration](#8-key-constants-and-configuration)
9. [Model performance and current status](#9-model-performance-and-current-status)
10. [Known issues and limitations](#10-known-issues-and-limitations)
11. [Architecture decisions log](#11-architecture-decisions-log)

---

## 1. System overview

The system has two layers:

**Mathematical engines** — football uses Dixon–Coles (DC) for pre-match
probabilities and an 8→40→20→3 PyTorch classifier (live network v5) for live
match-state probabilities. The NBA dashboard uses Elo before tip-off and a
14-feature PyTorch classifier (live network v4) during games. Separate, result-driven rating layers can
adjust football DC factors or NBA Elo ratings when their walk-forward
evaluations pass scoring-rule gates; neither retrains neural-network weights.

**Dashboard** — a FastAPI server serving Jinja2 HTML templates. All predictions, pitch rendering, and match data are computed server-side and injected into templates. No client-side JavaScript frameworks; SVG graphics are generated in Python and served as inline strings.

The models have distinct jobs: DC is used before kickoff; the neural network is
used after the match starts. The neural net performed worse than DC in the
recorded pre-game holdout, so its strong internal live-snapshot score is not
used to justify pre-match predictions. See [`FOOTBALL_MODEL.md`](FOOTBALL_MODEL.md)
for the full equations, feature definitions, training procedure and current
adaptive-rating status.

The NBA model has its own lifecycle and feature contract; see
[`NBA_MODEL.md`](NBA_MODEL.md) for its probability equations, its inputs,
training artifacts and temporal test folds, result-driven Elo adjustment, and
documented provenance gaps.

### 1.0 Seven-phase diagnostic and retraining program

The model-quality work follows seven ordered phases. Each phase preserves
production state and separates evidence collection from model changes. Missing
historical facts are quarantined rather than reconstructed from unrelated
sources, and candidate artifacts are never promoted from incomplete samples.

#### Phase 1 - Production preservation - complete

The production baseline was preserved before diagnostics. The snapshot process
records model artifacts, scalers, priors, calibration files, prediction
databases, Git metadata, SHA-256 hashes, SQLite integrity checks and table
counts. It remains the comparison and rollback reference.

#### Phase 2 - Settlement and provenance verification - complete

Settlement audits checked authoritative scores, prediction timing, duplicate
identifiers, stale unsettled rows and invalid timestamps. Football
post-kickoff predictions and NBA rows without verified pregame timestamps were
excluded from trusted evaluation, not silently rewritten.

The evidence hierarchy is:

| Evidence | Primary use |
|---|---|
| Official league, UEFA, club or competition match centre | Football identity, fixtures, lineups, availability and results |
| NBA.com schedule, game page or box score | NBA game time, identity and results |
| ESPN or another reputable provider | Secondary corroboration |
| Application logs and database timestamps | When this application generated a prediction |

#### Phase 3 - Performance and calibration measurement - complete

Accuracy, Brier score, log loss, calibration, confidence-band behavior,
league breakdowns and rolling performance were measured. Trusted metrics
exclude post-kickoff football predictions and NBA predictions without verified
pregame timestamps. The findings were recent NBA degradation with
overconfidence and incomplete football adjusted-input coverage. Calibration
results remained diagnostic and were not promoted.

#### Phase 4 - Learning-loop audit - complete

The feedback audit excluded post-kickoff football rows, restricted NBA
acceptance to verified pregame rows, identified stale football rating and NBA
Elo state, and confirmed that neural weights remain offline artifacts. An NBA
calibration candidate improved one evaluation while football calibration
regressed; neither candidate was promoted.

#### Phase 5 - Data quality, remediation and provenance - conditionally complete

The remediation work delivered:

1. Fail-closed contract validation for the ordered 11-feature football and
   16-feature NBA inputs.
2. Classification of all 173 football prior fallbacks as canonical teams
   missing trained priors, not alias mismatches.
3. Classification of all 465 missing adjusted football probability sets:
   271 not-started fixtures and 194 legacy rows whose original attempt reason
   was not persisted. No adjusted probabilities were imputed.
4. Immutable provider-attempt telemetry containing provider, status, reason,
   provider match ID, source/observed times, latency, cache age and details.
5. NBA provenance fields, official-evidence collection, dry-run repair,
   response hashing and quarantine handling. The audit found 102 missing NBA
   game times and 141 missing application prediction timestamps.
6. Feature provenance for new football live neural and NBA single/batch neural
   inference, including ordered vectors, model version, schema hash, source
   metadata, cutoff/generated times and missing/fallback flags.
7. Versioned baseline generation and drift reports for missingness, quantiles,
   range violations, PSI and KS statistics.

The remediation gates pass: contracts, cutoff ordering, timestamp quarantine
and adjusted-input classification are valid. The operational drift gate is
deferred because the current football database contains zero complete runtime
feature vectors, the NBA database contains one, and the original verified NBA
16-feature training dataset is unavailable locally. Scaler statistics and
current inference rows are not valid replacements, and historical vectors are
not fabricated.

#### Phase 6 - Candidate retraining and evaluation - preparation only

Phase 6 may prepare larger chronological training and holdout sets, exclude
quarantined rows, train candidates offline, and compare them using accuracy,
Brier score, log loss, calibration and league/season slices. It may not
overwrite production weights or promote artifacts while the deferred drift
gate is incomplete.

#### Phase 7 - Safe promotion and monitoring - not started

Promotion requires verified holdout improvement, complete provenance and drift
reports, passing model contracts, a rollback snapshot and a defined
post-promotion monitoring window. A candidate that fails any gate remains an
offline artifact.

#### Current stopping point

The project is at **conditional Phase 5 closure / Phase 6 preparation**. The
remaining operational evidence is:

1. at least 30 complete runtime observations for every monitored football
   feature;
2. at least 30 complete runtime observations for every monitored NBA feature;
3. a verified or reproducibly rebuilt NBA training-feature dataset; and
4. complete football and NBA drift reports passed into the final validator.

Phase 6 offline preparation may continue. Phase 7 promotion and production
replacement remain blocked until these requirements pass.

#### Phase 5 closure record (2026-12-01)

The full plan, owner decisions and closure criteria are in
[`docs/PHASE5_CLOSURE_AND_PHASE6_PLAN.md`](docs/PHASE5_CLOSURE_AND_PHASE6_PLAN.md).
This record freezes the state at the start of that plan.

**Evidence environment.** The owner's laptop is the evidence environment and
its local SQLite files are the evidence store. Hosted deployment (Render,
Railway) is shelved until the application runs well locally. The live
prediction databases are no longer tracked in Git; they are protected by
`backup_databases.py` backups kept outside the repository.

**Frozen quarantine.** These records stay excluded from trusted evaluation.
Nothing is imputed, reconstructed from unrelated sources, or backfilled:

| Item | Count |
|---|---|
| NBA predictions without an official game time | 102 |
| NBA predictions without an application prediction timestamp | 141 |
| Football predictions logged after kickoff | 20 |
| Football rows missing adjusted probabilities | 465 (271 fixtures not started at audit time; 194 legacy rows without a persisted attempt reason) |

Read-only manifests produced at freeze time are kept outside the repository
(`phase5-closure-20261201/`) with these SHA-256 hashes:

| File | SHA-256 |
|---|---|
| `nba-provenance.json` | `38722edc9afe57169b2e0c572a4a14f50ef33e62f6402049c08b7f2c5042d211` |
| `adjusted-input-provenance.json` | `22cfeb8bc7040812c7f0a5a58a5a96ce179793d7c25f8c378052d457c5eb3ca4` |
| `phase5-data-feature-quality.json` | `c0bbd1f7f0a6fc26af50edad3eb40c34d6ecf1d02d4e09cbeadc2c24124315f6` |
| `phase5-validation.json` (status `blocked`) | `bdae197c8cb58e3344443bac1d9088551b38ef6cb103b292fafa5f645d32075a` |

**Football training baseline.** The baseline will be built from the
reproduced training split of `data/processed/features_v4.parquet`, not the
whole file. Re-running the notebook's `GroupShuffleSplit(random_state=42)`
split yields 84,343 training rows, equal to `scaler_v4.n_samples_seen_`, and
the training-row feature means match the scaler means to within 4e-5. This
verifies that the split is the one the production model was trained on.
`is_knockout` and `is_neutral_venue` are 0 in every training row; they are
range-checked only and excluded from distribution tests.

**NBA training baseline.** Not available at freeze time: the original
16-feature training dataset is absent. It will be rebuilt from the documented
Kaggle play-by-play source (version 57) using the serving feature code, then
verified against the `scaler_v3` fingerprint (962,871 rows and per-feature
mean/standard deviation) and the walk-forward test-fold sizes (171,070,
167,957 and 166,954). The scaler is used only to check the rebuild, never as
a substitute baseline. If the rebuild does not match, the NBA live model is
treated as unverifiable and must be retrained on the rebuilt data.

*Update 2026-12-02: rebuilt and fingerprint-verified.* Kaggle v57 was
downloaded and verified (`nba_stats_pbp.sqlite` SHA-256 `fb9ee298…a0dc815d`,
18,256,950 rows, quick_check ok; `nba_stats.sqlite` `f1d509d3…9d18be`).
`v4_web/scripts/rebuild_nba_training_features.py` reproduces the training
rows: the 2022-23 fold has exactly 171,070 rows, the other folds are within
0.2 %, and seasons 2018-19 to 2023-24 give 962,453 rows (scaler 962,871;
−0.04 %, three games lack play-by-play in v57). A scaler fitted on the
rebuilt rows differs from `scaler_v3` by at most 1.5 % of scale in mean and
0.5 % in standard deviation. The Elo replay (K 20, no margin-of-victory term,
about two-thirds carried over each season) ends within 9.4 points RMSE of
`elo_ratings_v3.json` (correlation 0.998). The original training code is
still absent, so the row rule was recovered from the data: one row per
play-by-play action that carries a score. That rule differs from the live
app's walker, which adds two NBA skews (`lead_changes_norm`, `possession`) to
those below. The dataset manifest and fingerprint report are kept in
`data/nba_rebuild/` (git-ignored) and copied to the evidence folder; the
drift baseline is built from seasons 2018-19 to 2023-24
(`split_specs/nba_live_v3_train.json`). The live network v4 (from
2026-12-02) has its own baseline: version `nba-neural-live-v2`, 888,354 rows,
no known skews, split spec `split_specs/nba_live_v4_train.json`, source
`data/nba_rebuild/nba_live_v4_train.parquet`. Its provenance vectors use model
version `nba-neural-live-v2`.

**Known training/serving skews.** A drift alert on these is expected:

- Football `lead_changes_norm`: training counts the first goal as a lead
  change; live serving counts one only once both teams have scored. At 1–0
  the model was trained on 1.0 but receives 0.0.
- Football training goal times are synthetic (minutes 44 and 75).
- NBA `home_avail_delta` and `away_avail_delta` were constant 0 in training.
- NBA Elo spread: training Elo standard deviation ≈ 91; the serving file
  `elo_ratings_v3.json` ≈ 131 and the accepted replay state ≈ 116.

**Measured pregame quality at freeze time.** Over 245 settled NBA games
(including quarantined rows, so diagnostic only) the pregame Elo Brier score
was 0.288, worse than a constant 50% forecast (0.250). Picks the model rated
80–90% likely won 50.9% of the time. NBA pregame pages now carry a caveat
until a corrected model passes the Phase 7 gates.

**Gate status.** Remediation controls pass. The drift gate remains
**deferred, not passed**: it carries forward as a Phase 7 operational gate and
is evaluated per model once the drift tooling fixes and live capture in the
plan are in place.

### 1.1 Continuous integration

The repository's CI workflow is `.github/workflows/ci.yml`. It runs on every
push and pull request using Python 3.11 and performs four checks:

1. Install the versions declared in `requirements.txt`.
2. Compile the `v4_backend` and `v4_web` Python sources.
3. Compile every Jinja template under `v4_web/templates`.
4. Run the application tests under `v4_web/tests`.

The workflow does not call live sports providers. Tests mock provider responses
where necessary so CI remains deterministic and does not require API keys.
Browser interaction and responsive smoke tests remain release-validation
checks until they are added to the repository's automated test harness.

### 1.2 Configuration and secrets

`v4_web/config.py` is the single loader for local configuration. It reads
simple `KEY=VALUE` entries from the repository-root `.env` when present, but
never overwrites variables already supplied by the process environment. This
keeps deployment-provided secrets authoritative and allows CI to run without a
local `.env`.

The committed `.env.example` lists supported credentials and optional model or
data-path overrides. The real `.env` is ignored and must never be committed.
Provider credentials are optional at runtime; unavailable providers continue
to use the application's existing fallback and warning behavior.

The repository previously contained credentials in tracked configuration and a
legacy hard-coded RapidAPI key. Those values have been removed from the current
tree. They must be revoked and replaced at their providers because removing
them from the current tree does not erase historical Git commits.

### 1.3 Security baseline

The FastAPI application uses `TrustedHostMiddleware` with `ALLOWED_HOSTS`.
Local development defaults to `localhost`, `127.0.0.1`, and `testserver`; the
Render configuration supplies the deployed hostname explicitly.

Responses include `X-Content-Type-Options`, `X-Frame-Options`,
`Referrer-Policy`, and `Permissions-Policy`. API and administrative responses
are marked `no-store`; HSTS is sent only when the request is HTTPS or the
deployment proxy reports HTTPS.

The operational endpoints `/admin/*` and `/nba/debug` require
`Authorization: Bearer <ADMIN_API_TOKEN>`. If no token is configured they
return `503` rather than becoming unauthenticated. Public pages, `/health`,
and fan-voting endpoints remain public by design.

### 1.4 Health checks and monitoring

`/health/live` is a liveness probe and only confirms that the process can
serve requests. `/health/ready` and the backwards-compatible `/health` endpoint
check the locally loaded football and NBA models plus both SQLite databases.
They return `200` with `"status": "ready"` when all checks pass and `503` with
`"status": "degraded"` otherwise. They do not call external sports providers,
so monitoring does not consume API quota or fail because a provider is
temporarily unavailable.

The application records in-memory request totals, error totals, and status-code
counts. `/admin/metrics` exposes a snapshot of those counters behind the admin
bearer token. Counters reset when the process restarts; durable log shipping
and alerting remain deployment-level responsibilities.

### 1.5 External API resilience

`v4_web/http_resilience.py` provides bounded exponential retry for read-only
provider requests. It retries transport failures and transient HTTP statuses
408, 425, 429, 500, 502, 503, and 504, with a maximum of two retries and no
retry for authentication or other permanent client errors.

The helper is used by the core football, NBA fallback, fixture, lineup, player,
and profile clients. Each client retains its existing timeout and fallback
behavior; cached clients serve stale data when a refresh fails. Retries are
bounded so a provider outage cannot block a request indefinitely or create an
uncontrolled request storm.

### 1.6 Database backups and migrations

The football database is `v4_web/data/predictions.db`; the shared NBA
prediction database is `v4_web/predictions.db`. Startup records the current
schema baseline in SQLite `PRAGMA user_version` through
`v4_web/database_migrations.py`. Future schema changes must be added as
numbered, atomic migrations rather than unguarded ad-hoc `ALTER TABLE` calls.

`v4_web/database_maintenance.py` uses SQLite's online backup API and runs
`PRAGMA integrity_check` before and after each copy. The
`v4_web/scripts/backup_databases.py` command creates timestamped backups for
both databases and fails if either source is missing or corrupt. Backups must
be scheduled and copied to durable off-host storage; local files and a Render
filesystem are not sufficient disaster-recovery storage.

For model diagnostics or retraining, first create a complete Phase 1 state
snapshot outside the repository:

```powershell
python v4_web/scripts/snapshot_model_state.py --output-dir C:\path\outside\repo\backups
```

The snapshot copies the football and NBA model artifacts, football priors, and
both prediction databases. Its `manifest.json` records SHA-256 hashes, file
sizes, Git revision/status, SQLite integrity results, and row counts for every
application table. The command is read-only against the source databases and
must be run before any retraining or result-repair work.

### 1.7 Completed-result settlement audit

Phase 2 uses `v4_web/scripts/audit_prediction_results.py` to inspect both
prediction stores without modifying them:

```powershell
python v4_web/scripts/audit_prediction_results.py `
  --json-out C:\path\outside\repo\phase2-settlement-audit.json
```

The audit checks whether final scores, result flags, correctness metrics, and
timestamps agree. It also reports predictions recorded after kickoff, stale
unsettled games, partial scores, invalid outcome values, and duplicate logical
fixtures. The JSON report includes up to 20 examples for each anomaly class.
NBA games without a valid pregame timestamp are reported as unverified rather
than treated as valid training/evaluation samples.

### 1.8 Settlement classification inventory

Phase 4 starts with the read-only classification command:

```powershell
python v4_web/scripts/classify_prediction_settlement.py `
  --json-out C:\path\outside\repo\phase4-settlement-inventory.json
```

The inventory assigns categories and bounded examples for unsettled records,
missing scores, missing timestamps, post-kickoff predictions, missing adjusted
football probabilities, duplicate IDs, and invalid settlement fields. It
does not call providers or modify production databases. The resulting
classification is the input to evidence reconciliation and must not itself
be treated as approval to repair rows.

### 1.9 Performance report

Phase 3 uses the read-only performance report command:

```powershell
python v4_web/scripts/report_prediction_performance.py `
  --json-out C:\path\outside\repo\phase3-performance-report.json
```

Football probabilities are normalized from the stored percentage values and
are evaluated separately for pre-lineup and adjusted predictions. The report
includes accuracy, multiclass Brier score, log loss, confidence calibration,
league breakdowns, and rolling 7/14/30/90-day windows. NBA evaluation uses
only rows with verified pregame timestamps and complementary probabilities;
completed but unverified rows are counted as exclusions. This phase is
diagnostic only and does not repair records, retrain weights, or promote
artifacts.

### 1.10 Phase 4 provenance and candidate evaluation

Phase 4 adds four read-only diagnostics:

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

The reconciliation command uses only persisted local evidence and emits
proposals or unresolved records; it never calls providers or writes rows.
`apply_settlement_repairs.py` is dry-run by default and requires both an
approval manifest and `--apply`. It validates captured before-values,
updates rows transactionally, and records an audit row for every applied
repair.

The current run found no evidence-backed repair proposals. It therefore
changed no prediction records. NBA temperature scaling improved the current
small holdout's Brier score and log loss, while football calibration
regressed; neither candidate was promoted. Neural retraining and production
promotion remain blocked until timestamp and settlement coverage improve.

### 1.11 Main Phase 4 learning feedback audit

The main diagnostic Phase 4 command is:

```powershell
python v4_web/scripts/audit_learning_feedback.py `
  --json-out C:\path\outside\repo\phase4-learning-feedback-audit.json
```

The audit verifies result-driven update eligibility, compares persisted
rating-state hashes with current eligible results, checks model-update history,
and distinguishes bounded rating/Elo updates from offline neural artifacts.

Football feedback now requires complete scores, valid pregame probabilities,
and a non-null prediction timestamp before kickoff. NBA Elo may replay
finalized regular-season results for state estimation, but candidate acceptance
metrics use only timestamp-verified pregame rows. This prevents post-kickoff
football backfills and unverified NBA predictions from becoming ordinary
model-evaluation evidence.

The current audit found 20 football post-kickoff rows excluded, 84 completed
regular-season NBA rows without verified pregame predictions, and stale
persisted rating/Elo state hashes requiring a controlled refresh after
settlement reconciliation. No neural retraining or artifact promotion was
performed.

### 1.12 Phase 5 data and feature quality

Run the read-only Phase 5 audit with:

```powershell
python v4_web/scripts/audit_data_feature_quality.py `
  --json-out C:\path\outside\repo\phase5-data-feature-quality.json
```

It checks model/scaler feature counts and order, provider-cache failures and
staleness, football team-prior fallbacks, NBA team-ID coverage and game-ID
composition, timestamp validity, probability completeness, and persisted
model versions. It also explicitly reports where the current storage model
cannot measure distribution drift, post-match feature leakage, or runtime
fallback rates.

The current report found matching 11-feature football and 16-feature NBA
contracts, 173 football team-prior fallbacks, 465 missing adjusted football
probability sets, five persisted FotMob failure entries, 52 cache entries
older than 24 hours, one NBA ID absent from the Elo artifact, 102 missing NBA
game timestamps, and 141 missing NBA prediction timestamps. The single
unknown NBA ID belongs to a London preseason record, so it requires explicit
season/exhibition handling rather than an automatic team-map rewrite.

The football mapping audit now distinguishes alias-related observations from
canonical names that simply lack a trained prior. All 173 observed fallbacks
are currently in the latter category, so no unverified aliases were added.
Missing adjusted inputs are also grouped without imputation: the current
inventory contains 271 fixtures that had not started at audit time and 194
historical rows whose adjustment-attempt reason was not persisted by the
older pipeline.

Generate the read-only historical adjustment manifest with:

```powershell
python v4_web/scripts/classify_adjusted_input_provenance.py `
  --json-out C:\path\outside\repo\adjusted-input-provenance.json
```

The manifest records application telemetry when available and quarantines
legacy rows when their original cause cannot be proven. Football fixture and
result evidence should come from the applicable official league, UEFA, or
club match centre; ESPN and other providers are corroborating sources.
Application timestamps remain authoritative for when this application created
the prediction. The manifest does not rewrite probabilities.

NBA timestamp provenance can be exported with:

```powershell
python v4_web/scripts/classify_nba_provenance.py `
  --json-out C:\path\outside\repo\nba-provenance.json
```

NBA.com schedule and box-score pages are the primary game-time evidence;
ESPN is secondary corroboration. Missing official game times and missing
application prediction timestamps remain quarantined until evidence-backed
repair is approved.

Evidence-backed NBA repairs are dry-run by default:

```powershell
python v4_web/scripts/repair_nba_provenance.py `
  --evidence-json C:\path\outside\repo\nba-evidence.json

python v4_web/scripts/repair_nba_provenance.py `
  --evidence-json C:\path\outside\repo\nba-evidence.json `
  --apply
```

The tool accepts only NBA.com-backed game times, rejects invalid UTC values,
source conflicts, unknown competition types, and existing timestamp conflicts.
External websites never establish an application prediction timestamp; that
requires application-log evidence.

Feature provenance is persisted in the `feature_provenance` table. New
football pre-lineup and adjusted snapshots, and new NBA pregame predictions,
record model version, ordered feature-schema hash, feature values when
available, source metadata, generated time, cutoff time, and missing/fallback
flags. Existing predictions without these records remain legacy-unverified.
The Phase 5 audit reports coverage and flags any vector generated after its
`cutoff_at`. `cutoff_at` is the decision deadline: kickoff or tip-off for
pregame snapshots, and the generation time for live snapshots. Zero checkable
rows is reported as `not_measurable`, which fails the gate.

Live vectors are deduplicated to one row per game and time bucket (football:
the training grid 0, 5, …, 90; NBA: quarter × 3-minute block) and are only
captured while a game is in progress. Vectors built from defaults (for example
the NBA scoreboard fallback) carry `fallback_flags_json` and are excluded from
drift by default. Timestamps are written in one UTC form (`+00:00`).

Feature drift monitoring requires a versioned training-distribution summary
built from the training split, not the whole file:

```powershell
python v4_web/scripts/build_feature_baseline.py `
  --source data\football_live_rebuild\snapshots_train.parquet `
  --split-spec v4_web\scripts\split_specs\football_live_v5_train.json `
  --feature-cols goal_diff,minute_norm,is_second_half,home_rank_norm,away_rank_norm,rank_diff,score_state,strength_x_time `
  --version football-neural-live-v5 `
  --source-label "P6.3 ESPN goal timelines, train split" `
  --json-out C:\path\outside\repo\football-training-feature-summary.json

python v4_web/scripts/monitor_feature_drift.py `
  --db C:\path\outside\repo\predictions.db `
  --baseline-json C:\path\outside\repo\football-training-feature-summary.json `
  --snapshot-kind football_live_neural `
  --model-version football-neural-live-v5 `
  --schema-hash <feature_schema_hash from feature_provenance> `
  --min-vectors 200 `
  --json-out C:\path\outside\repo\feature-drift.json
```

For the live v5 network, the source is the training subset written by
`rebuild_football_live_candidate.py`: 90,129 rows, equal to `scaler_v5`
`n_samples_seen_`. It has no known skews. The v4 spec
(`football_live_v4_train.json`) reproduces the notebooks' two-stage
`GroupShuffleSplit` (seed 42) and the 84,343 rows `scaler_v4` was fitted on; the baseline records the split hash. The monitor refuses to run
without the snapshot-kind, model-version and schema-hash filters and reports
vectors and distinct games. Gates per feature: at least 30 distinct games
(and `--min-vectors 200` for live models); PSI < 0.10 pass, 0.10–0.25 warn,
> 0.25 fail; more than 1 % of values outside the training range fails;
features constant in training get the range check only; KS is reported but
not gated, because live vectors from one game are autocorrelated. Features
listed as known skews report `known_skew`: they block promotion of that model
but not Phase 5 closure. Scaler mean and scale alone are not treated as a
training distribution.
Run the final gate with one `--drift-report` argument per sports report after
both reports are complete. This is a production-promotion gate, not a blocker
for Phase 6 offline preparation.

#### Local storage, backups and live capture (Phase 5 batch 3)

Database locations default to `v4_web/data/predictions.db` (football) and
`v4_web/predictions.db` (NBA). Override them with `FOOTBALL_PREDICTIONS_DB_PATH`
and `NBA_PREDICTIONS_DB_PATH` in the environment or the repo-root `.env`; the
app and every script resolve paths through `v4_web/db_paths.py`.

Daily backups run from Windows Task Scheduler as the current user:

```powershell
pwsh v4_web/scripts/register_backup_task.ps1 -OutputDir C:\Users\<you>\Documents\MeliosDira-backups
```

The task runs at 12:00 local time (or as soon as the laptop is awake after a
missed run), keeps 30 days, never prunes after a failed run, and appends one
line per database to `backup-log.txt` in the output folder.

Live feature vectors are captured by background loops started with the app
(`v4_web/live_capture.py`), not by page views; set `LIVE_CAPTURE_ENABLED=0` to
turn them off. Football is polled every 150 s and NBA every 180 s, and
providers are only called when a logged fixture is inside its match window.
Premier League vectors use the FPL feed's live minute. football-data.org gives
no live minute, so other leagues use a minute estimated from kickoff and are
flagged `minute_estimated_from_kickoff`; the drift monitor excludes flagged
vectors by default. Every run, including runs with no live games, is written
to `capture_runs` in that sport's database, so gaps in coverage (laptop asleep
or app stopped) are visible. Nothing is backfilled.

Collect official evidence outside the repository with:

```powershell
python v4_web/scripts/collect_nba_official_evidence.py `
  --output-dir C:\path\outside\repo\nba-raw `
  --evidence-json C:\path\outside\repo\nba-evidence.json `
  --fetch
```

The collector targets only rows missing `game_time_utc`, rate-limits requests,
stores raw responses and SHA-256 hashes, classifies competition type from the
official game ID prefix, and never writes prediction data.

New football pre-lineup rows persist `pre_input_metadata` containing the
provider/competition source, original and canonical team names, alias usage,
and whether each team used a missing-prior fallback. Lineup processing also
persists `adj_status`, `adj_reason`, `adj_source`, and `adj_source_at`; failed
lineup attempts remain explicitly unavailable or errored and never receive
fabricated adjusted probabilities. If FotMob is not configured, active
fixtures are explicitly recorded as `provider_not_configured` rather than
remaining indistinguishable from an unattempted adjustment.

### 1.13 Performance and load checks

`GZipMiddleware` compresses responses larger than 1 KiB when the client sends
`Accept-Encoding: gzip`. Request metrics track total duration, maximum duration,
and requests taking at least one second; these values are exposed only through
the authenticated `/admin/metrics` endpoint and reset when the process
restarts.

`v4_web/scripts/load_test.py` provides a dependency-free concurrency smoke test
for a running instance. It reports success/failure counts and p50, p95, and
maximum latency. Run it against `/health/live` first to measure application
overhead without external provider calls, then use representative read-only
routes in a controlled staging environment. Do not treat this small utility as
a capacity guarantee or run it against production without an approved test
window.

### 1.14 Privacy and fan voting

Fan voting is an optional feature and is not required to browse the site. The
front end requests explicit opt-in before it creates or reads the random
browser identifier used to prevent duplicate votes. The server stores a
SHA-256 hash of that UUID, the event identifier, the selected outcome, and a
UTC timestamp; it does not intentionally store names, email addresses, or IP
addresses in the fan-vote tables.

`FAN_VOTE_RETENTION_DAYS` controls automatic deletion of old vote rows and
defaults to 90. The public `/privacy` page describes the processing,
withdrawal by clearing site storage, retention, and data-subject rights. It
must be completed with the operator's legal identity and contact details
before deployment. Hosting/provider access logs require separate retention,
access-control, and deletion policies.

This is an implementation baseline for GDPR and Kenya's Data Protection Act,
not a legal determination. Before launch, the operator must confirm the
controller/processor roles, lawful basis and consent records, children's-data
approach, cross-border transfers, security incident process, and response
route for requests or ODPC complaints.

---

### 1.15 SEO and sharing metadata

The shared `base.html` template emits a page title, meta description,
canonical URL, Open Graph tags, Twitter summary metadata, and `WebSite`
JSON-LD. The canonical origin comes from `PUBLIC_BASE_URL`, with the Render
hostname as the local default; deployment must set it to the final HTTPS
hostname if the public domain changes.

`/robots.txt` permits public crawling while excluding `/admin/`, `/api/`, and
`/nba/debug`. `/sitemap.xml` lists stable public pages only. Match identifiers,
provider-backed endpoints, administrative data, and fan-vote APIs are not
included in the sitemap.

### 1.16 Public information and responsible-use pages

`/about`, `/contact`, and `/disclaimer` provide the operator identity,
feedback/privacy contact, and a short responsible-use notice. The disclaimer
states that the site is information only, takes no bets, is intended for
adults 18+, and points users to support resources. The supplied contact
details should be reviewed before deployment.

The NBA hub replaces technical ROC-AUC and Brier-score tiles with a projected
first-round playoff countdown, a plain-language season-status tile, a nightly
slate summary, a featured closest matchup, a playoff/play-in picture, streak
highlights, and recent results. These sections are derived from the schedule
and standings already loaded for the page and do not add provider calls.

The NBA match page is presented as a Game Centre with separate live and
post-game value. Its scoreboard includes local team crests, game state, lead
and margin context, while the live view combines a locally rendered,
home-team-specific NBA Cup-inspired court theme with the on-court lineup and
win-probability curve. The court uses the matching home-team image from
`v4_web/static/Court images/`, with local crest artwork and no hotlinked
editorial photography. When the primary box-score feed is unavailable, the
page parses ESPN summary player rows as a
fallback for Top Performers; if neither provider supplies player statistics,
the section states that limitation instead of fabricating values. Its
game-flow summary derives quarter scores, lead changes, biggest leads, and
scoring runs from the normalized play-by-play feed; the
`/nba/flow/{game_id}` endpoint supports live refreshes of those summaries.
Football league cards use separate final-matchday targets for the supported
2026/27 calendars and display the countdown in high-contrast white text.
Update those dates when official future-season calendars are published.

### 1.17 Accessibility and frontend asset delivery

The shared layout uses explicit keyboard focus outlines, stronger light-mode
contrast for labels and values, tabular numeric figures, empty alternative text
for decorative crest images, and a non-focusable decorative sport-toggle SVG.
Live polling pauses when the document is hidden and resumes when the visitor
returns to the tab.

Tailwind is compiled during development/build time with the v3.4.17 standalone
binary from `v4_web/tailwind.config.js` and `v4_web/tailwind.input.css`. The
generated `v4_web/static/tailwind.css` is served as a normal stylesheet; the
Tailwind CDN compiler is not loaded in visitors' browsers. The Tabler icon
font is pinned to 2.47.0 to avoid unreviewed upstream changes.

Open Graph sharing points to `v4_web/static/social-preview.png`, a 1200×630
PNG rather than an SVG so common social clients can render the preview.

The application shell uses a responsive top navigation instead of a fixed
left sidebar. Primary, league, and team links remain available in a
horizontal scroll row on narrow screens, while the main content uses the full
viewport width.
The shell uses a compact broadcast-style identity row above the navigation;
page context, live state, and the clock are grouped there, while privacy and
model details are presented in the page footer.
The identity row displays the NBA mark for NBA routes and the active league
crest for Football routes, followed by the current page title.
Countdown widgets use shared `data-countdown-target` and
`data-countdown-value` attributes and display months, days, and hours.
The Football Hub layout includes summary metrics, responsive league cards,
fixtures, current league leaders, and a featured fixture panel. The featured
fixture follows the selected league-table tab and shows standings positions,
the last five results from cached season match records, implied odds, and a
100% home/draw/away probability bar. League
standings use a Premier League fallback provider when the primary standings
request returns no rows.
Shared football team pages use the same fixed profile layout for all supported
leagues, and the navigation crest proxy resolves clubs from the cached
competition team records when they are not present in the small static crest
registry.
On NBA pages, the Conferences control uses a hover/focus dropdown whose links
target the existing `#East` and `#West` team-page anchors.
On Football pages, the Leagues control uses the same interaction pattern and
links to the five supported league dashboards.
Each league option displays its local crest asset.
Quick Teams and All Teams are also dropdown controls, with crest-backed team
links and a scrollable All Teams list.
The NBA Teams page enriches each card with the current conference rank from
the cached standings provider; unavailable standings display `—`.
On wide screens, conference panels flank a central court-themed playoff panel;
the layout stacks responsively on smaller screens.
The East panel is directionally mirrored for a balanced bracket-like layout,
and the playoff panel uses the locally stored
`static/larry-obrien-trophy.svg` illustration. The asset is by Xander89 and is
used under CC BY-SA 3.0 from Wikimedia Commons.

### 1.18 Deployment and rollback

The Render service definition uses `/health/ready` as its health check. This
requires the process, both model artifacts, and both SQLite stores to be ready
before the deployment is considered healthy. It does not test external
providers.

Release procedure:

1. Run compilation, template validation, and the complete test suite.
2. Run `backup_databases.py` to private off-host storage and verify the backup
   files.
3. Confirm deployment secrets, `ALLOWED_HOSTS`, `PUBLIC_BASE_URL`, and
   `FAN_VOTE_RETENTION_DAYS`.
4. Deploy the reviewed commit through Render.
5. Run `release_check.py` against the public HTTPS origin and inspect logs,
   readiness, error counters, and provider freshness.

Rollback procedure:

1. Stop promotion and record the failing release commit and observed symptoms.
2. Back up the current databases before changing code or data.
3. Redeploy the last known-good application commit.
4. Do not point older code at a newer schema unless compatibility was verified.
   If data restoration is required, preserve the current database first,
   restore a known-good compatible backup, and rerun readiness and release
   checks.
5. Rotate compromised credentials, record the incident, and only then resume
   traffic.

SQLite migrations are forward-numbered and startup refuses a database version
newer than the application supports. This deliberate failure is safer than
silently running old code against an unknown schema.

---

## 2. Models (summary)

The football prediction system is documented in detail in
[`FOOTBALL_MODEL.md`](FOOTBALL_MODEL.md). In summary:

- **Pre-match:** fitted Dixon–Coles team attack/defence priors generate expected
  goal rates and a 1X2 scoreline distribution; a bounded history-driven
  attack/concession factor is applied only for leagues where walk-forward
  validation accepts it.
- **Live:** the 8-feature neural classifier (v5, since 2026-12-02) consumes
  score, minute and normalized DC-strength features. It was trained on real
  goal minutes (ESPN) and does not consume xG or lead changes. It is used only
  after kickoff.
- **Optional lineup panel:** manually assigned key-player weights adjust
  expected goals when confirmed lineups are available; this remains a
  heuristic, separate from both trained models.

The NBA prediction system is documented in detail in
[`NBA_MODEL.md`](NBA_MODEL.md). In summary, pregame probabilities come from
Elo ratings with a 100-point home-court advantage; live probabilities come
from a 14-feature neural classifier (v4, since 2026-12-02). Its Elo inputs come
from a separate feature Elo kept on its training rule (`nba_feature_elo.py`).
A chronological replay of the pregame Elo can replace its baseline ratings
after at least 30 settled games, and only when Brier score improves without
worsening log loss. Neither Elo retrains the live classifier.

### 2.1 Monte Carlo simulation

**Purpose:** Simulate tournament outcomes and season finishes probabilistically.

**Champions League simulator (`simulate_cl_tournament`):**
- Input: 16 teams selected by the user from any of the 5 leagues
- Each simulation: random draw → R16 → QF → SF → Final
- Each match: sample outcome from DC win/draw/loss probabilities (γ=1.0, neutral venue)
- Draws go to a 50/50 penalty shootout
- Output: win probability per team, semi-final/quarter-final appearance rates, most probable bracket path
- 10,000 simulations, ~0.3 seconds

**PL season simulator (`simulate_pl_season`):**
- Input: current standings from fd.org + remaining fixtures from FPL
- Each simulation: sample a scoreline from Poisson(λ), Poisson(μ) for every remaining fixture, accumulate points
- Output: median final table with P10/P90 range, title/top 4/relegation probabilities per team
- 10,000 simulations, ~1.5 seconds

---

## 3. Data pipeline

### 3.1 Historical training data

**Source:** Understat via the `soccerdata` Python library.

**Script:** `v4_backend/historical_scraper.py`

**Output:** `v4_historical_data.sqlite` with table `matches_xg`:
```
league, season, date, home_team, away_team,
home_goals, away_goals, home_xg, away_xg
```

**Coverage:** 4 seasons (2021/22–2024/25) across all Big 5 leagues; the local
training ledger and feature set contain approximately 7,156 matches.

### 3.2 Prior training

**Script:** `v4_backend/notebooks/train_v4_priors.ipynb`, using
`v4_backend/dixon_coles_xg.py`.

**Method:**
1. Load `matches_xg` from SQLite
2. Set home advantage to total home xG / total away xG and apply match weight
   `exp(-0.0018 × days_ago)`.
3. Run SLSQP per league to fit α, β and ρ.
4. Enforce mean(α) = 1 and bounds on α, β and ρ.
5. Save to `v4_priors.json`

The objective combines continuous xG Poisson log-likelihood terms with a
Dixon–Coles low-score correction based on actual integer scores. Full
equations, constraints, fallback behavior and the runtime probability
calculation are in [`FOOTBALL_MODEL.md`](FOOTBALL_MODEL.md).

**Output format:**
```json
{
  "ENG-Premier League": {
    "meta": { "gamma_home_advantage": 1.236, "rho_draw_correction": -0.003 },
    "teams": {
      "Arsenal": { "alpha": 1.327, "beta": 0.873 },
      ...
    }
  }
}
```

The figures shown are the rounded current Premier League entries. The fitted
\(\rho\) is not the separate `DRAW_PROPENSITY` 1X2 adjustment.

### 3.3 Neural net training

**Dataset builder:** `v4_backend/build_v4_dataset.py`

**Training notebook:** `v4_backend/notebooks/train_v4_neural.ipynb`

The builder creates 5-minute snapshots from completed league scores. Since the
historical ledger has no goal times, it approximates events at minutes 44 and
75. The recorded parquet contains 140,620 snapshots from 7,156 matches across
five leagues and seasons 2021/22–2024/25. The notebook splits by `match_id`
(60/20/20), scales features using training rows only, trains the 11→40→20→3
network with weighted cross-entropy, selects a validation temperature, and
saves `football_v4.pth` plus `scaler_v4.pkl`. It does not train from live xG.
See [`FOOTBALL_MODEL.md`](FOOTBALL_MODEL.md) for all parameters and recorded
validation results.

The 44/75 approximation taught that network that leads never change. The
serving network is therefore v5, rebuilt in P6.3 with
`v4_web/scripts/fetch_espn_goal_timelines.py` (real goal minutes from ESPN)
and `rebuild_football_live_candidate.py` (same match split, GPU training).
v5 saves `football_v5.pth` and `scaler_v5.pkl`.

### 3.4 Live data flow (runtime)

```
FPL API (no key)
  → get_upcoming_fixtures()
  → Fixture strip on match page
  → Prediction job: log upcoming PL matches

Big Balls Sports (BBS_API_KEY)
  → La Liga fixtures, live scores, match detail
  → Fixture strip on La Liga match page
  → Prediction job: log upcoming La Liga matches + results

football-data.org (FOOTBALLDATA_ORG_KEY)
  → Supported competition fixtures and finished scores (PL, Serie A,
    Bundesliga, Ligue 1)
  → Prediction job: log pre-match estimates and settle results

ESPN public soccer API (no key)
  → Pregame lineups (primary since 2026-12-02)
  → Schedule: corrects logged kickoffs (placeholders, reschedules)

FotMob via parse.bot (PARSE_BOT_KEY)
  → Lineup fallback, used only when ESPN cannot identify the match
  → Rejected upstream (HTTP 401) since about 2026-11-30

NBA stats API via nba_api (no key)
  → Scoreboard, live game state, play-by-play
  → Hourly results sync into nba_game_results (feature Elo)

Server-side live capture (live_capture.py)
  → Football every 150 s, NBA every 180 s
  → One feature-provenance vector per game per time bucket

TheSportsDB (key "3", free)
  → Player cutout photos
  → Player career history (former teams + badges)
```

---

## 4. API integrations

### 4.1 football-data.org

**Base URL:** `https://api.football-data.org/v4`

**Auth:** `X-Auth-Token: {FOOTBALLDATA_ORG_KEY}` header

**Endpoints used:**
| Endpoint | Purpose |
|----------|---------|
| `GET /competitions/{code}/matches` | Fixtures and finished scores (`PL`, `SA`, `BL1`, `FL1`) |
| `GET /competitions/{code}/standings` | League tables (PL season simulator, league pages) |
| `GET /competitions/{code}/teams` | Team lists and crests |
| `GET /matches/{match_id}` | Single match detail (not reliable on free tier) |

**Key facts:**
- Free tier: 10 requests/minute; it covers the major European leagues. This
  app uses it for the Premier League, Serie A, Bundesliga and Ligue 1 (La Liga
  comes from BBS).
- No live minute is reported; the live capture estimates it from kickoff and
  flags those vectors `minute_estimated_from_kickoff`
- Uses the season start year: 2026/27 → `season=2026`; the client selects it dynamically
- Returns team names with `FC` suffix (e.g. `"Arsenal FC"`) — stripped in `norm()` before matching
- Score updates are delayed by several hours on the free tier

**Client:** `v4_web/footballdata.py`

---

### 4.2 FPL API (Fantasy Premier League)

**Base URL:** `https://fantasy.premierleague.com/api`

**Auth:** None

**Endpoints used:**
| Endpoint | Purpose |
|----------|---------|
| `GET /bootstrap-static/` | Team names, player list |
| `GET /fixtures/` | All PL fixtures with kickoff times |

**Key facts:**
- Completely free, no key required
- Occasionally returns 403 (IP rate limit) — the client (`fpl.py`) serves stale cache when this happens
- Kickoff times are in UTC; displayed in EAT (UTC+3) throughout the UI

**Client:** `v4_web/fpl.py`

---

### 4.3 Big Balls Sports (BBS)

**Base URL:** `https://api.bigballssports.com/v1`

**Auth:** `x-api-key: {BBS_API_KEY}` header

**Endpoints used:**
| Endpoint | Purpose |
|----------|---------|
| `GET /matches?sport=football&league=laliga` | La Liga upcoming + live fixtures |
| `GET /matches/{uuid}` | Single La Liga match detail (live score, events) |
| `GET /scores?sport=football&league=laliga` | Today's La Liga scores |

**Key facts:**
- Used exclusively for La Liga (PL endpoints exist but not yet integrated)
- Returns BBS-specific UUIDs (prefixed as `bbs_` in our system)
- The live poll endpoint `/live/bbs_{uuid}` hits BBS every 30 seconds during a live match
- Stale cache served if BBS is down (TTL = 5 minutes)

**Client:** `v4_web/bbs.py`

---

### 4.4 FotMob via parse.bot

**Base URL:** `https://api.parse.bot/scraper/<scraper id>` (see `fotmob.py`)

**Auth:** `X-API-Key: {PARSE_BOT_KEY}` header

**Endpoints used:**
| Endpoint | Purpose | Credits |
|----------|---------|---------|
| `get_lineup` | Starting XI + formation | 1/call |
| `get_matches_by_date` | Date cache (all leagues) | 3/call |
| `get_match_xg` | Live xG data | 0 (often 402) |

**Key facts:**
- Credit-based — burns quickly during development (get_matches_by_date = 3 credits × many hot reloads)
- Without credits: lineup pitch shows dots; xG chart falls back to DC expected goals
- Responses (date feed, lineups) are persisted in `provider_api_cache`, so
  restarts do not refetch them

**Status (2026-12-02):** since about 2026-11-30 parse.bot returns HTTP 503
with `upstream_status_code` 401, because FotMob rejects its scraper, for both
`get_matches_by_date` and `get_match_lineup`. The key itself is accepted.
FotMob is kept only as a lineup fallback when ESPN cannot identify a match
(`prediction_job.resolve_lineup`).

**Client:** `v4_web/fotmob.py`

---

### 4.5 TheSportsDB

**Base URL:** `https://www.thesportsdb.com/api/v1/json/3`

**Auth:** Key `3` embedded in URL (free tier)

**Endpoints used:**
| Endpoint | Purpose |
|----------|---------|
| `GET /searchplayers.php?p={name}` | Player search → photo, bio, ID |
| `GET /lookupformerteams.php?id={player_id}` | Career history + team badges |

**Key facts:**
- Free tier has no rate limit for non-commercial use
- Returns player cutout images (transparent background) at `strCutout`
- Career history includes team badge URLs, join/departure years, appearances, goals
- Coverage is community-maintained — major European club players are well covered

**Client:** `v4_web/thesportsdb.py`

---

### 4.6 ESPN public soccer API

**Base URL:** `https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}`
(`eng.1`, `esp.1`, `ita.1`, `ger.1`, `fra.1`)

**Auth:** none

| Endpoint | Purpose |
|----------|---------|
| `GET /scoreboard?dates=YYYYMMDD` | Finds the ESPN event for a fixture; confirmed kickoff times (`timeValid`) |
| `GET /summary?event={id}` | Both rosters with a `starter` flag and the formation (pregame lineups) |
| `GET /scoreboard?dates=YYYYMM` | One league-month of goal details (P6.3 training timelines) |

**Key facts:**
- Unofficial API, so it may change without notice. Parsing is defensive: an
  unexpected payload is logged as an attempt and never raises.
- Lineups usually appear about an hour before kickoff; confirmed lineups are
  kept, and an empty roster is retried after 10 minutes.
- Own goals are credited to the team that benefits.
- The scoreboard is cached per league and date for 6 hours in
  `provider_api_cache`.

**Clients:** `v4_web/espn_lineups.py`, `v4_web/fixture_times.py`

---

### 4.7 NBA stats API (results sync)

The NBA capture job calls `nba_feature_elo.refresh` at most hourly. It fetches
`ScoreboardV3` for every date since the season started (later runs start 2
days before the latest stored result). Final results go into
`nba_game_results`, which feeds the live network's feature Elo. Official
scores take precedence over the app's own result log, which can hold an
early score.

---

## 5. Application architecture

### 5.1 File structure

```
v4_web/
├── main.py              # FastAPI app, lifespan startup and routes
├── constants.py         # Shared constants: EAT, DRAW_PROPENSITY, LEAGUE_FILTERS, LEAGUE_MAP
├── routes/
│   ├── match.py         # /match, /live/{id}, /api/simulate/* (APIRouter)
│   └── nba.py           # /nba/* (APIRouter, prefix /nba)
├── [data clients]       # bbs.py, footballdata.py, fpl.py, thesportsdb.py,
│                        # espn_lineups.py, fotmob.py (fallback), nba_api_client.py
├── model_contract.py    # Fail-closed football/NBA feature contracts
├── model_updates.py     # Walk-forward football factors and NBA pregame Elo evaluation
├── nba_model.py         # NBA live network v4 + pregame Elo
├── nba_feature_elo.py   # Training-rule Elo inputs for the NBA live network
├── [model modules]      # lineup_adjustment.py, simulate.py, feature_builder (v4_backend)
├── [render modules]     # scoreline_matrix.py, timeline.py, utils.py
├── [persistence]        # predictions.py, nba_predictions.py, feature_provenance.py, db_paths.py
├── [jobs]               # prediction_job.py, fixture_times.py, live_capture.py
├── scripts/             # Audits, evaluations, rebuilds, monitoring, backups (not imported by the app)
└── templates/           # Jinja2 HTML
```

`app.py` and `common.py` in the repository root are the legacy Streamlit World
Cup app from before V4. `v4_web` does not import them. No `railway.toml` or
other hosting manifest is maintained while hosting is shelved.

### 5.2 Startup sequence (`lifespan` in `main.py`)

1. Import-time bootstrap loads `football_v5.npz` into `nn_numpy.NumpyMLP` (8-feature contract, `model_contract.FOOTBALL_FEATURE_COLS`). The app serves both live networks with NumPy and does not import PyTorch (plan Phase 8, P2).
2. Load scaler and temperature `nn_T` from pickle
3. Load `v4_priors.json` into `priors_db` dict
4. Build `dc_lookup` (DCStrengthLookup from feature_builder)
5. Initialise Jinja2 `templates` object
6. Build `LEAGUE_CONTEXTS` dict (theme colours, league name, gamma per league)
7. Initialize the prediction database; evaluate/restore result-driven football
   factors from settled results. This does not train the neural network.
8. Load NBA model artifacts and call `nba_setup(...)`; logged NBA results are
   replayed to evaluate Elo updates, not to fine-tune neural-network weights.
   See [`NBA_MODEL.md`](NBA_MODEL.md).
9. Call `match_setup(...)` — passes model globals into `routes/match.py`
10. Warm FPL cache (bootstrap + fixtures)
11. Schedule the prediction job (startup and every 30 minutes)
12. Start the live capture loops (football 150 s, NBA 180 s) unless
    `LIVE_CAPTURE_ENABLED=0`; the NBA loop also syncs results and refreshes
    the feature Elo at most hourly
13. Yield (server is live); shutdown cancels the capture tasks

### 5.3 Match route globals

The `routes/match.py` module needs access to `priors_db`, `nn_model`, etc. which are initialised during startup in `main.py`. These are passed via `match_setup()` which sets module-level variables in `routes/match.py`:

```python
# main.py lifespan
match_setup(priors_db, nn_model, nn_scaler, nn_T, dc_lookup,
            templates, TEAM_NAME_ALIASES, LEAGUE_KEY, LEAGUE_CONTEXTS)

# routes/match.py
priors_db = {}   # populated by setup()
nn_model  = None # populated by setup()
# ...

def setup(p_db, model, ...):
    global priors_db, nn_model, ...
    priors_db = p_db
    # ...
```

`dc_pregame()` and `nn_live()` are helper functions in `routes/match.py` that access these module-level refs directly (they don't receive a `Request` object and therefore can't use `request.app.state`).

### 5.4 Background prediction job

`prediction_job.py` runs as an `asyncio` background task, triggered every 30 minutes by an `asyncio.create_task` in `main.py`'s lifespan.

**Each cycle:**
1. Fetch upcoming PL fixtures (FPL), La Liga (BBS), and Serie A/Bundesliga/
   Ligue 1 (football-data.org) → log new DC predictions to SQLite.
   (1z) Correct logged kickoffs from ESPN's schedule (`fixture_times.py`) for
   unsettled fixtures in the next 10 days. Started or settled matches are
   never changed, and the first logged kickoff is kept.
2. For fixtures inside the 90-minute pregame window, fetch confirmed lineups
   (ESPN first, FotMob fallback) and save a separate heuristic lineup-adjusted
   snapshot. Snapshots at or after kickoff are refused. Serie A lineup
   adjustments are disabled.
3. Check unresolved past predictions (kickoff > 2 hours ago) → fill in final
   scores from football-data.org or BBS, depending on competition.
4. Save match snapshots (score, status, colours) for the match/history pages.

**Result resolution flow:**
```
Prediction DB (unresolved, kickoff > 2hr ago)
  PL / Serie A / Bundesliga / Ligue 1 → find_finished_match_by_teams() → fd.org competition cache
  La Liga                   → bbs.get_match_detail(uuid) → BBS API
  → log_result(match_id, result, home_goals, away_goals)
```

---

## 6. Pages and routes

### 6.1 Route map

Generated from the route decorators in `main.py`, `routes/match.py` and `routes/nba.py` (2026-12-02). `/admin/*` needs `ADMIN_API_TOKEN`.

| Method | Path | Handler | File |
|--------|------|---------|------|
| GET | `/health` | `health` | main.py |
| GET | `/health/live` | `health_live` | main.py |
| GET | `/health/ready` | `health_ready` | main.py |
| GET | `/privacy` | `privacy_page` | main.py |
| GET | `/about` | `about_page` | main.py |
| GET | `/contact` | `contact_page` | main.py |
| GET | `/disclaimer` | `disclaimer_page` | main.py |
| GET | `/terms` | `terms_page` | main.py |
| GET | `/data-sources` | `data_sources_page` | main.py |
| GET | `/accessibility` | `accessibility_page` | main.py |
| GET | `/robots.txt` | `robots_txt` | main.py |
| GET | `/sitemap.xml` | `sitemap_xml` | main.py |
| GET | `/api/fan-vote/{match_id}` | `fan_vote_summary` | main.py |
| POST | `/api/fan-vote/{match_id}` | `submit_fan_vote` | main.py |
| GET | `/crest/{team_name}` | `crest_proxy` | main.py |
| GET | `/teams` | `teams_hub` | main.py |
| GET | `/teams/laliga` | `teams_laliga` | main.py |
| GET | `/teams/seriea` | `teams_seriea` | main.py |
| GET | `/league-team` | `league_team_page` | main.py |
| GET | `/team/{team_id}` | `team_profile` | main.py |
| GET | `/admin/run-predictions` | `admin_run_predictions` | main.py |
| GET | `/admin/predictions-status` | `admin_predictions_status` | main.py |
| GET | `/admin/cache-status` | `admin_cache_status` | main.py |
| GET | `/admin/metrics` | `admin_metrics` | main.py |
| GET | `/player` | `player_page` | main.py |
| GET | `/tournament` | `tournament_page` | main.py |
| GET | `/history` | `history_page` | main.py |
| GET | `/` | `hub` | main.py |
| GET | `/league/{league_key}` | `league_page` | main.py |
| GET | `/live/{match_id}` | `live_poll` | routes/match.py |
| POST | `/api/simulate/cl` | `api_simulate_cl` | routes/match.py |
| POST | `/api/simulate/pl` | `api_simulate_pl` | routes/match.py |
| GET | `/match` | `match` | routes/match.py |
| GET | `/nba` | `nba_hub` | routes/nba.py |
| GET | `/nba/match` | `nba_match` | routes/nba.py |
| GET | `/nba/lineup/{game_id}` | `nba_lineup` | routes/nba.py |
| GET | `/nba/flow/{game_id}` | `nba_game_flow` | routes/nba.py |
| GET | `/nba/api/fan-vote/{game_id}` | `nba_fan_vote_summary` | routes/nba.py |
| POST | `/nba/api/fan-vote/{game_id}` | `nba_submit_fan_vote` | routes/nba.py |
| GET | `/nba/history` | `nba_history` | routes/nba.py |
| GET | `/nba/teams` | `nba_teams` | routes/nba.py |
| GET | `/nba/team/{team_id}` | `nba_team_profile` | routes/nba.py |
| GET | `/nba/player/{player_id}` | `nba_player_profile` | routes/nba.py |
| GET | `/nba/live/{game_id}` | `nba_live_poll` | routes/nba.py |
| GET | `/nba/curve/{game_id}` | `nba_curve` | routes/nba.py |
| GET | `/nba/debug` | `nba_debug` | routes/nba.py |

### 6.2 League routing

```
/league/pl        → RedirectResponse("/match")
/league/laliga    → RedirectResponse("/match?league=laliga")
/league/{bundesliga|seriea|ligue1} → RedirectResponse("/match?league=...")
/match?league=pl  → PL match page (FPL + fd.org)
/match?league=laliga → La Liga match page (BBS)
/match?match_id=bbs_{UUID}&league=laliga → specific La Liga match
/match?match_id={fd_id}&league=pl        → specific PL match
```

### 6.3 Match page data flow

```
GET /match?league=laliga&match_id=bbs_abc123

1. Parse league → active_league = "ESP-La Liga", active_ctx_key = "laliga"
2. Build fixture strip:
   - BBS today's matches (with live scores)
   - BBS upcoming fixtures
   - Dedup by bbs_id
   - Fallback: FotMob date cache if BBS empty
3. Resolve featured match:
   - match_id starts with "bbs_" → BBS get_match_detail()
   - match_id is numeric → fd.org finished cache
   - No match_id → most recent BBS match (today's if available)
4. Compute DC odds: dc_pregame(home, away, league)
5. Fetch lineup (ESPN; FotMob fallback)
6. If lineup available: compute adj_dc odds via compute_lineup_adjusted_odds()
7. Generate pitch SVG with jersey shapes + player names
8. Generate scoreline matrix SVG
9. Render match.html with all context
```

### 6.4 Sports loading experience

The shared page shell provides a sports-focused loading overlay for key page
transitions and long-running simulations. Football pages show an animated ball
crossing a pitch, while NBA pages show a basketball crossing a half-court.
Navigation loading is delayed briefly to prevent flicker on fast responses.
The loader exposes live status text, sets `aria-busy` while active, and disables
motion through a static presentation when `prefers-reduced-motion` is enabled.

### 6.5 Public information pages

The shared footer links to the public About, Contact, Privacy, Terms of Use,
Disclaimer, Data Sources, and Accessibility pages. These pages identify Melios
Dira as the operator, explain the information-only purpose of the service,
describe optional fan-voting data, provide attribution and data limitations,
and publish the privacy/contact route. The model methodology remains a
secondary technical reference rather than a front-facing navigation item.

---

## 7. Database schema

Two SQLite databases, each overridable by environment variable (`db_paths.py`):
- football: `v4_web/data/predictions.db` (`FOOTBALL_PREDICTIONS_DB_PATH`);
- NBA: `v4_web/predictions.db` (`NBA_PREDICTIONS_DB_PATH`).

Both are backed up daily by the "MeliosDira DB backup" task.

**Football table: `predictions`**

| Column | Type | Description |
|--------|------|-------------|
| `match_id` | TEXT PK | Provider fixture ID; La Liga history IDs use an `ll_` prefix |
| `league` | TEXT | `"pl"` or `"laliga"` |
| `season` | INT | Season start year used for evaluation grouping |
| `home_team` | TEXT | Home team name |
| `away_team` | TEXT | Away team name |
| `kickoff_utc` | TEXT | ISO 8601 UTC kickoff time |
| `pre_dc_home` | REAL | DC home win probability (%) |
| `pre_dc_draw` | REAL | DC draw probability (%) |
| `pre_dc_away` | REAL | DC away win probability (%) |
| `pre_dc_lam` | REAL | Pre-match home expected goals |
| `pre_dc_mu` | REAL | Pre-match away expected goals |
| `pre_rating_lam_factor` | REAL | Result-driven multiplier applied to home expected goals |
| `pre_rating_mu_factor` | REAL | Result-driven multiplier applied to away expected goals |
| `rating_version` | TEXT | Whether the logged estimate used static or accepted rating factors |
| `adj_home` / `adj_draw` / `adj_away` | REAL | Optional confirmed-lineup probabilities (%) |
| `adj_lam` / `adj_mu` | REAL | Optional lineup-adjusted expected goals |
| `absent_home` | TEXT | JSON list of absent home players |
| `absent_away` | TEXT | JSON list of absent away players |
| `actual_result` | TEXT | `"H"`, `"D"`, or `"A"` (filled post-match) |
| `actual_hg` | INT | Final home goals |
| `actual_ag` | INT | Final away goals |
| `pre_logged_at` | TEXT | Timestamp when prediction was logged |
| `pre_input_metadata` | TEXT | JSON: DC inputs, aliases, prior fallbacks, priors hash |
| `adj_logged_at` | TEXT | When the lineup-adjusted snapshot was saved (always before kickoff) |
| `adj_status` / `adj_reason` | TEXT | Adjustment outcome (`complete`, `unavailable`, `rejected`) and reason |
| `adj_source` / `adj_source_at` | TEXT | Lineup provider (`espn`, `fotmob`) and time |
| `kickoff_logged_utc` | TEXT | First kickoff logged, kept when a kickoff is corrected |
| `kickoff_source` / `kickoff_updated_at` | TEXT | Source and time of the last kickoff correction |
| `result_logged_at` | TEXT | Timestamp when result was filled in |

The same database contains `football_rating_state` (accepted factor snapshots
keyed by league, season and priors hash) and `model_update_evaluations`
(sample size, baseline/candidate Brier and log-loss, candidate accuracy,
acceptance flag and parameter values). See [`FOOTBALL_MODEL.md`](FOOTBALL_MODEL.md)
for the formulas and the dated local evaluation.

**Other tables**

| Table | Database | Purpose |
|-------|----------|---------|
| `feature_provenance` | both | One row per model input vector: kind, model version, schema hash, values, source metadata, captured/generated/cutoff times, missing/fallback flags; deduplicated by `dedup_key` (game × time bucket) |
| `capture_runs` | both | Uptime log of each live-capture run (candidates, live games, vectors written, errors) |
| `adjustment_attempts` | football | Every lineup attempt with status, reason, source, provider id, latency, cache age |
| `provider_api_cache` | football | Persisted provider responses (FotMob, ESPN scoreboards and summaries) |
| `match_snapshots` | football | Rendered match-page state for finished games |
| `football_fan_votes` / `nba_fan_votes` | each | Hashed fan votes (retention-limited) |
| `nba_game_results` | NBA | Official final results synced from the NBA scoreboard (feature Elo source) |
| `nba_elo_state` | NBA | Pregame Elo replay state and acceptance |
| NBA `predictions` | NBA | Pregame probabilities, results, Brier, and game-time/pregame provenance fields |

---

## 8. Key constants and configuration

**`constants.py`**

```python
EAT = timezone(timedelta(hours=3))   # East Africa Time (Nairobi)
DRAW_PROPENSITY = 0.10               # additional 1X2 draw-propensity adjustment

LEAGUE_FILTERS = {                    # FotMob date cache name matching
    "pl":         ["premier league", "england", "eng"],
    "laliga":     ["laliga", "la liga", "primera", "spain", "esp"],
    "bundesliga": ["bundesliga", "germany", "ger"],
    "seriea":     ["serie a", "calcio", "italy", "ita"],
    "ligue1":     ["ligue 1", "ligue1", "france", "fra"],
}

LEAGUE_MAP = {                        # URL param → metadata
    "pl":    {"priors": "ENG-Premier League", "comp": "PL", "name": "Premier League"},
    "laliga":{"priors": "ESP-La Liga",        "comp": "PD", "name": "La Liga"},
    ...
}
```

**`main.py` globals (set at startup)**

```python
priors_db         # dict — full v4_priors.json contents
nn_model          # nn_numpy.NumpyMLP — loaded from football_v5.npz (exported from football_v5.pth)
nn_scaler         # sklearn StandardScaler — loaded from pickle
nn_T              # float — temperature scaling factor
dc_lookup         # DCStrengthLookup — normalized neural features and strength data
templates         # Jinja2 Templates instance
TEAM_NAME_ALIASES # dict — maps variant names to canonical names
LEAGUE_CONTEXTS   # dict — per-league theme (colours, name, gamma)
```

---

## 9. Model performance and current status

**Current (2026-12-02):**
- **Football live network v5.** Brier 0.447 on 2025/26 and 0.415 on 2026/27
  so far, against 0.516 and 0.483 for the previous network. ECE is 0.01–0.02.
- **NBA live network v4.** Brier 0.148 on unseen 2025-26, against 0.166 for
  v3 as served. ECE is 0.007.
- **Pregame models.** Both pregame models remain the incumbents.
  - The football Dixon–Coles candidate (P6.2) and the NBA Elo candidate (P6.1)
    are better, but both fail the 2026/27 calibration gate.
  - The football draw boost (+0.10) over-predicts draws: 33.5 % predicted
    against 25.5 % actual in 2025/26.
- **Monitoring.** The promoted live models are checked daily against their
  rollback criteria by `scripts/monitor_promotions.py`. See
  `docs/PHASE5_CLOSURE_AND_PHASE6_PLAN.md`.

**Historical (before 2026-12-02):**

The stored 2526 holdout report found 49.8% accuracy and 19.3% draw recall for
pre-match Dixon–Coles, compared with 49.3% accuracy and 7.0% draw recall for
the neural network evaluated at minute 0. The neural network's 71.3% accuracy
is from a grouped internal test of in-match snapshots, not a pre-match forecast
or a set of independent matches. Its production role is live match-state
prediction. These are historical validation figures; see
[`FOOTBALL_MODEL.md`](FOOTBALL_MODEL.md) for training/test definitions, proper
scoring metrics, limitations and the latest local adaptive-rating snapshot.

The local result-driven update snapshot dated 2026-11-03 shows Serie A
accepted, Premier League and La Liga rejected because both proper scoring
metrics worsened, and Bundesliga below the 30-settled-game minimum. These
short-window outcomes can change when more results are settled and are not a
general guarantee of model performance.

The NBA model's saved validation metrics and three expanding-window
season-held-out folds are documented in [`NBA_MODEL.md`](NBA_MODEL.md).
Its result-driven Elo evaluation was accepted locally on 2026-11-06 using 62
settled regular-season games (Brier 0.25558 → 0.25274; log-loss 0.71609 →
0.70896). This is an early-season sample, not a long-term performance
guarantee. The training code and raw training manifest are not present in this
checkout, so the exact final-model train/validation membership and raw data
source cannot be independently verified here.

---

## 10. Known issues and limitations

### 10.1 FotMob blocked for parse.bot (resolved by ESPN)

**Impact (2026-11-30 to 2026-12-02):** no fixture could be mapped to FotMob, so
no lineup-adjusted predictions were made.

**Resolution:** ESPN is the primary lineup source; FotMob is a fallback only.

### 10.2 fd.org free tier score delays

**Impact:** PL match final scores appear in the history page with a delay of several hours after the match ends. The free tier is not real-time.

**Workaround:** Results are checked every 30 minutes automatically. All results are eventually populated.

### 10.3 Placeholder and stale kickoffs (resolved)

**Root cause:** some providers log "time to be confirmed" fixtures at midnight
(BBS for La Liga, football-data.org for the Bundesliga), and fixtures were
never re-logged after a reschedule.

**Resolution:** `fixture_times.py` corrects upcoming kickoffs from ESPN's
confirmed schedule each job cycle.

### 10.4 La Liga feed has no competition field

**Impact:** a Copa del Rey tie (CD Artistico Navalcarnero v Real Betis,
2026-11-12) was logged as La Liga.

**Status:** fixed for new fixtures (2026-12-02). The BBS payload labels every
match "La Liga" and leaves `round` empty, so the job now checks both clubs
against ESPN's current La Liga team list (`espn_lineups.is_league_fixture`,
cached daily). Fixtures that fail are skipped. If the list is unavailable,
the job logs as before and records `competition_check: "unavailable"`. Of
this season's 133 La Liga rows, only that tie fails the check. With owner
approval it was reclassified to `copadelrey` on 2026-12-02 by
`scripts/reclassify_fixture_competition.py` (manifest, then `--apply`, with an
audit row in `data_correction_audit`). It stays in "all leagues" history and
leaves La Liga accuracy and rating updates.

### 10.5 fd.org team name mismatch

**Root cause:** fd.org returns `"Arsenal FC"`, `"Chelsea FC"` etc. with an `FC` suffix. Our predictions DB stores `"Arsenal"`, `"Chelsea"`. The `norm()` function in `find_finished_match_by_teams` was not stripping the `FC` suffix.

**Fix applied:** Added regex strip `\s+(fc|afc|...)$` to `norm()` in `footballdata.py`.

### 10.6 FPL bootstrap 403

**Impact:** Fixture strip occasionally shows stale or empty data.

**Behaviour:** FPL rate-limits by IP. The client serves stale cache when this happens. Recovers automatically within a few hours.

---

## 11. Architecture decisions log

| Decision | Chosen approach | Alternatives considered | Reason |
|----------|----------------|------------------------|--------|
| Pre-game model | Dixon-Coles bivariate Poisson | Logistic regression, ELO | Principled, interpretable, well-validated in literature |
| Live model | PyTorch neural net (score, minute, team strength); v5 trained on real goal minutes | DC with live xG update, Markov chain | Season-agnostic features; v5 (2026-12-02) dropped lead changes because serving sees only the score |
| Web framework | FastAPI + Jinja2 | Streamlit, Dash, React | Full control over HTML/SVG; server-side rendering; no JS build step |
| Jersey rendering | SVG path in Python | Emoji, CSS shapes | Kit colours, stripes, initials all in one SVG; no images needed |
| La Liga data | BBS API | FotMob, football-data.org | BBS gives La Liga live scores and match detail (fd.org's free tier also lists La Liga, but the La Liga integration predates it) |
| Match route extraction | FastAPI APIRouter | Stay in main.py, separate process | main.py was 2,218 lines; router halved it to 930 with no URL changes |
| Globals in routes/match.py | Module-level refs via setup() | request.app.state, state.py | dc_pregame/nn_live don't receive Request; module refs are simplest |
| Constants deduplication | constants.py | Leave inline | LEAGUE_FILTERS was defined 4× across 2 files; single source eliminates drift |
| Prediction storage | SQLite on the owner's laptop | JSON files, PostgreSQL, hosted DB | Decision D1 (2026-12-01): the laptop is the evidence environment and hosting is shelved until it runs well locally; daily integrity-checked backups with 30-day retention |
| Lineup source | ESPN public API (FotMob fallback) | API-Football (100 req/day), wait for parse.bot | Owner choice 2026-12-02: keyless, same source as the P6.3 goal timelines |
| NBA live Elo inputs | Separate feature Elo on the training rule | Reuse the displayed pregame Elo | The network needs the inputs it was trained on; the pregame display stays unchanged (P6.1 decision) |
| Player profiles | TheSportsDB (free, key 3) | FotMob, Transfermarkt scraping | Free with no rate limit; has photos, career history, covers all 5 leagues |
