# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 426.44 | 0.00 | 426.44 | 0.00 | 426.44 | 0.00 | 0.0 | 2017.1 | 4559.1 | 0.0 | 0.0 |
| self_consumption | 194.84 | 17.59 | 212.43 | 4.32 | 213.77 | 212.67 | 28.8 | 640.1 | 2563.6 | 0.0 | 81.4 |
| ems_lp | -349.95 | 47.98 | -301.97 | 4.32 | -300.63 | 727.07 | 98.5 | 2772.0 | 4327.1 | 0.0 | 222.1 |
| ems_lp_pessimistic | -345.89 | 48.18 | -297.71 | 4.32 | -296.38 | 722.81 | 98.0 | 2811.9 | 4364.8 | 0.0 | 223.1 |
| perfect_foresight_lp | -359.64 | 48.09 | -311.55 | 10.74 | -311.54 | 737.97 | 100.0 | 2717.2 | 4263.2 | 0.0 | 222.6 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -301.97 | -300.63 | 727.07 | 98.5 |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -297.71 | -296.38 | 722.81 | 98.0 |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.
