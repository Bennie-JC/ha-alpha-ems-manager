# Backtest summary (nl-real, scenario 2027, 2025-10-13 to 2025-10-19)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 7.20 | 0.00 | 7.20 | 0.00 | 7.20 | 0.00 | 0.0 | 42.2 | 51.8 | 0.0 | 0.0 |
| self_consumption | 1.86 | 1.73 | 3.59 | 13.90 | 2.84 | 4.36 | 67.4 | 7.1 | 0.0 | 0.0 | 2.0 |
| mpc_lp | -0.45 | 2.39 | 1.94 | 18.50 | 0.09 | 7.12 | 110.0 | 40.3 | 26.7 | 0.0 | 2.8 |
| perfect_foresight_lp | -2.05 | 2.61 | 0.55 | 10.04 | 0.73 | 6.47 | 100.0 | 34.1 | 28.7 | 0.0 | 3.0 |
| current_integration | -0.68 | 3.14 | 2.45 | 6.15 | 3.57 | 3.63 | 56.1 | 33.7 | 30.6 | 0.0 | 3.6 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.
