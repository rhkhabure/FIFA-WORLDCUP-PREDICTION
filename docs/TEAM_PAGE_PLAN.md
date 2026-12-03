# Football team page: redesign plan

Status: **draft for owner approval** (2026-12-03). No code has been changed.

## 1. What the page is today (Bayern Munich, 2026-12-03)

| Problem | Cause |
|---|---|
| **"Live team details unavailable" banner on every non-Premier League team** | `/league-team` never sets `profile_data_available`, so the template treats it as missing |
| **Header says "Club details unavailable"; stadium "Not available"** | football-data.org team details are slow or rate-limited, and there is no fallback |
| **Out-of-date pitch** (Bayern still shows de Ligt, Müller and Sané) | The XI comes from football-data's squad list or a hand-written fallback, not from real lineups. "Not a confirmed XI" admits it |
| **Premier League team pages open on last season** | `/team/{id}` defaults to `season=2025` |
| **Cold load 7–14 s** | Up to five football-data calls under a 10-per-minute limit, shared with the live app |
| **Wasted space** | The page is fixed at about 860 px of content. Below the pitch and the league table, the left and middle columns end early, leaving large empty areas |
| **Cut-off names** ("Nathaniel Br…", "Joshua Kim…") | The squad column is narrow |
| **Small details** | Draws in "Last 5" have no letter. The α/β gauges are jargon (the player page already uses plain-language ranks) |
| **Small tap targets** | The header strip and the results table (F5 audit: 13–20 under 24 px) |

## 2. What we now have that the page does not use

All of these are free, and most are already on disk:

- **ESPN standings** (0.3 s, the whole table with W/D/L, GF/GA) and **team info** (logo, colours, "2nd in German Bundesliga").
- **ESPN team schedule:** results and fixtures, including venue.
- **The match archive** (5,852 matches, kept current every 6 hours). For every match of every club it holds:
  - the starting XI with formation and positions;
  - every player's goals, assists, shots, cards and saves;
  - the team box score: possession, passes and pass accuracy, shots, tackles, interceptions, crosses, corners, fouls;
  - every shot with **our xG**, its position and its minute.
- **Our prediction log:** pre-match forecasts and results for this club's matches.

## 3. The new page, section by section

1. **Header.** Crest, name, league and position ("2nd in the Bundesliga"), manager, stadium, last-5 form chips and a season record line. The same style as the player page header (club colour band).
2. **Next match.** Opponent, kickoff in EAT, our H/D/A bar and a link to the full prediction. The fixtures strip below shows our forecast on each of the next five.
3. **Season in numbers.** Tiles, each with the club's **rank in the league**, for example "1.9 xG per match (2nd of 18)":
   - goals for and against per match;
   - xG for and against per match;
   - possession, pass accuracy, shots per match, clean sheets.
4. **xG trend chart.** Per match, our xG for and against, with the result marked, plus a 5-match rolling line. It shows whether results match performance ("lucky" or "unlucky" runs).
5. **Shot maps: for and against.** Two pitches side by side: every shot the club took and every shot it allowed this season, sized by xG. The same component as the player page.
6. **Lineup on the pitch.**
   - **Default: the real XI and formation from the last match**, names linked to player pages.
   - Toggle: **most-used XI** (most starts in each position this season).
   - This replaces the out-of-date "not a confirmed XI" pitch.
7. **Leaders.** Top 5 players for goals, assists, xG, xA and starts, each linked to their player page.
8. **When goals happen.** Goals scored and conceded in each 15-minute period (from shot and own-goal minutes).
9. **Club in our model, in plain language.** Attack and defence ranks (as on the player page), plus **our record on this club's matches**: forecasts made, how often the favourite was right, and the Brier score compared with the league average.
10. **League table.** ESPN standings with the club highlighted and the qualification and relegation zones.
11. **Results.** Every league match this season: score, venue, and **what we gave the actual result before kickoff**, linked to the match page.
12. **Squad.** The ESPN squad card, with full names (no truncation), injuries flagged, and each row a 44 px tap target.

**Older seasons.** The season selector stays:
- 2023/24 onwards: full page from the archive.
- Premier League seasons before 2023: the current reduced view from football-data.co.uk (results, table, ratings), clearly labelled.

## 4. Layout

- **Phones:** one column, in the order above.
- **Desktop:** the content width rises from about 860 px to 1,280 px.
  - **Two-column grid** with matched rows: next match + season tiles; xG chart + league table; shot maps + lineup; leaders + goal timing.
  - The results table is full width.
  - No column ends early: rows pair cards of similar height.
- **Wide screens (1600 px and up):** the squad moves to a sticky side rail, as on the player page.
  - The extra width is used for the side rail and the second shot map, not for bigger text.
- **Shared components:** the player page's `.pp-*` components (tiles, tables, charts, shot map) are reused, with a few `.tp-*` additions. The template drops its inline dark-theme Tailwind classes, so the team page matches the light theme and the player page.

## 5. Speed

- **ESPN instead of football-data** for team info, standings and the schedule, cached with the same stale-while-refresh cache as the player page. Season numbers come from the archive and the xG table on disk.
- **football-data stays as a fallback only.** This also frees its 10-per-minute limit for the live app.
- **Targets:**
  - cold first load under 2.5 s;
  - warm page under 150 ms;
  - slow parts (shot maps, leaders) load after the page, as the player career does.

## 6. Build steps

| Step | Work |
|---|---|
| **T1** | **Data layer** (`espn_teams.py`, `team_season.py`): ESPN team info, standings and schedule; season aggregates from the archive (per-match xG, box-score averages, league ranks, leaders, goal timing, last XI, most-used XI); our prediction record per club. Tests with fixtures. |
| **T2** | **Page rebuild:** one context builder for both routes (`/team/{id}` and `/league-team`); new template and layout; header, next match, tiles, league table, results, squad, model card. Bug fixes: banner, default season, draw badge, truncated names. |
| **T3** | **Charts:** xG trend, shot maps for and against, lineup pitch (last XI and most-used), goal timing, leaders. |
| **T4** | **Checks:** phone audit at 360/390/430, CSP, timing (cold and warm), full tests, Data sources page; results recorded here. |

Each step is committed separately, as before. None of this changes the prediction models, the monitors or the logging tables.

## 7. Decisions needed

| # | Question | Recommendation |
|---|---|---|
| D1 | Replace the α/β gauges with plain-language ranks (as on the player page)? | **Yes** |
| D2 | Pitch default: the last match's real XI, with a most-used toggle? | **Yes** |
| D3 | Show "our record on this club's matches" publicly, even when it is poor? | **Yes.** It fits the site's honesty principle; the history page already shows the same numbers |
| D4 | Keep pre-2023 Premier League seasons as a reduced view? | **Yes**, labelled; other leagues start at 2023/24 |

## 8. Risks

- **Clubs new to a league** (promoted) have no earlier seasons in that league. The page shows this season only and says so.
- **ESPN gaps:** a match without a box score is left out of averages, and the number of matches used is shown.
- **League ranks** compare clubs on matches played so far. Early in a season the ranks are noisy, so each tile shows the number of matches.

## 9. Progress

**Owner decisions, 2026-12-03:**
- D1: plain-language ranks replace the α/β gauges.
- D2: the pitch defaults to the last match's XI, with a most-used toggle.
- D3: our record on the club is shown publicly.
- D4: pre-2023 Premier League seasons are kept as a reduced view.

**T1 done** (`espn_teams.py`, `team_season.py`, 12 tests).
- ESPN team info, standings (with ESPN's own zone labels) and the club
  schedule, using the player page's stale-while-refresh cache.
- Season aggregates for every club in a league from the archive and the xG
  table: per-match xG and box score, league ranks, leaders, goal timing,
  last and most-used XI, and our prediction record.
- A league season builds in about 2.4 s cold and 4 ms cached. It rebuilds
  when the archive gains matches or the xG model changes.

**T2 + T3 done** (`football_team_view.py`, `templates/football_team.html`,
`.tp-*` styles, 13 tests). Built together, because the charts set the
layout.
- **Routes:** both `/team/{id}` (Premier League, by football-data id) and
  `/league-team` use one context builder for 2023/24 onwards.
  - The older view stays for pre-2023 Premier League seasons, and as the
    fallback when ESPN is unavailable. The old view's tests now cover that
    fallback.
  - The Premier League page now opens on the current season; it was fixed
    to 2025.
- **Bugs fixed:**
  - the false "Live team details unavailable" banner on non-Premier League
    clubs;
  - the out-of-date pitch (it now shows real ESPN lineups);
  - truncated squad names (the squad sits in three columns, or a side rail
    on wide screens);
  - draw badges without a letter;
  - "in the La Liga" wording.
- **Layout:**
  - rows pair cards of similar height: the xG chart, goal timing and model
    card stack beside the league table;
  - at 1600 px and up the squad is a sticky side rail;
  - the content width is 1,280 px (1,560 px with the rail).
- **Lineups:** players fill the formation's lines in order of their ESPN
  position depth. ESPN codes the double pivot of a 4-2-3-1 "LM"/"RM", which
  placed them wide before.
- **Page-wide fix:** `.pp-table-wrap` is now `position: relative`. A
  visually hidden header inside a scrolling table had been widening the
  whole page on narrow screens; the player page's match table had the same
  issue.

**T4 checks, 2026-12-03:**
- **Phone audit:** Arsenal, Bayern, Coventry (promoted) and Real Madrid
  2023/24 at 360, 390 and 430 px. 0 overflow, 0 clipped, 0 CSP violations,
  and 2–5 tap targets under 24 px (inline text links).
- **Timing:**
  - current season: cold 0.8–1.7 s (was 7–14 s); warm 38–57 ms;
  - past seasons: about 4 s cold, while the season is built from the
    archive.
  - The 6-hourly xG job now pre-builds every league's current season.
- **Data sources page:** ESPN supplies team-page tables and fixtures.
  football-data.org is a fallback only; football-data.co.uk covers
  Premier League seasons before 2023/24.
- **Tests:** 424 pass, 1 skipped.
