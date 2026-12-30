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

Included and replayed: the work of #4339, #4341, #4342 and #4343 is on this
branch and the harness replays it (ratio2 factors, absence flag, intraday
replay and the flagged-day counts).

On the branch but not replayed: #4340, #4344, #4347 and #4348 are on this
branch, but this harness does not replay them. #4340 and #4347 change the
production plan load, #4344 the learning data persistence and #4348 the
production monitoring basis (base-load champion storage, pooled window bias),
not the day-level forecast comparison.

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

## Scenario: regime replay (netting_2026 vs post_netting_2027 vs beta.113)

```
python -m tools.simulation.scenarios.regime_replay --dump PATH --i-confirm-copy --out DIR --days 2026-12-26,2026-12-27 --capacity-kwh KWH [--force-regime {netting_2026,post_netting_2027,both}] [--supplier frank-energie --contract dynamic] [--allow-unconfirmed-markup] [--seed N]
```

Replays the planner of this line with the hourly loop of `replan.py` under the
two real regimes and sets the result next to the recorded beta.113 decisions of
a private dump copy (`dump_reader` layout; `actuals.json` is required). `--out`
inside a git tree is refused before anything is read or written. The live Home
Assistant is never contacted: the dump is a copy and the module imports neither
Home Assistant nor a network library.

- **Purchase markup must be confirmed**: production does not price an
  unconfirmed, valueless or absent `purchase_markup` (`missing_mandatory_kinds`),
  so the tool raises instead of inverting the 2026 price with margin 0. The
  bundled Frank 2026 profile is unconfirmed, so it needs
  **`--allow-unconfirmed-markup`** (`allow_unconfirmed_markup=True`): the stored
  value is then counted as an assumption and `results.markup_basis` is
  `unconfirmed_assumed` (else `confirmed`); such a report is not a production
  price. A valueless or absent markup still raises. Other unconfirmed component
  kinds stay ignored. No registry status changes.
- **Regimes** are the production names `netting_2026` and `post_netting_2027`
  of `ems.tariffs.gate`, not the harness `flat/dynamic` price shapes. They are
  forced without patching production: the market prices are priced through
  `AllInPriceService` with the registry profile once on the real dates and once
  on the dates +7 days (26-12 -> 2-1-2027, 27-12 -> 3-1-2027, same weekday), so
  energy tax, VAT, supplier profile and feed-in rules are the real 2027 ones.
  The scenario asserts the gate's public `regime_of` rule for both sets. The shift keeps
  the weekday but not the calendar day type (2-3 January are not holidays).
- **`--force-regime`** (`netting_2026`, `post_netting_2027` or `both`, default
  `both` = unchanged output) selects which regime(s) get an LP replay; the
  hourly rows, the explanation and `tariff_regime` in `assumptions.json` hold
  only the selection. Prices of both regimes are always computed, because the
  recorded beta.113 baseline is valued under both. `assert_regimes` keeps
  checking both date sets (real dates `netting_2026`, shifted dates
  `post_netting_2027`) whatever the selection. The +7-day shift approximates
  2027 prices; it is not a forecast.
- **Private data**: the dump is a private read-only copy kept outside the
  repository, and `--out` must be outside any git tree. No dump and no output
  of a real run is ever committed; tests use a synthetic fixture.
- **Market price**: the dump keeps the all-in import price of beta.113 (2026
  rules). It is inverted to the market price with the same price service (the
  price is affine in the market price), then priced under both regimes.
- **Resolution is hourly**: the four quarter all-in prices of an hour are
  averaged into the hourly import and export price of the loop; the recorded
  quarter decisions are summed per hour. A quarter variant is a later issue.
- **Forecast** is `perfect` (actual load and PV; the dump keeps no forecast),
  start SoC and the other assumptions are in `assumptions.json`
  (`tariff_regime`, wear, efficiency, reserve rule, horizon, forecast source,
  period, seed, `date_shift_days`).
- **Table** (`results.json` -> `hourly_rows`, private): per hour, for
  `netting_2026`, `post_netting_2027` and `recorded`: action, kWh (charge
  positive), EUR and `alt_eur`, the EUR of the financial alternative (doing
  nothing for a charge or discharge; the better full-power move for a hold).
  EUR is cash minus wear plus the end-SoC value of the SoC change, with actual
  load and PV, the same settlement for every column.
- **Explanation** (`results.json` -> `explanation`, aggregates only): per day
  and regime, `total_delta_eur` = replay minus beta.113 at the prices beta.113
  ran on, split into `price_regime` (beta.113 valued at this regime's prices
  minus at its own) and one category `<recorded>_to_<replayed>` per action
  change; the categories sum to the total (asserted, tolerance 1e-6, residual
  reported). `alternatives` holds, per kind (`export`, `hold`), the decision
  EUR, the alternative EUR and the difference.

Only the aggregate explanation goes in a PR; the per-hour table stays in the
private out directory.
