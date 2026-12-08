# Backtest summary (nl-real, scenario 2027, 2025-04-14 to 2025-04-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 3.26 | 0.00 | 3.26 | 0.00 | 3.26 | 0.00 | 0.0 | 32.1 | 99.2 | 0.0 |
| self_consumption | -1.20 | 1.59 | 0.39 | 19.02 | -1.33 | 4.59 | 63.5 | 0.0 | 45.1 | 1.8 |
| mpc_lp | -5.44 | 2.92 | -2.52 | 19.04 | -4.24 | 7.50 | 103.8 | 5.9 | 47.2 | 3.4 |
| perfect_foresight_lp | -7.11 | 3.14 | -3.98 | 10.74 | -3.97 | 7.23 | 100.0 | 1.3 | 50.6 | 3.6 |
| current_integration | -6.60 | 3.21 | -3.39 | 9.22 | -3.06 | 6.32 | 87.5 | 2.2 | 53.0 | 3.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
