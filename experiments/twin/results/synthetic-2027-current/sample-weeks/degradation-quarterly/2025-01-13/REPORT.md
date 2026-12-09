# Backtest summary (nl-real, scenario 2027, 2025-01-13 to 2025-01-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 16.95 | 0.00 | 16.95 | 0.00 | 16.95 | 0.00 | 0.0 | 63.0 | 18.1 | 0.0 | 0.0 |
| self_consumption | 15.12 | 0.89 | 16.01 | 4.32 | 17.82 | -0.88 | -61.9 | 48.0 | 0.0 | 0.0 | 1.0 |
| mpc_lp | 12.59 | 1.59 | 14.19 | 4.32 | 16.00 | 0.95 | 67.0 | 61.7 | 11.7 | 0.0 | 1.8 |
| perfect_foresight_lp | 14.12 | 1.35 | 15.48 | 10.60 | 15.53 | 1.41 | 100.0 | 66.9 | 11.0 | 0.0 | 1.6 |
| current_integration | 15.12 | 3.16 | 18.28 | 9.45 | 18.66 | -1.71 | -121.2 | 74.6 | 13.4 | 0.0 | 3.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 62.99 | 19.43 | 0.00 | 18.14 | 2.48 | 0.00 | 0.00 | 0.00 | 0.00 | 16.95 | 0.00 |
| self_consumption | 47.98 | 15.12 | 4.31 | 0.00 | 0.00 | 9.21 | 2.67 | 0.89 | 1.81 | 17.82 | -0.88 |
| mpc_lp | 61.73 | 16.80 | 2.63 | 11.68 | 4.21 | 11.29 | 3.20 | 1.59 | 1.81 | 16.00 | 0.95 |
| perfect_foresight_lp | 66.92 | 18.11 | 1.32 | 11.01 | 3.98 | 11.25 | 3.18 | 1.35 | 0.06 | 15.53 | 1.41 |
| current_integration | 74.61 | 19.40 | 0.03 | 13.36 | 4.28 | 17.67 | 4.86 | 3.16 | 0.38 | 18.66 | -1.71 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 16.90 | 20.50 | 0.00 | 0.00 |
| mpc_lp | 18.80 | 16.82 | 25.54 | 11.60 | 0.00 |
| perfect_foresight_lp | 19.12 | 16.82 | 20.67 | 10.92 | 0.00 |
| current_integration | 65.97 | 16.86 | 59.84 | 13.31 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 1.41 | 2.75 | -1.28 | 0.00 | -0.06 |
| self_consumption | 2.29 | 2.08 | -1.54 | 0.00 | 1.76 |
| mpc_lp | 0.47 | -0.11 | -1.18 | 0.00 | 1.76 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 3.13 | 2.53 | 0.28 | 0.00 | 0.32 |

Net savings vs no_battery € per season:

| Strategy | winter |
|---|---:|
| no_battery | 0.00 |
| self_consumption | -0.88 |
| mpc_lp | 0.95 |
| perfect_foresight_lp | 1.41 |
| current_integration | -1.71 |

Missed vs PF € per season:

| Strategy | winter |
|---|---:|
| no_battery | 1.41 |
| self_consumption | 2.29 |
| mpc_lp | 0.47 |
| perfect_foresight_lp | 0.00 |
| current_integration | 3.13 |

Net savings vs no_battery € per month:

| Strategy | 2025-01 |
|---|---:|
| no_battery | 0.00 |
| self_consumption | -0.88 |
| mpc_lp | 0.95 |
| perfect_foresight_lp | 1.41 |
| current_integration | -1.71 |

Missed vs PF € per month:

| Strategy | 2025-01 |
|---|---:|
| no_battery | 1.41 |
| self_consumption | 2.29 |
| mpc_lp | 0.47 |
| perfect_foresight_lp | 0.00 |
| current_integration | 3.13 |
