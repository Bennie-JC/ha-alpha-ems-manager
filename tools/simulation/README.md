# Simulation harness

Offline harness that re-plans every hour with the production LP
(`ems.optimizer.model.build_and_solve`, HiGHS) over a 48 h horizon and
executes only the first hour against ACTUAL load and PV.

## Command

```
python -m tools.simulation.run --bundle PATH --out DIR --seed N --capacity-kwh 10 --max-hours 24
```

`--out` must be outside any git tree (the run is refused otherwise) and
receives `results.json` and `assumptions.json`. Useful options:
`--horizon-h` (default 48), `--noise-sigma` (default 0: no noise),
`--max-hours` (cap on executed hours, keeps runs short),
`--time-limit-s` (per-solve limit, default 20), `--end-soc-value`
(EUR/kWh, default 0.10), `--price-known-hour` (default 13), plus the other
assumption options (`--tariff-regime`, `--efficiency`, `--reserve-kind`,
`--reserve-frac`, `--forecast-source`, power and SoC limits).

## Bundle format

UTF-8 CSV with the exact header, one row per hour (UTC, strictly hourly):

`timestamp, actual_load_kwh, actual_pv_kwh, import_price_eur_kwh,
export_price_eur_kwh, forecast_load_kwh, forecast_pv_kwh`

See `tools/simulation/bundle.py`. A synthetic example is
`tests/fixtures/simulation/bundle.csv`. Never commit real installation data.

## Loop and decision-time information

At hour `t` the `Problem` covers the next 48 h (cut at the bundle end).
Load and PV for hours >= `t` come from the forecast columns, never from
actuals. Prices are known up to the end of today (UTC), and tomorrow from
`price_known_until_hour` onwards; a later hour gets the price of the same hour
on the latest earlier known day. Only the first planned hour is executed: the
battery follows the planned charge/discharge, the grid settles the difference
to the actual load and PV, and the SoC carries forward. A failed or timed-out
solve idles the battery for that hour and is counted in `solve_failures`.

`replan.run_replan(..., forecast_load=series)` substitutes the forecast-load
column (one value per row) without touching the loop. The seed only drives the
optional multiplicative log-normal noise on the forecast columns; a run
without noise is byte-identical regardless of seed.

## Outputs

`results.json`: bundle and assumptions fingerprints, `horizon_h`, `seed`,
`noise_sigma`, `max_hours` and `results` with `net_eur`, `imported_kwh`,
`exported_kwh`, `cycles`, `wear_eur`, `losses_kwh`, `end_soc_kwh`,
`soc_corrected_net_eur` (net + `end_soc_value_eur_kwh` x (end SoC - start SoC)),
`hours_simulated` and `solve_failures`. Output passes the privacy allow-list.

`assumptions.json`: capacity, tariff regime, wear rate, efficiency, reserve
rule, horizon, forecast source, seed, power and SoC limits, start SoC,
`end_soc_value_eur_kwh` and `price_known_until_hour`.

## Assumptions to keep in mind

* The same `end_soc_value_eur_kwh` is the LP's terminal value at the horizon
  end and the valuation in the SoC-corrected net; it biases results and is
  recorded in `assumptions.json`.
* The inverter limit is not binding; the executed hour ignores PV curtailment.
* The `flat` tariff regime uses the first row's prices throughout.
