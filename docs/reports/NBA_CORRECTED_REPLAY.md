# NBA corrected replay (option B)

Generated 2026-12-05 12:50.

Until 2026-12-03 the NBA.com date-scoreboard parser swapped home and away, so this season's pre-game forecasts gave the +100 Elo home advantage to the away team. The logged forecasts are unchanged. This replay recomputes each one with the correct sides, by inverting the Elo formula (exact for the Elo-only model; checked on 21 games that saved their Elo inputs, max error 0.08 Elo points).

Games replayed: 154. Skipped: {'sides already correct': 6}.

| | Games | Picks right | Brier | Log loss | 70%+ favourites: said / won |
|---|---|---|---|---|---|
| As logged (swapped) | 153 | 52.3% | 0.3024 | 0.8339 | 81.1% / 53.5% (86) |
| Corrected replay | 153 | 56.2% | 0.259 | 0.7278 | 81.4% / 63.6% (66) |

Calibration of the favourite (said → won):

- **As logged:** 50–60%: 55.4% → 60.0% (25); 60–70%: 64.4% → 45.2% (42); 70–80%: 74.8% → 47.1% (34); 80–90%: 84.4% → 58.7% (46); 90–100%: 92.5% → 50.0% (6)
- **Corrected replay:** 50–60%: 54.9% → 51.0% (49); 60–70%: 65.0% → 50.0% (38); 70–80%: 74.3% → 59.3% (27); 80–90%: 83.8% → 65.5% (29); 90–100%: 93.4% → 70.0% (10)

The replay is an evaluation of what the model would have said with the right sides, not a forecast made before the games; it is labelled as such wherever it is shown.
