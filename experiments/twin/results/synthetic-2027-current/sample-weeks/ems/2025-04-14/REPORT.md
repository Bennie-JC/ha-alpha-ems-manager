# Backtest summary (nl-real, scenario 2027, 2025-04-14 to 2025-04-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 3.26 | 0.00 | 3.26 | 0.00 | 3.26 | 0.00 | n/a | 32.1 | 99.2 | 0.0 | 0.0 |
| ems_lp | -5.43 | 2.92 | -2.51 | 19.04 | -4.24 | 7.50 | n/a | 6.0 | 47.2 | 0.0 | 3.4 |
| ems_lp_pessimistic | -5.33 | 2.91 | -2.42 | 19.04 | -4.14 | 7.40 | n/a | 7.6 | 48.9 | 0.0 | 3.4 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

`ems_lp` (near-upper-bound): shared-optimizer LP with constant efficiencies, re-simulated on the twin's physics; `lp_objective_eur` is its first plan's objective.

## ems_lp forecast sensitivity

| Run | Forecast errors | Total € | SoC-adj. total € | Savings vs no_battery € | % of PF savings |
|---|---|---:|---:|---:|---:|
| ems_lp | upper estimate | -2.51 | -4.24 | 7.50 | n/a |
| ems_lp_pessimistic | pessimistic (errors x1.5) | -2.42 | -4.14 | 7.40 | n/a |

The central run keeps the synthetic default forecast errors and is an **upper estimate**; the pessimistic run multiplies the PV and load forecast errors by 1.5. The real result lies in between or below; keep both numbers.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 32.13 | 8.13 | 0.00 | 99.18 | 4.87 | 0.00 | 0.00 | 0.00 | 0.00 | 3.26 | 0.00 |
| ems_lp | 5.95 | 1.09 | 7.05 | 47.21 | 6.52 | 18.04 | 3.34 | 2.92 | -1.72 | -4.24 | 7.50 |
| ems_lp_pessimistic | 7.59 | 1.19 | 6.95 | 48.86 | 6.51 | 18.03 | 3.33 | 2.91 | -1.72 | -4.14 | 7.40 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| ems_lp | 2.97 | 83.65 | 33.13 | 34.41 | 0.00 |
| ems_lp_pessimistic | 4.84 | 81.55 | 33.38 | 33.96 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | spring |
|---|---:|
| no_battery | 0.00 |
| ems_lp | 7.50 |
| ems_lp_pessimistic | 7.40 |

Net savings vs no_battery € per month:

| Strategy | 2025-04 |
|---|---:|
| no_battery | 0.00 |
| ems_lp | 7.50 |
| ems_lp_pessimistic | 7.40 |
