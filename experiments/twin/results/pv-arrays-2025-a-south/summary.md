# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 185.51 | 0.00 | 185.51 | 0.00 | 185.51 | 0.00 | 0.0 | 1978.9 | 5683.2 | 0.0 | 0.0 |
| self_consumption | -1.36 | 71.30 | 69.94 | 4.32 | 71.34 | 114.17 | 29.6 | 576.5 | 3659.8 | 0.0 | 82.5 |
| mpc_lp | -343.17 | 162.53 | -180.64 | 4.48 | -179.27 | 364.78 | 94.6 | 937.0 | 3747.7 | 0.0 | 188.1 |
| perfect_foresight_lp | -361.82 | 161.57 | -200.25 | 10.30 | -200.14 | 385.65 | 100.0 | 859.0 | 3666.0 | 0.0 | 187.0 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
