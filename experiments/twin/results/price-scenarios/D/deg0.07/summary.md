# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 426.44 | 0.00 | 426.44 | 0.00 | 426.44 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | 194.84 | 123.14 | 317.98 | 4.32 | 319.32 | 107.12 | 22.7 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -312.55 | 282.01 | -30.54 | 21.03 | -32.65 | 459.09 | 97.1 | 2429.8 | 4069.3 | 0.0 | 186.5 |
| ems_lp_pessimistic | -309.05 | 282.19 | -26.86 | 21.03 | -28.97 | 455.41 | 96.3 | 2465.1 | 4104.5 | 0.0 | 186.6 |
| perfect_foresight_lp | -330.03 | 283.54 | -46.49 | 9.70 | -46.26 | 472.70 | 100.0 | 2295.2 | 3941.9 | 0.0 | 187.5 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -30.54 | -32.65 | 459.09 | 97.1 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -26.86 | -28.97 | 455.41 | 96.3 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
