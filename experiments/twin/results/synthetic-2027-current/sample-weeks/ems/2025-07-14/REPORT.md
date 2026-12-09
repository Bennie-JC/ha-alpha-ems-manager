# Backtest summary (nl-real, scenario 2027, 2025-07-14 to 2025-07-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | -4.35 | 0.00 | -4.35 | 0.00 | -4.35 | 0.00 | n/a | 20.0 | 127.6 | 0.0 | 0.0 |
| ems_lp | -10.03 | 2.74 | -7.28 | 19.25 | -9.11 | 4.76 | n/a | 5.5 | 87.8 | 0.0 | 3.2 |
| ems_lp_pessimistic | -9.82 | 2.76 | -7.06 | 19.25 | -8.89 | 4.54 | n/a | 6.2 | 88.4 | 0.0 | 3.2 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -7.28 | -9.11 | 4.76 | n/a |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -7.06 | -8.89 | 4.54 | n/a |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 20.04 | 5.13 | 0.00 | 127.58 | 9.49 | 0.00 | 0.00 | 0.00 | 0.00 | -4.35 | 0.00 |
| ems_lp | 5.54 | 0.77 | 4.37 | 87.83 | 10.79 | 17.31 | 3.43 | 2.74 | -1.83 | -9.11 | 4.76 |
| ems_lp_pessimistic | 6.18 | 0.85 | 4.29 | 88.41 | 10.67 | 17.36 | 3.44 | 2.76 | -1.83 | -8.89 | 4.54 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| ems_lp | 4.90 | 77.06 | 22.96 | 40.47 | 0.00 |
| ems_lp_pessimistic | 5.54 | 76.85 | 22.96 | 40.85 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | summer |
|---|---:|
| no_battery | 0.00 |
| ems_lp | 4.76 |
| ems_lp_pessimistic | 4.54 |

Net savings vs no_battery € per month:

| Strategy | 2025-07 |
|---|---:|
| no_battery | 0.00 |
| ems_lp | 4.76 |
| ems_lp_pessimistic | 4.54 |
