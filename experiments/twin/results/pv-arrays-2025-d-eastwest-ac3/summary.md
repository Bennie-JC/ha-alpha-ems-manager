# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 255.26 | 0.00 | 255.26 | 0.00 | 255.26 | 0.00 | 0.0 | 1941.3 | 4262.2 | 0.0 | 0.0 |
| self_consumption | 123.61 | 54.62 | 178.23 | 4.32 | 179.63 | 75.63 | 28.5 | 915.8 | 2595.9 | 80.0 | 63.2 |
| mpc_lp | -114.45 | 125.61 | 11.15 | 4.32 | 12.55 | 242.71 | 91.3 | 1140.9 | 2686.6 | 1.3 | 145.4 |
| perfect_foresight_lp | -135.40 | 124.72 | -10.68 | 10.03 | -10.51 | 265.77 | 100.0 | 1103.8 | 2646.7 | 1.1 | 144.4 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
