# NBA hub: redesign plan

Status: **draft for owner approval** (2026-12-03). No code has been changed.

## 1. What the hub is today (`/nba`, `routes/nba.py`, `nba_hub.html`, 791 lines)

| Problem | Detail |
|---|---|
| **Quiet, minimal look** | Plain white tiles ("11 games today", "0 live now", "Regular season"). This is the opposite of the loud, information-dense style the football side now has. |
| **Narrow page** | About 720 px of content with wide empty margins on desktop. |
| **Thin game rows** | Each game is one line: a probability bar and the text "Saved pregame" repeated 11 times. There are no team records, quarter scores, top performers or injuries. |
| **Half-empty cards** | "Tonight's slate" is mostly whitespace. "Form & streaks" shows two teams and one line. "Featured matchup" has small logos and little else. |
| **Repetition** | "Recent results" repeats today's finals in a sideways scroller. |
| **The calibration warning** | A yellow banner ("pregame odds under review") is honest but loud, and it says nothing about how far off the forecasts are. |
| **Unused data** | ESPN's free NBA feeds have game leaders, line scores, records, injuries, the season series and **every shot with court coordinates**. Our Elo ratings and prediction log are barely shown. |

## 2. The new hub, section by section

1. **Headline tiles:** five loud gradient tiles, as on the football hub.
   - **Live now:** live scores with quarter and clock. With nothing live, the next tip-off and a countdown.
   - **Tonight:** number of games, first and last tip-off (EAT), and our strongest pick.
   - **Our record:** pre-game picks right this season against the "always home" baseline, with the number of games. A small "calibration under review" chip links to the explanation (replaces the banner).
   - **Playoff race:** days to the play-in and playoffs, plus the closest race for the last guaranteed playoff spot in each conference.
   - **Football today:** matches today and the strongest pick, linking to the football hub (the mirror of the football hub's "NBA tonight" tile).
2. **Live now strip:**
   - for each live game: score, quarter and clock, our live win probability bar (the live model), and the current top scorer;
   - refreshes every 30 s.
3. **Game of the night:** the biggest game by our Elo ratings (the closest game between the two best teams).
   - Big team colours, records (overall, home, road), last-10 form, our pre-game probability and Elo gap.
   - Season series so far and injuries for both sides.
4. **Tonight's slate as cards,** not thin rows. One card per game, in team colours.
   - **Before tip-off:** tip time (EAT), records, our pick and probability, injury count.
   - **Live:** score, quarter, live probability.
   - **Final:** score, a quarter-by-quarter line score, the top scorer with points, rebounds and assists, and our pick ✓/✗.
   - Grouped Live, Upcoming, Final, with tomorrow's games as a second row.
5. **Last night: results and our calls.**
   - Every result with ✓/✗ and the night's score ("5 of 11 right").
   - The biggest upset (the lowest-probability winner).
   - The top performances (30-point games, triple-doubles).
6. **Night in shots:** a court shot chart of last night's top scorer. Every made and missed shot is placed from ESPN's coordinates, with points, makes/attempts and a link to the player page. It is the first use of the shot data, and the same component later goes on player pages (the shot chart you asked for).
7. **Power rankings:** all 30 teams ranked by **our Elo rating**, with record, last 10, streak, and a bar for Elo. This is a view no other site has, because it is our model's.
8. **Standings:** East and West **side by side** on desktop, stacked on phones.
   - Columns: W, L, PCT, GB, conference record, last 10, streak.
   - Zones marked for top 6, play-in (7–10) and out.
9. **Leaders strip (optional):** league leaders in points, rebounds, assists and threes from ESPN, linked to player pages.

## 3. Layout and style
- **Same structure as the football hub:** loud tiles, then the live strip, then game of the night beside tonight's slate, then last night and night in shots, then power rankings beside the standings.
- **Width:** up to 1,560 px on desktop, and wider at 1600 px and up, as on the football hub, with no blank sides.
- **Colours:** team colours from the existing NBA team table, used boldly on cards (with readable text on pale colours).

## 4. Data and speed
- **NBA.com stays the source for the schedule, standings and game ids,** because the prediction log, Elo updates and live model are keyed to NBA.com game ids.
- **ESPN adds:**
  - game leaders, line scores, records, injuries, the season series and shot coordinates;
  - matched to NBA.com games by team and date;
  - cached with the same stale-while-refresh cache as the football pages: scoreboard 30 s live and 5 min otherwise; summaries 1 day once final.
- **Targets:** cold under 2.5 s, warm under 150 ms. Slow parts (night in shots, summaries) load after the page.

## 5. Build steps

| Step | Work |
|---|---|
| **N1** | **Data:** ESPN NBA scoreboard and summary client (leaders, line scores, records, injuries, season series, shots) with NBA.com game matching; season record vs baseline; Elo power rankings; playoff-race maths. Tests with captured fixtures. |
| **N2** | **Page rebuild:** tiles, live strip, game of the night, slate cards, last night, standings side by side, power rankings. Banner folded into the "Our record" tile. |
| **N3** | **Night in shots** court chart (a reusable component for player pages later), plus the leaders strip. |
| **N4** | **Checks:** phone audit, CSP, timing, a game night and an off day, full tests. |

Each step is committed separately. No prediction, logging or Elo code changes.

## 6. Decisions needed

| # | Question | Recommendation |
|---|---|---|
| D1 | Keep NBA.com for schedule, standings and ids, with ESPN for the extras? | **Yes.** The prediction log and models depend on NBA.com ids |
| D2 | The five headline tiles, including a "Football today" tile linking back to the football hub? | **Yes** |
| D3 | Power rankings by our Elo on the hub? | **Yes** |
| D4 | "Night in shots" (last night's top scorer's shot chart) on the hub? | **Yes.** It builds the shot-chart component the player pages need |
| D5 | Replace the yellow calibration banner with a chip on the "Our record" tile, linking to a short explanation? | **Yes.** Still honest, less shouty, and it shows the numbers |
| D6 | Include the league leaders strip? | **Optional.** I'd include it if ESPN's leaders feed is reliable |

## 7. Risks
- **Matching NBA.com and ESPN games:** done by the two teams and the US date. Unmatched games simply lose the ESPN extras.
- **NBA.com slowness:** the stats endpoints are slow when cold. The keep-warm loop already covers the hub, and ESPN data is cached separately.
- **Off days:** with no games, "Tonight" shows tomorrow's slate (as now), and last night and night in shots use the most recent game day.

## 8. Owner decisions (2026-12-03)

- **D1: yes.** NBA.com for the schedule, standings and ids; ESPN for the
  extras.
- **D2: yes.** The five headline tiles, including "Football today".
- **D3: yes.** Power rankings by our Elo.
- **D4: yes.** "Night in shots" on the hub.
- **D5: yes.** The yellow banner is replaced by a chip on the "Our record"
  tile.
- **D6: only if ESPN's leaders feed proves reliable.** It is tested in N1,
  and left out if it is not.

## 9. Progress (2026-12-03)

**N1 done** (`espn_nba.py`, `nba_hub_view.py`, `nba_predictions.season_summary`).
- ESPN scoreboard (records, quarter scores, game leaders), summary
  (injuries, season series, shots with court coordinates) and leaders.
- **The leaders feed passed the reliability check** (3 of 3 calls, about
  1.3 s, consistent content), so the leaders strip is included (D6).
- ESPN shot y is measured from the rim; the chart shifts it by 5.25 ft to
  draw a true half court.

**N2 + N3 done** (`nba_hub.html`, `partials/nba_hub_live.html`, `.nb-*`
styles):
- the five tiles and the live strip (polled every 30 s);
- game of the night (Elo), with records, injuries and the season series;
- slate cards;
- last night with our calls, the biggest upset and 30-point nights;
- Night in shots (court chart);
- Elo power rankings, league leaders, and East/West standings side by side.
- **Decision D5:** the yellow banner became a compact
  `_nba_pregame_caveat.html` mode (the include stays, so the existing
  safeguard test still applies) plus a chip on the "Our record" tile. Both
  follow `NBA_PREGAME_CAVEAT`.
- **Player links:** ESPN player names are mapped to NBA.com ids with
  nba_api's offline player list.

**Bugs found and fixed along the way:**
1. **NBA home/away swap (`bc7dddf`).** The ScoreboardV3 parser assumed
   LineScore lists the away team first; NBA.com lists the home team first.
   - Sides now come from `gameCode` (`20261202/MEMDET` = MEM at DET).
   - **Audit (read-only): all 193 NBA predictions logged this season were
     stored with home and away swapped**, so home-court advantage went to
     the away team. This may explain much of the over-confidence the
     calibration chip reports.
   - Logged rows are unchanged; they are immutable by design.
   - `log_result` and `_apply_saved_pregame` now orient by team id, so old
     rows are still scored and shown for the team they were made for.
   - **Owner decision needed:** how to treat this season's NBA evaluation
     and Elo history.
2. **`/nba` returned 422.** The old hub's `@router.get("")` decorator was
   left on a helper after the rewrite. It is moved back, and a test now
   guards that no private helper is registered as a route.
3. **NBA pages and `asset_version`.** The NBA router's template
   environment now shares main's globals, and `base.html` guards the call.

**Checks:**
- **Speed:** warm 55 ms. Cold about 5 s (NBA.com stats calls), now covered
  by the keep-warm loop.
- **Phone audit** of `/nba`, `/nba/teams` and `/nba/history`: 0 overflow,
  0 clipped, 0 CSP violations, 1–2 small targets (the footer).
- **Tests:** 453 pass, 1 skipped.
