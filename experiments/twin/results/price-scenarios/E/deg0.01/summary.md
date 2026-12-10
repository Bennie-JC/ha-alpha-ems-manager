# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 153.88 | 0.00 | 153.88 | 0.00 | 153.88 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | -23.63 | 17.59 | -6.04 | 4.32 | -4.27 | 158.15 | 35.8 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -306.84 | 41.00 | -265.84 | 4.32 | -264.07 | 417.95 | 94.5 | 1107.8 | 2746.7 | 0.0 | 189.8 |
| ems_lp_pessimistic | -298.57 | 41.12 | -257.45 | 4.32 | -255.68 | 409.55 | 92.6 | 1166.7 | 2804.2 | 0.0 | 190.4 |
| perfect_foresight_lp | -329.73 | 41.44 | -288.29 | 10.74 | -288.27 | 442.15 | 100.0 | 1015.0 | 2641.6 | 0.0 | 191.9 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -265.84 | -264.07 | 417.95 | 94.5 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -257.45 | -255.68 | 409.55 | 92.6 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
