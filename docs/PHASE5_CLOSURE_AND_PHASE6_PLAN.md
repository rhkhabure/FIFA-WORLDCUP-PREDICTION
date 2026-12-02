# Phase 5 closure and Phase 6 preparation plan

Status: **approved 2026-12-01 with owner decisions D1–D5 (see end); implementation in progress**
Date: 2026-12-01

Owner decisions in force:
- **D1:** the evidence environment is the owner's laptop. Render (and Railway)
  deployment is shelved until the app runs well locally.
- **D2:** thresholds accepted as proposed.
- **D3:** option B — add NBA pregame caveats now.
- **D4:** fix the lineup adjustment (do not retire it).
- **D5:** NBA rebuild approved.
- Compute: heavy jobs run on the laptop's NVIDIA RTX 4060 (8 GB) where a GPU
  helps (see "Compute environment").
Scope: closes the three active Phase 5 blockers, fixes the defects found in the
2026-12-01 repository review, and defines Phase 6 work and Phase 7 gates.

---

## 0. Summary

The current Phase 5 position ("remediation complete, drift gate deferred") is
correct in spirit, but four facts change how it should be closed:

1. **Two blockers can be closed with real data, not just deferred.**
   - The football training split is exactly reproducible
     (`GroupShuffleSplit(random_state=42)` → 84,343 training rows, which equals
     `scaler_v4.n_samples_seen_`; feature means agree to within 4e-5).
     A training-split football baseline can be built and *verified* today.
   - The NBA training baseline can be **reproducibly rebuilt** from the
     documented Kaggle play-by-play source and verified against the scaler
     fingerprint (962,871 rows, per-feature mean/std) and the walk-forward
     fold sizes (171,070 / 167,957 / 166,954). The scaler is used only as a
     *check*, never as a substitute, which respects the existing rule.
2. **The runtime-vector blockers are structural, not just a lack of time.**
   Vectors are only captured when someone opens a live match page, every poll
   creates a row, deploys wipe the databases, and the Render build cannot load
   the scalers. Waiting will not close these gates; capture has to change.
3. **The drift tooling would pass a drifted model.** The validator accepts a
   report once it has 30 rows; PSI/KS values are never compared to thresholds.
   The gate must be fixed before it is trusted.
4. **The urgent quality problem is outside the drift gate.** NBA pregame Elo is
   worse than a coin flip (Brier 0.288 vs 0.250 over 245 settled games; 80–90 %
   confidence picks win 50.9 %). Pregame models (Dixon–Coles, Elo) have no
   runtime feature monitoring at all. Phase 6 should start there.

---

## 1. Principles carried forward (unchanged)

- Quarantined historical gaps stay quarantined. No timestamps, probabilities or
  feature vectors are fabricated or imputed.
- Scaler statistics and inference rows are never used *as* a training baseline.
  (They may be used to *verify* a rebuilt baseline — see WS5.)
- Every model change happens offline. Production artifacts change only through
  the Phase 7 gates.
- Every script that reads production data is read-only by default; writes need
  `--apply` plus a reviewed manifest.

New principles added by this plan:

- **One observation = one game at one time bucket**, not one page view or poll.
  Gates count distinct games.
- **A candidate must beat naive baselines**, not just the incumbent.
- **The evidence environment is named and persistent.** Observations recorded
  on a disposable filesystem do not count.

---

## 2. Workstreams and order

```
WS0 Infrastructure prerequisites ──┬─> WS2 Capture correctness ─> WS4 Runtime collection ─┐
                                   │                                                     ├─> WS7 Phase 5 closure
WS1 Freeze & record (no code) ─────┤   WS3 Drift tooling fixes ──────────────────────────┤
                                   │   WS5 NBA baseline rebuild ─────────────────────────┘
                                   └─> WS6 Interim NBA safety decision (owner decision)
WS7 ─> Phase 6 (P6.1 NBA Elo, P6.2 football priors, P6.3 football live NN, P6.4 lineups)
WS8 Documentation cleanup runs alongside everything
```

WS1, WS3 and WS5 can start immediately and run in parallel. WS4 cannot begin
counting until WS0 and WS2 are deployed.

---

## WS0 — Infrastructure prerequisites (blocks evidence collection)

| # | Task | Files | Acceptance |
|---|---|---|---|
| 0.1 | Add `scikit-learn==1.9.0` (the version that pickled both scalers) and `pandas` to the runtime requirements | `v4_web/requirements.txt` | Clean venv from `v4_web/requirements.txt` imports `main` and loads both scalers |
| 0.2 | CI installs **`v4_web/requirements.txt` on its own** in a second job and runs an import smoke test of `main` plus `/health/ready` | `.github/workflows/ci.yml` | CI fails if a runtime dependency is missing |
| 0.3 | Make both DB paths configurable (`FOOTBALL_PREDICTIONS_DB_PATH`, `NBA_PREDICTIONS_DB_PATH`), defaulting to current paths | `predictions.py`, `main.py`, `nba_predictions.py`, scripts | Tests pass with defaults and with overrides |
| 0.4 | Evidence storage is the laptop's local SQLite files (D1). Mark `render.yaml`, `railway.toml` and `Procfile` as shelved in the docs; no hosting work in this plan | docs | Docs say local is the evidence environment |
| 0.5 | Stop tracking live databases and logs: `git rm --cached` `v4_web/data/predictions.db`, `v4_web/server.log`, `v3_web/server.log`, `predictions.db.bak-before-elo-fix`; add to `.gitignore`; delete the inert `gitignore` file | `.gitignore` | Files stay on disk locally; `git status` clean; a Phase 1-style snapshot is taken first |
| 0.6 | Delete `runtime.txt` (3.12; only used by hosting, which is shelved) | `runtime.txt` | No conflicting Python version file |
| 0.7 | Scheduled local backups: Windows Task Scheduler runs `backup_databases.py` daily to a folder outside the repo (ideally synced to cloud storage) | `v4_web/scripts/` helper + docs | A dated backup appears daily and passes integrity check |
| 0.8 | GPU training environment (see "Compute environment") | `requirements-train.txt`, docs | `torch.cuda.is_available()` is `True` in the training venv |

Risk: 0.5 removes the DB from future commits but history still contains it.
That is acceptable (no secrets inside); rewriting history is out of scope.
Because the DB no longer travels with `git push`, 0.7 replaces it as the backup.

Note: the laptop currently runs Python 3.14 with newer packages than the
pinned `v4_web/requirements.txt` (built for Render on 3.11). Aligning the pins
with the laptop environment is deferred to the future deployment work.

### Compute environment

- The app keeps CPU-only torch; inference is tiny and needs no GPU.
- A separate training venv (`.venv-train`, git-ignored) gets a CUDA build of
  torch for the RTX 4060 (8 GB). Used for: P6.3 football live NN, P6.5 NBA
  live NN, and any calibration/hyper-parameter sweeps over neural models.
- GPU does **not** speed up: the WS5 rebuild (SQLite reads and play-by-play
  walking are CPU/disk-bound), Elo grid searches, or Dixon–Coles SLSQP fits.
  These run on the CPU, with multiprocessing where useful.
- Training scripts must select `cuda` when available, fall back to CPU, set
  seeds, and record the device and torch/CUDA versions in the run manifest.

---

## WS1 — Freeze and record (documentation only)

This is your existing closure path, with two amendments.

1. **Freeze quarantine.** Keep every unverifiable football/NBA timestamp and
   adjusted input excluded. Record counts at freeze time (102 NBA game times,
   141 NBA prediction timestamps, 194 legacy adjusted rows, 20 football
   post-kickoff rows) and a hash of the quarantine manifest.
2. **Football baseline — amended.** Accept `features_v4.parquet`, but build the
   baseline from the **reproduced training split** (84,343 rows), not the whole
   file. Record the reproduction check (row count and mean agreement with
   `scaler_v4`). Record `is_knockout` and `is_neutral_venue` as constant
   (always 0) in training; they are range-checked only, excluded from PSI/KS.
3. **NBA baseline — amended.** Record it as *not yet available*, with WS5 as the
   route to a reproducibly rebuilt, fingerprint-verified baseline. Keep the
   rule that scaler stats and inference rows are not substitutes.
4. **Known training/serving skews (new).** Record these as known defects so a
   drift alert on them is expected, not surprising:
   - Football `lead_changes_norm`: training counts the first goal as a lead
     change; serving counts one only when both teams have scored.
   - Football training goal times are synthetic (minutes 44 and 75).
   - NBA `home_avail_delta` / `away_avail_delta`: constant 0 in training
     (scaler mean 0, scale 1); they carry no information.
   - NBA Elo spread: training Elo standard deviation ≈ 91; the serving file
     `elo_ratings_v3.json` ≈ 131, accepted state ≈ 116.

Deliverable: a dated "Phase 5 closure record" section in `DOCUMENTATION.md`.

---

## WS2 — Capture correctness

| # | Defect | Fix | Test |
|---|---|---|---|
| 2.1 | Live provenance writes a row per poll; one game can supply all 30 observations | Deterministic key `(snapshot_kind, game_id, time_bucket)` with `INSERT OR IGNORE`; football bucket = training grid (0, 5, …, 90); NBA bucket = quarter × 3-minute block | Repeated polls in one bucket produce one row |
| 2.2 | NBA captures post-game views (the only row is a finished game, 0 s left) | Capture only while status is in progress | Finished game produces no row |
| 2.3 | Football pregame provenance stores DC **outputs** | Store DC inputs: α/β for both teams, γ, ρ, rating factors, prior-fallback flags, priors hash; keep outputs under a separate key | Row contains inputs; schema hash differs from the old one |
| 2.4 | `log_post_lineup` hard-codes `league="pl"` | Pass the real league | Serie A lineup row records `seriea` |
| 2.5 | Provenance written in a separate transaction after the prediction commit | Same connection, same transaction | Simulated failure rolls back both |
| 2.6 | Capture failures are swallowed (`log.exception` only) | Also increment a counter shown in `/admin/metrics` and the audit | Counter rises on a forced failure |
| 2.7 | `NBA scoreboard fallback` silently sets `lead_changes_norm=0`, `possession=0.5`, bonuses 0 | Record these in `fallback_flags_json`; drift monitor excludes fallback vectors by default | Fallback vector carries flags |
| 2.8 | Mixed timestamp formats (`…000Z` vs `+00:00`) compared as strings | Normalise to one UTC format at write; compare parsed datetimes in audits | Ordering test across both formats |

Existing rows are left as they are (they are legacy and excluded by schema hash).

---

## WS3 — Drift tooling fixes

| # | Defect | Fix |
|---|---|---|
| 3.1 | Monitor pools all `complete` rows regardless of kind/model | Required filters: `--snapshot-kind`, `--model-version`, `--schema-hash`; refuse to run without them |
| 3.2 | Counts rows, not games | Report `distinct_games` and `vectors`; gate on **≥30 distinct games per feature** (and ≥200 vectors for live models) |
| 3.3 | `missing_rate` is 1.0/0.0 | Real rate: rows missing the feature ÷ rows of that schema |
| 3.4 | Validator never checks PSI/KS | Thresholds per feature: PSI < 0.10 pass, 0.10–0.25 warn, > 0.25 fail; KS reported, not gated (live samples are autocorrelated); range violations > 1 % fail |
| 3.5 | Constant features break histograms | Constant-in-training features: range check only |
| 3.6 | Baseline built from all rows | `build_feature_baseline.py` takes a split definition (`--split-spec` JSON with seed and test sizes) and writes the split hash into the baseline |
| 3.7 | `cutoff_ordering` passes on an empty table | Zero rows ⇒ `not_measurable` ⇒ gate fails |
| 3.8 | Contract audit imports legacy `common.py` (Streamlit) and compares counts only | Use `model_contract.FOOTBALL_FEATURE_COLS`; compare names and order |
| 3.9 | Known skews (WS1.4) would fail the gate with no context | Allow a documented `known_skews` list in the baseline file; such features report `known_skew` instead of pass — they still block **promotion of that model**, not Phase 5 closure |

Tests: unit tests for each threshold path, a synthetic "drifted" fixture that
must fail, and a "same distribution" fixture that must pass.

---

## WS4 — Collect real runtime observations

The live models currently get vectors only from page views. Add server-side
capture so collection does not depend on traffic.

- **Football:** the existing 30-minute prediction job gets a live sub-task
  that, for fixtures in progress, polls the score provider at most once per
  5-minute bucket and runs the same `nn_live` feature builder. One row per
  game × bucket (WS2.1).
- **NBA:** a live sub-task polls the scoreboard + play-by-play once per
  bucket for in-progress games and runs `predict_live`.
- **Provider budgets:** FPL and football-data.org rate limits are respected
  through the existing cache and retry layer; FotMob/parse.bot is not used.
- **Expected time to reach the gate (after WS0 + WS2 are deployed):**
  football ≈ 1 weekend (five leagues, ~40 fixtures); NBA ≈ 5–7 nights.
  These estimates assume the laptop runs the app through match windows
  (NBA games are roughly 02:00–08:00 EAT). Sleep or shutdown pauses capture;
  missed games are simply not observed — nothing is backfilled.
- A small "uptime log" records when the capture job ran, so gaps in coverage
  are visible and are not confused with provider failures.
- **Pregame models also get monitored** (new): Dixon–Coles inputs per
  fixture and Elo inputs per NBA game are already captured by WS2.3; add
  their baselines (priors-fit season data; Elo replay distribution).

These are real observations made by the running application. Nothing is
backfilled into history.

---

## WS5 — Rebuild the NBA training baseline

Source: Kaggle "NBA Stats Dataset: 1996 – Present", version 57 (CC0), already
documented in `v4_web/nba/sql/README.md`. Seasons 2018-19 to 2024-25 (training
folds) plus playoffs (training data includes them: scaler `is_playoffs` mean
0.065).

Steps:
1. Provision `nba_stats_pbp.sqlite` and `nba_stats.sqlite`, verify size, table,
   row count (18,256,950) and `PRAGMA quick_check`. Record SHA-256.
2. Write `v4_web/scripts/rebuild_nba_training_features.py` using the **serving**
   feature code (`_walk_pbp` and the snapshot builder) so training and serving
   share one definition. Elo features come from a chronological replay with the
   v3 parameters.
3. Verify against the fingerprint:
   - total rows within ±0.5 % of 962,871 on the reconstructed training split;
   - per-feature mean and standard deviation within tolerance of `scaler_v3`
     (proposed: |Δmean| ≤ 0.05 × scale, |Δstd| ≤ 5 %);
   - fold test-set row counts within ±0.5 % of 171,070 / 167,957 / 166,954;
   - Elo replay end-state close to `elo_ratings_v3.json`.
4. Outcomes:
   - **Match** → record as "reproducibly rebuilt, fingerprint-verified";
     build the NBA baseline from it; blocker 3 closes.
   - **No match** → record which features differ. The NBA live model is then
     treated as *unverifiable* and must be **retrained** in Phase 6 on the
     rebuilt dataset before it can pass any gate. Blocker 3 closes as
     "replaced by rebuild", not as "verified".
5. Write a dataset manifest (source version, hashes, seasons, row/game counts,
   code commit) — this is also the missing NBA training manifest noted in
   `NBA_MODEL.md`.

Effort: about one day of work plus several hours of processing on a 5.5 GB
SQLite file. No live API calls are needed.

---

## WS6 — Interim NBA pregame safety (owner decision D3)

Public NBA pregame probabilities are miscalibrated now. Options:

| Option | What changes | Pros | Cons |
|---|---|---|---|
| A. No change until Phase 7 | Nothing | Keeps the "no production change" rule intact | Users keep seeing 80–90 % picks that win ~50 % |
| B. Display caveat | Template text on NBA pregame odds noting calibration review | No model change; honest | Probabilities still wrong |
| C. Shrink toward 50 % | `p' = 0.5 + w(p − 0.5)` with `w` fitted on verified settled games | Brier improves immediately | It *is* a model change; needs a rollback snapshot and an explicit exception record |

**Decision (D3): B now**, and the Elo fix (P6.1) is the first Phase 6
candidate so the real fix arrives quickly through the normal gates. The caveat
appears wherever NBA pregame probabilities are shown, states that recent
pregame probabilities have been over-confident and are under review, and is
removed only when a P6.1 candidate is promoted.

---

## WS7 — Phase 5 closure criteria

Phase 5 closes when all of these are true:

- [ ] WS0.1–0.2 deployed; Render build loads both scalers (verified by `/health/ready`).
- [ ] WS1 closure record written and committed.
- [ ] WS2 fixes merged with tests.
- [ ] WS3 fixes merged with tests; validator rejects a synthetic drifted report.
- [ ] Football baseline built from the reproduced training split.
- [ ] NBA baseline status resolved by WS5 (verified *or* "rebuild replaces original").
- [ ] Runtime capture proven by at least one real live football and one real
      live NBA game producing bucketed rows on persistent storage.

Not required to close Phase 5 (carried forward as Phase 7 operational gates):
reaching 30 distinct games per feature and passing drift thresholds.

---

## Phase 6 — candidate work (offline only)

Order of priority:

### P6.1 NBA pregame Elo (highest impact)
- Candidates: season-start regression to the mean (carry 0.70–0.80), home
  advantage refit (expect 50–75 points rather than 100), K grid (15–30),
  optional margin-of-victory multiplier.
- Data: 2024-25, 2025-26 and current-season results, walk-forward in date order.
- Report Brier, log loss, ECE, reliability table; compare against the incumbent,
  50/50 and the home-rate baseline.
- **First run 2026-12-02** (`v4_web/scripts/evaluate_nba_elo_candidates.py`;
  report in `MeliosDira-backups/phase6/p6_1_nba_elo/`). Selected on 2021-22 to
  2023-24: K 15, home advantage 50, carry 0.67, margin-of-victory on (an
  adaptive home advantage tied and was not selected).
  - Root cause of the incumbent's failure: the app never applied 2025-26
    results, so 2026-27 started from end-of-2024-25 ratings with no season
    regression and +100 home advantage.
  - 2024-25 and 2025-26: selected passes every offline gate (ECE 0.009 /
    0.027); 2025-26 Brier 0.208 vs incumbent 0.255.
  - 2026-27 (192 games): selected Brier 0.227 vs incumbent 0.275 (difference
    CI excludes 0) and beats coin and home-rate, **but fails calibration**
    (ECE 0.118, worst band +13 pts): home teams have won only 46 % this
    season (checked against the NBA scoreboard: 66/66 results match).
  - On the 108 verified logged rows: selected 0.252, coin 0.250, logged 0.315.
  - Verdict: not promotable under the Phase 7 gates as written. Re-run as
    2026-27 data grows.
  - Owner decision 2026-12-02: follow the gates. Keep the incumbent and the
    NBA pregame caveat; re-run this evaluation every two weeks.

### P6.2 Football Dixon–Coles priors
- Priors cover 2021/22–2024/25; the current season is 2026/27. The 173
  missing-prior fallbacks are mostly teams without trained priors.
- Refit with 2025/26 data, add a promoted-team prior rule (for example the
  average of last season's relegated sides), and re-evaluate the draw
  adjustment (`DRAW_PROPENSITY`).
- Compare against incumbent, uniform (⅓ each) and league base-rate baselines.
- **First run 2026-12-02** (`v4_web/scripts/evaluate_football_dc_priors.py`;
  report and candidate priors in `MeliosDira-backups/phase6/p6_2_football_dc/`).
  - Data: `matches_xg` stores every 2025/26 match twice (1,752 duplicates);
    de-duplicated. The refit on 2021/22–2024/25 reproduces the deployed
    priors (max diff 1.2e-5); recomputed incumbent matches the app's logged
    probabilities (max diff 0.0005).
  - Selected on 2024/25: decay 0.0018, promoted rule `relegated_mean`, draw
    propensity 0.0. Nearly all of the gain is from dropping the +0.10 draw
    boost: it raises the average predicted draw to 33.5 % against an actual
    25.5 % (2025/26).
  - 2025/26: Brier 0.598 vs 0.605 (CI −0.014 to −0.001), all offline gates pass.
  - 2026/27 (305 settled): 0.572 vs 0.584 (CI −0.029 to +0.004); ECE 0.058
    fails the 0.04 gate (incumbent 0.083). Verified logged rows (202): 0.565
    vs 0.590 (CI excludes 0), ECE 0.063.
  - Fallback causes in 2026/27: refit-needed (Sunderland, Hamburger SV),
    genuinely promoted sides, and **name mismatches** that give established
    clubs promoted-team defaults: "Racing Club de Lens", "Lille OSC",
    "Stade Rennais FC 1901", "Paris" (Paris FC), "ES Troyes AC",
    "FC Schalke 04". One Copa del Rey tie (CD Artistico Navalcarnero v Betis)
    was logged as La Liga because the BBS feed has no competition field.
  - Verdict: not promotable under the gates as written (2026/27 calibration).
    Re-run with P6.1 every two weeks.
  - **Name fixes applied 2026-12-02 (owner: bug fix, not a model change).**
    The six names were added to `TEAM_NAME_ALIASES` in
    `v4_backend/feature_builder.py`. Lens, Lille, Rennes, Troyes and Schalke
    now get their trained ratings. Paris FC still falls back, because the
    deployed priors have no Paris FC entry until a refit. Fixtures already
    logged keep their logged numbers, since logs are never overwritten. The
    Copa del Rey filter is still open.

### P6.3 Football live neural net
- Rebuild the dataset with **one lead-change definition shared by training and
  serving** (computed from the goal timeline in both places).
- Use real goal minutes from Understat shot data instead of 44/75.
- Drop or populate `is_knockout` / `is_neutral_venue`.
- Retrain with the same split protocol; evaluate on match-grouped holdout.
- **First run 2026-12-02.** Scripts: `v4_web/scripts/fetch_espn_goal_timelines.py`
  and `rebuild_football_live_candidate.py`. Report and candidate files are in
  `MeliosDira-backups/phase6/p6_3_football_live/`.
  - **Source change:** Understat is down site-wide ("We will come back soon"),
    and soccerdata's Understat match reader no longer parses the site. Goal
    minutes come instead from ESPN's public scoreboard, one request per league
    per month, cached in `data/espn_scoreboards/`. Own goals are credited to
    the side that benefits; goals reconciled with every final score in a
    checked month.
  - **Coverage:** 8,896 of 8,908 matches have timelines, plus 597 matches from
    2026/27. The split reuses the incumbent's exact match set
    (GroupShuffleSplit seed 42), so its internal test stays unseen.
  - **One lead-change definition:**
    `feature_builder.lead_changes_from_goals`, which counts the times a team
    goes ahead, in goal order.
  - **The incumbent is badly broken on real matches.** Because every training
    goal sat at minute 44 or 75, it learned that leads never change. It gives
    100 % home win after any 1–0 lead, even at minute 20. On real timelines its
    log loss is about 2.07 and its ECE about 0.14, with bands over-confident by
    about 20 points. On its own 44/75 test it still reproduces 0.713 accuracy and
    log loss 0.600.
  - **Candidates:** they are tied on validation (log loss 0.7452–0.7466).
    Lead changes add nothing measurable, and draw weighting 1.2 is worse.

    | Test (Brier) | 8-feature candidate | Incumbent as served | Score-state table |
    |---|---|---|---|
    | Internal (1,429 matches) | 0.423 | 0.497 | 0.451 |
    | 2025/26 (1,750) | 0.447 | 0.516 | 0.467 |
    | 2026/27 (597) | 0.415 | 0.483 | 0.440 |

    The candidate's ECE is 0.009–0.015. Every offline gate passes on all three
    sets, and the match-bootstrap 95 % confidence intervals exclude 0 against
    both the incumbent and the score-state table.
  - **Recommendation:** promote `no_lead_changes_8`, which drops
    `lead_changes_norm`, `is_knockout` and `is_neutral_venue`. Serving can
    compute it from the score and minute alone, so the lead-change known skew
    disappears. Promotion still needs Phase 7 criteria 4–6:
    - the serving path and contract changed to the 8 features;
    - provenance;
    - a rollback snapshot;
    - drift checked on at least 30 games;
    - 4 weeks of monitoring.
  - **Promoted 2026-12-02 (owner decision: switch the live app now).** This is
    an expedited exception to the gate order: criteria 1–3 passed offline;
    criteria 5–6 (drift on ≥30 games, 4-week monitoring) run after the switch,
    because v4 was showing users 100 % after a single goal.
    - Serving: `model_contract.FOOTBALL_FEATURE_COLS` is the 8-feature v5 list,
      and `football_runtime_vector` projects the builder's 11 values. The live
      route, the timeline chart and capture use it. `main.py` loads
      `football_v5.pth` / `scaler_v5.pkl`; the startup contract check passes.
      Provenance model version is `football-neural-live-v5`.
    - The live app reproduces the offline candidate exactly (for example 20′
      1–0: 71.8 / 18.7 / 9.4). A parity test checks that the live vector equals
      the training snapshot features.
    - Drift baseline: `MeliosDira-backups/baselines/football-v5-training-feature-summary.json`
      (90,129 rows = `scaler_v5.n_samples_seen_`, no known skews; split spec
      `football_live_v5_train.json`).
    - Rollback snapshot: `MeliosDira-backups/rollback/football-live-v4-20261202/`
      (v4 checkpoint, scaler and contract with SHA256SUMS). v4 files also stay
      in the repo. To roll back, revert the promotion commit and restart the app.
    - **Rollback criteria (written before promotion).** Roll back if, during
      the 4 weeks (to 2026-12-30), any of these holds on at least 30 distinct
      settled matches of captured v5 live vectors:
      - Brier is worse than the score-state baseline;
      - multiclass ECE is above 0.04;
      - any feature fails the drift monitor;
      - capture failures for `football_live_neural` keep rising in
        `/admin/metrics`.
    - Note: the timeline chart on `/history` still places finished-match goals
      at 44/75 for drawing. It now feeds v5 features, but the chart's goal
      minutes are approximate.

### P6.4 Lineup adjustment (D4: fix)
- Corrected 2026-12-01: the pipeline did work earlier — 112 adjusted
  predictions were logged between 2026-09-12 and 2026-11-29. Attempt
  telemetry only began 2026-12-01 08:40 UTC; since then every attempt
  (5,967 across 221 fixtures by 15:14 UTC) has ended `match_id_not_found`.
  So this is a recent regression, not a feature that never worked.
- **Root cause (found 2026-12-01):** since the 2026-11-20 commit, the FotMob
  date feed and lineup fetch were allowed only from kickoff to kickoff + 4 h
  (`_match_window_is_active`). A lineup could therefore only be found after
  kickoff: all 41 adjusted rows logged since then are post-kickoff (51 of 67
  timestamped adjusted rows overall), and they were counted in the adjusted
  accuracy on `/history`. Separately, the job looked up every upcoming fixture
  with today's date, so fixtures on other days always ended
  `match_id_not_found`, about 27 times each.
- **Fix (done 2026-12-01):** lineup window opens 90 min before kickoff; the job
  only attempts fixtures inside that window, using the fixture's own date;
  `log_post_lineup` refuses to write at or after kickoff (`rejected` /
  `after_kickoff`), records the real league and writes provenance in the same
  transaction; adjusted accuracy counts only snapshots saved before kickoff.
  Post-kickoff rows stay in the table, unscored. Step 3 (provider change) is
  only needed if pregame lineups still fail after this fix.
- Step 1 (diagnosis, read-only): find what changed around 2026-11-29 to
  2026-12-01 (code changes in `prediction_job.py`/`fotmob.py`, the telemetry
  change itself, parse.bot credits or response format), and trace how a
  fixture is mapped to a FotMob match ID.
- Step 2: fix the mapping (canonical names, date window in EAT vs UTC,
  league filters) with unit tests built from recorded provider payloads.
- Step 3: if parse.bot credits remain the limit, evaluate a replacement lineup
  provider; any new provider needs its own key, rate-limit budget and tests.
- Step 4: stop re-attempting a fixture after a terminal failure so telemetry
  is not flooded (~27 attempts per fixture in the first 6.5 hours).
- The lineup weights remain a heuristic; adjusted predictions are evaluated
  separately and only from rows produced after the fix.
- **Step 3 triggered (2026-12-02).**
  - **What failed:** the provider, not our code. The last FotMob date feed
    that loaded was 30 November at 18:15 UTC. From then on parse.bot answers
    HTTP 503 with `upstream_status_code` 401, because FotMob rejects
    parse.bot's scraper. This happens for both `get_matches_by_date` and
    `get_match_lineup`. Our key is accepted. The 1 December attempts after the
    window fix therefore still ended `match_id_not_found`, since the date feed
    was empty.
  - **Owner decision:** use ESPN as the primary source, with FotMob as a
    fallback.
  - **What was built:**
    - `v4_web/espn_lineups.py` is a keyless client. It uses the ESPN scoreboard
      to find the event and the summary for both rosters with a `starter`
      flag. It returns the FotMob client's lineup shape and applies the same
      window gating. Confirmed lineups are kept; an empty roster is retried
      after 10 minutes.
    - `prediction_job.resolve_lineup` tries ESPN first. It calls FotMob only
      when ESPN cannot identify the match.
    - Attempts and adjusted rows record `source` = `espn` or `fotmob`.
  - **Matching check:** 113 of the 120 November fixtures logged with real
    kickoffs were matched. The 7 misses are correct non-matches: 6 Premier
    League games moved from 7 to 8 November (see below), and one Copa del Rey
    tie was logged as La Liga.
  - **Still to verify:** that ESPN publishes lineups before kickoff. The first
    live windows are tonight's 2 December Premier League fixtures.
  - **Data issues found (not fixed in this step):**
    - The La Liga (BBS) feed logged the whole 28–29 November matchday with a
      midnight placeholder kickoff (`T00:00:00.000Z`). The real kickoffs were
      13:00–20:00, so the lineup window can never open at the right time for
      those fixtures.
    - Logged kickoffs are not updated when a fixture is rescheduled. Six
      Premier League games moved from 7 to 8 November but kept the old time.
      The lineup window, and the "before kickoff" checks that depend on it,
      use the stale time.
- **Kickoff corrections (2026-12-02, owner request).**
  - **The placeholder problem is wider than La Liga.** 97 La Liga rows (BBS)
    and 46 Bundesliga rows (football-data.org) were logged at midnight.
    Providers use midnight for "time to be confirmed", and because
    `log_pre_lineup` never overwrites a row, the real time never replaced it.
  - **Fix:** `v4_web/fixture_times.py` runs as job step 1z, before the lineup
    step. For unsettled fixtures from 1 day back to 10 days ahead, it finds
    the ESPN event by both teams within ±3 days of the logged date. It
    corrects the kickoff only when ESPN's time is confirmed (`timeValid`) and
    the match is not postponed or cancelled.
  - **Safeguards:** `predictions.update_kickoff` refuses settled or started
    matches. It never moves a kickoff to or before an already logged pregame
    or adjusted snapshot. It keeps the first logged kickoff
    (`kickoff_logged_utc`) and records `kickoff_source` and
    `kickoff_updated_at`. Past fixtures are not rewritten.
  - **Dry run on a copy of the live DB:** 70 fixtures checked, 28 corrected,
    42 already right, none unfound. The corrections were 19 Bundesliga and
    9 La Liga, all from 4–13 December placeholders. La Liga's "6 December"
    placeholder covered games from Friday 4th to Monday 7th.
  - **Known limit:** pregame feature provenance keeps the `cutoff_at` recorded
    at log time, which is the placeholder for these rows. A placeholder is
    earlier than the real kickoff, so ordering checks stay conservative.

### P6.5 NBA live neural net
- Only if WS5 shows the rebuilt dataset does not match, or drift on Elo spread
  is confirmed. Retrain on the rebuilt dataset.
- **First run 2026-12-02** (`v4_web/scripts/train_nba_live_candidate.py`;
  report and candidate in `MeliosDira-backups/phase6/p6_5_nba_live/`).
  WS5 confirmed train/serve skews, so the candidate is trained on what serving
  computes:
  - rows come from the serving walker (`nba_api_client._walk_pbp`); a parity
    test checks that they equal the live `_snapshot_from_pbp` output;
  - `is_playoffs` takes its true value;
  - the always-zero availability deltas are dropped, leaving 14 features;
  - Elo inputs use the training replay rule: K 20, no home advantage in the
    update, carry 0.67, no margin of victory.
- **Data:** train 2018-19 to 2023-24 (888k rows, 7,559 games), validate
  2024-25, test 2025-26 (155k rows, 1,289 games), which neither model saw.
  Training ran on the GPU with 3 seeds.
- **2025-26 results (Brier):**
  - candidate 0.1484;
  - incumbent as served (frozen `elo_ratings_v3`, `is_playoffs` 0) 0.1659;
  - incumbent with consistent features 0.1511;
  - score/time table 0.1618;
  - candidate without Elo 0.1616.
- **Significance and calibration:** the candidate minus the incumbent as
  served is −0.0175 (game bootstrap 95 % CI −0.0224 to −0.0127). The candidate's
  ECE is 0.007 and it is never over-confident. The incumbent as served is
  over-confident by 5.5 points in the 0.7–0.8 band, so it would itself fail
  the band gate. All offline gates pass, and the candidate is better in every
  quarter and in both regular season and playoffs.
- **The 2024-25 validation comparison is not a fair test for the incumbent.**
  Its "as served" Elo is the 2024-25 end state, so it already contains those
  results, and 2024-25 was also its own validation season.
- **The Elo inputs matter.** Without them the model is no better than the
  score/time table. Promotion therefore needs a serving "feature Elo" kept on
  the training rule, separate from the pregame Elo (P6.1 decision unchanged).
  That means replaying the Kaggle results through 2025-26 plus the 2026-27
  results. The app has logged 2026-27 only from 5 November, so 21 October to
  4 November needs a backfill from the NBA scoreboard. Serving must also pass
  the true `is_playoffs`, and the contract changes to 14 features.
- **Promoted 2026-12-02 (owner decision: commit P6.5 and start promotion).**
  Offline criteria 1–3 passed on 2025-26. Drift on at least 30 games and the
  3-week NBA monitoring window run after the switch, as for football v5.
  - **Feature Elo:** `v4_web/nba_feature_elo.py`.
    - The base is `nba/model/feature_elo_base_v4.json`, the training replay's
      2025-26 end state, built by `scripts/build_nba_feature_elo_base.py`.
      Over 38,023 games the serving replay equals the training replay
      exactly (difference 0).
    - The current season comes from the base carried forward, plus the
      results in `nba_game_results`. The NBA capture job syncs that table
      hourly from the NBA scoreboard, so it does not depend on page views.
      The first sync stored all 311 results from 2026-10-20 to 2026-12-02.
    - In 2 games the app's own result log had a provisional score that
      differs from the official one; the feature Elo uses the official scores.
  - **Serving:** `NBAModel.live_inputs(game_id, home, away)` gives the feature
    Elo, the true `is_playoffs` and fallback flags. It is used by the live
    route, the chart curve and the capture job. `nba_model.FEATURE_COLS` has
    14 features. `main` loads `win_prob_net_v4.pth`, `scaler_v4.pkl`,
    `calibration_t_v4.pkl` and `model_config_v4.json`, and the contract check
    passes. Provenance model version is `nba-neural-live-v2`.
  - **Unchanged:** the pregame Elo shown before tip-off (P6.1 decision) and the
    NBA pregame caveat.
  - **Drift baseline:**
    `MeliosDira-backups/baselines/nba-live-v4-training-feature-summary.json`
    (888,354 rows = `scaler_v4.n_samples_seen_`, no known skews).
  - **Rollback snapshot:** `MeliosDira-backups/rollback/nba-live-v3-20261202/`
    (v3 artefacts, serving code and SHA256SUMS). To roll back, revert the
    promotion commit and restart the app.
  - **Rollback criteria (written before the promotion commit).** Roll back if,
    during 3 weeks (to 2026-12-23), any of these holds on at least 30 distinct
    settled games of captured v2 live vectors:
    - Brier is worse than the score/time table;
    - ECE is above 0.03;
    - any band is over-confident by more than 5 points with n ≥ 30;
    - any feature fails the drift monitor;
    - the feature Elo stops updating (`games_applied` not increasing for 3
      days during the season).
  - **Process note:** the running server uses `--reload`, so it loaded the v4
    serving code as the files were edited. The first results sync ran at
    07:05 UTC, before this commit. No v2 live vectors were written before the
    tests passed, because no NBA game was live.

---

### La Liga cup-tie filter (2026-12-02)
- BBS has no competition field: every item says `league: "La Liga"` and
  `round` is null. So a Copa del Rey tie (CD Artistico Navalcarnero v Real
  Betis, 2026-11-12) was logged and settled as La Liga.
- Job step 1b now skips BBS fixtures unless both clubs are in ESPN's current
  La Liga team list (20 clubs, promoted sides included). The check fails open
  when the list is unavailable and records `competition_check`.
- Of this season's 133 La Liga rows, only that tie fails the check; there are
  no false positives.
- **Existing row corrected 2026-12-02 (owner approval).**
  `scripts/reclassify_fixture_competition.py` wrote the manifest
  `MeliosDira-backups/corrections/laliga-copa-reclassify-20261202.json`. A dry
  run and then `--apply` set `league = 'copadelrey'` on that one row, with an
  audit row in `data_correction_audit`.
- Both databases were backed up just before (`*-20261202T080606Z.db`).
- `model_updates` now skips non-league rows when fitting rating factors.

### Ligue 1 rating-update mapping (2026-12-02)
- `model_updates.refresh_football_ratings` kept its own league-to-priors map,
  and that map left out Ligue 1. Ligue 1's candidate factors were therefore
  scored with `rho = 0` instead of the fitted −0.061, and its rating state was
  keyed to an empty priors hash.
- **Impact so far: none.** Ligue 1 has 9 eligible settled games, under the
  30-game minimum, so nothing was accepted. The comparison would have been
  unfair once it reached 30 games.
- **Fix:** the mapping now comes from `constants.MATCH_LEAGUES`
  (`football_priors_key`). A test checks that every league maps to a priors
  entry in the deployed file, and rows outside a league competition map to
  nothing.

### Post-promotion monitoring (added 2026-12-02)
- `v4_web/scripts/monitor_promotions.py` checks the written rollback criteria
  for football live v5 (to 2026-12-30) and NBA live v4 (to 2026-12-23). The
  check is read-only.
- **What it measures:**
  - It reads the vectors actually served (`feature_provenance`, by model
    version) and recomputes each served probability from the stored vector.
  - It joins final results: football fixtures are matched by teams and date;
    NBA uses the official `nba_game_results` first.
  - It reports Brier, log loss, ECE and band over-confidence against the
    model's own naive baseline, with a game-bootstrap interval. The football
    baseline is the score-state table and the NBA baseline the score/time
    table, both built from each model's training rows and stored in
    `MeliosDira-backups/baselines/`.
  - It reports the drift monitor's verdict on the same vectors, and, for NBA,
    whether the feature Elo results are still arriving.
- **Verdicts:** `insufficient_data` (fewer than 30 settled games), `ok`, or
  `rollback_criteria_met` with the failed criteria listed.
- **Output:** reports go to `MeliosDira-backups/monitoring/`.
- **Daily run:** `scripts/register_monitor_task.ps1` registers a daily Task
  Scheduler job (registered 2026-12-02 as "MeliosDira promotion monitor", daily 12:30; first scheduled run result 0).
- **First run (2026-12-02 07:17 UTC):** both models are `insufficient_data`;
  no v5 or v2 vectors had been served yet.

## Phase 7 — gate definitions (amended)

A candidate is promoted only when **all** hold on the verified holdout:

1. Beats the incumbent **and** every naive baseline on Brier and log loss.
2. Expected calibration error ≤ 0.03 (binary) / ≤ 0.04 (multiclass), and no
   confidence band over-confident by more than 5 points with n ≥ 30.
3. No league/season slice worse than the incumbent by more than a set margin.
4. Contracts pass; provenance captured; rollback snapshot taken.
5. Drift: the model's runtime features pass WS3 thresholds on ≥30 distinct
   games (no `known_skew` features left for that model).
6. Post-promotion monitoring window: 4 weeks (football) / 3 weeks (NBA), with
   automatic rollback criteria written before promotion.

---

## WS8 — Documentation cleanup

- **Done 2026-12-02** (see the WS8 note below).
- README: fix the split Tailwind instructions; reorder diagnostic commands into
  phase order; add Bundesliga/Ligue 1 pages; fix the baseline filename mismatch.
- DOCUMENTATION.md: renumber sections (1.8–1.12 are duplicated); move loader and
  info pages out of "Mathematical models"; update route map, file tree, schema
  (`feature_provenance`, `adjustment_attempts`, `pre_input_metadata`,
  `adj_status`…); correct "football-data.org free tier is PL-only"; add Ligue 1
  to the result flow; review FotMob status and the "one-user SQLite" decision.
- NBA_MODEL.md: replace the 2026-11-06 performance figures with current ones
  and the calibration finding.
- FOOTBALL_MODEL.md: state that the live lead-change shortcut conflicts with training.
- Mention `railway.toml` or remove it; explain the legacy `app.py`/`common.py`.
- **WS8 note (2026-12-02).** All items above were done, and the docs were
  brought up to date with P6.1–P6.5 and the two promotions.
  - **README:** the Tailwind command now sits with its instructions. The
    diagnostic commands run in phase order. The Bundesliga and Ligue 1 pages
    were added. The phase status, data sources (ESPN, FotMob as fallback),
    project tree and environment variables were updated. No baseline
    filename mismatch remains in the README, because the drift commands live
    in DOCUMENTATION and use the v5/v4 baselines.
  - **DOCUMENTATION:** duplicate 1.8–1.12 renumbered to 1.14–1.18. The loader
    and info pages moved to 6.4/6.5. The route map is generated from the code
    (48 routes) and the schema covers both databases and all tables. The
    football-data.org facts were corrected, Ligue 1 added to the result flow,
    FotMob's status updated, and ESPN and the NBA results sync added (4.6/4.7).
    Performance, known issues and the decision log were refreshed, and the
    "one-user SQLite" row was replaced with decision D1.
  - **NBA_MODEL:** the current P6.1 evaluation (incumbent 2026-27 ECE 0.158)
    and the v4 live results were added; the limitations were updated.
  - **FOOTBALL_MODEL:** the train/serve conflict is recorded and marked
    resolved by v5.
  - **`railway.toml`:** not in the repository; DOCUMENTATION 5.1 says no
    hosting manifest is kept while hosting is shelved, and explains
    `app.py`/`common.py` as the legacy Streamlit app.

---

## Decisions needed from you

## Decisions (made 2026-12-01)

| ID | Decision | Outcome |
|---|---|---|
| D1 | Evidence environment and storage | **Owner's laptop, local SQLite.** Hosting shelved |
| D2 | Thresholds: 30 distinct games; PSI 0.10/0.25; ECE limits | **Accepted** |
| D3 | Interim NBA safety | **B: caveats now**, P6.1 first |
| D4 | Lineup adjustment | **Fix** |
| D5 | Kaggle download (≈5.5 GB) for WS5 | **Approved** |

---

## Implementation order

1. Batch 1 (small, safe): WS0.1, 0.2, 0.5, 0.6, WS1 closure record, WS6 caveats.
   **Done 2026-12-01** (commit 0789a97): pre-change backup and frozen manifests in
   `C:\Users\rhkha\Documents\MeliosDira-backups\`; `scripts/runtime_smoke.py`
   added and wired into a new CI job; caveat shown on NBA hub, match, history
   and team pages (flag `NBA_PREGAME_CAVEAT` in `constants.py`).
2. WS3 drift tooling + WS2 capture fixes, with tests.
   **Done 2026-12-01**, together with P6.4 steps 1, 2 and 4 (see P6.4).
   Extra defects found and fixed while doing it:
   - The audit's cutoff check was inverted (it flagged `cutoff_at >
     generated_at`, i.e. every valid pregame row). It now flags vectors
     generated after their deadline.
   - NBA live provenance used tip-off as `cutoff_at`; live rows now use the
     generation time, like football.
   - Football live provenance put minute and score in `prediction_id`, so
     every poll looked like a separate game. It is now one id per match/day.
   - The contract audit now compares feature names and order, not counts.
   Not changed: existing rows (legacy; excluded by schema hash and filters).
3. WS0.3, 0.7 (local paths and backups) and WS4 live capture.
   **Done 2026-12-01.** `db_paths.py` with `FOOTBALL_PREDICTIONS_DB_PATH` /
   `NBA_PREDICTIONS_DB_PATH`; task "MeliosDira DB backup" registered (daily
   12:00, 30-day retention, `backup-log.txt`); `live_capture.py` loops started
   from the app lifespan with a `capture_runs` uptime table. Deviation from the
   WS4 text: football-data.org has no live minute, so only Premier League
   vectors (FPL minute) are clean observations; the other four leagues are
   captured with a kickoff-estimated minute and flagged, which the drift gate
   excludes by default. Page views no longer write football live provenance.
   Not done here: pregame-model baselines (WS4 last bullet), which belong with
   WS5/P6.1–P6.2.
4. WS5 NBA rebuild and P6.4 lineup diagnosis, in parallel with 2–3.
   **WS5 done 2026-12-02: outcome "Match" (fingerprint-verified).** Fold
   2022-23 exact; other folds within 0.2 %; scaler rows −0.04 %; all 16
   feature means/SDs within tolerance (worst 1.5 % of scale); Elo end state
   RMSE 9.4 vs `elo_ratings_v3.json`. Blocker 3 closes as *verified*. New
   findings: the row rule and two feature definitions differ between training
   and serving (`lead_changes_norm`, `possession`), and training Elo used
   season regression (carry ≈ 0.67) that the live pregame model lacks. Both go
   into P6.1 and P6.5. Baselines for both sports are in
   `C:/Users/rhkha/Documents/MeliosDira-backups/baselines/`.
5. WS0.8 GPU training venv when the first neural retrain starts.
   **Done 2026-12-02:** `.venv-train` with torch 2.14.1+cu130 on the RTX 4060;
   `requirements-train.txt` documents the setup.
6. WS7 closure check → Phase 5 closed.
7. Phase 6, starting with P6.1.
8. WS8 docs alongside each step.
