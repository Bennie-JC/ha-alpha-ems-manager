# Backtest summary (synthetic, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 422.29 | 0.00 | 422.29 | 0.00 | 422.29 | 0.00 | 0.0 | 2102.3 | 3102.3 | 0.0 |
| self_consumption | 331.96 | 46.24 | 378.20 | 4.32 | 379.59 | 42.70 | 28.8 | 1281.2 | 1749.5 | 53.5 |
| perfect_foresight_lp | 162.22 | 111.53 | 273.75 | 10.49 | 273.81 | 148.47 | 100.0 | 1418.1 | 1678.3 | 129.1 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
