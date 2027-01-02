🇳🇱 [Nederlands](../nl/diagnostics.md) | 🇬🇧 **English**

# Diagnostics

**In one sentence:** diagnostics answers "why did Alpha EMS do that?" — this page tells
you where to look for each question.

## Why this matters

Almost every decision Alpha EMS makes can be traced. The download contains the whole plan,
the reasons, the intermediate steps and the measured outcome. This is not a list of every
field — it is a list of questions.

## Getting the download

**Settings → Devices & Services → Alpha EMS Manager → Download diagnostics**

You get a JSON file. It contains no credentials (any secret-like option value is redacted) and no full
history dump.

---

## Is Alpha EMS receiving all its sources?

**Look in:** `sources`

For each source you see whether it was found, its current value and the unit it publishes.
If something is missing, this is where you see which.

**Also look in:** the control-entity block. It lists which AlphaESS entities are missing or
unavailable — including `input_boolean.alpha_ems_dispatch_owner` and
`automation.alphaess_dispatch_reset_full`.

---

## Why is the weather backtest empty? (`load_backtest.weather_diagnosis`)

The `load_backtest` block scores the weather source on stored closed days. When the weather source shows `no_temperature_history`, it also carries a `zero_reason` (`no_day_temperatures`, `fewer_than_7_prior_days_with_temperature` or `no_usable_temperature_fit`). The `weather_diagnosis` block next to it shows counts, ages and flags only (no temperatures, no entity ids):

- `obs_hours_closed`, `obs_hours_with_value`: closed hours in the outdoor temperature buffer, and how many have a value.
- `obs_last_sample_age_min`: minutes since the newest readable quarter-boundary sample (`null` without one).
- `obs_open_hour_samples`: samples in the hour that is still open.
- `outdoor_entity_readable`: whether the outdoor temperature source (the airco outdoor sensor, else the weather entity) gives a valid reading now.
- `heating_status`: status of the heating fit; the airco add-back needs `ok`.
- `backtest_rows`, `days_with_temperature`, `backtest_scored_quarters`, `backtest_status`, `backtest_zero_reason`: closed days, days that have a mean temperature, and the weather source's 28-day result.

## Is the forecast healthy?

**Look in:** `learning` and `confidence`

- The bounds and fallbacks of every learner are listed in [Learning limits](learning-limits.md).
- `measured_valid_intervals` rising → your house-load sensor is producing usable data
- `measured_coverage` high but `baseline_coverage` low → your EV sensor is the problem,
  not your house-load sensor
- `confidence` shows the components separately: coverage, recency, stability, balance

**Also look in:** `forecast_history` for how good the forecasts have been so far, broken
down by how far ahead they were made and by time of day.

`forecast_history.quality.rolling` (house load minus EV) includes the flexible consumers: airco and boiler are inside both the forecast and the measured side. Its keys and values are unchanged; `forecast_history.quality.rolling_label` (`en`, `nl`) says so. Next to it, `forecast_history.quality.base_basis` gives the 7-day bias on the base-load basis, with airco and boiler taken out of both sides: `bias_pct`, `days_used`, `days_excluded_no_role_samples`, `roles`, `window_days`, `basis` and `explanation` (`en`, `nl`). Days without role samples are excluded and counted, never filled with zero; with `days_used` 0 the figure is empty and no claim is made. Public holidays are typed as weekend; the Christmas-New Year period is not typed separately, which can show up as extra bias in those days. Reporting only: no forecast, plan or battery behaviour uses it.

`forecast_history.quality.error_by_driver` (`7_days`, `14_days`) splits the load forecast error by driver: for each flag (`airco_active`, `absent`, `holiday`, `weekend`, `heating_day`) the bias % and WAPE % of the days where it is true and where it is false, with day counts (`true`, `false`, `unknown_days` add up to the scored days). The per-day inputs are stored in the decision-day row field `load_error_drivers` (`error_kwh`, `actual_kwh`, `airco_kwh`, `ev_kwh`, `boiler_kwh`, `deferrable_kwh` from the learning day record, `weekday`, `holiday`, `absent`, `outdoor_mean_c`; unknown parts are `null` with a reason in `reasons`). The split is descriptive, not a causal model: a day can sit in several groups. Record only: no forecast, plan or battery behaviour uses it. The decision-day row also records `pv_error_day_parts` (PV forecast bias % and WAPE % per day part `morning`, `midday`, `afternoon`) and `pv_error_eur` (the day's `missed_forecast_eur` as `sum_eur` with counts of days with and without a value); both are `null` with `no_source` in `reasons` for a day without a PV snapshot, and rows from before this field decode with `null`. Record only: no forecast, plan or battery behaviour uses them.

---

## Is airco energy inside the learned base? (`learned_base_airco_shadow`, `load_double_count_check.airco_in_base`)

**Look in:** `learned_base_airco_shadow` and `load_double_count_check.airco_in_base`

The learned base load removes only the EV by default. Measured airco energy therefore stays in it.
The option `learned_base_subtract_airco` (default off, advanced options) removes the airco too, like
the EV; the diagnostics `baseline_definition` then ends in `+airco` (EV-only counters stay EV-only).
`learned_base_airco_shadow` shows the difference per closed day, read-only; nothing the plan
reads changes:

- `mean_kwh_per_day_ev_only`: the learned base per day as used now (EV removed).
- `mean_kwh_per_day_without_airco`: the same base with the measured airco energy removed too.
- `airco_kwh_per_day_mean`: the measured airco energy per day.
- `per_day`: one entry per valid day with `day`, `ev_only`, `without_airco` and `airco` (kWh).
- `days_valid`, `days_requested`: a day is valid only when every quarter has a house, EV (when
  expected) and airco reading; a gap excludes the whole day, nothing is zero-filled.
- `reason`: `no_airco_role` (no airco role configured), `no_valid_days`, or `null`.

`load_double_count_check.airco_in_base` states by a named rule whether airco energy is in the
learned base: share = `airco_kwh_per_day_mean` / `mean_kwh_per_day_ev_only`. With at least
`days_needed` (3) valid days, a share of `min_share` (0.05, constant `AIRCO_IN_BASE_MIN_SHARE`)
or more gives `verdict: in_base` (`reason: airco_in_base`), a lower share gives `not_in_base`
(`reason: airco_not_in_base`). Otherwise `verdict: unknown` with `reason` `insufficient_days`,
`no_airco_role` or `no_airco_data` (no block available). The keys `share`, `days_valid`,
`days_needed` and `min_share` are reported. The existing alignment verdict is unchanged.

`load_double_count_check.rejected_detail` lists the last 7 rejected days, newest last, each
with `day`, `reason` and, for `no_actual` and `no_plan`, `quarters_planned`, `quarters_actual`
(`null` for an old accumulator), `quarters_overlap`, `needed` and `n_expected`. A day with
`quarters_overlap` below `needed` shows whether the plan side or the measured side is short.
The counts, `verdict` and `reason` are unchanged.

`role_backfill` and `heating_fit_backfill_shadow` (diagnostics only, nothing the plan reads changes):
at setup, in the background, the airco/boiler quarters that a restart left empty in the stored role
series are read back from the recorder statistics. `role_backfill` lists every filled quarter
(`role`, `start_utc`, `kwh`, `provenance: recorder_backfill`). A quarter without a complete statistic
stays empty and is not listed. The result is an in-memory overlay that is recomputed at every setup;
the stored series and the learned `thermal` model never receive it. Only `learned_base_airco_shadow`,
`load_double_count_check` (through its airco block) and `heating_fit_backfill_shadow` (a second
`fit_heating` call on the overlay-merged days, `null` without filled quarters) use it.

`role_gap_report` (record only, nothing the plan reads changes) shows per closed day (today excluded,
newest 30 days, newest last) how many quarters lack a role measurement, for `airco` and `boiler`:

- `per_day`: `day`, `interval_count`, `household_missing_quarters` (quarters where the house reading
  itself is missing), `base_valid` (the same rule as the learned base: false when any quarter lacks a
  reading) and `roles.<airco|boiler>` with `missing_quarters`, `reason`, `first_missing_slot` and
  `last_missing_slot` (quarter index of the day, `null` without a gap).
- `reason`, derived from the stored record only: `role_absent` (no series for the role that day, so
  it was not recorded), `quarters_not_recorded` (series present with at least one empty quarter) or
  `none`. A restart is never named as a reason: compare the first and last missing slot with a known
  restart time by hand.
- Summary: `days_total`, `days_base_invalid`, `days_invalid_by_role_gaps_only` (invalid while
  `household_missing_quarters` is 0) and `missing_quarters_histogram` (missing role quarters of the
  day, the larger of the two roles, mapped to the number of days).

`tolerant_shadow` (shadow and display only; nothing the plan, the learner or `LearnedState` reads changes)
exists only with the option `tolerate_role_gaps` on; with it off the key is `null`. It shows what the learned
days would be if up to 4 missing airco/boiler role quarters per day were tolerated (each filled with the mean of
its nearest neighbours), next to the live values:

- `extra_valid_days`: days that are invalid live but valid with tolerance (`day`, `filled_role_quarters`).
  A day missing more than 4 role quarters is in neither list.
- `heating_fit_live` and `heating_fit_tolerant`: `status` and `days` of `fit_heating` on the live days
  and on the tolerant days (a second, diagnostics-only call on a local list; the stored `thermal` fit never
  changes). `too_few_days` means fewer than 14 days with a temperature.
- `learned_base_airco_live_days_valid` and `learned_base_airco_tolerant` (the keys of
  `learned_base_airco_shadow`, computed with tolerance) and `double_count_tolerant`, the
  `load_double_count_check` verdict from the same alignment rows with that tolerant airco block. The verdict can
  stay `unknown`: days rejected as `no_actual` are not fixed by tolerance.
- `max_missing_role_quarters`: the tolerance (4).

---

## How many quarters were disrupted by a restart? (`bias_evidence.external_quarters`)

`bias_evidence.external_quarters` counts the days (`days`, the last 30 seen) and quarters (`quarters`) tagged `external_installation` that the learners and the model-error statistics met. `enabled` is the option `learning_skip_external` (default off); `mode` is `shadow_would_skip` when it is off (only counted, nothing skipped) and `skipped` when it is on. The block steers nothing.

## Why did Alpha EMS *not* buy?

**Look in:** `sensor.alpha_ems_economic_action` → `execution_blocked_reason`

Usually one of these:

| Reason | What to do |
|---|---|
| `execution_not_enabled` | Switch on *Allow Alpha EMS to send commands* |
| `mode_not_active` | Set Control Mode to Live |
| `action_not_executable` | This action has no actuator (`serve_load`) |
| `no_primitive_curtail` | Curtailing solar does not exist here |
| `none` | Nothing is in the way |

If nothing is in the way and still nothing happens, look at the plan itself: the purchase
may not have cleared your thresholds. Then `minimum_trade_gain_eur` or
`grid_charge_margin_eur_per_kwh` is the explanation.

---

## Why did Alpha EMS *not* sell?

This is the most-asked question on a high evening price, and usually the answer is that it
was right. See [example 8](how-it-works.md#8-high-price-and-still-no-sale).

**Look in:** `execution_blocked_reason` for `battery_export_not_permitted` — then *Allow
selling from the battery* is off.

**Otherwise look in:** the plan. Selling is refused when the revenue does not beat what
that energy saves your house later, or when it would make the reserve unsafe. The latter
is absolute: no price buys a reserve violation.

**Also check:** `retention_gate`. If it reads `refused_export_superior`, then selling did
beat keeping.

---

## Did the campaign reach its target?

**Look in:** the `removed` campaign lifecycle event (the sensor was retired in 2.4)

| Field | Meaning |
|---|---|
| `planned_kwh` | The frozen objective |
| `realised_kwh` | What was actually delivered |
| `shortfall_kwh` | The difference |
| `result` | `success`, `partial`, `canceled`, `failed`, `not_executed`, `superseded` |
| `completion_reason` | Why it ended |

`campaign_objective_reached` means the target really was met; `window_ended` means time
simply ran out. Since beta.40 those two no longer contradict each other.

⚠️ A delivered amount is not by itself a success. Only the frozen objective, within
`success_tolerance_kwh`, counts.

---

## Did execution match the plan?

**Look in:** the `execution` block

It shows side by side what Stage A expected of production, house load and the grid against
what actually happened. Also how much energy reached the battery, what power the
controller asked for, and why it did not ask for more.

**On the executing quarter:**

| Field | Meaning |
|---|---|
| `battery_objective_realized_this_quarter_kwh` | What the plan asked for and got |
| `battery_absorbed_extra_this_quarter_kwh` | Free solar kept on top of it |
| `battery_realized_this_quarter_kwh` | The two added |
| `retention_authorised_this_quarter` | Whether keeping free solar was worth it |
| `absorption_gate` | Why, in one word |

**Is the `run_id` changing every quarter,** or the revision counting up on every refresh?
That is a bug worth reporting. Stage A's `plan_id` *should* change every fifteen minutes —
that is the rolling horizon.

**Is the single-authority option on?** The control report carries `execution_single_authority`
(`true` by default per D-0513; `false` only if you switched it off in the options, page *Control mode and permits*). When it is off, the
executed plan and the writes are those of the frozen plan. When it is on, a newer publication that re-affirms the running run replaces
the frozen schedule from the next quarter boundary, and `execution_splice` reports whether that splice ran, from which
publication (`from_plan_id`, `from_revision`, `at`) and whether any row changed (`rows_changed`). It is `null` while the
option is off. With the option on, a newer publication of *another* intent (for example a `grid_charge` night after a frozen
`net_export` plan) also takes over a carried run that has no open row and no active dispatch, once the publication's first
executable row starts within one planning interval; the run then ends as `plan_replaced`. The option `execution_open_row_refresh` (same page; Mode: off by default (option execution_open_row_refresh)) acts only when `execution_single_authority` is also on. When on, and no dispatch power has been written for the open quarter, the schedule row covering now is replaced by the current LP plan view's row for that quarter (`lp_plan_view()` then `plan_to_quarter_rows`); `run_id`, `plan_id` and `admitted_at` stay. `execution_splice.open_row_refresh` then records `ran`, `at`, `quarter_start`, `from_kwh`, `to_kwh` and `refused_reason` (`power_written`, `no_open_row`, `no_lp_row`, `not_executable`, `intent_mismatch`, `not_better`, `quarter_decision_hold`, or `no_affirmed_run` when no affirmed run was spliced; `null` on a takeover). The key is absent while the option is off, and also while `execution_single_authority` is off (check `execution_single_authority` in the same report to tell why).

**Did the plan flip to a hold under a running charge?** The option `execution_stop_on_live_hold` (page *Control mode and permits*) is off by default. When on, a live hold decision (`hold`, or `self_consume` with `hold_not_executable`) stops a running own charge or export row with the stop reason `quarter_decision_hold` (row scope), also after the first two minutes of the quarter; the refresh no longer starts or re-arms a dispatch for that quarter, and the quarter is marked abandoned so a flip back to charge starts nothing. A reserve recovery charge below the reserve keeps running. Independent of it, `execution.live_hold_conflicts` lists each quarter in which the live decision is a hold (`hold`, or `self_consume` with `hold_not_executable`) while an own charge run is open. Entries have a `kind`. `live_hold_flip` (the live decision is a hold under a latched charge) has `quarter_start`, `detected_at`, `latched_action`, `live_decision`, `hold_reason` and `would_stop` (always `true`: what the option does when on). `reserve_hold_during_charge` (a hold raise of the backup reserve written while an own charge run is open) has `quarter_start`, `detected_at`, `reserve_pct` and `written_at`. The list is a shadow record only, holds one entry per quarter and keeps the newest 64. `live_hold_flip` entries also carry `stop_route` (`live_hold_stop` when `execution_stop_on_live_hold` is on, otherwise `none`) and `post_stop_peak_ref` (empty until a stop lands in that quarter, then the `stop_at` of the matching `execution.post_stop_peak` record). The option `execution_post_stop_peak_shadow` (page *Control mode and permits*, on by default since D-0497) makes the coordinator sample battery and grid power every second for 30 s after each own stop and publish `execution.post_stop_peak`, a list of the newest 32 records. A record has `stop_at`, `reason`, `scope`, `applied_kw_before`, `window_s`, `max_battery_discharge_w`, `max_grid_export_w`, `t_max_discharge_s`, `t_max_export_s` (seconds after the stop), `samples`, `discharge_wh_over_load` (energy the battery discharged above the house load), `export_wh` and `sign_convention` (`battery: negative_is_charge`, `grid: positive_is_import`). All values are positive watts or watt-hours; the energy figures are sample-and-hold integrals and indicative only. `flag` is `post_stop_discharge_spike` when the battery discharged above 2000 W after a stop that ended a charge (`applied_kw_before` below 0), or the grid exported above 2000 W. The same option also records the 30 s after each own row start: the record has `kind: start` and `start_at` (instead of `stop_at`), `applied_kw` (the started row's power) and the same measured fields; every record carries `kind` (`stop` or `start`, a record without `kind` counts as `stop`). A start record is flagged `post_start_discharge_spike` when the battery discharged above 2000 W or the grid exported above 2000 W while the started row's own power is below 2000 W. A start and a stop within 30 s each keep their own record. **Executed versus absorbed export.** The executed export is what the battery was commanded to deliver (the own row); the absorbed export is what actually crossed the grid meter, including any transient the inverter adds on a mode switch. The records measure the second: compare `max_grid_export_w` and `export_wh` with the commanded row power to see how much export the row did not command. It is a shadow record only: it writes nothing and changes no decision. `execution.planner_flaps` lists each time a quarter that charged from the grid in the previous plan stops charging while about the same energy (within 10 % or 0.05 kWh) appears in a cheaper quarter that did not charge before. Entries have `quarter_from`, `quarter_to`, `price_from`, `price_to`, `advantage_eur_kwh`, `energy_kwh` and `detected_at` (the plan anchor). It is a shadow record only (no behaviour change), holds one entry per quarter pair and keeps the newest 64. The option `execution_stop_wait_dispatch_inactive` (same page) is on by default (Mode: on by default, correction, D-0497); with it off the stop behaves as before. When on, an own stop through the stop path becomes two phases: the enable-off is unchanged, and the cleanup waits until Dispatch Start reads 0 in a reading newer than the stop. While it waits, no power and no cutoff value is written and the owner marker stays on. If the register has not read 0 after 2 polls (about 10 s, checked on the next physical tick), a reduced cleanup runs (duration, PV on, marker off; no power, no cutoff). `execution.last_stop.cleanup_reason` then says how the cleanup ended: `start_register_inactive` (full cleanup after the register read 0) or `start_register_timeout` (reduced cleanup). The key is absent while the option is off. The pending cleanup is kept in memory only and is dropped without a write when a new dispatch is armed or the dispatch is no longer ours; after a restart the stale-marker release applies. The emergency self-stop is not affected. `execution.readback_mismatches` lists the newest 20 staged dispatch writes that did not read back, each with `at`, `attempt` (1 or 2), `fields` (the mismatched ones of `mode`, `power`, `cutoff`, `duration`, `pv`), `expected` and `got` per field, `delta` (got minus expected, `null` for a non-numeric or missing value), `tolerance` (the tolerance that applied, `null` for `mode` and `pv`), `retry_landed` (`true` on an attempt-1 record when attempt 2 read back correctly) and `kind` (`unavailable` when a reading was missing, otherwise `mismatch`). `execution.readback_mismatch_counts` counts each failing field and is not capped by that list; `execution.readback_mismatch_max_abs_delta` holds the largest absolute `delta` seen per numeric field. The warning in the log names the failed fields as `field expected->read`. Both are empty when nothing was recorded; they are a passive record and change no write, retry or decision. `execution.readback_alternation_accepted_count` counts the dispatch-field read-backs that were accepted as landed although only the duration differed, and `execution.readback_alternation_accepted` lists the newest 20 (`at`, `attempt`, `expected_duration`, `got_duration`, `run_id`). Accepted only when the duration read back is the other value of the dead-man pair (3.0/2.5 min) (so also on the first write of a run and when the read-back lags one step), with every other field matching (mode 1 still needs a negative power). Never accepted: a duration of 5 min or any other value, the 5/10 minute fallback pair, or a duration mismatch combined with another field. Those stay normal mismatches. Accepted cases are not in `readback_mismatches`. A read-back of mode, power, cutoff or reserve that still fails after the retry ends the campaign with the stop reason `readback_mismatch` (read one refresh after the failed send) (shown as *Read-Back Mismatch*), never `safety`; real hazards keep `safety`.

**Does the inverter sit in self-consumption between a charge stop and the next hold?** The option `execution_hold_after_charge_stop` (page *Control mode and permits*, off by default) arms the volatile dispatch hold right after an own charge row is stopped and the next quarter is a hold: after the verified stop and the full cleanup, one dispatch arm in mode 2 with power 0 and a cutoff of at least the floor hold, the actual SoC and the read-back inverter cutoff (marker claim first, verified read-back). It writes no backup reserve, no persistent register and never touches the inverter cutoff. Nothing is written for a campaign or abort stop, during an outage, after the timeout (reduced) cleanup, without a confirmed short dead-man, with an unreadable SoC or cutoff, or when ownership is lost. Whether self-consumption is financially better in such a gap is a planner decision, not something this option decides. With `execution_post_stop_peak_shadow` on, `execution.stop_hold_gap` records each such gap (option on or off), a list of the newest 20 records with the keys `stop_at`, `quarter_start`, `reason`, `option_on`, `gap_s`, `hold_written` (false when the quarter ended first), `discharge_wh_over_load`, `export_wh`, `grid_import_wh`, `price_eur_per_kwh` and `cost_eur`. The energies are sample-and-hold integrals over the whole gap, so indicative only; both EUR fields are `None` without confirmed tariffs.

**Is a hold that the EMS deliberately does not execute moving the battery?** `execution.hold_execution` (not the `hold_execution` block described under *Why is a hold quarter modelled instead of written?*, which has other fields) is a small stable block for external monitoring, read-only and derived from the displayed quarter decision and the current flows (it changes no plan, command or write). `hold_deliberately_not_executed` is true when the admitted hold carries the reason `hold_not_executable`, `hold_not_executed_no_benefit` or `hold_not_executed_write_budget` (the inverter then stays in self-consumption); `hold_skip_reason` is the hold reason of an admitted hold, else `null`; `battery_covers_load_only` is true when the battery discharge is at most the house load plus 300 W and the grid charge (the lower of battery charge and grid import) is at most 300 W; `hold_deviation` is true when a hold is admitted and the battery does more than that, so a skipped hold with the battery only covering the house is not a deviation. With unknown flows `battery_covers_load_only` and `hold_deviation` are false. `reserve_not_binding` is true when the admitted hold has the reason `hold_not_executable` and the inverter reserve read-back is below `floor(SoC)`, so the reserve does not hold the battery and it can discharge freely; it is false when the read-back or the SoC is unknown, or the reason is another one (measurement only: no reserve write changes).

**Did the battery discharge on its own while nothing was running?** With the same option `execution_post_stop_peak_shadow` (on by default), `execution.post_stop_peak` also gets records with `kind: mid`: a battery discharge above the plan ceiling while no own dispatch is active, whether or not an own write happened recently. Each record carries `started_at`, `max_battery_discharge_w`, `max_grid_export_w`, `export_wh`, `soc_before`, `soc_after`, `soc_crossed_reserve`, `reserve_readback_pct`, `last_own_write_kind` (`reserve_raise`, `reserve_lower`, `dispatch_start`, `dispatch_stop`, `helper` or `none`), `seconds_since_last_own_write` and the flag `mid_discharge_spike`. A record closes after 10 s below the ceiling or after 30 s. `execution.mid_peak_day` sums `count`, `export_kwh` and `eur` per local day. Observe only: no write, no behaviour change; a peak shorter than the 1 s sampling can be missed.

**Does an own start write its registers in a safe order?** The option `execution_safe_start_order` (page *Control mode and permits*) is off by default. At this stage it is plumbing only: nothing reads it yet, so the executed plan and the inverter writes are unchanged whether it is on or off.

**Does a charging quarter keep its charge for a tiny price difference?** The option `plan_charge_keep_min_price_advantage` (EUR/kWh, page *Control mode and permits*) is off by default (0.0); the suggested value when you turn it on is 0.005. When above 0, a grid-charge quarter that was already charging in the previous plan keeps its charge, and the quarter the planner moved it to becomes a hold, when the price advantage of moving is below the value. It only runs after the planner, so the planner itself is unchanged. Total charged energy is equal, and a swap that would break the charge limit, the maximum SoC, the import limit or the SoC floor (the raised floor when the emergency reserve is raised) is skipped, so the plan stays as planned. Keeping a slightly dearer quarter costs at most the value times the energy moved.

---

## The planned battery power shows export while the LP row says self-consume

While the execution state is `prepared` or `running` with a `grid_charge` or `net_export`
quarter intent, `battery_planned_power`, `next_action` and `decision_explanation` show the
execution target, not the LP quarter row. Check the attribute `display_source`
(`execution_target`), `target_intent` and `target_power_kw` on `battery_planned_power`; the
LP row stays in `planned_power_kw` and `decision`. The target also stays
after an early stop (for example `target_reached`) until the end of that quarter. When the
admitted power differs from the LP value without a target, `display_source` is
`admitted_plan`. Without `target_intent` no target is active and the LP row is shown.
Display only.

## Battery peak with no own write

This section ties together the peak records of `execution.post_stop_peak`, the day summary `execution.mid_peak_day` and the `post_write_peak` field of the `backup_reserve` block. The option `execution_post_stop_peak_shadow` (page *Control mode and permits*) drives all of it. It is on by default (Mode: on by default, as a measurement), and nothing here changes behaviour: no write, no plan change, no gate.

**How do I read the records of `execution.post_stop_peak`?** Every record carries `kind`. `stop` is a peak after an own stop, `start` is a peak after an own dispatch start, and `mid` is a battery discharge above the plan ceiling while no own dispatch is active and no stop or start record owns the peak. A record without `kind` counts as `stop`.

**Which extra fields does a `stop` record have?** Seven fields, measurement only (no write, no service call). `stop_kind` is `own_enable_off`, `deadman_expiry` (reason `deadman_not_refreshed`) or `quarter_decision` (a reason starting with `quarter_decision`). `battery_w_at_stop` and `grid_w_at_stop` (W) are the signed powers at the stop in the sign convention of the record (battery negative is charge, grid positive is import, so export is negative); each is `null` when its reading is missing. `seconds_stop_to_peak` (s) is a named alias of `t_max_discharge_s` and is filled when the record closes. `seconds_stop_to_cleanup` (s) is the time from the stop to the `cleanup_complete` of that stop, and `cleanup_kind` is `full` or `reduced` (the deadline-timeout cleanup); both are filled later, also after the 30 s window has closed, and `null` means "no cleanup recorded (yet)": a reader cannot tell "not yet" from "never". On the dead-man reset path `seconds_stop_to_cleanup` is 0.0. `battery_covers_load` is `true` when the plan of the quarter containing the stop is self-consumption or a hold, `false` for charge, discharge or export, and `null` when the plan is unknown (not the LP source, or no decision covers the stop). A `start` record has none of these fields.

**Which fields does a `mid` record have?** `started_at` (local timestamp), `window_s` (s, 30), `max_battery_discharge_w` (W), `max_grid_export_w` (W), `export_wh` (Wh, sample-and-hold integral of the export), `samples` (count), `soc_before` and `soc_after` (%), `soc_crossed_reserve` (true or false), `reserve_readback_pct` (%), `ceiling_w` (W, the plan ceiling), `last_own_write_kind` (`reserve_raise`, `reserve_lower`, `dispatch_start`, `dispatch_stop`, `helper` or `none`), `seconds_since_last_own_write` (s, `null` when there was none), `sign_convention` (battery: negative is charge; grid: positive is import) and the flag `mid_discharge_spike`. A record closes after 10 s at or below the ceiling, or after 30 s. Every `mid`, `stop` and `start` record also carries `margin_pct` (SoC at the start of the record minus the written backup reserve readback, in percentage points, rounded to 2 decimals) and `reserve_pct` (the reserve readback used, %). Both are `null` when the SoC or the readback is unknown. The SoC of some sensors has a 1 % resolution, so a margin is quantised in the same steps.

**Which fields does `execution.mid_peak_day` have?** `day` (local date), `count` (closed `mid` records that day), `export_kwh` (kWh) and `eur` (euro; only records with a known price add to it). It starts again at zero on a new local day. `min_margin_pct` is the smallest `margin_pct` of that day's `mid` records (`null` when none is known). `margin_bins` has the fixed keys `lt1` (margin below 1 pp), `1to5` (1 up to 5 pp) and `ge5` (5 pp or more), each with `seconds` (sampler time spent in that bin) and `peaks` (`mid` records opened in that bin). Only samples taken while no own dispatch is active count, and samples with an unknown margin count in no bin. This makes peaks per hour at a small and a large margin comparable. Observe only.


**What are `execution.hold_peak` and `execution.hold_peak_summary`?** They record the short discharge peaks of a battery that is held just above the reserve, with a fixed threshold of 2 kW (not the plan ceiling of `mid`). A hold means: no own dispatch is active and the margin (SoC minus the written reserve readback, in percentage points) is known and at most 5 pp. Plain idle with a larger margin, or with an unknown margin, is not a hold: it is not recorded and adds no hold time. A record has `kind: hold`, `started_at`, `window_s` (30), `threshold_w` (2000), `max_battery_discharge_w` (W), `soc_reserve_margin_pp`, `margin_bucket`, `pv_w` (W at the start), `discharge_wh`, `charged_back_wh` (Wh the battery took back during the peak), `export_wh`, `charge_pulses`, `samples`, `duration_s`, `sign_convention` and the flag `hold_discharge_peak`. A record closes after 10 s at or below 2 kW, or after 30 s; the list keeps the latest 32. `hold_peak_summary` has `hours` (the last 48 local hours, key `YYYY-MM-DDTHH`) and `days` (the last 14 local days). Each entry has `hold_seconds_pv_gt_50w` (s of hold time with PV above 50 W), `peak_count`, `gross_discharge_kwh` and `net_export_kwh`, and the same four values split in `by_bucket`. The buckets are `lt_1_0` (margin below 1.0 pp), `mid` (1.0 up to 1.2 pp), `ge_1_2` (1.2 pp up to the 5 pp hold limit) and `unknown`. These bins are independent of the `margin_bins` of `mid_peak_day` on purpose: this comparison is between below 1.0 pp and 1.2 pp or more. Same option `execution_post_stop_peak_shadow`; observe only, no write and no behaviour change; a peak shorter than the 1 s sampling can be missed.

**What does `post_write_peak` say?** In the `backup_reserve` block it watches the 60 s after each real backup reserve write: `write_level` (%), `previous_level` (% before the write, `null` when unknown), `direction`, `peak_kw` and `peak_export_kw` (kW), `ceiling_kw` (kW), `above_ceiling`, `samples_above_ceiling` (count), `seconds_above_ceiling` (s), `window_closed` and `first_above_ceiling_after_s` (s after the write at which the discharge first exceeded the ceiling, `null` when it never did). `direction` is `lowering` when the new level is below `previous_level`, `raising` when it is above, `same` when equal, and `null` when `previous_level` is unknown.

**Did the peak follow a reserve lowering or a dispatch start?** A peak with `direction: lowering` and a small `first_above_ceiling_after_s` is a peak *after reserve lowering*. Compare with a `start` record of `execution.post_stop_peak` (a peak *after dispatch start*, with `start_at`): when the `start` record comes first and `direction` is `raising` or `same`, the peak belongs to the dispatch start, not to the reserve write.

**What does a `mid` record with `last_own_write_kind: none` mean?** The battery discharged above the ceiling without any own write that we know of. That points to inverter behaviour that we did not cause. A value other than `none` together with a small `seconds_since_last_own_write` points to the write named there instead.

**Why was a 6.2 kW peak of 3 s (09:20:59Z type) not recorded as `mid`?** The detector opens a record only when the battery discharge is above `ceiling_w`, which is the configured maximum discharge power of the battery. A 6.2 kW peak on a system with a ceiling of 6.2 kW or more is at or below the ceiling and is by design not a `mid` record (rule `discharge <= ceiling_w` does not open). The other rules do not hide it: sampling is 1 s, so 3 s gives about three samples, and the gates `blocked` (a `stop` or `start` record is pending) and the own-dispatch gate (`_applied_setpoint_kw` not 0) only apply during or right after an own dispatch. This is a rule, not a bug, so no threshold was changed; the margin fields and `margin_bins` now show whether peaks cluster at a small margin.

## Was a run stopped before its row ended? (`early_stop` records)

**Look in:** the dispatch gap report (`kind: early_stop`)

Every own stop that lands before the end of the open plan row writes one `early_stop`
record, at any run age, with `plan_id`, `row_start`, `row_end`, `age_seconds` (seconds since
the run started; every off-to-on start of the own dispatch counts, also a restart at a lower
power), `prevented` and `stop_reason` (for example `quarter_decision_hold`). A stop because the
row, window or campaign target was reached is a completion and writes no record, and neither
does a stop at or after the row's end. A run younger than 120 s keeps its extra records for a
`quarter_expired` stop that was prevented or carried out. One stop writes one record. The
record also carries the same four trigger fields as `execution.last_stop`
(`inhibit_reason`, `last_deadman_refresh_at`, `last_readback_duration_min`,
`remaining_objective_kwh`).

## Did a grid-charge quarter start at a campaign boundary? (`campaign_boundary_quarters` block)

`campaign_boundary_quarters.days` counts, per local day (the last 14 days), the grid-charge quarters published at a campaign boundary. A quarter counts as a boundary quarter when a campaign-scope stop happened within 75 seconds of the quarter start. Fields per day: `day`, `published`, `started` (the row started), `not_started` with `not_started_reasons` (the `charge_not_started` reason code, for example `no_schedule_row`), and `quarters_option_active` (counted quarters for which the option `open_row_after_campaign_boundary` was on). Each quarter counts once, so `published` equals `started` plus `not_started`; quarters away from a boundary are never counted. The record is memory only: it resets on a restart, and the first boundary quarter after a restart is not recognised. It only observes and changes no behaviour.

## Was a start refused? (`start_refused` records)

**Look in:** the dispatch gap report (`kind: start_refused`)

When the start branch of the execution step arms nothing for an executable plan row, it writes
one `start_refused` record with `at`, `reason` (for example `deadman_not_short`, `sign_mismatch`,
`zero_setpoint`, `no_setpoint`, `cutoff_below_inverter`, or the Mode 1 floor refusal),
`explanation` (one plain sentence for the reason) and `quarter_start` (UTC start of the quarter
of the refusal). It writes one record per quarter and reason: repeated refusals with the same reason
in the same quarter add nothing. The record only reports; it changes no write and no plan row.
The same refusal also stays in `control.events` (`branch: start`).

**Deferred, not refused (`reserve_readback_pending`).** Right after the EMS writes the backup
reserve itself, the inverter's discharge-cutoff read-back can still show the old value for a few
seconds. For at most 60 s after the write, or until the read-back equals the written value, a start
that fails only on that comparison is deferred: nothing is armed or written, no `start_refused`
record is filed, `control.events` shows `start_pending_reserve_readback`, and the next 60 s tick
retries. The top-level key `reserve_readback_pending` holds `pending`, `since` (UTC time of the own
write), `written_level`, `readback` and `delay_seconds` (seconds from the write to the start, filled
once the start proceeds, else `null`). After 60 s a read-back that is still too high is refused as
before; the comparison stays strict.

## Why does a row-size figure still read the size of an earlier row? (`completed_quarters`)

**Look in:** `execution.quarter.completed_quarters[].planned_battery_kwh`

This list is history: one entry per row that was started and closed, with the row's planned
battery energy at the time (`planned_battery_kwh`) and what was measured (`realized_battery_kwh`).
A refused start (see the `start_refused` records) opens no new row, so while starts are refused
the newest entry stays the last started row, for example 2.5 kWh, next to later admitted rows of
1.74 and 2.0 kWh. That is correct, not a stale figure. The figures of the open quarter
(`quarter.battery_target_this_quarter_kwh`, `battery_realized_this_quarter_kwh`) follow the
admitted row of the current quarter. The figures of the whole run (`execution.target`,
`execution.progress`, `carried.run.battery_target_kwh`) cover the run window, not one row.

---

## Which dispatch mode ran, and was its dead-man applied?

Every dispatch record carries five fields: in the `execution` block, in its
`write_boundary` and in `safety`.

- `dispatch_mode`: the mode the inverter reports (register 0x0880).
- `eps_safe` (bool) and `eps_safe_source`: whether the mode is proven safe for emergency
  power. For every mode this is `false` with the source `unproven:
  docs/ems-ng/ALPHAESS_DISPATCH.md`, because unproven is treated as unsafe.
- `deadman_s`: the dead-man duration the inverter actually applied, in seconds, read back
  from the dispatch-time register or the timer end. `null` without a read-back; nothing
  is invented. Expect 180 or 150 on the short timer and 300 or 600 in the fallback.
- `deadman_applied`: `true` when the written short value was read back as matching,
  `false` on a mismatch or while the 5/10 minute fallback is active, `null` when
  nothing was read back yet.

Three more fields show the last judged dead-man write (issue #4512, display only):

- `written_duration_min`, `readback_duration_min` and `delta_s`: the duration written
  (3.0 or 2.5 minutes, or 5/10 in the fallback), the duration read back and the signed
  difference in seconds. With two read-backs the one furthest from the write is shown.
- `delta_within_tolerance`: `true` when the difference was within the 60 s tolerance.
  A 30 s difference (3.0 read back for 2.5 written) is inside it, so it cannot prove
  that 150 s was applied. `null` for all four until a write was judged.
- `dispatch_writes_last_hour`: the dispatch duration writes seen in the last hour.

`write_boundary.deadman_minutes` is the live Dispatch dead-man (3 or 2.5, or 5/10 in the
fallback), `null` when the command is advisory; the advisory helper command's own
duration is `advisory_command_minutes`.

---

## Whose dispatch was it?

**Look in:** `execution` → `ownership` → `state`

`owned` is ours, `foreign` is not ours and is left alone, `unproven` means the marker is on
but the record does not match. See
[Control and safety](control-and-safety.md#whose-dispatch-is-this).

**Why did the last dispatch stop?** `execution.carried.last_ended` keeps the last ended run
with its reason, target, delivered energy and what was left — so you can ask hours
afterwards.

**How did the last campaign end, also after a restart?** `execution.completed_campaign` holds
the closing record of the last campaign (`null` before any). It is stored with the diagnostics
counters when the campaign closes and restored at the next start, so a Home Assistant restart no
longer empties it. A stored record that is malformed or too large is dropped (`null`).
`execution.completed_campaign_is_current` stays `true` only when the record was filed during the
current refresh cycle, so a restored record always reads `false` until a campaign closes again.
Diagnostics only: no battery or inverter behaviour changes.

**Why did the last execution stop?** `execution.last_stop` holds the last verified stop of a
dispatch we own (`null` before any stop), and `execution.recent_stops` the last ten, oldest
first (`[]` before any stop). Nothing is recorded when the dispatch was not ours or the stop
could not be verified.

| Field | Meaning |
|---|---|
| `at` | ISO time of the stop |
| `reason` | The stop reason; never empty (`timer_expired_no_extension` when the dead-man timer lapsed with no extension, `unspecified` when no reason was given) |
| `scope` | `row`, `campaign` or `abort` |
| `authority` | How far we were allowed to write (`full` or `stop_only`) |
| `cadence` | `physical_tick` or `quarter_refresh` |
| `quarter_start` | Start of the open quarter, or `null` |
| `applied_kw` | The setpoint before the stop, or `null` |
| `house_load_kw`, `pv_kw` | Live readings at the stop, or `null` when unreadable |
| `limited_by` | Sorted clamps that bound the quarter, `[]` when none |
| `inhibit_reason` | What triggered the stop: for a `safety` stop the inhibit of the last safety verdict, for any other abort stop (`deadman_not_refreshed`, `readback_mismatch`, ...) its own stop reason; never empty on an abort stop, `null` on other stops |
| `last_deadman_refresh_at` | ISO time of the last dead-man re-arm, or `null` |
| `last_readback_duration_min` | The last dead-man duration read back from the inverter, in minutes, or `null` |
| `remaining_objective_kwh` | What the open quarter's objective still owed at the stop, or `null` |

The four trigger fields are stored and restored with the stop. A stop in the last 90 s of a
quarter whose run is on target is never counted as `deadman_not_refreshed`, and neither is a
timer reading taken less than 45 s after a dead-man write: the vendor automation restarts the
timer only after it sees the duration change, so such a reading can still show the previous end.

The stop tick also appears in `stage_b.physical_decisions` with `stop_reason` set to the same
reason, which is never empty (`timer_expired_no_extension` for a lapsed dead-man timer with no
extension, `unspecified` when no reason was given); other entries keep `stop_reason: null`.

⚠️ This is **session-local**. A restart clears it, deliberately: a retained claim about a
session that is no longer running would be a stale fact wearing the clothes of a current
one.

---

## Does the installation look like the standard AlphaESS setup?

`control.recognition` is a read-only report: `recognised` plus a list of named checks (dispatch helpers present, dispatch-mode select offers only numbered modes from the documented set (1-7 and 19, 8 tolerated) and includes the modes the EMS uses (1, 2, 6, 7); version sensors and registry identity are shown as information only and never fail recognition). It writes nothing and changes no gate; an unreadable input is a failed check.


`control.skipped_overlapping_writes` counts control writes not sent at once because an earlier write to the same entity, or the automation it started, was still running (option `serialize_control_writes`, on by default). A held write is sent when the automation is idle. It is `0` while the option is off. See [Already running lines](troubleshooting.md#already-running-lines-in-the-home-assistant-log).

## Is the energy balance healthy?

**Look in:** `energy_balance`

The check tests whether this roughly holds:

```
solar + grid import + discharge  ≈  house load + charge + grid export
```

| Field | What to watch |
|---|---|
| `last_coherent_sample` | `residual_w` against `allowed_residual_w` |
| `tolerance_reason` | Why the allowance is that size |
| `failed_samples` vs `skipped_incoherent_samples` | Many skipped = a slow source, not a fault |
| `source_time_skew_seconds` | Near 90 seconds means one source polls far more slowly |
| `load_transition_failures` | Failed checks right after a house-load step (more than 150 W since the previous check): meter skew, counted here and not towards the warning. A gross residual still counts. They show under `load_transition` in `failed_samples_by_regime` |

The health check `energy_balance` (separate from the live sample check above) compares the household total with its flows per quarter. A residual above 0.05 kWh but within 3 % of that quarter's total is reported as OK with `reason: metering_tolerance`, `residual_kwh` and `band_kwh`, because a P1 meter reads a few percent differently from the inverter. A larger residual, or a flow counted twice, stays `health.balance_open`.

**An inverted sign is unmissable:** the residual is then ten to twenty times its allowance.
A moderate overshoot points more at different measurement boundaries in your installation
than at a mistake you made.

**This check can never reject a learned interval.** It is a quality signal feeding the
confidence score; it influences no battery decision at all.

## Is a flow sample plausible?

**Look in:** `normalized_flows_now`

Next to the raw flow values the block carries a marker for a sample that is probably a sensor spike:

| Field | Meaning |
|---|---|
| `plausible` | `true` unless the sample is implausible. Missing data never makes a sample implausible |
| `implausible_reason` | `null` when plausible, else `balance_mismatch` (the flows break the energy balance by more than a generous tolerance) or `exceeds_inverter_rating` (battery, grid or house load above 1.2 times the inverter's rated AC power; skipped when no rating is known) |

The balance is checked first, so a sample that fails both shows `balance_mismatch`. The raw values stay unchanged. **The marker is diagnostics only:** it influences no planner, dispatch, reserve or register-write decision.

---

## Why is Battery Return standing still?

**Look in:** the attributes of `sensor.alpha_ems_battery_return`

| Field | Meaning |
|---|---|
| `sealed_through` | Up to which day everything is closed |
| `unsealed_past_days` | How many past days are not yet closed |
| `unsealed_by_reason` | Why those days are still open |
| `terminally_unsealable_days` | Days that can never be closed |
| `seal_pass_blocked_reason` | Why the last attempt did nothing |

A day only counts once it is closed. If there are none yet, the sensor reads `unknown` with
`no_finalised_days` — that is not a fault, just patience.

---

## What is the insight block?

`insight` summarises the plan and its results: `active_strategy`, `fallback_reason`,
`solve_time_ms`, `plan_horizon_h`, `plan_net_cost_eur`, `plan_terminal_value_eur`,
`net_today_eur`, `net_month_eur`, `cash_result_today_eur`, `stored_value_today_eur`, `net_incl_stored_value_today_eur` (cash result, value of the stored energy and their sum; the sum is null without a stored-energy value), a `comparison` (settlement of the last closed day in EUR: `day`,
`realised_cost_eur`, `baseline_cost_eur`, `hindsight_cost_eur`, `regret_eur`,
`issued_plan_cost_eur`, `saving_vs_baseline_eur`, the end SoC of realised and baseline,
`baseline_reserve_respected` and `baseline_end_soc_below_reserve_kwh` (the baseline has no reserve floor: it discharges to the physical floor, so it can end below the emergency reserve; these two compare its end SoC with the *current* reserve, not the reserve of the closed day, flagged `baseline_reserve_is_current_reserve`; `null` when the reserve or the baseline end SoC is unknown; no euro amount),
`labels`, one `assumptions` block (the efficiency and wear with their sources the figures were
computed with: `round_trip_percent`, `round_trip_source`, `wear_eur_per_dc_kwh`, `wear_source`;
`null` when the stored day has none), `sections` (per figure an `assumptions_ref` to that block
and its own mismatch flag), `assumptions_mismatch` with `assumptions_mismatch_fields` (a figure
recorded another efficiency or wear than the block), `flags` (`assumptions_unrecorded` for an old
record) and a `reason` when nothing is stored and a `planning_regret_drivers` block (diagnostic only, never an achievable saving; the day value is the KPI): the top 5 quarters of the day by `forecast + model_threshold` as `quarter`, `forecast_eur`, `model_threshold_eur`, `planning_eur`, plus `top_share`, `quarters_total` and `planning_total_eur`; `null` when the split is not computed), `forecast_quality`
(`coverage`, `bias`, `n`, `calibrated`) and `missed` (`lost_eur`, `bound_label`).
Unknown values are `null`. Only numbers and fixed labels appear: no entity ids and no series.

The shadow blocks `plan_terminal_detail` (`soc_end_kwh`, `soc_lo_kwh`, `x_kwh`, `usable_kwh`, `breakpoints_kwh`, `slopes_eur_kwh`, `intercepts_eur`, `binding_segment`, `terminal_basis`, `outlook_price_eur_kwh`, `outlook_p25_eur_kwh`, `trailing_mean_eur_kwh`, `clamp_eur_kwh`, `clamp_binding`, `daytype_proxy`, `daytype_target`, `shadow_slope_eur_kwh`, `shadow_slope_delta_eur_kwh`, `shadow_value_delta_eur`, `shadow_reason`: `plan_terminal_value_eur` is the minimum over the segments of `intercepts_eur[i] + slopes_eur_kwh[i] * x_kwh`, and `binding_segment` is the index of that minimum; the last five keys are filled only on the `conservative_outlook` path and are `null` on every other path: the mean and the 25th percentile of the later import prices, the mean import price of the last 24 h, the clamp `min(p25, trailing mean)` that caps the top slope (slope = `clamp_eur_kwh` x eta - wear) and which bound applied: `p25`, `mean` or `tie`) and `plan_objective_breakdown` (`import_eur`, `export_eur`, `wear_eur`, `margin_eur`, `spill_eur`, `terminal_eur`, `penalty_eur`, `slack_penalty_units_c`, `slack_<load>_total_c` / `_max_c` / `_steps` / `_first_step` (per load with slack), `discharge_dc_kwh`, `wear_eur_per_dc_kwh`, `eta_discharge`; `plan_net_cost_eur` is import + export + wear) let an outside check reproduce those figures. `penalty_eur` is not money: it is the comfort-band slack in degrees C summed over the steps times the slack price (`slack_penalty_eur_per_c`); `slack_penalty_units_c` is that sum in degree-steps and the per-load keys (load name lower-cased, other characters `_`) say which load, how large, how many steps and from which step; comfort-target columns are not counted. Diagnostics only (shadow): nothing feeds back into the plan. Both are `null` without a plan, the terminal block also without a terminal value. `plan_terminal_slope_eur_kwh` and `plan_terminal_basis` are unchanged. The six day-type keys (`daytype_proxy` ... `shadow_reason`) are filled only with the option `terminal_daytype_shadow` (off by default) on the `conservative_outlook` path, else `null`: the outlook quarters stand in for the day after the horizon, so each quarter's import price is scaled by the mean market price of the complete local days (96 quarters, last 14 days) of the day type of the following day over that of its own day type (weekday/weekend, public holidays count as weekend; per quarter, so a window crossing midnight can hold both; `daytype_proxy` / `daytype_target` name the type or `mixed`). `shadow_slope_eur_kwh` is the top slope rebuilt from those prices, `shadow_slope_delta_eur_kwh` the difference with `slopes_eur_kwh[0]` and `shadow_value_delta_eur` that difference times `x_kwh`. Fewer than 2 complete days of a type involved gives `null` figures with `shadow_reason` = `insufficient_history` (`invalid_history` for a non-positive price mean, `no_start` without a window start). Shadow only: the plan does not change.

The nested block `insight.year_totals` explains the year-to-date grid totals behind the
netting headroom: `source` (`statistics` or `ledger`), `partial_year`, `import_kwh`,
`export_kwh`, and per meter `import_reason` and `export_reason`. A reason says why recorder
statistics were or were not used: `ok`, `not_configured` (no energy entity set),
`no_statistics` (no rows at all; this also covers no recorder and a read error, which cannot be
told apart) or `no_row_at_year_start` (rows exist but none at or before the local 1 January
start). The block is `null` until the first plan run.

The nested block `insight.netting_headroom` shows where the netting headroom comes from.
It always has these keys: `headroom_source` (`statistics`, `manual`,
`statistics_lower_bound`, `ledger` or `none`), `period_start`, `period_end` (ISO UTC),
`period_start_source` (`default_calendar_year` or `option`), `headroom_kwh`,
`lower_bound_kwh`, `reliability` (`complete`, `partial_lower_bound` or `unreliable`),
`covered_from`, `uncovered_days`, `gap_days`, `reset_events`, `last_row_age_h`,
`fallback_active` (true when `fallback_reason` is set or the source is not complete
statistics) and `fallback_reason` (for example `no_row_at_period_start`, `too_short`,
`stale`, `negative`, `manual_differs`, `period_ended`). All values are `null` until the
runner has resolved a headroom. The per-quarter basis stays in `price.netting`.


---

## What does the dashboard block say?

**Look in:** `dashboard`

`state` is `managed` (Alpha EMS keeps the dashboard in sync), `user_modified` (you
edited it, so Alpha EMS leaves your version alone), `unavailable` (Lovelace could not
be reached) or `disabled` (the option is off); `not_synced` before the first sync.
`action` is the last decision. No repair is raised for an edited dashboard.

To see why it is `user_modified`, compare `stored_hash` (the config Alpha EMS last
wrote) with `live_hash` (what the dashboard holds now): they differ when it was edited.
`stored_version` and `generated_version` are the integration versions of the last write
and of the current build, and `language` is the dashboard language. `backup_present`,
`backup_version` and `backup_saved_at` describe the copy of your dashboard that is saved
before **Advanced > Rebuild dashboard** overwrites it. Only hashes and versions are
shown, never the dashboard content.

---

## What is the installation profile block?

**Look in:** `installation_profile`

The redacted discovery profile: categories, confidences, source kinds and pending
confirmations, with entity ids, names, serials and values replaced by placeholders
(`entity_1`, ...). It is `null` until a profile has been discovered, and when the
entry is not loaded.

---

## Why did the integration last reload? (`last_reload_reason` block)

**Look in:** `last_reload_reason`

`reason` says why the entry was last torn down and set up again: `options_update`
(an options or data change), `entry_reload` (a manual reload or another unload),
`ha_stop` (Home Assistant stopped) or `startup` (nothing recorded). `changed_keys` lists
the sorted names, never the values, of the changed settings, and is empty unless the
reason is `options_update`. `at` is the UTC time of that setup. `start` is `warm` when
the unload happened in the same Home Assistant process and `cold` after a full
restart. The reason is kept in the restart marker, so after a full restart it still
shows `ha_stop` with `start: cold`. It is shown here only and raises no notification.

---

## What is the health block?

The `health` block summarises the installation health checks: `status` (`ok`, `warning`
or `problem`, the worst result, the same value as the System status sensor), the counts
per severity, and `failing`, the group, check id, severity, reason (message key) and params of every
check result that is not ok (see `docs/ems-ng/HEALTH_DIAGNOSTICS_FIELDS.md`). It is `null` until the first run. Checks run at startup (so also after an options
change) and every full hour. It holds no entity ids and no error text.

---

## Which tariff regime is active?

The `price` block holds a `tariff_gate` block next to `tariff_rules` and `tariff_registry`.
It shows which tariff regime applies and what the last plan did about unconfirmed tariffs.
It carries only ids, statuses, counts and reasons. Before the first plan has run, every
value except `regime_today` is `null`.

| Key | Meaning |
|---|---|
| `regime_today` | Regime on today's local date: `netting_2026` or `post_netting_2027`. |
| `regime_window_start` | Regime of the first quarter of the last plan window (same two values). |
| `regime_window_end` | Regime of the last quarter of the last plan window (same two values). |
| `supplier_id` | The configured supplier id, or `null`. |
| `contract_id` | The configured contract id, or `null`. |
| `tariff_status` | Worst status over the window: `confirmed`, `assumed`, `announced` or `missing`. An owner override counts as `confirmed`. |
| `blocked_steps` | Number of quarters of the window that cannot be trusted for trading. |
| `reasons` | Sorted list of reason codes, for example `missing_energy_tax`. |
| `safe_behaviour` | `none`, `truncate_horizon` (plan only the confirmed quarters) or `block_arbitrage`. |
| `planning_basis` | Which quarters the last plan used: `confirmed` (whole window), `confirmed_quarters_only` (only the confirmed leading quarters; the rest get no tariff-based planning) or `none_arbitrage_blocked` (no tariff-based planning). No other year's profile is ever substituted. |
| `confirmed_quarters` | Number of confirmed leading quarters the plan used, or `null`. |
| `awaiting_components` | Sorted component kinds (for example `purchase_markup`, `energy_tax`) the gate still waits for; `[]` when none, `null` before a plan. Kinds only, never a value. |
| `blocked_from` | Local date (ISO) of the first blocked plan step, or `null` when nothing is blocked or before a plan. |
| `next_year_missing_kinds` | Sorted next-year profile fields that are missing for the selected contract, from the daily check; `null` before its first run. |
| `next_year_unconfirmed_kinds` | Sorted next-year profile fields that are announced but not confirmed; `null` before the first run. |
| `next_year_ready` | `true` only when the next-year profile is confirmed (by the user or by the catalogue), no field is missing or unconfirmed and the statutory fields are confirmed; `null` before the first run. |
| `next_year_block_reason` | Why next year is not ready: `none`, `kind_missing`, `kind_unconfirmed` or `profile_unconfirmed` (in that order of precedence); `null` before the first run. |

## Which parts make up the import price?

The `price` block holds an `import_price_breakdown` block next to `tariff_gate`. It splits
the import price of the current quarter into its parts. It is read only and changes no
price. The parts follow the price sensor formula
`(market + purchase markup + energy tax) * (1 + VAT)`. Without a priced current quarter or
a supplier profile the values are `null` and `reason` says why.

| Key | Meaning |
|---|---|
| `market` | Market price of the current quarter (EUR/kWh, excl. VAT). |
| `purchase_markup_excl_vat` | The supplier purchase markup excl. VAT; a markup entered incl. VAT is divided by 1 + VAT. |
| `purchase_markup_basis` | How the markup was entered in the profile: `excl_vat`, `incl_vat`, `mixed` or `null`. |
| `energy_tax_excl_vat` | Energy tax of the local date, excl. VAT. |
| `vat_rate` | The VAT rate applied once over the sum, for example `0.21`. |
| `import_price` | Import price of the current quarter, the value of the price sensor. |
| `reason` | `null` when the block is complete, else `no_priced_current_quarter`, `no_import_price_current_quarter`, `no_supplier_profile` or `error:<ExceptionName>`. |

---

## Which netting budget did the plan use?

The `price` block holds a `netting` block next to `tariff_gate`. It shows the netting
budget behind the export prices of the last plan. It is `null` until a plan has priced a
netting window (and when no year totals or feed-in prices were available).

| Key | Meaning |
| --- | --- |
| `source` | Where the year totals come from: `statistics`, `ledger` or `manual`. |
| `headroom_kwh` | Own annual import volume left to net against at the start of the horizon. 0 with `partial_year`. |
| `partial_year` | `true` when the totals cover only part of the year; the budget is then 0. |
| `quarters_at_import` | Netting quarters valued at the import price. |
| `quarters_at_feed_in` | Netting quarters valued below import level (feed-in price). |
| `price_basis` | Per quarter: `import`, `feed_in`, or `null` for a quarter outside netting. |

## Which season does the EMS use?

The `price` block holds a `strategy_season` key next to `tariff_gate`: `winter` or
`summer`, as resolved in the last run. Winter runs from 1 October to 31 March. In the
shoulder months (March, April, September, October) a day whose next-day PV forecast total
is below 0.4 of the best daily total in the forecast days held also counts as winter. When
that forecast is unavailable, only the date decides. The season scales the grid-charge
margin in the single LP through a winter and a summer factor; both factors are 1.0 for now,
so plans do not change. The season never lowers any floor. Before the first run it is
`null`.

The `parameter_provenance` block has the keys `wear`, `minimum_trade_gain`,
`grid_charge_margin` and `season`. Each holds `value`, `unit`, `source` and `confidence`.
For `season` the value is the factor per season (`winter`, `summer`), the unit is
`factor on grid_charge_margin` and the source is `default_unconfirmed`.
`wear` also holds `bounds` (the wear range for a stress factor of 1.0 to 2.0) and
`stress_factor`. Without exposure data the factor says `not computed` with a reason and the
value stays the default; an override always wins and reports `override`.

The `plan_meta` block says when the current LP plan was computed: `generated_at` (ISO time with UTC offset, the time of the solve), `anchor` (start of the first plan interval) and `step_h`. Without a plan, `generated_at` is `null` and `reason` says why.

The `plan_residual_explain` block says what could keep the state of charge above the reserve overnight (diagnostics only, the plan is not changed): `effective_hurdle_eur_per_kwh` and `binding_margin` (from `wear_cost.trade_hurdle`), `hold_threshold_eur_per_kwh`, `terminal_basis` (`plan_terminal_basis`), `night_min_soc_kwh` and `unused_above_reserve_kwh_dc` (lowest planned SoC of the next night window, local 22:00-07:00, and the energy above the plan reserve it keeps, in DC kWh), and `smoothing_delta` (`abs_kwh`, `abs_kw_sum`, `changed_quarters`: the sum of absolute differences between the raw LP battery energy and the dwell-smoothed one). `series_battery_kw_basis` is `post_smoothing`: `lp_plan_series.battery_kw` is the smoothed power. Missing inputs give `null` fields. With the option `dwell_run_shift` (off by default) the published rows of `dwell_smoothing` and of this block keep a cut charge run's energy (a charge run after a hold may start a quarter earlier), so `published_charge_kwh` equals `lp_charge_kwh` and `smoothed_rows` is 0; the raw LP rows are never shifted.

The `missed_night_charge` block says what charging more in the cheap night quarters would really have saved (diagnostics only, read-only, no option, the plan is not changed). It reads the same rows the `lp_plan_series` sensor publishes and matches the dearest later import quarters with the cheapest night quarters within the charge power and the headroom. Fields: `missed_kwh_ac` (the matched AC energy), `value_eur` (only the price difference actually avoided, `eta` times the later import price minus the night price, summed), `basis` (`no_rows`, `no_night_rows`, `no_later_import` or `matched`), `naive_top_quarter_eur` (the old comparison: the mean of the four highest later prices, for comparison only) and `series_basis`: `lp_plan_series` (the rows came from the `lp_plan_series` series) or `none` (no plan view, no rows or an error; all other fields are then `null`). Monitor rule Q must read `value_eur`; the field is not the old average of the top quarters, which overstates the loss.

The `finance_days` block lists the stored daily finance rows (at most `retention_days`, 400) and their sums. `rows` holds one entry per sealed day: `date`, `version`, the money fields, `cycles`, `efficiency_source` and `reasons` (why a field is `null`). `aggregates` has four groups, `week` (ISO), `month`, `year` and `version`, each keyed by period or version with summed fields plus `days` (every row, also empty ones), `days_with_data`, `days_empty` (days with no euro value at all, reason `no_input`) and `complete_days`. `periods.months` and `periods.years` hold the month and year records. `status` is `closed` only for a month before the local current month (a year before the current year); the running month and year are `open`, also when a backfilled record is stored. A year record also has `days_with_value` (days with at least one euro value) and `days_total` (calendar days of the year up to and including yesterday). The status and `days_total` are derived on read, never stored. Two information fields, `meter_basis_diff_kwh` and `meter_basis_diff_eur` (the day sums of the per-quarter P1 minus inverter-grid difference), are in no sum; they are `null` without quarter values and counter pairs. `meter_basis_source` says where they came from: `quarters` (the quarter sum, which always wins) or `counters` (the four cumulative grid counters of the day, when no quarter has a value; the EUR figure is then the kWh times the day's mean import price, `null` when no price is known). When they are `null`, `meter_basis_day_reason` names why (`no_counter` for a missing counter, `counter_reset` for a counter that went down), never 0; both are `null` on older rows. Two more information fields, `battery_standby_kwh` and `battery_standby_eur` (the day net of the raw battery energy in quarters without an EMS command; positive EUR = cost), are also in no sum and `null` without raw values; the net is never negative (a negative net is clamped to `0.0` and kept in `battery_standby_negative_net_kwh`, with its raw EUR in `battery_standby_negative_net_eur`), and command-free quarters without battery flow data are counted in `battery_standby_unknown_quarters` (with `battery_standby_unknown_kwh` and `battery_standby_unknown_reason`, for example `no_flow_data`) instead of the sum. `conversion_loss_gap_kwh` (information only) is the modelled `conversion_loss_kwh` minus the measured `loss_dc_kwh_measured`, and `efficiency_above_100` is `true` when that measured DC-side loss is negative (the battery gave back more than it took in); both are `null`, never 0, when an input is missing. Three more information fields, `discharge_value_eur` (the DC energy discharged that day at the import prices of its quarters), `discharge_wear_eur` (the sealed wear rate times that discharged energy, a positive cost) and `discharge_saving_eur` (value minus wear), are in no sum and are not to be added to `net_result_eur`, which already carries that wear; they are `null` (with the reason `no_input`) for a day without measured discharge, an older row, or an unknown wear rate, never 0. The stored field `cost_no_solar_no_battery_eur` is the cost of buying the whole AC load from the grid at each quarter's import price with no solar and no battery (the AC-load basis of `cost_without_battery_eur`); it is in no sum, `null` with a reason (`no_prices` or `incomplete_quarters`) when a quarter is unpriced or has no load, never 0, and `null` on a row sealed before it existed. Four more information fields compare the hindsight optimum with the realised day at the closing inventory: `end_soc_hindsight_kwh` (the optimum's closing SoC, from the evaluation record), `end_inventory_gap_kwh` (`soc_end_kwh` minus `end_soc_hindsight_kwh`; positive when the battery ended fuller than the optimum), `end_inventory_unequal` (true when the absolute gap is above the tolerance `END_INVENTORY_TOLERANCE_KWH`, 0.05 kWh) and `regret_equal_inventory_eur` (`missed_eur` minus `(soc_end_kwh` minus the evaluation's own realised closing SoC`)` times `stored_value_rate_eur_kwh`; equal to `missed_eur` when both realised readings agree). The realised closing SoC stays `soc_end_kwh`, and `missed_eur` is unchanged. Each is `null` (with the reason `no_input`, or the evaluation's `no_soc`) when an input is unknown, never 0; rows of days sealed before the fields existed hold `null` without a reason. They are in no sum. `planned_net_cost_eur` (the achievable level, the regret `issued` step) is `null` with a named reason, not the generic `no_input`: `regret_not_stored` (the day was sealed before its regret record; it is completed once that record exists), `issued_step_missing` (the regret record has no `issued` step) or the stored reason of the step, for example `no_issued_plan`. `return_levels.reason` names these reasons. Never 0. Rows contain no entity ids or addresses. Without a store or without sealed days, `rows` is empty and `reason` says why. `load_basis_offset_eur` is not a meter difference; see `meter_basis_diff_*`. The meter basis comes from the quarter values (`meter_basis_source` = `quarters`) or, without them, from the four cumulative grid counters (`counters`); with no figure `meter_basis_day_reason` names why (`no_counter`, `counter_reset`, `no_alt_source`, `low_coverage`).

`finance_days.unfigured_days` lists the days (ISO dates, ascending) that have a stored row without an `actual_net_cost_eur` figure; the net-return-after-wear sensor shows it as `unfigured_days` (at most the 8 most recent) and `unfigured_days_total`. `finance_days.missing_days` lists the calendar days between the first and the last stored row that have no row (ISO dates, ascending). The net-return-after-wear sensor shows the same list as its attributes `missing_days` (at most the 8 most recent) and `missing_days_total` (the full count); both are empty / 0 without gaps. Once per local day the finance backfill tries to rebuild each such day inside the 400-day window from stored recorder statistics only: a rebuilt row keeps `data_source = reconstructed` (estimated, never measured), a day that cannot be built stays missing (no guessed value) and is not tried again that local day, and a stored row is never overwritten.


The `decision_days` block lists the compact decision rows of the newest closed days, one per day, written at day close and completed later when more data exists (a filled field is never overwritten). Fields: `schema` (row layout number), `retention_days` (120, the store keeps at least `min_retention_days`, 90), `max_bytes` (document size cap), `rows_stored`, `bytes_estimate`, `read_only` (the stored file could not be read and is left untouched), `refused_rows` (rows refused for size), `rows` (the newest 90 rows) and `reason`. Each row holds `date`, `schema`, `planned_charge_kwh`, `executed_charge_kwh`, `planned_discharge_kwh`, `executed_discharge_kwh` (kWh), `planned_charge_raw_kwh`, `planned_discharge_raw_kwh` (the plain sums of the planned quarters, kept for audit), `planned_basis` (`rolling_first_row`: each quarter's planned value is the first row of whichever plan applied) and `planned_over_feasible` (true when the raw sum exceeds what the battery's state of charge allows, false when it fits, `null` when unknown). From row schema 6, `planned_charge_kwh` and `planned_discharge_kwh` are capped per direction from the state-of-charge path (a replan counts unexecuted energy again); when the battery spec or the state of charge is missing the raw sum is kept, `planned_over_feasible` is `null` and `reasons` says `cap_unknown`; a stored schema 5 row decodes with the four new fields `null` and its planned values unchanged. The `practice_evidence` discharge blocks apply the same cap: `planned_kwh` is the capped total, next to `planned_raw_kwh`, `planned_over_feasible` and `planned_cap_unknown`., `deviation_quarters`, `minutes_below_reserve`, `lowest_soc_pct`, `missed_eur`, `unnecessary_eur`, `unnecessary_cycle_count`, `unnecessary_cycle_kwh`, `unnecessary_cycle_eur` (schema 7, older rows read `null`; cycles flagged as unnecessary: not discharged within 6 hours above charge price plus margin plus wear, or ending below the inventory share; a signal only, `no_source` on a day without cycle data), `cycles`, `wear_eur`, `net_result_eur`, `load_forecast_bias_pct`, `load_forecast_wape_pct`, `pv_forecast_bias_pct`, `pv_forecast_wape_pct` (load and PV forecast bias and WAPE), `regime`, `tariff`, `signals`, `regret_categories`, `holds` (the settled hold decisions of the day: quarter keys, SoC at both ends, held kWh, `realised_eur`, `counterfactual_eur`, `settlement_eur`, `settled_kwh`, `cash` and a `reason`; `null` when none) and `reasons`. A value without a source is `null` and `reasons` names the reason code; it is never 0. Rows contain dates, numbers and short codes only. Without a store, `rows` is empty and `reason` says why. The decision rows also carry `negative_import_quarters`, `negative_export_quarters` and `negative_price_actions` (schema 3; older rows read `null`): quarters with a price below 0 (exactly 0 counts in neither) and, per class, `quarters`, `kwh` and `eur`. For `estimated_only_not_executed`, `kwh` is the planned total capped from the SoC path (the window-energy helper) and `eur` is that kWh times the quarters' price; both are `null` with reason `cap_unknown` when the battery or start SoC is unknown. The `plan_execution` summary names its per-quarter means with `mean_basis: "per_quarter"`; they are never multiplied into a window total. The block has `negative_prices` with the 7 and 30 day sums per regime. See `docs/ems-ng/NEGATIVE_PRICE_FIELDS.md`. The decision rows also carry `battery_charged_total_kwh` (schema 4; older rows read `null`): the charge-counter rise of the local day (counter at the first reading of the next day minus the first reading of the day), all quarters included. `executed_charge_kwh` is the sum of the positive measured battery cells of the traced quarters only; `reasons.unmeasured_quarters` is the number of quarters without a measurement and explains why `executed_charge_kwh` can be lower than `battery_charged_total_kwh`. `executed_discharge_kwh` has the same traced-quarter basis. The two figures also differ by conversion loss against a SoC delta times capacity. Without a counter or a day-start reading `battery_charged_total_kwh` is `null` and `reasons.battery_charged_total_kwh` is `counter_missing` (or `counter_reset`); never 0. Past days from before schema 4 have no day-start reading. Schema 5 adds two record-only fields (nothing in planning or execution reads them). `gap_counts` is `{kind: {reason: n}}`, the true number of dispatch gap records of that local day (the `dispatch_gap_records` list itself keeps only the newest 16); at most 16 reasons per kind, the rest count under `other`; it survives a restart and is `null` on days from before schema 5 and never filled afterwards. `error_register` has the categories `a` to `f`, each `{count, eur, source}`: `a` early-stop gaps and `b` all other gap kinds (source `gap_counts`), `c` regret of `non_executable` plus `model` and `e` regret of `forecast_load` plus `forecast_pv` (source `regret_attribution`), `d` unnecessary cycles (`unnecessary_eur`, else the flagged cycles with source `cycle_settlements`) and `f` recurrence. A category without a source shows `source` `no_source` with `count` and `eur` `null`; never 0.

The `learning_journal` block shows the newest lines of the learning journal (record only, nothing reads it outside diagnostics). Fields: `max_lines`, `max_bytes` (store caps), `lines_stored`, `read_only` (a newer-version or unreadable document is left untouched), `refused_lines`, `counts` (`by_category`, `by_status`), `lines` (newest 20, oldest first) and `reason` (null when lines exist). A line holds `time` (Europe/Amsterdam), `category`, `item`, `old_value`, `new_value`, `evidence_days`, `error_24h_before`, `error_24h_after`, `error_7d_before`, `error_7d_after`, `eur_effect`, `would_change_strategy` and `status` (shadow, active or reverted). Category `deviation` lines record one deviation of a sealed day (missed export, early stop, power above the achievable band, replan double count, savings mismatch, or another stored fault cause): `item` is `<day>:<kind>:<cause>` (one line per key, sealing a day again adds none), `new_value` holds `class` (`planning_error`, `execution_error` or `external`), `cause`, `kind` and `correction_ref` (`issue` and `version` from the fix register, null when absent) and `eur_effect` is null, never 0, when it cannot be computed. Record only: nothing steers from these lines.

The `shadow_log` block summarises the persistent per-quarter shadow log (retention 14 days, size cap 384 KB; the oldest rows go first and `retention_days_effective` then drops below 14). Fields: `entries`, `days_covered`, `unknown` (reason code to row count; an unknown plan, measurement or price is `null` with a reason such as `no_plan`, `no_measured_series` or `no_prices`, never 0), `retention_days_effective`, `boiler_days` and `recent` (the last 8 rows with `would_kwh`, `actual_kwh`, `price_eur_per_kwh`, the derived costs and deltas, and `reason`; boiler rows also carry `ev_charging`, `battery_grid_charging`, `grid_peak_kw` (quarter grid import as kW) and `over_connection_limit`, which is `null` while the option `grid_connection_a_per_phase` is unset; rows stored earlier read these as `null`). `boiler_days` is built from the stored boiler rows and has `days` (per UTC date: `on_quarters`, `kwh`, `windows` and `windows_dropped`) and `days_dropped`. Each window merges consecutive quarters with boiler kWh above 0 and has `start` (UTC HH:MM), `quarters`, `kwh`, the kWh-weighted `price` and, when known, the flags `ev`, `bgc` and `ocl` (true if any quarter had it). Caps: 14 days (the retention), 12 windows per day (newest kept) and 24576 bytes in total (oldest days dropped first). Shadow only. Only the boiler component is written for now; EV and climate rows follow.

The `cycle_settlements` block lists the most recent charge cycles of the stored finance rows (display only, nothing is written): `recent_cap` (20), `cycles_stored`, `cycles` (newest first: `date` plus the cycle fields `start`, `end`, `charged_kwh`, `discharged_kwh`, `hold_hours`, `net_yield_eur`, `net_yield_reason`; an unsettled cycle has `net_yield_eur` `null` with its reason, never 0 EUR) and `reason`. The 7/14/30-day windows of `performance_windows` carry `cycles`: `value` is `{count, total_net_yield_eur, average_net_yield_eur, yield_reason}` over the days with cycle data; with fewer than 3 such days it is `unknown` (`insufficient_days` or `not_recorded`), and with unsettled cycles the count stays and the yield figures are `null` (`yield_reason` `cycles_unsettled`).

The `hold_settlements` block summarises the settled holds in the stored decision rows (display only, nothing is written). Fields: `schema` (hold settlement layout number), `rows_stored`, `days_with_holds`, `holds` (all holds), `settled` (holds with a settlement value), `unknown` (holds without one, with a reason in the row; never counted as 0 EUR and never in the mean), `mean_settlement_eur` and `total_settlement_eur` (over the settled holds only, `null` without any), `recent` (the newest 30 holds: `date` plus the hold fields of `decision_days`) and `reason` (why there are no figures). Each hold carries `basis` (`price_comparison`: `settlement_eur` compares the end quarter's price with the start quarter's price and is not a measure of lost energy; a negative value only means the end price was lower), and the measured leak of the hold window beside it: `leak_kwh` (DC kWh lost, 0 when no quarter leaked) and `leak_eur_indicative` (each leaking quarter's kWh at its export price, no efficiency conversion, indicative only). Both are `null` with `leak_reason` (`window_unresolved`, `window_unmeasured` or `no_price`) when not known, never 0; `window_unresolved` stays when the last window quarter resolved after a restart. The settlement is a valuation, not cash: `cash` is always `false`. `settlement_eur` is computed on `settled_kwh`, the DC kWh valued, which is `hold_kwh` capped at what could physically be discharged in the hold window (the sum over its quarters of the smaller of the maximum discharge power and the house load plus the export limit, times the quarter length, above the active floor); `settled_kwh` may therefore be below `hold_kwh`. When the load, the discharge power or the export limit is unknown there is no cap and `settled_kwh` equals `hold_kwh`. Schema 4 adds `missed_hold_kwh` and `missed_hold_eur_indicative`: the measured discharge of hold-planned quarters in the window in which a command WAS written (the `plan_execution.hold_discharge_commanded` record; `leak_kwh` and `leak_eur_indicative` add these quarters to the no-command leak, once each, so a commanded hold that still discharged is never settled as 0), and its indicative value per quarter `kwh * (recharge price - quarter price * round trip / 100)`, with the recharge price the export price of the hold's end quarter. The value uses prices only and excludes battery wear. Both are `null` with `missed_hold_reason` (`window_unresolved`, `window_unmeasured`, `no_price`, `no_end_price` or `no_efficiency`) when not known, never 0 (`no_price`, `no_end_price` and `no_efficiency` keep the kWh). Hold rows use schema 4; rows of schema 3 keep their figures and read the missed-hold fields as `null`; rows of schema 1 and 2 are uncapped and read `settled_kwh` and `cash` as `null`. Display only. The 7/14/30-day windows of `performance_windows` carry the same figures as `hold_settlement`: `value` is `{mean_eur, holds, unknown}`, `unknown` with reason `no_reference_day` when the window has no hold.

Each stored hold also carries `planned_end` (the end of the contiguous HOLD rows of the issued plan from the opening quarter; `None` when the plan rows were unavailable), `actual_end` (the quarter the hold closed), `early_end_missed_eur` and `early_end_reason`. For a hold that ended before `planned_end`, `early_end_missed_eur` is an estimate: the settlement as if the hold had run to `planned_end` (same prices, wear, efficiency and cap) minus the settled value. A hold that ran to its planned end stores 0.0 with `not_early`; a missing planned end stores `None` with `no_planned_end`; an unknown price at the planned end stores `None` with the settlement's price reason. Older stored holds read these fields as `None`. Record only. The decision row field `minutes_below_reserve` is a per-day total of the minutes in which the SoC read was below the inverter write floor (`write_floor_percent`, never the policy minimum); each round adds the time since the previous round, capped at 15 minutes, so a refresh gap makes it a lower bound. Without a SoC or floor read it stays `None` with `no_source`.

The `flex_bias_shadow` block (shadow only, `applied` is always false) shows under `promotion.indicative_eur` two euro estimates of the load-bias correction per closed day: `saving_eur` (labelled `indicative, apportioned`, needs the regret split of the day) and `saving_eur_price_based` (labelled `indicative, price-weighted`: the daily absolute kWh error of the plan base load minus that of the corrected series, times the mean import price `mean_price_eur_per_kwh` of the day; it needs no regret split). The price-based figure ignores when in the day the error fell, so it is a rough indicator. A day without stored prices shows null; the total is `total_saving_eur_price_based`. `promotion` also carries `price_based_saving_eur` (the same total) and `days_without_regret` (window days with a price-based figure but no regret-based one). In the load-bias evidence table a day whose regret split is `unavailable` shows reason `regret_unavailable` (attribution failed), distinct from `split_not_computed` and `forecast_not_dominant`; eligibility is unchanged. Each day also carries `saving_eur_per_quarter` (labelled `indicative`): the same kWh error difference per quarter, each weighted with that quarter's own buy price, and `quarters_priced`. It is null on a DST day (92 or 100 quarters), when the stored row lacks `base_quarter_idx`, or when fewer than 90 % of the quarters have a finite price. The block adds `total_saving_eur_per_quarter` and `annualised_eur_per_quarter` (total / priced days * 365); both are null when no day is priced. Nothing here feeds the plan.

The `flex_bias_shadow` block also has `live_vs_shadow`: over the last 7 closed flex days it compares the live-equivalent forecast (`raw`) with the shadow variants `ratio`, `ratio2` and `intraday`. Per variant `bias_pct` is the mean signed daily bias (positive = over-forecast), `wape_pct` the mean daily WAPE, `mae_bias_pct` the mean absolute daily bias and `days_used` the days that had the values (a day missing a variant is skipped for that variant only); values are null when no day has them. With fewer than 7 usable days `status` is `collecting` (see `days_found`) and all variant values are null, otherwise `ready`. The standard route always shows `collecting`. Read only; nothing is stored or applied.

The `flex_bias_shadow` block also has `promotion_robust`, the promotion read-out (same layout as `promotion_fast`) of the shadow variant `robust`: the pooled actual-to-LP-base ratio over the previous 7 days with outlier days left out (candidate EV or boiler days, but also low-load days). A day is left out when its own ratio is outside 0.67 to 1.5 times the median day ratio of the window. The remaining days are pooled and clamped like `ratio_factor` (floor 0.5, cap 1.0). With fewer than 3 days left the factor equals `ratio_factor` and `robust_fallback` is true. Each stored day carries `robust_factor`, `robust_shadow_kwh` (`robust_factor` times `lp_base_kwh` plus `addback_kwh`), `robust_excluded_days` (the left-out dates), `robust_fallback` and, on days with quarter data, `robust_bias_corrected_pct`, `robust_wape_corrected_pct` and `robust_under_corrected_pct`. The band is symmetric and independent of `absence_flag`. Shadow only: `applied` stays false and nothing is corrected live.

The `flex_bias_shadow` block also has `outlier_rule`, a shadow-only read-out; nothing feeds the live learned profile or the plan. Per closed day it shows `outlier` (the day's actual/LP base ratio is below 0.5 or above 2.0 times the median of the previous 14 days, needs at least 3 earlier days), `change_point` (the newest 3 consecutive days all deviate at least 20 % from the earlier median in the same direction), `would_adopt` (false for an outlier) and the base error in kWh with and without the rule over a 24 h and a 7 d window: `err_24h_without_rule_kwh`, `err_24h_with_rule_kwh`, `err_7d_without_rule_kwh`, `err_7d_with_rule_kwh`. With the rule, outlier days are left out of the pooled ratio; on a change point the recent days are adopted at the fast 2-day window instead of 7 days. The block also has `days_with_rule`, `outlier_days`, `change_point_days`, `evaluated_days` and the `mean_err_*` figures, which leave flagged outlier days out. The thresholds are untuned.

The `flex_bias_shadow` block also has `attribution`: it splits the base-load forecast error (LP base minus actual base) over `immature` quarters (learner bucket immature, add-back skipped) and `mature` quarters (add-back kept), overall and per `day_type` (`workday`, `weekend`). Per part it gives `lp_base_kwh`, `actual_base_kwh`, `n_quarters`, the pooled `bias_pct` ((sum lp base - sum actual) / sum actual) and `error_share_pct` (share of the summed absolute pooled errors of both parts; the two add to 100, null when the total is 0). Days stored before this field are skipped (`days_used` counts the others). Diagnostics only; `applied` stays false.

The 7/14/30-day windows of `performance_windows` also carry `ev_sessions` (next to `kpis`, not inside it): `sessions` (started in the closed days of the window, by local start date), `with_plan` and `kpis` with the means of actual minus planned per session (`kwh_delta_mean`, `max_kw_delta_mean`, `cost_eur_delta_mean`, `kwh_per_pct_delta_mean`, `kwh_per_pct_delta_pct_mean`). A KPI is known from 3 compared sessions (`n_days` counts sessions); otherwise it is `unknown` with reason `no_sessions_in_window`, `no_plan_in_window` or `insufficient_sessions`. Display only.

The finance KPIs of a `performance_windows` window use only days that share the reference day's assumptions (`efficiency_source` and the wear basis `wear_cpy_known`; the daily wear rate and stored-value rate are not compared, and a day missing one of them is kept). A sealed day always carries an `efficiency_source`: `unresolved` when the efficiency resolver failed at the seal. A day sealed without one (older rows) is labelled once at a later pass as `backfill:<source>` (`last_trusted`, `learned` or `override`; never `default`, and never an expired `last_trusted`, older than 30 days), using today's resolution; it stays `null` with `reasons.efficiency_source` otherwise. A backfilled day is compared by its underlying source (the `backfill:` prefix removed), so it stays in the window when that equals the reference day's source and is excluded (`assumption_tuple_mismatch`) when it differs; `reason_detail` names the differing tuple field as `assumption_tuple_mismatch:<field>` (`missing_assumption:<field>` when no reference day exists), and `exclusion_causes` adds `missing_wear_cpy_known`; an `unresolved` day counts as a source of its own. Each window reports `backfilled_days` (kept days with a backfilled label) and the same count in `exclusion_causes.backfilled_days`, so a backfilled day is never presented as natively trusted.

The `kpis` of every `performance_windows` window also carry `net_saving_after_wear_eur_current`, an estimate of the net saving after wear restated on the current assumptions. The reference tuple and wear rate are those of the newest day with a complete tuple. A day with another `wear_cpy_known` but the same `efficiency_source` is restated linearly in the wear rate (`net + wear - wear * reference_rate / day_rate`, needs `wear_rate_eur_per_dc_kwh` > 0, `wear_eur` and `net_result_eur`); a day with another `efficiency_source` booked different flows and is excluded as `efficiency_source_not_restatable`; a day missing an input is excluded as `missing_<field>`. Fields: the usual `value`, `n_days`, `status`, `reason` (fewer than 3 usable days gives `insufficient_days_with_value`; also `no_reference_day`, `no_reference_wear_rate`) plus `estimate` (always `true`), `tuple` (`efficiency_source`, `wear_cpy_known`), `wear_rate_eur_per_dc_kwh` (the reference rate), `restated_days` and `excluded` (a list of `[reason, count]`). The other KPIs, `days_with_data` and the exclusions are unchanged and stored values are never altered.

The `purchase_value` block shows what the energy in the battery originally cost (a sunk cost, display only: it feeds no decision, no reserve and no inverter write). The inventory is fed once per closed quarter from the metered DC charge and discharge and the quarter prices: grid-charged energy at the import price, PV-charged energy at the export price floored at zero. A discharge removes kWh at the running average, so it never changes the average price. The inventory is stored on its own and survives a restart and an update. Fields: `average_price_eur_kwh` (average original price per DC kWh), `total_value_eur` (kWh times the average price), `cost_per_available_kwh_eur` (average price divided by the one-way efficiency, plus the wear rate), `kwh` (DC kWh in the inventory) and `reason`. A figure that is unknown is `null` and `reason` names the code (for example `unknown_price`, `unknown_flow`, `empty_stock`, `unknown_efficiency`, `unknown_wear`), never 0. After a restart the stored state-of-charge is compared with the measured one; when they differ by more than 10 % of the battery capacity the inventory is unknown with `reason` `soc_mismatch`. Without a store, `reason` is `not_available`. The same view is the attribute `purchase_value` of the decision explanation sensor.

The `battery_flow_register` block is the year-to-date register of how the battery was charged and discharged (record only: it feeds no plan, decision or inverter write, label `estimated`). `year` is the local calendar year. `grid_charge_kwh` and `pv_charge_kwh` are the DC charge from the grid and from own PV, `battery_to_grid_kwh` and `battery_to_house_kwh` the discharge that went to the grid and to the house, each summed from the evidence `battery_allocation` quarter records from 1 January to today. Only quarters with a known figure are summed; an unknown quarter is a coverage gap, never 0. `quarters_recorded` is the number of quarters with at least one known figure, `quarters_expected` the number of quarters from the later of 1 January 00:00 local and the first recorded quarter up to the last closed quarter, and `coverage_ratio` is `quarters_recorded / quarters_expected` (`None` when nothing is expected). A total that is unknown is `None` with `reason` (`no_evidence_store`, `no_quarters`, `no_known_figures`, `read_failed`) or an entry in `field_reasons`. `loss_dc_kwh` is the measured battery (DC) side round-trip loss, `charge - discharge - (SoC end - SoC start)` per quarter, summed over the year. It is battery (DC) side only: inverter loss is NOT included. Unlike the four estimated fields it is measured (`field_labels` is `{"loss_dc_kwh": "measured"}`; the block `label` still covers the four estimated fields), it is stored unclamped so a quarter or the total can be slightly negative through metering noise, and it is only meaningful per day or per year. It has its own coverage: `loss_quarters_recorded` counts the quarters with a known loss and `loss_coverage_ratio` is `loss_quarters_recorded / quarters_expected`; a quarter with known flows but an unknown loss (no SoC sample at a boundary) counts in `quarters_recorded` but is a loss gap, never added as 0. `loss_dc_kwh` is `None` with `field_reasons` when no loss is known. The finance day row `conversion_loss_kwh` and `conversion_loss_eur` remain a model estimate; the day row carries the measured figure as `loss_dc_kwh_measured` with `loss_quarters_recorded`. `quarters_unrecorded` is the number of expected quarters without a known figure (normally `quarters_expected - quarters_recorded`). `unrecorded_reasons` counts those quarters per reason code: the record's comma-joined `reason` is split, a quarter with several codes counts once under each, a quarter whose record has a missing or empty `reason` counts under `legacy_record` (no `schema` and no `loss_dc_kwh` key) or else `unspecified`; a stored `reason` always wins, and an expected quarter without any record counts under `no_record`; so the code counts can add up to more than `quarters_unrecorded`. The reason codes are listed with the battery flow register reason codes above. `loss_unrecorded_reasons` does the same for the quarters with an unknown `loss_dc_kwh`. `unrecorded_quarter_list` names those quarters: every expected quarter without a known flow figure or without a known loss, oldest first, newest 48 only (`unrecorded_quarter_list_total` is the full count, `unrecorded_quarter_list_truncated` is true when older ones were dropped). Each entry has `quarter_start` (UTC ISO timestamp), `flows_recorded`, `loss_recorded`, `reasons` (the same codes, `no_record` for a quarter without any record) and `raw_charge_kwh` (the `raw_battery_charge_kwh` reference of that quarter, `null` when unknown). There is no separate restart reason: restart and install quarters show up through codes such as `low_coverage` and `unknown_flow`. Record and diagnostics only. `energy_coverage_ratio` is the energy-weighted coverage: `(grid_charge_kwh + pv_charge_kwh) / energy_reference_kwh`, and `energy_gap_kwh` is `energy_reference_kwh - (grid_charge_kwh + pv_charge_kwh)`. The gap is explained per quarter: `energy_gap_quarters` lists at most 48 reference-known quarters with a gap above 0.001 kWh (`quarter_start` UTC, `reason` as the stored codes comma-joined, `no_record` without an entry or `unexplained` with figures but no codes, `reference_kwh`, `registered_kwh`, `gap_kwh`); when more qualify the largest gaps are kept (ties: earliest first) and the list is sorted by `quarter_start`. `energy_gap_other_kwh` is the positive gap not listed, `energy_overbooked_kwh` the (positive) sum of quarters booked above their reference, `energy_gap_unreferenced_kwh` the (zero or negative) energy booked in quarters without a known reference or outside the expected range. Identity: sum of listed `gap_kwh` + `energy_gap_other_kwh` - `energy_overbooked_kwh` + `energy_gap_unreferenced_kwh` = `energy_gap_kwh` (exact on unrounded values; the emitted fields are rounded to 4 decimals). These four keys are `None` with a `field_reasons` entry when there is no reference. `energy_reference_kwh` is the sum of `raw_battery_charge_kwh` (the raw battery DC charge, a different definition than the register) of the `quarter_history` rows over the same quarters as `quarters_expected`; no dedicated inverter grid-charge counter is read, so this raw charge is the reference. Quarters without a known reference are left out and counted in `energy_reference_quarters_unknown`. When no quarter has a reference, `energy_gap_kwh` and `energy_coverage_ratio` are `None` with a `field_reasons` entry (`no_reference`), never 0. `coverage_ratio` stays quarter-based and is any-field coverage: a quarter counts when at least one of the four flow figures is known, so known charge can hide unknown discharge. `charge_quarters_recorded` and `discharge_quarters_recorded` count the quarters with a known charge or discharge figure. The discharge is weighed by energy the same way: `discharge_energy_reference_kwh` sums, per expected quarter, the raw discharge of the `quarter_history` row, else `counter_battery_discharge_kwh` of the register record; the registered discharge is `battery_to_grid_kwh` plus `battery_to_house_kwh`. `discharge_energy_gap_kwh`, `discharge_energy_coverage_ratio`, `discharge_energy_gap_quarters`, `discharge_energy_gap_other_kwh`, `discharge_energy_overbooked_kwh`, `discharge_energy_gap_unreferenced_kwh` and `discharge_energy_reference_quarters_unknown` mirror the charge figures; without a discharge reference they are `None` with a `field_reasons` entry, never 0. The block never raises and never writes. `days` splits the same entries per local day, oldest first, one row for every local day with an allocation entry: `date`, `grid_charge_kwh`, `pv_charge_kwh`, `discharge_kwh` (battery to grid plus battery to house, the register basis), `battery_to_grid_kwh`, `battery_to_house_kwh`, `discharge_quarters_recorded` (quarters with a known discharge figure; the three discharge figures are null, never 0, when none is known), `quarters_recorded`, `quarters_expected`, `coverage_ratio`, `loss_quarters_recorded` and `loss_coverage_ratio`. A day's `quarters_expected` counts the quarters of its local-midnight span (23 or 25 hours on a DST day) clamped to the window of the year block (first recorded quarter up to the last closed quarter); a day outside that window has 0 expected quarters and `None` ratios. Unknown day figures are `None`, never 0. `days` holds at most the latest 31 days; `days_truncated` is `true` when older days were dropped, otherwise the row figures sum to the year totals. Before any quarter is recorded `days` is `[]` and `days_truncated` is `false`. `counter_samples` lists, for the `charge` and `discharge` battery energy counters, the size of the persisted sample buffer: `count`, and the `oldest` and `newest` sample timestamp (ISO, UTC); an empty or missing buffer gives `count` 0 and `null` timestamps, and no raw counter values are shown. A quarter whose direction ended as `counter_unavailable` carries `counter_detail` in its battery allocation record, per direction (`charge`, `discharge`) the sub-reason `counter_missing`, `counter_gap` or `counter_reset`; the `reason` token itself is unchanged.

Reason codes of the battery allocation records (`reason` of a quarter, several codes are comma separated; a field with a reason is `null`, never 0):

- `unknown_flow`: the closed quarter was never metered while this run was active.
- `catchup_window_exceeded`: the refresh loop stalled for more than four quarters; the quarter lies beyond the catch-up window and was not booked in the purchase-value inventory. When the meter still holds the quarter, the register keeps its metered charge and grid share (`grid_charge_kwh`, `pv_charge_kwh`); discharge, export and SoC stay `null`.
- `soc_unverified`: the measured SoC was not yet valid after a restart, so the quarter was not booked in the inventory. The register keeps the metered charge of the quarter while the meter holds it (discharge stays `null`); a booked record is never replaced by this recovery, so a second run changes nothing.
- `not_fed`: the purchase-value store refused the quarter (already booked).
- `no_meter_coverage`: the meter saw nothing of the quarter, so the charge is unknown.
- `unknown_grid_share`: the charge is known but its grid share is not.
- `unknown_soc_start` / `unknown_soc_end`: no SoC is known at the start / end boundary of the quarter, so `loss_dc_kwh` is `null` (never 0). The boundary SoC is the first sample within 2 minutes after the boundary; without one, the nearest sample on either side within 5 minutes (`_ALLOC_SOC_NEAREST_BOUND`) is used; otherwise the code is written. The legacy `unknown_soc` is no longer written; older stored records keep it.
- `legacy_record`: diagnostics only, never written to a record. The stored entry has no usable `reason` and carries neither a `schema` nor a `loss_dc_kwh` key (a record written by an older version). A stored non-empty `reason` always wins over this label.
- `unspecified`: diagnostics only, never written to a record. A current-format entry (it has a `schema` or a `loss_dc_kwh` key) without any reason code. The writer guard makes this unreachable, so a count here is a regression signal.
- `reason_missing`: written by the record guard when a quarter with an unknown loss reaches the store with an empty `reason`. It should not occur; it marks a writer path that lost its reason.
- `idle_noise`: the battery moved at most `BATTERY_IDLE_QUARTER_NOISE_KWH` (0.03 kWh, charge plus discharge) in the quarter, so an unknown export is recorded as 0 instead of unknown. The measured figures stay in the record. Record only, no option.
- `counter_pending`: the quarter was estimated from the cumulative battery energy counters, but the counter samples do not yet reach the quarter end (the counter lags). The direction carries this reason and no value. A later backfill completes it once the counter catches up, within the latest 4 closed quarters.
- `counter_unavailable`: the direction has no usable counter, or it was still `counter_pending` after those 4 quarters. It carries this reason and no value, never 0. A `counter_unavailable` quarter is retried like a pending one while it is within those 4 quarters: a later sample can still complete it. Older ones are left as they are.

Counter fill: a quarter whose meter coverage was lost (for example around a restart) can be estimated from the two cumulative inverter energy counters (battery total charge and discharge). Such a record has `source` `counter_delta` (`meter` when the meter supplied the flow) and the estimate in `counter_battery_charge_kwh` and `counter_battery_discharge_kwh` (each `null` with a reason when it cannot be estimated, never both a value and a reason). The counters only have about 0.1 kWh resolution, so this fill is an estimate, not a measurement. The counters are read only: no inverter write, and the register stays record only. It feeds no plan, decision or steering, and the fill does not feed the purchase value. Example with invented numbers: a quarter with `counter_battery_charge_kwh` 0.3, `counter_battery_discharge_kwh` 0.1 and `source` `counter_delta`. The evidence `quarter_history` row of that quarter has `raw_battery_source`: `meter` when the raw fields come from the meter, `counter_delta` when only the counter estimate exists (the counter fields are then set and the raw fields stay `null`), `null` when neither is known. That row shows what was known at close and is not rewritten by the backfill. The discharge coverage uses the counter figure as reference when the `quarter_history` row has no raw discharge, see `discharge_energy_reference_kwh` above.

Each record also carries `soc_source`: `boundary` (both SoC values are boundary samples), `nearest` (at least one is the nearest sample within 5 minutes, so the loss figure is noisier) or `null` (a SoC is unknown). A `quarter_history` SoC is not a source: it is read in the same refresh flow as the runner sample and gives no independent sample. Record only.

A reason-only record (all four register fields `null`) never replaces a quarter that already has register figures; a real record replaces a reason-only one.


Rows are schema 2. Two stored row fields feed the blocks below: `hindsight_cost_eur` (the theoretical cost of the day) and `fault_causes` (execution cost in EUR per fault cause: `not_commanded`, `not_executed`, `discharged_instead`, `hold_leak`, `external_installation`). Rows sealed before schema 2 carry `null` (or an empty `fault_causes`) with a reason in `reasons`; they are never read as 0. A row sealed before the regret split existed (`fault_causes` empty with reason `split_unavailable`) gets its causes afterwards, and the reason is dropped, once the split is stored; while the split is unavailable the row stays unchanged.

A quarter that overlaps a restart, install, update or reload of the integration (from the setup stamp of `last_reload_reason` to the end of an open restart-gate recovery) is tagged `external_installation: true` in `quarter_history` and `execution`. Its execution EUR is counted under the cause `external_installation` instead of its execution-gap code, so it is not mixed into the other causes. The key is absent from `fault_causes` on a day without such a quarter (never a fabricated 0). Record-only: nothing steers on it and no register is written.

The flagged hold-leak quarters behind `ems_shadow.plan_execution.hold_leak.days` (and the `hold_leak` cost above) are kept in their own small store, so the leak evidence survives a restart; the newest 7 days are kept. It is record-only: nothing steers on it and no register is written.

`finance_days.utilisation` holds the 7 and 30 day utilisation of the perfect-foresight optimum, `(plain_self_consumption_cost_eur - actual_net_cost_eur) / (plain_self_consumption_cost_eur - hindsight_cost_eur)` summed over the window (sum/sum) per regime (`netting_2026` and `post_netting_2027`, never mixed): `{"7d": {regime: cell}, "30d": {...}}`, each cell with `numerator_eur`, `denominator_eur`, `ratio` (`null` with `reason` `denominator_too_small` below 0.05 EUR), `days`, `days_end_inventory_unequal` and `end_soc_basis` (`minimum_equal`). The 2026 netting ratio is not comparable with 2027. The decision rows carry `utilisation_ratio`, `utilisation_numerator_eur` and `utilisation_denominator_eur` (schema 2; older rows read `null`). See `docs/ems-ng/UTILISATION_FIELDS.md`.

`finance_days.six_figures` holds six separated figures for the scopes `day`, `month` and `year` (today's local date, calendar month and year, up to it; empty with a reason such as `no sealed day yet` until a day of that period is sealed, for example on 1-1), `yesterday` (the real previous calendar day, empty when it is not sealed), `last_month` and `last_year` (the real previous calendar month and year of the local date) and `lifetime` (every sealed day); every period follows the local date, never the newest sealed day; a scope without a sealed day is `{value: null, reason}`, never 0. Each scope is per tariff regime under `by_regime` (never one mixed sum). Every figure is `{value, unit, basis, reason, days_used}`; `value` is `null` (never 0) with a `reason` naming the missing input when no day can give it. The figures are `bill_saving_eur` (`cash_saving_eur`), `wear_cost_eur` (`wear_eur`, a cost as a positive number), `net_return_eur` (`cash_saving_eur - wear_eur`), `solar_benefit_eur` (`cost_no_solar_no_battery_eur - cost_without_battery_eur`), `battery_benefit_eur` (`net_result_eur`, net of wear, including the stored-energy change) and `ems_extra_eur` (`plain_self_consumption_cost_eur - actual_net_cost_eur`). Two informational figures follow: `feed_in_revenue_eur` (`export_revenue_eur`, the metered export revenue of the sealed day; `null` with a reason on rows sealed without it, and `null` for a day that was not fully priced) and `battery_loss_eur` (`conversion_loss_eur + battery_standby_eur + wear_eur`, `basis: informational`). The loss figure lists its components under `components`, each tagged `inside_cash` (`conversion_loss_eur`, `battery_standby_eur`: already inside `cash_saving_eur`) or `outside_cash` (`wear_eur`: subtracted from it), and `partial` is `true` when a component is missing on any day (a missing component is never counted as 0). The loss figure overlaps `bill_saving_eur` and is never subtracted from it again: net return = bill saving - wear (+ stored). `stored_value_eur` is reported next to them and never inside `net_return_eur`. The same values are published as flat attributes of the sensor `net_return_after_wear`: `<scope>_<figure>` (for example `month_solar_benefit_eur`), a `<scope>_<figure>_reason` when the value is `null`, for the loss figure also `<scope>_battery_loss_eur_partial`, `<scope>_battery_loss_eur_basis` and one `<scope>_<component>_<inside_cash|outside_cash>` value per component (for example `month_wear_eur_outside_cash`), and `six_figures_regime` (the regime of the first scope that holds a sealed day, kept for compatibility). The unprefixed `<scope>_<figure>` keys of every scope come from that scope's own regime, published as `<scope>_regime`: the regime that holds the days of the period (`last_year` stays on `netting_2026` after 1-1), and for `lifetime` the latest regime with a sealed day (`<scope>_regime` is `null` for a scope without a sealed day). Every scope also publishes each regime its period covers as `<scope>_<regime>_<figure>` (with `<scope>_<regime>_<figure>_reason` when empty, for example `last_year_netting_2026_net_return_eur`) and lists them sorted in `<scope>_regimes`; regimes are never summed into one total. The running day is not sealed yet. `today_<figure>` carries a provisional value (`today_kind` = `provisional`, `today_incomplete_minutes` = the incomplete minutes of the running day) for `bill_saving_eur`, `wear_cost_eur` and `net_return_eur`, taken read-only from the running-day net return, only when `net_today` exists, its reset is the local date, there is a SoC source, at most 30 minutes are incomplete and the running day has its own regime (`today_regime`, for example `post_netting_2027` on 1-1 while the sealed periods are still `netting_2026`; the regimes are never summed). `net_return_eur` is the cash result after wear, without the stored-energy revaluation. Otherwise, and for every other figure, `today_<figure>` is `null` with a `today_<figure>_reason` (`not_sealed_yet` in `cells`; never a guess). A provisional value never enters month, year, last_month, last_year or lifetime. The `today` rows of `cells` then carry `incomplete_minutes`. The attribute `cells` lists one flat row per scope and figure (plus the running day) as `{scope, figure, value, source, kind, reason_code}`: `source` is `day report` (`day`, `yesterday`), `stored period` (the other sealed scopes) or `sensor` (`today`); `kind` is `realised`, `theoretical` (a theoretical regime, none today) or `provisional` (`today`); `reason_code` is `null` with a value, else `not_sealed_yet`, `no_sealed_day`, `no_value`, `unmapped` or `missing_input:<figure>`. Read-only display: nothing feeds back into the plan. Each scope also publishes `<scope>_<figure>_days_used` (the number of sealed days that figure summed; `null` when the figure has no value), `<scope>_days_total` (the sealed days of the scope's own regime block) and, once, `lifetime_first_day` (the first sealed day with data, not the install date; `null` with `lifetime_first_day_reason` when lifetime is empty). A figure with fewer `_days_used` than `_days_total` is a partial sum.

`finance_days.return_levels` puts three levels of the same day side by side, for the scopes `day`, `last_7_days` and `month`:

- THEORETICAL: the hindsight optimum with perfect prices and forecasts (`hindsight_cost_eur`).
- ACHIEVABLE: `planned_net_cost_eur`, the issued plan costed on the actual load and PV (the regret `issued` step), not on the plan-time forecast.
- REALISED: the measured settled day (`actual_net_cost_eur`).

Savings are always measured against `plain_self_consumption_cost_eur`. Each scope holds these fields:

| Field | Meaning |
| --- | --- |
| `theoretical_cost_eur`, `achievable_cost_eur`, `realised_cost_eur` | Summed cost of that level over the scope's days. |
| `theoretical_saving_eur`, `achievable_saving_eur`, `realised_saving_eur` | Baseline minus that cost, summed over the days that have both. |
| `saving_vs_no_battery_eur`, `saving_vs_plain_self_consumption_eur` | Two separate savings over the same days: the stored `cash_saving_eur` (against no battery, a cash saving on the house load) and the sealed ledger saving against plain self-consumption (a return): per sealed ledger day `total_eur` (else `realized_eur`) minus `self_consumption_total_eur`, summed over the scope's dates that carry that baseline (`ems/insight/self_consumption_saving.py`, one definition). A cash level is never subtracted from a return. `null` (never 0) when no day qualifies. |
| `evaluation_saving_eur` | The finance-day-row figure of the same scope (`plain_self_consumption_cost_eur` minus `actual_net_cost_eur`), kept next to the headline; the two can differ (see `savings_reconciliation`). |
| `saving_days_used`, `saving_days_excluded` | Dates summed in `saving_vs_plain_self_consumption_eur`, and the excluded days as `{date, reasons}` (for example `self_consumption_total_eur missing` or `no sealed ledger day`). `saving_vs_no_battery_eur` still sums the days that have `cash_saving_eur`. |
| `plan_gap_eur` | Realised minus achievable cost: what execution lost against the issued plan. |
| `baseline` | Baseline id of the scope savings: `plain_self_consumption`. |
| `level` | Savings level of `realised_saving_eur`: `realised_incl_stored_value`. |
| `wear_included` | `true`: wear is inside the scope savings. |
| `stored_value_included` | `true`: stored-energy value is inside the scope savings. |
| `days` | Sealed days in the scope. |
| `complete_days` | Days with all three costs and the baseline. |
| `reason` | What is missing, or `null` when nothing is. |

`last_7_days` is a 7 CALENDAR date window ending at the newest sealed day: a date without a row is a gap and is not counted. A figure that no day can give is `null`, never 0. `last_7_days` covers only the days of the regime of the newest sealed day (it names it in `regime` and counts the other-regime days of the window in `excluded_other_regime_days`), so days of two tariff regimes are never summed (for example the days before and after 1-1-2027). `last_7_days_by_regime` has one such scope per regime present in the window; their `days` add up to the sealed days of the window.

Each scope also has `window`: the first and last date counted, as `YYYY-MM-DD/YYYY-MM-DD` (`null` without days).

The `insight.valuation_basis` block names the valuation behind each financial figure: `figures` maps a figure to `stored_value_rate` (realised accounting, authoritative for realised figures) or `inventory_average_cost` (shadow purchase value, display only). It also has the booleans `inventory_in_realised_sum` and `valuations_added_together` (always false) and `conversion_loss_counted_once` and `wear_counted_once` (true). It holds ids and booleans only.

The top-level `savings_definitions` block lists every savings figure of the sensors and of `finance_days` in `figures`, each with `level` (one of `realised_cash`, `realised_incl_stored_value`, `after_wear`, also listed in `levels`), `days`, `window` and `value`. It reads the existing readers and computes nothing new; see [Economics](economics.md).

`finance_days.correction_overlay` lists the days the correction overlay changes: `overlaid_days` (sorted ISO dates), `entries` (number of corrected or withdrawn fields), `reasons` (why the private overlay file is empty or partly skipped) and `learner_trace` (per day the overlaid fields the learners would read; with `learning_skip_infeasible_plan_days` off they still read the raw rows, with it on they read the overlay). `six_figures`, `return_levels` and the performance windows read each day through the overlay; a withdrawn value never counts and the raw rows stay unchanged. Record and diagnostics only: nothing steers the battery.

The top-level `savings_reconciliation` block makes a gap between the sensor `savings_vs_self_consumption` and `finance_days.return_levels.*.realised_saving_eur` measurable per date. `rows` has one entry per date present in both sources: `ledger_saving_eur` (sealed ledger day `total_eur` minus `self_consumption_total_eur`), `evaluation_saving_eur` (`plain_self_consumption_cost_eur` minus `actual_net_cost_eur`), `difference_eur` and a `reason` when a figure is missing (the figure is then `null`, never 0). Each row also carries the stored term figures of both days, each `null` (never 0) when missing: `ledger_stored_value_rate_eur_kwh`, `ledger_soc_start_kwh`, `ledger_soc_end_kwh`, `ledger_soc_adjust_eur`, `evaluation_stored_value_rate_eur_kwh`, `evaluation_soc_start_kwh`, `evaluation_soc_end_kwh`, `evaluation_stored_value_eur`, `load_basis_offset_eur` and `day_path_gap_eur`, plus `stored_value_rate_diff_eur_kwh` and `soc_end_diff_kwh` (ledger minus evaluation, `null` when either side is missing). Each row also has `terms` (`ledger_soc_adjust_eur`, `load_basis_offset_eur` and `baseline_soc_value_eur`, the ledger `self_consumption_total_eur` minus `self_consumption_realized_eur`), `explained_eur` (the stored-term sum of all three, `null` when any is missing, never 0) and `unexplained_eur` (`difference_eur` minus `explained_eur`, `null` when either is missing); the totals `common_total_explained_eur` and `common_total_unexplained_eur` sum only days where all three terms exist. `baseline_soc_value_eur` is a hypothesis for part of the remainder, awaiting confirmation on live data; it is not stated as the cause. They name no cause. Each row also has `components` (`ledger` and `evaluation`, the stored cash fields of both days copied as stored, `null` and named in `components.missing` with reason `not_stored` when absent; `components.diff` with `wear_eur`, `stored_value_vs_soc_adjust_eur` and `baseline_total_vs_plain_cost_eur`, ledger minus evaluation, `null` when a side is missing). `only_in_ledger` and `only_in_evaluation` list dates present in one source only. `common_days`, `common_total_ledger_eur`, `common_total_evaluation_eur` and `common_total_difference_eur` sum only the dates where both savings exist. `ledger_headline` and `evaluation_headline` hold the figure each path reports today (`value_eur`, `days`, `window`; the evaluation one is `last_7_days`). The sensor `savings_vs_self_consumption` itself uses the shared saving function over the sealed ledger days (its attributes `days_used`, `date_from`, `date_to`, `excluded_count`, `dates`, `excluded_dates`, `window`), so it equals `ledger_headline`, also published as its attribute `ledger_basis_saving_eur`. `headline_gap_split` divides the gap between the two headlines into `common_days_difference_eur` (the `common_total_difference_eur` again), `ledger_only_eur` (ledger saving over `only_in_ledger`) and `evaluation_only_eur` (evaluation saving over `only_in_evaluation`), next to `headline_gap_eur` (`ledger_headline.value_eur` minus `evaluation_headline.value_eur`) and `headline_gap_residual_eur` = `headline_gap_eur` - `common_days_difference_eur` - `ledger_only_eur` + `evaluation_only_eur`. A part is `null` (never 0) when a date in its set lacks a figure, with the dates named in `reason`; the residual is `null` unless the gap and all three parts are numbers, and is non-zero when a headline covers other days than the rows. `windows.ledger`, `windows.last_7_days` and `windows.month` each hold `window` and `dates` (sorted ISO dates; `[]` when nothing counts): ledger dates with a stored `self_consumption_total_eur`, and finance dates inside the window bounds, so the 7-day list may include other-regime days that the headline excludes. These keys are a reading instrument and name no cause. Each row also has an informational `bridge` from stored figures only, in this order: `cash_minus_wear_plus_stored_eur` = `cash_saving_eur - wear_eur + stored_value_eur` (evaluation day), then `cash_to_ledger_remainder_eur` = `ledger_saving_eur` minus that figure (negative: the ledger saving is below the evaluation-side figure), then `ledger_to_evaluation_difference_eur` (= `difference_eur`, ledger minus evaluation) with the `unexplained_eur` left after the existing terms. `bridge.inputs` also echoes the ledger day's own `wear_eur` and `soc_adjust_eur` for reading only; they are not used in the remainder. A missing input gives `None` (never 0) and `bridge.reasons` names it. `common_total_cash_to_ledger_remainder_eur` sums only days with every bridge input. The bridge is a reading instrument: the baseline SoC term stays a hypothesis and no cause is claimed. It only subtracts stored figures and never raises. A `ledger_rows` entry compares the ledger net total with the sum of the sealed finance rows: `status` is `ok` or `mismatch` (difference above EUR 0.01, or a ledger day without row, named in `missing_rows_for_days`), with `difference_eur`. A ledger day without a sealed row is backfilled from the ledger with `data_source: ledger_backfill`, listed in `backfilled_days`; it is not a measured day.

The `savings_reconciliation` block also carries a daily runtime check: once per day after the seal pass the coordinator compares the `savings_vs_self_consumption` sensor figure with the sum of the finance-day row savings (`plain_self_consumption_cost_eur` minus `actual_net_cost_eur`) over exactly the days the sensor sums. `status` is `ok` (difference within EUR 0.01 over the day set), `mismatch` (above it) or `unavailable` (no sensor value, no day, or a day without a row figure). `runtime` holds `sensor_eur`, `rows_eur`, `difference_eur`, `dates`, `days`, `tolerance_eur`, `reason`, `checked_on`, `excluded_dates` and `excluded_count`; it is `null` until the first check. Days without a usable row figure are left out of the comparison: the block repeats them as `excluded_dates` (ISO dates, ascending, uncapped) and `excluded_count` (`[]` / 0 without a check or without excluded days). `status_reason` says why: the runtime `reason`, else `runtime_check_not_run` (no check stored yet), `no_finance_day_rows` (the day rows were not available) or `check_failed:<ExceptionType>` (the check raised; type name only); `null` when `status` is `ok`. The result is refreshed once per day, so a day sealed later in the same day shows in the figures only at the next check. Display only; no control path reads it.

`finance_days.baseline_meter_basis_by_day` maps each sealed day to the meter basis of its no-battery baseline: `p1` (the P1 meter) for days sealed after the change, `null` for earlier days.

`finance_days.import_energy_check` is a measurement and names no cause. For each of the last 7 sealed days it lists `row_import_kwh` (the finance row `import_kwh`), `p1_counter_delta_kwh` (the P1 import counter, hourly statistics), `difference_kwh` (row minus counter), `ev_kwh` (the row's EV energy, only as a number), the quarter counts `quarters_total`, `quarters_sampled` and `quarters_below_coverage` (quarters without a P1 integral) and `largest_gap_quarter_index` (position only, the quarter where the P1 integral and the sample mean differ most, with `largest_gap_quarter_kwh`). A missing value is `null` with a reason (`p1_counter_reason`, `row_import_reason`, `difference_reason`, `quarters_reason`), never 0. Each day also has `independent_check` (`true` only when at least one quarter was sampled and at least one quarter has a P1 integral, so the difference is a cross-check; otherwise `false`, because the row import is then derived from the P1 counter), `independent_check_reason` (`no_quarter_history`, `no_sampled_quarters`, `no_p1_integral`, or `null` when independent) and `difference_minus_ev_kwh` (`difference_kwh` minus `ev_kwh`, `null` when either is missing, never 0). The EV figure sits next to the difference only as a number: none of these keys states or implies a cause. The export side comes from the same counter read: `p1_export_delta_kwh` (the P1 export counter), `row_export_kwh` (the finance row `export_kwh`) and `export_difference_kwh` (row minus counter), with `export_reason` when one is missing (`no_row_value`, `no_sensor`, `statistics_gap`, `counter_reset`, `no_counter` or `counter_read_failed`), `null` and never 0. Record-only (shadow). It holds no entity ids or addresses.

`finance_days.quarter_history_vs_day_row` (record-only, nothing stored changes) puts two export figures of a sealed day side by side, per day of the last 7: `row_export_kwh` (the finance row `export_kwh`; the authoritative day export, it is what the day is sealed with) and `quarter_export_kwh` (the sum over the `quarter_history` quarters of the negative part of `grid_net_kwh`). `quarters_covered` is the number of quarters that have a `grid_net_kwh`, `basis` names their source (`p1_integral`, `sample_mean` or `p1_integral+sample_mean`) and `difference_kwh` is row minus quarters. The two differ because a quarter holding both import and export nets out to one figure, because quarters without a grid figure add nothing, and because a `sample_mean` quarter is an approximate mean of instant samples. With P1 integrals the quarter sum is therefore at or below the row export. A missing value is `null` with a reason (`quarters_reason`, `row_export_reason`), never 0.

Each finance day row also stores the P1 counter deltas read once at sealing, as record-only columns `p1_import_delta_kwh` and `p1_export_delta_kwh` (row schema 3; a row sealed earlier has `null`, nothing is back-filled). The read goes through the recorder executor. A counter that could not be read is `null` with a reason in the row's `reasons` (`no_sensor`, `statistics_gap`, `counter_reset`, `no_counter` or `counter_read_failed`), never 0. The columns are in no sum, cost, saving or plan.

**EV charging is inside the EMS day import.** The row `import_kwh` is the sum of the measured grid import of the quarters (the grid meter, behind which the EV charger sits); the EV energy is not subtracted. `ev_kwh` is a separate, informational figure and a subset of the import, not an addition to it. A difference between `row_import_kwh` and the P1 counter on an EV day therefore does not come from EV charging being left out of the row. Test: `test_ev_energy_is_inside_the_ems_day_import`.

A sealed day whose quarters had a gap has `import_kwh` `null` (reason `no_input`); the one-shot statistics repair then fills it from hourly statistics, or, when the statistics have a gap too, replaces `no_input` by the statistics reason (for example `statistics_gap`) and marks the row repaired. A row repaired before this reason existed (marker set, `no_input` still on the flow) is picked up once more: the repair then writes only the reason (the statistics reason, or `cause_unknown` when the statistics name none), never a value.


`finance_days.month_figures` shows the two month figures next to each other for the current month: `insight_net_month_eur` (the running-month net return of the insight snapshot, with `insight_days_covered`, the days that have flows) and `aggregate_net_result_eur` (the sum of the stored day rows' `net_result_eur`, with `aggregate_days_with_value` of `aggregate_days_total` days), plus `difference_eur` (aggregate minus insight). `field_days` gives the number of days that contributed to `actual`, `without_battery` and `net_result`, so a mixed day set is visible. `definitions` has one fixed sentence per figure. The two figures use different definitions and day sets: do not compare them without the day sets. A missing side is `null` with a reason (`insight_reason`, `aggregate_reason`, `difference_reason`), never 0. When both figures exist and differ, `difference_reason` is also filled: a day-count mismatch names both counts (`insight_days_covered` and `aggregate_days_with_value`), unknown day counts say the day sets are not comparable, and equal day sets give "stored-value revaluation and gap correction (not split further)"; no split is computed. It stays `null` on an exact zero difference. `ledger_days_without_row` lists the days of the month that the net-return ledger holds but that have no finance day row, each as `{date, net_result_eur}` (the ledger day total); it is an empty list when every ledger day has a row, and `difference_reason` then names those days with their amounts. The ledger backfill normally writes such a day as a row with `data_source = ledger_backfill` and `reasons.row = ledger_backfill` (ledger values only, never overwriting an existing sealed row); a day listed here is one the backfill has not (yet) written. Read-only: no value is changed. `finance_days.cash_saving_reproduction` rebuilds the stored `cash_saving_eur` of each of the last 7 closed days from the quarter history and the documented bridge (`cost_without_battery_eur` minus the realised cash cost summed from the quarters plus `load_basis_offset_eur`) and shows `reproduced_cash_saving_eur`, `stored_cash_saving_eur`, `difference_eur` (stored minus reproduced), the inputs, `quarters_used` of `quarters_expected`, and the day's `ev_kwh` as an informational field only. A missing quarter figure, price or stored input gives `null` with a `reason`, never 0. The quarter net figure nets simultaneous import and export and may be a sample mean, so a difference is reported, not explained. To show which term carries a gap, each day also has `quarters_by_net_source` (`p1_integral`, `sample_mean`, `unknown`: used quarters and their cost) and `price_estimated_quarters` (both `null` on a day without a strict figure); `gap_quarters` and `netting_quarters` are always `null` with a `*_reason` because the quarter rows carry no gap marker and no import/export split. When quarters lack a net or a price the strict figure stays `null`, but `quarters_missing_net`, `quarters_missing_price`, `partial_quarter_cash_cost_eur` and `partial_quarters_used` show the partial sum over the usable quarters; it never fills `reproduced_cash_saving_eur` or `difference_eur`. Read-only.

`finance_days.planned_cost_by_day` lists per sealed day `planned_net_cost_eur`, `planned_cost_reason` (`null` when the day has a value, otherwise the stored reason, for example `regret_not_stored`, `no_issued_plan` or an exception type name such as `RuntimeError`; `unrecorded` when the row holds none) and `issued_plan` (`state`: `present`, `no_quarters`, `no_plans_section`, `no_evidence_day` or `evidence_store_unavailable`, the number of `quarters` with a planned battery value, `quarters_expected` (the quarters of the local day: 96, 92 or 100 on a clock-change day) and `quarters_missing` (expected minus present, never below 0; both `null` whenever `quarters` is `null`)). Each entry also has `issued_filled_quarters` and `issued_coverage` (read from the stored regret; `null` unless the option `regret_gap_tolerant_issued` was on when the day closed). With that report-only option on (off by default) a day with enough stored quarters (`regret_issued_min_coverage`, default 0.8, range 0.5-1.0; missing quarters are held at 0 kWh) gets a computed split and a planned cost; below the minimum the reason is `issued_coverage_below_min`. Each entry also has `missing_input` (`null` for a day with a value; otherwise `regret_record_absent`, `issued_step_failed`, `split_not_computed`, `window_mismatch`, `row_not_completed` or `unknown`, named only from what is stored: a regret whose issued step has a value but a row that stayed null reads `row_not_completed`; `unknown` only when the store read fails or no rule matches), `issued_failure_reason` (the stored failure reason of the issued step, otherwise `null`) and, when the repair pass kept one, `previous_reason`. With `regret_gap_tolerant_issued` on, each startup redoes the day close of the last 7 sealed days whose reason is `no_input`, `no_issued_plan` or `issued_coverage_below_min`, one day after another in the background (it also re-stores that day's price coverage, evaluation, attribution, findings and decision row, each replaced in place); a computed cost is stored (never 0) and the first reason stays in the row's `reasons.planned_net_cost_eur_previous`. With the option off nothing runs. `finance_days.planned_cost_reason_counts` counts the days per reason (`has_value` for days with a value). The diagnosis changes no stored figure.

`finance_days.recurring_faults` flags execution fault causes that come back:

| Field | Meaning |
| --- | --- |
| `window_days` | Length of the calendar window (7). |
| `min_days` | Days a cause must be seen to be flagged (2). |
| `days_in_window` | Sealed days in the window. |
| `days_unknown` | Days whose causes are unknown (no causes stored, with a reason); they count as unknown, never as 0. |
| `causes` | One entry per cause seen, with `cause`, `days_with_cause`, `total_eur`, `mean_eur_per_day`, `annualised_eur` and `flagged`. |
| `reason` | Why there are no causes, or `null`. |

`annualised_eur` is the mean EUR per day with the cause times 365: an extrapolation of the window, not a measured yearly figure. A cause is `flagged` when seen on at least 2 days; no EUR threshold applies to the flag.

The cause `unclassified` is an unattributed remainder, not a diagnosed fault: per day it is `missed_execution_eur` minus the sum of that day's stored fault causes, counted only when above 0 and only when the day's `missed_execution_eur` is known. It is listed, flagged and annualised like the other causes and can also appear in the `recurring_cause` value of `performance_windows`. `reason` is `null` whenever `causes` is not empty. The `unclassified` entry also carries `reason_codes`, a dict of code to number of days (non-zero counts only, summing to `days_with_cause`) that says why each day is unclassified: `fault_causes_unavailable` (no stored fault causes and a recorded reason for that), `no_cause_recorded` (no stored fault causes and no reason), `partly_attributed` (stored fault causes that explain less than `missed_execution_eur`) or `charge_while_plan_hold` (replaces `no_cause_recorded` and `partly_attributed` when the stored evidence of that day shows at least one quarter whose latest plan action was `hold` and in which the battery measurably charged, at least 0.25 kWh; it means that match, not a proven cause, because the charge may have been a native or manual action; days without stored evidence keep their code, and `fault_causes_unavailable` keeps priority). The `unclassified` entry also carries `gap_code_counts` when the stored execution section of its remainder days holds per-quarter gap codes: a map of code (`hold_leak`, `discharged_instead`, `not_commanded`, `not_executed`) to the number of quarters, summed over those days; it counts quarters, not EUR, and does not explain the EUR remainder; it is absent when no day has stored codes or the evidence is pruned. The entries of the known causes have no `reason_codes` or `gap_code_counts`. Measurement only: nothing is stored or planned from it.

The `regret_attribution` block shows where the daily regret euros went, for the last 7 closed days. `days` holds one entry per day with `date`, `regret_eur`, `forecast_load_eur`, `forecast_pv_eur`, `price_eur`, `non_executable_eur`, `execution_eur`, `model_eur`, `unknown_eur`, `unknown_share`, `status` (`computed` or `unavailable`) and `reason`. A category that is not computed (for example `non_executable` without a signal) and every figure of an unavailable day is `null`, never 0. `unknown_share` is `unknown_eur` over `regret_eur`. Without an evidence store or without data, `days` is empty and `regret_attribution.reason` says why.

`finance_days.recurring_faults.fix_register` and `finance_days.recurring_faults.unmapped_gaps` link a fix to a fault cause (signal only). `fix_register` has one entry per hand-maintained register entry (`fix_id`, `version`, `cause`, `start_day`); the register ships empty, so the list is empty by default. Each entry shows `before` and `after` (`days_with_cause` of `days_known` in the 14 days before and from the start day), a `verdict` (`reduced`, `unchanged`, `increased` or `insufficient_days` when either side has fewer than 7 known days) and `return`: `true` when the same cause is seen on at least 2 of the first 7 days after the fix (`null` without a verdict). A day has the cause when a stored fault cause is above 0 or a mapped dispatch gap was recorded (`charge_not_started`, `start_refused`, `export_not_armed`, `quarter_not_opened` map to `not_commanded`; `early_stop` maps to `not_executed`). Every other gap kind is counted in `unmapped_gaps` and never becomes a cause. Existing keys are unchanged; nothing is planned from this.

The `pv.pv_site_shadow` block (shadow only: it feeds no plan, decision or inverter write and never changes the live PV series) shows the forecast per Solcast site for today. `site_split_per_roof` is `yes` when at least two sites have known azimuths at least 60 degrees apart (circular difference), `no` when all known azimuths are within 60 degrees, and `unknown` when fewer than two azimuths are known. `sites` has one entry per site with `site_id`, `azimuth`, `tilt`, `capacity_kw` and `day_parts` (`morning`, `midday`, `afternoon`, each with `kwh` and `share`, the site's share of that day part over all sites; `share` is `null` when the day part total is 0). `status` is `ok`, or `unavailable` with a `reason` when a per-site read failed or no sites are known (the block never raises). `note` repeats that it is shadow only. No per-site correction is learned: only the all-site actual exists.

The `pv.pv_cloud_shadow` block (shadow only: it feeds no plan, decision or inverter write, adds no option, entity or stored data, and never changes the live PV series or the `ArrayCorrection` state) learns a bounded actual/forecast ratio per day class (`clear` or `cloudy`, from the same classifier as the offline error report) and day part (`morning`, `midday`, `afternoon`), with the same 0.5-1.5 bounds and alpha as the live correction. It is rebuilt on demand from the stored PV snapshots and outcomes; days of class `unknown` never update a ratio. `classes` holds per class and day part `status`, `days` and `ratio`; a cell with fewer than 5 days reports `status: insufficient_days` and no `ratio`. `yesterday` shows per day part `live_kwh` (the stored issued series, before the live corrections), `actual_kwh`, `live_error_kwh` and, when the cell has enough days (learned from earlier days only), `ratio`, `would_be_kwh` and `would_be_error_kwh`. `yesterday` is `null` when the last closed day is older. `status` is `ok` or `unavailable` (with `reason`; the block never raises).

The stored plan-input records (evidence store section `plan_inputs`, schema `v` 2; not part of the diagnostics payload) hold one record per plan run with `v`, `t`, `trigger`, `start` (UTC start of step 0, the current quarter), `columns`, `steps`, `step_h`, `soc0_kwh`, `wear_eur_per_dc_kwh`, `hurdle_eur_kwh`, `hold_threshold_eur_kwh`, `min_charge_net_benefit_eur`, `export_margin_eur_kwh`, `temperature_reason`, `temperature_source` and `rows`. Each row has 10 columns in the order of `columns`: `load`, `pv`, `import`, `export`, `charge`, `discharge`, `soc` (the first 7 are the v1 layout), then `market_price` (published market price of that quarter; `null` when unknown), `price_estimated` (1 when the price is a local forecast, 0 when published, `null` when unknown) and `temperature_c` (forecast outdoor temperature; `null` when unavailable, with `temperature_reason` `no_weather`, `no_selection` or `length_mismatch`). A v1 record has 7-column rows and no `start`; readers treat the three new columns as unknown there. Unknown or non-finite numbers are `null`, never 0.


The `quarter_history` row of the evidence store (one per closed quarter) also carries the negative-price fields, always present and `null` when unknown: `export_price_eur_kwh` and `market_price_eur_kwh` (from the priced quarters, looked up by quarter start), `grid_net_kwh` (the P1 quarter integral, import minus export kWh, when the P1 coverage is sufficient, else `measured_grid_kw * 0.25`), `grid_net_source` (`p1_integral` or `sample_mean`), `grid_net_sample_mean_kwh` (always the old equal-weight mean of instant samples, `measured_grid_kw * 0.25`) and `grid_net_samples` (its sample count); the negative-price report reads `grid_net_sample_mean_kwh`, not the P1 integral. Diagnostics only (shadow). Import is positive, export negative. A `no_plan` row (a quarter with samples but no plan) also carries `grid_net_kwh` with `grid_net_source` `p1_integral` when the quarter had accepted P1 coverage, else both stay `null` (never 0, and no sample mean without a trace); `no_trace` rows keep `null`. The import check (`finance_days.import_energy_check`) reads the stored quarters as a list or a dict. `price_estimated` (1 local forecast, 0 published; taken from the plan-input archive record that covered the quarter) and `price_estimated_reason` (`no_plan_input_record`, `plan_input_v1` or `no_flag` when the flag is unknown; a `null` is never read as published). Rows stored before this change lack the keys and read as unknown. The row also carries three more diagnostics-only keys: `dispatch_path` (`quarter` when the quarter path decided, `fallback` when the run-level fallback ran), `dispatch_fallback_reason` (`no_quarter`, `no_progress`, `no_live_kw` or `no_decision` on the fallback, otherwise `null`) and `direction_gate_on_planned_export` (`true` when the fallback's direction gate zeroed a quarter that planned an export, `false` when a plan row exists and it did not, `null` when unknown). A refused or skipped refresh of the open quarter row is already reported with its `refused_reason` in `open_row_refresh`. Older rows lack these keys and read as unknown.


`quarter_history` also carries `field_notes` and `window_totals` (diagnostics only, nothing stored changes). `field_notes.planned_battery_kwh` says the value is rolling: the first plan row of the plan in force at that quarter, so it must not be summed as one plan, and its basis is AC (the measured value is DC). `window_totals` sums the rows that hold both values: `quarters`, `planned_sum_kwh`, `measured_sum_kwh`, `quarters_without_value` (rows skipped for a missing value) and `planned_sum_not_a_plan`, which is always `true` (the planned sum adds rolling first rows, so it is never a plan total, whatever the battery capacity) together with `planned_sum_basis` `rolling_first_rows`. Compare planned and measured per quarter instead. Empty or no-store gives zero sums.

The `quarter_history` row also carries `first_planned_action`, `plan_solve_count`, `lp_row_action` and `lp_row_kwh` (diagnostics only): the action of the first plan solve recorded for the quarter, the number of solves recorded for it, and the action and AC battery energy of the last LP row solved for it. While an admitted target is prepared or running for the quarter (execution state `prepared` or `running`, intent `grid_charge` or `net_export`, an executable admitted row starting at the quarter start), `planned_action` and `planned_battery_kwh` are that admitted target (signed: charge positive, export negative) instead of the LP row a late replan re-solved; the LP row is then only in `lp_row_action` and `lp_row_kwh`. Without an admitted target (idle, armed, stopping, or no executable row for the quarter) `planned_action` stays the action of the last solve and `lp_row_action` and `lp_row_kwh` equal that same LP row. A replan inside the quarter shows as a different first action or a count above 1. All four are `null` when the quarter has no plan record (including the rows kept without a plan, and rows stored before these fields existed). Because hold-leak evidence, the hold adjustment and the planned-versus-measured sums read `planned_action` and `planned_battery_kwh`, they follow the admitted target for such a quarter.

The same row also carries four diagnostics-only fields for the dispatch of the quarter, `null` when unknown: `grid_export_target_kwh` and `battery_kwh` (the planned executable row's meter export target and battery energy), `dispatch_limit_reason` (the `DISPATCH_LIMIT_*` value that last bounded the setpoint in the quarter, `null` when no clamp applied) and `dispatch_pre_clamp_kw` (the calculated setpoint before that clamp). They change no setpoint and no write. Rows stored before this change lack the keys and read as unknown.

`ems_runtime_store.forecast_archive` summarises that plan-input archive (HA storage only, never in git): `retention_days`, `max_records_per_day`, `max_bytes_per_day` (the per-day byte budget: the oldest records of a day are dropped first, the newest is always kept, and a single record over the budget is refused and counted in `refused_over_budget`), `days`, `records`, `approx_bytes`, `oldest`, `newest`, `schema_counts` (records per schema `v`, for example `{"1": 3, "2": 12}`; v1 and v2 records are both kept across restarts and upgrades), `price_estimated_quarters`, `price_published_quarters`, `price_unknown_quarters` (v1 rows), `temperature_known_quarters` and `temperature_missing_quarters` (both of the newest record). The one series is `latest_quarters`: at most 96 rows `{start, price, market, estimated, temperature_c}` of the newest record. Without an evidence store the block is `{"reason": ...}`.

`regret_attribution.recurring` flags categories that come back, over the last 7 calendar days ending at the newest day:

| Field | Meaning |
| --- | --- |
| `window_days` | Length of the calendar window (7). |
| `min_days` | Days a category must be seen to be flagged (2). |
| `days_in_window` | Days with a stored attribution in the window. |
| `days_unknown` | Days with an unavailable attribution or an `unknown` share above 50%; they count as unknown, never as 0. |
| `categories` | One entry per category with a positive amount: `category`, `days_with_category`, `total_eur`, `mean_eur_per_day`, `annualised_eur` and `flagged`. |
| `reason` | Why there are no categories, or `null`. |

Only `forecast_load`, `forecast_pv`, `price`, `non_executable` and `execution` can be flagged; `model` and `unknown` are reported but never flagged. `annualised_eur` is an extrapolation of the window mean times 365, not a measured yearly figure.

The `wear_cost` block explains its value. Besides `value`, `source` (`derived`, `floor` or
`fallback`), `inputs`, `warranty_basis`, `formula` and `time_bound` it has:
`base_value` (the wear basis value, equal to `wear_basis_eur_per_dc_kwh`; `null` without a derived value),
`marginal_factor` (clamp of `cpy_est` over expected life cycles / `calendar_life_years`, between
`marginal_wear_floor` and 1), `cpy_est` (equivalent full cycles per year over the rolling window,
blended with a prior of 1 cycle per day while fewer than 14 days exist: 365 with no data),
`days_of_data`, `evidence_breakdown` (counts only: `window_days`, `counted_days`, `below_min_step_quarters` for days under 72 measured step quarters, `no_step_data`, `min_step_quarters`, `dropped_on_restore`; null without a window), `calendar_life_years` and `calendar_life_years_source`, `marginal_wear_floor` and
`marginal_wear_floor_source`, `expected_life_cycles`, `capacity_kwh` (with `capacity_source`),
`value_per_kwh_throughput` (`value` / 2), `cost_per_full_cycle` (`value` x `capacity_kwh`),
`average_eur_per_dc_kwh` (the average wear before the marginal factor),
`floor_from_option` (`true` when a stored throughput cost above 0 exists),
`floor_eur_per_ac_kwh`, `floor_eur_per_dc_kwh` and `floor_binding` (`true` when the floor
is the value), `soh_percent` (estimate: learned capacity, a median of learned swings, over nominal capacity; `null` without a learned value), `wear_eur_per_dc_kwh_at_nominal_capacity` (the same wear at nominal capacity, display only; `null` when nominal capacity is unknown or the wear is the fallback), `nominal_floor_binding`, and `warranty_terms`. `warranty_terms` has `warranty_years`,
`guaranteed_throughput_cycles`, `end_of_warranty_capacity_percent`, `residual_value_percent`
and `product_family`, each with `value`, `source` and `status` (`confirmed` or
`assumption`). A cycle count set in the options shows source `user option` and status
`assumption`. `parameter_provenance.wear` also has `investment_basis`
(`full_installation_upper_bound`): the default investment (11,000 gross, 9,750 net) is the
battery installation only, without the hybrid boiler. The label value is kept for
compatibility; it does not mean the whole installation.

`wear_cost` names its units: `unit` (`eur_per_kwh_discharged_dc`, the unit of `value`),
`eur_per_dc_kwh_discharged` (equal to `value`), `eur_per_kwh_throughput` (the same wear per
kWh of throughput, as in `parameter_provenance.wear`), `eur_per_equivalent_full_cycle` (`value` x `inputs.used_capacity_kwh`: the cost of one full cycle of the used capacity, `null` when the wear value or the used capacity is unknown; it equals net investment / warranty cycles only with marginal factor 1 and residual 0; display only; `eur_per_equivalent_full_cycle_note` states that it assumes an equal charge and discharge split), `throughput_unit` and
`throughput_factor` (2: throughput value = discharge value / 2). `wear_cost.inputs` shows
`nominal_capacity_kwh` (the option), `learned_capacity_kwh` (`null` when not learned),
`used_capacity_kwh` (the one the wear uses) and `capacity_range_frac` (`[0.7, 1.05]`: the
learned capacity is used only inside this fraction of the nominal one). `wear_cost.trade_hurdle`
has `effective_hurdle_eur_per_kwh`, `binding_margin` (`none`, `wear`, `trade_gain` or
`grid_charge_margin`) and its `inputs` (minimum trade gain, usable kWh, grid charge margin,
wear, charge efficiency); its fields are `null` when the battery spec cannot be built.

The `wear_cost.time_bound` block shows whether the warranty is time-bound. The warranty
ends at the throughput limit or after the warranty years (10), whichever comes first. The
block has `efc_per_year_rolling` (annualised equivalent full cycles: DC throughput /
(2 x nominal capacity), over days with at least 72 measured quarters), `efc_definition`,
`time_bound_efc_per_year` (the sourced warranty cycles, 3110, over the 10 warranty years,
about 311; not the expected-life option), `ratio` (rolling over limit),
`days_of_data` and `below_time_bound`. The flag is true only with at least 30 counted days
and a rolling value below the limit; then time ends the warranty first and the wear per kWh
may be overstated. Unknown values are `null`. This is display only: the wear value never
changes. The throughput comes from SoC steps, so it is a proxy.

The same block also carries `lifetime_throughput_kwh` and `lifetime_days_observed` (totals
since the first start; days that roll out of the 90-day window are folded into a persisted
counter once, so the total does not drop), and the expected life: `expected_life_years` (the
smaller of the warranty years and the expected-life cycles, the technical life option, over
the rolling cycles per year), `expected_life_binding_limit` (`time` or `throughput`) and
`expected_life_status` (`ok`, `insufficient_data` under 30 counted days, or `no_limit`). The
years are `null` unless the status is `ok`. This is display only.

The `wear_cost.calendar_ageing` block models ageing that does not depend on cycles. Its keys
are `expected_remaining_years` (the smaller of the warranty years and the warranty cycles over
the rolling cycles per year, where the warranty cycles are the sourced 3110, not the
expected-life option; `null` under 30 counted days), `binding_limit` (`time` or
`throughput`), `calendar_eur_per_day` (net investment x (1 - residual value) x calendar share
/ (warranty years x 365)), `calendar_share`, `source` and `status` (`confirmed` or `aanname`;
the share is an assumption, so `aanname`). This is display only: the calendar cost never
enters the wear value per kWh or the LP.

The `wear_cost.wear_derivation_chain` block lists every figure behind the applied wear (EUR per
DC kWh discharged) with one source each. Every field is `{value, source, confirmed}`. `source` is
`option` (explicit option value), `default` (code default), `learned` (estimated from measured
data) or `derived` (computed from other fields of the block). `confirmed` is `true` only for
`option` values; `default` and `derived` are `confirmed: false` unless every input is confirmed;
`learned` is always `false`. The block is display only: it does not change the applied wear, the
plan or any option. The 17 fields:

- `battery_investment_eur`, `battery_subsidy_eur`: `option` or `default`.
- `residual_value_percent`: `option` or `default`.
- `net_investment_eur`: `derived`; before the residual share, which is applied inside the average.
- `learned_capacity_kwh`: `learned`, always `confirmed: false` (an estimate, not a fact).
- `usable_fraction`: `derived`; used capacity over learned capacity.
- `used_capacity_kwh`: `derived`; the capacity window the wear uses.
- `expected_life_cycles`: `option` or `default` only.
- `wear_basis`: `current`, `marginal` or `throughput_bound`; `option` or `default`.
- `average_eur_per_dc_kwh`: `derived`; net investment x (1 - residual) / (cycles x capacity).
- `marginal_factor`: `derived`; `null` for the bases `marginal` and `throughput_bound`.
- `marginal_factor_binding`: `floor`, `calendar`, `cycles` or `not_applicable`
  (`not_applicable` for the bases `marginal` and `throughput_bound`, which ignore the calendar factor).
- `wear_basis_eur_per_dc_kwh`: `derived`; for basis `current` it is `average_eur_per_dc_kwh` x `marginal_factor`.
- `capacity_raise_factor`: `learned`; `null` when there is no raise.
- `floor_eur_per_dc_kwh`: the stored throughput-cost option converted to DC (`option`; `null` without one).
- `floor_binding`: `derived`; `true` when the floor is the applied value.
- `applied_eur_per_dc_kwh`: `derived`; `max(floor, wear_basis_eur_per_dc_kwh x capacity_raise_factor)`.

The `wear_cost.wear_rate_audit` block checks the wear rate behind the finance figures. It has
`applied_now` (equal to `wear_cost.value`), `sealed_days` and `evaluation_days` (each a list of
`{date, rate}` for at most the newest 31 days; `rate` is `null` when a day stores none, never 0)
and `mismatch_days` (days where both rates exist and differ by more than 1e-6).
`applied_now_mismatch_days` lists the sealed days whose stored rate differs by more than 1e-6
from `average` x `marginal_factor` of that day's own stored `wear_inputs`, and
`applied_now_mismatch` is `true` when there is any. The live `applied_now` moves continuously, so a
sealed day is never compared with it. `reference_unknown_days` lists the sealed days without usable
stored inputs (no `wear_inputs`, or no numeric average or factor); they are never a mismatch.
`sealed_cpy_unknown_days` lists the sealed days whose stored inputs say the cycles-per-year
estimate was unknown. An
unreadable source gives an empty list and a `reason`. This is display only.

## Is PV curtailment planned?

The `price` block holds a `curtailment` block next to `tariff_gate`. It says whether the
last plan was allowed to curtail PV at negative feed-in prices, and why. Under `ems_lp`
steering curtailment is always off, whatever the PV-switch flag says, with the reason
`no_executable_curtail_path`: no PV-off command is written, so a planned curtail could not
be executed. The plan avoids negative-price export by charging the battery and shifting
load instead. A PV-off claim left over from an earlier version is still released.
Before
the first plan has run, both values are `null`.

| Key | Meaning |
|---|---|
| `allowed` | `true` when the plan may curtail PV, otherwise `false`. |
| `reason` | `allowed`, `pv_curtail_not_supported` (the option is off) or `no_executable_curtail_path` (steering is `ems_lp`). |

## Would an export limit have applied?

The `price` block holds an `export_limit_shadow` block next to `curtailment`. It is evidence
only: nothing is written to the inverter. Each planned quarter the EMS checks whether a limit
on grid export would have applied: the export value is negative (supplier export costs
included), there is a PV surplus and the battery cannot absorb it. The counters are for the
current day and reset on a day change; re-planning the same quarter does not count it twice.
Before the first plan the verdict values are `null` and the counters are 0.

| Key | Meaning |
|---|---|
| `would_apply` | `true` when a limit would apply in the current quarter, otherwise `false`. |
| `reason` | `negative_export_value_battery_full`, `export_value_not_negative`, `battery_can_absorb`, `no_surplus` or `unknown_input`. |
| `day` | The local date (`YYYY-MM-DD`) the counters belong to. |
| `quarters` | Number of quarters of that day that would have been limited. |
| `kwh` | Estimated PV surplus (kWh) in those quarters, the export a limit would have avoided. |
| `eur` | Estimated EUR avoided: that surplus times the negative export value. |

---

## What is the entry block?

The `entry` block lists the config entry `version` and `minor_version` and its current
`options` and `data`, as stored. It lets a verifier see the current values (for example
the investment amounts, `max_export_kw` or the grid-charging switches) before it submits
an options step, so it cannot wipe a value by submitting blind. Credentials, e-mail
addresses and coordinates are redacted: such a key keeps its name, but its value reads
`**REDACTED**`. The migration backup is never included. Entity ids are shown as
configured.

The option `control_horizon_minutes` is retired (config entry minor version 2.13): nothing
reads it, the command duration is fixed at 20 minutes. A stored value is not deleted but
moved to `options._retired_options.control_horizon_minutes`, so it shows there in this
block and no longer at the top level.

The top-level `options` block lists the effective value of every option key: the entry
`data` merged with the entry `options`, where an option wins over data with the same key.
A verifier can read it without knowing the precedence. It is also present when the entry is
not loaded. Credentials, e-mail addresses and coordinates are redacted (the key keeps its
name, the value reads `**REDACTED**`), the migration backup is never included, and entity
ids stay readable. `entry.options` and `entry.data` are unchanged.

---

## Which floor does the reserve use? (`emergency_reserve` floor fields)

The `emergency_reserve` block reports the configured minimum, the inverter's own cutoff and the binding value separately. The floor never comes from the cutoff: it is the manual minimum with the reserve off, never below the fixed 10 % protection (`OWNER_PROTECTION_FLOOR_PERCENT`), and exactly that protection with the reserve on.

- `manual_min_soc_stored_percent`: the stored EMS option `battery_min_soc_percent` (the manual minimum). The resolved floor lives in the plan block as `resolved_floor_percent`.
- `inverter_cutoff_percent`: kept for compatibility; the percent read back from the inverter's discharge-cutoff number or sensor entity, or null when it cannot be read. With the managed backup reserve this is the EMS's own written backup reserve, not the owner's physical discharge cutoff. Use `backup_reserve_readback_percent`.
- `backup_reserve_readback_percent`: the same value as `inverter_cutoff_percent` (one read feeds both), named for what it is: the backup-reserve read-back. The owner's physical 10 % battery protection is a different setting and is not shown here; the EMS never changes it.
- `inverter_cutoff_entity_class`: `number`, `sensor` or null. Never an entity id.
- `binding`: which value sets `protection_floor_percent`: `configured_min` or `hard_minimum`.
- `floor_source`: `configured_minimum` when the option binds; `hard_minimum` when the fixed protection binds; `default` when the cutoff could not be read. `inverter_register` is no longer reported: the cutoff is only shown in `inverter_cutoff_percent`, never used as a floor (with the managed backup reserve it is the EMS's own write).
- `floor_confirmed`: true when the cutoff was readable.

With c the configured minimum and H the fixed 10 % protection (the cutoff is not an input):

| Reserve | Cutoff | Binding | `floor_source` | Confirmed | Percent |
|---|---|---|---|---|---|
| off | unreadable | `configured_min` | `default` | false | max(c, H) |
| off | readable, H above c | `hard_minimum` | `hard_minimum` | true | H |
| off | readable, H at most c | `configured_min` | `configured_minimum` | true | c |
| on | unreadable | `hard_minimum` | `default` | false | H |
| on | readable | `hard_minimum` | `hard_minimum` | true | H |

With the reserve on, the configured minimum does not feed the floor, so `configured_min` can only bind with the reserve off. Raised or not raised gives the same binding and source.

## Which decision was executed? (`battery_plan` block)

The `battery_plan` block carries no battery advice: it has no action, requested power or
published power. `quarter_decision` is the one decision of the current quarter, and
`executed_decision_key` (`quarter_decision`) names that diagnostics key. The block keeps
the reserve, the model, the state, the forecast and the usable energy under `published`.
The decision view (`quarter_decision`, and the `decision` attribute of the planned power
and decision explanation sensors) also carries `effective_hold`: `hold_by_reserve` when
`hold_reason` is `hold_not_executable` and the fresh register read-back of the backup
reserve (percent) is at or above the battery SoC (percent), else `null`. It only labels
what the reserve already does; `action` is unchanged and nothing is written.
`effective_hold` is `charge_tail_running` instead when `hold_reason` is
`hold_not_executable` and the battery still charges (at least 0.1 kW): the previous
charge dispatch has not yet timed out (dead-man timer). This takes precedence over
`hold_by_reserve`, is display only, and changes no action, dispatch or stop.
In that case the view also carries `display_action` (`hold`) and `display_reason`
(`hold_by_reserve`), display only; they are absent otherwise, and `action` and `reason`
stay the frozen decision's values.
The `reserve_pct`
attribute of the LP plan series sensor shows the floor the plan and the writer use
(`write_floor_percent`), not the policy target.

`quarter_plan_mismatch` sits next to `quarter_decision` and flags a disagreement for the
running quarter: `mismatch` is `true` when the published plan row with the same `start` has
action `export` or `discharge` while the frozen decision is `self_consume` or `hold`.
It carries `plan_action`, `decision_action` and a `reason`: `decision_refusal` (the decision
has a refusal), `decision_hold` (it has a `hold_reason`), `unknown` (any other mismatch) or
`no_plan_row` (no plan row matches the decision start, or the publication log is absent).
It is read-only; nothing is executed or written differently.

`battery_plan.forecast.today` carries three different "today" house-load totals, each
under its own name, so they cannot be mistaken for tomorrow's or for each other:

| Key | Definition |
|---|---|
| `baseline_total_kwh` (same value as `total_kwh`; `total_source: baseline_forecast`) | The unadapted full-day baseline the plan is built on. |
| `adapted_total_kwh` | The baseline adjusted by what was measured so far (the legacy forecast, `forecast.today_total_kwh`). |
| `sensor.alpha_ems_expected_house_load_today` | Measured so far plus the plan remainder (see the entity docs); not part of this block. |

`day` is the date of the forecast the block describes. These keys are reporting only:
the plan's inputs and decisions do not change.

## Which learners are in use? (`learning.learners` block)

`learning.learners` lists every learner with the same three fields, so you can
see at a glance whether a value is learned, a remembered last-trusted value or
the default:

| Field | Meaning |
|---|---|
| `source` | `learned`, `last_trusted` or `default`. An override or configured value counts as `default`: it is not learned. |
| `confidence` | The learner's confidence (0 to 1), or `null` when unknown. |
| `last_trusted_age_days` | Days since the last-trusted value was proven, or `null` when the learner has no last-trusted value in use. |

Learners: `battery_round_trip`, `battery_capacity`, `emergency_reserve_normal`,
`heat_pump_cop` and `forecast_sigma`. Only `battery_round_trip` has a
last-trusted value today. Missing learner state gives `null`/`default`, never an
error. The battery entry reuses the resolution behind `battery_efficiency.resolved`.

## Is the floor hold armed? (`backup_reserve` guard block)

There is one guard block, `backup_reserve`. It names the active guard (`reserve_guard`: `inverter` or `ems_fallback`), the reason (`reserve_guard_reason`) and the read-back state (`readback_pct`, `mismatch`). The separate `emergency_reserve.floor_hold` and `emergency_reserve.enforcement` blocks no longer exist. When the guard is `ems_fallback`, the own 0 kW floor hold is the guard, and three keys in the same block show it, so a missing or blocked hold can be told from a healthy one:

**Lifetime write counter of register 0x0850 (`backup_reserve` block).** Every successful managed write of the backup reserve register (0x0850) is counted in a small per-entry store, so the flash wear can be watched (#5656). The block carries four additive fields: `lifetime_writes_total` (integer, all successful writes since the first one, survives a restart), `writes_per_day_30d` (number, writes per day over the 30 days ending today, today included: the sum of the per-day counts of those 30 days divided by 30; a day without writes counts as 0 and days older than 30 are ignored) and `lifetime_warning` (boolean, `true` when `lifetime_writes_total` is above 6000 or `writes_per_day_30d` is above 20; exactly 6000 and exactly 20 are not a warning). One WARNING is written to the log when a threshold is crossed (not on every cycle); there is no Home Assistant notification. The counter never writes to the inverter and a failure to count never blocks a write. The hourly check reads `lifetime_warning`. `writes_total` is the ledger count of managed writes since the writer existed, restored from its own store; `lifetime_writes_total` is the separate flash-wear count since `lifetime_counting_since` (ISO day, `null` before the first counted day). When no lifetime document existed, the counter is seeded once from the ledger total, so the two normally agree after the first start with this counter; `writes_per_day_30d` counts real days only and is not affected by the seed.

- `fallback_hold_armed`: true while a floor hold is recorded.
- `fallback_hold_last_write_at`: ISO time the armed hold was last written, or `null`.
- `fallback_hold_last_reason`: result of the last enforcement attempt (for example `written` or a block reason), or `null`.

Where the action words intentionally differ (display and diagnostics only, nothing is planned, executed or written differently; #5172): (1) `quarter_history.planned_action` is the label stored when the quarter was planned. A hold that the plan view models as self-consumption keeps `hold` next to a non-zero `planned_battery_kwh` until the option `planned_action_follows_model` is on (see below), so `hold` with a planned discharge is by design, not a missing export. (2) `quarter_decision.action` is the decision frozen for the running quarter; a hold that was not executed is displayed as `self_consume` with the reason `hold_not_executed_no_benefit` (the hold is worth nothing) or, when the write gate refused a worthy hold because the daily write budget is spent (`hold_last_slot_reserved` or `hold_budget_spent`), `hold_not_executed_write_budget`, and `quarter_plan_mismatch` names a remaining difference with the plan row. (3) `economic_action` shows what is executing now: while an owned command really runs (non-zero power) it shows that action, for example `discharge`, even when the plan row of the quarter says `self_consume`; otherwise it follows the plan row. (4) In the skip report `estimated_loss_eur` is the benefit estimate in four decimals; it is `null` with `estimated_loss_reason` (`benefit_unknown` or `benefit_not_positive`) when no positive benefit is known, never a rounded-down 0.

Option `planned_action_follows_model` (default off): a hold quarter that is modelled as self-consumption is stored in `quarter_history` with `planned_action` `self_consume` instead of `hold`, so the label matches `planned_battery_kwh`. Off, the row keeps `hold` next to the modelled discharge. Readers of the label (`raw_command_flag`, `execution_gap`, `hold_leak_kwh`, `hold_adjustment`) then no longer treat a modelled hold as a hold. `negative_prices` and `practice_evidence` are unchanged: they read the stored label and follow it.

`practice_evidence`: a closed `discharge` or `export` quarter with a measured discharge of at least 0.1 kWh counts as `planned_discharge_executed` when it reaches 50 % of the planned discharge energy (`ratio`, `min_ratio`); without a planned kWh only the 0.1 kWh floor applies. Below 50 % it is a `planned_discharge_partial` event with `planned_kwh`, `measured_kwh`, `ratio` and `shortfall_kwh` (planned minus measured, kWh). A planned discharge with a measured discharge of zero or a measured charge is also `planned_discharge_partial`, with `ratio` 0 and the full planned kWh as `shortfall_kwh` (D-0558); a discharge between 0 and 0.1 kWh is not recorded. Both kinds are in `counts_today` and `last_by_kind`; events are capped at 50, newest kept. Diagnostics only, no plan change. `discharge_blocks` adds one line per block of consecutive planned `discharge`/`export` quarters (from the 24 h plan-execution ring, newest 8): `day` (local date of the first quarter), `start`, `end`, `quarters`, `planned_kwh`, `executed_kwh`, `shortfall_kwh`, `ratio`, `passed` (ratio at least 0.5), `partial_quarters` (quarters booked as `planned_discharge_partial`) and `shortfall_eur_indicative` (shortfall per quarter times the export price `export_price_eur_kwh` of the matching `quarter_history` row; indicative, not a ledger figure). A quarter without a known export price makes it `null` with `price_basis` `export_price_unknown`. The other keys are unchanged.

## Why is a hold quarter modelled instead of written? (`hold_execution` block)

`hold_execution.quarters` lists only the hold quarters that were really written. `hold_execution.current` explains the running quarter: `quarter_start` (ISO UTC), `decision` (for example `write_hold` or `model_self_consume`) and `reason` (for example `not_owned` or `no_readback`). It is `null` when there is no hold record or the record belongs to another quarter.

## Is a hold between two charges written? (`execution.hold_between_charges` block)

`execution.hold_between_charges.option` is the state of the option `financial_hold_between_charges` (default on). `execution.hold_between_charges.slot_protection` is the state of `financial_hold_slot_protection` (default on): while it is on, the held SoC is not written between two charges (`held_applies` stays false and `written_floor` stays the remembered floor); the same key is in `current`. `execution.hold_between_charges.current` is `null` unless the last reserve step kept a raise through a later charge. Otherwise it shows, side by side: `remembered_floor` (the old behaviour, the level kept because another charge follows), `held_floor` (the new behaviour, floor of the SoC capped at the actual SoC), `held_applies` (true when the option is on, the hold window lasts at least two quarters and the SoC floor is above the remembered level), `written_floor` (the level that went on to the normal gates: budget, last slot and value gate, which can still refuse the write) and `at` (ISO time of that step). `execution.hold_between_charges.keep_adjacent_hold` is the state of the option `financial_keep_adjacent_hold` (default off): while it is on, a raise is kept through one non-hold plan quarter when the plan holds again within the next quarter, so no `financial_end` is written; record only, no extra key in `current`. The separate option `financial_cap_reserve_at_soc` (default on) re-clamps a financial reserve level to the live SoC read at the moment of the register write (no diagnostics key; it only lowers a level that sits above floor(SoC)).

## Did the plan exceed what the battery can carry out? (`planned_vs_feasible` block)

Read only: the block steers nothing and writes no register. It compares today's planned battery energy per quarter with the power ceiling the planner applies at the quarter's start SoC (`min(configured, learned)`, with the charge margin). `available` is `false` (all counters zero) when there is no plan trace yet. `day` is the local day. `quarters_observed` counts today's quarters; `quarters_above_ceiling` counts those where the plan exceeded the ceiling. `planned_kwh_above_ceiling` is the planned total of those quarters capped per direction from the SoC path (the window-energy helper; consecutive same-direction quarters form a segment capped from its start SoC) and `planned_kwh_above_ceiling_raw` is the plain sum; `ceiling_kwh_of_those` and `excess_kwh` are the per-quarter totals of those quarters, `measured_kwh` is the measured battery energy of all observed quarters, and `hold_leak_kwh` is the hold-quarter leak (same rule as `plan_execution`, with over-limit battery energy excluded on the integrated basis) and `hold_leak_kwh_excluded` is the over-limit energy kept out of it. `quarters` lists each such quarter with `slot_start`, `direction`, `planned_kwh`, `ceiling_kwh`, `excess_kwh` and `measured_kwh`.

`quarters_above_ceiling` counts the rows above the ceiling of two sets: today's closed quarters and the rows of the currently published plan (read at each row's expected start SoC from the plan's own trajectory). `published_rows_checked` is the number of published rows of today that were checked and are not yet a closed quarter. With the option `planner_cap_rows_on_achievable_power` on, the published plan has no row above its band, so the published rows add 0.

The `achievable_power` block shows the raw learned charge table. The LP gets a conservative version of it: made non-increasing from low to high SoC (a band never exceeds a learned value at a lower SoC), clamped to the scalar charge limit, and a lone row starting at 0 % is extended to the next band so it stays active. A higher learned limit at high SoC is therefore not used by the planner.

`hold_skips` passes through the day's skipped holds from the `backup_reserve` block: `total` and `by_reason` (counts of every reason present, for example `hold_budget_spent`, `hold_last_slot_reserved`, `hold_below_min_benefit`, `hold_too_short`, `hold_benefit_unknown`; complete for the day) and `last` (the last 10 entries with `reason`, `window_until`, `estimated_loss_eur` and `estimated_loss_reason`; earlier entries are only in the counts). After the day roll the skips are empty. `basis` is `estimate`: the EUR figures are the writer's estimates, not measured cash. With the option `financial_raise_min_benefit_floor` on (default off), `hold_below_min_benefit` also covers a raise with a known benefit below EUR 0.10 that does not protect a planned charge; such a skip writes no register and uses no plan slot.

`backup_reserve.unprotected_valuable_hold` (always present) reports `active`, `hold_value_eur`, `reason`, `since` and `valuable_windows`. It is `active` when a still current hold (its `window_until` lies after the moment of the diagnostics) worth at least EUR 0.10 was refused for lack of a write slot, that is with reason `hold_budget_spent`, `hold_last_slot_reserved` or `pending_daily_cap`; the value of an entry is its estimated loss scaled by the remaining share of its window (from the moment the refusal was noted to `window_until`), so it shrinks as the window runs out and the EUR 0.10 minimum applies to that remaining value; an entry written by an earlier version without a note time keeps its full loss. With several, the largest remaining value supplies `hold_value_eur` and `reason`; values are never summed, and `valuable_windows` counts the distinct window ends among them (entries sharing one end are one window, not separate amounts). `pending_interval` (a short wait for a write that will happen) and the deliberate skips `hold_below_min_benefit`, `hold_too_short` and `hold_benefit_unknown` never make it active. `since` is the moment the refusal was first seen, `null` when that moment is unknown. When nothing is active the field is `false` and `hold_value_eur`, `since` and `valuable_windows` stay `null`/`null`/0, also after the day roll and after a restart; `reason` is then `readback_covers_hold` or `window_value_unknown` (below) and `null` otherwise. `hold_value_eur` is only filled while the block is active: a valued window below EUR 0.10 keeps it inactive with `hold_value_eur` `null`, and its value stays visible on the `unprotected_holds` entry. A hold refused for lack of a write slot always takes the plan benefit of that window itself, never an older stored hold benefit. When that plan benefit is not available the entry has `estimated_loss_reason` `benefit_unknown`, and while nothing reaches EUR 0.10 the block is inactive with `reason` `window_value_unknown` (a current window of unknown value); a known benefit of 0 or less (`benefit_not_positive`) is not unknown. A covering read-back does not hide `window_value_unknown`. Display only: it steers nothing and raises no notification. When a fresh register read-back (never the intended target) already holds the battery, that is at or above `floor(SoC)`, the block stays inactive with `reason` `readback_covers_hold` (and `hold_value_eur` and `since` null): the hold is physically protected. A stale or absent read-back changes nothing, and the entry stays visible in `financial_write_summary.unprotected_holds`.

`financial_charge_slots_reserved` is the size of the charge reserve (the constant number of daily financial slots kept back while a charge lies ahead), not the current state. Four keys show the state the writer uses right now: `financial_charge_ahead` (a charge lies ahead), `financial_protects_charge` (the raise protects that charge), `last_slot_released_no_night_charge` (true only when option `release_last_slot_without_night_charge` changed the last-slot verdict this cycle, next to `hold_last_slot_reserved` and `hold_budget_spent`; false with the option off or absent, and without a writer), and `financial_plan_slots` (the effective daily financial slots: the budget minus the restore slot, minus the charge reserve only when a charge lies ahead and the raise does not protect it). Record only: no write, plan or gate changes. Without a writer the block shows `false`, `false`, `false` and the full budget minus the restore slot. `slot_protection` mirrors the option `financial_hold_slot_protection` and `day_hold_planned` is true while a day-long hold (at least 4 quarters, plan benefit at least EUR 0.10) is planned; both true: the last plan slot is kept for that hold and a raise that is only worthy because it protects a charge is refused on it (re-set every cycle).

## Could the writer carry out the planned holds? (`write_feasibility` block)

Shadow only: the block steers nothing and writes no register; the plan, the daily budgets and every write stay as they are. After each plan evaluation the integration replays the gate of the backup reserve writer over the plan's hold windows from now to the next local midnight: the 16-write financial budget minus the slot kept back for a restore (and for a charge ahead that the hold does not protect), the last slot only for a worthy hold (including the "Hold value counts" option), the minimum benefit, the minimum of two quarters and the 15-minute spacing of writes. A hold that the raise already in place carries needs no write and uses no budget slot, so it is feasible and not counted in `writes_needed`, also when the budget is spent: it starts before the end of that raise, no value discharge lies between, and its level (the remembered level while another charge follows before the next value discharge, then the SoC cap and the writer's hysteresis rule) needs no write. The SoC at the hold start is the planned one (start energy of the plan step and the battery capacity), so it stays an estimate; an unknown SoC, capacity or level counts as a write. An accepted write becomes the raised level for the later holds of the replay. All limits are read from the writer, none is copied. Keys: `available` (`false` with all counters zero before the first evaluation or without a plan), `holds_planned`, `writes_needed` (holds that fit), `writes_used_today` (financial raise writes already made), `feasible` (`true` when every planned hold fits), `infeasible_total`, `infeasible_by_reason` (`hold_budget_spent`, `hold_last_slot_reserved`, `hold_below_min_benefit`, `hold_too_short`, `hold_benefit_unknown`, `hold_interval_blocked`; a hold whose benefit is unknown (no plan benefit and no holding figure) is not feasible, as the writer fails closed on it) and `infeasible` (per hold: `start_ts`, a UTC epoch in seconds, `reason`, `lost_value_eur` and `estimate_basis`) and `lost_value_eur_total` (the holds share one energy budget: the planned SoC now minus the current emergency reserve, never below 0; the infeasible holds are taken in start order and each claims the energy at risk that is still left, at its own value per kWh, so one kWh is never counted twice; without a known reserve it is the plain sum of the non-null `lost_value_eur` figures; `0.0` without infeasible holds). `lost_value_eur` is a rough per-hold estimate of the value lost when that hold is not written: the energy the battery would cover for the house during the hold (limited by the planned SoC above the floor: the higher of the lowest SoC of the plan and the current emergency reserve, so no energy below the reserve counts; without a known reserve, when the feature is off, no decision exists yet or an outage is confirmed, the lowest SoC of the plan is the floor) times the spread between the price of the next planned value discharge (after the discharge efficiency) and the price during the hold, never below 0; `null` when the plan rows lack the SoC, the house load, a price or a later value discharge. `estimate_basis` names the method (`plan_rows_import_price_spread_shared_budget_v2`). It is a spread estimate, not the plan objective, and it differs from `hold_skips` in the `backup_reserve` block, which lists live skips with the plan-wide benefit. Nothing steers on it. The plan carries one overall benefit and hold value, so every window is judged with those two figures. The block is in memory only and resets on restart.

Key `lp_constraint` is the record of the optional write-budget pre-pass (option "Write budget in plan", `write_budget_constraint`, off by default): `enabled` (the option), `solves` (1 when the first plan stands, 2 when a second solve ran; never more; `0` before the first plan), `cost_without` (the objective of the first plan in EUR) and `cost_with` (the objective of the second solve in EUR, `null` while the option is off or no second solve ran). With the option off the plan is unchanged and `solves` is 1. A second plan is only used when it leaves fewer infeasible holds; otherwise the first plan stays, and `cost_with` still shows what the second solve cost. The pre-pass only forbids holds: no reserve floor, inverter cutoff or register is touched.

Key `hold_gate_benefit_shadow` (read only) shows what the hold gate would judge if a zero plan benefit yielded to a greater holding value: `available`, `plan_benefit_eur`, `holding_value_eur`, `chosen_eur` and `would_change_outcome` (true when the choice lands on the other side of the 0.02 EUR hurdle). It only changes the gate decision when the option `hold_value_worthy` is on (off by default).
Key `lp_shadow` measures the constrained plan while the option is off; the plan in use is never changed. It is `null` when the option is on, when no shadow run happened in the last planner run, and before the first plan. The shadow run only happens when the replay finds holds the write budget cannot carry out; otherwise it shows `solves` 1, `forbidden_hold_quarters` 0, the `without` figures and `null` for the `with` figures and the difference. Fields: `solves` (1 or 2), `forbidden_hold_quarters` (hold quarters forbidden in the second solve; `null` when the check of the first plan failed), `cost_without` and `cost_with` (objective in EUR of the first and the second plan), `cost_difference` (`cost_with` minus `cost_without`), `cost_without_excl_penalty`, `cost_with_excl_penalty` and `cost_difference_excl_penalty` (the same figures minus the comfort-slack penalty, with `penalty_without` and `penalty_with` the penalty of each plan; the raw `cost_*` figures include that penalty, which is the comfort slack in degrees times 1000, so the excl figures are the readable euro cost; each is `null` when the plan has no usable penalty), `energy_without` and `energy_with` (planned `charge_kwh` and `discharge_kwh` of each plan). A failed or timed-out second solve leaves `cost_with`, `cost_difference` and `energy_with` at `null`; a second plan that does not reduce the unwritable holds is still shown. The objective difference is not the saving: the first plan assumes holds that the writer will not carry out, so its cost is too low and the difference mixes that gap with the real cost of the constraint. Only the hold constraint is measured; the discharge margin of the option is not applied.

Key `evening_hold_probe` (option "Evening hold probe", `evening_hold_probe`, off by default) is `null` while the option is off and before the first plan. With the option on it holds numbers only: `solves` (4), `envelope_already_off` (`true` when the baseline already has no charge-ceiling envelope, for example in recovery, so that variant equals the baseline), `terminal_slope_available` (`false` without a terminal value; that variant then equals the baseline), `baseline` and `variants` (`envelope_off`, `hold_threshold_zero`, `terminal_constant`, `combined`). Each has `plan_cost_eur`, `cost_difference_eur` (against the baseline), `evening_hold_kwh` (largest SoC above the reserve held after the last discharge quarter, until the next charge quarter; 0 without such a hold) and `end_soc_kwh`. A variant whose solve failed is `null`. Nothing is applied to the plan.

Key `planner_variant_shadow` (option "Planner variants", `planner_variant_shadow`, off by default) is `null` while the option is off and before the first plan. With the option on it holds `pricing_basis` (the flat-price basis of the euro estimate) and `variants`, one entry per registered variant with `status` (`ok`, `skipped` or `error`; a variant that raised or timed out is `error`), `solve_s`, `euro` (the estimated difference against the plan in use, a flat-price estimate, `null` on error), `quarters_differing` and `differing_quarters` (at most 96 rows of step, plan net kWh, variant net kWh). Numbers only; nothing is applied to the plan. Variant `margin_0_02` (minimum trade gain 0.02 EUR per kWh of usable capacity instead of the live per-run gain) adds `min_trade_gain_per_kwh`, `min_trade_gain_per_run_eur`, `live_min_trade_gain_per_run_eur`, `binding_margin` (the binding margin of the grid-charge hurdle) and `charge_quarters_gained` / `charge_quarters_lost` against the plan in use; its `euro` comes from the LP objective, after losses and wear. Variants `season_margin_winter` and `season_margin_summer` both run every time: they re-solve with the live scaled grid-charge margin plus an additive experiment margin per season (not installation data; the live season factor is only read) and add `season` (the live season), `is_live_season`, `additive_margin_eur_per_kwh`, `applied_margin_eur_per_kwh` and `binding_margin`, so a margin that does not bind is visibly a no-op. Variant `horizon_48h` solves the 192-step (48 h) problem the bridge already builds next to a longer live horizon (extended horizon option); it is `skipped` with reason `live_horizon_not_longer` when the live plan has at most 192 quarters. Plans of different length have no comparable euro figure: `euro` is `null` with `euro_basis` `not_comparable_different_horizon`; instead the entry carries `quarters_differing` over the first 192 quarters, `steps_live`, `steps_variant`, `end_soc_live_kwh` (live plan at quarter 192), `end_soc_variant_kwh` and `fallback_differs` (fields set on the live problem but not on the 192-step one). Variant `grid_margin_single_count` re-solves the live problem with the profit threshold counted once (`Problem.grid_margin_single_count`); it is `skipped` with reason `already_on` when the live problem already has that switch on. Next to `euro`, `quarters_differing` and `differing_quarters` it carries `night_charge_kwh_ac_live` and `night_charge_kwh_ac_variant`: the AC charge in kWh of the plan in use and of the variant over the steps whose local hour is in the night window 22:00-07:00; both are `null` when the local hours of the steps are unknown. The block also carries `daily`: a list ordered by local day (oldest first, at most 14 days) of `{day, pricing_basis, variants}`, where each variant holds `runs`, `euro_sum` (sum of the variant's own LP estimate after losses and wear, over runs with a euro figure only), `euro_missing_runs` (runs without one: error, skip or different horizon), `quarters_differing`, `failures`, `skipped`, `solve_s_total`, `solve_s_max`, `euro_last`, `night_charge_kwh_ac_live_last` and `night_charge_kwh_ac_variant_last` (the latest figures of the day: the last run with a finite value wins, a run without the figure keeps the earlier one, `null` until a run had one). The roll-up lives in memory only and starts empty again at every restart; it is empty while the option is off. Sums of flat-price estimates are indications, not proof: read them next to `pricing_basis`.

Option `hold_value_cumulative` (advanced options, off by default): the hold run value counted the energy the battery can deliver again in every flat hold quarter. With the option on, `what_if.holding.benefit_cumulative_eur` (one deliverable-energy budget `(SoC - floor) x discharge efficiency` shared over the run, spent on the highest price spread first) drives the write gate and the worthy test, and `hold_not_executed_no_benefit` is recorded only when the hold is really not written. `what_if.holding.benefit_eur` stays the old value. `hold_value_eur_old`, `hold_value_eur_corrected` and `option_on` are always shown, in both option states, in the `hold_value_shadow` block and in the would-be-worthy observation.

Option `tolerate_role_gaps` (advanced options, off by default): the learner fills up to four missing airco or boiler role quarters per day for the base load of the heating fit, and a day with at least 72 covered quarters of 96 counts for the load double-count check (88 when off).

Option `release_last_slot_without_night_charge` (advanced options, off by default) is a separate option: it lets a hold that is not worthy on its own take the last financial slot when no grid-fed charge lies ahead and no day-long hold is planned; the daily budget stays 4 and `last_slot_released_no_night_charge` is true only in the cycles where it changed the verdict. Option `reserve_slot_requires_grid_charge` (advanced options, off by default): releases the last financial reserve-write slot when the plan has no grid-fed charge ahead. With the option off nothing changes. With it on, `financial_charge_ahead` follows grid-fed charge rows only (a row counts as grid-fed when `min(battery_kw, import_kw - max(0, house_load_kw - pv_kw))` is above the hold epsilon; a row with an unknown import, load or PV value still counts), and `financial_plan_slots` rises by one when only PV-fed charge is planned.

## What would the last-slot rule say with the hold value? (`hold_value_shadow` block)

Shadow only: this block steers nothing and writes nothing, and it always describes the live rule, whatever the option "Hold value counts" (`hold_value_worthy`, advanced options, off by default) says. The real last-slot rule for the backup reserve passes a hold only through `protects`, because the decision benefit of a hold is always empty. The block shows what the same rule would have decided if the hold value (`what_if.holding.benefit_eur`) were used as the benefit. Keys: `hold_value_eur_shadow` (EUR, or `null` when no hold benefit is available, never 0), `hold_value_reason` (`no_hold_benefit`, `not_evaluated` before the first evaluation, else `null`), `worthy_with_hold_value_shadow` (the shadow decision), `worthy_real` (the live rule's decision; with the option on, the writer may still get `true` when the shadow decision is `true`), `differs` (the two disagree), `protects`, `window_seconds`, `min_benefit_eur`, `min_quarters` and `steers_nothing` (always `true`). The block is refreshed each time the financial reserve handover runs.

The same shadow is also recorded in the `backup_reserve` block as `would_be_worthy`: `worthy` (the live rule), `would_be_worthy` (the rule with the hold value counted), `reason` (`no_hold_value` when the hold value is unknown, `not_evaluated` before the first evaluation, else `null`), `hold_value_eur` and `steers_nothing` (always `true`, a fixed marker of the record itself). The record is an observation. Only with the option "Hold value counts" on is its `would_be_worthy` value used by the last-slot rule: then a hold with a hold value over the threshold across a long enough window may take the last raise slot of the day. The daily write budget, the 15-minute spacing and the flash limits stay as they are, and the record keeps showing the live rule in `worthy`.

## Which hold amounts are in play? (`hold_amounts` block)

Display only: this block steers nothing. One hold decision can show several amounts that come from separate calculations. The block lists them side by side. `hold_value_gate_eur` is the headline: the value the reserve gate uses, as it stands at write time (not necessarily from the same hold run as the others). `gate_source` says which input won: `plan_benefit`, `holding_value_cumulative` or `holding_value_legacy`, or `null` when no value exists. `display_multiday_net_eur` is the figure in the decision explanation text (net of efficiency and wear). `hold_value_cumulative_eur` is the one-budget hold value and `hold_value_uncapped_eur` the old per-quarter-cap value. A missing input gives `null`; the block never raises.

## How many extra financial writes would the write budget allow? (`write_budget_shadow` block)

Shadow only: this block steers nothing and writes nothing. Without the shadow store it is `{"available": false}`. Otherwise it has `available` (`true`), `today` (the figures of the current local day, or `null` before the first hold decision of the day), `recent_days` (the figures per earlier kept local day, key `YYYY-MM-DD`), `options` and `steers_nothing` (always `true`). `options` shows the state of the two options that the figures depend on: `financial_raise_min_benefit_floor` and `release_last_slot_without_night_charge`. `today` and every entry of `recent_days` carry exactly these keys, in this order: `extra_financial_writes` (financial writes beyond the daily budget that the shadow rule would have made), `within_budget` (`true` when the shadow rule stays inside the budget), `extra_value_eur` (EUR value of those extra writes), `reserve_or_floor_violations` (quarters below the reserve or the inverter floor; expected value 0), `hold_discharge_violations` (discharge during a hold; expected value 0) and `night_charge_or_emergency_conflicts` (conflicts with a night grid charge or the emergency reserve; expected value 0). Every one of those entries also has `scenarios`, with one fixed entry `limit_16`: the same six figures evaluated at a fixed daily budget of 16 writes (same restore reserve), independent of the live budget constant, so it keeps showing what a 16-write budget would have allowed. An empty result (all zero) means the record could not be read. The figures are refreshed at every hold-gate decision.

## What did the register probe read? (`register_probe` block)

Read-only probe of the inverter registers (Modbus function code 03 only, never a write). One round at start-up, then at most one per interval (option `probe_interval`, 60 to 900 s, default 900 s; `interval_seconds` reports the configured value). Set a low interval while you compare inverter settings. Keys: `enabled`, `last_read_at`, `interval_seconds`, `registers` and `blocks`.

`blocks` holds one entry per configuration block (eleven, important blocks first), each read whole with one read. Change one setting in the vendor app, wait for the next round, and look at `changed`:

- `name`, `start` (hex), `count`: the block and its register count.
- `status`: `ok` or `unavailable`; `reason`: `timeout`, `hub_error`, `illegal_address` or `no_source` when unavailable, else `null`.
- `values`: the raw register values, or `null` when the read failed.
- `changed`: a list of `{address, previous, current}` for every address whose raw value differs from the previous successful read of that block. `null` until the block has two successful reads, and `null` for a failed read (the earlier values are kept for the next round). `[]` means nothing changed.
- `read_at`: ISO time of the probe round.

A failing block never stops the others. The probe state is in memory only and resets on restart.

## What did the managed backup reserve do? (`backup_reserve` block)

Keys: `resolved_level` (the reserve percent the reserve system resolved), `target_pct` (that level as an integer in 10..100), `target_source` (`normal`, `override`, `season`, `weather`, `outage` or `agenda`), `last_written_pct`, `pending_pct` (a change held back by the write rules), `intended_write_pct` (the level this cycle would write, else `null`), `readback_pct`, `readback_age_s` (seconds since the last read-back; while the writer is armed it is refreshed at least every 5 minutes and right after each write, read only), `readback_target_differs` (true while a fresh read-back differs from `target_pct`; unlike `mismatch`, which only reports the check of the last write) and `readback_target_differs_since_s` (seconds that difference has lasted, `null` when it is false), `last_write_at`, `writes_today`, `writes_total`, `mismatch`, `armed`, `reason` and `time_period_flag` (raw value, read only). Financial layer: `financial_target`, `financial_until` (end time), `raised_reserve_active` (a raised reserve was actually written to the inverter and has not returned; a restored but not yet confirmed raise does not count), `raised_reserve_until` (its end time, otherwise empty), `raised_reserve_stays_if_ha_down` (same value: the raised level stays in the inverter if Home Assistant stops), `emergency_level`, `effective_level`, `last_decision_reason` (`written`, `held_back:<reason>`, `capped_by_soc`, `unchanged`, `restored_hold_waiting` or `none`), `restored_hold_state` (a hold restored after a restart: `none`, `waiting` while the SoC is unknown so nothing is written or counted, `kept` while it stays until its stored end or a plan releases it, `ended` once it is over), `writes_today_emergency`, `writes_today_financial` and `last_return_to_emergency_at`. `eps_safe` is a constant, not a measurement: it is always `false` and `eps_safe_state` is `unproven`, because nothing proves that the raised reserve keeps off-grid supply safe.

`reason` is `option_off`, `no_hub`, `armed`, or after a failed check `readback_mismatch` (the read-back differs from the written level) or `pending_interval`, `pending_daily_cap`, `pending_budget_for_increase` or `pending_outage` (a change waits), `readback_mismatch_flag_off` (the same, with the time-period flag off: the inverter probably ignored the write). On a mismatch nothing more is written until the target changes. The counters survive a restart. `financial_write_summary` also carries `unprotected_holds`: the planned financial holds of today that were not written (the last 10, each counted once per reason and window), each with `reason` (for example `pending_daily_cap`, `pending_interval`, `hold_budget_spent`), `window_until`, `estimated_loss_eur` (the benefit estimate in four decimals, never a rounded-down 0: `null` when unknown or not positive) and `estimated_loss_reason` (`null`, `benefit_unknown` or `benefit_not_positive`). It is empty after the day roll and not stored over a restart.

## What would the estimated-price cap do? (`insight.price_fill.estimated_cap_shadow`)

`insight.price_fill.estimated_cap_shadow` is a read-only shadow of the estimated-price cap. It is always computed, whether the `estimated_price_cap` option is on or off, and it steers nothing. It is computed from the uncapped price series, never from the series the plan uses. It holds scalars only: `estimated_quarters` (locally estimated quarters in the horizon), `estimated_mean_eur_kwh` (their mean price), `capped_mean_eur_kwh` (the mean after the cap, at most the estimated mean), `reference_mean_eur_kwh` (the mean of the published day-earlier prices the cap uses as reference; `null` when no estimated quarter has one) and `quarters_lowered` (how many quarters the cap would lower). Prices are rounded to 4 decimals. The whole block is `null` when there are no estimated quarters.

## How far off were estimated prices? (`price_estimate_check`)

`price_estimate_check` is a read-only diagnostics block over the last 14 local days. It compares, per quarter, the market price the plan used while the quarter was flagged estimated (`price_estimated` in the plan-input archive, earliest record) with the later published price for the same quarter (latest archive record that flags it published). It steers nothing. Keys: `days` (rows returned, at most 14), `mean_bias_eur_kwh` (estimate minus published, over all compared quarters), `estimated_quarters`, `grid_import_kwh_on_estimated`, `reason` and `rows`. Every row holds `date`, `estimated_quarters`, `compared_quarters`, `unpublished_quarters`, `mean_estimated_eur_kwh`, `mean_published_eur_kwh`, `mean_bias_eur_kwh`, `grid_import_kwh_on_estimated`, `missing_net` and `reason`. A quarter without a later published price is excluded from the bias and counted in `unpublished_quarters`; it is never treated as published. `grid_import_kwh_on_estimated` is the realised grid import (`grid_net_kwh` above zero) in the quarters that were flagged estimated at planning time; export, zero and unknown values add nothing, and unknown quarters are counted in `missing_net`. It never sums planned battery kWh. Missing data gives `null` with a `reason` (`no_plan_input_record`, `plan_input_v1`, `no_estimated_quarters`, `no_later_published_price`). The archive keeps 28 days and may be empty after a restart, so `days` says how many days the figures cover.

## Did the price cross-check run? (`price.provenance`)

The current quarter of the price series is compared with the two live figures of
the supplier source (current import price and current return price). It runs on
every plan round, also on a day the own price store leads. A disagreement is
recorded and never changes a price or a decision. The `price.provenance` block
carries: `import_cross_check` and `export_cross_check` (`agrees`, `disagrees` or
`not_comparable`), `cross_check_status` (`ran` or `not_run`), `cross_check_reason`
(`null` when it ran; otherwise `no_supplier_source`, `source_unreadable`,
`no_current_interval` or `no_all_in_price`), `cross_check_max_deviation_eur_kwh`
(largest absolute deviation of the compared pairs, `null` when nothing was
compared) and `cross_check_compared` (number of values compared: 0, 1 or 2).

`price.source_in_use` names the source the EMS really uses, taken from the per-day
`price.leading_source` map: `own` (own archive) or `unavailable` (the own archive cannot price the day;
the EMS never falls back to a supplier forecast), `mixed` (days differ) or `none` (no day recorded). When no supplier entry is selected
(`capability` reads `frank_entry_not_selected`), the cross-check stays `not_run` with
`cross_check_reason` `no_supplier_source`. That is expected when `source_in_use` is `own`:
the prices come from the own archive and there is no live supplier figure to compare.

## What would the EV charger do? (`ev_shadow` block)

Present while EV planning is on. Besides the plan fields (`intent`, `planned_kw`, `would_be_limit_w`, `would_be_limit_a`, `reason_off`, `cycles`, `plan_reason`, `need_source`, `conflict`) it carries: `mode` (the control stage, `shadow` or `live`), `limit_readback` (`readback_ok` or `readback_unavailable` once the stage is live and the charger device path is used, else `null`; unavailable keeps the live gate closed), `write_attempts_blocked` (cycles in which the shadow gate stopped a charger write), `soc_age_min` (age of the car's SoC reading in minutes), `soc_age_source` (`car` when `ev_soc_age_entity` gave the age, else `last_changed`), `soc_unchanged_min` (minutes since the SoC entity last changed, always from `last_changed`), `soc_source` (`measured`, `estimated_from_session` while the car SoC is frozen and the plan uses the session estimate, `null` when the SoC is unknown) and `car_limit_pct` and `planned_target_pct` (the car's own charge limit and the target the plan uses, in percent; `null` when unknown), `plan_car_limit_pct` and `plan_target_source` (the car limit and target source the current plan was made with; `null` before the first plan; every change of the car limit requests a replan), `target_mismatch` and `target_mismatch_reason` (true with `car_limit_above_plan` or `car_limit_below_plan` when they differ by more than 0.5 point), `shadow_note` (`shadow_car_may_exceed_target` only in stage `shadow` with `car_limit_above_plan`, else `null`), `session_kwh`, `session_cost_eur` and `session_coverage` (the persisted running session: kWh since it started, cost at the quarter price and the share of those kWh that had a known price; an unknown price lowers the coverage and never counts as cost 0; `null` without a running session, and kept across restarts), `plan_restore` (what happened to the stored plan after a restart: `restored`, `rejected:<reason>` with `version`, `malformed`, `clock_back`, `plan_exhausted`, `key`, `departure_step`, `not_connected`, `target_changed` or `need_delta`, or `empty`; `null` until the first plan evaluation; a stored plan is kept when the planned target moved by at most 0.5 point, a car SoC step alone does not reject it), `soc_energy_entity` (the energy entity that feeds the SoC estimate, the configured `ev_energy_added_entity`; `null` when unset), `soc_reason` (why the SoC is not used, e.g. `soc_stale`, or the estimator's reason such as `ok`, `not_frozen`, `no_energy`), `power_cap_source` (`option` or `measured`: which maximum power the plan uses) and `power_cap_w` (that maximum in W; while a session runs the median of the last 5 measured car powers caps the option, never below `ev_power_min_w`; the median is ignored, and `power_cap_source` is `option`, while the last limit the EMS wrote is below `ev_max_current_a`, and it is measured again once the limit is raised), `window_source` (`option` when the charger window `ev_window_start`/`ev_window_end` restricted the plan, else `none`), `need_kwh_per_pct` (grid kWh per SoC point behind a SoC need: the median of the newest 7 valid completed sessions when at least 3 are valid and it lies within 0.5x to 1.5x of the configured `ev_battery_kwh` / 100 / `ev_charge_efficiency`, with `need_source` `learned_efficiency`; otherwise the configured model value; `null` without a SoC need; shadow only, never the executed plan), `connected_source` (the option that decided the connected state: `ev_state_entity` or `ev_charger_entity`), `connection_mismatch_s` (seconds the charger status and the car's `ev_plug_entity` have disagreed without a break; `null` without that option; the charger status wins when both are known; the car plug decides only when the charger is unknown), `source_disagreement` (true while they disagree; `null` without the option), `connection_disagreement_s` (the same seconds, nested with the connection fields), `connection_disagreement_flag` (true above 1800 s of continuous disagreement; clears on agreement or an unknown reading; `null` without the option), `expected_cost_eur` (expected cost of the planned charging), `registered_kwh_today` (energy integrated from the charge power today) `counter_delta_kwh_today` (today's change of the charger's energy counter, never negative) and `counter_delta_reason` (why that delta is `null`: `energy_entity_unset` or `no_reading_today`; `null` when the delta is known). An unknown value is `null`, never 0. In `steering.devices.ev` the code `ev.shadow` explains that the charger is permitted but the shadow gate is closed. `ev_write` carries `contract`, a read-only check of the Easee write path that never calls a service: `checked`, `service_found` (`easee.set_charger_dynamic_limit` exists), `payload_keys_ok` (its schema has `device_id`, `current`, `time_to_live`; `null` when the schema is unreadable), `missing_keys`, `device_found` (`ev_charger_device` resolves in the device registry; `false` when unset) and `device_is_easee` (`null` without a device). An internal error gives `checked: false` with `error` (the exception type). The block is present without a last write; `status`, `detail` and `restored_at` appear only after a write result. `ev_write.evidence` is read-only and never steers a write: `max_written_a` (highest limit the EMS wrote), `writes_over_16a` (writes above 16 A; stays 0 with the default `ev_max_current_a`, because the writer clamps to that option), `last_written_a`, `last_readback_a` with `readback_at` and `readback_matches_write` (`null` while either is unknown), `ttl_age_min` (minutes since the last write; `null` without one) and `ttl_min`. The two counters survive a restart; the read-back is memory only. The integration names only the charger-level service `easee.set_charger_dynamic_limit`: a permanent test scans every module for Easee circuit or max-current service names and fails on any. The `ev_write` block always carries `planned_release_failure`: `null`, or `authorization_required` when a planned-quarter release (the `start` action) was sent in the `live` stage but the charger was still `awaiting_authorization` 300 seconds later. It is a persistent marker (it survives later writes) and no second command is sent; it clears on an off-intent limit write, when the cable is unplugged, when manual charge now takes over, or when the stage leaves `live`.

## Why is the boiler plan empty? (`boiler_plan` block)

The expected-boiler sensor reads the `boiler_buffer` row of the plan. When it shows nothing while boiler planning is on, the `boiler_plan` block says why. `state` is the planning state (`off`, `invalid_options`, `no_temperature_signal`, `legionella_unreachable` or `active`). `reason` is exactly one of `planning_off`, `invalid_options`, `no_temperature_signal`, `legionella_unreachable`, `no_solve_yet` (planning is active but no solve has run yet), `solver_failed` (the last solve did not finish with status `ok`), `boiler_not_modelled` (the solve was ok but the boiler is not part of the plan, so the LP did not decide anything about it), `zero_rows` (the boiler is in the plan but has no heating quarter) or `planned`. Only with `planned` are `rows` (heating quarters), `first_quarter`, `last_quarter` (ISO start times) and `planned_kwh` (electric kWh) filled; otherwise they are `null`, never zero. `solver_status` is the status of the last solve, or `null` before one. The block holds no entity ids and is read-only. `boiler_dropped` is `true` when the LP was infeasible with the boiler and the planner solved once more without it, so the battery plan stays: `reason` then stays `solver_failed`, `solver_status` is `infeasible` (the boiler solve did not finish ok), the boiler plan of that round is empty and `boiler_dropped_reason` is `boiler_infeasible`; otherwise `boiler_dropped` is `false` and `boiler_dropped_reason` is `null`. `element_peak_cap_dropped` is `true` (with `element_peak_cap_dropped_reason` `legionella_unreachable`) when the legionella target was unreachable at the measured element peak and the configured power was used instead. `input_build_failed` lists the devices (`airco`, `boiler`, `ev`, sorted) whose load could not be built in the last solved round: a fault while building one device leaves only that device out of the plan, the rest (down to battery-only) is planned as usual, and nothing is written to any device; it is an empty list when nothing failed or before a solve. A timeout never triggers this retry, and a problem that is also infeasible without the boiler stays infeasible. `settlement_7d` is a PLANNED against MEASURED summary of the last 7 stored finance days, from the `boiler_settlement` of each day row: `planned_kwh_avg`, `measured_kwh_avg`, `planned_eur_avg`, `measured_eur_avg`, `delta_eur_avg` (measured minus planned) and `overlap_kwh_avg`, averaged only over the `days_with_coverage` days that have enough quarters with a plan, a measurement and a price (all `null`, never zero, without such a day). Each entry of `days` also carries three observe-only fields about the plan that produced that day: `ratio` (planned kWh divided by measured kWh, 2 decimals; `null` when measured is zero or missing or planned is missing), `dominant_component` (the largest kept component: `draw`, `losses`, `heat_up` or `legionella_extra`; `null` when that day's decomposition is no longer kept) and `draw_basis` (`basis`, `basis_days`, `confident`, `conversion` of that plan; `null` likewise). `ratio_mean` is the arithmetic mean of the per-day ratios over the days that have one, not the sum of planned divided by the sum of measured (planned 5.0/measured 2.0 and 3.0/3.0 give 1.75, pooled would be 1.6); `null` without such a day. `reasons` counts, per reason code, the window days whose `boiler_settlement` has no coverage (`no_prices`, `no_measured_series`, `no_plan`, `no_coverage` or `error`), and `last_reason` is the reason of the newest such day (`null` without one); both are labels and never enter an average. PLANNED is the frozen shadow plan, MEASURED the boiler meter, both at the day's own import prices. The reference is the owner's running automation (`reference`), so the figures are a comparison and never a saving claim. `days` lists every window day, oldest first (at most 7), with `day` (ISO date), `planned_kwh`, `measured_kwh`, `planned_eur`, `measured_eur`, `delta_eur`, `coverage` and `reason`; a value the settlement lacks is `null`, never zero, and a day without a `boiler_settlement` has `reason` `not_settled`. `days` is an empty list without a finance day store. Each day also carries `components`: the plan's energy split of that day, kept on the day record when the plan is frozen, as a fixed set of numbers (kWh of electricity): `draw`, `losses`, `heat_up`, `legionella_extra`, and the `element` and `heat_pump` share of the planned energy. It is `null` for a day stored before this field existed or without a stored plan split, never zero. It is a breakdown for diagnosis only and never enters a total or an average. Quarters whose price is only modelled (not published, for example tomorrow before the day-ahead prices are out) are left out of the boiler figure: their boiler energy is not in the state, `tomorrow_kwh`, `plan_rows` or the expected-house-load totals and shares (total = base + components still holds). The attributes `modelled_price_quarters` and `boiler_kwh_excluded_modelled` (each with `today` and `tomorrow`) say how many quarters and how much kWh were left out; a fully modelled day shows 0.0, while `null` means no plan. `cost_eur`, `import_kwh` and `export_kwh` are the plan's grid figures and are not changed, so they still include that boiler energy. Display and forecast only: the boiler write path and the planner are unchanged. `energy_decomposition` splits the planned boiler electricity into `draw`, `losses`, `heat_up` and `legionella_extra` (kWh of electricity; they add up to `planned_kwh`) for `next_24h` (`null` unless planned) and for `last_settled_day` (`components` is `null` when that day's plan is no longer in memory). Normal steps use the learned heat-pump rate or the COP; legionella heat-up steps and the legionella extra always use the resistive element (efficiency 1.0). `draw_basis` names where the daily draw comes from (`override`, `learned`, `median` of the complete boiler days, or `default`) and whether it is `confident`. The same days list carries `kwh_by_kind`: the measured boiler kWh of the day split into `heat_pump`, `element`, `legionella` and `unknown` (standby), from the finance day record key `boiler_kwh_by_kind`. A quarter inside a legionella run window counts as `legionella`; the four add up to the day's measured boiler kWh and are `None` for days stored before this key existed. It is shadow information: the planner does not read it.

`boiler_plan.comfort` is `null` except when `plan_reason` is `zero_rows`. Then it explains the empty plan with the soft comfort settings of the last solve: `comfort_penalty_eur_per_c` (EUR per degree C of comfort shortfall) and `t_comfort_c` (the comfort target temperature). `slack_per_quarter` is `null` because the plan summary does not store the planned slack per quarter. The block is observe-only and changes nothing in the plan.

`boiler_plan.state` and `reason` report control status from the writer outcome, not the plan alone. When the plan holds heating rows but the writer has not written or verified anything, `state` is `not_executed` and `reason` is the writer status (`skipped`, `invalid`, `yield`, `failed`, `timeout` or `verify_failed`), `writer_never_ran` (no write attempt since start and no stored setpoint) or `restored_no_run` (a setpoint was restored from the store but no cycle has run since start). A closed permit or a mode that is not active gives `skipped` with `writer_detail` `gate_closed` or `mode_not_active`: this is not a fault. After a verified or unchanged write, `state` is `active` and `reason` is `planned`. `plan_reason` always holds the plan-derived reason described above (the old `reason`), and `writer_detail` holds the detail of the last writer result, or `null`. The planning states `off`, `invalid_options`, `no_temperature_signal` and `legionella_unreachable`, and every plan reason other than `planned`, pass through unchanged.

The `draw_basis` block of the boiler energy decomposition adds `learned_draw_kwh_el` (the measured or learned electric kWh per day the draw came from, `null` for the `default` basis), `planned_draw_kwh_el` (the electric energy the LP spends on the daily draw plus the standing loss with the factor in use) and `conversion` (`lp_consistent` or `reference_cop`, see option `boiler_draw_lp_consistent`). Without a legionella day the planned value matches the learned value within 5 %.

The `draw_basis` block also carries `error_feedback`: the damped correction learned from the recorded boiler plan errors. `draw` holds a fraction per day type (`workday`, `weekend`) and per quarter band of the day (four bands), `draw_samples` the days behind each value, `heat` the fraction for the heat-up rate and `heat_samples` its days. A fraction is zero below `min_samples` days; otherwise it is the moving average of the relative error times `gain`, limited to `max_correction`. `mode` is `shadow` and `applied` is `false`: the correction is reported only and the plan uses the uncorrected draw profile and heat-up rate.

`boiler_plan.readback_capability` shows, independent of any write, `service_available`, `temperature_attribute_readable`, `last_read_c` and `last_verify_status` (all `null` when unreadable). It is read only. The service is still unconfirmed on hardware: see [Boiler hardware confirmation](boiler-hardware-confirmation.md).

## What does heating the boiler cost per kelvin, by temperature? (`boiler_heatup_bands` block)

Inside `learning.device_demand`, next to `boiler_thermal`. It learns the electric kWh per kelvin of heat-up separately for heating episodes entirely at or below `split_c` (55 C, band `low`) and episodes that start above it (band `high`). Each band holds `heat_kwh_el_per_k`, `episodes` and `confidence` (0 to 1). A band value stays `null` until it has the minimum number of episodes. An episode that crosses 55 C is left out of both bands; it still counts in the single `boiler_thermal` value, which is unchanged. The tank sensor measures the upper layer, so the values are rough and the confidence stays low. The boiler plan uses the two band values too: when both bands have a value and a confidence of at least 0.5, the extra electricity it prices per kelvin above 55 C is `high / low - 1`, clamped to 0 to 1. Without both values, or with a lower confidence, it keeps the default of 0.03 per kelvin. The single `boiler_thermal` value still drives the heat-up rate below the band.

### `boiler_power_levels` (configured against measured maximum)

Inside `learning.device_demand`'s sibling `boiler_power_levels`: the learned `heat_pump_kw`, `element_kw`, the quarter counts and `element_peak_kw`, plus `quarters_seen`, `quarters_above_split` and `days_seen` (the boiler quarters and days the peak was learned from, today's partial day included) and `element_peak_reason` (`learned`, `no_quarter_above_split` when fewer than 3 quarters are above 1.2 kW, or `no_boiler_series`; the stored peak is never lowered), plus `configured_max_kw` (the boiler power setting), `measured_max_kw` (the measured element peak, `null` when unknown), `effective_kw` (the boiler power the planner derives from them, before the legionella fallback below), `source` (`learned_peak` when `effective_kw` is the measured peak, `option` when it is the setting) and an `advice` text line that follows `source`. Planning uses the lower of the setting and the measured peak, but only when the peak is above the heat-pump level. If that makes the legionella target unreachable, the configured power is used instead and planning stays active. The setting itself is never changed; the advice is text only. For `learned_peak` it says the measured value is a quarter-hour average, so the instantaneous element power can be higher, and the setting should not be lowered to it.

Every entry of `learning.device_demand` `devices.<role>` and `resolved.<role>` carries `kwh_per_day` (the learned or resolved energy per day) and `unit` (always `kWh/day`, also when `kwh_per_day` is `null`). `value` stays as a deprecated alias of `kwh_per_day`; it is a daily energy in kWh, not a power in kW.


## What would the EV, boiler and battery do together? (`ev_shadow_joint` block)

Present only while the option `ev_shadow_joint_enabled` is on. `status` is `ok`, `skipped` (with a `reason`, for example `not_run` before the first solve; with `reason` `no_ev_spec` the optional key `ev_reason` names the real EV cause, for example `not_connected`, `disabled`, `state_unknown` or `soc_stale`, and is absent when there is none) or `failed` (with the error class as `reason` and no values). When `ok` it holds `shadow_net_cost_eur`, `ev_kwh`, `boiler_kwh`, `battery_charge_kwh`, `battery_discharge_kwh`, `export_kwh`, `dead_band_count`, `battery_to_car_kwh` and `battery_to_car_quarters` (the discharge above the house load without the EV in EV quarters, kWh and quarters; the plan caps it, so it is 0 unless the cap is broken), `need_source`, `import_limit_kw` and `import_limit_source`. `import_limit_kw` is the grid import limit the solve was given from the option `ev_grid_import_limit_kw` (`import_limit_source` is `option`); without that option it is `null` and the source is `unknown`, and no limit is assumed. The discovered `connection_limit_kw` is not used. `phase_limit_binding_quarters` is the number of quarters in which a phase row of the shadow problem binds; the rows are filled from the option `grid_connection_a_per_phase` (A x 230 V / 1000 kW per phase, three phases), and without that option the value is `null` and no phase limit is assumed. Boiler and airco count in full on every phase (an explicit assumption, no phase option exists for them), and the executed plan never carries the phase limit. `negative_price` counts, per plan horizon, `negative_bare_quarters` (market price below zero), `negative_all_in_quarters` (all-in import price below zero) and `exception_quarters_used` (negative all-in quarters in which two or more of grid charge, EV and boiler share the quarter); a counter is `null` when its price input is not known. It also holds `joint` and `side`, the joint plan and the side plan (the cheapest quarters, no battery, no PV) priced on the same price series, horizon and step: each has `cost_eur`, `kwh` (grid side) and `quarters` (charging quarters), or `null` values with an `unknown_reason` (`no_plan`, `no_price` or `not_computed`), never a guess. `assumptions` lists the shared numbers: `charger_efficiency`, `wear_eur_per_dc_kwh`, `stored_energy_value_eur_kwh` and `reserve_floor_pct` (`null` when not set). `actual` is the real charge of the current or last recorded EV session: `kwh`, `cost_eur`, `quarters` (charging quarters) and `cost_basis`. The kWh come from the energy counter role when it is readable, otherwise from the session's integrated power when the power sensor is fresh. `cost_eur` weights each session quarter's market price by the kWh charged in that quarter, from the per-quarter energy the session stored (`quarter_kwh`); when the kWh come from the energy counter, the counter total scales those per-quarter weights. `cost_basis` says how the cost was made: `weighted` for that kWh-weighted sum, or `average_fallback` for older sessions without stored per-quarter energy (and runs longer than 96 quarters), where `cost_eur` is the kWh times the mean market price of the session quarters. `cost_eur` is `null` when a quarter has no price, and `cost_basis` is then `null` too. When the kWh cannot be known, the figures are `null` and `unknown_reason` is one of `no_energy_counter` (no counter and no fresh power), `power_sensor_stale` (no counter and the power sensor is stale; the staleness rule itself is unchanged), `no_session`, `no_ev_spec` or `recognition_not_ok` (the joint solve was skipped for that reason and reading the measured charge failed; when the charge is readable a skipped block reports the measured session charge like an `ok` block) or `joint_not_run` (the block is missing or `failed`, so `actual` is not computed). `actual` is read-only. Each closed EV session also puts one planned-versus-measured row (`ev`, kWh and price, one row per session keyed by the quarter of its start, reasons `no_plan` / `no_actual`) into the shadow log. The two plans differ by design (the side plan ignores PV and battery), so compare the figures as two prices of the same charge, not as a saving. It is a second, read-only solve beside the executed plan: it never changes `planned_net_cost` or any control value. With the charge stop time switched on (`ev_charge_stop_enabled`, off by default; time default `02:30`, option `ev_charge_stop_time`) an `ok` block also carries `stop_time_local` (`HH:MM`) and `stop_shortfall_kwh` (kWh the stop time removes from the reachable need; both `null` when the bound is off). The `ok` block also carries `boiler_ordering_extra_eur` (EUR per night: cost of the plan with the boiler ordered before the first car quarter minus the same problem solved without that ordering; `null` without a boiler or when that second solve fails) and `boiler_ordering_relaxed` (`true` when the ordering was infeasible and dropped while the one-load-per-quarter rule stays; `null` without an ordering). Shadow only: the executed plan never uses the ordering.

### Does the executed plan exceed the import limit? (`ev_executed_import` block)

A sibling of `ev_shadow_joint`, present whenever a plan was solved (also while `ev_shadow_joint_enabled` is off). It is read-only and writes nothing. The executed problem carries the effective import limit as a cap in every EV stage; `cap_applied` is `true` when it does, and `ev_load_deducted_kw` is the measured car power taken off the cap while the EV is outside the plan (stage off or shadow, car charging, fresh reading; else 0). `cap_dropped` is `true` when the plan could only be solved by a last-resort retry without the cap (dropped device `import_limit`). `series` is the grid import of the executed plan per quarter-step in kW (`series_unit` is `kW per quarter-step`, `source` is `executed_plan`). In shadow mode that import holds the house and the battery grid charge but not the EV, so `binding` does not mean the EV causes the excess. `limit_kw` is the effective import limit (the smaller of `ev_grid_import_limit_kw` and the limit derived from `grid_connection_a_per_phase`); `quarters_over` and `max_excess_kw` count the quarters above it. `status` is, first match wins: `no_limit` (no limit set), `no_shadow` (the shadow joint solve was not built; `cause` is `option_off`, `recognition_not_ok` or `no_ev_spec`; the executed figures are still given), `infeasible` (the shadow solve failed with the limit applied; its `reason` is passed on as is and may also come from a phase row), `binding` (the limit would bind the executed plan) or `ok`.

## Is the boiler ready to leave shadow mode? (`boiler_shadow_exit_checks` block)

Always present: a list of six checks, each `{name, status, source, evidence}` with `status` `ok`, `missing` or `unknown`. Read-only: it never releases the boiler and changes no option or permission. `settled_days`: `ok` at 7 or more settled days. `plan_accuracy`: `ok` when at least 7 days are settled and every settled day's measured kWh is within 20 % of the plan. `setpoint_readback`: `ok` when the writer's last result is a verified write (`written` or `unchanged`), `missing` when it never ran or the last write failed read-back. `other_writer`: `missing` while a yield window (another writer changed the set-point) is open; otherwise `ok` with no yield window in the last 7 days and `missing` with one or more (evidence `yield_windows_7d`); the windows (cap 50, last 7 days) are kept across restarts in the boiler write store, and `unknown` (`no_window_history`) only when that count cannot be read. The always-present `boiler_other_writer` block shows `yield_windows_7d` and `other_writer_seen` (a window in the last 7 days or open now). `legionella_under_ems`: `ok` when the plan held a legionella heat-up at the start of the last cycle (`planned_by_ems` true), `missing` when it did not (false), `unknown` (`attribution_not_recorded`) when that is not recorded (plan state unavailable, or a cycle stored before the attribution existed); the attribution is by plan content at the cycle start, not proof of causation; `no_cycle_in_window` or `no_cycle_completed` without a recent cycle. `comfort_minutes_below_t_min`: counted from the accepted (jump-filtered) samples of the boiler temperature entity, stored per day as seconds covered and seconds below `boiler_t_min_c`; `unknown` (`no_source`) without that entity, `unknown` (`insufficient_coverage`) when the settled days are covered less than 80 % by accepted samples, else `ok` with no minutes below `t_min` and `missing` otherwise; evidence names `coverage` and `minutes_below_t_min`. Counting only: nothing steers on it.

## Is the EV ready to leave shadow mode? (`ev_shadow_exit_checks` block)

Always present: a list of three checks, each `{name, status, evidence}` with `status` `ok`, `missing` or `unknown`. Read-only: it never switches a stage and never changes `ev_control_stage`. `ok` always comes with evidence; a source that is not persisted or not available gives `unknown` with a `reason`. `charger_write_readback`: `ok` when the persisted write state holds a write whose read-back matched, `missing` when it holds no write or no matching read-back, `unknown` when it cannot be read or carries no read-back verdict (the persisted snapshot does not hold one today, so this is `unknown` for now). `plan_restore_after_restart`: `ok` when the plan was restored after a restart, `missing` when the outcome is `empty` or `rejected:...`, `unknown` when no restart was measured. `import_limit_known`: `ok` for a finite positive `ev_grid_import_limit_kw`, `missing` when unset, `unknown` when invalid.

## Which EV sessions were registered? (`ev_sessions` block)

Always present, also when there are no sessions or the coordinator has none (then the counts are 0 and `newest` is empty). Fields: `total` (sessions held), `window_known` and `window_unknown` (sessions with and without a known plug-in window) and `newest` (at most 5 sessions, newest first). Each listed session has `start`, `plug_in`, `unplug`, `available_min` (minutes from plug-in to unplug), `charging_min` (minutes actually charging inside that window), `kwh` and `window_known`. `start_plan` holds `entries` and `total_kwh` of the per-quarter plan frozen at the start of the open plug-in session (at most 96 quarters; both `null` when there is none). When the window is unknown, `window_known` is `false` and the plug-in, unplug and minute fields are `null`, never 0: unknown stays unknown.

## Load forecast since install (`load_forecast_metric.since_install`)

Always present inside `load_forecast_metric`, read-only. It judges the load forecast from a fixed start, 2027-01-02 00:00 in the Home Assistant time zone, without mixing in earlier quarters (the holidays distort consumption). Fields: `installed_version` (the `version` of `manifest.json`), `started_at` (that fixed start as a UTC instant), `quarters` (scored quarters issued at or after `started_at`), `bias_pct` (100 x (sum of champion - sum of actual) / sum of actual; `null` when the actual sum is 0), `mae_kwh` (mean absolute error per quarter), `mae_pct_of_mean` (that error as a percentage of the mean actual quarter) and `status`. The actual is the base load (EV and flexible roles taken out), also on installs with flexible roles. `status` is `insufficient` below 24 quarters (6 h; the figures are still shown), `ok` from 24 quarters and `unknown` (all figures `null`) when `started_at` is missing.

Restart rule: the scored quarters are stored in the runtime store (section `load_since_install`) and survive a restart; `started_at` does not move. Quarters before the fixed start are never counted. At most 672 quarters (7 days) are kept.

## Which load source did the plan use? (`load_components.load_source`)

`forecast_history.provenance.load_components.load_source` names the load series the last plan was built on. It is always present and read-only. The field names and values are stable. Keys:

- `source`: `weather` (weather-driven load), `learned` (the learned load model) or `legacy` (the legacy baseline forecast). It is `null` before the first plan refresh.
- `fallback_reason`: the same value as `load_components.fallback_reason` (the last composition fallback).
- `promotion_gate_switched`: whether the weather promotion gate has switched (`true` or `false`); `null` when the learned state or the gate cannot be read.

The planner sensors' `source` and `plan_source` name the planner (`lp`), not the load source: use this field for that.

Next to it, `load_components.weather_addback_shadow_kwh_per_day` maps each local day (ISO date) to the kWh the weather load would add back for the measured but unmodelled airco and deferrable roles. It is always computed in shadow, whether or not the `weather_load_add_back_flex` option (off by default) is on. It is an empty object before the first weather-load run.

Next to that, `load_components.weather_addback_shadow_by_role_kwh_per_day` splits the same shadow per role as `{role: {day: kWh}}` for `airco` and `deferrable`; per day the roles sum to `weather_addback_shadow_kwh_per_day`, which keeps its shape. It is an empty object before the first run. `load_components.deferrable_expectation` gives the expected deferrable kWh for the rest of today and for tomorrow (`today_kwh`, `tomorrow_kwh`, `null` without deferrable history) and the number of learned days (`sample_days`), from the same history mean as the expected airco sensor. It is display only and not part of any total.

## What is not in diagnostics

No credentials (redacted in the `entry` block), no full learning history, and no price series. The `price` block carries
the counts, the coverage, the horizon and why the next day may be absent — but never the
series itself.

---

## Further reading

[Troubleshooting](troubleshooting.md) · [Sensors and entities](entities.md) ·
[How Alpha EMS works](how-it-works.md)

## Is next year's tariff ready?

The `price` block holds a `tariff_status_check` block next to `tariff_gate`. Once per
local day (and once at startup) the integration checks the bundled registry for the
active supplier's profile of the next calendar year (local year + 1; on 1 January it
moves on to the following year). It needs no network, works with the remote registry
update option off, and creates no repair issue or notification. The block holds
`checked_local_date`, `year`, `supplier_id`, `contract_id`, `profile_status` (`ready`,
`no_profile` or `no_supplier`), `missing_kinds`, `unconfirmed_kinds`, `condition_pending_kinds`, `statutory_status`
(state per statutory field), `next_year_ready` and `next_year_block_reason` (`none`, `kind_missing`, `kind_unconfirmed`
or `profile_unconfirmed`; the first that applies wins; unconfirmed statutory fields alone leave it `none`).
`next_year_ready` is false while the next-year profile itself is unconfirmed. `condition_pending_kinds` is the part of
`unconfirmed_kinds` whose catalogue value is confirmed but whose user condition (for example
a feed-in bonus) is not; confirming the condition removes the kind from both lists. It shows names only, never amounts.
Before the first run the whole block is `null`.

The `price` block also holds `tariff_status_check_all`: the same check for every
supplier contract in the catalogue, not only the active one, computed together with
`tariff_status_check`. It is a list with one entry per contract holding `supplier_id`,
`contract_id`, `profile_status` (`ready` or `no_profile`), `missing_kinds`,
`unconfirmed_kinds`, `condition_pending_kinds`, `next_year_ready` and `next_year_block_reason` (same values). A contract without a profile for next year
is `no_profile` and never ready. Names only, never amounts; it is `null` before the
first run.

### Price watch and last replan

The `price` block holds a `watch` block next to `tariff_gate`. It shows whether Alpha EMS
saw a price update and what it did with it: `last_price_update_seen_at` (timezone-aware
time of the last price event), `last_signature` (a digest of the watched price days, never
a price), `watched_entities`, `events_seen` and `events_ignored_identical` (events that
carried no price change). Before any event the times are `null` and the counters `0`.

The `ems_shadow` block holds a `last_replan` block next to `last_trigger`: `trigger` and
`reason` (the planner cause, for example `price_set`, `quarter`, `initial` or `season`),
`at` (when the replan ran) and `price_event_to_replan_seconds` (seconds from the price event
to the replan; only set for a `price_set` replan, otherwise `null`). Diagnostics only: no
entity and no notification. It also holds a `last_failure` block with the latest round that
produced no plan: `at`, `status` (`skipped`, `timeout`, `infeasible`, `error` or `no_solver`),
`reason` and `input_reason`, plus `price_state` (`none`) on a `no_prices` skip. It is `null` when no round failed since start and it is kept
when later rounds succeed.

`ems_shadow.shadow_evidence` also carries `recognition_evaluated` (`false` until the first
AlphaESS recognition run; then `true`) and, once evaluated, `recognition_failed_checks`: a
list of `{name, detail}` for each failed recognition check (for example `helpers_present`
with a count of missing helpers, or `select_options` with the reason). It is empty when no
check failed. Diagnostics only: `recognition_ok`, the counter and the gates are unchanged.

### Boiler ownership in `steering.devices.boiler`

Besides the generic device fields, the `boiler` entry carries an `ownership` object (read-only, nothing is written): `owner` (`ems`, or `external` while a yield window is open because another writer changed the setpoint), `yield_until` (the ISO time the yield window ends; `null` when there is none; a window that has passed still shows its time but `owner` is `ems`), and `last_status` and `last_reason` (the status and reason of the last boiler write, for example `skipped` and `external_change`; `null` before any write). Other devices have no `ownership` object.

## Why did a quarter start about 30 s late? (`quarter_start_same_tick`)

On 27-12 the first export quarter at 16:45 UTC only started dispatching at 16:45:30. Cause: from a quarter start the physical tick returns `skipped_awaiting_refresh` until the boundary refresh has completed (#4400), and that refresh takes about 30 s, so even a row already in the frozen schedule is acted on only at the next 30 s tick. Option `quarter_start_same_tick` (default off) lets the boundary tick act at once when a schedule admitted before the boundary holds an executable row starting there. A row that is not in the frozen schedule is still admitted by the refresh itself and can start only when that refresh has written; that part is not changed. The inverter's 10 % cutoff and registers are untouched.

## Is the battery charge held back by the grid import limit? (`grid_import_guard`)

Present only while an effective grid import limit exists (the connection size or `ev_grid_import_limit_kw`, the smaller of the two). Keys: `limit_kw`, `non_battery_import_kw` (house load minus PV, so the car and boiler count only when your house-load sensor includes them), `measured_import_kw` (the grid reading), `allowed_charge_kw` (limit minus the non-battery import, never below 0), `reduction_kw` (how much of the requested charge the guard cut; `null` when it did not bind) and `limited` (true when the last charge decision was cut). With the optional phase sensors it also shows `phase_limit_kw`, `phase_import_kw` and, when a phase is the tighter one, `binding_phase` (1 to 3). A cut is reported as `limited_by: grid_import_limit`; the export bound keeps `grid_limit`. The guard reads the instantaneous meter, so a load that switches on mid-cycle is caught on the next tick. It writes no inverter setting.

## What did Alpha EMS publish recently? (`plan_publications`)

The top-level `plan_publications` block lists the newest published plan targets and the plan rows of the latest one, so a replay can be fed from one download. It is a bounded in-memory log (record-only): empty after a restart until the next publication, and it changes nothing in planning or dispatch. If it cannot be read, it shows `available: false` with a `reason`. The block also reports `totals` (charge and discharge kWh of the targets and of the plan rows, and their difference) and each plan row carries `clamp_reason` and `battery_kwh_unclamped`, which name what rewrote the row after the LP solve (`max_soc`, `dwell_shift`, `floor_hold`, `reserve_hold`, `financial_cap`); both are null for an unmodified row and neither is part of the digest. Stable field names: [`docs/ems-ng/PLAN_PUBLICATIONS_FIELDS.md`](../ems-ng/PLAN_PUBLICATIONS_FIELDS.md).

`window_plans` keeps, per UTC 4-hour window (starting at hours 0, 4, 8, ...), the first plan published in that window: `window_start`, `at`, `digest`, `basis` (`ac`; the measured battery value is DC), `quarters_kwh` (planned battery kWh of the next 16 quarters, positive = charging) and `sum_kwh`. A later re-plan in the same window does not overwrite it, and a window without a publication with plan rows is absent. At most 12 windows are kept; `persisted` is `false`, so a restart empties the list. It is a record for comparing planned with executed over a window and is never read back into planning.

## Why is the payback sensor still short of history? (`payback_window`)

The `payback_window` block lists every counted sealed battery day in the payback window (diagnostics only; the payback figure, the sealing and the plan do not change). It follows the same battery device, the same purchase-date filter and the same trailing window as `sensor.alpha_ems_manager_payback_battery`. Block keys: `days`, `sample_days`, `complete_days` (equal to `sample_days`, the days that count for payback, at most the 90-day trailing window: at least 95% measurement coverage, `1 - incomplete_minutes / 1440`, and no `unpriced_quarter` minute; a DST day is approximated with 1440 minutes), `needed_days` and `invested_on` (the purchase date used, or `null`). Each entry of `days` has `date`, `complete`, `incomplete_minutes`, `covered_share` (measured share of the day), `counts_for_payback` and `reasons`. The missing part of a counted day is not filled in: the trailing mean is the sum of the counted days' realised euros divided by the sum of their `covered_share`, so a 96% day weighs 0.96 of a day. The realised euros of a gap day hold the measured savings and a wear that includes the estimated gap discharge. `reasons` is minutes per cause and is `{}` for a complete day: `measurement_gap` (flows lost or older than the maximum flow gap, restarts included), `before_first_refresh` (the part of the first local day before the first refresh of a fresh install), `unpriced_quarter` (a quarter without a known price) and `unattributed` (minutes without a recorded cause, for example a day sealed before this field existed, or the remainder when the recorded causes are lower than `incomplete_minutes`). If the block cannot be built it shows an `error` entry instead.

The top-level `export_row_trace` key is a shadow record (it never changes a published target or a decision). When the plan step of the running quarter exports, it says what became of that quarter's row: `row_class` is `absent` (no row for the quarter), `modelled_price` (row marked not executable because the price is modelled), `leading_run` (executable export row cut because it is not part of the first gap-free block), `not_executable` (another reason, see `hold_reason`) or `none` (published as an executable export row). The other fields are `not_executable`, `hold_reason`, `quarter_decision` (the reason of the frozen quarter decision), `commanded_battery_kw` and `quarter_start`. The key is `null` when the plan does not export in the running quarter or no live plan runs.

## Is an empty sensor expected or a fault? (`sensor_states` block)

The `sensor_states` block lists every sensor of this integration whose state is unknown (`None`) or unavailable. It is read-only: it changes no sensor and no behaviour. `sensors` maps the sensor key to `reason` (the same code as the flat `unavailable_reason` attribute of the sensor, or `null` without one) and `classification`. `counts` holds the number of entries per class (`expected_empty` and `fault`). The block holds only sensor keys, reason codes and classes: no entity ids and no values. Keys of the duplicate sensors disabled by default (`measured_load_so_far`, `economic_value`, `ng_destination_explanation`, #5314) are skipped, so a disabled entity is never reported (the `ng_destination_explanation` rows below stay for reference).

| Sensors | Reason code | Class |
|---|---|---|
| Payback sensors (battery, boiler, PV, heat pump, total) | `insufficient_history` | `expected_empty` |
| Payback sensors | any other code | `fault` |
| EV plan sensors and the expected EV sensors | `not_connected`, `ev_shadow_only`, `pattern_unreliable`, `too_few_sessions` | `expected_empty` |
| Expected airco sensors | `no_airco_history` | `expected_empty` |
| EV plan sensors | `not_configured` | `expected_empty` |
| EV plan sensors and the expected EV sensors | `charger_no_data` | `fault` |
| EV plan sensors | `not_planned` | `expected_empty` while the EV is not connected or the EV control stage is `shadow`, otherwise `fault` |
| `ng_destination_explanation` | `shadow_joint_pending`, `recognition_not_ok`, `no_ev_spec` | `expected_empty` |
| `ng_destination_explanation` | `destination_explanation_missing`, `shadow_joint_failed` | `fault` |
| Boiler plan sensor (`expected_boiler`) | `not_planned`, `not_configured` | `expected_empty` |
| Forecast reliability sensor (`forecast_reliability`) | `too_few_samples`, `no_challenger_forecast` | `expected_empty` |
| Boiler plan sensor | `invalid_options`, `no_temperature_signal`, `legionella_unreachable`, any other code, or no code | `fault` |
| Every other sensor (including `boiler_legionella_next`) | any code, or no code | `fault` |
| Any sensor | state `unavailable` | `fault` |

Any other reason on the forecast reliability sensor stays a `fault`. Any code that is not listed is a `fault`. A boiler plan sensor with a failed state read also reports `not_planned` and is therefore classed `expected_empty`; the read failure is logged elsewhere and the boiler stays in shadow. The three `input_button.alphaess_helper_*` buttons are not sensors of this integration and are not listed.

While a payback sensor has no value because of too little history, its state stays unknown (a numeric sensor with a unit cannot show text) and it carries `history_status: insufficient_history`, `history_days_collected` (the complete days counted, equal to `sample_days`) and `history_days_needed` (the minimum, equal to `needed_days`). The same attributes appear when only `payback_seasonal_reason` is `insufficient_history`. A payback sensor with a number has none of them. The same state also adds `complete_days` (equal to `sample_days`) and `incomplete_day_details`: at most the last 31 sealed days with missing minutes, each `{date, incomplete_minutes, reason, counts_for_payback}`. `reason` is the main cause (`measurement_gap`, `before_first_refresh`, `unpriced_quarter` or `unattributed`) and `counts_for_payback` is false for every listed day. The investment card shows "x of 30 complete days" and the count per cause (display only).

## How do I judge the old against the new hold rule? (`hold_gate_comparison` block)

The block compares, read only, the old hold value (per-quarter cap summed) with the new cumulative one (option `hold_value_cumulative`). With the option off it reports `available: false` and records nothing. With it on, `latest_decisions` lists the latest hold-gate decisions: `ts`, `old_value_eur`, `new_value_eur`, `threshold_eur` (the 0.02 EUR write hurdle), `old` and `new` (each with `write`, `worthy` and `worthy_hypothetical`), `worthy_real`, `differs`, `driver`, `outcome` and `reason` and the physical result `reserve_readback_pct`, `discharge_w_max` and `soc_pct_min`. Each decision also has `hold_level_pct` (the reserve level the hold wrote, `null` for days stored before it existed) and `discharge_kwh` (discharge counted for that hold). `driver` is `none` when nothing was written, `old` when the old rule would have written too and `new` when only the new rule lets the write through. `outcome` is `written` (the gate passed and the reserve is written), `refused` (the gate refused the hold: `reason` is `hold_last_slot_reserved` or `hold_budget_spent`), `skipped` (the write gate skipped it: `reason` is `hold_too_short`, `hold_below_min_benefit` or `hold_benefit_unknown`) or `no_write_needed` (the hold is already in place; `reason` is `null`). Refused and no-write rows are recorded once per window and reason, not on every refresh, and carry no physical samples. Days stored before these keys existed have no `outcome` and `reason`. Each decision also has `hysteresis_held`: `true` when the hold was worthy for the last plan slot only because of the hysteresis of option `financial_hold_hysteresis` (the benefit stayed at EUR 0.05 or more after the hold had reached EUR 0.10 in the same window), otherwise `false` (always `false` with that option off). The physical fields come from the 1 s sampler (option `execution_post_stop_peak_shadow`); without it they stay `null`, never 0. `today` and `recent_days` hold one record per local day: `decisions`, `differing` (old and new outcome differ), `settled_old_eur` and `settled_new_eur` (the day's settled holds from the hold settlement, valued by `settle_hold` with the same prices, wear and efficiency: the old rule on the whole hold quantity, the new rule on the quantity left by the cumulative budget; `null` while no hold of the day is settled, with `settled_holds` and `unsettled_holds` counting the holds), `discharge_kwh_hold` (discharge while an executed hold is open, the reserve readback is at or above the hold level minus 1 pp and the reserve is binding, i.e. at or above the SoC minus 1 pp; unknown readback or SoC and the first 60 s of a hold count as hold), `discharge_kwh_above_reserve` (discharge in an open hold window while the reserve lies more than 1 pp below the SoC, so the reserve did not bind; not counted by the flag; `0` in days stored before it existed), `discharge_kwh_gap` (discharge in a still open window after the reserve was released, so not hold discharge), `discharge_kwh_hold_peak` (the largest discharge of one hold of the day; `null` in days stored before it existed) and `flags`. The window closes as soon as a financial hold ends. The flags are `below_reserve` (any minute with SoC below the active reserve), `soc_at_or_below_protection` (SoC at or below 10 %), `hold_discharge_above_leak` (discharge of one single executed hold, `discharge_kwh_hold_peak`, above the 0.1 kWh leak threshold; the day sum `discharge_kwh_hold` is informative only and is the fallback for days stored before the peak existed) and `new_rule_worse` (the new rule settled more than EUR 0.10 below the old one). A flag is `null` when its input is unknown. The day records are kept for 60 days and survive a restart. Diagnostics only: no write, no notification and no entity.

## Rollback criteria for `hold_value_cumulative` (D-0552)

The option `hold_value_cumulative` goes off at once on ANY of the five criteria below. Each row names the diagnostics field that shows it. A ±20 % load forecast deviation on 31-12 and 1-1 is no trigger (D-0579).

| # | Criterion: the option goes off at once on | Diagnostics field |
| --- | --- | --- |
| 1 | One minute below the emergency reserve or the 10 % floor | `hold_gate_comparison` flags `below_reserve` and `soc_at_or_below_protection` (`today` and `recent_days`); the `write_budget_shadow` figure `reserve_or_floor_violations` (expected 0) |
| 2 | Discharge during an executed hold that is attributable to the new cumulative path | `hold_gate_comparison` flag `hold_discharge_above_leak` (judged per hold: `discharge_kwh_hold_peak`; `discharge_kwh_hold`, `discharge_kwh_gap` and `discharge_kwh_above_reserve` are informative), and the `write_budget_shadow` figure `hold_discharge_violations` (expected 0) |
| 3 | A day result of the new rule more than EUR 0.10 worse than the old rule, or a wrong hold decision | `hold_gate_comparison` flag `new_rule_worse` (`settled_old_eur` minus `settled_new_eur` above EUR 0.10), the `differing` counter and `latest_decisions` (`differs`, `driver`, `outcome`, `reason`), and the `hold_value_shadow` block |
| 4 | A missed charge or discharge action | `dispatch_gap_records` and the day's `missed_execution_eur` with `finance_days.recurring_faults`; there is no dedicated missed-action flag, so it is judged from the plan and execution evidence |
| 5 | A new error or warning line from the new path | `log_summary` (counts and the last masked messages of the integration log) |

Criteria 1 to 3 are flags and counters of the day records; read `null` as unknown, not as clear. Criteria 4 and 5 need a comparison with the days before the option was switched on.

## No quarter opened for a published grid charge

**Why did a planned grid charge start nothing?** When a published, executable grid_charge target covers the current time but no quarter is open, the control events (`branch: refresh`) and the dispatch gap records (`kind: quarter_not_opened`) carry the named reason `quarter_not_opened`, with the plan id, the window and the SoC. The bare token `legacy_charge_arm_not_executable` (and `no_commands` in the safety decision) is still recorded as before; the new reason comes in addition, so existing readers keep working. The option `named_refusal_no_open_quarter` (page *Trading and battery economics*) switches the extra record off. Mode: on by default, as a diagnostic; nothing here changes a write.

## Why was a small grid charge not planned near a full battery?

**Why does a planned grid-charge quarter show as a hold with `grid_charge_below_headroom`?** With the option `plan_rows_suppress_charge_near_full` on (page *Control mode and permits*; Mode: off by default), the plan series (`lp_series` rows, field `reason`) and the published rows turn a grid_charge row of at most 0.5 kWh, or of more grid energy than the headroom, into a hold while the battery headroom is 1.0 kWh or less, and keep doing so until it is 1.25 kWh. With the option off the reason never appears.

## Which inputs did the EV plan use? (`ev_plan_inputs` block)

`ev_plan_inputs.days` lists, newest first, one record per planning day (the last 7 days, kept in memory): `audi_soc_pct`, `plugged_in`, `wanted_soc_pct`, `available_min` and `learned_avg_kwh`. Each has `value`, `source` and `reason`. A missing input has `value` null, `source` `none` and a named `reason` (for example `soc_unavailable`, `no_soc_entity`, `plug_state_unknown`, `no_learned_sessions` or the plan reason); it is never shown as 0. `learned_avg_kwh` (source `ev_sessions`) is the learned average daily use, recorded only for comparison: it never decides the planned EV charge (`learned_average_leads` is always false in the executed plan). `days_recorded` counts the days. Reporting only: no plan, battery or charger behaviour uses it.
