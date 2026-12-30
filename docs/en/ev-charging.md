🇳🇱 [Nederlands](../nl/ev-charging.md) | 🇬🇧 **English**

# EV charging

Alpha EMS can plan the charging of one electric car together with the house battery, and
(only when you allow it) switch the charger. This page explains the setup, how the plan is
made, how charging interacts with a grid outage, the charge-now switch and the safety
gates. All entity ids below are examples.

---

## Overview

EV charging is a flexible load: the planner moves it to the cheapest quarter-hours before
the departure time, uses solar surplus where it can and never lets it starve the reserve
the battery holds for an outage. Everything is **off by default**. Planning is a separate
consent from control, and neither implies the other.

---

## Configuration

Open the integration options and go to the EV pages. Nothing is stored until you save a
page, so existing installations keep working unchanged.

| Setting | Key | Meaning |
|---|---|---|
| Plan EV charging | `ev_planning_enabled` | Turns planning on. Off by default. |
| Cable-connected entity | `ev_charger_entity` | Tells Alpha EMS whether the car is plugged in. |
| Charge power sensor | `ev_power_entity` | Measured charge power, for example `sensor.charger_power`. |
| Car SoC sensor | `ev_soc_entity` | State of charge of the car, in percent. |
| Net battery size | `ev_battery_kwh` | Usable battery capacity in kWh. |
| Minimum SoC | `ev_min_soc` | The charge you always want at departure (hard minimum, default 20 %). |
| Target SoC | `ev_target_soc` | The charge you would like at departure (soft target, default 80 %). |
| Car charge limit sensor | `ev_charge_limit_entity` | Optional number or sensor of the car integration with the car's own charge limit (percent; a value of 1 or less without a `%` unit counts as a fraction; above 100 is clamped to 100). When readable it is the target SoC, so there is nothing to set per session. When it is set but unreadable, `ev_target_soc` is used and the plan reason is `car_limit_unavailable`. Read only: nothing is ever written to the car. |
| Use target instead of car limit | `ev_target_soc_override` | Off by default. When on, `ev_target_soc` wins over the car's limit. |
| Charger window | `ev_window_start`, `ev_window_end` | Optional local times. When both are set, the shadow plan schedules charging steps only inside the window (it may run past midnight). With none or only one set there is no window. `ev_shadow` diagnostics show `window_source` (`option` or `none`). A window with too little room gives the `capped` reason. |
| Charge stop time | `ev_charge_stop_enabled`, `ev_charge_stop_time` | The bound is off by default (`ev_charge_stop_enabled`, so plans stay as before); switch it on to apply it. Local time the car itself stops charging (default `02:30`; the car or charger setting, nothing is written to it). The plan and the shadow joint plan allow no charging step from this time until the charger window start (when a window is set), otherwise until the departure time, or the horizon end without a departure; quarters before the stop stay allowed. It is combined with the charger window (both masks apply). Clear the field to switch the bound off. `ev_shadow_joint` diagnostics show `stop_time_local` and `stop_shortfall_kwh` (the kWh the bound removes from the reachable need). |
| Departure times | `ev_departure_mon` … `ev_departure_sun` | One optional time per weekday. A day without a time falls back to `ev_departure_time`, and without that there is no departure. |
| Power limits | `ev_power_min_w`, `ev_power_max_w` | Lowest and highest charge power the charger accepts. |
| Phases | `ev_phases` | One or three phases (default 1). |
| Charge efficiency | `ev_charge_efficiency` | Share of grid energy that reaches the battery (default 0.9). |
| Session energy sensor | `ev_energy_added_entity` | Optional sensor with the energy of the current charge session in kWh, for example the charger's own session energy sensor. It must be a per-session counter that resets to zero at the start of each session: a lifetime total does not work with the SoC estimate. The entity in use is shown as `soc_energy_entity` in the `ev_shadow` diagnostics (`None` when unset or when the entity is a home-battery counter). A configured entity that is recognised as a home-battery counter is ignored at runtime, as if the option were unset: the charger counter or the power integration is used instead. |
| Grid import limit | `ev_grid_import_limit_kw` | Optional ceiling for the whole house; the plan stays below it. |
| Minimum target when SoC unknown | `ev_unknown_soc_min_target` | Optional, off by default. See below. |
| Wait for a fresh SoC | `ev_unknown_soc_wait_min` | Minutes after plug-in before the fallback below applies (default 30). |

The charger itself is controlled through up to four entities, all optional: a charge
switch (`ev_charge_switch_entity`), a current number (`ev_current_number_entity`), a power
number (`ev_power_number_entity`) and a mode select (`ev_mode_select_entity`). Alpha EMS
picks the finest control the entities allow: current, then power, then plain on/off.
Suggestions for these entities are offered in the form; you can always change them. The car charge limit, plug state, SoC age and session energy entities are suggested from their names (for example `charge_target`, `plug_state`, `vehicle_data_age`, `sessie_energie`). A suggestion only pre-fills the form: nothing is saved until you submit, and a field you cleared is never suggested again.

For a charger device (`ev_charger_device`, no generic entities) the EMS verifies each write
by reading the charger's present per-phase limit back. `ev_limit_readback_entity` (optional,
on the control targets page) names the entity to read it from: either attributes
`current_p1`, `current_p2` and `current_p3` in A, or a numeric state in A that applies to all
phases. Without it the attributes of `ev_charger_entity` are used. When neither gives a limit
the `ev_shadow` diagnostics show `limit_readback: readback_unavailable` and the live gate
stays closed (the stage acts as shadow); the shadow plan is still computed.

### Without a SoC sensor

Not every car exposes its charge. Without `ev_soc_entity` you can give the energy you need
instead: `ev_manual_kwh` (grid-side kWh to add) or `ev_manual_km` together with
`ev_kwh_per_100km`. The plan then uses that energy as the need. If the SoC sensor exists but
is stale, implausible or unavailable, the plan reports it (reason `soc_stale`,
`soc_implausible` or `soc_unavailable`) and falls back to the manual need when there is one.

Without a manual need, a stale or unavailable SoC gives no plan (and so no charging in live
mode). With `ev_unknown_soc_min_target` set, the plan first waits `ev_unknown_soc_wait_min`
minutes after plug-in for a fresh SoC. Once the wait has passed and the SoC is still stale or
unavailable, it plans towards that minimum target, assuming an empty battery (so it may
charge more than needed; it never exceeds the target SoC) and needs `ev_battery_kwh`. The
shadow diagnostics then show `plan_reason` `soc_fallback_min_target` and `need_source`
`unknown_soc_min_target`. A fresh SoC always wins; with the option off nothing changes.

---

## How the LP decides

The EV is one more load in the same linear programme (LP) that plans the battery. For every
quarter-hour until departure the LP weighs:

1. **Prices.** The import price of each quarter-hour, and the export price for solar that
   would otherwise be sold. From 2027 the import and export terms of the tariff differ, and
   both are part of the cost.
2. **Solar.** Forecast surplus is the cheapest energy there is, so charging moves to it.
3. **Losses.** The charge efficiency turns energy at the battery into energy from the grid.
4. **Reserve first.** The emergency reserve of the house battery has priority over the car.
5. **Departure.** The minimum SoC must be reached by departure when the power limits and the
   grid import limit allow it.
6. **Soft target.** Energy above the minimum, up to the target SoC, is charged only when it
   is cheaper than the shortfall price. The car is not charged at any price just to reach
   the target.

If the limits make the minimum impossible, the plan delivers as much as fits and says so in
the decision reason.

---

## Charge now

`switch.alpha_ems_ev_charge_now` is a manual override. While on, the plan requires the
target as early as it fits, or as much of it as is deliverable (reason
`charge_now_partial`). It is the one manual path that writes the Easee charger limit even
while `ev_control_stage` is `shadow`: while on and the cable is connected, the EMS writes the
configured maximum current; when it goes off (you, target reached, cable removed or a write
error) it writes limit 0 and retries a stop that could not be confirmed. This works with the
plan or with planning off. Every other gate still applies (control mode active, EV permit,
battery owner automatic, charger device) and charging stays blocked while the outage state is
not `normal`. Automatic EV planning, boiler, airco and charger automation stay in shadow.
It turns itself off at the target SoC (only evaluated while EV planning is on) or when the
cable is removed (always), and a restored on after a restart writes only once the cable is
connected. With EV planning off the charge runs until you switch off, the cable is removed
or the limit's time to live is no longer renewed.

**Resume and confirmation.** When the Easee charger status is `paused` or `awaiting_start`,
the switch first sends the Easee `action_command` with the action `resume` (through the same
gates as the limit write, never from the automatic plan), then the limit. The status comes
from the charger device's Easee status sensor (found through the entity registry). Within
300 seconds the charger must really charge (status `charging` and power above 0). If not, the
EMS writes limit 0 and turns the switch off. The switch attribute `takeover_failure` and the
last EV write result show the reason: `takeover_failed` (it did not start charging, or the
limit write failed after the resume), `authorization_required` (the charger was still
awaiting authorization at the deadline; authorize it with its RFID or app) or `status_unavailable` (the status could not be read at
the deadline). If the status is unknown at switch-on, no resume is sent and the limit is
written. When the status is `awaiting_authorization`, a `start` action is sent instead (once
per off-to-on write cycle, also for the automatic plan in the `live` stage), see
*Waiting for authorization* below. For the automatic plan no switch is involved: if the charger is still `awaiting_authorization` 300 seconds after that release, `ev_write.planned_release_failure` in the diagnostics shows `authorization_required` (no second command is sent).

---

## Departure time entity and the target

`time.alpha_ems_ev_departure_time` shows and sets the same option as the EV options form
(`ev_departure_time`). A change from the entity is written through the options update, so the
form shows the new value and the entry reloads once to apply it. There is no number entity for
the target any more: the car's own charge limit is the only limit, and `ev_target_soc` is only
the fallback target in the options form.

The target the plan uses is decided in this order: (1) `ev_target_soc` when
`ev_target_soc_override` is on, (2) the car's own charge limit when it is readable, (3)
`ev_target_soc`. Nothing caps it afterwards. When the car's limit
differs from that final target by more than 0.5 point, the `ev_status` attributes and the
`ev_shadow` diagnostics show `car_limit_pct`, `planned_target_pct`, `target_mismatch` and
`target_mismatch_reason` (`car_limit_above_plan` or `car_limit_below_plan`). In shadow mode
the charger's own schedule decides when the car stops, so with `car_limit_above_plan` the
car may charge beyond the plan; `shadow_note` then says `shadow_car_may_exceed_target`.
All of these are read-only and never change what is written.

---

## Outage interplay

Outage management has priority over the car. EV charging is allowed only while the outage
state is `normal`. In every other state (`suspected`, `partial`, `confirmed`, `recovering`,
`flickering`) a start is blocked, a running charge is stopped (also while the plan is
suspended), and the plan sees an EV load of zero. An unknown state counts as not allowed.
When the state returns to `normal` the plan resumes by itself on the next solve. The state
lags by one cycle, which the confirm window and the write gates absorb. Without outage
detection nothing changes.

---

## Dashboard sensors

Three sensors show what the plan does (see [Sensors and entities](entities.md)):

- `sensor.alpha_ems_ev_charge_plan`: when the next charge block starts.
- `sensor.alpha_ems_ev_expected_soc_at_departure`: the SoC the plan reaches at departure.
- `sensor.alpha_ems_ev_decision_reason`: why the charger is on or off now.

One more sensor combines them: `sensor.alpha_ems_ev_status` shows `no_car`, `waiting`,
`planned`, `charging`, `target_reached` or `fault`, with the planned start, expected end,
energy needed and expected cost as attributes. A fault carries its reason, including the
fallback to the minimum target when the car's SoC cannot be read. In `shadow` mode it
shows the plan only and makes no service call. It is never unknown: it shows
`not_configured` while planning is off and `no_plan` while planning is on but there is no
plan yet (the first cycle after a restart, or an EV planning cycle that failed).

Two ages describe how fresh the car SoC is. `soc_age_min` is the age of the reading: it comes
from the car's own age entity (`ev_soc_age_entity`) when that is set and usable, otherwise from
the `last_changed` of the SoC entity (`soc_age_source` says which). The car's age entity tells
when the car last woke up, not when the SoC value last changed. `soc_unchanged_min` is always
the minutes since the SoC entity's `last_changed`, so a frozen SoC stays visible while the car
reports a fresh age; it is `None` when that is unknown. It is an attribute of `ev_status` and a
key of the `ev_shadow` diagnostics block.

**Frozen SoC.** Some cars keep reporting the old SoC while they charge. When a session runs
(`running_since` set, charging now), the SoC entity last changed before the session started, at
least 10 minutes have passed and the charger's energy counter shows at least 0.5 kWh for this
session, the plan uses an estimate: the SoC plus the counter energy divided by the grid kWh per
SoC point (battery size and efficiency), clamped at 100 %. The old SoC may also be older than
`ev_soc_max_age_min`; with no running session such a SoC stays `soc_stale`. An implausible or
unavailable SoC is never estimated. The estimate already contains the session energy, so the
energy delivered since the reading is not subtracted again in that cycle. `soc_source` is
`measured`, `estimated_from_session`, or `None` when the SoC is unknown; `soc_reason` says why
the SoC is not used or why no estimate was made. `soc_age_source` keeps describing the measured
reading. The energy counter counts only when its `last_changed` is not more than 60 seconds
before `running_since` (otherwise it still holds the previous session), and a drop of more than
0.5 kWh within one session is a counter reset that switches the estimate off for that session.
This is plan input only: nothing is written to the car or the charger.

The other EV plan sensors are unknown while planning is off. Example cards are on the
[dashboard page](dashboard.md).

---

## Robustness

- **Stale or odd readings.** A reading older than 30 minutes, an impossible value or an
  unavailable entity is not trusted; the plan reports the reason instead of guessing.
- **Restart.** The shadow EV plan is stored and restored after a Home Assistant restart, so `planned_start` and `expected_end` do not move. The restored plan stays in place while the car stays connected and nothing changes. It is dropped when the car is unplugged, the departure, the charger limits or the efficiency change, or the planned target moves by more than 0.5 percentage points (a car SoC step alone does not drop it; when the target is unknown the energy need must stay within 1.5 kWh); a need that moved by more than 0.5 kWh replans it after the restore. The outcome is shown as `plan_restore` in the `ev_shadow` block; a changed price series replans it as usual. The running session (its start and the delivered energy counter) is stored too (at most every 5 minutes, or when the energy moved by 0.5 kWh): after a restart it is applied only when the charger reports charging now, its fresh status change is later than the stored start and the data is at most 15 minutes old; then the session start and the delivered energy continue instead of starting again. Otherwise the session starts afresh. A store that holds only a session counts as `empty` for `plan_restore`.
- **Conflicts.** If the charger charges when no charge was planned, or someone changes it
  by hand, Alpha EMS does not write over it. After an external change it yields for 4 hours.
- **A session that is already running.** If the car is already charging when Alpha EMS
  first sees it (or after a restart) and Alpha EMS has no limit of its own on the charger,
  the session is **left running** untouched (`session_left_running`, nothing is written).
  Only when the plan wants a different limit than the charger shows, and the ownership
  gate allows a write, is the session **adopted** (`session_adopted`) and one write is
  sent. A session Alpha EMS started itself is never reported as adopted. If the charger
  limit cannot be read, the session stays left running. The decision is in the diagnostics
  as `ev_write.session` (`decision`: `none`, `left_running` or `adopted`, plus `since`);
  it lives in memory only. In the shadow stage it is reported but nothing is sent.
- **Waiting for authorization.** A car whose charger reports `awaiting_authorization` counts
  as connected but not charging; the plan reason is `awaiting_authorization`. In the shadow stage the side plan and the shadow joint solve still run while the
  charger waits, so the plan (next start, energy, cost) shows beside the unchanged
  `awaiting_authorization` reason; in the `live` stage and for manual charge now, a limit write with the charge intent on is
  preceded by one Easee `action_command` with the action `start`, sent once per off-to-on write
  cycle (not again until a limit 0 write has ended the cycle). The `start` is a release request
  only: a charger that needs a physical RFID may ignore it, and Alpha EMS does not authorize
  the charger. When the limit is unchanged and not due for renewal, no `start` is sent.
- **One load per quarter (shadow joint solve only).** In the shadow joint solve, a quarter
  whose all-in import price is 0 or higher never has two of battery charging from the grid,
  EV charging and boiler heating. If that cannot meet the EV need, the EV need is relaxed
  first; if that is still not enough the rule is lifted. Reserve and the legionella cycle are
  never relaxed. The executed plan is unchanged.
- **Import cap while the EV is outside the plan.** In the off and shadow stages the car is not in the executed plan, so the executed import cap (the effective grid import limit) is lowered by the measured car power, but only while the car is charging and its power reading is fresh. The amount is shown as `ev_load_deducted_kw` in the `ev_executed_import` diagnostics block.
- **Min on and min off.** A charge block is not switched off again within 5 minutes of
  starting, and not switched on within 2 minutes of stopping, to protect the car and relay.
- **Writes on change only.** A value is sent only when it differs from the last one sent.
  A failing call is logged and never retried. When the read-back is unavailable, nothing is
  written.
- **Unload clears the limit (best effort).** When the integration is unloaded (stop,
  reload, upgrade) and Alpha EMS wrote a limit to the Easee charger, it tries once, within
  5 seconds, to clear it, so the car is not throttled until the limit expires. It follows
  every normal gate (live stage, control enabled, active mode, automatic owner) and never
  blocks or fails the unload. The generic charger path is not cleared this way.
- **After a crash or restart.** A written limit expires on the charger after 30 minutes.
  A restored entry younger than 30 minutes is kept without any write; an older one is
  dropped. A restored entry is never written at startup.

---

## Safety: off until you enable it

Planning and the validation of your entities are **read-only**: they read states and write
nothing. Automatic control stays off until you enable it yourself. A charger command is sent
only when all of these hold:

0. the hard EV shadow gate is open: the option `ev_control_stage` is exactly `live`
   (default and migrated value `shadow`: nothing is ever sent to the charger or the car);
1. the option **Allow EV charger control** (`ev_control_enabled`) is on (default off);
2. the control mode is `active`;
3. the battery owner is `automatic`.

The command goes through one generic adapter that calls the configured switch, number or
select entity with a fixed service table; the service domain must match the entity domain.
See [Control and safety](control-and-safety.md) for the modes.

While the gate is closed, the Diagnostics `ev_shadow` block records what would have been
sent (see [Diagnostics](diagnostics.md)): `mode`, `write_attempts_blocked`, `soc_age_min`, `soc_age_source`, `soc_unchanged_min`, `soc_source`, `soc_reason`, `soc_energy_entity`, `plan_restore`, `session_kwh`, `session_cost_eur`, `session_coverage`,
`car_limit_pct`, `planned_target_pct`, `plan_car_limit_pct`, `plan_target_source`, `target_mismatch`, `target_mismatch_reason`, `shadow_note`,
`power_cap_source`, `power_cap_w`, `window_source`, `need_kwh_per_pct`, `connected_source`, `connection_mismatch_s`, `source_disagreement`, `connection_disagreement_s`, `connection_disagreement_flag`, `expected_cost_eur`, `registered_kwh_today`, `counter_delta_kwh_today` and `counter_delta_reason`.
The steering status shows the blocker `ev.shadow` when the charger is permitted but the gate is closed.

Unknown EV plan sensors name the reason in `unavailable_reason` (`not_connected`, `not_planned`, `ev_shadow_only`); with `not_connected` they also carry `applicable: false` and `not_applicable_reason: ev_not_connected`; see [Sensors and entities](entities.md#ev-sensors). Without a car, `expected_ev_today` and `expected_ev_tomorrow` fall back on the stored charge sessions when the weekday pattern is unreliable: from 3 sessions they show a low-confidence kWh (`source: sessions`, `reason` `few_sessions_low_confidence` or, from 6 sessions, `session_pattern`, plus `sessions_used`, `confidence_percent` and the day-part split `day_parts_kwh`); with fewer than 3 sessions they stay unknown with the reason `too_few_sessions`. This is display only: the shadow plan keeps its own session rule.

## Switching from shadow to live: order and fallback

Go live in this order:

1. Every check of the Diagnostics `ev_shadow_exit_checks` block is `ok`. The read-only `ev_switch_over` block shows this: `ready_for_live`, and while it is `false` the name and status of the first blocking check in `blocking_check` and `blocking_status`. It never switches the stage itself; you set `ev_control_stage` to `live` yourself. With the option `ev_require_exit_checks` (default off) the first live write of a series is also refused (`skipped`, `exit_check_blocked`) while a check is not `ok`; `write_gate_enabled` and `write_gate_blocker` show this. `charger_write_readback` is exempt, because it can only turn `ok` after a live write. A limit the EMS already holds is still released or set to 0 while a check is red. With the option off, nothing changes.
2. The first live cycle reads the charger status before it sends anything (the same status read the writer always uses, no second read). Only then does the release command or the limit write follow.
3. Every limit write carries `time_to_live` (30 minutes) and is renewed at half of it.

Fallback when Alpha EMS stops (dead-man): the charger drops the limit by itself when the time to live ends and returns to its own behaviour. After a restart a restored write that is already past its time to live is treated as expired and cleared, and an off intent then sends nothing. `ev_switch_over` also shows `dead_man_ttl_min`.

---

## Further reading

[Configuration](configuration.md) · [Control and safety](control-and-safety.md) ·
[Sensors and entities](entities.md) · [Troubleshooting](troubleshooting.md)

## Hold a charging car outside planned quarters

With the option `ev_hold_when_idle_enabled` (default off) and the `live` stage, an off intent for a charger that reports `charging` sends one limit write of 0 A even when the EMS never wrote a limit before (for example right after authorization). The write goes through the same single write site, the same three gates and the same time to live, and the existing limit read-back confirms it; a mismatch is recorded and not retried in a loop. A charger that is not charging, or whose status cannot be read, is left alone (`never_written`). With the option off, an off intent for a never-written charger sends nothing, as before. The status is read only after every gate has passed, never in the shadow stage.
