# NBA player page: redesign plan

Status: **approved by the owner (2026-12-05)**, building.

## 1. What the page is today (`/nba/player/{id}`, `nba_player.html`, 459 lines)

Checked with Luka Dončić.

| Problem | Detail |
|---|---|
| **No photo** | The header is a name and a small info box; there is no headshot. |
| **Bugs** | PIE shows 0. The team-journey bars are empty. Minutes print as raw decimals ("37.483333333"). 2024-25 is listed twice: the trade season is split into one row per team with no combined line. |
| **Last season, not this one** | "Recent games" are from April 2025. There is no game log for 2026-27. |
| **Plain tables** | Single-game highs, the historical shot profile and the season tables are all white tables. |
| **Nothing about how he plays now** | No shot chart (the owner asked for one, as on the football player pages), no league ranks, no splits, no clutch numbers, no tracking data. |

**What works and stays:** championships and MVP counts, career single-game highs, the historical shot-type profile (restyled), and the seasons table (fixed).

## 2. Data (all checked 2026-12-05, each call under 1.5 s)

**NBA.com:**
- **Player info:** draft year, round and pick, school, country, birth date, experience, PIE and the headline stats.
- **Game log, this season:** every game with the full line.
- **Career:** season by season, career totals, rankings, **career highs and season highs** and the next game.
- **Splits:** home/road, wins/losses, month, starter or bench, days of rest.
- **Last N games:** last 5, 10, 15 and 20 against the season.
- **Clutch:** the NBA's clutch definition.
- **Shooting:** by court area, by distance, and **assisted versus unassisted**.
- **Every shot:** location, zone, shot type and quarter, plus league averages per zone.
- **League player stats** (all 490 players): for league ranks and percentiles.
- **Tracking** (all 490 players), per game:
  - **drives** (attempts, FG%, points);
  - **catch-and-shoot** and **pull-up** shooting;
  - **passing** (potential assists, points created by assists);
  - **speed and distance** (miles a game, average speed);
  - **defence** (opponents' FG% when he guards them, at the rim and overall).

**Also:**
- **ESPN:** headshot and injury status.
- **Ours:** his team's Elo pick for the next game, the team MVP index, the local history to 2024-25 (highs, shot types, seasons), awards.

## 3. The new page, top to bottom

1. **Poster header** in team colours, with the faded team crest.
   - A **big headshot**, name, number, position, height and weight, age, country flag, draft line ("2018 · round 1, pick 3"), school or club, and experience.
   - The season line in giant numbers (points / rebounds / assists).
   - An injury chip when he's listed.
   - A next-game card: opponent, countdown, our team pick.
2. **Five tiles with league ranks:** points, rebounds, assists, true shooting %, plus-minus, each showing "#4 of 490" and a percentile bar.
3. **Player DNA:** percentile bars against every qualified player.
   - Covers scoring, playmaking, rebounding, defence (steals + blocks), efficiency (TS%), three-point volume and accuracy, free-throw rate, ball security (turnovers), durability (minutes) and usage.
   - Each bar reads "better than 97% of players".
4. **How he scores** (tracking): poster cards for
   - drives (a game, FG%, points);
   - catch-and-shoot (FG%, 3P%);
   - pull-ups (FG%, 3P%);
   - assisted versus unassisted makes;
   - shot distance profile;
   - each with its league percentile.
5. **Shot chart (owner's request):**
   - zones against the league, as on the team page;
   - a binned season chart;
   - shot types with FG%;
   - FG% by quarter;
   - filters by quarter and by result (made / missed).
6. **Playmaking, defence and engine:**
   - potential assists and points created;
   - opponents' FG% when he defends (at the rim and overall) against their usual %;
   - miles run a game and average speed, with league percentiles.
7. **Form and game log (2026-27):**
   - every game (opponent crest, result, minutes, points, rebounds, assists, shooting, +/-) with heat colouring;
   - a points-per-game chart with a five-game rolling average;
   - best games highlighted;
   - last 5 / 10 / 20 games against the season.
8. **Splits and clutch:** home and road, wins and losses, starter or bench, by month, by days of rest, and the clutch line (points, FG%, +/-, games).
9. **With and without him:** his team's record in games he played and in games he missed (from the team and player game logs).
10. **Career:**
    - a points-per-season chart in the colours of the teams he played for;
    - career totals and averages;
    - **career highs and season highs** (NBA.com, current);
    - the fixed team journey with crests and years;
    - the seasons table with traded seasons combined (team rows shown under them).
11. **Honours:** championships, MVPs, and every award (All-NBA, All-Star and so on, from NBA.com's awards list) as a trophy shelf.
12. **History to 2024-25** (local database, restyled): single-game highs and shot-type profile, labelled as historical.
13. **Team context:** his place in the team MVP race and a link to the team page.

## 4. Decisions (all approved by the owner, 2026-12-05, as recommended)

| # | Question | Recommendation |
|---|---|---|
| **D1** | Who counts for percentiles and ranks? | **Qualified players:** 10+ games and 15+ minutes a game (about 300 of the 490). The tile shows the pool size. |
| **D2** | One long page or tabs (Season / Shooting / Career)? | **One long page** with a sticky jump-to bar, so nothing is hidden. |
| **D3** | Keep the local-history sections (single-game highs, historical shot types to 2024-25)? | **Keep, restyled and labelled historical,** below the current-season sections. Drop the old "recent games 2024-25" table, which this season's log replaces. |
| **D4** | Show "with and without him"? | **Yes.** Record and point differential in games played and missed, labelled as simple records, not cause and effect. |
| **D5** | Player DNA as bars or a radar chart? | **Bars:** easier to read, and they suit the poster style. |
| **D6** | Headshots | **ESPN first, NBA.com as the fallback,** as on the team page. |

## 5. Steps

- **P1. Data:** an NBA.com player module (info, log, career and profile, splits, last N, clutch, shooting, shots) and league tables (player stats and six tracking tables, cached three hours for everyone). Tests on saved fixtures.
- **P2. View module:** percentiles, DNA, tracking cards, game log with the rolling average, splits, with/without, career chart, combined trade seasons, honours.
- **P3. Template rewrite** in the poster theme. The team-page zone court and shot chart become shared macros.
- **P4. Fix the bugs:** PIE, the team journey, minutes, the duplicate season.
- **P5. Checks:**
  - three players: a star, a rookie, and a player traded mid-season;
  - 1,600 px and phone;
  - mobile audit;
  - full test suite;
  - the port-8000 app.

## 6. Progress (2026-12-05)

- **P1–P4 built:**
  - `nba_player_stats.py`: league player and tracking tables shared by all pages, plus a per-player bundle of seven parallel calls. All cached for three hours.
  - `nba_player_view.py`.
  - The rewritten `nba_player.html`.
  - The team page's zone court and shot chart became a shared partial (`partials/nba_shot_sections.html`).
- **Added beyond the plan:**
  - "Who sets him up" (the teammates who assist his makes);
  - "When he goes off" (his team's record when he scores 30+, 40+, shoots 50%+, posts a triple-double, or scores under 20).
- **Fixed:**
  - PIE now comes from NBA.com's advanced league stats.
  - The team journey is rebuilt from the NBA.com career.
  - Minutes are rounded.
  - The trade season is one line, with each team listed under it.
  - NBA.com's last-N and splits feeds send season totals; they are now turned into per-game numbers.
  - Names are matched without accents (ESPN "Luka Doncic", NBA.com "Luka Dončić"), for headshots and injuries on both the team and player pages.
- **Checks:**
  - 510 tests pass;
  - Luka Dončić (traded in 2024-25), Cooper Flagg (rookie) and LeBron James load in 1.5–5 s cold;
  - mobile audit: no overflow and no CSP errors.
