# Backtest summary (nl-real, scenario 2027, 2025-07-14 to 2025-07-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | -4.35 | 0.00 | -4.35 | 0.00 | -4.35 | 0.00 | 0.0 | 20.0 | 127.6 | 0.0 | 0.0 |
| self_consumption | -6.05 | 1.05 | -4.99 | 18.61 | -6.68 | 2.33 | 53.9 | 0.0 | 88.1 | 0.0 | 1.2 |
| mpc_lp | -10.02 | 2.74 | -7.28 | 19.30 | -9.12 | 4.76 | 110.2 | 5.6 | 87.9 | 0.0 | 3.2 |
| perfect_foresight_lp | -11.81 | 3.07 | -8.74 | 10.51 | -8.67 | 4.32 | 100.0 | 0.7 | 91.3 | 0.0 | 3.6 |
| current_integration | -12.21 | 4.00 | -8.21 | 5.82 | -7.13 | 2.78 | 64.3 | 1.0 | 93.1 | 0.0 | 4.6 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 20.04 | 5.13 | 0.00 | 127.58 | 9.49 | 0.00 | 0.00 | 0.00 | 0.00 | -4.35 | 0.00 |
| self_consumption | 0.00 | 0.00 | 5.13 | 88.07 | 6.05 | 12.13 | 2.73 | 1.05 | -1.69 | -6.68 | 2.33 |
| mpc_lp | 5.61 | 0.78 | 4.36 | 87.87 | 10.79 | 17.29 | 3.43 | 2.74 | -1.84 | -9.12 | 4.76 |
| perfect_foresight_lp | 0.72 | 0.18 | 4.96 | 91.34 | 11.98 | 17.19 | 3.42 | 3.07 | 0.06 | -8.67 | 4.32 |
| current_integration | 0.96 | 0.19 | 4.94 | 93.10 | 12.40 | 20.07 | 4.12 | 4.00 | 1.08 | -7.13 | 2.78 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 36.34 | 23.60 | 0.00 | 0.00 |
| mpc_lp | 4.97 | 76.96 | 22.96 | 40.42 | 0.00 |
| perfect_foresight_lp | 0.00 | 81.36 | 22.88 | 48.29 | 0.00 |
| current_integration | 0.38 | 100.88 | 23.01 | 69.58 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 4.32 | 0.00 | 4.38 | 0.00 | -0.06 |
| self_consumption | 1.99 | 0.00 | 3.74 | 0.00 | -1.75 |
| mpc_lp | -0.44 | 0.00 | 1.46 | 0.00 | -1.90 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 1.54 | 0.00 | 0.53 | 0.00 | 1.01 |

Net savings vs no_battery € per season:

| Strategy | summer |
|---|---:|
| no_battery | 0.00 |
| self_consumption | 2.33 |
| mpc_lp | 4.76 |
| perfect_foresight_lp | 4.32 |
| current_integration | 2.78 |

Missed vs PF € per season:

| Strategy | summer |
|---|---:|
| no_battery | 4.32 |
| self_consumption | 1.99 |
| mpc_lp | -0.44 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.54 |

Net savings vs no_battery € per month:

| Strategy | 2025-07 |
|---|---:|
| no_battery | 0.00 |
| self_consumption | 2.33 |
| mpc_lp | 4.76 |
| perfect_foresight_lp | 4.32 |
| current_integration | 2.78 |

Missed vs PF € per month:

| Strategy | 2025-07 |
|---|---:|
| no_battery | 4.32 |
| self_consumption | 1.99 |
| mpc_lp | -0.44 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.54 |
