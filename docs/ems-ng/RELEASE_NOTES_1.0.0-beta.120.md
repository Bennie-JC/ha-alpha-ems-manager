# Release notes 1.0.0-beta.120

Programme line beta.120 on top of 1.0.0-beta.119. The climate automation switches and the EV departure time move from duplicated configuration entities into the options, and the duplicate entities are removed.

1.0.0-beta.120 is a full release (Latest, prerelease false).

No new inverter register is written and no cutoff or threshold is changed by this part of the release. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options

An absent key resolves to the default named here; an explicit stored value stays.

- New: `climate_central_on` (default `true`: automatic climate control allowed) and `climate_excluded_rooms` (default empty: no room excluded). Both are set on the Climate automation page of the options flow.
- Migration: on the first start after the update, a missing key is filled from the stored climate switch values (the central switch and the per-room switches), in one options update. A key that is already set is never overwritten, and a second start changes nothing.
- `ev_departure_time` stays an option; only its duplicate entity is removed.

### Options that default to ON

These options are on unless you set them off; each is a P0 fix or a coordinator decision, and each has a switch to turn it off. The defaults below are the constants in `const.py`.

- `financial_hold_slot_protection` (#5363, #5364): the last financial plan slot is kept for a day-long hold, and a reserve raise is written once after the last charge.
- `financial_cap_reserve_at_soc` (#5361, #5368): a financial backup reserve is never held above the live SoC.
- `financial_hold_hysteresis` (#5369, #5371, #5373, #5375): the last-slot hold gate is entered at EUR 0.10 and left below EUR 0.05.
- `planner_cap_rows_on_achievable_power` (#5234): planned charge and discharge rows are capped on the achievable power.
- `boiler_draw_lp_consistent` (#5316): the boiler plan converts the learned heat rate with the LP's own factor.

### Options that default to OFF

- `learning_skip_external` (#5243), `learning_skip_infeasible_plan_days` (#5337), `holiday_period_day_type` (#5301), `reserve_slot_requires_grid_charge` (#5328) and `export_campaign_min_kwh` (0.0 = off, #5171): no behaviour change until you switch them on.

### Other changes

- 10 diagnostics-level sensors are disabled by default for new installs (#5356); the sensor registry is not changed for existing installs.
- Record-only additions: learning journal, deviation journal, day-part solar error, load error by driver, and the `backup_reserve.unprotected_valuable_hold` diagnostics. See the changelog for the full list.

## Diagnostics and display changes

- `grid_margin_single_count` (PR #5351): counts the grid-charge margin once. Default False (`DEFAULT_GRID_MARGIN_SINGLE_COUNT`); with the option off the plan is not changed.
- `execution_stop_on_live_hold` (PR #5374): not a new option. It shipped in beta.114 and is unchanged, default False (`DEFAULT_EXECUTION_STOP_ON_LIVE_HOLD`). beta.120 only adds a scenario test that a running charge is stopped within one tick when the plan turns hold.
- Load forecast bias (PR #5325): a base-load-basis bias is published next to the current one, and the current figure is labelled 'including flexible consumers'.
- `load_forecast_metric.since_install` (PR #5300): a new diagnostics block that judges the load forecast over the first 24 h after an install.
- Planned power (PR #5372): the planned-power display follows the executing target through the quarter tail and while a command runs.
- Diagnostics `sensor_states` (PR #5332): only sensors that setup actually created are reported, so three false fault entries are gone.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof; 2027 items stay synthetic until proven on live data.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: this change touches no price, tariff or finance code)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (entities: the entity contract, entity set and registry cleanup tests cover the removed entities; the entity total is 59)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## What changed for you

These configuration entities were duplicates of options and are removed. Their registry entries are deleted on the first start; the settings live in the options flow only.

- `switch.alpha_ems_automatic_climate_control` (unique id `{entry_id}_climate_auto`): now the option `climate_central_on` on the Options, Climate automation page.
- `switch.alpha_ems_{room}_auto_control`, one per airco (unique id `{entry_id}_room_auto_{room_id}`): now the option `climate_excluded_rooms` on the same page.
- `time.alpha_ems_ev_departure_time` (unique id `{entry_id}_ev_departure_time`): now the option `ev_departure_time` on the EV options page.
- `switch.alpha_ems_ev_charge_now` stays.

Dashboards and automations that use the removed entity ids must be changed to use the options instead. A manual block and the observer keep working as before. The entity total in the docs goes from 61 to 59 (the per-airco switches were never in that count).

## Duplicate sensors disabled by default (#5314)

Three sensors that duplicate another one are disabled in the entity registry (`disabled_by=integration`) on new and existing installations. Nothing is deleted. A one-off migration at setup disables the existing entries only when they are enabled (a user-disabled entry is untouched) and never runs twice, so a sensor you re-enable stays enabled.

| Disabled entity id (default pattern) | Key | Use instead |
| --- | --- | --- |
| `sensor.alpha_ems_measured_load_so_far` | `measured_load_so_far` | `sensor.alpha_ems_actual_load_so_far` |
| `sensor.alpha_ems_economic_value` | `economic_value` | `sensor.alpha_ems_net_return_after_wear` |
| `sensor.alpha_ems_ng_destination_explanation` (only with the EV shadow joint option) | `ng_destination_explanation` | `ev_status`, `ev_connection_status` |

Kept because the dashboard reads them: `outage_mode`, `outage_status`, `outage_state` (`dashboard/generator.py` `_OUTAGE_KEYS`) and `ev_status`, `ev_connection_status`. The diagnostics `economic_value` key (coordinator value) is unchanged. No register is written; the 10 % cutoff is untouched.

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- Do not update during the night charge window (02:15-05:00 UTC).
