# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 259.79 | 0.00 | 259.79 | 0.00 | 259.79 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | 65.83 | 123.14 | 188.97 | 4.32 | 190.37 | 69.42 | 27.3 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -187.85 | 221.54 | 33.69 | 21.03 | 31.48 | 228.31 | 89.6 | 1058.3 | 2802.9 | 0.0 | 146.5 |
| ems_lp_pessimistic | -180.41 | 221.95 | 41.54 | 21.03 | 39.33 | 220.46 | 86.5 | 1110.5 | 2854.7 | 0.0 | 146.8 |
| perfect_foresight_lp | -218.29 | 223.13 | 4.85 | 9.70 | 5.08 | 254.71 | 100.0 | 908.9 | 2661.1 | 0.0 | 147.6 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | 33.69 | 31.48 | 228.31 | 89.6 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | 41.54 | 39.33 | 220.46 | 86.5 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
