# Release gate evidence 1.0.0-beta.72

Evidence per gate point. Synthetic evidence (tests with synthetic values, run in CI and locally) is kept separate from practice evidence (observed on an installed system). Practice evidence is collected only after installation, so every practice item is "not yet observed". Every test named here is a synthetic test. The CI reference per item is a pointer to the run on the release PR head, not a claim about its outcome.

PR numbers are the merged PRs on the programme branch. Test ids are `file::test`.

## Point 1: the reserve is enforced physically, also after a restart and when idle

PRs: #2522 (restart gate), #2598 and #2561 (floor hold), #2513 and #2583 (manual minimum), #2573, #2581, #2586 (one resolved floor), #2540 diagnostics.

Synthetic evidence:

- `tests/test_reserve_gate_restart_round_trip.py::test_no_plan_or_command_until_the_reserve_attempt_completes`
- `tests/test_floor_hold_reserve_floor.py::test_renewal_after_restart_never_writes_below_the_reserve`
- `tests/test_floor_hold_gate_independent.py::test_floor_hold_is_sent_while_the_gate_is_closed`
- `tests/test_single_floor_reserve_on.py::test_all_four_floors_are_one_value`
- `tests/test_battery_plan_reserve_floor.py::test_plan_clamps_on_the_resolved_floor`
- `tests/test_plan_projection_reserve_floor.py::test_floor_follows_write_floor`

Practice evidence: not yet observed (SoC held at the floor after an HA restart and while idle).

## Point 2: one export rule, and no shadow evidence in active mode

PRs: #2572, #2564, #2554.

Synthetic evidence:

- `tests/ems/test_lp_export_gate.py::test_active_with_everything_clear_is_open`
- `tests/test_planner_export_gate_wiring.py::test_closed_export_gate_reaches_the_next_problem`
- `tests/test_net_export_command_path.py::test_a_closed_gate_refuses_with_its_own_reason`

Practice evidence: not yet observed.

## Point 3: every options step keeps stored settings and API keys

PRs: #2570 (helper), #2556 (emergency), #2584, #2588, #2593, #2600.

Synthetic evidence (one test per step group):

- `tests/test_options_merge.py::test_absent_keeps_stored`
- `tests/test_options_merge.py::test_redacted_never_overwrites`
- `tests/test_options_page_keys.py::test_moved_keys_keep_their_value_when_a_basis_page_is_saved`
- `tests/test_options_tariff_keep.py::test_economics_absent_fields_keep_stored_values`
- `tests/test_options_tariff_keep.py::test_supplier_absent_keeps_supplier_contract_and_user_terms`
- `tests/test_options_tariff_keep.py::test_supplier_advanced_absent_fields_keep_stored_values`
- `tests/test_options_control_keep.py::test_absent_optional_keys_are_kept`
- `tests/test_options_terms_keep.py::test_absent_override_keeps_the_other_stored_override_and_vat`

Practice evidence: not yet observed (open and save each options step on an installed system, settings and keys unchanged).

## Point 4: the winter reserve reaches the planner, and a replan follows within one quarter

PRs: #2547, #2560, #2567.

Synthetic evidence:

- `tests/ems/test_emergency_reserve_risk.py::test_normal_and_winter`
- `tests/ems/test_emergency_reserve_risk.py::test_warning_levels`
- `tests/ems/test_emergency_reserve_risk.py::test_announced_and_highest_wins`
- `tests/ems/test_emergency_reserve_runtime.py::test_season_follows_the_temperature_of_each_step`
- `tests/test_ems_season_replan.py::test_season_change_replans_once_between_rounds`
- `tests/test_ems_season_replan.py::test_oscillation_gives_at_most_one_replan_per_dwell`

Practice evidence: not yet observed.

## Point 5: wear only on extra throughput, plus the export threshold

The objective includes derived wear (once per cycle), losses and an uncertainty margin. Export at 0.3515 against self-consumption at 0.345 chooses self-consumption.

PRs: #2568, #2597, #2549, #2569, #2590, #2563, #2574, #2599.

Synthetic evidence:

- `tests/ems/optimizer/test_export_vs_self_consumption.py::test_margin_001_gives_no_export_and_the_battery_serves_the_load`
- `tests/ems/optimizer/test_export_wear_incremental.py::test_a_wear_is_charged_once_per_cycle_not_per_leg`
- `tests/ems/optimizer/test_export_wear_incremental.py::test_c_extra_cycle_export_needs_wear_plus_margin`
- `tests/ems/insight/test_wear.py::test_measured_and_planned_wear_share_the_dc_discharge_basis`
- `tests/ems/optimizer/test_margins_gain.py::test_effective_export_margin_is_the_max_of_flat_and_uncertainty`

Practice evidence: not yet observed.

## Point 6: netting headroom of a partial year is 0 (#2578)

Synthetic evidence (`tests/ems/test_tariffs_marginal_export.py`):

- `test_partial_year_headroom_is_zero_and_full_year_uses_balance`
- `test_partial_year_import_never_grants_headroom`
- `test_partial_year_gives_zero_headroom_but_full_year_subtracts_export`
- `test_year_change_partial_year_has_no_headroom_and_2027_keeps_feed_in`
- `test_price_never_exceeds_import_and_partial_year_passes_through`

Practice evidence: not yet observed.

## Point 7: `insight.year_totals` import and export reasons (#2579)

Synthetic evidence:

- `tests/ems/test_tariffs_year_totals.py::test_statistics_covering_the_start_report_ok_reasons`
- `tests/ems/test_tariffs_year_totals.py::test_meter_without_a_row_at_the_start_names_that_meter`
- `tests/ems/test_tariffs_year_totals.py::test_not_configured_wins_over_the_point_state`
- `tests/ems/test_tariffs_year_totals.py::test_boundary_is_dst_safe_in_summer_and_winter_zones`
- `tests/test_ems_runner_year_totals.py::test_flags_are_wired_from_the_config_entities`
- `tests/test_diagnostics.py::test_insight_year_totals_show_source_and_flag`

Practice evidence: not yet observed.

## Point 8: a running net_export run stops when the reserve rises (#2544)

Synthetic evidence (`tests/test_floor_hold_run_stopped_for_reserve.py`):

- `test_raised_floor_stops_the_run_and_the_hold_takes_over`
- `test_a_lowered_floor_never_changes_a_running_run`
- `test_no_stop_without_a_raise_or_far_above_the_margin`
- `test_a_stop_that_does_not_verify_keeps_the_run_busy`

Practice evidence: not yet observed.

## Point 9: per-day count of plan and reality divergence without a battery command (#2482)

Field doc: `docs/ems-ng/QUARTER_WATCH_FIELDS.md`.

Synthetic evidence:

- `tests/ems/insight/test_plan_execution.py::test_hold_divergence_mixed_day_counts`
- `tests/ems/insight/test_plan_execution.py::test_hold_divergence_threshold_is_exclusive_for_both_counters`
- `tests/ems/insight/test_plan_execution.py::test_hold_divergence_unmeasured_quarter_is_not_divergent`
- `tests/ems/insight/test_plan_execution.py::test_hold_divergence_rolls_over_midnight_and_stays_bounded`
- `tests/test_diagnostics_ems.py::test_plan_execution_block_has_seven_numeric_keys_and_hold_divergence`

Practice evidence: not yet observed.

## Points 10-16 (added by the integration step)

Every test below is a synthetic test; no practice evidence has been observed for any item. Each item carries the same CI reference. This document does not claim that run is green.

### Point 10: wear correction, floor and provenance (#2621, #2622, #2620, #2623, #2624, #2635, #2638, #2643)

PRs: #2679, #2703, #2710, #2707, #2632, #2698, #2711, #2708, #2712.

Synthetic evidence:

- `tests/ems/optimizer/test_wear_derivation.py::test_defaults_give_0_0241_eur_per_kwh_throughput`
- `tests/ems/optimizer/test_wear_derivation.py::test_one_cycle_is_charged_wear_exactly_once`
- `tests/ems/optimizer/test_wear_derivation.py::test_provenance_key_and_unit_string_are_stable`
- `tests/ems/optimizer/test_wear_derivation.py::test_a_stored_value_above_the_derived_one_is_a_binding_floor`
- `tests/ems/optimizer/test_wear_derivation.py::test_a_stored_value_below_the_derived_one_leaves_the_derived_one`
- `tests/ems/optimizer/test_params.py::test_a_stored_value_below_the_derived_one_is_not_applied`
- `tests/test_throughput_cost_default_migration.py::test_a_stored_zero_floor_gives_the_same_value_as_no_option`
- `tests/test_migration_2_10.py::test_a_stored_legacy_default_resolves_to_derived_after_migration`
- `tests/ems/optimizer/test_wear_marginal_model.py::test_factor_monotonic_and_capped`
- `tests/test_ems_bridge.py::test_every_reader_returns_the_same_wear_for_the_same_state`
- `tests/test_diagnostics.py::test_wear_cost_warranty_terms_are_sourced`
- `tests/test_diagnostics.py::test_wear_cost_floor_above_derived_binds`
- `tests/test_diagnostics.py::test_wear_cost_stored_floor_below_derived_is_not_binding`
- `tests/ems/insight/test_wear_exposure.py::test_calendar_ageing_low_usage`
- `tests/ems/insight/test_wear_exposure.py::test_calendar_ageing_under_30_days_has_no_life_figures`
- `tests/ems/insight/test_wear_exposure_restart.py::test_a_restored_window_gives_the_same_days_and_the_same_value`
- `tests/test_options_advanced.py::test_advanced_step_keeps_wear_floor_when_absent_and_on_redaction`

CI: workflow CI run 49946248426 on f636789

Practice evidence: not yet observed.

### Point 11: netting headroom resolver and settlement period (#2667, #2668, #2669, #2670, #2646)

PRs: #2685, #2689, #2700, #2704, #2694.

Synthetic evidence:

- `tests/ems/test_netting_headroom.py::test_ac1_full_history_is_import_minus_export`
- `tests/ems/test_netting_headroom.py::test_ac4_manual_only_when_statistics_missing`
- `tests/ems/test_netting_period.py::test_unset_gives_the_calendar_year`
- `tests/ems/test_netting_period.py::test_a_stored_pair_comes_from_the_option`
- `tests/ems/test_tariffs_netting_cap.py::test_settlement_key_with_default_start_equals_year_key`
- `tests/ems/test_tariffs_marginal_export.py::test_headroom_kwh_overrides_partial_year_and_year_totals`
- `tests/test_ems_bridge.py::test_resolver_headroom_replaces_the_partial_year_zero`
- `tests/test_ems_bridge.py::test_partial_year_ledger_gives_no_budget_and_feed_in_price_everywhere`
- `tests/test_diagnostics.py::test_insight_netting_headroom_fallback_shows_reason`
- `tests/test_diagnostics.py::test_netting_block_has_exactly_the_documented_keys`

CI: workflow CI run 49946248426 on f636789

Practice evidence: not yet observed.

### Point 12: price watch, replan on a new price day, price sensors (#2658, #2659, #2660, #2661, #2662, #2663, #2664)

PRs: #2673, #2675, #2697, #2705, #2687, #2690.

Synthetic evidence:

- `tests/test_price_watch.py::test_new_day_and_changed_value_call_once_each`
- `tests/test_price_watch.py::test_identical_updates_ignored`
- `tests/test_own_price_wiring.py::test_start_price_watch_fills_the_list_the_diagnostics_aggregate`
- `tests/test_ems_price_service.py::test_recheck_replaces_a_corrected_price_once`
- `tests/ems/planner/test_loop.py::test_debounced_event_requests_a_retry_after_the_remaining_wait`
- `tests/test_ems_season_replan.py::test_debounced_event_schedules_exactly_one_retry`
- `tests/test_diagnostics_ems.py::test_price_event_through_the_coordinator_and_a_real_cycle`
- `tests/test_diagnostics.py::test_diagnostics_price_block_carries_the_price_watch`
- `tests/test_price_capability.py::test_next_day_flag_per_target_day_when_both_days_are_published`
- `tests/test_price_current_quarter_reason.py::test_stored_quarters_that_miss_the_current_one_name_their_own_reason`

CI: workflow CI run 49946248426 on f636789

Practice evidence: not yet observed.

### Point 13: 2027 supplier terms (#2640, #2647, #2648, #2649, #2650, #2651, #2652, #2653, #2654)

PRs: #2676, #2681, #2672, #2671, #2666, #2702, #2701, #2692, #2706.

Synthetic evidence:

- `tests/ems/test_tariffs_registry.py::test_zonneplan_2027_is_not_auto_confirmed_from_2026`
- `tests/ems/test_tariffs_registry.py::test_2027_unpublished_components_carry_their_source_and_stay_unpriced`
- `tests/ems/test_tariffs_registry.py::test_confirmed_statutory_rule_with_mismatching_quote_is_rejected`
- `tests/ems/financial_validation/test_catalogue_2027_complete.py::test_2027_profile_is_complete`
- `tests/ems/financial_validation/test_year_transition.py::test_lp_year_change_uses_calculator_prices_of_each_quarters_year`
- `tests/test_ems_runner_tariff_gate.py::test_the_bundled_registry_yields_cases_for_every_pair`
- `tests/test_ems_unconfirmed_market_plan.py::test_unconfirmed_markup_keeps_recovery_but_blocks_arbitrage`
- `tests/ems/test_tariffs_status_check.py::test_missing_unconfirmed_and_ready_are_told_apart`
- `tests/dashboard/test_plan_section.py::test_fallback_card_renders_only_while_tariffs_are_unconfirmed`

CI: workflow CI run 49946248426 on f636789

Practice evidence: not yet observed.

### Point 14: no Home Assistant repair issues for tariffs (#2655, #2656)

PRs: #2686, #2691.

Synthetic evidence:

- `tests/test_registry_source.py::test_no_repair_issue_is_created_for_an_accepted_candidate`
- `tests/test_registry_source.py::test_leftover_repair_issue_is_deleted_at_startup`
- `tests/test_tariff_notice.py::test_removal_deletes_each_retired_id_and_creates_nothing`
- `tests/test_tariff_notice.py::test_the_module_has_no_issue_creating_entry_point`
- `tests/test_registry_notice.py::test_changed_version_keeps_old_profile_and_raises_no_issue`

CI: workflow CI run 49946248426 on f636789

Practice evidence: not yet observed.

### Point 15: floor hold, hold rows, winter window, efficiency parity (#2677, #2629, #2627, #2628, #2630, #2631, #2634, #2636, #2615, #2616, #2617, #2618, #2619, #2637, #2639)

PRs: #2693, #2665, #2633, #2642, #2682, #2695, #2696, #2684, #2625, #2626, #2674, #2678, #2680, #2644, #2657.

Synthetic evidence:

- `tests/test_floor_hold_reserve_floor.py::test_soc_crosses_threshold_mid_quarter_with_idle_control_arms_hold_before_floor_plus_half`
- `tests/test_floor_hold_reserve_floor.py::test_soc_sweep_through_the_band_writes_once_per_direction`
- `tests/test_floor_hold_explicit_row.py::test_explicit_hold_cutoff_is_max_of_write_floor_and_inverter_cutoff`
- `tests/test_floor_hold_explicit_row_restart_idle.py::test_explicit_hold_row_restart_cutoff_not_below_inverter_cutoff`
- `tests/ems/execution/test_hold_execution.py::test_failing_precondition_models_self_consume`
- `tests/test_lp_plan_series.py::test_modelled_hold_row_becomes_self_consume_with_native_discharge`
- `tests/test_hold_plan_execution_scenario.py::test_plan_hold_is_executed_as_a_power_zero_hold`
- `tests/test_battery_plan_lp_parity.py::test_lp_intent_follows_the_real_lp_row`
- `tests/test_lp_efficiency_parity.py::test_sensor_diagnostics_and_lp_agree`
- `tests/ems/test_emergency_reserve_risk.py::test_date_window_makes_a_mild_day_winter`
- `tests/ems/test_emergency_reserve_risk.py::test_winter_to_normal_waits_for_the_dwell_exactly`
- `tests/ems/test_emergency_reserve_runtime.py::test_the_window_uses_local_time_not_utc`
- `tests/ems/test_emergency_reserve_runtime.py::test_season_block_reports_mean_source_basis_and_levels`
- `tests/test_winter_reserve_after_restart.py`
- `tests/test_diagnostics_reserve_min_soc.py::test_rendered_reserve_block_pins_the_reserve_floor`

CI: workflow CI run 49946248426 on f636789

Practice evidence: not yet observed.

### Point 16: CI and test repairs (PRs #2610, #2613, #2614, #2645, #2683, #2688, #2699, #2709, #2713, #2714)

Tests only, plus a None guard; no behaviour change. Synthetic evidence:

- `tests/test_ems_ci_workflow.py::test_ci_wheel_check_job_runs_the_static_check_script`
- `tests/test_floor_yoyo_regression.py::test_winter_window_lifts_the_not_raised_reserve_to_the_winter_target`
- `tests/test_ems_price_fill.py::test_runner_reports_price_fill_counts_and_enum`
- `tests/ems/outage/test_lp_suspend.py`
- `tests/ems/test_tariffs_statutory.py`, `tests/test_statutory_wiring.py` (#2713)
- `tests/test_ems_unconfirmed_market_plan.py`, `tests/test_beta62_migration_history.py` (#2714)

CI: workflow CI run 49946248426 on f636789

Practice evidence: not yet observed.

## Also included

- Dashboard (#2596): `tests/test_started_listener_unload.py::test_unload_after_started_logs_no_error_and_syncs_once`.
- Netting (#2555, #2546): `tests/test_ems_runner_planned_export.py::test_snapshot_carries_series_and_netting_exports_receives_them`, `tests/test_netting_ytd_counters.py::test_counters_reset_on_the_first_slot_of_a_new_local_year`.
- Supplier contract, sources and the 2026/2027 date boundary (#2548): `tests/ems/test_tariffs_registry.py::test_bundled_profile_at_both_sides_of_2027`, `tests/ems/test_tariffs_registry.py::test_frank_2026_purchase_markup_pins_value_vat_and_source`.
- Wear time bound, display and flag only (#2559): `tests/test_diagnostics.py::test_wear_cost_time_bound_block`, the `test_time_bound_*` tests in `tests/ems/insight/test_wear_exposure.py`.
- Measured battery-side campaign total (#2576): `tests/test_beta45_lifecycle.py`, `tests/test_campaign_battery_kwh.py`.
- Campaign booking report on the battery side (#2577): `tests/test_campaign_booking_report.py`, including `test_charge_quarters_match_the_integral_of_the_measured_power`.
- Optional year-to-date netting balance `netting_ytd_balance_kwh` (#2580): the `test_manual_balance_*` tests in `tests/ems/test_tariffs_year_totals.py`, `tests/test_options_advanced.py`.
- Offline tool `tools/daily_performance.py` with the hindsight optimum (#2557, #2558): `tests/tools/test_daily_performance.py`, `tests/tools/test_daily_performance_optimum.py`; doc `docs/DAILY_PERFORMANCE.md`.
- Repair of stale tests after integration (#2571, PR #2610): no behaviour change.
- Practice evidence for these: not yet observed.

## Not part of this release

None. The line has no open issues.
