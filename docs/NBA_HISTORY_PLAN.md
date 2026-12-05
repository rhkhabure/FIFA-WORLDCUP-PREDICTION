# NBA prediction history: rework plan

Status: **approved by the owner (2026-12-05)**, built (H0–H3), waiting for the owner's review.

## 1. What the page is today (`/nba/history`, `nba_history.html`)

The page is four plain stat boxes, a yellow caveat box and one 100-row white table, newest first.

| Problem | Detail |
|---|---|
| **Games stuck on "Pending"** | 24 games already played have no score, for example all 11 games on 24 November and 5 on 18 November. |
| **Why they stick** | Results are only saved when someone opens the NBA hub while the game is on *today's* scoreboard (`_nba_hub_context` calls `log_result`). If nobody opens the hub that day, the game is never settled. No job goes back for missed days. |
| **Future games mixed in** | Picks saved for games up to 13 December sit at the top, above last night's results. |
| **Broken row** | "PHI @" on 11 December: an NBA Cup knockout game whose opponent isn't decided yet, saved with a blank team. |
| **Audit text on every row** | "Saved 2026-12-05T07:… · nba-elo-result-updated-v3" is repeated 100 times. |
| **Numbers without context** | 50.8% and a Brier score of 0.3102 aren't compared with anything. A coin flip scores 0.25, so 0.31 is *worse* than guessing; the page doesn't say so. |
| **Old style** | White tables; none of the poster theme. |

## 2. Step 0: fix the stuck games (before any redesign)

1. **One-off backfill** (`scripts/backfill_nba_results.py`, dry run by default, `--apply` to write):
   - for every NBA row with no score and a tip-off more than 4 hours ago, fetch that US date's ESPN scoreboard (one call per date, cached);
   - match the game with the existing `espn_nba.match`, and save it through `pred_log.log_result`, passing ESPN's home team ID so rows saved with home and away swapped (before 3 December) are scored the right way round;
   - rerun the Elo result update once at the end;
   - games ESPN lists as postponed or cancelled are labelled, not scored.
2. **Stop it happening again:** a catch-up sweep. It runs when the server starts and then every 3 hours, inside the existing keep-warm loop. It settles any row from the last 14 days that is still missing its score, using the same code as the backfill. Results are no longer tied to someone opening the hub.
3. **Cup games with an unknown opponent:** don't save a pick until both teams are known. Delete the one blank row (it has no result to lose).
4. **Tests:** backfill matching, swapped-row scoring, postponed games and the sweep's 14-day window, using the saved ESPN scoreboard fixture.
5. **Report:** how many games were settled, and the record and accuracy before and after.

The headline numbers will move once the 24 games count. That's intended.

## 3. The new page, top to bottom (poster theme)

1. **Header** in the hub's style: pill, date, big title, one line on what the page proves. The pre-game caveat becomes a compact chip with a "read more" toggle.
2. **Record tiles** (the four poster tiles, same build as the hub):
   - **Verified record:** e.g. 67–65, accuracy, and the gap to "always pick the home team".
   - **Corrected model:** the corrected replay (`corrected_replay_summary`) over the same games, so the fix is visible.
   - **Form:** current run of right/wrong calls, best and worst week.
   - **Brier against a coin flip:** our score next to 0.25, worded plainly ("worse than a coin flip so far" while that's true).
3. **"When we say 70%, does it happen?"** A calibration chart: picks grouped by confidence (50–60, 60–70, 70–80, 80%+), with bars for how often we said they'd win against how often they actually won, plus the count in each group. This is the over-confidence the caveat describes, made visible.
4. **Accuracy through the season:** cumulative accuracy line by game day, with the corrected model's line beside it and a 50% reference line.
5. **"How well we read each team":** 30 crests, each with our record on games involving that team (e.g. 9/12), coloured from red to green. The best-read and most-misread teams are called out.
6. **Best calls and worst misses:** our boldest correct picks and the biggest upsets we got wrong, in the hub's "Called right" / "Called wrong" cards, linking to the match pages.
7. **Coming up:** the picks already saved for games not yet played, as small poster cards with crests, time (EAT) and our probability.
8. **Results list, rebuilt:**
   - grouped by game day, with that day's record in the day heading (e.g. "3 December · 7/12");
   - each game is a poster row: crests, score, a probability bar, our pick and a right/wrong stamp. It links to the match page;
   - the audit text becomes a small "verified before tip-off" badge, with details on hover;
   - filters: all/East/West, right/wrong/pending, and a team picker. They work in the page without a reload;
   - 10 game days at first, then "load more".
9. **Unverified older picks:** the 141 older rows with no proof they were saved before tip-off go in a collapsed, greyed section, clearly marked as not counted.

**Not on the page:** the ESPN comparison. It stays private, as decided on the match page.

## 4. Build order

| Step | What | Check |
|---|---|---|
| **H0** | Backfill, catch-up sweep, Cup-row fix, tests (section 2) | No played game left Pending; tests pass |
| **H1** | View module `nba_history_view.py`: tiles, calibration groups, season line, team table, best/worst, day groups | Unit tests on the fixture data |
| **H2** | Template and CSS: header, tiles, charts, team grid, cards, list, filters | Screenshots at 1600 px and 390 px; mobile audit |
| **H3** | Coming-up strip, unverified section, links, tidy-up | Full test suite; live app on port 8000 |

## 5. Owner decisions (2026-12-05)

- **D1:** Yes, show the Brier score against a coin flip, **with a short plain-English explanation**. Most visitors aren't statisticians: say what the number means ("how far our percentages were from what happened; lower is better, guessing 50/50 every time scores 0.25").
- **D2:** Yes, show the corrected model's record next to the live one, labelled as a replay.
- **D3:** Yes, late-settled games count when the pick was verified before tip-off.

## 6. Progress

- **H0 done (2026-12-05).**
  - Backfill (`scripts/backfill_nba_results.py`) settled all 24 stuck games from ESPN; 23 count (picks saved before tip-off). Verified record **67/132 (50.8%) → 81/155 (52.3%)**; Brier 0.3102 → 0.3013. Database backed up first.
  - Catch-up sweep (`nba_results_sweep.py`, `routes.nba.settle_missing_results`) runs from keep-warm at most every 3 hours over the last 14 days; the first run after startup also refreshes Elo.
  - No pick is saved until both teams are known; the blank "PHI @" Cup row was deleted.
  - Corrected replay rerun: 153 settled games, **56.2%**, Brier 0.259. Its Elo check now allows for a Cup game whose venue changed after its pick was saved (BOS–DET, 6 December; ESPN has DET at home).
  - Tests: `tests/test_nba_results_sweep.py`, keep-warm test.
- **Found during H1:** the hub's "Always home" baseline used the logged row's home team, which for games saved before 3 December was really the away team. It showed 42% and "+8 pts" ahead; with the real home team it is **56.8%, and we are 4.5 pts behind**. Fixed in `season_summary` (uses the corrected replay's list of swapped games); the hub tile now says "ahead of" or "behind" in words.
- **H1–H3 done (2026-12-05).**
  - `nba_history_view.py` shows every game the way it was really played (swapped rows turned round, score and probability with them) and builds the tiles, calibration bands, season line, weekly record, team grid, best calls and worst misses, game days, coming-up picks and the uncounted older picks.
  - Page `/nba/history` rebuilt in the poster theme. Filters (East/West, result, team) and "show 10 more game days" run in the page. The hub's over-confidence chip now links to the calibration chart.
  - The Brier tile explains the score in plain words (D1); the corrected model sits next to the live record as a labelled replay (D2).
  - Checked at 1600 px and on phones (360/390/430: no overflow); filters tested by clicking through in a browser.
  - Tests: `tests/test_nba_history_view.py` (view and page render), hub baseline test.
