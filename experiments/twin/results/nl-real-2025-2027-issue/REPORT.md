# Backtest summary (nl-real, scenario 2027, 2025-01-01 to 2025-12-31)

| Strategy | Net cost € | Degradation € | Total € | End SoC kWh | SoC-adj. total € | Savings vs no_battery € | % of PF savings | Import kWh | Export kWh | Cycles |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 260.38 | 0.00 | 260.38 | 0.00 | 260.38 | 0.00 | 0.0 | 2021.6 | 4563.9 | 0.0 |
| self_consumption | 66.39 | 70.43 | 136.82 | 4.32 | 138.22 | 122.16 | 34.0 | 643.0 | 2566.6 | 81.5 |
| rbc_price_threshold | 103.97 | 86.58 | 190.55 | 4.32 | 191.94 | 68.44 | 19.1 | 1250.4 | 3117.7 | 100.2 |
| mpc_lp | -228.47 | 150.72 | -77.75 | 4.32 | -76.35 | 336.73 | 93.8 | 1060.6 | 2744.5 | 174.4 |
| perfect_foresight_lp | -248.88 | 150.09 | -98.79 | 9.70 | -98.55 | 358.93 | 100.0 | 972.8 | 2652.9 | 173.7 |

Net cost = grid cost - net-metering credit + fixed costs; Total = Net + degradation. SoC-adj. total = Total - (end SoC - start SoC) x mean import price x discharge efficiency (stored energy valued as future savings). Savings and % of PF savings use the SoC-adjusted total.

### Cost breakdown (annual)

| Strategy | Import kWh | Import cost € | Avoided import € | Export kWh | Export rev. € | Losses kWh | Losses € | Degr. € | SoC adj. € | Net cost (SoC-adj.) € | Net savings € |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 2021.61 | 523.41 | 0.00 | 4563.85 | 263.03 | 0.00 | 0.00 | 0.00 | 0.00 | 260.38 | 0.00 |
| self_consumption | 643.01 | 162.56 | 360.84 | 2566.63 | 96.17 | 624.70 | 138.60 | 70.43 | 1.40 | 138.22 | 122.16 |
| rbc_price_threshold | 1250.39 | 247.98 | 275.43 | 3117.68 | 144.01 | 681.04 | 149.20 | 86.58 | 1.40 | 191.94 | 68.44 |
| mpc_lp | 1060.58 | 205.02 | 318.39 | 2744.47 | 433.49 | 864.44 | 167.67 | 150.72 | 1.40 | -76.35 | 336.73 |
| perfect_foresight_lp | 972.83 | 193.22 | 330.19 | 2652.89 | 442.09 | 863.21 | 167.19 | 150.09 | 0.24 | -98.55 | 358.93 |

Battery energy flows (allocation: PV to load, then PV to battery):

| Strategy | Grid→bat kWh | PV→bat kWh | Bat→load kWh | Bat→grid kWh | Curtailed kWh |
|---|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.00 | 1873.45 | 1605.24 | 0.00 | 0.00 |
| rbc_price_threshold | 978.75 | 1322.41 | 1976.61 | 0.00 | 0.00 |
| mpc_lp | 410.37 | 3597.08 | 1598.04 | 1901.46 | 0.00 |
| perfect_foresight_lp | 320.41 | 3675.54 | 1595.83 | 1888.34 | 0.00 |

Missed opportunities vs perfect foresight (rough attribution, see `twin/accounting.py`):

| Strategy | Missed vs PF € | arbitrage € | self consumption € | negative price € | other € |
|---|---:|---:|---:|---:|---:|
| no_battery | 358.93 | 16.97 | 327.60 | 14.06 | 0.31 |
| self_consumption | 236.78 | 1.46 | 217.58 | 13.69 | 4.05 |
| rbc_price_threshold | 290.50 | 30.00 | 109.65 | 14.34 | 136.50 |
| mpc_lp | 22.20 | -0.34 | 20.32 | 0.69 | 1.53 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 30.63 | 52.54 | 26.89 | 12.10 |
| rbc_price_threshold | 4.75 | 39.52 | 24.47 | -0.30 |
| mpc_lp | 64.77 | 140.46 | 103.50 | 28.00 |
| perfect_foresight_lp | 69.12 | 147.80 | 111.85 | 30.16 |

Missed vs PF € per season:

| Strategy | autumn | spring | summer | winter |
|---|---:|---:|---:|---:|
| no_battery | 69.12 | 147.80 | 111.85 | 30.16 |
| self_consumption | 38.49 | 95.26 | 84.96 | 18.07 |
| rbc_price_threshold | 64.37 | 108.28 | 87.38 | 30.47 |
| mpc_lp | 4.35 | 7.34 | 8.34 | 2.17 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 |

Net savings vs no_battery € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| self_consumption | 0.82 | 10.90 | 23.49 | 15.97 | 13.08 | 9.77 | 5.87 | 11.25 | 16.26 | 9.69 | 4.69 | 0.37 |
| rbc_price_threshold | -0.98 | 2.04 | 14.06 | 14.59 | 10.87 | 9.50 | 5.13 | 9.84 | 9.30 | -0.17 | -4.38 | -1.35 |
| mpc_lp | 11.06 | 13.60 | 40.66 | 46.41 | 53.39 | 45.16 | 26.83 | 31.52 | 36.34 | 21.20 | 7.24 | 3.34 |
| perfect_foresight_lp | 12.34 | 13.80 | 43.82 | 48.13 | 55.86 | 48.19 | 27.97 | 35.68 | 38.60 | 22.00 | 8.53 | 4.03 |

Missed vs PF € per month:

| Strategy | 2025-01 | 2025-02 | 2025-03 | 2025-04 | 2025-05 | 2025-06 | 2025-07 | 2025-08 | 2025-09 | 2025-10 | 2025-11 | 2025-12 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| no_battery | 12.34 | 13.80 | 43.82 | 48.13 | 55.86 | 48.19 | 27.97 | 35.68 | 38.60 | 22.00 | 8.53 | 4.03 |
| self_consumption | 11.51 | 2.90 | 20.33 | 32.15 | 42.78 | 38.42 | 22.10 | 24.43 | 22.34 | 12.31 | 3.84 | 3.66 |
| rbc_price_threshold | 13.32 | 11.76 | 29.75 | 33.54 | 44.99 | 38.69 | 22.84 | 25.84 | 29.29 | 22.16 | 12.91 | 5.39 |
| mpc_lp | 1.28 | 0.20 | 3.15 | 1.72 | 2.46 | 3.04 | 1.14 | 4.17 | 2.26 | 0.80 | 1.29 | 0.69 |
| perfect_foresight_lp | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
