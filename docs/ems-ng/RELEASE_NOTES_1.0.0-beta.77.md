# Release notes 1.0.0-beta.77

Every point below is proven by synthetic tests only. None of it is yet proven on a live installation; synthetic proof and real-world proof stay separate, and all proof stays synthetic until the post-install check. The test names are given as file followed by test name.

Points: (a) grid-outage detection reacts to phase-voltage changes and finds YAML-registered sensors, (b) fixes to holds, charge runs, campaigns and the quarter boundary, (c) a per-charge net-benefit gate and clearer money figures, (d) safety.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; this release adds a per-charge net-benefit gate and shows the cash result and the stored-energy value as separate figures)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py; the emergency-reserve test sets are unchanged, see "Safety" below)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## What changed

Each line names the issue and the merged pull request. A line is under Fixed only when its pull request changed production code.

### Fixed

- Grid outage: detection now also runs when a phase voltage changes, not only on the periodic refresh. A running hold stops within seconds of a confirmed outage, and the grid-outage binary sensor follows the voltage events. (#2941)
- Grid outage: discovery uses the states scope also when the SoC entity's registry entry has no device and no config entry (a YAML platform with a unique id). (#2930, PR #2931)
- The execution trace closes each quarter with the SoC of the sample that opens the next one. (#2926, PR #2928)
- The hold execution closes each quarter with the SoC of the tick that opens the next one. (#2927, PR #2929)
- The explicit-hold floor hold is no longer released at a quarter boundary while the LP row is stale; a bounded grace applies, and a confirmed outage gets none. (#2899, PR #2936)
- A campaign that realised a charge is no longer closed as `Canceled 0.00`: the close is judged on the measured battery energy. (#2904, PR #2935)
- A skipped plan round (`no_forecast` and other input skips) is retried a limited number of times instead of waiting for the next quarter. (#2924, PR #2934)
- Quarter-boundary bookkeeping is isolated per step, so a failing step can no longer block the plan refresh; a watchdog forces a refresh when no round ran in the quarter. (#2923 and #2925, PR #2938)
- The charge command clamp uses the planner charge-power margin and the learned limit. (#2901, PR #2942)
- When the EMS releases its own floor hold, a receipt is recorded, so a stale read-back after the release is treated as its own, not foreign. (#2900, PR #2940)
- The post-arm observation timer is cancelled when the coordinator shuts down on unload or reload. (#2937, PR #2939)

### Added

- Option `min_charge_net_benefit_eur` (minimum expected net benefit per planned grid charge, default 0.02, range 0 to 5, 0 switches it off) and its pure function. (#2902, PR #2933)
- The net-benefit gate is applied to planned grid-charge runs: a marginal charge is dropped and the explanation says why. PV charges and recovery charges are never blocked. (#2907, PR #2944)

### Changed

- The net-return sensor and the insight report show the cash result and the stored-energy value as separate labelled figures with their sum. EN and NL diagnostics docs are updated. (#2906, PR #2932)

## Tests

- tests/test_outage_voltage_step.py `test_voltage_drop_stops_hold_and_nothing_limits_discharge`
- tests/test_outage_voltage_step.py `test_hold_not_renewed_while_outage_active_and_cutoff_untouched`
- tests/test_outage_voltage_step.py `test_short_dip_releases_hold_and_returns_to_normal_unconfirmed`
- tests/test_outage_voltage_step.py `test_grid_recovery_from_voltage_events_alone`
- tests/test_outage_source_resolution.py `test_registered_yaml_anchor_without_device_uses_states_scope`
- tests/ems/insight/test_plan_execution.py `test_quarter_closes_with_the_soc_of_the_opening_sample`
- tests/test_floor_hold_explicit_row.py `test_stale_hold_row_at_quarter_start_keeps_the_hold`
- tests/test_floor_hold_explicit_row.py `test_confirmed_outage_gets_no_grace`
- tests/test_campaign_battery_kwh.py `test_zero_objective_with_measured_energy_is_not_canceled`
- tests/test_ems_skip_retry.py `test_first_skip_schedules_one_retry`
- tests/test_quarter_boundary_resilience.py `test_failing_step_still_requests_refresh_and_warns`
- tests/test_quarter_boundary_resilience.py `test_watchdog_forces_a_refresh_when_no_round_ran_this_quarter`
- tests/test_charge_reported_cap.py `test_stage_b_intent_clamps_to_the_plan_built_with_the_planner_limit`
- tests/test_floor_hold_renewal_mode1.py `test_release_of_an_active_hold_notes_a_receipt`
- tests/test_beta47_observation.py `test_shutdown_cancels_a_pending_observation_handle`
- tests/ems/test_optimizer_margins.py `test_zero_and_tiny_net_benefit_are_rejected_at_the_default`
- tests/test_ems_bridge.py `test_marginal_net_zero_grid_charge_is_not_scheduled_and_says_why`
- tests/test_ems_bridge.py `test_pv_charge_is_never_blocked`
- tests/ems/insight/test_report.py `test_report_shows_cash_stored_value_and_sum`

## Safety (release gate conditions)

Proof level: synthetic test only.

1. No write limits discharge during a grid outage, also when the outage is detected from a phase-voltage change. Tests: tests/test_outage_voltage_step.py `test_voltage_drop_stops_hold_and_nothing_limits_discharge`.
2. A running hold is stopped within seconds of a confirmed phase-voltage drop. The voltage step runs only when a phase crosses the outage threshold or at most once per 3 seconds, runs no solve and no refresh, and stops through the same outage stop as before. A hold is not renewed while an outage is active.
3. The inverter's own discharge cutoff and the reserves are unchanged and are not written by the EMS.
4. Operating-mode 2 is not an outage source. The discovery change for YAML-registered sensors only widens where the phase voltages are found.
5. The faster outage reaction works only while Home Assistant itself runs, and does not help when Home Assistant loses power.

## Upgrade notes

No option migration. Stored options and learned data stay as they are. The new outage voltage listener needs no setting; it follows the effective phase-voltage sensors, and a manual phase choice from beta.76 still wins over discovery. The new option `min_charge_net_benefit_eur` has a default and is stored only when you change it. Reserves, API keys and learned data are unchanged.

## Known limitations

- All proof is synthetic until the post-install check. The synthetic and the live sections stay separate.
- Outage detection needs all three phase-voltage sensors, found by discovery or chosen in the options form.
- The physical outage test is not done; it needs the director's consent.
