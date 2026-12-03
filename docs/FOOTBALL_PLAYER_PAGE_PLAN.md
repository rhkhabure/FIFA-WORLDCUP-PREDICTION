# Football player page: redesign plan

Status: **decisions made 2026-12-02**; waiting for the go-ahead on F1. No code has been changed yet.

## 1. Where the page is today

The football player page (`/player?name=…&team=…`, `templates/player.html`) is
well behind the NBA player page (`/nba/player/{id}`).

| Area | NBA player page | Football player page today |
|---|---|---|
| Identity | Stable NBA player id | Looked up by **name text** on TheSportsDB (free key). Can pick the wrong person; many players are missing |
| Current season | Headline stats from NBA Stats | **None** |
| Past seasons | Database plus API, every season | Reads an Understat archive that **was never imported on this machine**, so this section is always blank |
| Recent games | Game log | None |
| Career | Team timeline with logos, honours, career highs | TheSportsDB club list (often empty) |
| Next game | n/a | Searches our own prediction log by team-name substring |
| Odd content | n/a | Club attack/defence parameters (α, β, γ) shown as raw numbers: team model detail, not player information |
| Where it's linked from | Box scores, rosters, team pages | **Only the Premier League team page squad list**. Not from match lineups, and not from La Liga, Serie A, Bundesliga or Ligue 1 |
| Styling | Section cards, shared classes | About 400 lines of inline styles, older design |

## 2. What changed that makes this possible

ESPN's public endpoints, which the site already uses for lineups and kickoff
times, give a full football player profile by ESPN athlete id. Checked today
on Martin Ødegaard (id 203669):

- **Team roster** (`…/soccer/eng.1/teams/{id}/roster`): every squad member with
  id, shirt number, position, age, date of birth, height, nationality and flag,
  active/injury status, and **season totals** (appearances, sub appearances,
  goals, assists, shots, on target, fouls, cards, offsides; saves and goals
  against for keepers).
- **Athlete** (`…/athletes/{id}`): bio, current team, position.
- **Game log** (`…/athletes/{id}/gamelog`): every match this season with
  opponent, result and G, A, shots, on target, fouls, cards.
- **Stats** (`…/soccer/athletes/{id}/stats`): totals by **club, national team
  and competition** across his career (Arsenal, Real Madrid, Real Sociedad,
  Heerenveen, Norway…).
- **Overview** (`…/athletes/{id}/overview`): next match.

ESPN does **not** give minutes played, xG, player headshots for most
footballers, or honours. The plan works around each of these and says so on
the page rather than inventing numbers.

All five leagues use the same endpoints (`eng.1`, `esp.1`, `ger.1`, `ita.1`,
`fra.1`).

## 3. The new page, section by section

New address: `/football/player/{espn_id}?league=pl`. The old `/player?name=…`
links keep working: they look the name up in the club's ESPN roster and
redirect. If there is no match, the old page is shown.

1. **Header.**
   - Photo: ESPN headshot if there is one, then the TheSportsDB cut-out, then
     the shirt-number badge in club colours.
   - Name, shirt number, position, club crest (through the site's crest cache),
     nationality flag, age and date of birth, height.
   - Status chip: Active / Injured / Suspended, from the roster.
   - Links back to the club page and the league.
2. **This season at a glance.** Stat tiles that change with position:
   - Outfield players: appearances (starts plus sub), goals, assists, shots,
     on target, goal involvements per appearance.
   - Goalkeepers: appearances, saves, goals against, save percentage.
   - Each tile names its source and the date it was last updated.
3. **Form: last 5 to 10 matches.**
   - A row per match: date, opponent crest, home/away, result and score, and
     the player's G, A, shots and cards.
   - A small strip chart of goal involvements per match.
   - Each row links to our match page when we have that fixture.
4. **Next match.**
   - From ESPN's next-match data, matched to our own fixture and prediction.
   - Shows our home/draw/away probabilities as a bar, with a link to the full
     prediction.
   - Replaces today's substring search.
5. **Career by club and competition.**
   - A table from ESPN stats (club, competition, apps, goals, assists, cards).
     The national team is shown separately.
   - A club timeline strip with crests, in the style of the NBA team timeline.
   - TheSportsDB is used only to add transfer types (loan, youth, transfer)
     when it confidently matches the same person: same date of birth.
6. **Discipline.** Yellow and red cards, fouls committed and suffered,
   offsides, as small bars against the season.
7. **Club in our model.** Replaces the raw α/β/γ numbers with plain language,
   for example "Arsenal: 2nd-best attack and 1st-best defence in the Premier
   League by our model", linking to the team page.
8. **Shooting and expected goals (our own xG model, step F4).**
   - Season xG, xG per shot, and goals minus xG (finishing above or below
     expectation).
   - A shot map drawn from ESPN's shot coordinates.
   - xA from the xG of shots the player assisted.
   - Labelled "Melios Dira xG model" with a link to how it was built.
9. **Sources footer.** What came from ESPN, TheSportsDB and our model, and when
   each was last updated.

Empty states are written out in words: "No matches this season yet", "ESPN has
no career rows for this player". The page never shows a blank card.

**Design.**
- The football page and the NBA page share the same component classes
  (`.player-hero`, `.player-stat-grid`, `.player-section`, `.player-table`),
  added to `theme.css`. The football template drops its inline styles.
- League colours come from the existing `--league-*` variables, so a La Liga
  player looks La Liga.
- Layout is mobile-first: tiles in 2 columns at 360 px; tables scroll inside
  their card.
- The NBA page itself is not changed in this work. Moving it onto the shared
  classes is a later step, once the football side settles.

## 4. Getting people to the page (entry points)

- **Match page lineups:** every confirmed-XI player and substitute links to
  their page. ESPN lineups already carry the athlete id; today it is thrown
  away.
- **Team pages for all five leagues:** a squad list grouped by position, from
  the ESPN roster, with shirt number, flag, age, and goals and assists this
  season. Today only the Premier League team page has a squad, from
  football-data.org, and it links by name.
- **Old links:** `/player?name=…` redirects as described in section 3.
- **Later, not in this plan:** a player search box in the top bar.

## 5. Build steps and order

| Step | What | Files (main) |
|---|---|---|
| **F1** | Data layer `espn_players.py`: roster, athlete, game log, stats, next match. Uses provider-cache persistence with serve-stale-and-refresh (roster 6 h, bio 24 h, game log 15 min, career stats 24 h) and the 60 s failure cool-down; errors are never cached. Includes the name→id resolver, position-aware summaries, and tests against saved trimmed ESPN responses | new `espn_players.py`, tests |
| **F2** | Route `/football/player/{id}` and the new `football_player.html` template with sections 1–7 and 9, plus shared `.player-*` styles. `/player?name=` becomes the redirect | `main.py` (or new `routes/football_player.py`), template, `theme.css` |
| **F3** | Entry points: lineup links on the match page; squad lists on all five leagues' team pages | `espn_lineups.py`, `match.html`, `team.html`, `league_team.html` |
| **F4** | Our own xG model from ESPN shot commentary (see section 6a), then section 8 on the page | new `football_xg/` scripts, model file, template |
| **F5** | Checks: mobile audit at 360/390/430 (0 clipped); CSP check for image hosts; timing (warm page < 300 ms); full test run. Update the Data sources page (ESPN now also supplies player profiles and stats) and record results in this document | audit script, `data_sources.html` |

Each step is committed separately, after review, as before. None of this
touches the prediction models, the promotion monitors, or the
prediction-logging tables.

## 6. Decisions (owner, 2026-12-02)

- **Licence:** keep "all rights reserved". No licence file is added; the
  Terms page already says this.
- **P1. Expected goals.** Not Understat; find another source. Findings:
  - **Understat is down.** Every page returns "We will come back soon". Our
    own scraper cache holds its error page from 5 November and from today.
    The live football model is **not** affected: it reads saved team priors,
    not Understat.
  - **FBref** lost its Opta xG and advanced stats in January 2026.
  - **FotMob** via parse.bot has returned HTTP 401 since 30 November.
  - **SofaScore** and direct FotMob are unofficial, blocked by bot
    protection, and their terms forbid scraping.
  - **Paid xG APIs** (e.g. Sportmonks, from about €78 a month) are on hold
    under D4.
  - **StatsBomb open data** covers only a few past competitions.
  - **Chosen route: build our own xG model** (6a). ESPN's match commentary
    describes every shot, for example "left footed shot from the right side
    of the six yard box … Assisted by … with a cross", with pitch
    coordinates (`fieldPositionX`, `goalPositionY`). This is the same kind
    of data public xG models are built from.
- **P2. TheSportsDB:** a backup only, for the photo and transfer types, and
  only when the date of birth matches.
- **P3. Team model card:** plain-language ranks in place of α/β/γ.

## 6a. Our own xG model (F4)

1. **Collect.**
   - ESPN match summaries for the five leagues, about 3 past seasons plus
     this one, roughly 5,000 matches.
   - Fetched politely: one request a second, cached on disk, resumable. About
     1.5 hours, run once.
   - Each shot is kept with: player and team ids, minute, outcome (goal,
     saved, missed, blocked, post), body part, zone, assist type (cross,
     through ball, set piece, corner, fast break, penalty), and coordinates.
2. **Model.** Logistic regression (or a small gradient-boosted model) giving
   the chance that a shot is a goal:
   - **Features:** distance and angle from the coordinates, zone, body part,
     assist type, penalty or not, and game state.
   - **Penalties** get a fixed rate learned from the data.
   - **Own goals** are excluded.
3. **Check before use (fail-closed, as with the other models):**
   - train on older seasons and test on the most recent completed season;
   - report log loss, Brier score and a calibration table;
   - league-total xG must match actual goals within about 5%;
   - check team-season xG against the Understat team totals we cached before
     it went down;
   - if it fails, section 8 stays hidden.
4. **Serve.**
   - Shot xG for finished matches is computed once and stored in a local
     SQLite table.
   - The player page reads from that table, so it makes no extra provider
     calls.
   - A daily job adds the previous day's matches.
5. **Scope guard.** This xG is for display only. Feeding it into the match
   prediction model would be a separate, gated proposal later.

## 7. Expected results

- Every current player in all five leagues has a page with **this season's
  stats, recent form, career by club, and next match**. Today the stats
  section is blank for everyone.
- Players are reachable from match lineups and from every league's team
  page, not just the Premier League squad list.
- The right person every time, because pages use ESPN ids instead of name
  search.
- Visual parity with the NBA player page, and no clipping on phones.
- Warm page load under 300 ms; cold load bounded by ESPN, and stale data is
  served while it refreshes.

## 8. Risks

- **ESPN changes its unofficial endpoints.** Mitigation: parsing is isolated
  in `espn_players.py`, fixture tests catch shape changes, and the last good
  data is served on failure.
- **Name→id resolution misses** (accents, nicknames). Mitigation: the same
  accent-insensitive matching used for lineups, matched within the club's own
  roster only; otherwise the old page is used.
- **Our xG model is new and unproven.** Mitigation: the evaluation gate in
  6a, clear labelling on the page, and the method published on the About
  page.
- **No minutes from ESPN, so no per-90 stats.** Mitigation: per-appearance
  figures, labelled as such.

## 9. Progress

**F1 results (2026-12-02).** The data layer is `v4_web/espn_players.py`, with
36 tests in `tests/test_espn_players.py` and trimmed real ESPN fixtures
(Ødegaard, Raya, Arsenal).

- **Lookups:** league clubs, club roster (bio, status, injury, season totals),
  athlete bio, game log, career by club and competition (one call per club,
  4 in parallel), and next match.
- **Next match:** comes from the club's schedule, not the athlete overview.
  The schedule is 0.9 s against 2.9 s, and one cached copy serves the whole
  squad.
- **Cache:** only parsed results are cached, with a stale copy served while
  it refreshes. Failures and unexpected shapes are never stored and start a
  60 s cool-down.
- **`player_bundle`:** fetches everything for one page in parallel.
- **Name lookup:** `resolve_player` turns a name and club into an ESPN id. It
  handles accents, short forms ("M. Ødegaard") and unique surnames, and
  rejects ambiguous names.
- **Fixed while testing:**
  - club matching picked the first tie: Inter matched to AC Milan, PSG to
    Paris FC; ties are now broken on whole-name similarity;
  - youth national teams (U20, U21) were counted as clubs.
- **Live check, one player per league plus a keeper:** Haaland, Yamal, Kane,
  Lautaro Martínez, Dembélé and Pickford all resolve, with correct clubs,
  next match and game log.
  - Cold page data takes 1.9–3.9 s, mostly career for well-travelled players.
  - Warm takes about 1 ms.
  - F2 should therefore not block the first paint on career data that isn't
    cached yet.

**Display fix (2026-12-02, before F2).**
- The match page now shows the lineup adjustment the prediction job logged,
  labelled "Logged 21:59 EAT · ESPN lineup".
- It used to recompute the adjustment from the priors, which skipped any
  match with a promoted club (Sunderland, Hull City, Coventry City).
- Found while checking the evening's matches: the job had logged ESPN
  adjustments for every 19:30 and 20:15 UTC match about 30 minutes before
  kickoff.
- **Follow-up (not done):** the hand-written key-player list in
  `lineup_adjustment.py` is out of date. It marks departed players (Salah,
  Eze, Olise, Amad, Delap, Meslier…) as absent, which biases the adjusted
  forecasts. To be fixed as a measured, gated change.

**F2 results (2026-12-02).**

New page and code:
- `/football/player/{espn_id}?league=…&team=…` (`templates/football_player.html`)
  has these sections:
  - header: photo, or the shirt number in club colours; position, club, status
    or injury, nationality, age, date of birth, height;
  - this season, by position;
  - recent form: a chart plus rows linking to our match pages;
  - next match, with our forecast;
  - club in our model: plain-language ranks among the clubs we rate,
    mentioning promoted clubs;
  - discipline;
  - career: a club strip and season tables, national team separate;
  - sources.
- The logic is in `football_player_view.py`; the styles are the shared
  `.pp-*` block in `theme.css`.

Speed:
- Career no longer holds up the first view. When it isn't cached, the page
  shows "Loading career history…" and `static/football_player.js` loads
  `/football/player/{id}/career`, which the server has already started
  fetching.
- First visit to Mbappé (via an old link): page in 3.4 s, career filled in by
  5.6 s. Warm page about 0.5 s.

Old links:
- `/player?name=…&team=…` redirects to the new page when the player is in the
  club's current ESPN squad, and shows the old page otherwise. For example,
  Lewandowski is no longer listed at Barcelona.

TheSportsDB:
- Its public key changed from `3` (now HTTP 403) to `123`. The key is now
  configurable with `THESPORTSDB_KEY`, and names are searched with
  underscores.
- It is used only when the date of birth matches ESPN. It supplies
  Ødegaard's photo and his Vitesse and Heerenveen loans.

Other changes:
- `PREDICTION_JOB_ENABLED=0` lets a second local copy run without logging
  predictions, for audits.
- The "All teams" menu linked Ipswich to the wrong id (610); it now uses 349.

Checks:
- The mobile audit shows 0 overflow and 0 clipped at 360, 390 and 430 px for
  Ødegaard, Raya, Mbappé and Pedri.
- 330 tests pass, 19 of them new.
- The match page has 2 clipped pitch labels now that real lineup names are
  shown. This is the pitch name-overlap issue and is listed for later.

**F3 results (2026-12-02).**

New links:
- **Match page.** Under the pitch, both starting XIs and benches are listed
  with shirt numbers and positions. Every name links to the player's page.
  The lists also give screen readers a text version of the pitch graphic.
  The athlete and team ids come from the ESPN summary we already cache, so
  there are no extra calls. The lineup adjustment still reads the plain name
  lists, unchanged.
- **Team pages for all five leagues** (`team.html`, used by `/team/{id}` and
  `/league-team`): a current ESPN squad, grouped by position, with shirt
  number, flag, age, injury tag and this season's appearances and goals or
  saves. Each name links to the player's page.
  - When the roster isn't cached, the page shows "Loading the current
    squad…" and `/football/squad` fills it in afterwards. This uses the new
    shared `static/deferred.js`, which replaces `football_player.js` and also
    loads the player career section.
  - The old football-data squad list remains as a fallback.

Fixed while checking:
- The "Likelihood (Lineup Adj.)" title was pale grey on white, left over from
  the dark theme. It now uses the league colour.
- ESPN sends substitutions as `{"didSub": false}`, which reads as true. It is
  now parsed correctly, but no on/off markers are shown: the lineup is cached
  once confirmed before kickoff, so substitutions would never appear.
- Team pages never stacked on phones: a fixed `1fr 2fr 1fr` grid. They now
  use `.mobile-stack`. That class now uses `minmax(0, 1fr)` and lets SVGs
  scale, which fixes min-content blowout wherever it is used.

Checks:
- Full 20-page mobile audit plus team, player and match pages: 0 clipped
  everywhere, except 2 pitch name labels on the featured live match (the
  known pitch-label item).
- 337 tests pass, 7 of them new.

Known:
- Team pages themselves take 7–14 s on a cold visit, because of football-data
  calls on its free tier (10 requests a minute). This was already the case
  before F3 and is a separate performance item.

**Pitch labels, wide screens and live status (2026-12-02).**

Pitch graphic:
- Labels show the surname with its particles ("van Dijk", "Mac Allister"),
  up to 13 characters, with the full name as a tooltip.
- A placement pass moves a label above its shirt when it would overlap
  another. Tested with 4-2-3-1 v 4-2-3-1, 4-3-3 v 4-4-2 and 3-5-2 v 5-3-2.
- Names are escaped, and shirts link straight to the ESPN player page.

Match centre (`espn_match_centre.py`, `partials/match_centre.html`):
- Key events (goals, cards, substitutions, half-time and full-time), 13 team
  stats with a split bar, and the latest 40 commentary lines from ESPN's
  match summary.
- Pass accuracy is computed exactly; ESPN rounds it to "0.8".
- Its own cache follows the match: 45 s live, 10 min before kickoff, a day
  after full time. The page refreshes it every 45 s while live (generic
  `data-poll-src` in `static/deferred.js`).

Wide screens (1600 px and up):
- Match and player pages widen to 1600 px instead of 1200.
- The match centre becomes a sticky right-hand column.
- On the player page the side area becomes two columns. A new "Home and
  away" card and an "Every match this season" log (all stat columns,
  collapsible) were added.
- On narrower screens the same sections stack.

Live status fix (explains "a game is live but the model hasn't picked it
up"):
- The match page took live status from football-data (its free tier lags)
  and FotMob (failing since 30 November). Brentford v Arsenal showed "Not
  Started" while ESPN had it at 6'.
- The page now asks ESPN once kickoff has passed, so the live model panel
  switches on.
- The `/live` poll uses ESPN first and FotMob only when ESPN cannot identify
  the match: 0.22 s instead of about 30 s of FotMob retries.

`#page-content` now uses `overflow-x: clip`. With `hidden` it was a scroll
container, which pushed the sticky column 140 px down and stopped it
sticking.

Checks:
- Phone audit of the hub, match pages (three), teams, team, history, NBA,
  about, privacy and two player pages: 0 clipped and 0 overflow at 360, 390
  and 430 px.
- 353 tests pass.

**F4 model built, 2026-12-03. One gate failed, so nothing is written or shown.**
- **Data:** 144,781 shots from 5,852 matches. Trained on 84,272 non-penalty
  shots (2023/24, 2024/25) and tested on 42,044 (2025/26). Penalty rate
  0.795.
- **Gates on 2025/26:**
  - beats a flat conversion rate: **pass** (log loss 0.276 vs 0.329);
  - calibrated deciles within ±0.05: **pass**;
  - match-level agreement with Understat: **pass** (r = 0.88 on 3,676 team
    matches);
  - league xG within 5% of non-penalty goals: **fail**. The Premier League
    is +13% (1,046 vs 926), Serie A +11%, La Liga +6%; Ligue 1 is +3% and
    the Bundesliga −0.4%.
- **Why the totals gate fails:**
  - The goal labels are correct: shot goals plus own goals equal the final
    scores.
  - **Understat's own xG overshoots 2025/26 by the same pattern**: Premier
    League +11%, Serie A +11%, La Liga +15%. 2025/26 was a poor finishing
    season.
  - Conversion has also fallen each year, for example Premier League 11.2%,
    10.8%, 10.2%, then 9.2% so far this season.
  - Read literally, the 5% gate would also fail the professional benchmark.
- **Waiting for the owner:**
  - keep the gate and leave section 8 hidden;
  - or restate the gate as "league totals no further from goals than
    Understat's on the same season" (ours: +13/+6/+11/+3/−0.4%; Understat:
    +11/+15/+11/+7/+5%).
  - This would be a change made after seeing the result, so it is the
    owner's call.

**F4 done, 2026-12-03.** The owner approved restating gate 3 as "no further
from goals than Understat".
- **Gate 3, like for like:** both totals include penalties and are measured
  against final scores. All five leagues pass, and ours is closer to actual
  goals than Understat in each one.
- **v1 withdrawn before going live: coordinate-format bug.** ESPN changed
  its shot coordinates in 2026/27:
  - old format: x is the distance from goal ÷ 52.5 m;
  - new format: 0–100 over the whole pitch.

  This was confirmed against the commentary zones (six-yard box shots
  within 5.7 m and the box edge at 16.4 m in both formats). v1 read the
  old format at double the distance. Train and test were consistent, so
  gates 1–4 passed, but **this season's xG came out about twice actual
  goals**.
- **v2 (`melios-xg-v2`)** converts both formats to metres:
  - held-out log loss 0.2724 (v1 0.2763);
  - Understat r = 0.88;
  - this season's xG per shot within 6% of 2025/26 in every league.
- **New gate 5 (input stability):** each league's current-season xG per
  shot must be within 10% of the test season's. v1 fails it (about +100%).
  - A first version (xG within 15% of goals) also flagged the Premier
    League's real 9.2% conversion this season (362 xG v 302 goals), so
    that comparison is kept as information only.
- **Code:**
  - `football_xg.py`: features shared with the builder, a shot table at
    `v4_web/data/football_xg.sqlite` (git-ignored), and `player_season`;
  - `espn_summary_archive.py`;
  - an app loop every 6 h (`XG_JOB_ENABLED`) that archives the last 4 days'
    finished matches and scores new ones.
- **Shooter ids:** matched for all but 2 of 144,781 shots.
- **Page section 8:**
  - tiles: xG, goals − xG, xG per shot, big chances, xA, penalties;
  - a plain-language verdict;
  - a shot map of the attacking third;
  - a model label linking to the new About section `#xg`.

  Hidden for goalkeepers.

**F5 done, 2026-12-03. The football player page plan is complete.**
- **Phone audit** (`scripts/mobile_audit.py`): 25 pages at 360, 390 and
  430 px. This now includes four player pages (striker, midfielder,
  goalkeeper, La Liga) and a team page with the ESPN squad.
  - 0 overflow, 0 clipped and 0 CSP violations on every page at every
    width. The audit now records CSP reports from the browser console.
- **Tap targets:**
  - player pages: the match table's chevron links are now 36 px, so small
    targets fell from 13–14 to 3–4. The rest are inline text links and the
    footer;
  - team page: each squad link now covers its whole 44 px row, so small
    targets fell from 48–55 to 13–20. The rest are older parts of that page
    (the header strip and the fixtures table) and are left for the team
    page work.
  - The audit measures a stretched link by its row.
- **Text under 12 px** on player pages is the deliberate 11 px uppercase
  labels (table headers, tile labels), unchanged.
- **Timing:**
  - warm player pages 40–60 ms (target under 300 ms); the career fragment
    6 ms;
  - cold first loads 1.1–3.4 s, while ESPN is fetched.
- **Data sources page:** ESPN's wider role, TheSportsDB as backup only, the
  ESPN match summaries behind our xG and the lineup adjustment, and two new
  limitations (no minutes played; xG is a model estimate).
- **Tests:** 401 pass, 1 skipped.
