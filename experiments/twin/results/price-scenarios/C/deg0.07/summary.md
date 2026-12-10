# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 378.24 | 0.00 | 378.24 | 0.00 | 378.24 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | 139.23 | 123.14 | 262.38 | 4.32 | 263.77 | 114.47 | 23.8 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -352.45 | 280.26 | -72.20 | 14.71 | -73.04 | 451.28 | 93.7 | 1689.6 | 3340.0 | 0.0 | 185.4 |
| ems_lp_pessimistic | -347.26 | 281.17 | -66.08 | 13.80 | -66.73 | 444.98 | 92.3 | 1748.1 | 3398.0 | 0.0 | 186.0 |
| perfect_foresight_lp | -387.20 | 283.34 | -103.86 | 9.74 | -103.63 | 481.88 | 100.0 | 1559.2 | 3207.5 | 0.0 | 187.4 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -72.20 | -73.04 | 451.28 | 93.7 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -66.08 | -66.73 | 444.98 | 92.3 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
