# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 141.35 | 0.00 | 141.35 | 0.00 | 141.35 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | -7.58 | 17.59 | 10.02 | 4.32 | 11.41 | 129.93 | 50.1 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -135.16 | 36.71 | -98.45 | 4.32 | -97.05 | 238.40 | 91.8 | 811.1 | 2501.5 | 0.0 | 169.9 |
| ems_lp_pessimistic | -127.71 | 36.93 | -90.78 | 4.32 | -89.38 | 230.73 | 88.9 | 861.7 | 2549.2 | 0.0 | 171.0 |
| perfect_foresight_lp | -155.36 | 37.06 | -118.30 | 10.45 | -118.22 | 259.57 | 100.0 | 765.4 | 2445.4 | 0.0 | 171.6 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -98.45 | -97.05 | 238.40 | 91.8 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -90.78 | -89.38 | 230.73 | 88.9 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
