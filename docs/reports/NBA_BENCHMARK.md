# NBA benchmark: us vs ESPN vs the market (private)

Generated 2026-12-03 19:09. Not shown on the site (owner decision D2).

Settled games with all three numbers: 127 (ESPN source: {'backfill-first-play': 127}). 'first-play' means ESPN's projection was no longer available and the first point of its in-game line was used instead.

## Pre-game

| | Games | Picks right | Brier (lower is better) | Log loss |
|---|---|---|---|---|
| Us (official logged pick) | 127 | 49.6% | 0.3172 | 0.8694 |
| Us (corrected replay where the sides were swapped) | 127 | 54.3% | 0.2659 | 0.7425 |
| ESPN | 127 | 63.8% | 0.2209 | 0.6322 |
| Market (closing line) | 127 | 63.0% | 0.2186 | 0.6252 |

Calibration of the favourite (said → won):

- **Us (official logged pick):** 50–60%: said 55% → won 57% (21); 60–70%: said 65% → won 46% (37); 70–80%: said 75% → won 41% (27); 80–90%: said 84% → won 56% (36); 90–100%: said 93% → won 50% (6)
- **Us (corrected replay where the sides were swapped):** 50–60%: said 55% → won 51% (41); 60–70%: said 65% → won 47% (34); 70–80%: said 74% → won 59% (22); 80–90%: said 84% → won 62% (24); 90–100%: said 93% → won 67% (6)
- **ESPN:** 50–60%: said 56% → won 50% (36); 60–70%: said 65% → won 59% (32); 70–80%: said 75% → won 68% (38); 80–90%: said 86% → won 89% (18); 90–100%: said 91% → won 67% (3)
- **Market (closing line):** 50–60%: said 56% → won 46% (35); 60–70%: said 65% → won 67% (45); 70–80%: said 75% → won 67% (30); 80–90%: said 85% → won 81% (16); 90–100%: said 91% → won 100% (1)

## In-game (live model)

Last 20 finished games; Brier score averaged over every play ESPN rates. Our curve is rebuilt after the game with today's team ratings and the correct sides, so it is a replay, not what the page showed live (which, before 3 December, had home and away swapped).

| Period | Plays | Us | ESPN |
|---|---|---|---|
| Q1 | 2278 | 0.3074 | 0.3081 |
| Q2 | 2556 | 0.3232 | 0.3294 |
| Q3 | 2377 | 0.2664 | 0.2569 |
| Q4 | 2577 | 0.0922 | 0.0848 |
| **All** | 9788 | **0.2449** | **0.2424** |
