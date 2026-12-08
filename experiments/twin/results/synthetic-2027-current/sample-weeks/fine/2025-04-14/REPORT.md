# Backtest summary (nl-real, scenario 2027, 2025-04-14 to 2025-04-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 3.26 | 0.00 | 3.26 | 0.00 | 3.26 | 0.00 | 0.0 | 32.1 | 99.2 | 0.0 |
| perfect_foresight_lp | -7.11 | 3.14 | -3.98 | 10.74 | -3.97 | 7.23 | 100.0 | 1.3 | 50.6 | 3.6 |
| current_integration | -7.13 | 3.46 | -3.67 | 6.34 | -2.74 | 6.00 | 83.0 | 3.0 | 55.8 | 4.0 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 32.13 | 8.13 | 0.00 | 99.18 | 4.87 | 0.00 | 0.00 | 0.00 | 0.00 | 3.26 | 0.00 |
| perfect_foresight_lp | 1.29 | 0.33 | 7.81 | 50.61 | 7.44 | 17.78 | 3.30 | 3.14 | 0.01 | -3.97 | 7.23 |
| current_integration | 3.01 | 0.61 | 7.52 | 55.75 | 7.74 | 18.50 | 3.51 | 3.46 | 0.93 | -2.74 | 6.00 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| perfect_foresight_lp | 0.00 | 83.52 | 34.83 | 37.68 | 0.00 |
| current_integration | 2.34 | 85.23 | 35.45 | 44.53 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 7.23 | 0.00 | 7.04 | 0.20 | -0.01 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 1.23 | 0.00 | 0.25 | 0.05 | 0.92 |

Net savings vs no_battery € per season:

| Strategy | spring |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 7.23 |
| current_integration | 6.00 |

Missed vs PF € per season:

| Strategy | spring |
|---|---:|
| no_battery | 7.23 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.23 |

Net savings vs no_battery € per month:

| Strategy | 2025-04 |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 7.23 |
| current_integration | 6.00 |

Missed vs PF € per month:

| Strategy | 2025-04 |
|---|---:|
| no_battery | 7.23 |
| perfect_foresight_lp | 0.00 |
| current_integration | 1.23 |
