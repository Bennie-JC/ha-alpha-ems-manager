# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 255.26 | 0.00 | 255.26 | 0.00 | 255.26 | 0.00 | 0.0 | 1941.3 | 4262.2 | 0.0 | 0.0 |
| self_consumption | 123.61 | 54.62 | 178.23 | 4.32 | 179.63 | 75.63 | 28.5 | 915.8 | 2595.9 | 80.0 | 63.2 |
| mpc_lp | -114.45 | 125.61 | 11.15 | 4.32 | 12.55 | 242.71 | 91.3 | 1140.9 | 2686.6 | 1.3 | 145.4 |
| perfect_foresight_lp | -135.40 | 124.72 | -10.68 | 10.03 | -10.51 | 265.77 | 100.0 | 1103.8 | 2646.7 | 1.1 | 144.4 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 1941.29 | 502.17 | 0.00 | 4262.22 | 246.91 | 0.00 | 0.00 | 0.00 | 0.00 | 255.26 | 0.00 |
| self_consumption | 915.83 | 230.98 | 271.18 | 2595.95 | 107.37 | 566.90 | 127.36 | 54.62 | 1.40 | 179.63 | 75.63 |
| mpc_lp | 1140.89 | 231.16 | 271.01 | 2686.61 | 345.61 | 780.00 | 150.16 | 125.61 | 1.40 | 12.55 | 242.71 |
| perfect_foresight_lp | 1103.77 | 222.36 | 279.81 | 2646.73 | 357.76 | 777.63 | 148.58 | 124.72 | 0.17 | -10.51 | 265.77 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 1453.96 | 1243.55 | 0.00 | 80.02 |
| mpc_lp | 372.03 | 2968.42 | 1390.52 | 1526.42 | 1.31 |
| perfect_foresight_lp | 346.15 | 2976.49 | 1401.77 | 1494.36 | 1.06 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 265.77 | -11.19 | 267.39 | 10.30 | -0.72 |
| self_consumption | 190.14 | -18.00 | 195.88 | 8.85 | 3.41 |
| mpc_lp | 23.07 | -12.46 | 31.72 | -0.08 | 3.88 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 23.22 | 41.24 | 12.92 | -1.75 |
| mpc_lp | 42.02 | 109.32 | 80.18 | 11.18 |
| perfect_foresight_lp | 46.55 | 117.05 | 87.37 | 14.81 |

Missed vs PF € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 46.55 | 117.05 | 87.37 | 14.81 |
| self_consumption | 23.33 | 75.81 | 74.45 | 16.56 |
| mpc_lp | 4.52 | 7.73 | 7.18 | 3.64 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | -3.44 | 5.62 | 23.00 | 11.28 | 6.96 | 3.42 | 1.66 | 7.83 | 15.10 | 6.99 | 1.13 | -3.92 |
| mpc_lp | 4.26 | 8.43 | 31.27 | 36.03 | 42.02 | 36.01 | 18.92 | 25.26 | 25.76 | 13.21 | 3.06 | -1.51 |
| perfect_foresight_lp | 6.51 | 9.07 | 33.61 | 38.79 | 44.65 | 38.91 | 20.41 | 28.05 | 28.09 | 14.12 | 4.33 | -0.76 |

Missed vs PF € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 6.51 | 9.07 | 33.61 | 38.79 | 44.65 | 38.91 | 20.41 | 28.05 | 28.09 | 14.12 | 4.33 | -0.76 |
| self_consumption | 9.94 | 3.45 | 10.61 | 27.51 | 37.69 | 35.49 | 18.74 | 20.21 | 13.00 | 7.13 | 3.21 | 3.17 |
| mpc_lp | 2.24 | 0.64 | 2.34 | 2.76 | 2.63 | 2.90 | 1.49 | 2.79 | 2.33 | 0.91 | 1.28 | 0.75 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
