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

## Scenario: beta.113 vs beta.112 (load-forecast shadows)

`python -m tools.simulation.run beta113_vs_beta112 --shadow-days PATH --out DIR --seed N`

Replays the load-forecast shadows that exist on this branch against the
beta.112 plan load (`lp_kwh`) over the optional `shadow_days` section of the
bundle (JSON `{"shadow_days": [...]}`, validated by `bundle.load_shadow_days`;
independent of the hourly CSV columns). One entry per closed day: `day`,
`lp_load_kwh`, `addback_kwh`, `actual_base_kwh`, optional `base_quarters`
(92/96/100 `[lp_base, actual_base]` pairs) and optional `legacy_total_quarters`
(96 values).

The replay is causal: day D calls `flex_shadow.shadow_day_row` with the rows
of the days before D only, and `evidence_rows=[]` (the BiasCorrection evidence
stream is not replayed, so `shadow_kwh` equals `lp_kwh`; the ratio variants are
the evidence). Only production code computes values.

Outputs: `variants` (baseline, ratio, ratio2: MAE and bias in kWh/day and the
improvement versus baseline, `|lp - target| - |shadow - target|` averaged),
`quarter_metrics` (mean of the rows' own `bias_*`/`wape_*` for raw, ratio,
ratio2 and intraday, only where `base_quarters` exist), `absence` (flagged days
and baseline MAE on flagged vs unflagged days; a shadow flag, no forecast),
`daily_rows` and `backtest_baseline` (`backtest.run_backtest` with
`champion_as_issued` and `legacy`, windows 7 and 28, unchanged; days without 96
quarters and a legacy total are skipped for this part only). `assumptions.json`
records the code commit (`git rev-parse HEAD`), the shadow modules and that
`evidence_rows` is empty. The same input and seed give identical files.

Horizon: both production paths are day-ahead per-day forecasts, so this
scenario measures day-level accuracy only. There is no 24 h vs 48 h split; the
48 h horizon belongs to the LP re-plan loop scenario.

Out of scope: the shadow work of #4339, #4340, #4341, #4342, #4343, #4344,
#4347 and #4348 is not on this branch, so it is not replayed.

### Cost comparison on the re-plan loop

```
python -m tools.simulation.run beta113_vs_beta112 --shadow-days PATH --bundle BUNDLE.csv --capacity-kwh KWH --max-hours N --out DIR --seed N
```

With `--bundle` each load-forecast variant (baseline `lp_kwh`, `ratio`,
`ratio2`) is fed as the forecast-load column of the hourly re-plan loop; all
other assumption flags of the loop apply (the horizon defaults to 48 h) and
`--forecast-source` must stay `bundle`. Every variant uses the same actual
data, seed and assumptions; hour `t` always settles against the ACTUAL load and
PV. `results.cost_comparison.variants` holds `net_eur`,
`soc_corrected_net_eur`, `cycles` and `end_soc_kwh` (plus the other loop
results) per variant, and `delta_vs_baseline` the difference of each variant
to the baseline. Always read the net together with the end SoC and the
SoC-corrected net. Each variant costs one solve per simulated hour, so limit
the run with `--max-hours`.

Daily-to-hourly mapping (`variant_forecast_load`): for each UTC day D the
scale is `variant_kwh_D / lp_kwh_D` from the daily shadow row (1.0 when D has no
row or `lp_kwh_D <= 0`). The variant forecast load of every hour of D is the
bundle's forecast-load value of that hour times the scale; the baseline is the
bundle column unchanged. The rows are causal (day D uses the days before D),
and the scale of D is a day-ahead value. Simplification: the series is built
per hour with the scale of the hour's own day, so the 48 h horizon of a
decision late in a day sees the next day's scale for its next-day hours.

Addback handling (`addback_handling: scaled_with_base` in `assumptions.json`):
the daily row splits `shadow = factor * lp_base + addback`. The uniform scale
applies to the total, so the addback share is scaled together with the base. A
bundle without hourly addback cannot do better; intraday shape effects of the
addback are hidden by this. `assumptions.json` also records the forecast source
per variant and the re-plan assumptions.
