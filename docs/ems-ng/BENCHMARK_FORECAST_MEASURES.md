# Benchmark forecast error measures (inventory)

Inventory of per-horizon forecast error measures for the benchmark block
`forecast_mae_by_horizon` (flat keys `<forecast>_<lead_bucket>_mae`). Mode: shadow.
Lead buckets (hours): `h0_1`, `h1_6`, `h6_24`, `h24_plus`. The benchmark
functions in `scripts/benchmark_forecast.py` take the lead in **quarters**
(4 per hour). A bucket without data is `null`, never 0.

| Forecast | Existing measure | Lead unit of the existing measure | Benchmark function |
| --- | --- | --- | --- |
| load | `mae_by_lead`, `custom_components/alpha_ems_manager/ems/insight/quality.py:73` (per whole hour; also `bias` :60, `load_r2` :141) | whole hours, min 24 pairs per hour | `load_error_by_bucket` (the existing measure is per hour, not per benchmark bucket, so the buckets are aggregated from plain lists) |
| PV | `missing` per lead. `ems/forecast/pv_error_report.py:23` groups by quarter of the day, not by lead; `ems/forecast/weather_errors.py:84` buckets weather residuals, not PV power | n/a | `pv_error_by_bucket` |
| airco | `missing` (no per-lead error measure found by searching `custom_components` for mae, lead and airco) | n/a | `airco_error_by_bucket` |
| EV charger | `missing` | n/a | `ev_error_by_bucket` |
| prices | `missing` | n/a | `price_error_by_bucket` |

Notes:

- Bias (mean forecast minus actual) is returned by the functions, not stored in the row.
- Only aggregates enter a row; real household series never enter the repository.
