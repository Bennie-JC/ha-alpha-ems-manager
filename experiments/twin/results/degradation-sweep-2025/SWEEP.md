# Degradation sweep (nl-real 2025, scenario 2027)

Planning cost A in EUR per kWh discharged (DC). Net savings are SoC-adjusted vs `no_battery`, evaluated at the same cost A. `mpc_lp` uses the issue-forecast model (estimate); `perfect_foresight_lp` is a near-upper-bound (simplified LP, re-simulated).

## mpc_lp

| A €/kWh | Cycles/yr | Net savings € | Savings before degradation € | Degradation € |
|---:|---:|---:|---:|---:|
| 0.00 | 211.0 | 504.96 | 504.96 | 0.00 |
| 0.01 | 200.2 | 460.46 | 503.69 | 43.23 |
| 0.02 | 191.6 | 418.00 | 500.76 | 82.76 |
| 0.03 | 182.4 | 376.65 | 494.85 | 118.21 |
| 0.04 | 174.4 | 336.73 | 487.45 | 150.72 |
| 0.05 | 164.7 | 298.70 | 476.57 | 177.87 |
| 0.07 | 147.0 | 229.23 | 451.42 | 222.19 |
| 0.10 | 122.2 | 140.97 | 404.90 | 263.93 |

Net savings € when planned with A (rows) and evaluated at the true cost B (columns), `mpc_lp`:

| A \ B | 0.00 | 0.02 | 0.04 | 0.07 |
|---|---:|---:|---:|---:|
| 0.00 | 504.96 | 413.80 | 322.65 | 185.91 |
| 0.02 | 500.76 | 418.00 | 335.24 | 211.10 |
| 0.04 | 487.45 | 412.09 | 336.73 | 223.69 |
| 0.07 | 451.42 | 387.94 | 324.45 | 229.23 |

## perfect_foresight_lp

| A €/kWh | Cycles/yr | Net savings € | Savings before degradation € | Degradation € |
|---:|---:|---:|---:|---:|
| 0.00 | 212.1 | 522.91 | 522.91 | 0.00 |
| 0.01 | 200.3 | 479.56 | 522.83 | 43.27 |
| 0.02 | 191.8 | 437.47 | 520.33 | 82.86 |
| 0.03 | 182.7 | 397.22 | 515.64 | 118.42 |
| 0.04 | 173.7 | 358.93 | 509.02 | 150.09 |
| 0.05 | 164.6 | 322.18 | 499.93 | 177.75 |
| 0.07 | 147.9 | 255.31 | 479.01 | 223.70 |
| 0.10 | 125.2 | 167.15 | 437.51 | 270.36 |

Net savings € when planned with A (rows) and evaluated at the true cost B (columns), `perfect_foresight_lp`:

| A \ B | 0.00 | 0.02 | 0.04 | 0.07 |
|---|---:|---:|---:|---:|
| 0.00 | 522.91 | 431.26 | 339.62 | 202.15 |
| 0.02 | 520.33 | 437.47 | 354.61 | 230.32 |
| 0.04 | 509.02 | 433.98 | 358.93 | 246.37 |
| 0.07 | 479.01 | 415.09 | 351.18 | 255.31 |
