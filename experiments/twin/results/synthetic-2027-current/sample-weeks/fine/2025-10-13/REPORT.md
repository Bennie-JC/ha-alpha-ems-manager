# Backtest summary (nl-real, scenario 2027, 2025-10-13 to 2025-10-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 7.20 | 0.00 | 7.20 | 0.00 | 7.20 | 0.00 | 0.0 | 42.2 | 51.8 | 0.0 |
| perfect_foresight_lp | -2.05 | 2.61 | 0.55 | 10.04 | 0.73 | 6.47 | 100.0 | 34.1 | 28.7 | 3.0 |
| current_integration | -0.91 | 2.85 | 1.95 | 6.78 | 2.92 | 4.29 | 66.3 | 27.0 | 23.8 | 3.3 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 42.24 | 12.23 | 0.00 | 51.83 | 5.02 | 0.00 | 0.00 | 0.00 | 0.00 | 7.20 | 0.00 |
| perfect_foresight_lp | 34.14 | 7.99 | 4.23 | 28.71 | 10.05 | 15.74 | 3.74 | 2.61 | 0.18 | 0.73 | 6.47 |
| current_integration | 26.98 | 6.42 | 5.81 | 23.81 | 7.33 | 16.55 | 3.97 | 2.85 | 0.97 | 2.92 | 4.29 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| perfect_foresight_lp | 20.42 | 48.33 | 33.09 | 27.36 | 0.00 |
| current_integration | 22.98 | 48.83 | 42.81 | 22.96 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 6.47 | 5.41 | 1.24 | 0.00 | -0.18 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| current_integration | 2.18 | 1.27 | 0.12 | 0.00 | 0.79 |

Net savings vs no_battery € per season:

| Strategy | autumn |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 6.47 |
| current_integration | 4.29 |

Missed vs PF € per season:

| Strategy | autumn |
|---|---:|
| no_battery | 6.47 |
| perfect_foresight_lp | 0.00 |
| current_integration | 2.18 |

Net savings vs no_battery € per month:

| Strategy | 2025-10 |
|---|---:|
| no_battery | 0.00 |
| perfect_foresight_lp | 6.47 |
| current_integration | 4.29 |

Missed vs PF € per month:

| Strategy | 2025-10 |
|---|---:|
| no_battery | 6.47 |
| perfect_foresight_lp | 0.00 |
| current_integration | 2.18 |
