# Practice evidence fields

The diagnostics key `practice_evidence` lists proven practice events. It is
observe only: nothing is written, nothing is stored. The block is derived at
diagnostics time from the managed backup reserve snapshot (`backup_reserve`) and
the closed quarters of the plan execution ring, so `events` holds only what the
current inputs prove. Unmeasured or missing values are never success.

## Block

| Field | Meaning |
| --- | --- |
| `schema` | Block version, currently `1`. |
| `day` | Local day (Europe/Amsterdam), `YYYY-MM-DD`. |
| `events` | At most 50 events, oldest first. |
| `counts_today` | Events per kind whose `at` falls on `day` (all four kinds present). |
| `last_by_kind` | Latest `at` per kind, `null` when none. |
| `discharge_blocks` | One summary per planned discharge/export block, see below. Additive; schema stays 1. |

Each event has `kind`, `at` (ISO time) and `evidence` (measured values only).

## Event kinds

### `hold_kept_after_restart`
`restored_hold_state` is `kept` and the fresh read-back is at or above the held
level (`last_written_pct`). A read-back older than 600 s is not fresh.
Evidence: `restored_hold_state`, `held_pct`, `readback_pct`, `readback_age_s`.
`at` is the time of the read-back.

Second source: a plan-execution hold in a closed quarter. It counts when
`planned_action` is `hold`, `command_written` is true, `battery_held` is true
(fresh read-back at or above the SoC), the SoC changed at most
`PRACTICE_HOLD_SOC_TOLERANCE_PCT` (0.5 points) and the quarter is in the restart
window: the live selector's `marker_honoured` is true and the quarter starts
within `PRACTICE_RESTART_WINDOW_QUARTERS` (4) quarters after its `armed_at`
(the restart). A hold that started later, or did not hold, is never counted.
Evidence: `reason`, `soc_start_pct`, `soc_end_pct`, `reserve_pct`,
`after_restart`. `reason` is derived, not the planner's own: `below_reserve`
when `soc_end_pct` is at most `reserve_pct` plus the tolerance, else
`plan_hold`. `at` is the quarter start. A quarter the first source already
counted is not counted twice. The diagnostics trace rows gain `reserve_pct`,
`hold_active`, `battery_held` and the derived `after_restart`.

### `reserve_readback_matches_write`
The fresh read-back differs at most 0.5 percentage points from the last written
level. Evidence: `last_written_pct`, `readback_pct`, `readback_age_s`,
`last_write_at`, `tolerance_pct`. `at` is the time of the read-back.

### `planned_discharge_executed`
A closed quarter with `planned_action` `discharge` or `export` (a planned grid
export quarter is booked as `export`), no `measured_reason`, and a
measured discharge of at least `PRACTICE_DISCHARGE_MIN_KWH` (0.1 kWh) from
`measured_battery_kwh` (negative = discharge), or `measured_battery_kw` over a
quarter hour when the energy is missing. When the quarter plans a discharge
(`planned_battery_kwh` negative), the measured discharge must also be at least
`PRACTICE_DISCHARGE_MIN_RATIO` (0.5) of the planned kWh; a ratio of exactly 0.5
counts. A smaller ratio is booked as `planned_discharge_partial` instead. When
`planned_battery_kwh` is missing, 0 or positive, the 0.1 kWh gate alone decides
and `ratio` is `null`. Evidence: `planned_action`, `planned_kwh`, `measured_kwh`,
`ratio` (measured over planned, 4 decimals), `min_ratio`, `soc_start_pct`,
`soc_end_pct`, `min_kwh`. `at` is the quarter start.

### `planned_discharge_partial`
Same quarter and gates as `planned_discharge_executed` (discharge or export
action, no `measured_reason`, measured discharge of at least 0.1 kWh), but the
plan holds a discharge and the measured discharge is below
`PRACTICE_DISCHARGE_MIN_RATIO` (0.5) of it, for example house-load coverage
instead of a real discharge. Evidence: the same fields, with `ratio` always set,
plus `shortfall_kwh` (planned minus measured discharge, kWh, at least 0, 4
decimals). Planned -2.5 kWh with -0.34 kWh measured gives `ratio` 0.136 and
`shortfall_kwh` 2.16.

Decision D-0558 also books a quarter with a planned discharge and a measured
discharge of zero or the wrong sign (a measured charge) as this kind, with
`ratio` 0 and the full planned kWh as `shortfall_kwh`; `measured_kwh` stays the
measured value. A measured discharge above 0 but below the 0.1 kWh floor is
still not recorded. A quarter never produces both kinds. Diagnostics only; it
changes no plan or command. `counts_today` and `last_by_kind` carry this kind
too.

### `charge_confirmed_by_soc`
A closed quarter with a charge plan (`planned_action` `charge`, or a positive
`commanded_battery_kw` with `command_written`), both SoC values present, and a
rise of at least `PRACTICE_CHARGE_SOC_RISE_MIN_PCT` (0.5 percentage points).
Evidence: `planned_kwh`, `soc_start_pct`, `soc_end_pct`, `soc_rise_pct`,
`min_rise_pct`. `at` is the quarter start.

## `discharge_blocks`
Consecutive quarters (15 minutes apart by `slot_start`) with `planned_action`
`discharge` or `export` form one block; a gap or another action ends it. Blocks
come from the plan-execution ring (96 quarters, 24 hours), so a block cut by the
start of the ring is reported as is. Per quarter the planned `p` and measured
`d` are those of `planned_discharge_executed` (wrong sign `d = 0`); a quarter
with `measured_reason` `no_samples`, `no_meter` or `low_coverage` counts its
planned kWh and 0 executed. A block with a `pending` quarter is left out until
it resolves. Oldest first, the newest 8 kept.

Fields: `day` (Europe/Amsterdam local date of the first quarter, so a block from
17:15 to 01:00 belongs to the day it started), `start`, `end` (UTC ISO, end is
exclusive), `quarters`, `planned_kwh`, `executed_kwh`, `shortfall_kwh` (sum of
`max(p - d, 0)`), `ratio` (`executed / planned`, `null` without planned kWh),
`passed` (`ratio >= PRACTICE_DISCHARGE_MIN_RATIO`, true without planned kWh),
`partial_quarters` (quarters of the block booked as `planned_discharge_partial`),
`shortfall_eur_indicative` and `price_basis`.

`shortfall_eur_indicative` is `sum(shortfall_q * export_price_q)` rounded to 4
decimals, an indicative figure and not a ledger value. The export price is the
`export_price_eur_kwh` of the persisted `quarter_history` row with the same
`quarter_start` (UTC quarter key); the import `price` of the trace is never used.
`price_basis` is `export_price_eur_kwh`. A quarter without a known export price
makes the value `null` and `price_basis` `export_price_unknown`; the kWh fields
are still reported. `counts_today`, `events` and `last_by_kind` are not affected;
the block verdict lives only in `discharge_blocks[].passed`. Measurement only.

## Quarter history: price and grid fields

The stored `quarter_history` row (evidence store, not part of this block) has
`export_price_eur_kwh`, `market_price_eur_kwh`, `grid_net_kwh`, `price_estimated`
and `price_estimated_reason`. All are always present and `null` when unknown.
`grid_net_kwh` is the P1 quarter integral (import minus export kWh) when the P1
coverage is sufficient (`grid_net_source` `p1_integral`), else
`measured_grid_kw * 0.25` (`sample_mean`), `null` when neither is known.
`grid_net_sample_mean_kwh` always holds the sample mean (import positive, export
negative; approximate) and `grid_net_samples` its sample count. Diagnostics only.
`price_estimated` is 1 (local forecast) or 0 (published) from the plan-input
archive; `price_estimated_reason` is `no_plan_input_record`, `plan_input_v1` or
`no_flag` when it is unknown.
