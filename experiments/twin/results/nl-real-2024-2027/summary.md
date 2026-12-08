# Backtest summary (nl-real, scenario 2027, 2024-01-01 to 2024-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 274.12 | 0.00 | 274.12 | 0.00 | 274.12 | 0.00 | 0.0 | 2047.9 | 3967.1 | 0.0 |
| self_consumption | 94.42 | 68.54 | 162.96 | 4.32 | 164.29 | 109.82 | 37.4 | 720.5 | 2026.3 | 79.3 |
| rbc_price_threshold | 123.63 | 83.20 | 206.83 | 13.84 | 206.21 | 67.91 | 23.1 | 1282.5 | 2526.1 | 96.3 |
| mpc_lp | -129.04 | 130.89 | 1.85 | 4.32 | 3.18 | 270.94 | 92.2 | 1068.6 | 2189.4 | 151.5 |
| mpc_milp | -128.98 | 130.90 | 1.92 | 4.32 | 3.25 | 270.86 | 92.2 | 1070.2 | 2191.3 | 151.5 |
| perfect_foresight_lp | -157.50 | 137.69 | -19.81 | 10.80 | -19.81 | 293.93 | 100.0 | 1034.1 | 2127.0 | 159.4 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
