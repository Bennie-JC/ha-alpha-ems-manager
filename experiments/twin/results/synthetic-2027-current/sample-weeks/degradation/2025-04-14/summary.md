# Backtest summary (nl-real, scenario 2027, 2025-04-14 to 2025-04-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 3.26 | 0.00 | 3.26 | 0.00 | 3.26 | 0.00 | 0.0 | 32.1 | 99.2 | 0.0 |
| perfect_foresight_lp | -7.11 | 3.14 | -3.98 | 10.74 | -3.97 | 7.23 | 100.0 | 1.3 | 50.6 | 3.6 |
| current_integration | -6.82 | 3.66 | -3.16 | 6.10 | -2.18 | 5.44 | 75.2 | 9.8 | 62.7 | 4.2 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
