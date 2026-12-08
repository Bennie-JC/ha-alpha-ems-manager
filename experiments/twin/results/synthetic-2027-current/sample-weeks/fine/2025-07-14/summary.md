# Backtest summary (nl-real, scenario 2027, 2025-07-14 to 2025-07-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | -4.35 | 0.00 | -4.35 | 0.00 | -4.35 | 0.00 | 0.0 | 20.0 | 127.6 | 0.0 |
| perfect_foresight_lp | -11.81 | 3.07 | -8.74 | 10.51 | -8.67 | 4.32 | 100.0 | 0.7 | 91.3 | 3.6 |
| current_integration | -12.31 | 4.08 | -8.22 | 5.78 | -7.14 | 2.79 | 64.5 | 1.0 | 93.0 | 4.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
