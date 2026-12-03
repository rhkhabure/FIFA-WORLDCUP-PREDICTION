# NBA corrected replay (option B)

Generated 2026-12-03 16:21.

Until 2026-12-03 the NBA.com date-scoreboard parser swapped home and away, so this season's pre-game forecasts gave the +100 Elo home advantage to the away team. The logged forecasts are unchanged. This replay recomputes each one with the correct sides, by inverting the Elo formula (exact for the Elo-only model; checked on 15 games that saved their Elo inputs, max error 0.08 Elo points).

Games replayed: 154. Skipped: none.

| | Games | Picks right | Brier | Log loss | 70%+ favourites: said / won |
|---|---|---|---|---|---|
| As logged (swapped) | 127 | 49.6% | 0.3172 | 0.8694 | 81.4% / 49.3% (69) |
| Corrected replay | 127 | 54.3% | 0.2659 | 0.7425 | 80.8% / 61.5% (52) |

Calibration of the favourite (said → won):

- **As logged:** 50–60%: 55.2% → 57.1% (21); 60–70%: 64.6% → 45.9% (37); 70–80%: 74.9% → 40.7% (27); 80–90%: 84.4% → 55.6% (36); 90–100%: 92.5% → 50.0% (6)
- **Corrected replay:** 50–60%: 55.1% → 51.2% (41); 60–70%: 64.9% → 47.1% (34); 70–80%: 74.3% → 59.1% (22); 80–90%: 83.6% → 62.5% (24); 90–100%: 93.4% → 66.7% (6)

The replay is an evaluation of what the model would have said with the right sides, not a forecast made before the games; it is labelled as such wherever it is shown.
