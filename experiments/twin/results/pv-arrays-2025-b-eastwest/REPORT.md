# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 255.26 | 0.00 | 255.26 | 0.00 | 255.26 | 0.00 | 0.0 | 1941.3 | 4262.2 | 0.0 | 0.0 |
| self_consumption | 123.10 | 54.62 | 177.72 | 4.32 | 179.12 | 76.14 | 23.9 | 915.8 | 2676.0 | 0.0 | 63.2 |
| mpc_lp | -181.04 | 139.74 | -41.30 | 4.32 | -39.90 | 295.16 | 92.7 | 1357.7 | 2859.0 | 0.0 | 161.7 |
| perfect_foresight_lp | -203.60 | 140.28 | -63.31 | 10.00 | -63.14 | 318.40 | 100.0 | 1303.4 | 2797.2 | 0.0 | 162.4 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 1941.29 | 502.17 | 0.00 | 4262.22 | 246.91 | 0.00 | 0.00 | 0.00 | 0.00 | 255.26 | 0.00 |
| self_consumption | 915.83 | 230.98 | 271.18 | 2675.96 | 107.88 | 566.90 | 127.36 | 54.62 | 1.40 | 179.12 | 76.14 |
| mpc_lp | 1357.65 | 264.72 | 237.45 | 2858.97 | 445.76 | 825.72 | 158.73 | 139.74 | 1.40 | -39.90 | 295.16 |
| perfect_foresight_lp | 1303.36 | 255.20 | 246.97 | 2797.15 | 458.80 | 827.90 | 158.53 | 140.28 | 0.17 | -63.14 | 318.40 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 1453.96 | 1243.55 | 0.00 | 0.00 |
| mpc_lp | 554.60 | 3161.96 | 1356.33 | 1891.01 | 0.00 |
| perfect_foresight_lp | 513.02 | 3223.62 | 1369.04 | 1890.85 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 318.40 | 9.39 | 297.74 | 11.84 | -0.56 |
| self_consumption | 242.27 | -8.27 | 235.37 | 11.53 | 3.63 |
| mpc_lp | 23.24 | -11.84 | 31.88 | 0.73 | 2.47 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 23.22 | 40.61 | 14.06 | -1.75 |
| mpc_lp | 53.98 | 127.11 | 99.82 | 14.25 |
| perfect_foresight_lp | 58.60 | 134.28 | 108.26 | 17.27 |

Missed vs PF € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 58.60 | 134.28 | 108.26 | 17.27 |
| self_consumption | 35.38 | 93.67 | 94.20 | 19.02 |
| mpc_lp | 4.62 | 7.16 | 8.44 | 3.02 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | -3.44 | 5.62 | 23.00 | 11.17 | 6.44 | 3.85 | 2.31 | 7.90 | 15.10 | 6.99 | 1.13 | -3.92 |
| mpc_lp | 6.46 | 8.87 | 34.27 | 41.73 | 51.12 | 44.72 | 25.29 | 29.81 | 32.23 | 18.10 | 3.66 | -1.08 |
| perfect_foresight_lp | 8.27 | 9.33 | 36.68 | 43.74 | 53.85 | 47.75 | 26.58 | 33.93 | 35.02 | 18.31 | 5.27 | -0.34 |

Missed vs PF € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 8.27 | 9.33 | 36.68 | 43.74 | 53.85 | 47.75 | 26.58 | 33.93 | 35.02 | 18.31 | 5.27 | -0.34 |
| self_consumption | 11.71 | 3.72 | 13.68 | 32.57 | 47.41 | 43.90 | 24.26 | 26.04 | 19.92 | 11.32 | 4.15 | 3.59 |
| mpc_lp | 1.81 | 0.46 | 2.41 | 2.01 | 2.73 | 3.03 | 1.29 | 4.12 | 2.79 | 0.21 | 1.62 | 0.75 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
