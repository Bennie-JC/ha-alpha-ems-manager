# Backtest summary (nl-real, scenario 2027, 2025-10-13 to 2025-10-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 7.20 | 0.00 | 7.20 | 0.00 | 7.20 | 0.00 | 0.0 | 42.2 | 51.8 | 0.0 | 0.0 |
| self_consumption | 1.86 | 1.73 | 3.59 | 13.90 | 2.84 | 4.36 | 67.4 | 7.1 | 0.0 | 0.0 | 2.0 |
| mpc_lp | -0.45 | 2.39 | 1.94 | 18.50 | 0.09 | 7.12 | 110.0 | 40.3 | 26.7 | 0.0 | 2.8 |
| perfect_foresight_lp | -2.05 | 2.61 | 0.55 | 10.04 | 0.73 | 6.47 | 100.0 | 34.1 | 28.7 | 0.0 | 3.0 |
| current_integration | -0.85 | 2.84 | 1.99 | 6.82 | 2.94 | 4.26 | 65.8 | 26.6 | 23.5 | 0.0 | 3.3 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 42.24 | 12.23 | 0.00 | 51.83 | 5.02 | 0.00 | 0.00 | 0.00 | 0.00 | 7.20 | 0.00 |
| self_consumption | 7.13 | 1.86 | 10.37 | 0.00 | 0.00 | 13.81 | 3.32 | 1.73 | -0.75 | 2.84 | 4.36 |
| mpc_lp | 40.35 | 9.13 | 3.10 | 26.74 | 9.58 | 15.96 | 3.76 | 2.39 | -1.86 | 0.09 | 7.12 |
| perfect_foresight_lp | 34.14 | 7.99 | 4.23 | 28.71 | 10.05 | 15.74 | 3.74 | 2.61 | 0.18 | 0.73 | 6.47 |
| current_integration | 26.65 | 6.36 | 5.87 | 23.46 | 7.21 | 16.52 | 3.96 | 2.84 | 0.96 | 2.94 | 4.26 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 49.68 | 39.68 | 0.00 | 0.00 |
| mpc_lp | 23.51 | 48.54 | 29.97 | 25.59 | 0.00 |
| perfect_foresight_lp | 20.42 | 48.33 | 33.09 | 27.36 | 0.00 |
| current_integration | 22.72 | 48.79 | 42.88 | 22.56 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 6.47 | 5.41 | 1.24 | 0.00 | -0.18 |
| self_consumption | 2.11 | 2.51 | 0.53 | 0.00 | -0.93 |
| mpc_lp | -0.65 | 0.06 | 1.33 | 0.00 | -2.04 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 2.21 | 1.33 | 0.11 | 0.00 | 0.78 |

Net savings vs no_battery € per season:

| Strategy | autumn |
|---|---:|
| no_battery | 0.00 |
| self_consumption | 4.36 |
| mpc_lp | 7.12 |
| perfect_foresight_lp | 6.47 |
| current_integration | 4.26 |

Missed vs PF € per season:

| Strategy | autumn |
|---|---:|
| no_battery | 6.47 |
| self_consumption | 2.11 |
| mpc_lp | -0.65 |
| perfect_foresight_lp | 0.00 |
| current_integration | 2.21 |

Net savings vs no_battery € per month:

| Strategy | 2025-10 |
|---|---:|
| no_battery | 0.00 |
| self_consumption | 4.36 |
| mpc_lp | 7.12 |
| perfect_foresight_lp | 6.47 |
| current_integration | 4.26 |

Missed vs PF € per month:

| Strategy | 2025-10 |
|---|---:|
| no_battery | 6.47 |
| self_consumption | 2.11 |
| mpc_lp | -0.65 |
| perfect_foresight_lp | 0.00 |
| current_integration | 2.21 |
