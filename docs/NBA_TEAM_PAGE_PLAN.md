# NBA team page: "go big" redesign plan

Status: **approved and built (2026-12-05).**

## 1. What the page is today (`/nba/team/{id}`, `nba_team.html`, 386 lines)

| Problem | Detail |
|---|---|
| **Quiet, minimal look** | A thin white header strip, then plain tables. None of the poster style of the hub, match and Teams pages. |
| **Roster without faces** | 18 tiles with a letter initial, number, position and height. No photos and no stats. |
| **Long tables** | The full conference standings (15 rows), every season since 1996-97 (30 rows), and the last 10 predictions as rows. |
| **Nothing about this season's play** | No team stats or ranks, leaders, shooting, game log, splits or injuries. |

## 2. Data (checked 2026-12-05)

- **ESPN team detail** (one call): record, home/road, the standing summary ("4th in Eastern Conference"), next game, and the roster with headshots, age, height, weight and position.
- **ESPN team statistics** (one call per team): 46 season stats (points, rebounds, assists, shooting percentages, turnovers and so on). ESPN gives no ranks, so we fetch all 30 teams and **rank them ourselves**.
- **ESPN game summaries**, one per game played, from the team's schedule (about 22 so far). They hold every box score, every play and every shot with court coordinates. Adding them up gives what no feed offers:
  - each player's season line;
  - shooting by court zone;
  - clutch points;
  - plus-minus;
  - quarter-by-quarter scoring;
  - close-game and back-to-back records.
- **Ours:** Elo, the Teams-page simulation (playoff and title chances), our saved picks, and the history since 1996-97.

## 3. The new page, top to bottom

1. **Poster header,** full width.
   - The team colours split diagonally with a giant faded crest.
   - Name, a huge record, seed and standing, streak, last 10, home/road and point differential.
   - Chips for Elo and power rank, and the simulated playoff and title chances.
   - A **next-game card**: opponent crest, countdown, our pick and the market's view.
2. **Five loud tiles,** each showing a **league rank out of 30**: Offence (points a game), Defence (points allowed), Point differential, Three-point shooting (% and makes a game), Rebounding.
3. **Team awards: the MVP and specialists,** as poster cards with headshots and faded crests.
   - **Team MVP** by average Game Score.
   - Top scorer, playmaker (assists), glass cleaner (rebounds), defensive anchor (steals + blocks), sixth man (best bench scorer), iron man (minutes), plus-minus king.
   - **Clutch player:** points in the last five minutes of the fourth quarter or overtime with the score within five.
   - **Sharpshooter** (three-point %), **paint beast** (makes and % at the rim), **mid-range maestro**, **free-throw ace**.
4. **Who's best at which shot:** a big half court split into zones:
   - restricted area;
   - the rest of the paint;
   - mid-range left, centre and right;
   - corner threes;
   - above-the-break threes.

   Each zone is coloured by the team's field-goal % there and shows its **zone leader's headshot** with makes/attempts and %. Hovering lists the top three in that zone.
5. **Season shot chart:** every shot the team has taken, binned into squares on the court. Colour shows field-goal %, size shows volume, and you can filter by player.
6. **Season game log:** every game as a strip.
   - Opponent crest, home/away, W/L, score, a diverging margin bar, top scorer, and our pick ✓/✗.
   - A small chart of the margin across the season.
   - The next five games, with our picks and rest days.
7. **Quarter profile and splits.**
   - Average points scored and allowed in each quarter (the best and worst quarter highlighted).
   - Records at home and on the road, against the East and the West, in close games (decided by five or fewer), on back-to-backs, after a loss, and when scoring 120 or more.
8. **Roster,** upgraded to headshot cards.
   - Number, position, age, height.
   - Season averages: points, rebounds, assists, minutes, games.
   - An injury status chip.
   - Sortable by any stat, and each card links to the player page.
9. **Injuries:** a full list with status and detail.
10. **Standing:** a compact "neighbours" table (three places above and below) in the poster style, with a link to the Teams page.
11. **History:** a bar chart of win % for every season since 1996-97, with the best and worst seasons called out. The full table can still be opened.
12. **Our record on this team:** picks right on its games this season, plus the recent picks as compact chips.

## 4. Where each widget's data comes from (revised 2026-12-05)

The owner asked what could come from sources other than adding up ESPN game summaries. Tested the same day: **NBA.com's stats service answers every call in under a second, one call per team.** That makes the slow ESPN build unnecessary, and **every team's page can be complete from day one**.

| Widget | Source | Ready |
|---|---|---|
| Header: record, standing, streak, home/road | ESPN standings and team detail | at once |
| Five tiles with league ranks out of 30 | NBA.com league team stats (every stat ranked) | at once |
| Team awards: per-game numbers, plus-minus, minutes | NBA.com player season stats for the team | at once |
| Clutch player | NBA.com clutch stats (the NBA's own definition) | at once |
| Best at which shot, and the season shot chart | NBA.com shot chart: every shot, with zones and **league averages for each zone** | at once |
| Game log | NBA.com team game log, with our picks | at once |
| Splits (home/road, wins/losses, month, **days of rest**) | NBA.com team splits | at once |
| Quarter profile | ESPN daily scoreboards (one call per date, **shared by all 30 teams**, about 45 calls in all) | a few minutes after the first visit |
| Roster cards with headshots and season averages | NBA.com roster and player stats; headshots from NBA.com | at once |
| Coaching staff | NBA.com roster | at once |
| **New:** franchise facts (founded, arena and capacity, owner, coach, titles, division titles, Hall of Famers, retired numbers, former names) | NBA.com team details | at once |
| Injuries | ESPN injuries | at once |
| Elo, playoff chances, our picks, history since 1996-97 | ours | at once |

- **Rollout and "under development" labels:**
  - The staged rollout by table position is no longer needed, because nothing waits on a long build.
  - The label mechanism is still built. Any section whose data isn't in yet shows "Building · ready in about N minutes", so the quarter profile on a first visit says so, and a source being down says so too.
- **Wikipedia:** not needed. NBA.com covers the franchise facts. Some NBA.com facts can be stale (it still lists a general manager who left in 2023), so the facts card is labelled "per NBA.com", and Wikipedia stays a fallback if the owner wants a fact-check later.
- **Risk:** NBA.com's stats service often blocks cloud servers. It works here because the app runs on the owner's machine (the quick-tunnel setup). If the site ever moves to a cloud host, these sections would fall back to the "building / unavailable" label.

## 5. Owner decisions (2026-12-05)

| # | Question | Answer |
|---|---|---|
| **D1** | Team MVP | **Average Game Score plus clutch plus accuracy.** Formula below. |
| **D2** | Background ESPN build | Agreed, then made unnecessary by NBA.com (section 4). |
| **D3** | History | **A win % chart** replaces the 30-row table. |
| **D4** | Standings on the team page | **The teams around this one.** |
| **D5** | Clutch | **The NBA's definition** (NBA.com's clutch stats use it). |
| **D6** | Minimum attempts | **Agreed:** threes 2 a game, a zone 25 attempts, free throws 1.5 a game. |

**MVP index**, for players with at least a third of the team's games:
- 60% average Game Score (exact from the per-game averages, because Game Score is a straight sum);
- 20% clutch: clutch points a game plus clutch plus-minus;
- 20% accuracy: true shooting %, which counts threes and free throws.

Each part is scaled within the team, so the weights mean what they say. The card shows all three parts.

## 6. Steps

- **G1. Data:** NBA.com stats calls (team stats with ranks, player stats, clutch, shot chart, splits, game log, roster and coaches, team details), cached for a few hours; the ESPN daily scoreboards for the quarter profile. Tests on saved fixtures.
- **G2. View module** (`nba_team_view.py`): awards, zones, bins, game log, quarter profile, splits and neighbours, each tested.
- **G3. Template rewrite** in the poster theme, with readable text on pale team colours.
- **G4.** The "building / unavailable" labels, and keep-warm for the shared scoreboards.
- **G5. Checks:**
  - screenshots of three teams (a strong one, a weak one, a pale-coloured one) at 1,600 px and on a phone;
  - mobile audit;
  - full test suite;
  - the port-8000 app.

## 7. Progress (2026-12-05)

- **G1–G4 built:**
  - `nba_team_stats.py`: NBA.com calls fetched in parallel and cached for three hours.
  - `nba_team_view.py`.
  - The rewritten `nba_team.html`.
  - Every past game day's scoreboard is warmed from the Teams context (keep-warm).
- **Headshots come from ESPN's team roster** (matched by name), with NBA.com's CDN as the fallback. NBA.com's image CDN refuses headless Chrome (an HTTP/2 error); real browsers were fine.
- **Rest days compare US calendar dates.** Measuring in hours counted 12 back-to-backs for ATL; NBA.com's own split says 4, which now matches.
- **Checks:**
  - 498 tests pass;
  - mobile audit with no overflow and no CSP errors;
  - screenshots of ATL, SAS (pale colours) and MIL at 1,600 and 390 px.
