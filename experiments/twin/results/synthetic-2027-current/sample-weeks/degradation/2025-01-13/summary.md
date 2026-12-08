# Backtest summary (nl-real, scenario 2027, 2025-01-13 to 2025-01-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 16.95 | 0.00 | 16.95 | 0.00 | 16.95 | 0.00 | 0.0 | 63.0 | 18.1 | 0.0 |
| perfect_foresight_lp | 14.12 | 1.35 | 15.48 | 10.60 | 15.53 | 1.41 | 100.0 | 66.9 | 11.0 | 1.6 |
| current_integration | 15.19 | 3.22 | 18.41 | 9.49 | 18.78 | -1.83 | -129.2 | 75.1 | 13.6 | 3.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
