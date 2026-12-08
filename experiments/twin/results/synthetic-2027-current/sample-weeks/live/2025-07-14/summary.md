# Backtest summary (nl-real, scenario 2027, 2025-07-14 to 2025-07-20)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | -4.35 | 0.00 | -4.35 | 0.00 | -4.35 | 0.00 | 0.0 | 20.0 | 127.6 | 0.0 |
| self_consumption | -6.05 | 1.05 | -4.99 | 18.61 | -6.68 | 2.33 | 53.9 | 0.0 | 88.1 | 1.2 |
| mpc_lp | -10.02 | 2.74 | -7.28 | 19.30 | -9.12 | 4.76 | 110.2 | 5.6 | 87.9 | 3.2 |
| perfect_foresight_lp | -11.81 | 3.07 | -8.74 | 10.51 | -8.67 | 4.32 | 100.0 | 0.7 | 91.3 | 3.6 |
| current_integration | -10.86 | 3.27 | -7.59 | 11.72 | -7.79 | 3.43 | 79.5 | 0.0 | 88.8 | 3.8 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
