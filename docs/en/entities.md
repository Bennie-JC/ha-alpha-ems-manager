🇳🇱 [Nederlands](../nl/entities.md) | 🇬🇧 **English**

# Sensors and entities

**In one sentence:** Alpha EMS creates **57 sensors, two binary sensors, one select and one switch** — 61 in total, plus up to three optional expectation sensors, the tariffs updated sensor (only when your contract can ever get an automatically confirmed period), the COP forecast error trend sensor (airco planning only) and the start advice sensor (only with a deferrable device) and the EV plan sensors (the two plan sensors, the expected EV need sensor and the two expected EV charging sensors for today and tomorrow, only with EV planning) and the destination explanation sensor (only with the EV shadow joint solve option).

<!-- entity-count: 61 -->

## Why this matters

All the detail lives in *attributes*, not in separate entities. Ninety-six quarter-hour
sensors would be technically easy and practically awful. So whatever you want on a
dashboard is almost always an attribute.

---

## Three things to know first

**1. Entity IDs follow your instance name.** The name you gave at setup is the device
name, and Home Assistant derives the IDs from it. With the default `Alpha EMS` you get
`sensor.alpha_ems_economic_action`. If you named it `Home`, it is
`sensor.home_economic_action`. Every ID on this page assumes the default name.

**2. Names are translated, entity IDs are not.** Every sensor has an English and a
Dutch display name. The entity ID always comes from the English name, also on a Dutch
instance, so `sensor.alpha_ems_economic_action` is the same everywhere and existing
installs never get renamed IDs. The enum sensors still show raw values for their states
in some places (`charge`, `mixed_buy`, `eligible`); the state translations are used
where Home Assistant renders a state. You can rename any entity in the UI.

**Money sensors use your Home Assistant currency.** Wherever this page says `EUR`, the
unit is your Home Assistant currency (the same rule as the price sensors). The values
are not converted.

**3. Nearly everything is a primary entity** (the exceptions are listed below). And with no data
they read `unknown`, not `unavailable` — you only see `unavailable` when the integration
itself is not loaded.

**Diagnostic category.** These 14 internal status sensors are in the Diagnostic category, so Home Assistant lists them in the Diagnostic section of the device page: `battery_owner`, `campaign_starts_today`, `control_state`, `ng_plan_horizon`, `ng_plan_net_cost`, `ng_solve_time`, `ng_active_strategy`, `ng_fallback_reason`, `emergency_weather_warnings`, `emergency_interruptions`, `emergency_reserve_cost`, `emergency_sources`, `measured_load_so_far`, `expected_remaining_load`. Nothing is removed or renamed, and states and attributes are unchanged. A category you set yourself in the entity registry is kept.

**Disabled by default on new installs (#5322).** Ten of these technical sensors are created disabled on a new install: `emergency_weather_warnings`, `emergency_interruptions`, `emergency_reserve_cost`, `emergency_sources`, `measured_load_so_far`, `expected_remaining_load`, `ng_solve_time`, `forecast_error_trend_load`, `forecast_error_trend_pv` and `outage_shadow_decision`. Existing installs keep them enabled (Home Assistant applies the default only when an entity is first created), and nothing reads their states, so the dashboard, monitoring and diagnostics are unaffected. To see one, open Settings > Devices & services > Alpha EMS > entities, turn on "show disabled entities", select the sensor and enable it.

---

## Overview

| Entity | Unit | Kind |
|---|---|---|
| [Expected House Load Today](#expected-house-load-today) | kWh | forecast |
| [Expected House Load Tomorrow](#expected-house-load-tomorrow) | kWh | forecast |
| [Learning Days](#learning-days) | — | measured |
| [Forecast Error Yesterday](#forecast-error-yesterday) | kWh | measured |
| [Campaign Starts Today](#campaign-starts-today) | — | execution |
| [Battery Owner](#battery-owner) | — | execution |
| [EV Charge Plan](#ev-sensors) | timestamp | plan |
| [EV Expected SoC at Departure](#ev-sensors) | % | plan |
| [EV Decision Reason](#ev-sensors) | — | plan |
| [Planned Battery Power](#planned-battery-power) | kW | advisory |
| [Usable Battery Energy](#usable-battery-energy) | kWh | measured |
| [Economic Action](#economic-action) | — | execution |
| [Next Planned Action](#next-planned-action) | — | plan |
| [Control State](#control-state) | — | control |
| [Steering Status](#steering-status) | — | diagnostic |
| [Economic Value](#economic-value) | EUR | mixed |
| [Battery Return](#battery-return) | % | measured |
| [Minimum SoC Forecast](#plan-sensors-and-plan_source) | timestamp | plan |
| [LP Plan Series](#plan-sensors-and-plan_source) | quarters | plan |
| [Import Price](#price-sensors) | currency/kWh | price |
| [Export Price](#price-sensors) | currency/kWh | price |
| [House Load Power](#measured-mirror-sensors) | kW | measured |
| [Solar Power](#measured-mirror-sensors) | kW | measured |
| [Grid Power](#measured-mirror-sensors) | kW | measured |
| [Battery Power](#measured-mirror-sensors) | kW | measured |
| [Battery SoC](#measured-mirror-sensors) | % | measured |
| [Battery Throughput](#battery-throughput) | kWh | diagnostic |
| [Problem](#problem-binary-sensor) | — | **binary sensor** |
| [Grid Outage](#grid-outage-binary-sensor) | — | **binary sensor** |
| Insight sensors (12, see [below](#insight-sensors)) | various | insight |
| [Control Mode](#control-mode) | — | **control (writable)** |
| [EV Charge Now](#ev-charge-now-switch) | — | **switch (writable)** |

The overview lists 35 rows. The insight sensors count as one row but are twelve entities,
which makes 44 sensors, two binary sensors, one select and one switch.

Deprecated: [Learning Days](#learning-days), [Forecast Error Yesterday](#forecast-error-yesterday)
and *Throughput today* still exist. See the [migration table](#migration-and-replacement-table).

---

## Learning and forecasting

### Expected House Load Today

_Shown as "Expected House Load Today (incl. EV)"; the entity id is unchanged._

`sensor.alpha_ems_expected_house_load_today` — **kWh**

Your expected total house consumption for the whole day, **EV charging included**:
the energy measured so far today (whole-house meter, EV included) plus what the LP plan
still expects until midnight. The state never drops below the measured total. Without an
LP plan it falls back to the legacy forecast (`source: legacy_forecast`). This total differs by
definition from the plan's baseline total and the adapted forecast total in
`battery_plan.forecast.today` (`baseline_total_kwh`, `adapted_total_kwh`; see Diagnostics).

The `includes` attribute lists `ev` whenever EV energy is part of the state (the measured
total contains it). `measured_ev_so_far_kwh` is the EV part of the measured total so far.
`state_actual_so_far_kwh + plan_remaining_kwh = state`. The EV-excluded sibling is
`expected_base_today`.

**Shares:** `base_kwh`, `ev_kwh` and `components` (other planned loads, by name) add up to
the state. `source` is `lp` or `legacy_forecast`.

**Key attributes:** `actual_so_far_kwh` (measured today so far),
`forecast_remaining_kwh`, `measured_so_far_kwh` (raw, before subtraction),
`flexible_load_so_far_kwh` (EV energy removed), `model_days`, `confidence_percent`,
`adaptation_applied` and `adaptation_ratio` (whether and how much today's measurement
rescaled the forecast), `day_type`, `intervals_today`.

**Three whole-day baseline totals (EV excluded; all empty while the forecast is
withheld or unavailable):** `unadapted_baseline_total_kwh` is the learned baseline
before today's adaptation (the `baseline_total_kwh` of `battery_plan.forecast.today`).
`adapted_forecast_total_kwh` is the same forecast after adaptation (measured so far plus
the adapted remainder; `adapted_total_kwh` in the diagnostics).
`baseline_forecast_total_kwh` is a deprecated alias with the same value as
`adapted_forecast_total_kwh`, despite its name: it is not the unadapted baseline. It is
kept unchanged so existing dashboards keep working.

**When `unknown`?** When there are too few learned days. No forecast is more honest than
an invented number.

**No long-term statistics.** A prediction should not sit beside measured consumption on
the Energy dashboard.

### Expected House Load Tomorrow

_Shown as "Expected House Load Tomorrow (incl. EV)"; total = base + EV, `includes` lists `base` and `ev`._

`sensor.alpha_ems_expected_house_load_tomorrow` — **kWh**

The same, for tomorrow (EV included), with the shares `base_kwh`, `ev_kwh` and
`components`.

**Attributes:** `forecast_total_kwh` (always equal to the state: the whole-day house
load as the planner uses it, measured so far plus the plan remainder, EV included),
`baseline_forecast_total_kwh` (the learned baseline alone, EV excluded; empty while
the forecast is withheld or unavailable), `model_days`, `day_type`, `day_type_pooled`
(whether weekdays and weekends are still pooled for lack of data), `windows_used_days`,
`intervals_tomorrow`, `confidence_percent`.


---

## The battery

### Battery Owner

`sensor.alpha_ems_battery_owner` — enum

Who currently controls the battery: the integration, you, or another writer. See
[Battery owner](../ems-ng/BATTERY_OWNER.md) for the kinds and the outcome mapping.

### Battery Grid Charged Today

`sensor.alpha_ems_battery_grid_charged_today` — kWh

Today's battery charge that came from the grid, taken from the battery flow
register. The energy is measured on the AC side, so it includes conversion
losses and is not the same as the energy stored in the cells. It is an estimate
(attribute `label: estimated`). The attribute `coverage_ratio` (0 to 1) says which
share of today's quarters is recorded, and `quarters_recorded` and
`quarters_expected` give the counts behind it; a low ratio means the figure
understates the day. While no quarter of today is recorded it stays unknown, never 0,
with one exception: at the day rollover, when the newest register entry is
exactly yesterday's (or today's entry has no recorded quarter yet), it reports 0
until the first quarter of the new day is recorded. A register whose newest entry
is older, an empty register or an unreadable register stays unknown.

### Battery PV Charged Today

`sensor.alpha_ems_battery_pv_charged_today` — kWh

Today's battery charge that came from PV, also measured on the AC side. It is an
estimate too, with the same attributes (`label: estimated`, `coverage_ratio` from 0
to 1, `quarters_recorded`, `quarters_expected`) and the same unknown-not-zero rule, including the rollover exception of 0 until the first quarter of the new day.

### Campaign Starts Today

`sensor.alpha_ems_campaign_starts_today` — count

How many charge campaigns started today (local day), so pulsing is visible.
Consecutive charging quarters count as one start; the counter resets at midnight. The count of the current day survives a Home
Assistant restart; a restart does not reset it. The diagnostics counters (this count,
the recent control events and dispatch-gap records, and a lifetime restart count) are
kept in the integration's store.

### Planned Battery Power

`sensor.alpha_ems_planned_battery_power` — **kW**

The quarter-average power implied by the plan. **Positive is into the
battery.**

⚠️ This is the plan's own convention and is unrelated to your configured *battery power
sign convention*. It is also an *average*, not a setpoint.

The state is the power of the executed decision: 0.0 in a `hold` and in a
`self_consume` quarter (the inverter's own discharge for the house load, no command).
The modelled inverter-native discharge of a `self_consume` quarter is not shown as the
state; it is in the attribute `estimated_self_consume_kw` (negative, `None` in any other
quarter), which is a model estimate, not the plan and not a command.
`estimated_self_consume_basis` says so. `basis` is unchanged and names the plan.

**Attributes:** `requested_mode`, `requested_power_kw`, `allowed_energy_kwh`,
`limiting_constraints`, `policy`, `policy_version`, `sign_convention`, `basis`,
`estimated_self_consume_kw`, `estimated_self_consume_basis`.

### Usable Battery Energy

`sensor.alpha_ems_usable_battery_energy` — **kWh**

How much AC energy the battery can still deliver above the **write floor**
(`resolved_floor_percent`, the larger of your minimum SoC and the emergency
reserve, rounded up one step: the level where the inverter really stops
discharging). The value can therefore be a little lower than the diagnostics
show, and 0.0 while the state of charge is at or below the rounded floor.
`usable_above_resolved_floor_kwh` is the AC energy above the resolved floor itself,
before that rounding step. `rounded_write_floor_percent` is that rounded floor,
the level the state is measured above; it matches `deliverable_energy_ac_kwh` in the
diagnostics.

When the inverter's reserve read-back is fresh and higher than that policy floor,
the value and `coverage_hours` are measured above the read-back instead: the
**operational floor** the inverter really stops at. A stale read-back is ignored
and a read-back below the policy floor never lowers the floor.
`operational_floor_percent` is the floor in use, `operational_floor_source` is
`readback` or `policy`, and `policy_floor_percent` is the rounded write floor.
Display only: planning and execution are unchanged.

**Attributes:** `battery_soc_percent`, `capacity_kwh`, `stored_energy_kwh`,
`resolved_floor_percent` (the floor the plan and the writer use),
`rounded_write_floor_percent` (the rounded floor of the policy), `policy_floor_percent`,
`operational_floor_percent`, `operational_floor_source`, `effective_min_soc_percent`, `reserve_source`,
`usable_above_resolved_floor_kwh`, `coverage_hours`, `basis`.

⚠️ **This is an upper bound.** It applies a single efficiency figure and does not model
the inverter's own standby draw, so it is slightly optimistic.

---

## Plan and execution

### Where each planning value comes from

The LP plan (`ems_lp`) is the only optimizer. Every planning sensor below is sourced
from the LP plan or from the LP ledger. Two attributes say which:

- `plan_source` — always `lp`.
- `basis` — `lp_plan` when the value is read from the current LP plan, `lp_ledger` when
  it is read from the LP ledger of realised results.

The former `dp`, `dp_plan` and `dp_ledger` values are retired in beta.60.

| Sensor key | Attributes | Source |
|---|---|---|
| `next_planned_action` | `plan_source`, `basis` (`lp` / `lp_plan`), `starts_at`, `ends_at` | LP plan |
| `battery_planned_power` | `plan_source`, `basis`, `sign_convention` (`lp` / `lp_plan`), `admitted_power_kw` | LP plan, current step; `admitted_power_kw` from the admitted plan |
| `economic_action` | `plan_source`, `basis` (`lp` / `lp_plan`) | LP plan |
| `economic_value` | `plan_source`, `basis` (`lp` / `lp_ledger`), `realised_export_value_eur`, `realised_self_consumption_value_eur`, `realised_energy_value_eur` | LP ledger |
| `battery_roi` (entity `battery_return`) | `plan_source`, `basis` (`lp` / `lp_ledger`), `lp_sealed_days`, `lp_incomplete_days`, `daily_delta_eur` | LP ledger, sealed days only |
| `minimum_soc_forecast` | `plan_source`, `basis` (`lp` / `lp_plan`), `reason`, `minutes_until` | LP plan; `reason` is the plan's reserve-floor reason |
| `lp_plan_series` | `plan_source`, `basis` (`lp` / `lp_plan`), `quarters`, `step_minutes`, `reserve_pct` (plan reserve floor, `null` without a plan), `not_executed_today` (planned-but-not-executed quarters and kWh gap of today per direction: `gap_kwh` is the planned total capped from the SoC path minus the measured energy, floored at 0, or `null` with `gap_reason` `cap_unknown` when the cap is unknown; `gap_raw_kwh` keeps the uncapped difference; `null` without trace data; see `plan_execution.daily_not_executed`), `plan_vs_executed` (today's closed quarters: aligned `quarter_start`, `planned_kwh`, `executed_kwh` lists, at most 96, `executed_kwh` `null` without a measurement; never recorded; `null` without trace data), `battery_kw_sign`, `series_quantities` (what `battery_kw` battery AC power, `pv_kw`, `house_load_kw`, `import_kw` and `export_kw` net grid import and export mean) | LP plan, whole horizon |
| `expected_house_load_today` | `plan_source`, `basis` (`lp` / `lp_plan`), `lp_house_load_kw`, `lp_house_load_total_kwh` | LP plan load series |
| `expected_house_load_tomorrow` | `plan_source`, `basis` (`lp` / `lp_plan`), `lp_house_load_kw`, `lp_house_load_total_kwh` | LP plan load series |

Notes:

- **Per-quarter alternative and benefit.** Every row of `quarters` also carries
  `best_alternative`, `best_alternative_benefit_eur` (rounded to 2 decimals, estimate) and
  `benefit_reason`, computed from the plan's own step with the same logic as the decision
  explanation (for the first row they equal `best_alternative`, `best_alternative_benefit_eur`
  and `best_alternative_reason` of that sensor). `benefit_reason` is `null` when a number is
  present; otherwise it says why there is none (for example the tariff reason code of an
  unconfirmed assessment, or `no_cost_input` when the plan view lacks the battery wear or
  the tariff assessment). The wear and the assessment are those of the solve that produced
  the plan: between solves the figures stay those of the last solve. Rows that the display
  rewrites to `hold` or `self_consume` keep the action shown but are explained from the plan
  step. Display only; nothing is re-solved and nothing is written.
- **LP power versus admitted power.** On `battery_planned_power`, the state and
  `planned_power_kw` are the LP power: what the latest solve wants in the current quarter.
  Execution follows the admitted plan, which is frozen when its run is admitted, so after a
  new solve the two can differ. `admitted_power_kw` is the average power of the admitted
  plan's row for the same quarter: the row's battery energy divided by its duration,
  positive for `grid_charge` and negative for `net_export`. It is a planned figure, not a
  measurement. It is `null` without an admitted plan, without a row for this quarter, when
  that row is not executable or for another intent, and it can be `null` briefly at a
  quarter boundary. When a plan is resumed partway through a quarter, that row holds only
  the energy for the time left, so the figure is lower than the power for the rest of the
  quarter. The attribute is absent without an LP decision for the quarter.
- **Active execution target wins on the display.** While `execution.state` is `prepared`
  or `running` and the quarter intent is `grid_charge` or `net_export`, the state of
  `battery_planned_power`, `next_action` and `decision_explanation` show that target
  (direction and signed battery power, charge positive and export negative) instead of the
  LP quarter row. The power comes from the admitted row of the quarter, else from the
  magnitude of `power.applied_kw` with the intent's sign, else the LP value stays. On
  `battery_planned_power` the attributes `display_source` (`execution_target`),
  `target_intent` and `target_power_kw` are added only while a target is active (it stays until the end of its quarter after an
  early stop); `display_source` is `admitted_plan` when the admitted power differs from
  `planned_power_kw` without a target;
  `planned_power_kw`, `decision` and `plan_source` keep describing the LP row, so then the
  state and `planned_power_kw` can differ. Every other execution state (idle, armed,
  stopping, inhibited, unproven) keeps the LP display. Display only; nothing is written.
- **`battery_kw` sign.** In the `quarters` of `lp_plan_series`, `battery_kw` is positive
  when the battery charges and negative when it discharges. It is the AC energy of the
  step (charge minus discharge, kWh) divided by the step length in hours. The same
  convention applies to `planned_power_kw` on `battery_planned_power`; it is the plan's
  own and is unrelated to the configured `battery_power_sign`. A quarter whose `action`
  is `hold` always shows `battery_kw` 0, also when the plan smoothed a small move into a
  hold; a `self_consume` quarter keeps its negative value (the battery covers the house
  load).
- **`quarters`** is a list with one entry per LP step over the full solver horizon, with
  `start`, `soc_start_pct`, `soc_start_kwh`, `soc_pct`, `soc_kwh`, `battery_kw`, `house_load_kw`, `pv_kw`, `import_kw`,
  `export_kw`, `import_price`, `export_price`, `action` and `reason`. `soc_pct` and `soc_kwh` are the DC state at the END of the quarter (attribute `soc_basis` is `end_of_quarter_dc`); `soc_start_pct` and `soc_start_kwh` are the state at its start (the measured SoC for the first row, else the previous row's end). `reason` is null for an executable quarter; an
  export below the minimum delivery is shown as `self_consume` with reason
  `below_minimum_delivery`, because nothing is sold. It is not recorded in the
  history database.
- **Instants** such as `start` use a single ISO-8601 UTC format.
- **`reason`** on `minimum_soc_forecast` is the reserve-floor reason of the plan
  projection.
- **`minimum_soc_forecast`** reports the time the LP plan reaches the effective
  floor: the larger of the hard minimum SoC and the plan's reserve floor (emergency
  reserve). With an active reserve it is therefore the time you reach the reserve.
  The reserve floor is per target and can change over the plan; the active target's
  value is an approximation for later steps. When the floor is not reached within
  the horizon, `reason` stays `not_reached_within_horizon`. The hard floor and the
  inverter cutoff are unchanged.
- **`incomplete_minutes`** on the net-return sensors counts the minutes of a day for
  which the ledger lacks data.
- **`daily_delta_eur`** lists the newest sealed days as `date`, `delta_eur`, `sealed`,
  `soc_adjust_eur` and `total_eur`. `delta_eur` excludes the SoC revaluation
  (`daily_delta_basis` is `realised_excluding_soc_revaluation`); `total_eur` is
  `delta_eur` plus `soc_adjust_eur`. Both are `null` when the source has no SoC term.
  The insight report's `comparison` carries `basis`
  (`baseline_cost_minus_realised_cost`) next to `saving_vs_baseline_eur`.

### Economic Action

`sensor.alpha_ems_economic_action` — `charge` · `export` · `mixed_buy` ·
`idle` (with `hold`, `discharge`, `curtail_pv` also declared)

What is economically happening **right now**.

**Attributes:** `owned` (is this dispatch ours?), `mode` (`off`/`shadow`/`active`),
`purpose`, `campaign_id`, `run_id`, `planned_kwh`, `realised_kwh`, `power_kw`,
`started_at`, `capability_action`, `grid_export_kw`, `battery_discharge_kw`,
`execution_blocked_reason`. Without an execution view the state follows the current plan
quarter; export below the battery discharge reads `idle` (part of it served the house).
The current plan quarter wins over the execution view unless an owned command with non-zero applied power is running.

**`execution_blocked_reason` is the attribute you will need most.** It says why nothing is
sent: `execution_not_enabled`, `mode_not_active`, `battery_export_not_permitted`,
`no_primitive_curtail`, `action_not_executable`, or `none` when nothing is in the way.

`idle` and `unknown` differ: `idle` means "nothing is happening", `unknown` means
"nothing could be worked out".

**This sensor also feeds the logbook.** See [Trading Log](../TRADING_LOG.md).

### Next Planned Action

`sensor.alpha_ems_next_planned_action` — same values

What is planned next, with full timestamps. This sensor exists precisely because
*Economic Action* only describes the present.

When the plan has no earlier command, the next `self_consume` stretch (the battery
discharging for your own consumption, no command) is shown as `discharge` with
`starts_at`, `ends_at` and `planned_kwh`; consecutive quarters are merged. No command or
execution target is created for it. *Economic Action* keeps showing `idle` for such a
quarter, because natural inverter self-consumption is not an economic execution.

A planned charge that the plan sources only from PV (`pv_charge_not_steerable`: the
import only serves the house and nothing is bought from the grid) is shown as `hold`
(PV surplus) in this sensor, in *Next Action*, in *Economic Action* (`idle`) and in the
decision explanation, not as `charge`. This is display only: the stored plan row and
the commands derived from it are unchanged. Real grid charge still reads `charge`.

The stretch also reports `price_eur_kwh` (the kWh-weighted average import price over the
quarters that discharge), `expected_value_eur` (the discharged energy at the import price
it avoids buying) and `net_value_eur` (that value minus battery wear on the DC energy;
equal to the expected value when no wear rate is available), with `net_value_basis`
explaining this. These are own-use values only, with no terminal or hold value.
`planned_kwh` and the values cover the first contiguous stretch only. When the next
action is idle they stay empty.

**About the next campaign:** `starts_at`, `ends_at`, `planned_kwh`, `power_kw`,
`purpose`, `campaign_id`, `run_id`, `price_eur_kwh`, `expected_value_eur`, `net_value_eur`, `net_value_basis`, `energy_basis`, `battery_kwh_dc`, `reason`. `planned_kwh` is the AC energy taken from the grid (charge) or sent to the grid (export) over the action's own planned quarters, hold quarters excluded; `expected_value_eur` is that energy at the gross import price (a negative cost) or export price; `battery_kwh_dc` is the DC energy change of the battery over the same quarters; `energy_basis` explains this. It is never the target room to full: when those quarters carry no grid energy (for example a charge from PV only, which is not shown as planned energy even while the battery charges) it is `null` and `planned_kwh_reason` says `no_planned_energy_in_window`.

**About the measurement boundary:** `objective_boundary` — `battery` for a purchase,
`meter` for a sale — and `objective_boundary_rule`, which explains that every published
objective is AC, so no efficiency factor should be applied to it.

**The two charge windows** — see
[example 10](how-it-works.md#10-wide-charge-span-narrow-buy-blocks):

| Attribute | Meaning |
|---|---|
| `next_charge_projection_at` / `next_charge_projection_end_at` | When the battery is charging |
| `next_grid_purchase_at` / `next_grid_purchase_end_at` | The next block where energy is really bought from the grid |
| `charge_window_rule` | One sentence explaining the difference |

**State-of-charge projection:** `battery_before_next_charge_soc_percent` and
`battery_before_next_charge_dc_kwh` (what is in the pack just before the next charge),
plus the same two for `..._export_...`. Also `minutes_until_reserve_floor`,
`reserve_floor_reached_at`, `projection_basis` and `projection_unavailable_reason`.

**`upcoming` — the campaigns ahead,** at most eight, each with:

| Key | Meaning |
|---|---|
| `objective_kwh` | The campaign's objective |
| `objective_boundary` | `battery` or `meter` |
| `grid_purchase_kwh` | How much of it is really bought |
| `production_charge_kwh` | How much arrives free |
| `grid_purchase_blocks` | The number of separate buying stretches |
| `charge_source` | `production`, `grid` or `mixed` |
| `will_execute` / `skip_reason` | Whether it is executable, and if not why |
| `expected_value_eur` | What it is expected to earn (gross) |
| `net_value_eur` | The gross value minus the grid-import cost of the energy bought to export |

⚠️ **`grid_purchase_kwh` and its three neighbours live here, on `upcoming`, not on the
campaign sensors below.** Those publish a different vocabulary. On an export campaign
these four are `null` — not zero, because a sale buys nothing.

When nothing is planned the attribute set is smaller: `starts_at`, `ends_at`,
`planned_kwh` and `objective_boundary` are `null`, and `charge_window_rule`, `upcoming`
and the campaign fields are absent.

### Control State

`sensor.alpha_ems_control_state` — `off` · `inhibited` · `eligible` · `idle` ·
`executing` · `error`

What the control pipeline made of the plan.

**Attributes:** `inhibit_reason`, `authorization_refusal`, `action`, `device_power_kw`,
`commands_planned`, `capability_ready`, `dispatch_active`, `basis`.

**This is a different question from *Economic Action*, and they may disagree.** *Economic
Action* asks "what is economically best?", *Control State* asks "would a command be
allowed at all right now?". So `export` beside `inhibited` is not a contradiction.

### Steering Status

`sensor.alpha_ems_steering_status` — diagnostic. The state is the primary reason control is
not steering (for example `battery_mode_not_active`), or `steering` when nothing blocks.

**Attributes:** `reason` and `next_step` (the primary blocker, in your language),
`blocker_count`, and `blockers`: every blocking blocker, primary first, each with
`code`, `component`, `reason` and the concrete `step` that resolves it. Only blockers
that really prevent steering count. `informational` lists, in the same shape, what
is only a fact: a device switched off by option, a device in shadow or an approval
track, or a plan step that needs no battery command. These never change the state or
`blocker_count`, so a quiet plan shows `steering` and 0. The same lists are in
the diagnostics download under `steering`. With the default options the first step is
usually "Set the Control Mode entity to Live". Texts are loaded when the integration
starts, so a language change shows after a reload.

## Plan, prices and measured values

### EV sensors

These three sensors show what the EV plan does. They are unknown while EV planning is off.

`sensor.alpha_ems_ev_charge_plan` — timestamp

When the next planned charge block starts. **Attributes:** `next_start`, `next_kwh` (grid
energy of that block) and `planned_total_kwh` (grid energy of the plan until departure). While the charger reports `charging`, `next_start` is empty and `running_since` shows since when the session runs. `last_session` compares the newest recorded EV session with its plan (display only): `session_start` plus, per metric (`kwh`, `avg_kw`, `max_kw`, `start`, `end`, `duration_min`, `cost_eur`, `kwh_per_pct`), `planned`, `actual` and `delta` (actual minus planned). A session without a plan or without an actual value has `delta` `null` with a `reason`, never 0; `last_session` is `null` without any session. The 7/14/30-day windows of `performance_windows` carry the means per window as `ev_sessions` (see the diagnostics page).

`sensor.alpha_ems_ev_expected_soc_at_departure` — **%**

The state of charge the plan reaches at departure. It is unknown, not 0, when the car's
SoC or the battery size is not known.

**Unknown reasons.** The four EV plan sensors (`ev_charge_plan`, `ev_expected_cost`, `ev_expected_soc_at_departure` and `expected_ev_need`) stay unknown, never 0, and name why in the attribute `unavailable_reason`: `not_connected` (no car is connected, so there is no EV plan), `not_planned` (a car is connected but nothing is planned for this period) or `ev_shadow_only` (EV runs in the shadow stage and a shadow total above 0 exists, so the live plan holds no EV need; the attribute `shadow_planned_kwh` carries it). `not_configured` means no EV charger is set up. While the reason is `not_connected`, these four sensors, and `expected_ev_today` and `expected_ev_tomorrow` when they are empty (reason `too_few_sessions`: no car and fewer than 3 stored sessions), also carry `applicable: false` and `not_applicable_reason: ev_not_connected`; the state stays unknown and the attributes are absent while a car is connected.

**Expected EV charging today and tomorrow.** `expected_ev_today` and `expected_ev_tomorrow` (display only; nothing feeds the live plan) carry the attribute `source_kind` next to `source`, `reason` and `reliability_percent`: `plan` (planned by the EMS), `user_set` (the plan was made with a user override of the charge target) or `history` (a forecast from the learned charging pattern of the same weekday). With a car connected the value comes from the plan. Without a car a stale plan is ignored: a reliable pattern still publishes its kWh with `source: pattern`, `source_kind: history` and `reason: reliable_pattern` (no `applicable: false`); when the pattern is unreliable, the stored charge sessions answer (low confidence): with at least 3 sessions the sensors show a kWh with `source: sessions`, `source_kind: history`, `reason` `few_sessions_low_confidence` (3 to 5 sessions) or `session_pattern` (6 or more), `sessions_used`, `confidence_percent` (`round(100 * sessions / 24)` for 3 to 5 sessions, so 12, 17 and 21) and `day_parts_kwh` (night 00-06, morning 06-12, afternoon 12-18, evening 18-24, built from the start hours of the sessions; the parts add up to the state within rounding), and no `applicable: false`. Only sessions that started before both the day and today count. With fewer than 3 sessions the sensor stays unknown with the reason `too_few_sessions` (text "too few sessions") and `sessions_used`, never an invented kWh; with a charger without data it is `charger_no_data`. The dashboard card shows the source kind as text after the value.

**Expected airco consumption today and tomorrow.** `expected_airco_today` and `expected_airco_tomorrow` (kWh, display only; nothing feeds the live plan) exist when the `airco` role is set in the device roles option or airco planning is on, and work with airco steering and airco planning switched off. Today covers the quarters from the next quarter boundary to midnight, tomorrow the whole local day (92, 96 or 100 quarters). With the airco in the plan the value is that plan component (`source: plan`, never plan plus history). Otherwise it comes from the measured airco history of the last 14 finalised days: `source: history` with the flat quarter mean, or `source: history_temperature` when a heating slope, a temperature forecast and learned day temperatures scale it. The attribute `reason` is `insufficient_history` (fewer than 14 days, with `sample_days`), `no_temperature_forecast` (flat mean, no temperature scaling: no usable temperature correction) or `no_airco_history` (no measured airco energy: the state is unknown and `unavailable_reason` is `no_airco_history`). A failing weather layer leaves the flat history value. The attribute `reason` keeps these values for other consumers. The new attribute `display_reason` is what the card shows: it equals `reason`, except that `no_temperature_forecast` is replaced by `heating_fit_too_few_days` or `heating_fit_no_slope` when that is the real cause, so `no_temperature_forecast` is displayed only when the forecast is really missing. Every sensor that shows a value (also with `insufficient_history`) also carries `temperature_correction` (`on` or `off`) and `temperature_correction_reason`, which is empty while it is `on` and otherwise one of `no_weather_entity` (no weather entity is set), `heating_fit_too_few_days` (the heating fit has fewer than 14 usable days; `temperature_days` and `temperature_days_required` then show the current and the needed number), `heating_fit_no_slope` (no heating slope was found) or `no_forecast_available` (the temperature forecast failed or is empty). These attributes are absent while the state is unknown (`no_airco_history`). They only describe the situation: the value and the live plan are not changed by them.

**Not connected.** While no car is connected, the six EV sensors above also carry `status: not_connected` and a translated `status_text` ("Not connected"; nl "Niet aangesloten"), and `ng_destination_explanation` (disabled by default, #5314; `ev_status` and `ev_connection_status` stay enabled because the dashboard reads them) shows that text as its state. When the charger delivers no usable data (EV plan view reason `input_problem`) the empty sensors carry the reason `charger_no_data` (a fault, not an expected empty), `status: no_data` and the text "Charger delivers no data". `sensor.alpha_ems_ev_connection_status` (enum: `connected`, `not_connected`, `no_data`) shows the same status in one place; it exists with EV planning and an EV charger, and the dashboard EV cards show `status_text` for an empty value.

`sensor.alpha_ems_ev_decision_reason` — enum

Why the charger is on or off now: `charging`, `waiting`, `after_departure`,
`not_connected`, `disabled`, `at_target`, `capped` or `input_problem`. The attribute
`detail` carries the raw reason code.

`sensor.alpha_ems_ev_status` — enum

One combined status of EV charging: `no_car`, `waiting` (for a cheap moment), `planned`
(charging planned, the charger has not started yet), `charging` (the charger reports a
running session), `target_reached`, `awaiting_authorization` (the charger waits for authorization), `fault` (a block or
fault), `not_configured` (EV planning is off) or `no_plan` (planning is on but there is no plan yet: the first cycle after a restart, or a
failed EV planning cycle). It is always created and never unknown. **Attributes:**
`reason` (the raw reason code; `not_configured` or `no_ev_plan` without a plan; for
`fault` the block or the failed write, for example `capped` or `soc_unavailable`; for
`awaiting_authorization` the same code), `soc_fallback` (true when the reason is an unreadable, stale or
implausible SoC and the plan uses the minimum target), `planned_start`, `expected_end` (both on a quarter boundary: :00, :15, :30, :45),
`energy_needed_kwh` (grid energy of the plan until departure), `expected_cost_eur`
(the same value as `sensor.alpha_ems_ev_expected_cost`, empty when a price is unknown),
`running_since`, `target_source` (where the target SoC comes from: `car_limit`, `option` or
`override`; empty when unknown) and `need_source` (where the energy need comes from: `soc`,
`learned_efficiency`, `manual_kwh`, `manual_km`, `unknown_soc_min_target`, or `energy_option`
for the fixed energy option; empty without an EV plan), `soc_source` (`measured`,
`estimated_from_session` or empty when the SoC is unknown), `soc_reason`, `car_limit_pct` and
`planned_target_pct` (the car's own charge limit and the target the plan uses, in percent; empty when
unknown), `plan_car_limit_pct` and `plan_target_source` (the car limit and target source the current plan was made with), `target_mismatch` (true when they differ by more than 0.5 point) and
`target_mismatch_reason` (`car_limit_above_plan` or `car_limit_below_plan`; empty without a mismatch). While `ev_control_stage` is `shadow` (the default) the sensor only
shows the plan and writes nothing.

### Expectation sensors

These sensors only read the central energy expectation of the plan; they compute nothing.
Each state is the part of **today** that the plan still has to cover (from now to
midnight), in kWh. The attribute `tomorrow_kwh` gives the same figure for tomorrow. They
cover only the remaining plan of today, never the whole day: base + heating/cooling +
boiler + EV is `expected_remaining_load`, not `expected_house_load_today`.

**Single source.** Every expectation sensor reads one central expectation, built from the
LP plan and the learned models. No sensor or dashboard card recomputes it.

**Load-flow invariant.** `expected_house_load_today` (whole day) = `measured_load_so_far`
(measured, EV included) + `expected_remaining_load` (plan from now to midnight).
On new installs `measured_load_so_far` and `expected_remaining_load` are disabled by default
(#5322); enable them in the entity registry to see the invariant live.

**House load definitions.** Three sensors describe the house load and carry the same
scope attributes (`covers`, `includes`, `excludes`, `flexible_kwh`; the two total sensors
also `residual_kwh`). The component names are the keys of `components_kwh`: `base`, `ev`,
`boiler`, `airco` (heating/cooling only ever appears as `airco`) and `other` (unmapped
plan loads). `includes` and `excludes` are disjoint and together hold all five.

| Sensor | `covers` | `includes` | `excludes` | State |
|---|---|---|---|---|
| `expected_house_load_today` (total) | `plan_remaining_today` | `base` plus the planned flexible loads | the other names | `base_kwh + flexible_kwh + residual_kwh` |
| `expected_house_load_tomorrow` (total) | `whole_day` | `base` plus the planned flexible loads | the other names | `base_kwh + flexible_kwh + residual_kwh` |
| `expected_base_load` (base only) | `learned_baseline` | `base` | `ev`, `boiler`, `airco`, `other` | `base_kwh` |

`flexible_kwh` is the sum of the non-base components (EV, boiler, airco, other) inside the
state, 0.0 when none. `residual_kwh` is normally 0.0 and a small negative value when the
base-load clamp absorbed meter noise; it is 0.0 for the legacy fallback. The total is
therefore larger than the base load by the flexible load.

`sensor.alpha_ems_expected_base_load` — kWh

The load that is not one of the planned flexible devices.

`sensor.alpha_ems_expected_base_load_today_without_ev` — kWh

The expected base load of today without EV charging.

`sensor.alpha_ems_expected_base_load_tomorrow_without_ev` — kWh

The expected base load of tomorrow without EV charging.

`sensor.alpha_ems_tariffs_updated` — timestamp (diagnostic)

When the last supplier period was applied automatically or confirmed by you in the settings (the `source` is `auto_confirmed` or `user_confirmed`); empty until one of those happens, with the reason `no_period_applied`. Its attributes name the effective period and ids, never an amount. Created only when your contract can ever get an automatically confirmed period (a confirmed earlier period exists); the choice is made at setup, so a contract change takes effect at the next reload.

`sensor.alpha_ems_expected_pv` — kWh

The PV energy the plan expects for the rest of today, summed from the same active plan series that `sensor.alpha_ems_lp_plan_series` shows (quarters from now on). Without a plan series it falls back to the plan expectation.

`sensor.alpha_ems_expected_heating_cooling`, `sensor.alpha_ems_expected_boiler` and
`sensor.alpha_ems_expected_ev_need` — kWh Quarters whose price is only modelled (not published, for example tomorrow before the day-ahead prices are out) are left out of the boiler figure: their boiler energy is not in the state, `tomorrow_kwh`, `plan_rows` or the expected-house-load totals and shares (total = base + components still holds). The attributes `modelled_price_quarters` and `boiler_kwh_excluded_modelled` (each with `today` and `tomorrow`) say how many quarters and how much kWh were left out; a fully modelled day shows 0.0, while `null` means no plan. `cost_eur`, `import_kwh` and `export_kwh` are the plan's grid figures and are not changed, so they still include that boiler energy. Display and forecast only: the boiler write path and the planner are unchanged.

Only created when airco/heat pump planning or boiler planning is set up. The EV need sensor needs an EV charger and EV planning (it is not created while EV planning is off). The same holds for `sensor.alpha_ems_expected_ev_charging_today` and `sensor.alpha_ems_expected_ev_charging_tomorrow`: they are not created while EV planning is off, and the generated dashboard then shows no EV expectation cards. While boiler planning is on but the boiler cannot be planned, the expected boiler sensor says why in its `unavailable_reason`: `invalid_options`, `no_temperature_signal` or `legionella_unreachable` (otherwise `not_planned`). The dashboard shows its plan card only when boiler planning is on. The expected boiler sensor also carries `plan_rows` (per heat-up today and tomorrow: `day`, `start`, `end`, `from_c`, `to_c`, `kwh`, `price_eur_kwh`, `reason` of `sun`, `cheap_hour` or `legionella`; the temperatures are modelled from the current reading) and `actual_kwh_today` (boiler energy measured today; empty without a boiler device role).

**Pattern reliability.** `sensor.alpha_ems_expected_ev_charging_today` and `sensor.alpha_ems_expected_ev_charging_tomorrow` use the learned weekday pattern once it is reliable (otherwise, without a car, the stored sessions answer from 3 sessions, see above; with a car connected they stay unknown with `unavailable_reason` `pattern_unreliable`): at least 6 charging days of the same weekday within the last 56 days, with a spread of at most 0.35.

`sensor.alpha_ems_boiler_legionella_next` — timestamp

The next weekly legionella run: the last run plus 7 days. Created with any boiler (boiler planning, boiler forecast or a boiler device), also without boiler planning. Attributes `last_cycle` and `peak_c`. Unknown with `unavailable_reason` `learning_in_progress` until a run has been seen.

`sensor.alpha_ems_measured_load_so_far` — kWh

The whole-house consumption measured so far today, **EV included** (attribute
`includes_ev: true`; `base_kwh` and `ev_kwh` give the split). The EV is part of the house
meter and is never added on top.

**Disabled by default (#5314).** This sensor duplicates `actual_load_so_far`, which stays enabled; enable it in the entity registry if you still need it.

`sensor.alpha_ems_actual_load_so_far` ("Base load so far") — kWh

The baseline consumption so far today, with the EV and the flexible roles left out
(attribute `excludes`). Its key and unique id are unchanged; only the name changed, so a new
installation gets the entity id `sensor.alpha_ems_base_load_so_far`.

`sensor.alpha_ems_expected_remaining_load` — kWh

What the plan still expects from now to midnight; never negative.
`sensor.alpha_ems_expected_house_load_today` equals `measured_load_so_far` plus
`expected_remaining_load`.

Disabled by default on new installs (#5322), like `measured_load_so_far`; enable it in the entity registry to see it.

`sensor.alpha_ems_expected_net_import` and `sensor.alpha_ems_expected_net_export` — kWh

The plan's net import or net export for the rest of today (never negative). Without PV they
are unknown: no import or export is claimed. Both are taken from the same active plan
series as `sensor.alpha_ems_lp_plan_series` (import minus export over the quarters from now
on) and fall back to the plan expectation when there is no plan series.

`sensor.alpha_ems_expected_net_import` also carries the display-only attributes
`plan_totals`, `horizon_start`, `horizon_end` and `prices_estimated_from`. `plan_totals`
maps each period (`rest_of_today`, `tomorrow`, `after_tomorrow` and `horizon`) to the kWh
of `pv`, `house`, `charge`, `discharge`, `import` and `export`; `rest_of_today` +
`tomorrow` + `after_tomorrow` equal `horizon`. Charge and discharge are the positive and
negative parts of the planned battery power. `horizon_start` and `horizon_end` bound the
series; `prices_estimated_from` is the start of the first quarter whose price is modelled
(`null` when none is).

`sensor.alpha_ems_expected_energy_cost` — EUR

The plan's expected energy cost for the rest of today: import kWh times the all-in import
price minus export kWh times the export value, summed over the remaining quarters of the
active plan series (the same rows as `sensor.alpha_ems_lp_plan_series`). Battery wear and
the terminal value are never part of the state. Unknown without prices. **Attributes:**
`tomorrow_eur` and `horizon_eur` (the same energy cost for tomorrow and for the whole
planned horizon), `wear_eur` (per period `rest_of_today`, `tomorrow`, `horizon`: wear EUR
per DC kWh x discharged kWh / discharge efficiency) and `terminal_value_eur` (the plan's
value of the energy left in the battery at the horizon end: one number, so only `horizon`
is set and `rest_of_today` and `tomorrow` are `null`).

`ng_plan_net_cost` is a different figure: the solver's cost over the whole horizon,
import + export + wear (negative export is revenue), without the terminal value. For the
horizon, `import + export` of this sensor's series plus `wear_eur.horizon` equals
`ng_plan_net_cost` within row rounding. The two differ in span (rest of today versus the
horizon) and in wear, so compare them through `horizon_eur` and `wear_eur`.

`sensor.alpha_ems_forecast_reliability` — %

100 minus the absolute 7-day bias (%) of the active load forecaster, from
`forecast_error_trend_load`. Unknown with too little data (fewer than 96 samples in the 7d
and 30d windows). **Attributes:** `samples`, `window`, `bias_pct` (while known), `basis` (`100 - |load forecast bias %|`; not the diagnostics `confidence.percent`, which is learning maturity x quality), `samples_7d`,
`samples_30d` and `reason` (`too_few_samples`, `trend_bias_missing` or
`active_predictor_missing` while unknown). This is not the WAPE-based accuracy in the
diagnostics quality report, so the two figures differ. It is also not the diagnostics forecast confidence (`confidence.percent`): it follows the learned-day window, so it changes only when a day closes (not during the day) and, because the trend is persisted, it keeps its value over a restart. Until a challenger forecast is issued it stays unknown with `unavailable_reason` `no_challenger_forecast` (`comparison_disabled` when the comparison is off by design).

### Plan sensors and plan_source

`sensor.alpha_ems_minimum_soc_forecast` — timestamp

When the battery is projected to reach its reserve floor. **Attributes:** `minutes_until`,
`reason`, `plan_source`, `basis`.

`sensor.alpha_ems_lp_plan_series` — count of quarters

The per-quarter plan of the linear-programming (LP) planner. The state is the number of
quarters; the data is in the `quarters` attribute, with `step_minutes` and
`battery_kw_sign` (positive = charging, negative = discharging). It is not recorded in the
history.

**`plan_source` says which planner an entity describes.** The plan-derived sensors carry
it with a `basis` attribute. The value is `lp` (with basis `lp_plan`) exactly when an LP
plan exists. Without one, the code falls back to the legacy value `dp` (basis `dp_plan`).
That legacy path is being removed and is not a strategy to choose. The LP planner is the
only optimizer.

### Price sensors

`sensor.alpha_ems_import_price` and `sensor.alpha_ems_export_price` — **currency/kWh**

The all-in price of the current quarter hour, in your Home Assistant currency per kWh.
`unknown` when the current quarter has no known price.

**Attributes:** `known_until` and `prices` (`start`, `step_minutes` = 15, `known_until`,
`values` — one value per quarter from the current one). The import price also has
`market_eur_kwh`. While the state is `unknown`, `unavailable_reason` holds a code and
`unavailable_reason_text` a plain-language sentence (both `null` while the price is
known). Price codes: `own_price_source_off` (own price source off), `no_supplier` (no supplier
configured: a deliberate opt-out, attribute only), `supplier_unresolved` (a configured
supplier and contract cannot be resolved; the sensors stay unknown and never show a market
price), `no_price_data` (no prices
stored yet), `no_tariff_rules` (statutory tariff rules not confirmed for today) and
`price_calculation_failed` (the tariff options could not be applied; logged once). The
code set also reserves `no_plan_yet`, `no_pv` and `no_reserve_projection` for other
sensors. While the tariff rules are unconfirmed, Home Assistant also shows the repair
issue "Tariff rules are not confirmed"; it clears once the rules are confirmed or you set
the tariff rules date in the economics options. For `supplier_unresolved` only, the repair
issue "Price supplier cannot be resolved" is raised; it clears once the supplier resolves.

They are not recorded in the history. **Using them as an Energy dashboard price entity is
unverified.** Do not rely on it.

### Measured mirror sensors

`sensor.alpha_ems_house_load_power`, `sensor.alpha_ems_solar_power`,
`sensor.alpha_ems_grid_power`, `sensor.alpha_ems_battery_power` (**kW**) and
`sensor.alpha_ems_battery_soc` (**%**)

Mirrors of the entities you configured, normalised to one sign convention. Attributes:
`source_entity` and `sign_convention`.

| Sensor | Sign convention |
|---|---|
| House Load Power, Solar Power, Battery SoC | always zero or positive |
| Grid Power | positive = importing, negative = exporting |
| Battery Power | positive = charging, negative = discharging |

This convention is the mirror's own and is independent of your configured battery power
sign convention.

### Battery Throughput

`sensor.alpha_ems_battery_throughput` — **kWh**, diagnostic

Today's battery energy throughput. It has **no device class and no state class**, so it is
never an Energy dashboard source and never becomes long-term statistics. It resets with the
in-memory accumulator. **Attributes:** `equivalent_cycles`, `nominal_capacity_kwh`.
The value is `0.000` only for a day with measured minutes and no battery flow. It is
**unknown** (reason `no_day_data`) when no minute of the local day so far was measured, that
is, when every elapsed minute is incomplete or the day has just started. The same rule applies
to Equivalent cycles today.

## Problem binary sensor

`binary_sensor.alpha_ems_problem` — device class *problem*

On while a problem holds. The `issues` attribute lists short codes: `repair_open` (an open
repair of a problem family), `fallback_active` and `stale_data` (stale prices or PV
forecast). Off with an empty list. The informational deprecation notices below do not
count.

## Grid outage binary sensor

`binary_sensor.alpha_ems_grid_outage` — device class *problem*, diagnostic

Exists on every install. On while the outage state is confirmed or partial, off while the
grid is good, suspected, flickering or recovering, and **unknown** when no outage source is
found or readable. See [Grid outage binary sensor](emergency-power.md#grid-outage-binary-sensor)
for its sources and attributes.

---

## EV charge-now switch

`switch.alpha_ems_ev_charge_now` — turns on a manual "charge now"

While on, the plan requires the EV target as early as it fits, or as much of it as is
deliverable (reason `charge_now_partial`). The switch also writes the Easee charger limit
at the configured maximum current while the cable is connected, even when `ev_control_stage`
is `shadow` (it is the only manual bypass of the shadow stage); switching off writes limit 0.
The other write gates still apply, and charging stays blocked while the outage state is not
`normal`. It turns itself off at the target SoC (only while EV planning is on) or when the
cable is removed, and a restored on after a restart writes only once the cable is connected.

A paused or waiting Easee charger is resumed first (one that awaits authorization gets one `start` action per off-to-on write cycle), and charging must start within 300
seconds, otherwise limit 0 is written and the switch turns off; the attribute
`takeover_failure` shows `takeover_failed`, `authorization_required` (the charger still awaited
authorization at the deadline) or `status_unavailable`.

---

## Removed configuration entities

The settings that used to be duplicated as configuration entities live only in the options
now, so these entities no longer exist and their registry entries are removed on the next
start:

| Removed entity | Unique id | Where the setting lives now |
| --- | --- | --- |
| `switch.alpha_ems_automatic_climate_control` | `<entry_id>_climate_auto` | Options, Climate automation page (`climate_central_on`) |
| `switch.alpha_ems_<room>_auto_control` (one per airco) | `<entry_id>_room_auto_<room_id>` | Options, Climate automation page (`climate_excluded_rooms`) |
| `time.alpha_ems_ev_departure_time` | `<entry_id>_ev_departure_time` | Options, EV page (`ev_departure_time`) |

Update dashboards and automations that used them. The Climate automation page saves the
running state and the stored state together and never enables live airco control. A manual
block and the observer are not affected.

---

## Insight sensors

Thirteen sensors that explain what the EMS planner intends and what it earned. They read the
latest insight snapshot and are `unknown` until one exists; an unknown value is never `0`.

| Sensor | Entity | Unit | Notes |
|---|---|---|---|
| Next action | `sensor.alpha_ems_next_action` | — | `charge`, `discharge`, `hold`, `curtail`, `export` (an executing net-export target) |
| Decision reason | `sensor.alpha_ems_decision_reason` | — | reason key; attributes `binding` and the explanation parameters |
| Decision explanation | `sensor.alpha_ems_decision_explanation` | — | one sentence (NL or EN, per the Home Assistant language, at most 255 characters) on what the plan does now, with the estimated euro benefit versus leaving the battery idle; shows no euro amount on unconfirmed tariffs. A hold names exactly one euro amount (the multi-day net figure when that trade-off applies, else the holding benefit) and one alternative (`discharge_now`, "discharging now"); `benefit_eur`, `alternative`, `alternative_cost_eur` and `reasons` (without `no_alternative`) show that same amount and alternative (display only; the plan and the write gates read other values). A planned hold that is not executed names no amount, the alternative `self_consume` and `benefit_eur` `null`; its reason is `hold_not_executed_no_benefit` (worth nothing) or `hold_not_executed_write_budget` (worthy, but the daily write budget is spent). The state and `text_en`/`text_nl` are a short form of whole sentences (at most 255 characters); `text_full_en` and `text_full_nl` hold the complete explanation, including notes the short form dropped (display only). Attributes: `action`, `benefit_eur`, `alternative`, `estimate`, `tariffs_confirmed`, `reasons`, `chosen_cost_eur`, `alternative_cost_eur`, `text_en`, `text_nl`, `text_full_en`, `text_full_nl`, `held_at_reserve`, `executed_action`, `executed_reason`, `planned_action`, `plan_differs` (display only: what the quarter decision really does versus the plan's `action`, which stays unchanged), `purchase_value` (what the battery content originally cost, display only; `null` figures with a `reason` when unknown, see `purchase_value` in the diagnostics). While the battery sits at the emergency reserve, this sensor, the next action and the next planned action report `hold` instead of a discharge (`held_at_reserve` is true). When execution refused a planned charge (a tiny top-up while the reserve is met, or a buy without financial reason, or a hold frozen for `below_reserve`: the battery is below its reserve), the next action and this sensor report `hold`, the economic action reports `idle` and the decision reason names the refusal; the raw plan row stays in the attributes `lp_row_action` and `planned_top_up_kwh`. A planned hold that is not executed (the write gate refused it, or it is worth nothing and protects no charge) is shown as `self_consume` over its whole window, in the `lp_plan_series` rows too, with the reason `hold_not_executed_no_benefit` ("holding earns nothing, the battery covers the house"); a worthy hold that is written stays `hold`. The decision shown in the `decision` attribute and in the diagnostics `quarter_decision` reads `self_consume` with the same reason; execution still reads the frozen decision. The `decision` attribute also carries `floor_pct` (the rounded write floor in percent, what the inverter stops at) and `floor_basis` (`rounded_write_floor`): `below_reserve` compares the SoC with that floor, so it can show at a SoC above the policy reserve (display only). The diagnostics section `battery_plan.lp_intent` keeps the original LP action in the additive key `lp_intent_raw` While the live selector is in a restart-recovery gate (`lp_gate_pending`, `lp_recovering`, `recovery_timeout`) and the reserve read-back is missing or stale, the next action shows the last known intent (else the LP row action, else `native`) instead of `native`, with `recovery` true and `recovery_reason` set; both are `false`/`null` otherwise. The next action also carries `readback_age_s` (age of the reserve read-back in seconds, `null` when unknown). Display only. |
| Destination explanation | `sensor.alpha_ems_destination_explanation` | — | the chosen destination of the next kWh (`battery`, `boiler`, `ev` or `export`) from the EV shadow joint solve; only created with the EV shadow joint solve option, and unknown (never 0) with `unavailable_reason` and `unavailable_reason_text` attributes unless the shadow result is `ok`. Attributes: `reason_en`, `reason_nl`, `runner_up`, a value per kWh for each alternative (the boiler value is the newest finance day's unsteered boiler cost per kWh, and `null` without boiler planning or a qualifying day) and the shadow plan totals; every field is listed in `docs/ems-ng/DESTINATION_EXPLANATION_FIELDS.md`. Adds no notification |
| Plan horizon | `sensor.alpha_ems_plan_horizon` | h | length of the current plan |
| Plan net cost | `sensor.alpha_ems_plan_net_cost` | EUR | forecast over a moving horizon, no state class |
| Solve time | `sensor.alpha_ems_solve_time` | ms | measurement |
| Active strategy | `sensor.alpha_ems_active_strategy` | — | `lp`, `native`, `off` (`dp` is a legacy value that is being removed) |
| System status | `sensor.alpha_ems_system_status` | — | `ok`, `warning`, `problem`: the worst installation health check result; attributes hold the counts and the failing check ids |
| Battery efficiency | `sensor.alpha_ems_battery_efficiency` | % | The battery round-trip efficiency the plan applies (learned, configured or default; attribute `applied_source` names which); attributes `configured`, `learned` and `gap_pct` (learned minus configured). Unknown only when nothing is applied, with `unavailable_reason` saying why |
| Fallback reason | `sensor.alpha_ems_fallback_reason` | — | `unknown` when there is no fallback |
| Net return today | `sensor.alpha_ems_net_return_today` | EUR | total, resets at local midnight |
| Net return this month | `sensor.alpha_ems_net_return_this_month` | EUR | total, resets on the first of the month at local midnight; attributes `wear_basis` (`sealed_per_day+current_rate_open_days`: each sealed day keeps its stored wear, only open days use the current wear rate), `baseline` (`house_without_battery`) and `basis_note` (plain English, not translated): the figure is the saving against a house without a battery, not a cash balance, and `soc_adjust_eur` / `soc_revaluation_eur` are a theoretical stored-energy value |
| Net return this week | `sensor.alpha_ems_net_return_this_week` | EUR | total, resets on Monday at local midnight; the realised cash (no stored-energy revaluation, same definition as the month sensor) of the sealed days of the week plus today; attributes `incomplete_minutes`, `soc_revaluation_eur`, `wear_basis` (`sealed_per_day+open_day_cash`), `baseline` (`house_without_battery`) and `basis` (`sealed_days+open_day`); diagnostic category, enabled by default |
| Net return this year | `sensor.alpha_ems_net_return_this_year` | EUR | total, resets on 1 January at local midnight; the realised cash of the sealed days of the year plus today, same attributes as the week sensor; sealed days older than the retention limit are not available, so the figure then covers fewer days; diagnostic category, enabled by default |
| Start advice | `sensor.alpha_ems_start_advice` | timestamp | the advised start of a flexible load; attributes `end`, `cost_eur`, `saving_eur`; unavailable without advice; created only when a device has the deferrable role |
| Equivalent cycles today | `sensor.alpha_ems_equivalent_cycles_today` | cycles | throughput divided by twice the configured nominal capacity (the plan only as fallback); a proxy, not a battery-health measure |
| Forecast error trend (load, PV, COP) | `sensor.alpha_ems_load_forecast_error_trend`, `sensor.alpha_ems_pv_forecast_error_trend`, `sensor.alpha_ems_cop_forecast_error_trend` | kWh | 7-day MAE of the active forecaster; attributes hold 24 h / 7 d / 30 d MAE and bias, the weekly trend (max 12 weeks) and sample counts; unknown with too little data. Each day is stored with a basis tag (untagged older days count as `legacy`) and the 24 h / 7 d / 30 d windows use only days on the current basis (the tag of the newest stored day); `days_excluded_other_basis` counts the days left out of a window. The weekly list is not filtered: week buckets carry no basis, so it keeps all bases. The load and COP sensors stay unknown with `unavailable_reason` `no_challenger_forecast` until a challenger forecast is issued (`comparison_disabled` when the comparison is off by design); the PV sensor stays unknown with `no_pv_forecast_issued` until a PV forecast is issued |

The two net-return sensors carry the components as attributes: `import_saving_eur`,
`export_gain_eur`, `wear_eur`, `soc_adjust_eur`, `total_eur`, plus `discharge_dc_kwh` (the DC discharge behind `wear_eur`), `throughput_dc_kwh` and `wear_basis_note` (cost per cycle assumes an equal charge/discharge split).

For a copy-paste Lovelace example, see [Dashboard example](dashboard.md).

---

## Money

### Economic Value

`sensor.alpha_ems_economic_value` — **EUR**

**Disabled by default (#5314).** It duplicates `net_return_after_wear`, which stays enabled; the diagnostics `economic_value` key is unchanged.

The realised net value of the LP ledger: the sum of the closed days since the accounting
start, the same figure `battery_return` divides by your net investment (see
[Economics](economics.md#one-ledger-behind-the-financial-sensors)).

`0.00` and `unknown` differ: `0.00` is a valid answer. `unknown` carries
`unavailable_reason` (`no_finalised_days`, `no_finalised_days_in_accounting_period`).

**The four terms that add up to today** — see [Economics](economics.md):
`realised_today_eur`, `in_progress_interval_eur`, `remaining_expected_today_eur`,
`forecast_revaluation_eur`, together `total_economic_value_today_eur`.

**The energy-value split:** `realised_self_consumption_value_eur`,
`realised_export_value_eur`, `realised_load_shifting_value_eur`,
`realised_energy_value_eur`.

**Also:** `decision_advantage_eur` (the same number as the state — a from-now comparison
that must **not** be added to the four terms), `accounting_basis`,
`accounting_unavailable_reason`, `stored_energy_marginal_value_eur_kwh`,
`current_import_price_eur_kwh`, `current_export_price_eur_kwh`, `horizon_from`,
`horizon_to`, `tomorrow_prices_known`.

**`figure_basis` is the most useful attribute on this sensor.** It maps every euro figure
to `measured`, `attributed`, `estimated` or `unclassified` — and therefore tells you
which numbers may legitimately be added together.

**When `unknown`?** `no_finalised_days` (no closed day yet), `no_finalised_days_in_accounting_period`,
or `plan_unavailable` outside LP steering.

### Battery Return

`sensor.alpha_ems_battery_return` — **%**

What percentage of your net investment has been recovered by realised benefit. Measured
cash only; no forecast reaches it.

**Investment:** `gross_investment_eur`, `subsidy_eur`, `other_one_time_credit_eur`,
`net_investment_eur`.

**Result:** `cumulative_realised_benefit_eur`, `remaining_to_recover_eur`,
`recovered_percent`, `average_realised_benefit_per_day_eur`, `sample_days`,
`trailing_30d_eur`, `trailing_90d_eur`.

**Payback:** `estimated_payback_date`, `estimated_payback_years`,
`payback_unavailable_reason`. While a per-device payback sensor is `unknown` for
`insufficient_history` it also carries `sample_days`, `needed_days`, `complete_days` and
`incomplete_day_details`.

**Provenance:** `investment_date`, `accounting_start_date`, `sealed_through`,
`unsealed_past_days`, `unsealed_by_reason`, `lifetime_history_complete` and more — these
say which days were counted, which were not, and why.

**When `unknown`?** `battery_investment_not_configured` (option `battery_investment_require_configured` is on and no battery amount is set), `no_investment_configured` (the net investment is zero or negative, or there is no purchase date),
`no_finalised_days` (no day has closed yet) or `no_finalised_days_in_accounting_period`.

### Realised savings and payback

`sensor.alpha_ems_savings_versus_no_battery` — **EUR**

Import saving plus export gain compared with no battery and no smart boiler, before wear.
Realised figure over the sealed days kept; see
[Financial definitions](../ems-ng/FINANCIAL_DEFINITIONS.md). Attribute `level` is `realised_cash`, next to `sealed_days` and `period` (also shown as `days` and `window`), plus `sealed_dates` (the ISO dates actually summed), `system_total_sum_eur` and `baseline_total_sum_eur` (the two sums over those days; the sensor value is their difference; the baseline sum is `null` for the no-battery sensor, and both sums are `null` without sealed days). The comparison basis is named by `baseline` (`no_battery`), `wear_included` (`false`) and `stored_value_included` (`false`).

`sensor.alpha_ems_savings_versus_self_consumption` — **EUR**

The total of the system (net return after wear plus the value of its change in stored
energy) minus the total of plain self-consumption over the same flows. Sealed days without a
stored baseline total are left out and counted in `legacy_baseline_days_excluded`. Attribute `level` is `realised_incl_stored_value`, next to `sealed_days` and `period` (also shown as `days` and `window`). The comparison basis is named by `baseline` (`plain_self_consumption`), `wear_included` (`true`) and `stored_value_included` (`true`). The daily reconciliation against the finance day rows leaves out days without a usable row figure and reports them in `reconciliation_excluded_dates` (ISO dates, ascending, at most the 8 most recent) and `reconciliation_excluded_count` (the full count); `[]` / 0 when none or before the first check.

`sensor.alpha_ems_net_return_after_wear` — **EUR**

Import saving plus export gain minus wear. Over the sealed days kept, so it can fall when
the oldest day ages out. The attributes `baseline` (`house_without_battery`) and `basis_note` (plain English, not translated) name the baseline: the saving against a house without a battery, wear included, no stored-energy value, not a cash balance. The `baseline` of this sensor is a different attribute from the baseline ids `no_battery` and `plain_self_consumption` of the two savings sensors above. Attribute `level` is `after_wear`, next to `sealed_days` and `period`. See "Four savings figures" in [Economics](economics.md).

Headline savings figure per period: day `ng_net_return_today`, month `ng_net_return_month`, total `net_return_after_wear`. All other savings figures are a different level or day set. The diagnostics block `savings_definitions` lists the same mapping as `headline_per_period`; the table is in `docs/ems-ng/FINANCIAL_DEFINITIONS.md`.

The attributes `<scope>_<figure>_reason`, `<scope>_<regime>_<figure>_reason`, `<scope>_<regime>_<figure>_reason_code`, `<scope>_<figure>_missing_first` and `<scope>_<figure>_missing_last` (and `today_<figure>_reason`) are live-only: they stay on the state but are not recorded, so the recorded attributes stay under the 16384-byte recorder limit. They are absent from history graphs and the long-term record; figure values, `_days_used` and `<scope>_<figure>_reason_code` stay recorded.

The attributes `missing_days` (ISO dates, ascending, at most the 8 most recent) and `missing_days_total` list the calendar days inside the stored range that have no finance day row; empty / 0 without gaps. The attributes `unfigured_days` (ISO dates, ascending, at most the 8 most recent) and `unfigured_days_total` list the days that have a row but no `actual_net_cost_eur` figure; empty / 0 without such rows. Such a missing day is rebuilt once per local day from recorder statistics when possible (labelled `reconstructed`, an estimate); see [Diagnostics](diagnostics.md).

`sensor.alpha_ems_payback_total` — **days**

The investment minus the cumulative sealed net return, divided by the mean daily net
return over the last 90 complete sealed days, summed over all devices. At least 30 such
days are needed, otherwise `unknown` with `insufficient_history`. `unknown` with a reason
also when any device has no known investment.

The per-device payback sensors (for example `payback_battery`) stay `unknown` with
`insufficient_history` below 30 complete days and then show `sample_days` (the complete
days in the trailing window, the count compared with the minimum) and `needed_days` (30)
in their attributes, so you can see the progress. `complete_days` repeats `sample_days`;
`incomplete_day_details` lists at most the last 31 sealed days with missing minutes (`date`,
`incomplete_minutes`, `reason`, `covered_share`, `counts_for_payback`; a day with at least 95% coverage and no unpriced minute counts). No early estimate is shown.

The payback sensors also carry `payback_seasonal_days`, `payback_seasonal_reason` and
`payback_seasonal_basis`: the same payback with the trailing mean multiplied by a seasonal
factor from a static public PV-yield profile, so winter-only measurements no longer set the
whole forecast (winter-only days give a factor above 1, summer-only days below 1). The
value is a number only when at least 3 calendar months (10 or more complete days each) are
observed; otherwise it is `null` with `insufficient_history`. The basis names `factor_source`
(`static_pv_yield_profile`), `label` (`estimate`), `factor`, `days_covered` and
`months_covered`. It is a reporting estimate; the sensor value itself is unchanged and no
dispatch decision uses it.

Every payback sensor, the total included, carries a separate **realised** group next to
the forecast group below. It only reads sealed history and never the forecast:

| Attribute | Group | Meaning | Reason codes |
|---|---|---|---|
| `investment_eur` | realised | The amount the sensor is measured against; unset is `null` | |
| `realised_net_saving_eur` | realised | Cumulative sealed net saving after wear | |
| `recovered_pct` | realised | Share of the investment recovered, rounded to two decimals (the card shows the same value) | |
| `annual_return_pct_realised` | realised | Realised saving per year as a percentage of the investment, from the counted complete days | |
| `annual_return_reason` | realised | Why the annual return is `null` | `insufficient_history` (below 30 counted days), `no_realised_benefit`, `no_realised_source`, `no_investment_configured`, `battery_investment_not_configured` |
| `forecast` | forecast | Always `true`; marks the forecast group | |
| `forecast_remaining_payback_years` | forecast | Remaining payback from the trailing mean | |
| `forecast_annual_return_pct` | forecast | Annual return from the trailing mean | |
| `forecast_basis` | forecast | `trailing_mean` | |
| `forecast_reason` | forecast | Why the forecast values are `null` | `insufficient_history`, `no_realised_benefit`, `no_realised_source`, `no_investment_configured`, `battery_investment_not_configured` |

An amount that is not set is unknown, never zero: the values stay `null` with
`no_investment_configured`. No solar panel price is assumed. The battery amount
(`battery_investment_eur`) also feeds the wear cost; the solar panel, heat pump and boiler
amounts are reporting only and change no plan. When the option `battery_investment_require_configured` is on (default off), an unset battery amount is also unknown here (`battery_investment_not_configured`) instead of the default 9,750 EUR net; the wear cost and the plan keep the default. Without a realised source the boiler and heat pump sensors are enum sensors whose state is the translated
"Not applicable (… in shadow)" text (state key `not_applicable_shadow`, shown in the Home Assistant language); they carry `status: not_applicable_shadow` and `unavailable_reason: no_realised_source` (with `unavailable_reason_text`) until a realised source is registered (the boiler is in shadow mode); PV
shows `no_realised_benefit` only until metered days exist.

Every payback sensor, the total included, also carries a separate, clearly marked forecast
group of exactly five attributes: `forecast` (always `true`), `forecast_remaining_payback_years`,
`forecast_annual_return_pct`, `forecast_basis` (`trailing_mean`) and `forecast_reason`. It is
computed from the trailing mean of the last 30 complete days (the total from the summed
investment, summed saving and summed means), unlike the realised attributes, which only
read sealed history. Below 30 complete days both values are `null` with `insufficient_history`;
a mean that is not positive gives `no_realised_benefit`; an unknown amount gives
`no_investment_configured`. It differs from `payback_seasonal_*` (a seasonally scaled payback
in days). Reporting only (shadow): no plan or dispatch decision reads it.

This sensor is created only when at least two devices have both an investment amount and a
measured-return source (otherwise it would equal the single device sensor, or stay unknown).
When it is not created, an existing entry is removed silently at setup; no repair notice is
raised.

---

## Control

The controls are Control Mode and the EV charge-now switch. The climate settings, the EV target
state of charge and the EV departure time are options (see *Removed configuration entities*).

### Control Mode

`select.alpha_ems_control_mode` — **the only writable entity**

| Shown | Stored | Meaning |
|---|---|---|
| Off | `off` | Watches, sends nothing |
| Shadow | `shadow` | Decides fully, sends nothing |
| Live | `active` | Permitted actions may be sent |

The stored value `active` and the label "Live" differ on purpose: `active` is what every
stored document already says, "Live" is the clearer word.

Changing the mode refreshes the plan immediately, without the usual debounce.

See [Control and safety](control-and-safety.md).

---

## Emergency reserve (optional)

These eight sensors exist only when the emergency reserve is switched on in the options. With it off they are not created and the count above does not change. A sensor is unavailable (never 0) until the first reserve decision exists. No postcode, coordinates or API key appears in any attribute.

| Name | Entity | Unit | Attributes |
|---|---|---|---|
| Emergency reserve | `sensor.alpha_ems_emergency_reserve_percent` | % | — |
| Emergency reserve energy | `sensor.alpha_ems_emergency_reserve_kwh` | kWh | — |
| Emergency backup duration | `sensor.alpha_ems_emergency_backup_hours` | h | — |
| Emergency reserve reason | `sensor.alpha_ems_emergency_reserve_reason` | text | level, reason_code, window_start, window_end, next_change_at, next_change_reason |
| Emergency weather warnings | `sensor.alpha_ems_emergency_weather_warnings` | count | warnings (phenomenon, level, valid_from, valid_to) |
| Emergency grid interruptions | `sensor.alpha_ems_emergency_interruptions` | count | interruptions (start, end, planned, source) |
| Emergency reserve cost | `sensor.alpha_ems_emergency_reserve_cost` | EUR | — |
| Emergency sources healthy | `sensor.alpha_ems_emergency_sources` | count | sources (status, fetched_at, age_s, detail) |

---

## Migration and replacement table

**Only the entities marked *retired* are gone.** Every other entity on this page still exists. Deprecated entities
get a repair notice and a `deprecated_use` attribute, and are removed in a later release.

| Old entity | New place | History behaviour |
|---|---|---|
| `sensor.alpha_ems_learning_days` | `sensor.alpha_ems_load_forecast_error_trend` | Same `unique_id`: history is kept until removal |
| `sensor.alpha_ems_forecast_error_yesterday` | `sensor.alpha_ems_forecast_reliability` | Same `unique_id`: history is kept until removal |
| `sensor.alpha_ems_throughput_today` (ng_throughput_today, retired) | `sensor.alpha_ems_battery_throughput` (not an energy sensor) | **Removed.** The entity is no longer created and has no separate quantity: Battery Throughput is the same value. Its registry entry is removed at setup; the recorder history stays. A repair notice names the replacement while the entry exists |
| `sensor.alpha_ems_learning_confidence` (retired) | `sensor.alpha_ems_load_forecast_error_trend` | **Removed.** The entity is no longer created. Its registry entry and history stay; a repair notice names the replacement while the entry exists |
| `sensor.alpha_ems_forecast_error_7_days` (retired) | `sensor.alpha_ems_forecast_reliability` | **Removed.** The entity is no longer created. Its registry entry and history stay; a repair notice names the replacement while the entry exists |
| Frank Quarter Prices price sensors | `sensor.alpha_ems_import_price` / `sensor.alpha_ems_export_price` | See [Migrating from Frank Quarter Prices](migration-frank-quarter-prices.md) |

- An entity that keeps its `unique_id` keeps its history.
- After a deprecated entity is removed, its long-term statistics stay in Home Assistant as
  orphans. Nothing deletes them.
- **beta.61 migration.** The retired sensors above are replaced by the expectation sensors
  (`expected_remaining_load`, `actual_load_so_far`, `forecast_reliability`). Update
  dashboards and automations that used them; the repair notice names the replacement.
- The new entities of this release (prices, mirrors, plan series, problem, throughput) are
  additions and replace nothing else.

---

## What about the logbook?

**"Trading Log" is not an entity.** There is no `sensor.alpha_ems_trading_log`. It is a
Home Assistant logbook view, fed by events *Economic Action* fires at each transition in
a campaign's lifecycle.

[docs/TRADING_LOG.md](../TRADING_LOG.md) contains a worked example with YAML you can
copy.

---

## Further reading

[Economics](economics.md) · [How Alpha EMS works](how-it-works.md) ·
[Diagnostics](diagnostics.md)
