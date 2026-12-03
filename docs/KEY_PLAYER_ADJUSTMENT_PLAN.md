# Key-player lineup adjustment: rebuild plan

Status: **draft for owner approval** (2026-12-02). No prediction code has been
changed.

## 1. What the adjustment does today

When the confirmed XI is published (about an hour before kickoff), the
prediction job takes the pre-match Dixon-Coles expected goals and lowers
them for every *key player* missing from the XI. It then logs the result as
the "Likelihood (Lineup Adj.)" forecast (`lineup_adjustment.py`).

- **Key players** are a hand-written table (`KEY_PLAYERS`) of about 5
  players per club, each with an attack weight and a defence weight. Example:
  "Saka 0.18 / 0.04" means Arsenal's expected goals drop 18% without him.
- The table was written for 2025/26 and has never been updated.

**Where it is used:** match page, history page (the "lineup snapshot"
accuracy figure) and the performance report. It does **not** feed the
pre-match forecast, the live model or any promotion gate. So this work
changes one displayed and recorded forecast and nothing else.

## 2. What is wrong (seen on 2026-12-02)

| Problem | Example | Effect |
|---|---|---|
| **Departed players count as absent** | Liverpool: Salah, Núñez; Palace: Eze, Olise; Brentford: Mbeumo, Wissa, Nørgaard, Flekken, Collins; Sunderland: Amad (2023/24 loanee); Leeds: Meslier (now at Arsenal) | Clubs whose old stars have left are marked down every week. Liverpool v Sunderland went from 77.7% to 70.6%, and Brentford's attack was cut by the full 45% cap |
| **"Ø" never matches "O"** | Ødegaard listed as OUT while starting | The accent stripping misses letters that Unicode does not decompose (ø, æ, ß, ł, đ) |
| **Club names don't match the table** | The table says "Coventry"; the app passes "Coventry City" | Some clubs are never adjusted at all |
| **Weights are guesses** | "Calibrated estimates… general football knowledge" | Never tested against results |
| **Only the top 5 count** | A first-choice keeper or centre-back outside the five is ignored | Big changes to the XI can show no adjustment |
| **No evidence it helps** | 1 finished match with a logged adjustment so far (ESPN lineups started this week) | We don't know whether the adjustment is better than no adjustment |

## 3. Approach

The work is in three steps. Each is committed separately, and **nothing
changes the live forecast without your approval.**

### K1. Bug fixes and stopgap (small, quick)

1. **Name matching:** use `espn_players.name_key`, which handles ø, æ, ß and
   the rest, and match on full name, short name or unique surname, as the
   player-page resolver does.
2. **Club names:** map the app's names to the table's names through the
   existing alias list, so "Coventry City" finds "Coventry".
3. **Stopgap:** a listed key player counts as absent only if he is **in the
   club's current ESPN squad**. A player who has left the club cannot be
   "missing". This uses the F1 roster data, cached for 6 hours.
   - If the squad is unavailable, the player is skipped and the skip is
     recorded, rather than guessed.
4. Record which rule removed each name in the attempt log, so the change can
   be audited.

**Expected result:** tonight's Liverpool, Palace, Brentford, Sunderland,
Leeds and Hull adjustments shrink to the players actually missing.

**Check:** recompute every adjustment logged since lineups moved to ESPN,
showing old and new numbers side by side, before switching.

### K2. Key players from data (the real fix)

Replace the hand-written table with weights calculated each matchday from
ESPN data. The same collection feeds the F4 xG model.

1. **Collect** ESPN match summaries for the five leagues:
   - three completed seasons plus this one, about 5,000 matches;
   - both starting XIs, every player's match stats (goals, assists, shots,
     saves, goals conceded) and the result;
   - fetched once, slowly: one request a second, cached on disk, resumable,
     about 1.5 hours.
2. **Player importance**, using only matches *before* the one being
   predicted:
   - **Attack share:** the player's share of the team's goals plus assists
     (with shots as a tiebreak) over the last 20 league matches. Shrunk
     towards an even share when the player has few starts.
   - **Regular starter:** started at least 60% of the team's last 10
     matches. Only regular starters can be "absent".
   - **Defence:** a separate term for the first-choice goalkeeper and for
     regular defenders, measured as goals conceded with and without them.
3. **Fit two numbers** on the older seasons: how much expected goals change
   per unit of missing attack share, and how much the opponent's change per
   unit of missing defence. These replace the hand-set weights. Caps stay,
   so one absence can never swing a match wildly.
4. **Evaluate** on the most recent completed season, which is not used for
   fitting. Every match is scored three ways:
   - **A:** no adjustment (the pre-match forecast);
   - **B:** today's hand-written table with the K1 fixes;
   - **C:** the data-driven weights.

   The measures are log loss, Brier score, accuracy and a calibration
   table, with bootstrap confidence intervals, overall and per league.

### K3. Gate and switch

Fail-closed, as with the other model changes:

- **C replaces B** only if C's log loss and Brier score are lower than both
  B's and A's on the held-out season, and the 95% interval for C − A does not
  show C worse. Calibration must stay within the existing tolerance.
- **If no version beats A** (no adjustment), the honest outcome is to show
  the lineup card as *information* (who is missing) without changing the
  probabilities. The history page's "lineup snapshot" accuracy would then
  say so.
- **Switching:**
  - a rollback snapshot of the current module and table;
  - the model version changes from `lineup-adjusted-v1` to
    `lineup-adjusted-v2`, so old and new rows stay separable in provenance
    and reports;
  - the promotion monitor gains a section comparing v2 with the pre-match
    forecast on finished matches for 30 days.
- **I'll show you the K2 evaluation report and wait for your go-ahead**
  before the switch.

## 4. Order and timing

| Step | Work | Needs |
|---|---|---|
| K1 | Name matching, club aliases, current-squad stopgap, side-by-side recheck | About an hour; your approval to switch, since it changes logged forecasts |
| K2a | ESPN summary collection (shared with F4) | About 1.5 hours of background fetching |
| K2b | Importance features, fitting, held-out evaluation report | After K2a |
| K3 | Gate, v2 switch, monitor section | Your go-ahead after seeing the report |

## 5. Expected results

- No more phantom absences: departed players and accent mismatches gone
  (K1).
- Every club covered, promoted clubs included, from the data rather than a
  table someone has to remember to update (K2).
- A measured answer to "does adjusting for lineups improve the forecast?",
  instead of an assumption, with the adjustment only kept if it does (K3).

## 6. Risks

- **Little signal:** absences of genuinely important players are rare, so the
  improvement may be small or zero. The gate handles this: no improvement
  means no change to probabilities.
- **Leakage:** the Dixon-Coles priors were fitted on the same seasons. The
  absence coefficients are still identified, because the priors know nothing
  about lineups, but the evaluation uses only the held-out season.
- **ESPN gaps:** older seasons can miss some per-player stats. Matches without
  both XIs are skipped and counted in the report.

## 7. Progress

**K1 candidate built, 2026-12-02. Not live.**
- **Code:** `compute_lineup_adjusted_odds_k1` in `lineup_adjustment.py` and
  `scripts/compare_lineup_k1.py`, with 8 tests in `tests/test_lineup_k1.py`.
  The prediction job still uses v1.
- **Extra finding:** the hand-written table only has **Premier League clubs**.
  La Liga, Bundesliga, Serie A and Ligue 1 forecasts are never adjusted at
  all: 85 of 98 recent club names have no entry. Within the Premier League,
  "Man City", "Man Utd", "Newcastle", "Coventry City" and "Ipswich Town" did
  not match the table's names, so those clubs were never adjusted either.

**Side-by-side on the 10 adjustments logged from ESPN on 2 December.**
- v1 recomputes exactly to the logged numbers.

| Match | v1 (logged) | K1 | Why |
|---|---|---|---|
| Chelsea v Crystal Palace | 54.4 / 32.0 / 13.6 | 46.7 / 32.4 / 20.9 | Jackson, Sánchez, Eze, Olise and Guéhi have all left; nobody is really absent |
| Liverpool v Sunderland | 70.6 / 26.5 / 3.0 | 73.9 / 23.0 / 3.2 | Only Mac Allister is really absent; Salah, Núñez and five Sunderland names have left |
| Brentford v Arsenal | 21.9 / 39.7 / 38.4 | 32.2 / 36.6 / 31.2 | Ødegaard is no longer "absent". Saka and Havertz (in the squad, not starting) and Collins count. Mbeumo, Wissa, Nørgaard and Flekken have left |
| Man City v Leeds | 83.0 / 17.0 / 0.0 | 69.9 / 24.9 / 5.3 | Man City is now matched to its table (Dias absent); Leeds' five listed players have all left |
| Newcastle v Man Utd | 53.7 / 29.9 / 16.4 | 56.5 / 28.8 / 14.7 | Both clubs are now matched (Pope, Schär, Rashford and Maguire absent) |
| Hull v Forest, Villa v Everton, Bournemouth v Brighton | see the report | | Departed players removed |
| Real Sociedad v Real Madrid, Barcelona v Atlético | unchanged | unchanged | Not in the table (not Premier League) |

Only 1 of the 10 has finished, so this checks the mechanics only. The
**benefit** question is answered by K2's backtest.

**Waiting for the owner:** approve switching the prediction job to K1 now,
as a bug fix with model version `lineup-adjusted-v1-k1`, or wait for K2.

**K1 switched on, 2026-12-02 (owner approved).**
- **Prediction job:** `prediction_job.py` now logs lineup adjustments from
  `compute_lineup_adjusted_odds_k1`, with model version
  `lineup-adjusted-v1-k1` in feature provenance.
- **Audit trail:** the logged snapshot also records, per side, the names
  removed as departed, the names left unchecked because the squad was
  unavailable, and which table entry was used.
- **Match page:** its estimate, shown when nothing is logged yet, uses K1
  too.
- **Old rows:** rows logged before the switch keep `lineup-adjusted-v1`.
- **Rollback:** revert the switch commit. The v1 functions are unchanged in
  `lineup_adjustment.py`.
- **Takes effect** when the app restarts.

**K2 done, 2026-12-03.** 5,852 summaries collected, 0 failures. Full report:
`docs/reports/K2_BACKTEST.md`.
- **Fitted effects are small.** A regular with 30% of the attack missing
  lowers expected goals by about 5%; a missing first-choice keeper raises
  the opponent's by about 4%; losing every regular defender raises it by
  about 10%. The hand-written table assumed up to 18% for one player.
- **Held-out 2025/26 (1,708 matches), log loss:**
  - A (no adjustment) 1.0333;
  - B (table with K1 rules, live now) 1.0376;
  - C (data-driven) 1.0322.
- **B is measurably worse than no adjustment**: +0.0043 per match, 95%
  interval +0.0006 to +0.0081. This is despite B's hindsight advantage.
- **C is better than B** (−0.0053, interval −0.0095 to −0.0013). C − A is
  −0.0011, interval −0.0031 to +0.0010: not shown worse, but the gain is
  within noise.
- **Current season (550 matches, also unseen):** the same order, with
  wider intervals.
- **K3 gate as written:** passes. C beats A and B on log loss and Brier,
  and the C − A interval does not show C worse. Calibration is the same
  as A's, since the adjustments are small.
- **Waiting for the owner:** switch to C (`lineup-adjusted-v2`), or show
  the lineup card as information only.

**K3: switched to C, 2026-12-03 (owner approved: "a small improvement is fine, as long as it's in the right direction").**
- **Code:** `lineup_v2.py`, model version `lineup-adjusted-v2`. Coefficients
  are in `v4_web/football/lineup_v2.json`, written by
  `scripts/k2_backtest.py --write-model`. The backtest and the app share the
  same absence code; re-running the backtest after the refactor gave
  identical numbers.
- **Data:** `espn_summary_archive.py` keeps `data/espn_summaries/` current.
  Before a lineup adjustment the job adds the club's newly finished league
  matches from its ESPN results list (at most 12 per refresh).
- **Page estimates** read the archive only and never fetch.
- **Fail-closed per side.** These cases get no adjustment for that side,
  with the reason in the snapshot:
  - a club with fewer than 5 archived matches (`short_history`);
  - a club not found (`team_not_found`);
  - a league outside the five (`league_not_covered`).

  A missing coefficients file raises an error, so nothing is logged as v2.
- **Snapshot (feature provenance):** per side, the status, matches used,
  regulars, missing share, keeper and defence terms, and the ESPN team id,
  plus the coefficients.
- **Match page:** "OUT" now reads "Not starting", because a regular left out
  may be rested rather than injured. The About page describes the measured
  adjustment.
- **Monitor:** `monitor_promotions.py` has a "Lineup adjustment v2" section
  until 2027-01-02. It compares v2 with the pre-match forecast on finished
  matches. The rollback criterion is met when the 95% match-bootstrap
  interval of the Brier difference lies wholly above zero (with at least 30
  matches).
- **Rollback:** revert the switch commit. K1 and v1 remain in
  `lineup_adjustment.py`.
- **Takes effect** when the app restarts.
