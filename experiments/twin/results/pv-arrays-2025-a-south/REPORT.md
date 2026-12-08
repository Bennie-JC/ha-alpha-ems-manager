# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Curtailed kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 185.51 | 0.00 | 185.51 | 0.00 | 185.51 | 0.00 | 0.0 | 1978.9 | 5683.2 | 0.0 | 0.0 |
| self_consumption | -1.36 | 71.30 | 69.94 | 4.32 | 71.34 | 114.17 | 29.6 | 576.5 | 3659.8 | 0.0 | 82.5 |
| mpc_lp | -343.17 | 162.53 | -180.64 | 4.48 | -179.27 | 364.78 | 94.6 | 937.0 | 3747.7 | 0.0 | 188.1 |
| perfect_foresight_lp | -361.82 | 161.57 | -200.25 | 10.30 | -200.14 | 385.65 | 100.0 | 859.0 | 3666.0 | 0.0 | 187.0 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 1978.93 | 512.97 | 0.00 | 5683.15 | 327.46 | 0.00 | 0.00 | 0.00 | 0.00 | 185.51 | 0.00 |
| self_consumption | 576.55 | 146.15 | 366.82 | 3659.81 | 147.52 | 627.05 | 140.57 | 71.30 | 1.40 | 71.34 | 114.17 |
| mpc_lp | 936.99 | 187.78 | 325.19 | 3747.71 | 530.95 | 899.44 | 172.88 | 162.53 | 1.36 | -179.27 | 364.78 |
| perfect_foresight_lp | 858.98 | 175.99 | 336.98 | 3666.01 | 537.81 | 897.67 | 172.08 | 161.57 | 0.11 | -200.14 | 385.65 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 1895.60 | 1625.04 | 0.00 | 0.00 |
| mpc_lp | 317.96 | 4002.73 | 1582.56 | 2195.03 | 0.00 |
| perfect_foresight_lp | 251.92 | 4048.96 | 1594.53 | 2159.55 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 385.65 | 9.97 | 358.79 | 16.44 | 0.45 |
| self_consumption | 271.48 | 0.29 | 252.32 | 16.15 | 2.72 |
| mpc_lp | 20.87 | 0.96 | 18.96 | 0.30 | 0.64 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 31.60 | 45.42 | 20.93 | 16.21 |
| mpc_lp | 70.88 | 150.57 | 111.35 | 31.98 |
| perfect_foresight_lp | 75.43 | 157.77 | 118.26 | 34.19 |

Missed vs PF € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 75.43 | 157.77 | 118.26 | 34.19 |
| self_consumption | 43.82 | 112.35 | 97.33 | 17.98 |
| mpc_lp | 4.54 | 7.20 | 6.91 | 2.21 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 2.54 | 12.55 | 21.59 | 13.35 | 10.49 | 7.37 | 4.00 | 9.57 | 15.25 | 10.91 | 5.45 | 1.12 |
| mpc_lp | 12.28 | 15.72 | 45.88 | 48.84 | 55.85 | 48.62 | 28.34 | 34.39 | 39.85 | 22.62 | 8.41 | 3.97 |
| perfect_foresight_lp | 13.46 | 16.07 | 49.07 | 50.63 | 58.08 | 50.61 | 29.42 | 38.22 | 42.18 | 23.65 | 9.60 | 4.67 |

Missed vs PF € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 13.46 | 16.07 | 49.07 | 50.63 | 58.08 | 50.61 | 29.42 | 38.22 | 42.18 | 23.65 | 9.60 | 4.67 |
| self_consumption | 10.92 | 3.51 | 27.48 | 37.28 | 47.59 | 43.25 | 25.42 | 28.66 | 26.93 | 12.74 | 4.15 | 3.55 |
| mpc_lp | 1.17 | 0.34 | 3.19 | 1.79 | 2.23 | 1.99 | 1.09 | 3.83 | 2.33 | 1.03 | 1.19 | 0.70 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
