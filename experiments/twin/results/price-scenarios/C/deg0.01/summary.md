# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 378.24 | 0.00 | 378.24 | 0.00 | 378.24 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | 139.23 | 17.59 | 156.82 | 4.32 | 158.22 | 220.02 | 29.1 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -406.89 | 51.22 | -355.67 | 4.32 | -354.27 | 732.52 | 96.8 | 2272.9 | 3786.7 | 0.0 | 237.1 |
| ems_lp_pessimistic | -399.50 | 51.46 | -348.04 | 4.32 | -346.64 | 724.88 | 95.8 | 2364.7 | 3876.1 | 0.0 | 238.3 |
| perfect_foresight_lp | -429.70 | 51.19 | -378.51 | 10.66 | -378.48 | 756.72 | 100.0 | 2133.8 | 3640.8 | 0.0 | 237.0 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -355.67 | -354.27 | 732.52 | 96.8 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -348.04 | -346.64 | 724.88 | 95.8 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
