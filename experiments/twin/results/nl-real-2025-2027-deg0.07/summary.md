# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 260.38 | 0.00 | 260.38 | 0.00 | 260.38 | 0.00 | 0.0 | 2021.6 | 4563.9 | 0.0 |
| mpc_lp | -183.18 | 212.13 | 28.95 | 19.55 | 27.06 | 233.32 | 91.4 | 1004.2 | 2767.1 | 140.3 |
| perfect_foresight_lp | -218.87 | 223.70 | 4.83 | 9.70 | 5.07 | 255.31 | 100.0 | 911.5 | 2663.0 | 147.9 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
