# Backtest summary (nl-real, scenario 2027, 2025-01-13 to 2025-01-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 16.95 | 0.00 | 16.95 | 0.00 | 16.95 | 0.00 | n/a | 63.0 | 18.1 | 0.0 | 0.0 |
| ems_lp | 12.59 | 1.59 | 14.18 | 4.32 | 16.00 | 0.95 | n/a | 61.9 | 11.8 | 0.0 | 1.8 |
| ems_lp_pessimistic | 12.54 | 1.71 | 14.25 | 4.32 | 16.06 | 0.88 | n/a | 62.5 | 12.0 | 0.0 | 2.0 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | 14.18 | 16.00 | 0.95 | n/a |
| ems_lp_pessimistic | pessimistic (errors x1.5) | 14.25 | 16.06 | 0.88 | n/a |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 62.99 | 19.43 | 0.00 | 18.14 | 2.48 | 0.00 | 0.00 | 0.00 | 0.00 | 16.95 | 0.00 |
| ems_lp | 61.88 | 16.85 | 2.58 | 11.84 | 4.26 | 11.27 | 3.19 | 1.59 | 1.81 | 16.00 | 0.95 |
| ems_lp_pessimistic | 62.48 | 16.86 | 2.57 | 12.03 | 4.32 | 11.69 | 3.30 | 1.71 | 1.81 | 16.06 | 0.88 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| ems_lp | 18.79 | 16.82 | 25.39 | 11.76 | 0.00 |
| ems_lp_pessimistic | 21.85 | 16.82 | 27.84 | 11.96 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | winter |
|---|---:|
| no_battery | 0.00 |
| ems_lp | 0.95 |
| ems_lp_pessimistic | 0.88 |

Net savings vs no_battery € per month:

| Strategy | 2025-01 |
|---|---:|
| no_battery | 0.00 |
| ems_lp | 0.95 |
| ems_lp_pessimistic | 0.88 |
