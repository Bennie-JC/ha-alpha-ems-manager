# Backtest summary (nl-real, scenario 2027, 2025-04-14 to 2025-04-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 3.26 | 0.00 | 3.26 | 0.00 | 3.26 | 0.00 | 0.0 | 32.1 | 99.2 | 0.0 |
| perfect_foresight_lp | -7.11 | 3.14 | -3.98 | 10.74 | -3.97 | 7.23 | 100.0 | 1.3 | 50.6 | 3.6 |
| current_integration | -6.82 | 3.66 | -3.16 | 6.10 | -2.18 | 5.44 | 75.2 | 9.8 | 62.7 | 4.2 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 32.13 | 8.13 | 0.00 | 99.18 | 4.87 | 0.00 | 0.00 | 0.00 | 0.00 | 3.26 | 0.00 |
| perfect_foresight_lp | 1.29 | 0.33 | 7.81 | 50.61 | 7.44 | 17.78 | 3.30 | 3.14 | 0.01 | -3.97 | 7.23 |
| current_integration | 9.81 | 1.79 | 6.34 | 62.67 | 8.61 | 18.61 | 3.49 | 3.66 | 0.98 | -2.18 | 5.44 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| perfect_foresight_lp | 0.00 | 83.52 | 34.83 | 37.68 | 0.00 |
| current_integration | 8.78 | 83.84 | 35.08 | 50.06 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 7.23 | 0.00 | 7.04 | 0.20 | -0.01 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 1.79 | 0.00 | 0.73 | 0.09 | 0.97 |

Net savings vs no_battery € per season:

| Strategy | spring |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 7.23 |
| current_integration | 5.44 |

Missed vs PF € per season:

| Strategy | spring |
|---|---:|
| no_battery | 7.23 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.79 |

Net savings vs no_battery € per month:

| Strategy | 2025-04 |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 7.23 |
| current_integration | 5.44 |

Missed vs PF € per month:

| Strategy | 2025-04 |
|---|---:|
| no_battery | 7.23 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.79 |
