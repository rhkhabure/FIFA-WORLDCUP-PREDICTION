# Team map: full rework plan

Status: **draft for owner approval** (2026-12-03). No code has been changed.

## 1. What the map is today

| League | Implementation | Problems |
|---|---|---|
| Premier League (`/teams`, `teams.html`, 508 lines) | Canvas "territory" map: club areas, crest tiles, a hand-drawn England outline | **Ipswich's area is tiled with Galatasaray's crest.** London's 8 clubs overlap (Arsenal, Brentford, Fulham and Chelsea labels collide). The outline is approximate. It shows no data beyond the club. |
| La Liga (`/teams/laliga`, 533 lines) | A separate Spain map with zoom tiers | Different code and look. Clubs hard-coded with abbreviations. |
| Serie A (`/teams/seriea`, 151 lines) | Stadium pins plus an A–Z directory | A third design. Club list and crests from football-data. |
| Bundesliga | **No map** (the nav link is hidden) | — |
| Ligue 1 | **The nav link opens the Premier League map** | — |

The three working maps share no code, and none of them says anything about the clubs: position, form, our forecasts. The site now has all of that.

## 2. The idea: one "league map" for all five leagues

One template and one data pipeline. Each league gets its real country outline, its clubs' stadiums and live data. The look stays loud (territories in club colours, crests, glow), but every pixel means something.

### 2.1 The map itself
- **Real outlines** of England, Spain, Germany, Italy and France from Natural Earth (public domain). Simplified to a few KB and drawn as SVG instead of canvas: sharp at any zoom, clickable, and readable by screen readers.
- **Club territories.** Each club gets the area of the country nearest its stadium (the current Premier League idea, kept because it is striking), filled in the club colour with its crest at the stadium.
  - Computed on the server and clipped to the coastline.
  - The correct crest every time, from ESPN by club id. This fixes the Galatasaray-in-Ipswich bug.
- **City insets for crowded cities:** London (8 clubs), Madrid (4), Milan, Rome, Turin, Genoa, Seville, Barcelona and others are shown as enlarged callouts, so no crests overlap.
- **Zoom and pan** on desktop and touch, plus a "fit" button.

### 2.2 Lenses: one map, many stories
A row of loud lens buttons recolours the same map:

| Lens | What the territories show |
|---|---|
| **Clubs** (default) | Club colours and crests |
| **Table** | League position as heat (champions-league green to relegation red), with each club's points |
| **Form** | Points from the last 5 matches, with a W/D/L strip on each crest |
| **Our model** | Attack and defence ranks from our Dixon–Coles model |
| **Luck** | Goal difference minus xG difference: who is over- and under-performing |
| **This round** | **Fixture arcs**: a curved line from each away stadium to the home stadium for the next matchday, its thickness and colour showing our win probability, labelled with kickoff (EAT) and our pick. Travel distance on hover. |

"This round" is the part that should make the page stand out: a whole matchday drawn across the country, with our forecasts on the lines.

### 2.3 Club panel
Hovering (desktop) or tapping (phone) a club opens a side panel:
- crest, position and points, last-5 form;
- next match with our forecast;
- top scorer and season xG for and against;
- the stadium and city;
- a link to the new team page.

### 2.4 Under the map: the club wall
Every club as a bold colour card in table order. Each card has the crest, position, form, next fixture and our forecast, and links to its team page. On phones this is the main view, with the map above it.

### 2.5 Fun facts strip
- Longest away trip of the round.
- Most clubs within 50 km (the "derby capital").
- Northernmost and southernmost clubs.
- The biggest gap between neighbours in the table.

## 3. Data
- **Clubs, crests, colours, positions, form, fixtures:** ESPN, already cached by the team pages and the hub.
- **Our forecasts:** the prediction log, as on the hub.
- **xG and luck:** the match archive (`team_season`).
- **Model ranks:** the priors.
- **Stadium coordinates:**
  - Premier League, La Liga and Serie A already have tables (`club_locations.py`).
  - Bundesliga and Ligue 1 need adding. I propose a one-off script that looks up each club's home ground on **Wikidata** (CC0) and writes the coordinates into `club_locations.py` for review.
  - Promoted clubs then need one new row, which the script can also fill.
- **Country outlines:** Natural Earth 1:50m (public domain), simplified once by a script into `static/maps/{country}.json`.

## 4. Routes and code
- **One route,** `/teams/{league}`, for all five leagues. `/teams` stays as the Premier League page (old links keep working), and the nav links point to the right league, Bundesliga and Ligue 1 included.
- **Templates:** one template, `teams_map.html`, replacing `teams.html`, `teams_laliga.html` and `teams_seriea.html`.
- **Server-side geometry:** projection, territories (half-plane clipping, no new libraries) and arc paths in `league_map.py`. A little JavaScript for lenses, zoom and the panel. Data is passed as JSON in the page; no extra API calls.
- **Speed:** built from caches the hub and team pages already fill. Target under 300 ms warm.

## 5. Build steps

| Step | Work |
|---|---|
| M1 | **Data:** Natural Earth outlines (simplified), Wikidata stadium lookup for Bundesliga and Ligue 1 (reviewed), `league_map.py` (projection, territories, insets, arcs). Tests. |
| M2 | **Map page:** one template, Clubs/Table/Form lenses, club panel, club wall, routes and nav for all five leagues. Old templates removed. |
| M3 | **Story lenses:** Our model, Luck, This round (fixture arcs), fun facts. |
| M4 | **Checks:** phone audit, keyboard and screen-reader pass (each territory is a link with a label), CSP, timing, tests. |

## 6. Decisions needed

| # | Question | Recommendation |
|---|---|---|
| D1 | Keep the territory look (club-coloured areas) as the base, rather than plain pins? | **Yes.** It is the most striking part of what exists, and it suits the maximalist style |
| D2 | Which lenses? Clubs, Table, Form, Our model, Luck, This round | **All six.** "This round" (fixture arcs) is the headline feature |
| D3 | Stadium coordinates for Bundesliga and Ligue 1 from Wikidata through a one-off reviewed script? | **Yes.** Accurate and repeatable when clubs are promoted |
| D4 | Retire the three old map templates once the new one covers all five leagues? | **Yes.** One design to maintain |

## 7. Risks
- **Small screens:** a country map is hard to use at 360 px. The club wall is the main view there, and the map is a tap-to-explore extra.
- **Territories are illustrative:** nearest-stadium areas are not fan bases. The page says so in one line.
- **Coordinates:** a wrong Wikidata match would put a club in the wrong place, so the script's output is reviewed before it is committed.

## 8. Owner decisions (2026-12-03), replacing parts of section 2

- **D1, no territories.** Some clubs are only 2–4 km apart, so their areas
  can't be seen without zooming. Clubs are shown as crests at their
  stadiums, and crowded cities become clusters that open into city insets
  (as in the La Liga map).
- **D2: yes, all six lenses.** On the crest markers:
  - Clubs: club colours.
  - Table: position heat ring and points.
  - Form: W/D/L strip.
  - Our model: attack and defence ranks.
  - Luck: over/under xG badge.
  - This round: fixture arcs with our forecast.
- **D3: yes, coordinates from Wikipedia/Wikidata,** using the club's home
  stadium. Fetched by a one-off script and reviewed before committing.
- **D4: yes, retire `teams.html`, `teams_laliga.html` and
  `teams_seriea.html`** once the new map covers all five leagues.

## 9. Progress (2026-12-03)

**M1–M3 built. One template for all five leagues; old maps retired.**
- **Outlines:** Natural Earth 1:50m map units (`scripts/build_map_outlines.py`),
  5–9 KB per country in `v4_web/football/maps/`. France keeps its mainland
  and Corsica only.
- **Stadiums:** `scripts/build_club_locations_wikipedia.py` reads each club's
  infobox ground and the stadium article's coordinates and location.
  - Wikidata's query service was rate-limited to 1 request a minute during
    an outage, so Wikipedia is used directly. The owner named either source.
  - All 96 clubs are resolved and each was reviewed by hand. Six wrong
    search matches were fixed with named overrides (Inter, VfB Stuttgart,
    Athletic, Hamburg, Cologne, Elversberg); 29 city names were corrected.
  - One coordinate (Parc des Princes) was entered by hand: its article has
    none that can be read automatically.
- **Geometry** (`league_map.py`):
  - each country is fitted into a 1000 × 1000 box, so crests are the same
    size everywhere;
  - clubs whose crests would touch fan out in a ring with leader lines (the
    London 6, Madrid 3, Manchester, Milan, Rome, Turin);
  - a relaxation pass separates neighbouring towns. A test checks that no
    two crests overlap in any league.
- **Lenses:** all six, done with CSS variables, so a lens switch needs no
  reload:
  - Clubs, Table (position heat), Form (last 5), Our model (attack and
    defence ranks), Luck (goal difference − xG difference);
  - This round: fixture arcs coloured by our pick, thickness by confidence,
    with travel distance.
- **Also built:**
  - club panel on hover or tap;
  - fun-facts strip (longest trip, football capital, closest neighbours,
    furthest apart, riding their luck);
  - club wall in table order.
- **Routes:** `/teams/{league}` for all five, with `/teams` as the Premier
  League map. The nav now links Bundesliga and Ligue 1, which had no map or
  the wrong one.
- **Retired:** `teams.html`, `teams_laliga.html`, `teams_seriea.html` and the
  `PL_CLUBS` / `LALIGA_CLUBS` tables.

**Checks:**
- **Speed:** warm 40–85 ms.
- **Phone audit:** 0 overflow, 0 clipped, 0 CSP violations. On phones the
  crests themselves are small tap targets; the club wall underneath is the
  phone view.
- **Tests:** 439 pass, 1 skipped.
