# Backtest summary (nl-real, scenario 2027, 2025-07-14 to 2025-07-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | -4.35 | 0.00 | -4.35 | 0.00 | -4.35 | 0.00 | 0.0 | 20.0 | 127.6 | 0.0 |
| perfect_foresight_lp | -11.81 | 3.07 | -8.74 | 10.51 | -8.67 | 4.32 | 100.0 | 0.7 | 91.3 | 3.6 |
| current_integration | -12.31 | 4.08 | -8.22 | 5.78 | -7.14 | 2.79 | 64.5 | 1.0 | 93.0 | 4.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 20.04 | 5.13 | 0.00 | 127.58 | 9.49 | 0.00 | 0.00 | 0.00 | 0.00 | -4.35 | 0.00 |
| perfect_foresight_lp | 0.72 | 0.18 | 4.96 | 91.34 | 11.98 | 17.19 | 3.42 | 3.07 | 0.06 | -8.67 | 4.32 |
| current_integration | 1.04 | 0.21 | 4.93 | 92.97 | 12.51 | 20.32 | 4.17 | 4.08 | 1.09 | -7.14 | 2.79 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| perfect_foresight_lp | 0.00 | 81.36 | 22.88 | 48.29 | 0.00 |
| current_integration | 0.44 | 102.93 | 23.00 | 71.49 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 4.32 | 0.00 | 4.38 | 0.00 | -0.06 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 1.54 | 0.00 | 0.51 | 0.00 | 1.02 |

Net savings vs no_battery € per season:

| Strategy | summer |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 4.32 |
| current_integration | 2.79 |

Missed vs PF € per season:

| Strategy | summer |
|---|---:|
| no_battery | 4.32 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.54 |

Net savings vs no_battery € per month:

| Strategy | 2025-07 |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 4.32 |
| current_integration | 2.79 |

Missed vs PF € per month:

| Strategy | 2025-07 |
|---|---:|
| no_battery | 4.32 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.54 |
