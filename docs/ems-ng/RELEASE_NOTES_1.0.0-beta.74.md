# Release notes 1.0.0-beta.74

Every point below is proven by synthetic tests only. None of it is yet proven on a live installation; synthetic proof and real-world proof stay separate. The test names are given as file followed by test name.

Points: (a) self-adjusting marginal wear cost, (b) quarter battery energy from the flow meter, (c) safety, unchanged. Later fixes are in Point e.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; the wear change is under "Point a" below)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py; the outage and emergency-reserve test sets are unchanged, see "Safety" below)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Point a: Self-adjusting marginal wear cost

Proof level: synthetic test only, not yet proven on a live installation.

### #2871: Self-adjusting marginal wear cost from observed cycle use

The marginal wear cost now follows how much the battery is really used, because
calendar ageing limits the life of a lightly used battery.

    factor = clamp(cpy_est / (expected_life_cycles / calendar_life_years), marginal_wear_floor, 1)

`cpy_est` is the estimated number of cycles per year. It starts from a 14-day
prior of 1 cycle per day and moves to the measured use as days of data
accumulate. The factor scales the base marginal wear value.

New options:

- `calendar_life_years` (default 15).
- `marginal_wear_floor` (default 0.25).

New fields in the `wear_cost` diagnostics block: `unit` (`eur_per_kwh_discharged_dc`),
`value`, `base_value`, `marginal_factor`, `cpy_est`, `days_of_data`,
`calendar_life_years`, `marginal_wear_floor`, `expected_life_cycles`,
`capacity_kwh`, `value_per_kwh_throughput` and `cost_per_full_cycle`.
The old diagnostics field `usage_ratio` is removed.

Behaviour change: without history the prior is 365 cycles per year, so with the
default 10000 expected life cycles the factor is about 0.55 (365 / (10000 / 15)),
not 1. The marginal wear value is therefore lower than before until the
measured use reaches the calendar rate.

The dispatch hurdle stays max(margin, wear), not a sum.

Tests:

- tests/ems/test_lp_calendar_marginal_wear.py `test_low_observed_use_makes_the_lp_charge_and_the_plain_average_does_not`
- tests/ems/optimizer/test_wear_derivation.py `test_calendar_marginal_factor_clamps_and_is_total`
- tests/ems/optimizer/test_wear_derivation.py `test_cpy_scales_the_average_by_the_calendar_factor`
- tests/ems/optimizer/test_wear_derivation.py `test_calendar_options_apply_and_bad_values_use_the_defaults`
- tests/ems/insight/test_wear_exposure_restart.py `test_cycles_per_year_estimate_blends_the_prior_until_fourteen_days`
- tests/test_ems_bridge.py `test_every_reader_returns_the_same_wear_for_the_same_state`
- tests/test_ems_bridge.py `test_wear_cpy_est_is_the_prior_without_days`
- tests/test_ems_bridge.py `test_wear_cpy_est_blends_the_prior_below_fourteen_days`
- tests/test_insight_missed_wiring.py `test_day_close_uses_the_learned_usage_ratio_like_the_other_readers`
- tests/test_diagnostics.py `test_wear_cost_block_shape_and_value`
- tests/test_diagnostics.py `test_wear_cost_cpy_est_is_the_prior_with_little_history`

## Point b: Quarter battery energy from the flow meter

Proof level: synthetic test only, not yet proven on a live installation.

### #2855 and #2856: Quarter battery power and energy from the battery flow meter, SoC cross-check

Quarter battery power and energy now come from the battery flow meter. Each
quarter carries a coverage figure and a reason, and no value is carried
forward over a gap. The SoC cross-check sets `soc_mismatch`. Merged in b077b6c.

Tests:

- tests/ems/insight/test_battery_flow_meter.py `test_resolve_quarter_measurement_integrates_charge_minus_discharge`
- tests/ems/insight/test_battery_flow_meter.py `test_resolve_quarter_measurement_reasons`
- tests/ems/insight/test_battery_flow_meter.py `test_step_from_4_to_10_kw_gives_the_integral_not_the_instant_mean`
- tests/ems/insight/test_battery_flow_meter.py `test_one_held_sample_and_a_long_gap_are_not_measured`
- tests/ems/insight/test_evidence_sections.py `test_soc_cross_check_flags_the_beta72_export_quarter`
- tests/ems/insight/test_evidence_sections.py `test_soc_cross_check_accepts_conversion_loss`
- tests/ems/insight/test_evidence_sections.py `test_soc_cross_check_floor_covers_small_deltas`
- tests/ems/insight/test_evidence_sections.py `test_history_entry_carries_cross_check_and_never_changes_the_value`
- tests/ems/insight/test_evidence_sections.py `test_history_entry_unmeasured_quarter_has_reason_and_no_mismatch`
- tests/ems/insight/test_plan_execution.py `test_a_single_sample_quarter_is_low_coverage_not_held_forward`
- tests/ems/insight/test_plan_execution.py `test_early_stopped_quarters_are_unmeasured_with_a_reason`
- tests/ems/insight/test_plan_execution.py `test_values_come_from_the_meter_and_ignore_the_instant_samples`
- tests/ems/insight/test_plan_execution.py `test_coverage_exactly_at_the_minimum_is_measured`
- tests/ems/insight/test_plan_execution.py `test_hold_counters_wait_for_resolve_and_follow_the_meter`
- tests/ems/test_plan_execution_runner_wiring.py `test_both_orders_give_identical_traces`
- tests/ems/test_plan_execution_runner_wiring.py `test_closed_trace_without_a_flow_meter_has_no_value_and_a_reason`
- tests/ems/test_plan_execution_runner_wiring.py `test_unplanned_quarter_reaches_wear_exposure_only_once_resolved`

## Point d: Dispatch mode per situation

Proof level: synthetic test only, not yet proven on a live installation.

The hold is no longer always mode 2. The situations are full hold, hold and
store PV, normal self-consumption and emergency reserve (the hold at the
effective write floor). A PV-storing hold is written in mode 1 (power 0, cutoff
at the floor) only while the mode-1 gate is open, no outage is active and the
SoC is above the mode-1 floor refusal; otherwise it is the mode-2 hold. Full and
reserve holds stay mode 2, and an outage never selects mode 1. Arm, renewal,
enforcement and diagnostics follow the chosen mode. The mode-1 behaviour for a
0 W hold is unconfirmed on the device. The community dispatch page
(https://projects.hillviewlodge.ie/alphaess/#dispatch) is not official AlphaESS
documentation, and the official V1.2 document is not in the repository. See
[`ALPHAESS_DISPATCH.md`](ALPHAESS_DISPATCH.md).

The amount of PV exported during holds is measured separately from Home Assistant history and reported in the post-install report; installation data is not stored in the repository.

Tests:

- tests/test_dispatch_mode_situations.py `test_hold_store_pv_is_mode_1_not_executable`
- tests/test_dispatch_mode_situations.py `test_hold_at_reserve_floor_differs_from_store_pv`
- tests/test_dispatch_mode_situations.py `test_synthetic_model_mode_2_stores_nothing_mode_1_stores_to_headroom`
- tests/test_floor_hold_renewal_mode1.py `test_mode_choice_follows_gate_and_floor_refusal`
- tests/test_floor_hold_renewal_mode1.py `test_full_and_reserve_holds_stay_mode_two`
- tests/test_floor_hold_renewal_mode1.py `test_an_outage_never_selects_mode_one`
- tests/test_floor_hold_renewal_mode1.py `test_renewal_of_a_mode_one_hold_writes_mode_one`
- tests/test_floor_hold_renewal_mode1.py `test_a_gate_closed_after_the_arm_makes_the_renewal_mode_two`

## Point e: Fixes merged after the first notes

Proof level: synthetic test only, not yet proven on a live installation.

### #2857: Quarter battery energy from the counter delta

When both the battery charge and the discharge energy counters are configured,
the quarter battery energy is now the difference of the counter readings over
the quarter (last reading minus the last reading of the previous quarter). It
is preferred over the integrated flow meter value. A negative difference is a
counter reset and is not used; a missing boundary reading or an unavailable
counter falls back to the integrated value, and the trace and evidence carry a
`counter_reason`. Reason: a counter is a direct energy measurement and is more
exact than integrating power samples.

Upgrade impact: nothing is stored differently and learned data is kept. With
only one counter, or none, the behaviour of Point b stays as it was.

Tests:

- tests/ems/insight/test_counter_side.py `test_quarter_delta_is_last_reading_minus_previous_quarters_last`
- tests/ems/insight/test_counter_side.py `test_quarter_delta_negative_is_a_reset`
- tests/ems/insight/test_counter_side.py `test_quarter_delta_missing_boundary_or_unavailable_counter`
- tests/ems/insight/test_plan_execution.py `test_counter_delta_is_preferred_over_integrated_and_reasons_fall_back`
- tests/ems/insight/test_plan_execution.py `test_runner_counter_delta_only_when_both_counters_configured`

### #2865: Release a floor hold written on an unknown command

A floor hold that was written while the command was unknown is now released
once the known plan step is a discharge that stays above the floor over the
horizon. Before, such a hold could stay in place although the plan discharges
above the floor. The release needs the command, the battery capacity and the
horizon; when the capacity is unknown the hold is kept, which is the safe side.

Upgrade impact: the new inputs are optional and default to the old behaviour;
no stored data changes.

Tests:

- tests/test_floor_hold_release_above_floor.py `test_floor_hold_needed_known_discharge_step`
- tests/test_floor_hold_release_above_floor.py `test_floor_hold_needed_end_soc_boundary_and_unknown_capacity`
- tests/test_floor_hold_release_above_floor.py `test_hold_written_on_unknown_command_is_released_on_known_discharge`

### #2868: Weather challenger load forecast under flexible loads

With flexible loads configured, the weather challenger load forecast was not
remembered or scored. It is now remembered and scored into the trend day, never
into the gate. A day is marked as split, and the champion and the challenger are
each scored on their own finite rows with their own sample count; a side
without enough rows is skipped, and a missing challenger value is stored as NaN
(and read back from a JSON null). The scored-quarters count in the diagnostics
uses the champion count. Reason: the challenger could not be judged for
installations with flexible loads.

Upgrade impact: stored days without the split marker are read as before, and an
old day gives no challenger sample. Without flexible loads the stored bytes are
unchanged. Learned data is kept.

Tests:

- tests/ems/forecast/test_load_challenge.py `test_split_marker_defaults_off_and_is_written_only_when_true`
- tests/ems/forecast/test_load_challenge.py `test_non_flex_stored_bytes_are_unchanged`
- tests/ems/forecast/test_load_challenge.py `test_scores_split_scores_each_side_on_its_own_finite_rows`
- tests/ems/forecast/test_load_challenge.py `test_record_trend_split_mixed_day_records_each_side_with_its_own_n`
- tests/ems/forecast/test_load_challenge.py `test_old_unmarked_day_records_the_champion_only`
- tests/ems/forecast/test_load_challenge.py `test_nan_and_marker_round_trip_through_json_and_null`
- tests/test_ems_runtime_learned.py `test_flex_both_forecasters_score_into_the_trend_day_never_the_gate`
- tests/test_ems_runtime_learned.py `test_flex_champion_only_stores_nan_challenger_and_counts_for_the_champion`
- tests/test_ems_runtime_learned.py `test_non_flex_gate_day_is_stored_without_marker_or_nan`
- tests/test_diagnostics_ems.py `test_scored_quarters_counts_every_champion_quarter_of_a_split_day`
- tests/test_forecast_trend_setup_reload.py `test_split_trend_day_with_nan_survives_persist_restore_and_reload`
- tests/test_load_source_weather.py `test_challenger_dict_holds_p50_under_flexible_roles`

### #2883: Grid-outage phase-voltage discovery ignores protection limits

The automatic search for the three grid phase voltages no longer picks
over-voltage and under-voltage protection set-point sensors (`ovp`, `uvp`).
They carry a phase token but are limits, not the measured voltage, and made the
search ambiguous. When several candidates remain for a phase, the one named
`grid` wins. Only the way the phase-voltage source is found changes. Operating
mode 2 is not a source, and the outage rules are unchanged.

Upgrade impact: a manually set phase voltage still wins; no stored data changes.

Tests:

- tests/test_alphaess_recognition.py `test_discover_phase_voltages_ignores_limits_and_breaks_ties`
- tests/test_outage_source_resolution.py `test_fallback_finds_three_grid_voltages_and_reports_source`
- tests/test_outage_source_resolution.py `test_manual_phase_voltages_win`
- tests/test_outage_source_resolution.py `test_no_phase_voltage_entity_stays_empty`

### #2877 repair: URL literal removed from dispatch.py

The URL literal in `dispatch.py` is replaced by a reference to the document by
name, because modules must not contain URL literals. No behaviour changes.

## Safety (release gate conditions)

Proof level: synthetic test only. These conditions are unchanged by this release.

1. Outage detection keeps the phase-voltage source; work mode 2 is not enabled as a source. #2883 only changes how the phase-voltage source is found (protection-limit sensors are ignored); operating-mode 2 is not a source. Tests: tests/test_coordinator_outage_state.py `test_discovered_phases_are_the_default_source`, tests/test_coordinator_outage_state.py `test_one_zero_phase_with_a_bad_work_mode_never_confirms`, tests/ems/outage/test_outage_const.py `test_ups_is_not_a_default_bad_work_mode`.
2. Outage behaviour is unchanged and not weakened: no write limits discharge, a hold stops at once, and the only floor is the inverter cutoff. The emergency-reserve and outage test sets are unchanged. Tests: tests/test_outage_gate.py `test_the_gate_refuses_a_hold_and_makes_no_service_call`, tests/test_outage_gate.py `test_a_running_hold_is_stopped_exactly_once`, tests/test_floor_hold_outage_no_raise.py `test_confirmed_outage_is_protection_floor_max_readback`.
3. Reserves 30 % normal, 40 % winter, the weather reserve and the 10 % inverter cutoff are unchanged; stored options, API keys and learned data are kept. Tests: tests/test_reserve_rule_matrix.py `test_upgrade_keeps_the_reserve_options_and_raises_no_enforcement_issue`, tests/test_beta6_upgrade.py `test_the_stored_configuration_is_untouched`, tests/test_beta6_upgrade.py `test_the_learned_history_is_read_back_intact`.

## Upgrade notes

The diagnostics field `usage_ratio` in the `wear_cost` block is removed; read `cpy_est` and `marginal_factor` instead. Two new options with defaults: `calendar_life_years` (15) and `marginal_wear_floor` (0.25). The fixes of Point e add optional inputs and a stored split marker that default safely; learned data is kept. Nothing else changes: reserves, stored options, API keys and learned data stay as they are.

## Known limitations

- Live proof follows after installation. The synthetic and the live sections stay separate.
- The marginal wear factor needs days of data; until then the 14-day prior applies.
