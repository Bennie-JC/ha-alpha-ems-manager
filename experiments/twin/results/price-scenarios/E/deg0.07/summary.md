# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 153.88 | 0.00 | 153.88 | 0.00 | 153.88 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | -23.63 | 123.14 | 99.51 | 4.32 | 101.28 | 52.59 | 23.1 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -263.45 | 217.85 | -45.59 | 11.49 | -45.78 | 199.66 | 87.9 | 994.1 | 2755.2 | 0.0 | 144.1 |
| ems_lp_pessimistic | -255.86 | 218.67 | -37.19 | 11.22 | -37.31 | 191.18 | 84.2 | 1037.1 | 2797.2 | 0.0 | 144.6 |
| perfect_foresight_lp | -290.85 | 217.22 | -73.63 | 9.70 | -73.33 | 227.21 | 100.0 | 872.8 | 2635.3 | 0.0 | 143.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -45.59 | -45.78 | 199.66 | 87.9 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -37.19 | -37.31 | 191.18 | 84.2 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
