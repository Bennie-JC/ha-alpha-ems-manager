# Wear scenario matrix

Source: synthetic series, 48 quarters (0.5 day), annualised linearly.
Approximation: PV and load are scaled by one factor per column so the LP replay reaches the cycles-per-year target (within 2 %), then annualised. Generic battery and price constants. A what-if matrix, not a forecast. `n/a`: target not reachable. Rows need not rise smoothly: each column rescales the series and the wear steps with the cycle rate. Of the two newer bases, marginal is the lower and throughput_bound the higher at low cycle rates; they meet at 400 cycles per year. The current basis is the baseline.

## Net return after wear (EUR per year)

| basis \ cycles per year | 100 | 140 | 250 | 311 | 400 |
|---|---|---|---|---|---|
| current | 125.41 | 174.73 | 300.29 | 362.14 | 456.23 |
| marginal | 102.16 | 142.34 | 142.71 | 116.72 | 154.17 |
| throughput_bound | 38.09 | 53.07 | 94.26 | 116.72 | 154.17 |

## Wear (EUR per DC kWh)

| basis \ cycles per year | 100 | 140 | 250 | 311 | 400 |
|---|---|---|---|---|---|
| current | 0.0100 | 0.0100 | 0.0150 | 0.0186 | 0.0240 |
| marginal | 0.0385 | 0.0385 | 0.0932 | 0.1284 | 0.1284 |
| throughput_bound | 0.1284 | 0.1284 | 0.1284 | 0.1284 | 0.1284 |
