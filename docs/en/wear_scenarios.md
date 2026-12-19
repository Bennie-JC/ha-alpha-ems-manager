# Wear scenario matrix

Source: synthetic series, 48 quarters (0.5 day), annualised linearly.
Approximation: PV and load are scaled by one factor per column so the LP replay reaches the cycles-per-year target (within 2 %), then annualised. Generic battery and price constants: 8 kWh, 4800 EUR, 10 % residual, rated life 3110 cycles (equal to the warranted throughput), calendar life and floors at their defaults. A what-if matrix, not a forecast. `n/a`: target not reachable. Rows need not rise smoothly: each column rescales the series and the wear steps with the cycle rate. At low cycle rates marginal is the lowest wear and throughput_bound the highest; marginal meets throughput_bound at 400 cycles per year.

## Net return after wear (EUR per year)

| basis \ cycles per year | 100 | 140 | 250 | 311 | 400 |
|---|---|---|---|---|---|
| current | 83.09 | 87.65 | 94.26 | 116.72 | 154.17 |
| marginal | 102.16 | 142.34 | 142.71 | 116.72 | 154.17 |
| throughput_bound | 38.09 | 53.07 | 94.26 | 116.72 | 154.17 |

## Wear (EUR per DC kWh)

| basis \ cycles per year | 100 | 140 | 250 | 311 | 400 |
|---|---|---|---|---|---|
| current | 0.0619 | 0.0867 | 0.1284 | 0.1284 | 0.1284 |
| marginal | 0.0385 | 0.0385 | 0.0932 | 0.1284 | 0.1284 |
| throughput_bound | 0.1284 | 0.1284 | 0.1284 | 0.1284 | 0.1284 |
