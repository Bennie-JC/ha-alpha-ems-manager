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
