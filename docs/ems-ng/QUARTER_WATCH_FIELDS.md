# Quarter watch fields

Field names of the daily quarter watch in the diagnostics. They are stable:
a rename is a breaking change for the daily report check.

## `plan_execution.hold_divergence`

Per local day, how often plan and reality diverge in quarters where the plan
carried no battery command. A quarter has no battery command exactly when
`translate.step_has_no_battery_command` is true for its step: the row action is
`hold` or `self_consume`, or it is a `charge` row with `not_executable` set.
Export and curtail rows never count, nor does an executable charge row.

| Field | Unit | Meaning |
| --- | --- | --- |
| `days` | map | Local date (`YYYY-MM-DD`, the date of the quarter start) to the counters below. At most 7 days are kept; the oldest is dropped. |
| `days.<date>.quarters` | count | Closed quarters of that day without a battery command. |
| `days.<date>.battery_divergent_quarters` | count | Of those, quarters where `abs(measured battery kWh - planned battery kWh)` is above `battery_threshold_kwh` (charge positive, AC side), or where the mean absolute battery power over the quarter is above `battery_power_threshold_kw`. |
| `days.<date>.import_divergent_quarters` | count | Of those, quarters where `abs(measured grid import kWh - planned import kWh)` is above `import_threshold_kwh`. Measured import is `max(0, mean grid kW) * 0.25 h`. |
| `days.<date>.unmeasured_quarters` | count | Of those, quarters where the battery energy or the grid power could not be measured. A counter that cannot be evaluated is never counted as divergent. |
| `battery_threshold_kwh` | kWh | `HOLD_BATTERY_THRESHOLD_KWH`, currently 0.1. |
| `import_threshold_kwh` | kWh | `HOLD_IMPORT_THRESHOLD_KWH`, currently 0.1. |
| `battery_power_threshold_kw` | kW | `HOLD_BATTERY_POWER_THRESHOLD_KW`, currently 0.1. Catches a small but sustained battery flow whose energy gap stays below `battery_threshold_kwh`. A quarter without battery samples is unmeasured and never divergent. |

A divergence exactly at the threshold is not counted; only a larger one is.
The thresholds are constants in `ems/insight/plan_execution.py`.

The other keys of `plan_execution` (`quarters`, `mean_abs_deviation_kwh`,
`mean_signed_bias_kwh`, `unmeasured_quarters`, `mean_abs_power_error_kw`,
`mean_grid_kw`, `median_first_response_s`) are unchanged.

## `hold_execution`

Top-level diagnostics block: one entry per executed explicit hold quarter
(mode 2 with power 0 written), so a snapshot can show whether the battery was
really held. In memory only; at most 96 entries, oldest first, the oldest drops.

| Field | Unit | Meaning |
| --- | --- | --- |
| `quarters` | list | The entries below. |
| `quarters[].quarter_start` | ISO UTC | Start of the plan quarter. |
| `quarters[].written_mode` | number | Dispatch mode written (2). |
| `quarters[].written_power_w` | W | Dispatch power written (0). |
| `quarters[].written_cutoff_pct` | % | Discharge cutoff written with the hold. |
| `quarters[].readback_battery_power_w` | W | Mean read-back battery power over the quarter (charge positive); null when it was never read. |
| `quarters[].soc_start_pct` | % | First SoC read-back of the quarter. |
| `quarters[].soc_end_pct` | % | Last SoC read-back of the quarter. |
| `quarters[].held` | bool | `abs(readback_battery_power_w) <= HOLD_HELD_MAX_ABS_W` (300 W, `ems/execution/hold_execution.py`); null when the read-back is null. |
