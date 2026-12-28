# Benchmark 2026 under the 2027 rules

## Prices (input)

Public NL day-ahead quarter-hour prices for 2026 (EUR/kWh excl. VAT), with the
script that fetches them. Source, licence, fetch time, checksum and cross-check
are in `prices/FETCH.md`. Price data: energy-charts.info (CC BY 4.0).

Re-fetch (standard library only, Python 3.11+, repository root):

    python benchmarks/2026-under-2027/scripts/fetch_prices.py --start 2026-01-01 --end 2026-12-27 --out benchmarks/2026-under-2027/prices/prices_nl_2026_q.csv --crosscheck-days 12

Test (offline): `pytest benchmarks/2026-under-2027/tests/test_prices.py`

No household data lives here. ENTSO-E is optional and its token only comes from
the environment, never from a file.

## Tariffs (2027 cost module)

The 2027 tariff cost module reads the tariff registry; its assumptions (including
the VAT treatment of the tax reduction) are in `assumptions.md`.

Test (offline): `pytest benchmarks/2026-under-2027/tests/test_tariffs_2027.py`

## Modelled period (2026-01-01 to the first measured quarter)

The home has no measured statistics before 2026-03-12 17:00 UTC, when the
battery counters start at 0. **Working assumption:** the battery (and its
counters) was commissioned around that date; the cause of the gap is not
confirmed. The benchmark simulates the battery itself, so the period only needs
`house_load` and `pv` per quarter. `scripts/model_gap.py` models those two from
public KNMI weather plus parameters fitted on the private measured data
(standard library only). Every modelled quarter has `simulated=1`.

Commands (bundle from `build_bundle.py`; weather, report and merged bundle
outside git):

```
python benchmarks/2026-under-2027/scripts/model_gap.py fetch --out /scratch/gap/knmi_260.csv
python benchmarks/2026-under-2027/scripts/model_gap.py run --bundle OUT/bundle_15min.csv --weather /scratch/gap/knmi_260.csv --out /scratch/gap/model [--modelled include|exclude]
python benchmarks/2026-under-2027/scripts/run_benchmark.py --bundle /scratch/gap/model/bundle_model_15min.csv ...
pytest -p no:cacheprovider -o addopts="" benchmarks/2026-under-2027/tests/test_model_gap.py
```

- **Weather.** KNMI hourly data, station 260 (De Bilt), `T` (0.1 C) and `Q`
  (global radiation, J/cm2, hour-ending UTC). The fetched CSV is not committed;
  `weather/FETCH.md` holds the source, request and sha256. KNMI publishes with a
  lag (the file ended 2026-12-25), so the last measured days are not in the fit.
- **House load per local day** = `a + b * HDD`, HDD = max(0, 18 - mean of the 24
  hourly temperatures). The day total is spread with a profile per (workday or
  weekend, local hour), the weighted mean of the measured days, normalised to 1.
  The modelled period needs weather for every hour of each local day.
- **PV per hour** = `k * Q`, through the origin; the hour is split over the
  quarters with the same solar weights as the measured data (`disaggregate.py`).
- **Fit.** Weighted least squares over the full measured local days (24 hours
  with weather; DST days drop out). Cold days (Nov, Dec, March after the 12th)
  weigh `--cold-weight` (default 3) because the gap months are heating months.
- **Uncertainty.** `model_report.json` has a leave-one-local-month-out
  cross-validation: per month the error of the monthly house-load and PV total
  (`cv`, in % and kWh) and the mean absolute error over the months
  (`uncertainty`). That is the real error of a modelled month, not an estimate.
  The fit is one linear model for the whole year: one `k` for all seasons and a
  load that only depends on temperature (an EV, boiler or holiday is noise).
- **Merge.** Gap quarters come first (`simulated=1`), then the measured lines
  verbatim (`simulated=0`). The gap ends exactly at the first measured quarter
  and starts at 2026-01-01 00:00 local (so January is a complete local month);
  a bundle that already has a `simulated` column is refused. In the modelled
  rows `ev`, `boiler` and `airco` are 0 (not modelled; `base_load` = house load)
  and `grid_*` and `house_metered` are empty. `--modelled exclude` writes the
  measured bundle byte for byte.
- **Report.** `run_benchmark.py` marks each month with `modelled` (any simulated
  quarter), `modelled_quarters`, `house_kwh` and `pv_kwh`. A modelled month is
  never a headline month. `annual` has `measured_only`, `modelled` and
  `full_year` (complete months, measured and modelled) next to the existing
  views, so the report can show the modelled months separately.
- **Possibility, not a request:** hourly grid data (P1 or grid operator) for
  January to March 2026 would allow checking or scaling the modelled load and
  would make the figure more accurate, because net import and export would then
  be measured instead of modelled.

## Home data pipeline

Turns private Home Assistant long-term statistics (hourly) into a quarter-hour
bundle for the benchmark. The repo is public: it holds the scripts, a generic
example mapping, a seeded synthetic fixture and the manifest *format*. The
measured data, the real entity ids and the real manifest stay outside git.

### Commands

Synthetic fixture (seeded, includes 5-minute truth), build, tests:

```
python benchmarks/2026-under-2027/fixtures/make_synthetic.py /tmp/bm-fixture --seed 7 --start 2026-03-27 --days 5
python benchmarks/2026-under-2027/scripts/build_bundle.py --data /tmp/bm-fixture --config /tmp/bm-fixture/ids.json --out /tmp/bm-out --five-minute /tmp/bm-fixture/five_minute.csv
pytest -p no:cacheprovider -o addopts="" benchmarks/2026-under-2027/tests/test_bundle.py
```

Real run (paths outside git; `--out` inside a git tree is refused, so are
`--data` and a non-example `--config`):

```
python benchmarks/2026-under-2027/scripts/build_bundle.py --data PRIVATE_DIR --config PRIVATE_IDS.json --out OUT_DIR [--five-minute PRIVATE_5MIN.csv]
```

`--data` is searched recursively for `statistics.json` (HA
`recorder/statistics_during_period`, period `hour`). Several quarter blocks may
sit side by side; overlapping hours are taken once (first file wins).

### Mapping (`config/statistic_ids.example.json`)

`entities` maps a statistic id to a `role` and a `unit` (kWh, Wh, MWh), read via
`experiments/twin/twin/loaders.py:load_mapping`. Roles: `pv`, `house_load`
(required), `ev`, `boiler`, `airco`, `grid_import`, `grid_export`,
`battery_charge`, `battery_discharge` (optional, several entities per role are
summed). The default derived house load needs all four balance roles
(`grid_import`, `grid_export`, `battery_charge`, `battery_discharge`): a mapping
without them is refused, because a missing battery role would silently count as
0 kWh. `--allow-missing-battery-roles` is the explicit opt-out for a home without
battery; it lists the roles in `battery_roles_missing` (report and manifest). `site` (lat/lon, default De Bilt) steers
the solar curve; `timezone` (default Europe/Amsterdam) the per-quarter report.

### Method and assumptions

- Cumulative counters: the hourly `change` of the statistics row. A missing
  `change` is a gap; a negative one is clipped to 0 and counted
  (`negative_changes`).
- **House load source** (`--load-source derived|metered`, default `derived`). The
  metered house-consumption counter is not reliable per hour (it goes negative
  while the battery exports and has counter spikes), so by default the hourly
  load is the energy balance `import - export + pv + discharge - charge` (P1
  import and export; battery power = discharge - charge), clipped at 0. The
  metered value is kept only as the diagnostic column `house_metered_kwh` (raw,
  can be negative). `metered` uses the metered counter, clipped at 0. An hour
  where a mapped balance role (P1 or battery) has no value falls back to the
  metered value (counted in `metered_fallback_hours`; `battery_missing_hours`
  counts those caused by a battery role). Per local month
  `report.json` and `data-manifest.json` record `load_source` and `months`:
  `load_clipped_hours`/`load_clipped_kwh` (derived or metered load below 0, set
  to 0), `spike_hours_replaced` (metered hour above 50 kWh, replaced by the
  derived value instead of dropping its quarters), `metered_negative_hours`,
  `metered_fallback_hours` and the residual `metered - derived` statistics
  (`residual_mean_kwh`, `residual_mean_abs_kwh`, `residual_max_abs_kwh`,
  `residual_over_1kwh_hours`; spike hours excluded). The runner drops a quarter
  with a negative load, like one with an impossible high load, and counts it in
  `quarters_negative_load` (a month with such a quarter is not `complete`).
- Known limitation: the hour-to-quarter split is flat. The derived load of an
  hour is spread evenly over its four quarters, so intra-hour peaks (and the
  battery action inside an hour) are smoothed.
- `base_load = house_load - ev - boiler - airco` per hour; negative values are
  clipped to 0 and counted (`clipped_hours`, `clipped_kwh`, and the stdout line
  `base_load_clipped: ...`). The pipeline assumes the house-load counter includes
  those loads; the clip count is the sign check.
- Hours without `pv` or `house_load` are dropped (reported as gaps). An hour
  missing for an optional role counts as 0 for that role and is reported.
- Hour to quarter (`scripts/disaggregate.py`): PV by `max(0, sin elevation)` at
  the quarter midpoint (flat when the sun is down), every load and grid series
  flat. Quarters sum to the hour. Timestamps are UTC, so a local DST day has
  92 or 100 quarters.
- Outdoor temperature: hourly KNMI file in `experiments/twin/data/weather/`,
  linearly interpolated; empty after the end of that file (`temp_missing_rows`).
- Margin: with `--five-minute` (CSV `timestamp` UTC + `<role>_kwh` columns) the
  disaggregation of each complete hour is compared with the 5-minute truth per
  quarter (`margin_report.json`: MAE, RMSE, max error, MAE as % of the mean
  quarter energy).

### Outputs (in `--out`, private)

`bundle_15min.csv`, `report.json` (aggregates only, checked with
`check_sim_output`), `margin_report.json`, `data-manifest.json` (role names,
bytes, rows, period, sha256; format in `config/data-manifest.schema.json`).
`.gitignore` here ignores `private/`, `*.private.*` and these outputs.

`scale` (optional, per entity, default 1.0) multiplies the hourly kWh; use it
for a calibration factor that lives in the private mapping.

### Reading the report

`coverage` lists, per role and calendar quarter, hours present and missing and
the gap runs. A role whose sensor did not exist yet (an optional role with 0
hours present in a quarter) is zero-filled, so its load stays inside
`base_load`: check the coverage before reading the base load of that quarter.
`negative_changes` counts counter decreases that were clipped to 0.

## Strategy runner

Simulates the battery under the 2027 rules for S0 (no battery), S1
(inverter-default self-consumption), S2 (maximal PV self-consumption) and R (the
perfect-foresight upper bound), per local month and per year. Definitions, the
no-lookahead rule, the end-SoC valuation and the sensor-presence choice are in
`assumptions.md` (section "Strategy runner").

Installation parameters come from a private calibration file
(`--calibration`); git only holds `config/calibration.example.json` with generic
values (tests and this README use it). `--out` and a non-example `--calibration`
inside a git tree are refused.

```
python benchmarks/2026-under-2027/scripts/run_benchmark.py --bundle OUT_DIR/bundle_15min.csv --calibration PRIVATE_CAL.json --out RUN_DIR --jobs 4 [--sensor-start ev=2026-06-21] [--sensor-start boiler=2026-09-05] [--fixed-monthly 7.00]
pytest -p no:cacheprovider -o addopts="" benchmarks/2026-under-2027/tests/test_runner.py
```

Needs `highspy` and `numpy` (the integration's pin). Months run in parallel
(`--jobs`); a full year takes seconds.

Outputs (aggregates only, checked with `check_sim_output`): `results.json`,
`monthly.csv`, `annual.csv`. Per strategy and month: total cost, variable cost,
wear, fixed items, import/export kWh, cycles, start/end SoC, residual kWh and its
value, adjusted cost, plus `energy_tax_owed_eur` (import kWh x registry energy tax x
(1 + VAT)), `tax_reduction_eur` (the full reduction, pro rata, credited as a fixed
item and NOT capped by the tax owed) and `reduction_exceeds_tax_owed` (reduction >
tax owed; per month and, summed pro rata, over the run period in `annual`).
Every 2026 quarter is priced with the 2027 supplier profile (markups included);
only its timestamp drives DST and local time. `annual.complete_months` sums the complete months;
`annual.headline` leaves out the months flagged `sensor_gap_roles` (EV or boiler
sensor started later, zero-filled before). Read `gap_to_perfect_foresight_eur`
on the adjusted cost.

## Planner versions (S3-S5)

`scripts/run_planners.py` replays the real Alpha EMS planner LP of two git refs
over the same months, tariffs, physics and equal-end-SoC accounting as the runner
core (S0-S2 and R are recomputed with the same calibration).

```
python benchmarks/2026-under-2027/scripts/run_planners.py --bundle OUT_DIR/bundle_15min.csv --calibration PRIVATE_CAL.json --out RUN_DIR --s3-ref <live ref or sha> --s4-ref <newest ref> --jobs 8 [--cadence-q 4] [--months 2026-04] [--only S3,S4]
python benchmarks/2026-under-2027/scripts/run_planners.py --time-replan ...   # solve time of single re-plans
pytest benchmarks/2026-under-2027/tests/test_planner_versions.py
```

Assumptions (all of them also stand in `results.json`):

- Version loading: every ref gets its own detached temporary worktree
  (`planner_versions.py`); the planner (`ems.optimizer.model`, `terminal`,
  `assets.battery`, `assets.pv`) is imported from there, in worker processes
  started with `spawn`, never from the working tree. The commit sha of each
  version is in `results.json`. The tariff registry (cost scoring) is read in the
  parent process only. The release tag `v1.0.0-beta.113` does not exist in a
  clone without tags: pass the release commit sha instead.
- What is replayed: the production LP and its `Problem`, not the coordinator loop
  (no HA inputs, write paths or comfort loads; the metered house load is one
  total). Fields a version does not know are dropped and recorded
  (`dropped_fields`).
- Resolution and cadence: quarter-hour steps, horizon 48 h (S5: 24 h), re-plan
  every `--cadence-q` quarters (4 = hourly). The plan is executed open loop in
  between against the real load and PV, then clamped by the runner physics.
- Prices: only through `PriceView` (D+1 visible from 13:00 local). A quarter that
  is not published at decision time gets the price of the same time on the latest
  earlier day that is (persistence); the real price never enters the plan.
- Forecast of load and PV (no historical forecast exists): `noisy` (default)
  is the actual value times a seeded log-normal error (sigma 0.25, seed
  20261227, one draw per quarter, independent of the decision time). This is a
  noisy oracle: optimistic about the forecast, not causal in shape. `profile`
  is fully causal: the mean of the same quarter on the 7 (load) or 3 (PV) days
  before the decision. A forecast load above the grid limit plus forecast PV is
  capped (else the LP is infeasible whatever the SoC).
- Terminal value: flat slope = min(25th percentile of the horizon import prices,
  mean of the last 7 days) x discharge efficiency, so the plan does not dump the
  battery at the end of the horizon.
- Reserve: the stock `run_planners.py` reads the calibration's `reserve_frac` as
  the winter reserve (local months Nov-Mar) and uses the hard floor (`floor_frac`)
  in other months; it applies this to S0-S2 and R as well. It reaches the planner
  as `emergency_floor_frac`, the floor as `min_soc_frac`. Published figures do not
  use this rule (see "Annual table"). The planner's AC limit,
  grid import limit and power limits come from the calibration; the LP gets the
  calibration wear rate per DC kWh discharged, as the production LP and the
  scoring count it (`scripts/planner_versions.py`, pinned by
  `test_lp_wear_equals_the_scoring_wear_per_discharged_kwh`). Before commit
  `57f5be6` it got half that rate: planner results (S3, S4, S5) computed before
  it are void and must be re-run.
- Minimum trade margin: the planner field `hurdle_eur_kwh` (margin on grid
  charging); S5 variants 0.02 and 0.05 EUR/kWh.
- Equal end SoC: as in the runner core. A causal strategy keeps its own end SoC;
  the residual is valued at the month's average import price
  (`adjusted_cost_eur`); the table shows the adjusted cost and the residual.
- The 2027 tariff correction is in this branch: every 2026 quarter is priced with
  the 2027 profile incl. the markups (`scripts/tariffs_2027.py:150`, commit
  `7f2735a` on `agent/benchmark-2026`), pinned by
  `tests/test_tariff_correction_2027.py`; the figures include the markups and
  the energy tax owed.
- S4 equals S3 while the beta.116 optimizer options are default-off: both run the
  same LP and differ only in the code ref. Measured: the private `s4.json` (hard end
  SoC, `--end-soc-frac 0.5`) equals the private `s3.json` in every monthly and
  total field (sha256 of both in `results/MANIFEST.md`). The S5 variants (horizon, margin,
  forecast, sigma) therefore run on the `s4` ref.

## Annual table (`combine_results.py`)

Each group of strategies (reference, s3, s4, variants, joint; the old names
base, s0 and s4s5 are accepted as aliases) runs over the whole
year in one continuous timeline on the merged bundle (`model_gap.py`) and writes one
`<group>.json` in the shape of `results.json` (monthly entries with
`modelled`, `complete` and the strategy rows), plus `split_proof.json` and
`sensitivity.json`, into a directory outside git (`$BENCH_PRIVATE_RESULTS`, or the
git-ignored local copy in `results/`). The combiner never stitches periods of different runs:
the same (month, strategy) in two groups must agree. A missing group or file is
listed as missing.

```
python benchmarks/2026-under-2027/combine_results.py --results-dir RESULTS_DIR --out OUT_DIR
pytest -p no:cacheprovider -o addopts="" benchmarks/2026-under-2027/tests/test_combine_results.py
```

Views as in the runner: `measured_only` (complete, not modelled months), `modelled`
and `full_year`; the measured-only view is scaled linearly to 365 days, the full
year likewise for its uncovered days, and the sensitivity range comes from
`sensitivity.json` (its `annual_eur` block, `case -> strategy -> number`). Every data group must declare
`calibration_sha256` equal to the pinned sha256 of the canonical calibration
(`scripts/calibration_source.py`; no file needed, `--calibration` compares with
another file instead); a group without it or with another hash is
listed as "calibration not proven" and kept out of the totals (own section).
The result files are aggregates that pass `check_sim_output`, but they are derived
from the household's private meter data, so they stay outside git:
`results/MANIFEST.md` records the sha256 of every private result file instead of
its content, and lists the official EUR figures. The runner scripts live in
`runners/`. `tests/test_results_privacy.py` fails when a tracked file under
`results/` holds a raw result key or when any `.py` file sits under `results/`.

### Final table (private `combined.json` and `combined.md`)

The official figure per strategy is the whole single trace (2026-01-01 up to the
last bundled quarter in December, 360.71 days, every month including the partial
December). It must equal the group file's `annual.totals`. All planned-battery
runs use the hard end SoC (end = start, `--end-soc-frac 0.5`). S1/S2 are
rule-based and end at 80 % of the start SoC, valued in the adjusted column. Kind
`causal` = forecasts from the past only (what an EMS could have realised); `noisy
oracle` = forecast is the actual future x a log-normal error (sigma 0.25, a
what-if for forecast quality); `theoretical` = (near-)perfect foresight. Net
cost in EUR under the 2027 tariffs, wear included:

| Strategy | Kind | Total (official) | vs S0 | vs S1 | Gap to perfect foresight | Cycles |
|---|---|---:|---:|---:|---:|---:|
| S0 no battery | causal | 1203.25 | 0.00 | +286.72 | +530.35 vs R | 0.0 |
| S1 inverter-default self-consumption | causal | 916.53 (adjusted 917.17) | -286.72 | 0.00 | +243.63 vs R | 85.5 |
| S2 maximal PV self-consumption | causal | 916.53 (adjusted 917.17) | -286.72 | 0.00 | +243.63 vs R | 85.5 |
| S3 planner beta.113 | causal | 827.42 | -375.83 | -89.10 | +154.53 vs R | 155.9 |
| S4 programme head (ems-beta116 defaults) | causal | 827.42 | -375.83 | -89.10 | +154.53 vs R | 155.9 |
| S5-profile (= S3 settings) | causal | 827.42 | -375.83 | -89.10 | +154.53 vs R | 155.9 |
| J_causal battery + boiler | causal | 822.68 (adjusted 822.62) | -380.57 | -93.84 | +155.48 vs J_perfect | 155.1 |
| S5-h24 (24 h horizon) | noisy oracle | 769.39 | -433.86 | -147.14 | +96.49 vs R | 164.9 |
| S5-m002 (hurdle 0.02) | noisy oracle | 767.17 | -436.08 | -149.36 | +94.27 vs R | 150.5 |
| S5-m005 (hurdle 0.05) | noisy oracle | 778.20 | -425.05 | -138.32 | +105.31 vs R | 138.7 |
| S5-zero (hurdle 0, 48 h) | noisy oracle | 767.71 | -435.54 | -148.82 | +94.81 vs R | 164.3 |
| R perfect foresight | theoretical | 672.90 | -530.35 | -243.63 | 0.00 | 160.3 |
| S5-sigma0 (forecast error 0) | theoretical | 679.27 | -523.97 | -237.25 | +6.38 vs R | 160.8 |
| J_perfect_foresight_theoretical | theoretical | 667.20 | -536.05 | -249.32 | 0.00 | 159.3 |

Per month, wear, end SoC and the sources' sha256 are in the private `combined.md`.
SUPERSEDED / non-official: the free-end figures (S3/S4/S5-profile 828.43,
residual-corrected 826.32, and the other free-end variants). The combiner lists them
apart in `combined.md` under "Non-official figures". They never replace the
official figures above.

Reproduce (no simulation is re-run; the combiner only reads the private group
files):

```
python benchmarks/2026-under-2027/combine_results.py --results-dir "$BENCH_PRIVATE_RESULTS" --out /scratch/combined
```

`tests/test_combine_results.py::test_committed_combined_files_are_reproduced_byte_for_byte`
checks that this command reproduces the private `combined.json` and `combined.md`
(their sha256 is in `results/MANIFEST.md`); it skips without the private files.

Reserve in published figures: they come from the continuous wrappers
(`runners/run_continuous*.py`), which apply the calibration's
`reserve_frac_winter` for local Nov-Mar and its `reserve_frac` for Apr-Oct, by date, inside one timeline. The
stock `scripts/run_planners.py` (`reserve_frac` in winter, `floor_frac` otherwise)
and `scripts/run_benchmark.py` (one `reserve_frac` all year) are not used for
published numbers; do not mix their output with the wrappers' for one strategy.
A group file without `monthly` (a status note such as `{"status": ..., "reason":
...}`) is listed as a note only; the private `s4.json` is a full data file.

Calibration: every published run uses the canonical calibration with sha256
`1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff`. It holds the
installation's specifications (battery, inverter and grid limits, efficiencies,
reserve and floor, wear, EV and boiler), which is household data (D-0487/D-0488),
so it is NOT in git: the scripts read it from `--calibration <path>` or the
`BENCH_CALIBRATION` environment variable, check its bytes against the pinned hash
(`scripts/calibration_source.py`) and stop with an explanation when it is missing
or different. `config/calibration.example.json` documents the structure with
fictional values: `reserve_frac` is the Apr-Oct reserve, `reserve_frac_winter` the
reserve in `reserve_winter_months` (both read by `run_continuous.py`; the stock
loader ignores the extra keys), `end_soc_frac`, the `flex` section of the joint run
and the wear rate per DC kWh discharged. Runs record `calibration_file` (the label
`config/calibration.2026.json`, its former place in this folder, so re-runs
reproduce the committed files) and `calibration_sha256`; the hash and the tariff
proof are in `results/MANIFEST.md`. `tests/test_calibration_source.py` fails when
any `config/calibration*.json` other than the example is tracked. Tests run on the
example; the test of the real file runs only with `BENCH_CALIBRATION` set.

## EV and boiler flexibility

`scripts/flex_loads.py` models the car and the heat-pump boiler as flexible loads
(plug-in window, comfort band, weekly legionella cycle, shared grid limit);
`scripts/run_flex_baseline.py` reports their measured and simulated cost per month
under the 2027 tariffs. Specifications live in the `flex` section of the private
calibration; assumptions, commands and limits are in `flex_assumptions.md`.
