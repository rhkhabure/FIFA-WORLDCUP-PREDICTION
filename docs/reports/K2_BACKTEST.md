# K2 backtest: lineup absences and forecast quality

Generated 2026-12-03 07:55. Matches with enough history: 5195 (train 2937, test 1708 = 2025/26, current season 550).

Caveat on B: the hand-written table was written in 2025/26, knowing which players mattered by then, so B's scores on earlier seasons are flattered by hindsight. B only covers the Premier League; elsewhere it equals A.

## Fitted coefficients (training seasons)

- Missing attacking share: **-0.183** (expected goals × e^(coef × share); a regular with 30% of the attack missing changes goals by -5.4%)
- Regular goalkeeper missing: **+0.037** (opponent goals × 1.038)
- Share of regular defenders missing: **+0.098** (all missing: opponent goals × 1.103)

## Test season: 1708 matches

| Version | Log loss | Brier | Accuracy |
|---|---|---|---|
| A · no adjustment | 1.0333 | 0.6147 | 49.2% |
| B · hand-written table, K1 rules (PL only) | 1.0376 | 0.6171 | 48.7% |
| C · data-driven absences | 1.0322 | 0.6141 | 48.9% |

C − A log loss per match: -0.0011 (95% interval -0.0031 to +0.0010; negative = better)

C − B log loss per match: -0.0053 (95% interval -0.0095 to -0.0013; negative = better)

B − A log loss per match: +0.0043 (95% interval +0.0006 to +0.0081; negative = better)

Per league (log loss A / B / C):

- pl: 370 matches · 1.0450 / 1.0647 / 1.0441
- laliga: 367 matches · 1.0338 / 1.0338 / 1.0298
- bundesliga: 301 matches · 1.0271 / 1.0271 / 1.0286
- seriea: 370 matches · 1.0298 / 1.0298 / 1.0292
- ligue1: 300 matches · 1.0287 / 1.0287 / 1.0279

Calibration of C (forecast vs observed frequency, 5 bins):

- forecast 15.0% → happened 18.7% (1025 outcomes)
- forecast 27.8% → happened 28.0% (1025 outcomes)
- forecast 33.6% → happened 27.6% (1025 outcomes)
- forecast 38.0% → happened 35.8% (1025 outcomes)
- forecast 52.3% → happened 56.5% (1024 outcomes)

Matches with notable absences (combined missing share > 0.25): 1085 · log loss A 1.0208 / B 1.0262 / C 1.0197

## Current season (also unseen): 550 matches

| Version | Log loss | Brier | Accuracy |
|---|---|---|---|
| A · no adjustment | 1.0117 | 0.6039 | 49.8% |
| B · hand-written table, K1 rules (PL only) | 1.0166 | 0.6063 | 50.0% |
| C · data-driven absences | 1.0114 | 0.6034 | 50.0% |

C − A log loss per match: -0.0003 (95% interval -0.0043 to +0.0039; negative = better)

C − B log loss per match: -0.0051 (95% interval -0.0128 to +0.0025; negative = better)

B − A log loss per match: +0.0049 (95% interval -0.0019 to +0.0119; negative = better)

Per league (log loss A / B / C):

- pl: 112 matches · 1.0414 / 1.0652 / 1.0373
- laliga: 125 matches · 1.0227 / 1.0227 / 1.0260
- bundesliga: 85 matches · 1.0011 / 1.0011 / 0.9982
- seriea: 130 matches · 0.9596 / 0.9596 / 0.9586
- ligue1: 98 matches · 1.0420 / 1.0420 / 1.0448

Calibration of C (forecast vs observed frequency, 5 bins):

- forecast 15.5% → happened 20.0% (330 outcomes)
- forecast 27.7% → happened 24.5% (330 outcomes)
- forecast 33.2% → happened 26.4% (330 outcomes)
- forecast 37.8% → happened 37.3% (330 outcomes)
- forecast 52.5% → happened 58.5% (330 outcomes)

Matches with notable absences (combined missing share > 0.25): 310 · log loss A 0.9876 / B 0.9930 / C 0.9884

