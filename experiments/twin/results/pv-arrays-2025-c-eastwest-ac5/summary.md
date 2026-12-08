# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 255.26 | 0.00 | 255.26 | 0.00 | 255.26 | 0.00 | 0.0 | 1941.3 | 4262.2 | 0.0 | 0.0 |
| self_consumption | 123.10 | 54.62 | 177.72 | 4.32 | 179.12 | 76.14 | 26.2 | 915.8 | 2676.0 | 0.0 | 63.2 |
| mpc_lp | -147.57 | 133.38 | -14.20 | 4.32 | -12.80 | 268.06 | 92.1 | 1246.7 | 2768.5 | 0.0 | 154.4 |
| perfect_foresight_lp | -168.35 | 132.41 | -35.95 | 10.01 | -35.78 | 291.04 | 100.0 | 1186.9 | 2705.9 | 0.0 | 153.2 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
