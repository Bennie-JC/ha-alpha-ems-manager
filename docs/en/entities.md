🇳🇱 [Nederlands](../nl/entities.md) | 🇬🇧 **English**

# Sensors and entities

**In one sentence:** Alpha EMS creates **56 sensors, one binary sensor, one select and one switch** — 59 in total, plus up to three optional expectation sensors and the COP forecast error trend sensor (airco planning only).

<!-- entity-count: 59 -->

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

**3. Everything is a primary entity.** There are no diagnostic entities. And with no data
they read `unknown`, not `unavailable` — you only see `unavailable` when the integration
itself is not loaded.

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
| [Dynamic Battery Reserve](#dynamic-battery-reserve) | kWh | advisory |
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
| Insight sensors (12, see [below](#insight-sensors)) | various | insight |
| [Control Mode](#control-mode) | — | **control (writable)** |
| [EV Charge Now](#ev-charge-now-switch) | — | **switch (writable)** |

The overview lists 34 rows. The insight sensors count as one row but are twelve entities,
which makes 44 sensors, one binary sensor, one select and one switch.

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
LP plan it falls back to the legacy forecast (`source: legacy_forecast`).

**Shares:** `base_kwh`, `ev_kwh` and `components` (other planned loads, by name) add up to
the state. `source` is `lp` or `legacy_forecast`.

**Key attributes:** `actual_so_far_kwh` (measured today so far),
`forecast_remaining_kwh`, `measured_so_far_kwh` (raw, before subtraction),
`flexible_load_so_far_kwh` (EV energy removed), `model_days`, `confidence_percent`,
`adaptation_applied` and `adaptation_ratio` (whether and how much today's measurement
rescaled the forecast), `day_type`, `intervals_today`.

**When `unknown`?** When there are too few learned days. No forecast is more honest than
an invented number.

**No long-term statistics.** A prediction should not sit beside measured consumption on
the Energy dashboard.

### Expected House Load Tomorrow

_Shown as "Expected House Load Tomorrow (incl. EV)"; total = base + EV, `includes` lists `base` and `ev`._

`sensor.alpha_ems_expected_house_load_tomorrow` — **kWh**

The same, for tomorrow (EV included), with the shares `base_kwh`, `ev_kwh` and
`components`.

**Attributes:** `forecast_total_kwh`, `model_days`, `day_type`, `day_type_pooled`
(whether weekdays and weekends are still pooled for lack of data), `windows_used_days`,
`intervals_tomorrow`, `confidence_percent`.

### Learning Days

`sensor.alpha_ems_learning_days` — count

⚠️ **Deprecated.** Use `sensor.alpha_ems_load_forecast_error_trend` instead. The sensor stays for now and carries a `deprecated_use` attribute. See the [migration table](#migration-and-replacement-table).

Calendar days with enough usable data. A day counts at 80 % coverage or better, and only
when complete; today therefore never counts.

**Attributes:** `retained_days`, `retained_intervals`, `history_start`, `history_end`,
`rejected_quarters`, `flexible_load_configured`, `intervals_without_flexible_data`,
`last_rejected_reason`.

### Forecast Error Yesterday

`sensor.alpha_ems_forecast_error_yesterday` — **kWh**

⚠️ **Deprecated.** Use `sensor.alpha_ems_forecast_reliability` instead. The sensor stays for now and carries a `deprecated_use` attribute. See the [migration table](#migration-and-replacement-table).

The difference between forecast and measurement. **Positive means the forecast was higher
than reality.**

**Attributes:** `absolute_error_kwh`, `error_percent`, `predicted_kwh`, `actual_kwh`,
`mae_kwh_per_interval`, `intervals_compared`, `intervals_in_day`, `horizon_days`,
`comparison_basis`.

**When `unknown`?** When the day could not be compared. Zero is the value of a perfect
forecast, not of a missing one.


---

## The battery

### Battery Owner

`sensor.alpha_ems_battery_owner` — enum

Who currently controls the battery: the integration, you, or another writer. See
[Battery owner](../ems-ng/BATTERY_OWNER.md) for the kinds and the outcome mapping.

### Campaign Starts Today

`sensor.alpha_ems_campaign_starts_today` — count

How many charge campaigns started today (local day), so pulsing is visible.
Consecutive charging quarters count as one start; the counter resets at midnight.

### Planned Battery Power

`sensor.alpha_ems_planned_battery_power` — **kW**

The quarter-average power implied by the plan. **Positive is into the
battery.**

⚠️ This is the plan's own convention and is unrelated to your configured *battery power
sign convention*. It is also an *average*, not a setpoint.

**Attributes:** `requested_mode`, `requested_power_kw`, `allowed_energy_kwh`,
`limiting_constraints`, `policy`, `policy_version`, `sign_convention`, `basis`.

### Usable Battery Energy

`sensor.alpha_ems_usable_battery_energy` — **kWh**

How much energy is available above your floor.

**Attributes:** `battery_soc_percent`, `capacity_kwh`, `stored_energy_kwh`,
`configured_min_soc_percent`, `effective_min_soc_percent`, `reserve_source`,
`coverage_hours`, `basis`.

⚠️ **This is an upper bound.** It applies a single efficiency figure and does not model
the inverter's own standby draw, so it is slightly optimistic.

### Dynamic Battery Reserve

`sensor.alpha_ems_dynamic_battery_reserve` — **kWh**

How much energy the battery should be holding right now.

**Note: this is an energy in kWh, not a percentage.** The corresponding percentage is in
`required_reserve_soc_percent`.

**Attributes:** `required_reserve_soc_percent`, `configured_min_soc_percent`,
`reserve_shortfall_kwh`, `reserve_reachable`, `replenishment_dependency_kwh`,
`lower_bound_reason`, `intervals_evaluated`, `basis`, `reserve_source`, `effective_floor_kwh`,
`effective_floor_percent`, `effective_floor_source`, `emergency_floor_kwh`,
`outage_backup_hours`, `unavailable_reason`, `unavailable_reason_text`. See
[Emergency reserve](emergency-reserve.md) for how the reserves combine.

**`replenishment_dependency_kwh` is the attribute to know:** it says how much of the
reduction rests on sun that has not arrived yet. When it is large, the figure beside it
is optimistic.

**This is not a maximum.** The requirement falls while replenishment is close and rises
once it has passed. Around midday it can be as low as your configured floor — correctly,
because the afternoon sun refills the pack well before the evening peak.

**When `unknown`?** Without a forecast, or without a usable battery configuration. Never
a fabricated zero.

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
| `battery_planned_power` | `plan_source`, `basis`, `sign_convention` (`lp` / `lp_plan`) | LP plan, current step |
| `economic_action` | `plan_source`, `basis` (`lp` / `lp_plan`) | LP plan |
| `economic_value` | `plan_source`, `basis` (`lp` / `lp_ledger`), `realised_export_value_eur`, `realised_self_consumption_value_eur`, `realised_energy_value_eur` | LP ledger |
| `battery_roi` (entity `battery_return`) | `plan_source`, `basis` (`lp` / `lp_ledger`), `lp_sealed_days`, `lp_incomplete_days`, `daily_delta_eur` | LP ledger, sealed days only |
| `minimum_soc_forecast` | `plan_source`, `basis` (`lp` / `lp_plan`), `reason`, `minutes_until` | LP plan; `reason` is the plan's reserve-floor reason |
| `lp_plan_series` | `plan_source`, `basis` (`lp` / `lp_plan`), `quarters`, `step_minutes`, `battery_kw_sign` | LP plan, whole horizon |
| `expected_house_load_today` | `plan_source`, `basis` (`lp` / `lp_plan`), `lp_house_load_kw`, `lp_house_load_total_kwh` | LP plan load series |
| `expected_house_load_tomorrow` | `plan_source`, `basis` (`lp` / `lp_plan`), `lp_house_load_kw`, `lp_house_load_total_kwh` | LP plan load series |
| `dynamic_battery_reserve` | no plan_source; own `basis` (not an LP value), `required_reserve_raw_percent` | Reserve calculation, not plan-sourced |

Notes:

- **`battery_kw` sign.** In the `quarters` of `lp_plan_series`, `battery_kw` is positive
  when the battery charges and negative when it discharges. It is the AC energy of the
  step (charge minus discharge, kWh) divided by the step length in hours. The same
  convention applies to `planned_power_kw` on `battery_planned_power`; it is the plan's
  own and is unrelated to the configured `battery_power_sign`.
- **`quarters`** is a list with one entry per LP step over the full solver horizon, with
  `start`, `soc_pct`, `soc_kwh`, `battery_kw`, `house_load_kw`, `pv_kw`, `import_kw`,
  `export_kw`, `import_price`, `export_price` and `action`. It is not recorded in the
  history database.
- **Instants** such as `start` use a single ISO-8601 UTC format.
- **`reason`** on `minimum_soc_forecast` is the reserve-floor reason of the plan
  projection.
- **`incomplete_minutes`** on the net-return sensors counts the minutes of a day for
  which the ledger lacks data.
- **`daily_delta_eur`** lists the newest sealed days as `date`, `delta_eur`, `sealed`.
- **`required_reserve_raw_percent`** on `dynamic_battery_reserve` is the required reserve
  before it is capped at 100 %.

### Economic Action

`sensor.alpha_ems_economic_action` — `charge` · `export` · `mixed_buy` ·
`idle` (with `hold`, `discharge`, `curtail_pv` also declared)

What is economically happening **right now**.

**Attributes:** `owned` (is this dispatch ours?), `mode` (`off`/`shadow`/`active`),
`purpose`, `campaign_id`, `run_id`, `planned_kwh`, `realised_kwh`, `power_kw`,
`started_at`, `capability_action`, `execution_blocked_reason`.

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

**About the next campaign:** `starts_at`, `ends_at`, `planned_kwh`, `power_kw`,
`purpose`, `campaign_id`, `run_id`, `price_eur_kwh`, `expected_value_eur`, `reason`.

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
| `expected_value_eur` | What it is expected to earn |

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
`blocker_count`, and `blockers`: every blocker, primary first, each with `code`,
`component`, `reason` and the concrete `step` that resolves it. The same list is in
the diagnostics download under `steering`. With the default options the first step is
usually "Set the Control Mode entity to Live". Texts are loaded when the integration
starts, so a language change shows after a reload.

## Plan, prices and measured values

### EV sensors

These three sensors show what the EV plan does. They are unknown while EV planning is off.

`sensor.alpha_ems_ev_charge_plan` — timestamp

When the next planned charge block starts. **Attributes:** `next_start`, `next_kwh` (grid
energy of that block) and `planned_total_kwh` (grid energy of the plan until departure).

`sensor.alpha_ems_ev_expected_soc_at_departure` — **%**

The state of charge the plan reaches at departure. It is unknown, not 0, when the car's
SoC or the battery size is not known.

`sensor.alpha_ems_ev_decision_reason` — enum

Why the charger is on or off now: `charging`, `waiting`, `after_departure`,
`not_connected`, `disabled`, `at_target`, `capped` or `input_problem`. The attribute
`detail` carries the raw reason code.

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

`sensor.alpha_ems_expected_base_load` — kWh

The load that is not one of the planned flexible devices.

`sensor.alpha_ems_expected_base_load_today_without_ev` — kWh

The expected base load of today without EV charging.

`sensor.alpha_ems_expected_base_load_tomorrow_without_ev` — kWh

The expected base load of tomorrow without EV charging.

`sensor.alpha_ems_tariffs_updated` — timestamp (diagnostic)

When the last supplier period was applied automatically; empty before any. Its attributes name the effective period and ids, never an amount.

`sensor.alpha_ems_expected_pv` — kWh

The PV energy the plan expects to use.

`sensor.alpha_ems_expected_heating_cooling`, `sensor.alpha_ems_expected_boiler` and
`sensor.alpha_ems_expected_ev_need` — kWh

Only created when airco/heat pump planning, boiler planning or an EV charger is set up.

`sensor.alpha_ems_measured_load_so_far` — kWh

The whole-house consumption measured so far today, **EV included** (attribute
`includes_ev: true`; `base_kwh` and `ev_kwh` give the split). The EV is part of the house
meter and is never added on top.

`sensor.alpha_ems_actual_load_so_far` ("Base load so far") — kWh

The baseline consumption so far today, with the EV and the flexible roles left out
(attribute `excludes`). Its key and unique id are unchanged; only the name changed, so a new
installation gets the entity id `sensor.alpha_ems_base_load_so_far`.

`sensor.alpha_ems_expected_remaining_load` — kWh

What the plan still expects from now to midnight; never negative.
`sensor.alpha_ems_expected_house_load_today` equals `measured_load_so_far` plus
`expected_remaining_load`.

`sensor.alpha_ems_expected_net_import` and `sensor.alpha_ems_expected_net_export` — kWh

The plan's net import or net export for the rest of today (never negative). Without PV they
are unknown: no import or export is claimed.

`sensor.alpha_ems_expected_energy_cost` — EUR

The plan's expected cost for the rest of today (import times price minus export times
price). Unknown without prices.

`sensor.alpha_ems_forecast_reliability` — %

100 minus the absolute 7-day bias (%) of the active load forecaster, from
`forecast_error_trend_load`. Unknown with too little data.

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

## Problem binary sensor

`binary_sensor.alpha_ems_problem` — device class *problem*

On while a problem holds. The `issues` attribute lists short codes: `repair_open` (an open
repair of a problem family), `fallback_active` and `stale_data` (stale prices or PV
forecast). Off with an empty list. The informational deprecation notices below do not
count.

---

## EV charge-now switch

`switch.alpha_ems_ev_charge_now` — turns on a manual "charge now"

While on, the plan requires the EV target as early as it fits, or as much of it as is
deliverable (reason `charge_now_partial`). The switch only changes the plan input: every
write still passes the existing write gates, and charging stays blocked while the outage
state is not `normal`. It turns itself off at the target SoC or when the cable is removed,
and it is off after a restart (the state is kept in memory only).

---

## Insight sensors

Thirteen sensors that explain what the EMS planner intends and what it earned. They read the
latest insight snapshot and are `unknown` until one exists; an unknown value is never `0`.

| Sensor | Entity | Unit | Notes |
|---|---|---|---|
| Next action | `sensor.alpha_ems_next_action` | — | `charge`, `discharge`, `hold`, `curtail` |
| Decision reason | `sensor.alpha_ems_decision_reason` | — | reason key; attributes `binding` and the explanation parameters |
| Decision explanation | `sensor.alpha_ems_decision_explanation` | — | one sentence (NL or EN, per the Home Assistant language, at most 255 characters) on what the plan does now, with the estimated euro benefit versus leaving the battery idle; shows no euro amount on unconfirmed tariffs. Attributes: `action`, `benefit_eur`, `alternative`, `estimate`, `tariffs_confirmed`, `reasons`, `chosen_cost_eur`, `alternative_cost_eur`, `text_en`, `text_nl` |
| Plan horizon | `sensor.alpha_ems_plan_horizon` | h | length of the current plan |
| Plan net cost | `sensor.alpha_ems_plan_net_cost` | EUR | forecast over a moving horizon, no state class |
| Solve time | `sensor.alpha_ems_solve_time` | ms | measurement |
| Active strategy | `sensor.alpha_ems_active_strategy` | — | `lp`, `native`, `off` (`dp` is a legacy value that is being removed) |
| System status | `sensor.alpha_ems_system_status` | — | `ok`, `warning`, `problem`: the worst installation health check result; attributes hold the counts and the failing check ids |
| Battery efficiency | `sensor.alpha_ems_battery_efficiency` | % | The learned battery round-trip efficiency; attributes `configured`, `learned` and `gap_pct` (learned minus configured). Unknown until learned, with `unavailable_reason` saying why |
| Fallback reason | `sensor.alpha_ems_fallback_reason` | — | `unknown` when there is no fallback |
| Net return today | `sensor.alpha_ems_net_return_today` | EUR | total, resets at local midnight |
| Net return this month | `sensor.alpha_ems_net_return_this_month` | EUR | total, resets on the first of the month at local midnight |
| Start advice | `sensor.alpha_ems_start_advice` | timestamp | the advised start of a flexible load; attributes `end`, `cost_eur`, `saving_eur`; unavailable without advice |
| Equivalent cycles today | `sensor.alpha_ems_equivalent_cycles_today` | cycles | throughput divided by twice the configured nominal capacity (the plan only as fallback); a proxy, not a battery-health measure |
| Forecast error trend (load, PV, COP) | `sensor.alpha_ems_load_forecast_error_trend`, `sensor.alpha_ems_pv_forecast_error_trend`, `sensor.alpha_ems_cop_forecast_error_trend` | kWh | 7-day MAE of the active forecaster; attributes hold 24 h / 7 d / 30 d MAE and bias, the weekly trend (max 12 weeks) and sample counts; unknown with too little data |

The two net-return sensors carry the components as attributes: `import_saving_eur`,
`export_gain_eur`, `wear_eur`, `soc_adjust_eur`, `total_eur`.

For a copy-paste Lovelace example, see [Dashboard example](dashboard.md).

---

## Money

### Economic Value

`sensor.alpha_ems_economic_value` — **EUR**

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
`payback_unavailable_reason`.

**Provenance:** `investment_date`, `accounting_start_date`, `sealed_through`,
`unsealed_past_days`, `unsealed_by_reason`, `lifetime_history_complete` and more — these
say which days were counted, which were not, and why.

**When `unknown`?** `no_investment_configured` (you entered no amount),
`no_finalised_days` (no day has closed yet) or `no_finalised_days_in_accounting_period`.

---

## Control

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

These nine sensors exist only when the emergency reserve is switched on in the options. With it off they are not created and the count above does not change. A sensor is unavailable (never 0) until the first reserve decision exists. No postcode, coordinates or API key appears in any attribute.

| Name | Entity | Unit | Attributes |
|---|---|---|---|
| Emergency reserve | `sensor.alpha_ems_emergency_reserve_percent` | % | — |
| Emergency reserve energy | `sensor.alpha_ems_emergency_reserve_kwh` | kWh | — |
| Emergency backup duration | `sensor.alpha_ems_emergency_backup_hours` | h | — |
| Emergency reserve reason | `sensor.alpha_ems_emergency_reserve_reason` | text | level, reason_code, window_start, window_end |
| Emergency weather warnings | `sensor.alpha_ems_emergency_weather_warnings` | count | warnings (phenomenon, level, valid_from, valid_to) |
| Emergency grid interruptions | `sensor.alpha_ems_emergency_interruptions` | count | interruptions (start, end, planned, source) |
| Emergency reserve next change | `sensor.alpha_ems_emergency_next_change` | timestamp | next_percent |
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
