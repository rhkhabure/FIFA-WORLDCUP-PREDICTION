# Football hub (home page): redesign plan

Status: **draft for owner approval** (2026-12-03). No code has been changed.

## 1. What the hub is today

| Problem | Detail |
|---|---|
| **Slow when cold: 28 s** | Up to 20 football-data calls per render under a 10-per-minute limit: fixtures and standings for 5 leagues, plus each featured team's form. The keep-warm loop hides this from visitors, but the live app shares the same limit. |
| **Unbalanced league cards** | The Premier League card is three times the size of the others and mostly empty purple. It shows different figures from the other four. |
| **Low-value numbers** | "0 live matches · 1 fixture in view · 96 tracked teams · 5 leagues covered" in large tiles at the top. Each card also has a "final matchday countdown" (5 months away). |
| **Accuracy without context** | "Ligue 1: 77.8% accuracy" from 9 matches, shown with the same weight as 140 Premier League forecasts. There is no comparison with a simple baseline. |
| **"Standings snapshot" is confusing** | Five rows all ranked "1", with no league named. |
| **Today's fixtures** | Only today and finished weekend games. Midweek it shows one match, with a large empty area below it. |
| **League table** | Names cut short ("Manchester …", "Newcastle U…"), goal difference without a sign, no zones. |
| **Little of what the site now knows** | Forecasts for the coming week, how we did, xG, player and team pages: none of it reaches the front page. |

## 2. The new hub, section by section

1. **Today bar.** One line: today's date, number of matches today and live now, and the next kickoff ("Next: Tottenham v Fulham, 23:00 EAT").
2. **Live now** (only while matches are live):
   - score, minute and our live win probability for each match, refreshed every 45 s (same feed as the match page);
   - each links to its match page.
3. **Match of the day.** The biggest fixture in the next 3 days, judged by the two clubs' league positions:
   - crests, positions and last-5 form;
   - our H/D/A bar and expected goals;
   - a link to the full prediction.

   Arrows step through each league's top fixture, as now.
4. **This week's forecasts.**
   - Every fixture in the five leagues for the next 7 days, grouped by day, with our H/D/A bar and the favourite.
   - League filter chips.
   - Two highlights: **closest calls** (no side above 40%) and **strongest favourites**.
5. **How we did.**
   - **Last 7 days:** every result with our pick ✓/✗ and what we gave the actual result.
   - **A summary line**, for example "We called 18 of 31 (58%) this week". This season it is set against a simple baseline (always picking the home side), with the number of matches always shown.
   - **The week's biggest upset:** the lowest-probability result that happened.
6. **League cards: five, equal size.** Each shows:
   - the leader, with their points gap;
   - our season accuracy, with the number of matches;
   - the next matchday's date;
   - our model's top-rated attack;
   - a link to the league dashboard.

   The countdown becomes a short "Season ends 23 May" line.
7. **Across Europe.** From the match archive and our xG, all five leagues together. Every name links to its player or team page.
   - **Top scorers and xG leaders.**
   - **Over- and under-performers:** clubs whose goal difference is furthest from their xG difference.
   - **In form:** the most points from the last 5 matches.
8. **League tables.** Tabs for the five leagues, ESPN standings:
   - full club names (no truncation), signed goal difference, ESPN's own zones and last-5 form;
   - each club links to its new team page.

**Removed:** the four headline tiles and the confusing "standings snapshot".

## 3. Layout

- **Phones:** one column, in the order above. Live now and match of the day come first.
- **Desktop:** 1,280 px.
  - Match of the day beside "This week's forecasts".
  - "How we did" beside the league tables.
  - The league cards in one row of five, or 3 + 2.
  - "Across Europe" as a row of four cards.
- **Wide (1600 px and up):** the league tables become a sticky side rail, as on the team page.
- **Styles:** the page reuses the shared `.pp-*` and `.tp-*` components. The 500 lines of CSS inside `index.html` move into `theme.css` or are removed, so the hub matches the player and team pages.

## 4. Speed

- **ESPN instead of football-data:**
  - fixtures and results from ESPN league scoreboards: 5 calls, cached 2 minutes, or 30 seconds while matches are live;
  - tables from ESPN standings: cached 30 minutes, already used by the team pages;
  - form from the match archive (no calls).
- **Logged predictions** remain the fallback when ESPN is unavailable.
- **Targets:** cold under 2.5 s, warm under 150 ms. The keep-warm loop stays.

## 5. Build steps

| Step | Work |
|---|---|
| **H1** | **Data layer** (`espn_scoreboard.py`, `hub_view.py`): multi-league scoreboard for a date window; this week's fixtures with our forecasts; the last 7 days scored against our picks; season accuracy and baseline per league; match-of-the-day choice; Across Europe aggregates. Tests with captured fixtures. |
| **H2** | **Page rebuild:** new template and layout; today bar, live now (with refresh), match of the day, forecasts, how we did, league cards, tables. Inline CSS removed. |
| **H3** | **Across Europe** cards and wide-screen rail. |
| **H4** | **Checks:** phone audit (360/390/430), CSP, timing cold and warm, a match day and a quiet midweek day, full tests; results recorded here. |

Each step is committed separately. No prediction, logging or monitoring code changes.

## 6. Decisions needed

| # | Question | Recommendation |
|---|---|---|
| D1 | Remove the four headline tiles and the countdown (the countdown becomes a one-line "Season ends" date)? | **Yes** |
| D2 | Match of the day: chosen automatically by the two clubs' league positions, next 3 days? | **Yes**, with arrows for each league's top fixture |
| D3 | Show "How we did" on the front page, misses and the week's biggest upset included? | **Yes.** It is the site's strongest trust signal, and the history page already has the detail |
| D4 | Add a small "NBA tonight" card (number of games, strongest favourite) linking to the basketball side? | **Optional.** I'd add it; it is one card and uses the existing NBA scoreboard |

## 7. Risks

- **Quiet days:** midweek with no matches, "Live now" and "Today" collapse to one line, and the week's forecasts lead instead.
- **ESPN outages:** the logged predictions still list the week's fixtures with our forecasts. The tables show the last cached copy.
- **Small samples:** every accuracy figure shows its number of matches. Leagues with fewer than 20 settled forecasts say "too few matches to judge yet" instead of a percentage.

## 8. Owner decisions (2026-12-03) — these replace parts of sections 2 and 6

- **D1, tiles stay loud and get fuller (maximalism, not minimalism).** The
  bright coloured league cards and the four headline tiles are both kept,
  with more information in each, instead of being removed or toned down.
  - **Headline tiles:**
    - **Live now:** the number of live matches, then each live score and
      minute. With nothing live, the next kickoff and a countdown.
    - **Today:** the number of matches today, the leagues playing, and the
      strongest favourite of the day.
    - **This week:** fixtures in the next 7 days, how many we have forecast,
      and the closest call.
    - **Our season:** overall accuracy and the number of matches, against
      the "always home" baseline.
  - **League cards** keep their colours and sizes, with no empty areas:
    - the leader and their gap;
    - our accuracy (with the number of matches, and "too few to judge" under
      20) and the baseline;
    - the next matchday;
    - the top scorer and the model's top-rated attack;
    - a mini top-3 table;
    - the latest result we called right or wrong;
    - the season countdown, kept as a line rather than the headline.
  - The Premier League card stays large and fills its height with a mini
    top-6 table and the next round's fixtures with our odds.
- **D2: yes.** The match of the day is picked by the two clubs' league
  positions, with arrows for each league's top fixture.
- **D3, replaced: no "How we did" section.** Instead a **results
  highlights** section: the games from the latest round (weekend or
  midweek) across the five leagues, each with the score and whether our
  pre-match pick was right ✓ or wrong ✗. Per-league accuracy lives in the
  league cards.
- **D4: yes.** An "NBA tonight" tile: number of games, tip-off times and the
  strongest favourite, linking to the basketball side.

## 9. Progress

**H1 done** (`espn_scoreboard.py`, `hub_view.py`, 10 tests).
- **ESPN change found:** scoreboards no longer accept date ranges (HTTP 400
  since about 2026-12). They are now read by month (`dates=YYYYMM`) and
  filtered to the window.
- **Same cause, separate bug:** the 6-hourly xG/archive refresh used ranges
  and had been failing silently. It is fixed, and the first run archived 10
  missed matches.

**H2 + H3 done** (`templates/hub.html`, `partials/hub_live.html`,
`.hb-*` styles). The old hub stays as the fallback when ESPN returns
nothing at all.
- **Headline tiles:** five loud gradient tiles:
  - Live now (live scores, or the next kickoff with a countdown);
  - Today (leagues playing and the strongest pick);
  - Next 7 days (count, how many we have forecast, the closest call);
  - Our season (accuracy against the always-home baseline);
  - NBA tonight (games, first tip-off, strongest pick, linking to /nba).
- **League cards:** original colours and sizes, with more on each:
  - accuracy with the number of matches, or "too few to judge" under 20;
  - points against always-home, and the leader's points and gap;
  - mini table, top scorer, best attack in our model, next matchday;
  - latest call ✓/✗ and the season countdown.

  The Premier League card adds the next round with our odds and its latest
  results with our calls.
- **Live now strip:** our live model's probabilities, polled every 45 s via
  `/hub/live`.
- **Match of the day:** each league's biggest fixture in the next 3 days by
  league positions, with arrows to step through them.
- **This week's forecasts:** grouped by day, with league filter chips,
  closest calls and strongest favourites.
- **Results highlights** (replacing "How we did", as the owner chose): the
  latest round by league with ✓/✗, the score of right calls, and the
  biggest upset.
- **Across Europe:** top scorers, xG leaders, results v performance, in
  form.
- **League tables:** full names, signed goal difference, ESPN zones and
  last-5 form. At 1600 px and up they become a side rail.

**H4 checks, 2026-12-03:**
- **Speed:**
  - cold 2.9 s (was 28 s);
  - warm 0.14–0.15 s. This was 0.34 s until three fixes: `team_score`
    memoised, Across Europe computed once, best attack cached;
  - `/hub/live` takes 24 ms.
- **Phone audit** at 360/390/430: 0 overflow, 0 clipped, 0 CSP violations,
  1–3 tap targets under 24 px (footer).
- **Tests:** 434 pass, 1 skipped.
