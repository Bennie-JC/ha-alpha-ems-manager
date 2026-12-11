# Backtest summary (nl-real, scenario 2027, 2024-01-01 to 2024-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 274.12 | 0.00 | 274.12 | 0.00 | 274.12 | 0.00 | 0.0 | 2047.9 | 3967.1 | 0.0 |
| self_consumption | 94.42 | 68.54 | 162.96 | 4.32 | 164.29 | 109.82 | 37.4 | 720.5 | 2026.3 | 79.3 |
| rbc_price_threshold | 123.63 | 83.20 | 206.83 | 13.84 | 206.21 | 67.91 | 23.1 | 1282.5 | 2526.1 | 96.3 |
| mpc_lp | -132.42 | 135.43 | 3.01 | 4.32 | 4.34 | 269.78 | 91.8 | 1125.2 | 2233.2 | 156.7 |
| perfect_foresight_lp | -157.50 | 137.69 | -19.81 | 10.80 | -19.81 | 293.93 | 100.0 | 1034.1 | 2127.0 | 159.4 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 2047.91 | 494.99 | 0.00 | 3967.10 | 220.87 | 0.00 | 0.00 | 0.00 | 0.00 | 274.12 | 0.00 |
| self_consumption | 720.50 | 173.14 | 321.85 | 2026.33 | 78.72 | 619.45 | 129.89 | 68.54 | 1.33 | 164.29 | 109.82 |
| rbc_price_threshold | 1282.48 | 236.62 | 258.37 | 2526.11 | 112.99 | 672.71 | 138.87 | 83.20 | -0.62 | 206.21 | 67.91 |
| mpc_lp | 1125.21 | 209.65 | 285.33 | 2233.19 | 342.08 | 817.31 | 154.26 | 135.43 | 1.33 | 4.34 | 269.78 |
| perfect_foresight_lp | 1034.08 | 193.03 | 301.95 | 2127.00 | 350.53 | 826.28 | 155.57 | 137.69 | 0.00 | -19.81 | 293.93 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 1823.18 | 1561.19 | 0.00 | 0.00 |
| rbc_price_threshold | 898.59 | 1323.41 | 1897.79 | 0.00 | 0.00 |
| mpc_lp | 402.38 | 3198.59 | 1558.86 | 1582.26 | 0.00 |
| perfect_foresight_lp | 365.45 | 3302.09 | 1613.05 | 1579.57 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 293.93 | 17.23 | 260.08 | 13.46 | 3.15 |
| self_consumption | 184.11 | 4.78 | 157.45 | 12.50 | 9.38 |
| rbc_price_threshold | 226.02 | 29.47 | 100.52 | 14.26 | 81.77 |
| mpc_lp | 24.15 | -6.25 | 27.89 | 1.32 | 1.19 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 34.34 | 40.92 | 30.70 | 3.86 |
| rbc_price_threshold | 12.53 | 26.92 | 26.39 | 2.08 |
| mpc_lp | 68.43 | 73.48 | 102.91 | 24.96 |
| perfect_foresight_lp | 73.40 | 78.96 | 114.01 | 27.56 |

Missed vs PF € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 73.40 | 78.96 | 114.01 | 27.56 |
| self_consumption | 39.06 | 38.03 | 83.31 | 23.70 |
| rbc_price_threshold | 60.87 | 52.04 | 87.63 | 25.48 |
| mpc_lp | 4.98 | 5.47 | 11.10 | 2.59 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per month:

| Strategy | 2024-01 | 2024-02 | 2024-03 | 2024-04 | 2024-05 | 2024-06 | 2024-07 | 2024-08 | 2024-09 | 2024-10 | 2024-11 | 2024-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 3.60 | 2.79 | 17.32 | 13.36 | 10.24 | 7.79 | 10.03 | 12.89 | 14.10 | 13.25 | 6.98 | -2.53 |
| rbc_price_threshold | 0.12 | 0.96 | 9.77 | 8.56 | 8.58 | 6.24 | 9.12 | 11.02 | 10.50 | 1.50 | 0.53 | 0.99 |
| mpc_lp | 6.24 | 4.37 | 17.54 | 21.77 | 34.18 | 28.10 | 35.35 | 39.46 | 32.39 | 18.36 | 17.68 | 14.35 |
| perfect_foresight_lp | 6.97 | 4.80 | 19.17 | 25.16 | 34.62 | 33.57 | 37.94 | 42.51 | 34.68 | 20.01 | 18.71 | 15.79 |

Missed vs PF € per month:

| Strategy | 2024-01 | 2024-02 | 2024-03 | 2024-04 | 2024-05 | 2024-06 | 2024-07 | 2024-08 | 2024-09 | 2024-10 | 2024-11 | 2024-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 6.97 | 4.80 | 19.17 | 25.16 | 34.62 | 33.57 | 37.94 | 42.51 | 34.68 | 20.01 | 18.71 | 15.79 |
| self_consumption | 3.37 | 2.01 | 1.85 | 11.80 | 24.38 | 25.78 | 27.91 | 29.62 | 20.58 | 6.76 | 11.73 | 18.32 |
| rbc_price_threshold | 6.85 | 3.83 | 9.40 | 16.60 | 26.03 | 27.33 | 28.81 | 31.48 | 24.18 | 18.51 | 18.18 | 14.79 |
| mpc_lp | 0.73 | 0.43 | 1.64 | 3.40 | 0.44 | 5.47 | 2.58 | 3.05 | 2.29 | 1.65 | 1.03 | 1.44 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
