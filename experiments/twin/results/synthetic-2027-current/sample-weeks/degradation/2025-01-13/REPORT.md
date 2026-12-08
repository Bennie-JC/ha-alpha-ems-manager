# Backtest summary (nl-real, scenario 2027, 2025-01-13 to 2025-01-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 16.95 | 0.00 | 16.95 | 0.00 | 16.95 | 0.00 | 0.0 | 63.0 | 18.1 | 0.0 |
| perfect_foresight_lp | 14.12 | 1.35 | 15.48 | 10.60 | 15.53 | 1.41 | 100.0 | 66.9 | 11.0 | 1.6 |
| current_integration | 15.19 | 3.22 | 18.41 | 9.49 | 18.78 | -1.83 | -129.2 | 75.1 | 13.6 | 3.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 62.99 | 19.43 | 0.00 | 18.14 | 2.48 | 0.00 | 0.00 | 0.00 | 0.00 | 16.95 | 0.00 |
| perfect_foresight_lp | 66.92 | 18.11 | 1.32 | 11.01 | 3.98 | 11.25 | 3.18 | 1.35 | 0.06 | 15.53 | 1.41 |
| current_integration | 75.10 | 19.56 | -0.13 | 13.61 | 4.37 | 17.87 | 4.92 | 3.22 | 0.37 | 18.78 | -1.83 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| perfect_foresight_lp | 19.12 | 16.82 | 20.67 | 10.92 | 0.00 |
| current_integration | 67.62 | 16.86 | 61.00 | 13.56 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 1.41 | 2.75 | -1.28 | 0.00 | -0.06 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 3.24 | 2.45 | 0.48 | 0.00 | 0.31 |

Net savings vs no_battery € per season:

| Strategy | winter |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 1.41 |
| current_integration | -1.83 |

Missed vs PF € per season:

| Strategy | winter |
|---|---:|
| no_battery | 1.41 |
| perfect_foresight_lp | 0.00 |
| current_integration | 3.24 |

Net savings vs no_battery € per month:

| Strategy | 2025-01 |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 1.41 |
| current_integration | -1.83 |

Missed vs PF € per month:

| Strategy | 2025-01 |
|---|---:|
| no_battery | 1.41 |
| perfect_foresight_lp | 0.00 |
| current_integration | 3.24 |
