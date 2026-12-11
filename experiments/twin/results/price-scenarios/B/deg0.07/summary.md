# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 141.35 | 0.00 | 141.35 | 0.00 | 141.35 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | -7.58 | 123.14 | 115.57 | 4.32 | 116.97 | 24.38 | 27.9 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -59.37 | 136.39 | 77.02 | 21.59 | 74.69 | 66.66 | 76.3 | 891.0 | 2783.6 | 0.0 | 90.2 |
| ems_lp_pessimistic | -53.01 | 134.39 | 81.39 | 21.59 | 79.06 | 62.29 | 71.3 | 926.3 | 2823.3 | 0.0 | 88.9 |
| perfect_foresight_lp | -90.73 | 144.59 | 53.86 | 10.45 | 53.94 | 87.41 | 100.0 | 779.2 | 2666.2 | 0.0 | 95.6 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | 77.02 | 74.69 | 66.66 | 76.3 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | 81.39 | 79.06 | 62.29 | 71.3 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
