# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 255.26 | 0.00 | 255.26 | 0.00 | 255.26 | 0.00 | 0.0 | 1941.3 | 4262.2 | 0.0 | 0.0 |
| self_consumption | 123.10 | 54.62 | 177.72 | 4.32 | 179.12 | 76.14 | 23.9 | 915.8 | 2676.0 | 0.0 | 63.2 |
| mpc_lp | -181.04 | 139.74 | -41.30 | 4.32 | -39.90 | 295.16 | 92.7 | 1357.7 | 2859.0 | 0.0 | 161.7 |
| perfect_foresight_lp | -203.60 | 140.28 | -63.31 | 10.00 | -63.14 | 318.40 | 100.0 | 1303.4 | 2797.2 | 0.0 | 162.4 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
