# Backtest summary (nl-real, scenario 2027, 2025-01-13 to 2025-01-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 16.95 | 0.00 | 16.95 | 0.00 | 16.95 | 0.00 | 0.0 | 63.0 | 18.1 | 0.0 | 0.0 |
| self_consumption | 15.12 | 0.89 | 16.01 | 4.32 | 17.82 | -0.88 | -61.9 | 48.0 | 0.0 | 0.0 | 1.0 |
| mpc_lp | 12.59 | 1.59 | 14.19 | 4.32 | 16.00 | 0.95 | 67.0 | 61.7 | 11.7 | 0.0 | 1.8 |
| perfect_foresight_lp | 14.12 | 1.35 | 15.48 | 10.60 | 15.53 | 1.41 | 100.0 | 66.9 | 11.0 | 0.0 | 1.6 |
| current_integration | 15.12 | 3.16 | 18.28 | 9.45 | 18.66 | -1.71 | -121.2 | 74.6 | 13.4 | 0.0 | 3.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
