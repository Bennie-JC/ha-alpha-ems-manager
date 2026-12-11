# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 260.38 | 0.00 | 260.38 | 0.00 | 260.38 | 0.00 | 0.0 | 2021.6 | 4563.9 | 0.0 |
| mpc_lp | -240.94 | 41.82 | -199.13 | 4.32 | -197.73 | 458.11 | 95.5 | 1233.5 | 2861.2 | 193.6 |
| perfect_foresight_lp | -262.46 | 43.27 | -219.19 | 10.74 | -219.18 | 479.56 | 100.0 | 1165.8 | 2769.7 | 200.3 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
