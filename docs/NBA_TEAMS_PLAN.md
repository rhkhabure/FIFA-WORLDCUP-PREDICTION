# NBA Teams page: makeover and playoff bracket plan

Status: **approved by the owner (2026-12-04)**, building.

## 1. What the page is today (`/nba/teams`, `nba_teams.html`, 154 lines)

| Problem | Detail |
|---|---|
| **Quiet, minimal look** | 30 small white cards: logo, name, city, conference rank and an Elo bar. The rest of the NBA side now uses the loud poster style. |
| **Pale teams look disabled** | Names and numbers are printed in the team colour, so the Spurs (silver) look greyed out. |
| **Narrow page** | About 1,200 px of content on a 1,650 px screen. |
| **Hardly any data** | No record, streak, last 10, point differential, home/road, next game or injuries, although we fetch most of it already. |
| **Placeholder centre** | The trophy reads "NBA playoffs · road to the finals" but has no bracket behind it. |
| **Stale footnote** | "Elo ratings computed from game results 2018-19 → 2024-25"; the ratings now update after every game. |

## 2. Data we can use (checked 2026-12-04)

- **ESPN standings** (one call): record, home, road, last 10, streak, conference and division records, points for and against, point differential, playoff seed and games behind.
- **ESPN team schedules** (30 calls, cached for a day): every game of the season for each team, played and to come. This gives each team's next game and the remaining schedule. NBA.com's full-season file is blocked (403).
- **ESPN injuries** (one call): every team's injury list.
- **Our Elo ratings** and power ranking, plus our saved pick for each team's next game.

## 3. The new page, in regular-season mode (now until mid-April)

1. **Headline tiles:** five loud tiles like the hubs' ones.
   - **Best record:** the team, its record and its lead.
   - **Hottest:** the longest active win streak.
   - **Best point differential:** points per game, for and against.
   - **Title favourite:** our simulation's top team and its chance of winning the title.
   - **Tightest race:** the closest cut line (sixth versus seventh, or tenth versus eleventh) in either conference.
2. **Projected bracket** ("if the season ended today"), the new centrepiece that replaces the trophy:
   - both conferences as they stand: seeds 1–6 straight in, and a mini play-in bracket for 7–10;
   - the first-round pairings (1 v 8, 2 v 7, 3 v 6, 4 v 5) with **our chance of winning each series**, from Elo with home court in a best-of-seven;
   - the Finals in the middle, with the top title chances;
   - team colours, crests, seed badges, and lines joining the rounds.
3. **Team cards become poster tiles**, each in its team colour with the faded crest behind it:
   - **Header:** seed badge, record in big numbers, conference rank and games behind.
   - **Elo:** rating and power rank, with a bar.
   - **Form:** last-10 pips, streak, home and road records, point differential.
   - **Playoff chances:** top-6, play-in and miss, as one stacked bar.
   - **Next game:** opponent crest, date and time (EAT), and our pick.
   - **Injuries:** the number of players out.
   - Readable text on pale colours (the Spurs fix).
4. **Sort switch:** by standings (seed order, the default), by division (today's layout), or by our Elo.
5. **Playoff odds table**, one per conference: projected seed, top-6 %, play-in %, miss %, reach the Finals %, win the title %.

## 4. Playoff mode (from the play-in, about 14 April)

The page switches on its own when the play-in starts:
- the bracket becomes the real one: play-in results, then each series with its score (e.g. "BOS leads 3-1");
- our chance of winning each series updates after every game;
- every game links to its match page;
- team cards show "Eliminated" or the round each team has reached;
- the season-mode tiles become playoff tiles: series in progress, upsets so far, and our record on series picks.

## 5. How the playoff chances are worked out

- **Monte Carlo:** 10,000 runs of the rest of the regular season, each game decided by our Elo with the +100 home advantage. Each run then plays the play-in and every series, so every team gets its chances of the top six, the play-in, the Finals and the title.
- **Refresh:** the simulation reruns in the background once an hour (it takes a few seconds), and the page reads the stored result.
- **Tiebreakers:** simplified to win % first, then head-to-head record, then a coin flip. The NBA's full rules (division leader, conference record and so on) are not modelled; the page will say so.
- **Calibration caveat:** our pre-game Elo is known to be over-confident this season, so the chances carry the same "under review" chip.

## 6. Owner decisions (2026-12-04)

| # | Question | Answer |
|---|---|---|
| **D1** | Playoff chances from our Elo simulation | **Yes.** |
| **D2** | Card order | **Keep today's division layout as the default**, with switches for standings and Elo. |
| **D3** | Projected bracket now | **Yes.** |
| **D4** | Title chances | **Yes.** |
| **D5** | NBA Cup knockout | **Add it now**, and revisit it later. |
| **D6** | Tiebreakers | **As close to the NBA's rules as the data allows** (see below). |

**Tiebreakers modelled.**
- **Two teams tied:**
  1. head-to-head;
  2. division leader;
  3. division record (if they share a division);
  4. conference record;
  5. record against the conference's playoff and play-in teams;
  6. point differential (rated by Elo in the simulation);
  7. coin flip.
- **More than two teams tied:**
  1. division leaders first;
  2. head-to-head among the tied teams;
  3. division record (all in one division);
  4. conference record;
  5. the same "against playoff teams" step;
  6. coin flip.
- **Not modelled:** the record against the *other* conference's playoff teams. The page says so.

## 7. Steps

- **T1. Data:**
  - ESPN standings, schedules and injuries parsers, with tests on saved fixtures;
  - the remaining schedule.
- **T2. Simulation (`nba_season_sim.py`):**
  - regular season, play-in and best-of-seven series;
  - an hourly background job;
  - tests with fixed random seeds.
- **T3. View and template:**
  - tiles, projected bracket, poster team cards, sort switch, odds table;
  - full page width;
  - the stale footnote replaced.
- **T4. Playoff mode:** the switch and the series view, tested with a fake playoff schedule now, since there won't be real data until April.
- **T5. Checks:**
  - screenshots at 1,600 px and on a phone;
  - mobile audit;
  - full test suite;
  - the port-8000 app.

## 8. Progress (2026-12-04)

- **T1–T4 done.**
  - Data: `espn_nba_league.py` (standings, 30 team schedules cached six hours, injuries).
  - Simulation: `nba_season_sim.py` (10,000 seasons in about a second, with the tiebreakers above, play-in, series and Finals). It reruns hourly in the background, and keep-warm triggers it.
  - View: `nba_teams_view.py`.
  - Template rewritten: `nba_teams.html`.
  - Playoff mode switches on with the first post-season game. It is tested with a fake series, since real playoff data won't exist until April.
- **Change from the plan:** the simulation does not use our Elo alone. Elo lags this season's form badly: on 4 Dec, PHI at 18–5 was rated below average, which gave the East's top seed a 1% chance of beating the 8th seed. Each team's rating now blends Elo with this season's point differential (28 Elo points ≈ 1 point a game). Elo's weight is 20/(20 + games played), so the season counts for more as it goes. The page says so.
- **NBA Cup knockout** bracket added (D5). The quarterfinals are on 5 and 6 December.
- **T5 checks:**
  - 486 tests pass;
  - mobile audit at 360/390/430 px: no overflow and no CSP errors;
  - screenshots at 1,600 and 390 px.
