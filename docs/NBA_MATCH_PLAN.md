# NBA match dashboard: rework plan

Status: **decisions answered by the owner** (2026-12-03); approved, building.

## 1. What the match page is today (`/nba/match`, `routes/nba.py`, `nba_match.html`, 1,196 lines)

Checked on the test server with MEM @ DET (final, 89–97) and NYK @ MIL (final).

| Problem | Detail |
|---|---|
| **Narrow page** | About 1,200 px of content on a 1,600 px screen. The hub and team pages already fill the width. |
| **Team comparison shows one number** | It shows only "PTS 89 / PTS 97". The NBA.com box score often comes back empty, and the ESPN fallback only fills in the top performers. |
| **Recent form is empty** | "Fills in as this season's results are logged" for both teams: the route passes empty lists. |
| **The yellow banner is back** | The "Pregame odds under review" box takes a whole card. The hub replaced it with the compact chip. |
| **The swapped pick is shown as if it were real** | MEM @ DET says "Pregame pick MEM · pick wrong · 67% MEM". That forecast gave home advantage to the wrong team (the home/away bug). The corrected replay exists but is not shown here. |
| **A popup on arrival** | "Want to vote on matches?" covers the scoreboard on every first visit. |
| **Thin win-probability chart** | It is rebuilt from about 185 scoring plays, has no quarter bands and no marked moments. |
| **Little of the game itself** | There is no full box score, no shot chart, no lead tracker, no key moments, no venue or officials, and no season series or injuries before tip-off. |
| **Fixed to today and tomorrow** | Links from "Previous game day" only work while the game is still on today's NBA.com scoreboard (or when `game_date` is passed). |

**What works and stays:**
- the themed home-court lineup art (the most striking thing on the page);
- the fixtures strip;
- the game-flow numbers (lead changes, biggest leads, biggest run, turning point);
- the live model chart and its four live tiles.

## 2. New data (all from ESPN's free game summary, one call per game, already cached for the hub's shot charts)

ESPN's summary for a game holds:
- the full box score: every player's minutes, points, FG, 3PT, FT, rebounds, assists, turnovers, steals, blocks, fouls and +/-, with headshots and starter flags;
- 25 team stats, including points in the paint, fast-break points, points off turnovers, largest lead, lead changes and % of the game led;
- every play (about 520 per game) with the score after it, and every shot with court coordinates;
- the venue, attendance and officials;
- injuries and the season series;
- the bookmakers' opening and closing lines (moneyline, spread, total);
- ESPN's recap headline.

`espn_nba.parse_summary` will be extended to read these. ESPN becomes the main source for finished games. NBA.com stays the source for live status, our model inputs and the lineup.

## 3. The new page, top to bottom

Every game has three states: before tip-off, live and final. Each section notes which states it appears in.

1. **Scoreboard poster (all states).** Full width, in both teams' colours, loud and bright.
   - Big logos, names, records (overall, home or road), conference rank and Elo.
   - Before tip-off: a countdown. Live: quarter and clock. Final: "FINAL", with OT shown if played.
   - A quarter-by-quarter line score table under the score.
   - A strip with venue, attendance, officials, season series, and the recap headline (final only).
2. **Our call (all states).** One card that replaces the yellow banner, the "verified pregame" card and the Elo card.
   - Our pre-game probability bar, the Elo gap and the home advantage, and the verdict ✓/✗ once final.
   - The compact calibration chip (the hub's), not the banner.
   - **For games hit by the home/away bug:** the logged pick stays as logged, labelled "logged with the sides swapped". Beside it is the corrected replay pick, clearly labelled as a replay (decision D3).
   - Optional: the market's view (decision D1).
3. **Win probability and lead tracker (live and final).**
   - The live model line, one point per play instead of per scoring play, with Q1–Q4 bands.
   - The biggest run, the largest leads and the final lead change are marked on the line.
   - Underneath, a score margin "worm": bars above or below zero in each team's colour, showing who led and by how much.
   - The game-flow numbers stay, now beside the chart. The four live tiles stay.
4. **Game shot chart (live and final).** Both teams on one full court, using the hub's wood court.
   - Glowing dots for makes, ✕ for misses.
   - Filters by team, quarter and player (click a box-score row to show only that player's shots).
   - Zone bars (paint, mid-range, three) for each team, side by side.
5. **Team comparison (live and final).** Mirrored bars in team colours for about 12 stats: FG%, 3P%, FT%, rebounds (offensive/defensive), assists, turnovers, steals, blocks, paint points, fast-break points, points off turnovers and % of the game led. The better side of each bar is highlighted.
6. **Top performers (live and final).** The top three per team as big headshot cards: line, +/- and a mini shot chart of their game. Each links to the player page.
7. **Full box score (live and final).** Both teams, starters then bench, with headshots, all columns, the leader of each column highlighted, team totals, and sortable columns. Wide tables scroll on phones.
8. **Key moments (live and final).** A timeline of 8–12 plays picked from the play-by-play: lead changes late in the game, the start and end of the biggest runs, ties in the last five minutes, and the go-ahead basket. Each shows the quarter, clock, score and play text.
9. **On-court lineup (all states).** Kept as it is: the themed court art with headshots.
10. **Before tip-off only: the matchup.**
    - Injuries for both sides (status chips).
    - The last five games for each team, with result and score; this fills the empty "recent form".
    - Season series so far.
    - Season averages head to head (points for and against, home/road record, last-10).
    - The fan vote, inline in the page with no popup (decision D4).
11. **Play-by-play narration (live and final; added at the owner's request).** The full ESPN play feed (about 500 plays a game), newest first while live and in order once final.
    - Each row: quarter and clock, team logo, the play text ("Cade Cunningham makes 26-foot three point jumper (Ausar Thompson assists)"), and the score after it.
    - Scoring plays are bold, threes and dunks get an icon, lead changes and ties get a coloured edge, and each team's runs are shaded.
    - Filters: quarter, team, scoring plays only. Clicking a shot play lights up that shot on the game shot chart.
    - Live: refreshes with the page's existing poll (20 s), with new plays sliding in at the top.
    - It is ESPN's factual play log (event descriptions, not their written article), shown with a "Play data: ESPN" credit.
12. **Not on the page: our benchmark against ESPN (owner decision D2).** ESPN's win probability is never shown, but we record it to measure ourselves:
    - Before tip-off, when ESPN's game projection is in the summary, save it with the market's closing probability into a new table `nba_benchmarks` (game, our probability, ESPN's, the market's, saved time). For games already played, the first point of ESPN's in-game line stands in, flagged as such.
    - A script `scripts/nba_benchmark_report.py` writes `docs/reports/NBA_BENCHMARK.md`: picks right, Brier score and log loss for us, ESPN and the market on the same games, plus calibration.
    - The same comparison for the live model: our in-game line against ESPN's on finished games (Brier score at each play).

## 4. Fixes along the way

- Full page width, as on the hub (`.page-container:has(...)`).
- Find finished games by `game_id` alone: when a game is not on today's or tomorrow's scoreboard, look up its date in the prediction log or ESPN. Old links then work.
- Remove the arrival popup.
- The page must still load, with fewer sections, when ESPN fails. Each section hides on its own, and the NBA.com path stays as the fallback.

## 5. Owner decisions (2026-12-03)

| # | Question | Answer |
|---|---|---|
| **D1** | Market's view next to ours | **Yes.** Shown as a probability only: no bookmaker names, odds or links; the information-only disclaimer stays. |
| **D2** | ESPN's win-probability line on our chart | **No**, not shown. **But we measure ourselves against it privately** (section 3.12). |
| **D3** | Corrected replay pick beside the logged pick | **Yes**, both labelled; the logged one stays the official record. |
| **D4** | Fan vote inline | **Yes, inline; the arrival popup is removed.** |
| **D5** | Order for finished games | **Story first**, with our call as a compact card next to the scoreboard. |
| **D6** | ESPN recap | **Headline and link out only**; no article text. |
| **Added** | Play-by-play narration | **Requested by the owner** (section 3.11). |

## 6. Steps

- **M1. Data.** Extend the ESPN summary parser (box score, team stats, plays with text, game info, odds, ESPN's projection, last five games). Find games by date for old links. Tests use a saved full summary fixture.
- **M2. View module** (`nba_match_view.py`), each part tested:
  - comparison rows;
  - box-score leaders;
  - the margin worm;
  - key moments;
  - the play-by-play feed;
  - the per-play win probability series;
  - market implied probability (with the bookmaker's margin removed);
  - the corrected-replay lookup.
- **M3. Template rewrite** of `nba_match.html` in three state layouts, with the live polling kept (it now also refreshes the play-by-play). CSS in `theme.css` (`.nm-*`).
- **M4. Benchmark:**
  - the `nba_benchmarks` table, saved before tip-off by the existing prediction job;
  - the backfill for this season's played games;
  - the report script.
- **M5. Checks:**
  - screenshots of a pre-game, a live and a final game at 1,600 px and on a phone;
  - the mobile audit;
  - the full test suite;
  - the port-8000 app checked after the route change.

## 7. Progress (2026-12-03)

- **M1–M3 done:**
  - The ESPN summary parser was extended (cache key `nba:summary3`). It now covers the box score, team stats, every play with ESPN's line (kept private), venue, officials, closing moneyline, ESPN projection, last five and recap.
  - Old links resolve by id through the prediction log's date.
  - `nba_match_view.py` builds every section.
  - `nba_match.html` was rewritten with the sections in `partials/nba_match_sections.html`. While a game is live, `/nba/match/sections` refreshes them every 20 s.
  - The win-probability curve now has one point per play, thinned to one per 10 s between scoring plays.
  - The arrival fan-vote popup was removed site-wide (D4). The vote is inline.
- **M4 done:**
  - The `nba_benchmarks` table is filled before tip-off from the hub's context, without blocking. `scripts/nba_benchmark_report.py` backfilled 127 played games and writes `docs/reports/NBA_BENCHMARK.md`.
  - **Pre-game:** ESPN and the market pick about 63–64% right (Brier ≈ 0.22). Our logged picks pick 49.6% right (Brier 0.317), and the corrected replay 54.3% (Brier 0.266).
  - **In-game (last 20 games, replayed):** our live model and ESPN's line are level (Brier 0.245 vs 0.242).
- **M5 checks done:**
  - screenshots at 1,600 px and 390 px for a final and a pre-game game;
  - mobile audit with no overflow, clipping or CSP errors (the match page is now in the audit list);
  - 469 tests pass.
- **Known:** NBA.com's play-by-play feed is failing at the moment, and the existing ESPN fallback serves it. A cold load of a finished game takes 2–4 s; a warm one takes 0.1 s.
