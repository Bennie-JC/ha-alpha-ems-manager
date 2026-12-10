# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 259.79 | 0.00 | 259.79 | 0.00 | 259.79 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | 65.83 | 17.59 | 83.42 | 4.32 | 84.82 | 174.98 | 36.6 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -243.93 | 43.19 | -200.74 | 4.32 | -199.34 | 459.14 | 95.9 | 1274.9 | 2886.0 | 0.0 | 200.0 |
| ems_lp_pessimistic | -235.46 | 43.30 | -192.16 | 4.32 | -190.76 | 450.55 | 94.1 | 1355.7 | 2965.9 | 0.0 | 200.5 |
| perfect_foresight_lp | -262.14 | 43.26 | -218.88 | 10.74 | -218.86 | 478.66 | 100.0 | 1163.6 | 2767.1 | 0.0 | 200.3 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -200.74 | -199.34 | 459.14 | 95.9 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -192.16 | -190.76 | 450.55 | 94.1 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
