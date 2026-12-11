# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 260.38 | 0.00 | 260.38 | 0.00 | 260.38 | 0.00 | 0.0 | 2021.6 | 4563.9 | 0.0 |
| self_consumption | 66.39 | 70.43 | 136.82 | 4.32 | 138.22 | 122.16 | 35.7 | 643.0 | 2566.6 | 81.5 |
| rbc_price_threshold | 98.56 | 86.35 | 184.91 | 4.32 | 186.31 | 74.07 | 21.7 | 1205.6 | 3073.6 | 99.9 |
| mpc_lp | -202.26 | 140.82 | -61.44 | 4.32 | -60.04 | 320.42 | 93.8 | 941.2 | 2655.7 | 163.0 |
| perfect_foresight_lp | -227.38 | 145.75 | -81.63 | 9.70 | -81.39 | 341.77 | 100.0 | 890.5 | 2584.4 | 168.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
