# Backtest summary (nl-real, scenario 2027, 2025-10-13 to 2025-10-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 7.20 | 0.00 | 7.20 | 0.00 | 7.20 | 0.00 | n/a | 42.2 | 51.8 | 0.0 | 0.0 |
| ems_lp | -0.45 | 2.39 | 1.94 | 18.50 | 0.09 | 7.12 | n/a | 40.3 | 26.7 | 0.0 | 2.8 |
| ems_lp_pessimistic | -0.30 | 2.51 | 2.21 | 18.50 | 0.36 | 6.85 | n/a | 43.8 | 29.8 | 0.0 | 2.9 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | 1.94 | 0.09 | 7.12 | n/a |
| ems_lp_pessimistic | pessimistic (errors x1.5) | 2.21 | 0.36 | 6.85 | n/a |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 42.24 | 12.23 | 0.00 | 51.83 | 5.02 | 0.00 | 0.00 | 0.00 | 0.00 | 7.20 | 0.00 |
| ems_lp | 40.35 | 9.13 | 3.10 | 26.74 | 9.58 | 15.96 | 3.76 | 2.39 | -1.86 | 0.09 | 7.12 |
| ems_lp_pessimistic | 43.79 | 9.72 | 2.50 | 29.82 | 10.02 | 16.32 | 3.82 | 2.51 | -1.86 | 0.36 | 6.85 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| ems_lp | 23.51 | 48.54 | 29.97 | 25.59 | 0.00 |
| ems_lp_pessimistic | 27.13 | 48.06 | 30.15 | 28.19 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | autumn |
|---|---:|
| no_battery | 0.00 |
| ems_lp | 7.12 |
| ems_lp_pessimistic | 6.85 |

Net savings vs no_battery € per month:

| Strategy | 2025-10 |
|---|---:|
| no_battery | 0.00 |
| ems_lp | 7.12 |
| ems_lp_pessimistic | 6.85 |
