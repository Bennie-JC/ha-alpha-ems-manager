# Backtest summary (nl-real, scenario 2027, 2025-04-14 to 2025-04-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 3.26 | 0.00 | 3.26 | 0.00 | 3.26 | 0.00 | 0.0 | 32.1 | 99.2 | 0.0 | 0.0 |
| self_consumption | -1.20 | 1.59 | 0.39 | 19.02 | -1.33 | 4.59 | 63.5 | 0.0 | 45.1 | 0.0 | 1.8 |
| mpc_lp | -5.44 | 2.92 | -2.52 | 19.04 | -4.24 | 7.50 | 103.8 | 5.9 | 47.2 | 0.0 | 3.4 |
| perfect_foresight_lp | -7.11 | 3.14 | -3.98 | 10.74 | -3.97 | 7.23 | 100.0 | 1.3 | 50.6 | 0.0 | 3.6 |
| current_integration | -6.84 | 3.68 | -3.16 | 6.10 | -2.18 | 5.44 | 75.3 | 10.4 | 63.2 | 0.0 | 4.3 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 32.13 | 8.13 | 0.00 | 99.18 | 4.87 | 0.00 | 0.00 | 0.00 | 0.00 | 3.26 | 0.00 |
| self_consumption | 0.00 | 0.00 | 8.13 | 45.13 | 1.20 | 14.20 | 2.95 | 1.59 | -1.72 | -1.33 | 4.59 |
| mpc_lp | 5.95 | 1.09 | 7.05 | 47.22 | 6.52 | 18.03 | 3.34 | 2.92 | -1.72 | -4.24 | 7.50 |
| perfect_foresight_lp | 1.29 | 0.33 | 7.81 | 50.61 | 7.44 | 17.78 | 3.30 | 3.14 | 0.01 | -3.97 | 7.23 |
| current_integration | 10.41 | 1.83 | 6.30 | 63.23 | 8.67 | 18.64 | 3.49 | 3.68 | 0.98 | -2.18 | 5.44 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 51.32 | 36.12 | 0.00 | 0.00 |
| mpc_lp | 2.96 | 83.64 | 33.13 | 34.41 | 0.00 |
| perfect_foresight_lp | 0.00 | 83.52 | 34.83 | 37.68 | 0.00 |
| current_integration | 9.13 | 83.91 | 34.84 | 50.69 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 7.23 | 0.00 | 7.04 | 0.20 | -0.01 |
| self_consumption | 2.64 | 0.00 | 4.17 | 0.20 | -1.73 |
| mpc_lp | -0.27 | 0.00 | 1.45 | 0.01 | -1.74 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 1.79 | 0.00 | 0.68 | 0.13 | 0.97 |

Net savings vs no_battery € per season:

| Strategy | spring |
|---|---:|
| no_battery | 0.00 |
| self_consumption | 4.59 |
| mpc_lp | 7.50 |
| perfect_foresight_lp | 7.23 |
| current_integration | 5.44 |

Missed vs PF € per season:

| Strategy | spring |
|---|---:|
| no_battery | 7.23 |
| self_consumption | 2.64 |
| mpc_lp | -0.27 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.79 |

Net savings vs no_battery € per month:

| Strategy | 2025-04 |
|---|---:|
| no_battery | 0.00 |
| self_consumption | 4.59 |
| mpc_lp | 7.50 |
| perfect_foresight_lp | 7.23 |
| current_integration | 5.44 |

Missed vs PF € per month:

| Strategy | 2025-04 |
|---|---:|
| no_battery | 7.23 |
| self_consumption | 2.64 |
| mpc_lp | -0.27 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.79 |
