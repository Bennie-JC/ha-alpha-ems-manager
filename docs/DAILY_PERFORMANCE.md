# Daily performance tool

`tools/daily_performance.py` measures how well the planner did over one 24 h
window (17:00 to 17:00 Europe/Amsterdam). It is offline: it reads files only,
opens no network connection and never talks to Home Assistant. Integration
code is imported through `tools/daily_performance_lib/bootstrap.py`, which
registers stub parent packages so `ems.*` imports without `homeassistant`.

## Usage

```
python tools/daily_performance.py \
  --window-start 2027-03-10 \
  --start-diagnostics diag_start.json \
  --statistics stats.json --entity-map entities.json \
  --prices prices.json --history /path/outside/repo/history.jsonl
```

Options: `--end-diagnostics`, `--later-diagnostics` (repeatable),
`--battery-capacity-kwh`. `--window-start` is a local date (that day 17:00) or
an ISO time (naive means local). A DST window has 92 or 100 quarters; this is
reported as the quality flag `dst_window:<n>`.

## Snapshot mode

Without `--start-diagnostics` the tool reads the finance history that the
diagnostics publish (`finance_days`) and a plan snapshot, and writes a report
table and chart data. No hand calculation is needed. Example (synthetic names):

```
python tools/daily_performance.py \
  --snapshot-dir snapshots/ --snapshot-time 2027-03-10T17:30:00+01:00 \
  --report-out report.md --chart-out chart.json
```

Arguments (`--help` lists them):

- `--snapshot-dir`: files `plan_<ISO>.json` and `current_<ISO>.json`
  (diagnostics; the newest of each), or both `--plan-snapshot` and
  `--current-snapshot` instead. The two forms cannot be mixed.
- `--snapshot-time` (required): when the snapshot was taken. ISO with offset; a
  naive value means Europe/Amsterdam.
- `--plan-snapshot-time` (optional): default 16:30 local (30 min before the window start; the output states the offset) on the day of
  `plan_meta.generated_at`.
- `--report-out`, `--chart-out` (required): markdown table and chart JSON. The
  chart holds `dates` and `series` with `actual`, `baseline`, `plain`,
  `planned`, `optimum`, `missed` per day (`null` when unknown).
- `--statistics`, `--entity-map`, `--prices`: all three or none. None means no
  hindsight optimum (quality flag `optimum_skipped_no_inputs`). `--window-start`
  defaults to 17:00 local on the day of the plan snapshot.
- `--history`: optional finance day rows (JSON or JSON lines); default is
  `finance_days` of the current snapshot. Snapshot mode never appends to it.

Invalid combinations exit 2 with a message: `--start-diagnostics` together with
any snapshot argument (including `--report-out`/`--chart-out`);
`--snapshot-dir` with `--plan-snapshot`/`--current-snapshot`; only one of
`--plan-snapshot`/`--current-snapshot`; a partial statistics group; a missing
`--snapshot-time`, `--report-out` or `--chart-out`. Legacy mode keeps all its
required arguments.

Time handling: every time is printed as local time with zone name and UTC
offset (for example `2027-03-10 17:30 CET (UTC+01:00)`), together with the
snapshot time; internally all instants are UTC (`zoneinfo`), so 17:30 local is
16:30 UTC in winter and 15:30 UTC in summer. A plan whose
`plan_meta.generated_at` is later than `--snapshot-time` is refused (exit 2,
`plan_after_snapshot`). A plan snapshot without `plan_meta.generated_at` is
flagged `plan_time_unknown`. The table shows the assumptions (round trip,
wear) and per day the efficiency source.

## Inputs

- Diagnostics JSON: `insight.plan_net_cost_eur` (PLANNED, import + export +
  wear), else the summed `lp_plan_series` quarters
  (`import_kw * 0.25 * import_price - export_kw * 0.25 * export_price`).
  `battery_capacity.value_kwh` is the capacity. Later diagnostics give
  `planned_current_eur`: per quarter the newest plan that existed then.
- Statistics JSON (recorder export): `{statistic_id: [{start, sum|change|state}]}`
  in kWh (battery SoC as `state` in percent). Cumulative sums become per-quarter
  deltas (include one row before the window). Hourly rows are spread evenly over
  their quarters (`resolution_hourly:<name>`).
- Entity map JSON: `grid_import` (required), `grid_export`, `battery_charge`,
  `battery_discharge`, `pv`, `load`, `battery_soc`. Example:

```json
{"grid_import": "sensor.syn_grid_import", "grid_export": "sensor.syn_grid_export"}
```

- Prices JSON: `[{"start": "<ISO>", "import_eur_kwh": 0.3, "export_eur_kwh": 0.1}]`
  per quarter.

## Output

`planned_eur`, `actual_eur`, `baseline_eur`, `actual_minus_planned_eur`,
`optimum_eur` (`null` unless the optimum ran), `battery_throughput_kwh` (DC
charge + discharge) and `battery_losses_kwh` (charge - discharge - change in
stored energy). One JSON line with a `schema` field and the window start is
appended to the history file (never overwritten; deduplicate by window start
when reading). A markdown table goes to stdout.

ACTUAL is the measured grid import and export under the contract model: 2026
with netting, 2027 onward without (`ems/comparison/netting.py`,
`ems/tariffs/rules.py`). The no-battery baseline is the same cost with house
load minus PV through the grid. PLANNED includes battery wear; ACTUAL is cash
flow only, so part of `actual_minus_planned_eur` is that wear.

Gaps, short windows and missing entities are never filled: they appear as
`quality` flags (`statistics_gap:<name>:<n>`, `missing_entity:<name>`,
`price_gap:<n>`, `baseline_from_balance`, `losses_unavailable`,
`planned_unavailable`). Exit code 2 means unusable input (no statistics).

## Hindsight optimum

The repo's own LP (`ems/optimizer`, HiGHS through `highspy`) runs over the
window with the measured house load, PV and the prices as a perfect forecast
(`Problem` + `solve_plan`, imported through the stub bootstrap, so it also runs
without Home Assistant). Flexible loads are not modelled: the measured load is
fixed. Without `highspy` the tool still exits 0 with `optimum_status:
unavailable` and `optimum_eur: null`. Export prices are clamped to the import
price. `optimum_eur` itself has no netting credit (flag
`optimum_netting_approximation` in 2026), so it is not comparable with
`actual_eur`; both stay unchanged.

### Common cost basis

For a like-for-like comparison the record also has basis fields. Both the
measured flows and the LP flows are priced with the same clamped export price
`min(export, import)` per quarter, through the same netting rules
(`cost.window_cost`: credit before 2027-01-01, 0 after), and both carry wear at
the resolved rate on their DC discharge:

- `actual_basis_eur = actual_basis_cash_eur - actual_basis_netting_eur + wear_actual_eur`
- `optimum_basis_eur = optimum_basis_cash_eur - optimum_basis_netting_eur + wear_opt_eur`
- `wear_actual_eur = rate x` measured DC discharge, `wear_opt_eur = rate x`
  `optimum_dc_discharge_kwh`; `rate` is `wear_eur_per_dc_kwh` from the
  assumptions (the wear cycles option is not changed).

### Where the LP inputs come from

- Capacity: diagnostics `battery_capacity.value_kwh`, else
  `--battery-capacity-kwh`; without either `optimum_status: no_capacity`.
- Other missing inputs give `no_soc` (no start SoC), `incomplete_data` (a gap in
  load, PV or prices) or `invalid_spec: <reason>`.
- Start SoC: `--start-soc-percent`, else the `battery_soc` statistic at the
  window start. End SoC: `--end-soc-percent`, else the statistic at the window
  end. The end SoC is held at that value by a steep concave terminal value (so
  it is reached when physically possible); `--terminal-value <EUR per DC kWh>`
  replaces this with a constant terminal valuation.
- Power limits, SoC fractions, standby loss and wear are not in the
  diagnostics. `--battery-spec` is a JSON file with the `BatterySpec` field
  names `max_charge_kw`, `max_discharge_kw`, `min_soc_frac`, `max_soc_frac`,
  `standby_kw`, `wear_eur_per_dc_kwh`, plus an optional `inverter` object with
  `max_ac_kw`, `curtail_supported`, `curtail_min_price_eur_kwh`. The flags
  `--max-charge-kw` and `--max-discharge-kw` override
  the file (`--wear-eur-per-dc-kwh` as well). Everything absent uses the `BatterySpec` defaults and is listed in
  `spec_defaults_used`. Wear and efficiency come from the diagnostics first (see
  below); `wear_default_zero` is set when no source supplied wear.
- Inverter: without `inverter.max_ac_kw` the limit is `max_charge_kw +
  max_discharge_kw` (an upper bound that does not bind); `curtail_supported`
  defaults to `false`. Either case sets `inverter_assumed`.
- Gates: `--no-export` (grid export fixed at 0) and `--no-grid-charge`
  (battery charges from PV only). Default: both allowed.

### One set of assumptions

Planned, actual, the no-battery baseline and the optimum are reported under the
same round-trip efficiency and wear, read from the start diagnostics (the
planner's resolved values; the integration resolvers are not imported):

| Assumption | Diagnostics key | CLI override |
| --- | --- | --- |
| Round trip (percent) | `battery_efficiency.resolved.value` | `--round-trip-percent` |
| Wear (EUR per DC kWh discharged) | `wear_cost.value` | `--wear-eur-per-dc-kwh` |

Wear precedence: CLI, diagnostics, `--battery-spec` file, zero
(`wear_default_zero`). The output holds `round_trip_source` and `wear_source`
(`diagnostics`, `cli_override`, `spec_default`, `spec_file`, `default_zero`), an
`assumptions` block and `result_assumptions` (the echo per result) and the
markdown prints an "Assumptions" line.

- A round trip RT becomes `eta = sqrt(RT / 100)` for charge and discharge of
  every efficiency band, so charge x discharge equals RT in each band; the band
  `upper_kw` boundaries of the spec are kept. A `bands` key in a spec file is
  replaced and sets `spec_bands_overridden`.
- Without a round trip in the diagnostics the flag `efficiency_unknown` is set
  and the optimum uses the `BatterySpec` default bands (`spec_default`).
- If the efficiency or wear of the results differ the run is refused (exit 2);
  with `--allow-mismatch` it continues and sets `assumption_mismatch`.
- Self-check: when the optimum status is `ok` and `optimum_basis_eur` is higher
  than `actual_basis_eur` plus 0.01 EUR, the flag `optimum_worse_than_actual` is
  set and the tool exits with code 2 after it has written its output (history
  and markdown, or report and chart in snapshot mode with `--statistics`). The
  message on stderr names the cash, netting credit and wear of both sides.
  `--allow-mismatch` downgrades this to the flag only (exit 0).
- `--sensitivity-round-trip-percent <pct>` (for example a meter-derived value)
  adds a separate `sensitivity` object (labelled, `round_trip_source`
  `cli_sensitivity`) with its own optimum; the four main results do not change.
- When the integration package cannot be imported, planned, actual and baseline
  are still produced, the optimum is skipped (`optimum_status`
  `package_unavailable`, flag `optimum_unavailable`) and the exit code is 0.

### Reserve floor

`emergency_reserve.write_floor_percent` of the start diagnostics is applied as a
constant floor for every quarter (`reserve_profile: constant`);
`effective_min_soc_percent` is never read. The effective floor is
`max(write_floor_percent, protection_floor_percent, min_soc_frac * 100)`, so it
is never below the physical floor and the tool never changes the inverter
cutoff. Without a write floor the physical floor applies and `reserve_unknown`
is set. A different `write_floor_percent` in `--end-diagnostics` sets
`reserve_changed_in_window` (the changing floor itself is not reproduced). The
LP builder takes a per-step tuple, so a later source can feed a real profile.

### Wear and comparison

`extra_wear_eur = wear_eur_per_dc_kwh * max(0, optimum_dc_discharge_kwh -
actual_dc_discharge_kwh)` and `optimum_eur = optimum_cash_eur + extra_wear_eur`
(`wear_rule` in the output). Example with wear 0.05 and actual 2 kWh: optimum 2
kWh gives 0, 4 kWh gives 0.10 EUR, 1 kWh gives 0.

Output additions: `optimum_eur`, `actual_minus_optimum_eur`,
`actual_gap_pct_of_saving` and `planned_gap_pct_of_saving` (gap divided by
`baseline - optimum`; `null` with the flag `saving_below_threshold` when that
saving is below 0.01 EUR), `top_missed_quarters`, `optimum_status`,
`start_soc_kwh`, `optimum_end_soc_kwh`, `floor_percent`.

### Top 3 missed quarters

Per quarter: actual cash cost minus optimum cash cost (positive is missed). The
three largest are listed in descending order, each with a cause label. The
labels are heuristics, not proof; the first matching rule wins:

1. `reserve_or_gate_constrained`: actual SoC at most 1 point above the floor
   while the optimum discharges.
2. `soc_headroom`: actual SoC within 1 point of the maximum while the optimum
   charges.
3. `price_forecast_miss`: the planned import price of the start diagnostics
   differs from the actual price by more than 0.02 EUR/kWh.
4. `load_or_pv_forecast_miss`: planned house load or PV differs from the
   measured value by more than 0.5 kW.
5. `other`.
