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
| `days.<date>.battery_divergent_quarters` | count | Of those, quarters where `abs(measured battery kWh - planned battery kWh)` is above `battery_threshold_kwh` (charge positive, AC side), or, for plain hold rows only, where the mean absolute battery power over the quarter (the flow meter's charge plus discharge energy / 0.25 h) is above `battery_power_threshold_kw`. Self-consume quarters are judged by the energy gap alone, so matching self-consume discharge is not counted. Counted once the quarter is resolved from the flow meter. Counters are held in memory per day (at most 7 days, not stored in the Store), so no old data is mixed. |
| `days.<date>.import_divergent_quarters` | count | Of those, quarters where `abs(measured grid import kWh - planned import kWh)` is above `import_threshold_kwh`. Measured import is `max(0, mean grid kW) * 0.25 h`. |
| `days.<date>.unmeasured_quarters` | count | Of those, quarters where the battery energy or the grid power could not be measured. A counter that cannot be evaluated is never counted as divergent. |
| `battery_threshold_kwh` | kWh | `HOLD_BATTERY_THRESHOLD_KWH`, currently 0.1. |
| `import_threshold_kwh` | kWh | `HOLD_IMPORT_THRESHOLD_KWH`, currently 0.1. |
| `battery_power_threshold_kw` | kW | `HOLD_BATTERY_POWER_THRESHOLD_KW`, currently 0.1. Catches a small but sustained battery flow whose energy gap stays below `battery_threshold_kwh`; applies to plain hold rows only, not to self-consume rows. A quarter without a resolved meter value is unmeasured and never divergent. |

A divergence exactly at the threshold is not counted; only a larger one is.
The thresholds are constants in `ems/insight/plan_execution.py`.

The other keys of `plan_execution` (`quarters`, `mean_abs_deviation_kwh`,
`mean_signed_bias_kwh`, `unmeasured_quarters`, `mean_abs_power_error_kw`,
`mean_grid_kw`, `median_first_response_s`) are unchanged.

## `plan_execution.hold_leak`

Per local day, the closed quarters where the plan said `hold` but the battery
leaked anyway: no battery command was written, no hold (reserve raise) was
active, the battery lost more than `kwh_threshold` of energy and the SoC ended more than
`reserve_margin_pct` above the write floor of the plan, and the measured
battery energy was a discharge. A quarter with an unknown floor, hold state,
SoC or measured energy is never flagged. Diagnostics only: it raises no
notification and changes no control.

| Field | Unit | Meaning |
| --- | --- | --- |
| `days` | map | Local date (`YYYY-MM-DD`) to the entry below. At most 7 days are kept, in memory only (no Store). |
| `days.<date>.quarters` | list | Flagged quarters of that day, at most 96. |
| `days.<date>.quarters[].quarter_start` | ISO 8601 UTC | Start of the flagged quarter. |
| `days.<date>.quarters[].kwh_lost` | kWh | Measured DC discharge energy of the quarter, positive, minus the over-limit discharge energy when `adjustment` is `applied` (clamped at 0). |
| `days.<date>.quarters[].kwh_excluded` | kWh | Over-limit discharge energy of the quarter as measured (it may exceed the raw loss); 0 when no adjustment was made. Evidence only: steering and the power sensor keep the raw value. |
| `days.<date>.quarters[].adjustment` | code | `applied` (integrated source with over-limit data), `counter_basis` (counter source, nothing excluded) or `no_over_limit_data` (over-limit energy unknown, nothing excluded). |
| `days.<date>.quarters[].price_eur_kwh` | EUR/kWh | Import price of the quarter; null when unknown. |
| `days.<date>.quarters[].soc_start_pct` | percent | First SoC sampled in the quarter. |
| `days.<date>.quarters[].soc_end_pct` | percent | SoC at the quarter boundary. |
| `days.<date>.count` | count | Number of flagged quarters of that day. |
| `days.<date>.kwh_lost_total` | kWh | Sum of `kwh_lost` of that day. |
| `days.<date>.kwh_excluded_total` | kWh | Sum of `kwh_excluded` of that day. |
| `days.<date>.quarters_adjusted` | count | Flagged quarters of that day with `adjustment` `applied`. |
| `kwh_threshold` | kWh | `HOLD_LEAK_KWH_THRESHOLD`, currently 0.1. A loss exactly at the threshold is not flagged. |
| `reserve_margin_pct` | percent | `HOLD_LEAK_RESERVE_MARGIN_PCT`, currently 1.0. A SoC exactly at the margin is not flagged. |

These field names are stable: a rename is a breaking change for the daily
report check.

## `plan_execution.hold_discharge_commanded`

Same shape and gates as `hold_leak`, with one difference: the quarter had a
battery command written (`command_written` true) although the plan said `hold`
and the battery measurably discharged. `hold_leak` (no command) is unchanged.
Fields: `days` (same per-day entry as `hold_leak` without `quarters_adjusted`),
`kwh_threshold` and `reserve_margin_pct`. Kept in memory only, at most 7 days.
Evidence only: it changes no control. `hold_settlements` rows (schema 4) read it
as `missed_hold_kwh`, `missed_hold_eur_indicative` and `missed_hold_reason`.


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

## `quarter_history`

Top-level diagnostics block: one row per closed planned quarter, persisted in
the evidence store (section `quarter_history`, keyed by local day and `HH:MM`;
a repeat close of the same quarter replaces its row) so it survives a restart.
The block always has the shape `{"quarters": [...], "limit": 96}`: at most the
newest 96 rows across days, oldest first. Without an evidence store, or when it
cannot be read, `quarters` is empty. Every field is present in every row; a
value that was not measured is null.

Relation to other blocks: `hold_execution` lists only executed explicit hold
quarters and lives in memory; `quarter_history` covers every closed planned
quarter and is persisted. The stop records (`last_stop`, `recent_stops`) are
separate and unchanged.

| Field | Unit | Meaning |
| --- | --- | --- |
| `quarters` | list | The rows below. |
| `limit` | rows | The bound on `quarters` (96). |
| `field_notes` | object | `planned_battery_kwh`: rolling per quarter, do not sum, basis ac. |
| `window_totals` | object | `quarters`, `planned_sum_kwh`, `measured_sum_kwh`, `quarters_without_value`, `planned_sum_not_a_plan` (always `true`: the planned sum adds rolling first rows, never a plan total), `planned_sum_basis` (`rolling_first_rows`). |
| `quarters[].quarter_start` | ISO UTC | Start of the quarter. |
| `quarters[].planned_action` | text | The plan row's action; null when not supplied. |
| `quarters[].planned_battery_kw` | kW | `planned_battery_kwh / 0.25`, charge positive. |
| `quarters[].planned_battery_kwh` | kWh | Planned battery AC energy of the quarter (LP `charge_ac_kwh` / `discharge_ac_kwh` via `translate.py:_row`), charge positive. It is the first plan row of the plan in force at that quarter: a rolling value, never sum it across quarters. |
| `quarters[].price` | EUR/kWh | Import price used for the quarter; null when unknown. |
| `quarters[].measured_battery_kw` | kW | Battery power of the quarter from `BatteryFlowMeter` (net energy / 0.25), charge positive; null when unmeasured. Never an instant-sample mean and never held forward. |
| `quarters[].measured_battery_kwh` | kWh | Measured battery DC energy at the battery terminals (charge minus discharge) from `BatteryFlowMeter`; null when unmeasured. |
| `quarters[].measured_source` | text | `counter` when both optional battery energy counters are configured and give a valid delta between the quarter boundaries (preferred); `integrated` when the values are the flow meter's integrated quarter; null when unmeasured. |
| `quarters[].counter_reason` | text | Why a configured counter delta was not used and the integrated value was taken instead: `counter_reset` (negative delta) or `counter_missing` (a counter unavailable or no boundary reading); null otherwise and when no counters are configured. |
| `quarters[].measured_reason` | text | Why the measured values are null: `no_meter` (no flow meter), `no_samples` (the meter still holds no closed quarter `MAX_SAMPLE_GAP_SECONDS` after the quarter end) or `low_coverage` (coverage below `MIN_QUARTER_COVERAGE`, for example after a gap over 300 s); null when measured. |
| `quarters[].source_entity_id` | text | Entity id of the battery power sensor that feeds the flow meter; set only when `measured_reason` is set, else null (also null when unknown). |
| `quarters[].last_value` | W | Last battery power value (noise-floored, charge positive) the meter received from that sensor; set only with `measured_reason`, else null. It can be later than the quarter end when the quarter resolves late. |
| `quarters[].last_value_at` | ISO time (UTC) | Time of that last value; set only with `measured_reason`, else null. |
| `quarters[].measured_coverage` | 0..1 | Coverage of the meter quarter; null when the meter did not hold it. |
| `quarters[].over_limit_samples` | count | Evidence only. Samples of the unfloored `raw_battery_flow_meter` received in the quarter above the discharge or the charge limit; null with `over_limit_reason` when unknown, never 0 for unknown. |
| `quarters[].over_limit_discharge_kwh` | kWh | Energy the over-discharge-limit samples contribute (same held-value integration as the main series, raw meter basis); null when unknown. Comparable with `measured_battery_kwh` only when `measured_source` is `integrated`. |
| `quarters[].over_limit_charge_kwh` | kWh | Same for samples above the charge limit; null when unknown. |
| `quarters[].peak_w` | W | Largest absolute raw sample among the over-limit samples of the quarter; null when unknown, 0 when none was over a limit. |
| `quarters[].over_limit_reason` | text | Why the over-limit fields are null: `no_limits` (neither `battery_max_*_kw` nor the inverter AC limit known), `no_raw_meter` (no raw meter) or `raw_coverage_low` (no closed raw quarter or coverage below `MIN_QUARTER_COVERAGE`); null when filled. |
| `quarters[].ev_charger_kw` | kW | Evidence only. Mean of the healthy EV charger power readings in the quarter; null with `ev_charger_reason` when none arrived, never 0 for unknown. |
| `quarters[].ev_charger_kwh` | kWh | `ev_charger_kw` times 0.25 h; null when unknown. |
| `quarters[].ev_charger_reason` | text | Why the charger fields are null (`no_samples`, or `no_trace` for a quarter without a trace); null when measured. Rows from before this field load without it. |

The limits are `battery_max_discharge_kw` and `battery_max_charge_kw`, else 1.2 x
the inverter AC limit; the same five over-limit fields (plus `measured_source`)
are on the `execution` evidence entry. They never steer anything.

A closed quarter is resolved lazily: the runner keeps it pending until the flow
meter holds the quarter (the meter closes a quarter on its first sample of the
next quarter), so the result is the same whether that sample comes before or
after the refresh. Only a resolved quarter reaches the evidence store, the hold
counters, achievable-power learning, the advice, the reserve raise and wear
exposure; while pending, the trace ring shows `measured_reason` `pending`.
Wear exposure no longer reads the live battery power entity: a quarter without
a measured power counts as missing.
| `quarters[].soc_start_pct` | % | First SoC sampled in the quarter; null when none. |
| `quarters[].soc_end_pct` | % | Last SoC sampled in the quarter; null when none. |
| `quarters[].soc_delta_kwh` | kWh | `(soc_end_pct - soc_start_pct) / 100 * battery_capacity_kwh`, charge positive; null when an input or the measured value is missing. The SoC samples are the first and last in the quarter, not the exact boundaries. |
| `quarters[].soc_mismatch` | bool | True when `abs(measured_battery_kwh - soc_delta_kwh) > max(SOC_MISMATCH_FLOOR_KWH, SOC_MISMATCH_FRACTION * abs(soc_delta_kwh))` (0.3 kWh and 0.35, `ems/insight/evidence_sections.py`; the fraction absorbs conversion loss). Flag only: the measured value is never changed. Null for an unmeasured quarter. |
| `quarters[].command_written` | bool | A battery command with a power was published for the quarter; null when unknown. |
| `quarters[].steering` | text | Who steered the battery in the quarter, noted every cycle (latest note of the quarter wins): `lp`, `own_mode` (the live selector handed the battery to the native mode) or `recovery_gate` (own mode because of a reserve recovery or the first-action gate); null when unknown, also on rows written before this field existed. |
| `quarters[].battery_held` | bool | True when the managed reserve's fresh read-back was at or above the SoC (`reserve_holds_soc`), false when below; null when the read-back was stale or absent or the SoC unknown. Never inferred from a target or the floor. |
| `quarters[].value_eur` | EUR | `-measured_battery_kwh * price`. `measured_battery_kwh` is charge positive, so a discharge (negative kWh) gives a positive value delivered and a charge a negative one. Null when the quarter is unmeasured or has no price. Wear is not included. Example: `measured_battery_kwh` -0.5 at `price` 0.2 gives `value_eur` 0.1. |
| `quarters[].held_value_eur_per_kwh` | EUR | The plan step's hold value for the quarter as returned by `hold_value_eur` (the value of keeping the battery energy for a later quarter); null when the plan step has no hold value and on rows without a plan. Example: 0.05. |

### `planned_action` `native`

A quarter the LP did not steer (`steering` is `own_mode` or `recovery_gate`) is
booked with `planned_action` `native`, never `hold`: the plan was solved in
shadow only and the inverter's own mode decided. `native` quarters are not
counted in `hold_divergence`. A quarter without a closed plan trace (no solve
outcome, for example `plan_missing` or `modelled_prices_only`) keeps
`planned_action` null and still carries `steering` and `battery_held` when the
runner noted them. A watch rule that reads `planned_action` `hold` as "the plan
held the battery" must not read `native` that way.

## `next_action` while the LP does not steer

Deliberate behaviour change: while the live selector hands the battery to the
inverter's own mode (own mode, `plan_missing` recovery, `gate_pending`,
`modelled_prices_only`), `next_action` is now `native` instead of `hold`.
`hold` stays only when the managed reserve's fresh read-back is at or above the
SoC (`reserve_holds_soc`; a stale or absent read-back, or an unknown SoC, never
counts as held). Dashboards or automations matching `next_action == hold`
during a fallback see `native`. Reserve writes and execution are unchanged.

| Field | Values | Meaning |
|---|---|---|
| `next_action` | `native` | Inverter self-consumption; the EMS is not steering the battery. |
| `next_action_reason` attribute `reserve_held` | true / false / null | Fresh read-back at or above SoC / below SoC / unknown (stale read-back or unknown SoC). Only set in the `lp_not_steering` branch. |

`decision_explanation` says the inverter runs its own mode in that state, even
when the stored explanation predates the fallback; its `held_at_reserve` equals
`reserve_held is True`.


## `plan_execution.daily_not_executed`

Per local day (the day of the latest plan call), how many quarters the plan
asked the battery to charge or discharge and the battery did not do it. The
same dict is the attribute `not_executed_today` of the LP Plan Series sensor
(today, local time; `null` without a trace ring). There is no notification and
no extra entity.

- `day`: local date (ISO).
- `charge` and `discharge`: `planned_quarters` (quarters with a measured
  value), `not_executed_quarters` and `gap_kwh` (planned minus measured energy
  in the planned direction, summed over the not-executed quarters).
- `no_data_quarters`: planned quarters whose `measured_battery_kwh` is null.
  They are never counted as not executed.
- `min_planned_kwh` and `fraction`: the two thresholds below.

Constants in `ems/insight/plan_execution.py`:

- `NOT_EXECUTED_MIN_PLANNED_KWH = 0.1`: a quarter planned below this absolute
  energy counts nowhere.
- `NOT_EXECUTED_FRACTION = 0.5`: a quarter is not executed when the measured
  energy in the planned direction is below this fraction of the planned energy.
