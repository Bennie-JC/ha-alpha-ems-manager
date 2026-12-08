# Backtest summary (nl-real, scenario 2027, 2025-10-13 to 2025-10-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 7.20 | 0.00 | 7.20 | 0.00 | 7.20 | 0.00 | 0.0 | 42.2 | 51.8 | 0.0 |
| perfect_foresight_lp | -2.05 | 2.61 | 0.55 | 10.04 | 0.73 | 6.47 | 100.0 | 34.1 | 28.7 | 3.0 |
| current_integration | -0.62 | 3.15 | 2.54 | 6.08 | 3.67 | 3.53 | 54.6 | 33.9 | 30.8 | 3.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
