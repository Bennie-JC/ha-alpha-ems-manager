# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 255.26 | 0.00 | 255.26 | 0.00 | 255.26 | 0.00 | 0.0 | 1941.3 | 4262.2 | 0.0 | 0.0 |
| self_consumption | 123.10 | 54.62 | 177.72 | 4.32 | 179.12 | 76.14 | 26.2 | 915.8 | 2676.0 | 0.0 | 63.2 |
| mpc_lp | -147.57 | 133.38 | -14.20 | 4.32 | -12.80 | 268.06 | 92.1 | 1246.7 | 2768.5 | 0.0 | 154.4 |
| perfect_foresight_lp | -168.35 | 132.41 | -35.95 | 10.01 | -35.78 | 291.04 | 100.0 | 1186.9 | 2705.9 | 0.0 | 153.2 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 1941.29 | 502.17 | 0.00 | 4262.22 | 246.91 | 0.00 | 0.00 | 0.00 | 0.00 | 255.26 | 0.00 |
| self_consumption | 915.83 | 230.98 | 271.18 | 2675.96 | 107.88 | 566.90 | 127.36 | 54.62 | 1.40 | 179.12 | 76.14 |
| mpc_lp | 1246.69 | 245.15 | 257.01 | 2768.48 | 392.73 | 805.24 | 154.71 | 133.38 | 1.40 | -12.80 | 268.06 |
| perfect_foresight_lp | 1186.94 | 233.26 | 268.91 | 2705.93 | 401.61 | 802.69 | 153.44 | 132.41 | 0.17 | -35.78 | 291.04 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 1453.96 | 1243.55 | 0.00 | 0.00 |
| mpc_lp | 461.67 | 3085.56 | 1374.37 | 1724.12 | 0.00 |
| perfect_foresight_lp | 411.14 | 3115.89 | 1383.59 | 1691.90 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 291.04 | -0.17 | 281.38 | 10.46 | -0.64 |
| self_consumption | 214.90 | -13.08 | 214.70 | 10.16 | 3.12 |
| mpc_lp | 22.98 | -12.01 | 31.85 | 0.67 | 2.47 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 23.22 | 40.61 | 14.06 | -1.75 |
| mpc_lp | 47.34 | 117.51 | 90.60 | 12.61 |
| perfect_foresight_lp | 51.41 | 125.30 | 98.46 | 15.87 |

Missed vs PF € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 51.41 | 125.30 | 98.46 | 15.87 |
| self_consumption | 28.19 | 84.69 | 84.40 | 17.62 |
| mpc_lp | 4.06 | 7.79 | 7.86 | 3.27 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | -3.44 | 5.62 | 23.00 | 11.17 | 6.44 | 3.85 | 2.31 | 7.90 | 15.10 | 6.99 | 1.13 | -3.92 |
| mpc_lp | 5.32 | 8.52 | 32.77 | 38.72 | 46.03 | 40.89 | 22.44 | 27.26 | 28.67 | 15.35 | 3.32 | -1.24 |
| perfect_foresight_lp | 7.20 | 9.20 | 35.07 | 41.20 | 49.03 | 43.47 | 24.22 | 30.77 | 30.89 | 15.78 | 4.73 | -0.53 |

Missed vs PF € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 7.20 | 9.20 | 35.07 | 41.20 | 49.03 | 43.47 | 24.22 | 30.77 | 30.89 | 15.78 | 4.73 | -0.53 |
| self_consumption | 10.64 | 3.58 | 12.07 | 30.03 | 42.60 | 39.62 | 21.90 | 22.87 | 15.80 | 8.79 | 3.60 | 3.39 |
| mpc_lp | 1.88 | 0.68 | 2.30 | 2.48 | 3.01 | 2.58 | 1.78 | 3.51 | 2.22 | 0.43 | 1.41 | 0.70 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
