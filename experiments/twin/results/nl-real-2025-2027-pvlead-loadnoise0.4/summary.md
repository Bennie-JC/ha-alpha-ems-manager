# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 260.38 | 0.00 | 260.38 | 0.00 | 260.38 | 0.00 | 0.0 | 2021.6 | 4563.9 | 0.0 |
| self_consumption | 66.39 | 70.43 | 136.82 | 4.32 | 138.22 | 122.16 | 34.0 | 643.0 | 2566.6 | 81.5 |
| rbc_price_threshold | 103.97 | 86.58 | 190.55 | 4.32 | 191.94 | 68.44 | 19.1 | 1250.4 | 3117.7 | 100.2 |
| mpc_lp | -223.76 | 145.23 | -78.53 | 4.32 | -77.13 | 337.51 | 94.0 | 1017.1 | 2718.1 | 168.1 |
| perfect_foresight_lp | -248.88 | 150.09 | -98.79 | 9.70 | -98.55 | 358.93 | 100.0 | 972.8 | 2652.9 | 173.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
