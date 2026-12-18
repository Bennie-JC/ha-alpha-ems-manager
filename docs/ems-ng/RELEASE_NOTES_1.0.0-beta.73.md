# Release notes 1.0.0-beta.73

Every point below is proven by synthetic tests only. None of it is yet proven on a live installation; synthetic proof and real-world proof stay separate. The test names are given as file followed by test name.

Points: (a) emergency reserve at a grid outage, (b) battery wear and life, (c) supplier and tariffs, (d) hold equals execution, reserve floor tolerance, restart burst resume and netting, (e) learning, (f) monitoring and financial validation.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; the daily settlement and finance tests are under "Point f" above)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py; the outage reserve fixes are under "Grid outage: emergency reserve fixes")
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only; the restart burst resume is under "Point d" above)

## Point a: Emergency reserve at a grid outage

Proof level: synthetic test only, not yet proven on a live installation.

### #2833: Outage detection: phase voltage default source, configurable work-mode BAD list, grid-outage diagnostics entry

- tests/ems/outage/test_detection.py: `test_one_zero_phase_among_good_ones_is_unknown_not_bad`, `test_zero_phase_with_an_unknown_phase_is_unknown`, `test_all_phases_zero_is_bad`, `test_unknown_phase_vetoes_a_bad_phase`, `test_numeric_and_text_codes_match_a_configured_list`, `test_numeric_ups_code_is_not_bad_by_default`, `test_numeric_ups_code_is_bad_only_when_enabled`, `test_unusable_work_mode_is_unknown_even_when_enabled`
- tests/test_alphaess_recognition.py: `test_phase_voltage_key_assigns_only_grid_phases`, `test_discover_phase_voltages_without_anchor_is_empty`, `test_discover_phase_voltages_on_the_battery_device`
- tests/test_config_flow.py: `test_emergency_step_work_mode_options_serialise_and_store`, `test_emergency_step_clearing_the_bad_list_removes_it`
- tests/test_coordinator_outage_state.py: `test_discovered_phases_are_the_default_source`, `test_no_discovery_and_no_option_keeps_detection_off`, `test_configured_phases_win_over_discovered`, `test_misfire_guard_never_confirms`, `test_stale_phase_never_confirms`, `test_valid_fresh_low_readings_confirm_after_the_confirm_time`, `test_phase_only_default_confirms_and_releases`, `test_phase_only_misfire_never_confirms`, `test_one_zero_phase_with_a_bad_work_mode_never_confirms`, `test_work_mode_options_reach_the_publisher`, `test_empty_bad_list_falls_back_to_the_default_list`, `test_grid_status_unknown_stays_unknown`
- tests/test_diagnostics.py: `test_outage_block_always_carries_the_grid_entry`

### #2845: Outage: zero-config phase-voltage source auto-detection with confirmation time

- tests/ems/outage/test_autodetect.py: `test_three_phases_of_inverter_and_child_sorted`, `test_hidden_entity_is_skipped`, `test_more_than_three_is_capped`, `test_no_matching_entity_is_empty`, `test_no_inverter_is_empty_and_never_raises`, `test_modules_hold_no_entity_id_literal`
- tests/ems/outage/test_outage_const.py: `test_default_confirm_seconds_match_the_state_machine_default`
- tests/ems/outage/test_state.py: `test_phase_only_dip_shorter_than_confirm_time_returns_to_normal`, `test_phase_only_confirms_after_confirm_time`
- tests/test_coordinator_outage_state.py: `test_autodetected_phases_used_when_option_empty`, `test_manual_option_overrides_autodetection`, `test_registry_event_invalidates_and_no_event_means_no_reread`, `test_empty_result_is_retried_only_after_the_interval`, `test_unreadable_source_is_unknown_and_flagged`, `test_stale_source_is_unknown`

### #2850: Outage: always-present grid outage binary sensor with source and detection attributes

- tests/ems/outage/test_detection.py: `test_ups_work_mode_is_good_with_the_default_list`
- tests/ems/outage/test_grid_outage_view.py: `test_every_state_maps`, `test_no_data_is_unknown`, `test_all_sources_unknown_is_never_on`, `test_unexpected_source_and_state_values_are_contained`
- tests/ems/outage/test_outage_const.py: `test_ups_is_not_a_default_bad_work_mode`
- tests/test_binary_sensor.py: `test_grid_outage_exists_without_any_source_and_is_unknown`, `test_grid_outage_follows_a_phase_source`, `test_grid_outage_with_unreadable_work_mode_source_is_unknown`, `test_grid_outage_entity_id_is_english_under_language_nl`

### #2809: Outage gate: one 'outage active or suspected' signal that stops all dispatch writes

- tests/test_outage_gate.py: `test_the_classifier_accepts_stop_and_cleanup_only`, `test_partial_writes_are_not_cleanup_and_are_refused`, `test_the_gate_refuses_a_hold_and_makes_no_service_call`, `test_the_gate_still_sends_the_stop_and_cleanup_sets`, `test_a_closed_gate_leaves_the_writes_unchanged`, `test_the_gate_does_not_depend_on_the_executor_wiring`, `test_an_active_outage_models_self_consume_whatever_else`, `test_a_non_hold_row_is_still_not_applicable_during_an_outage`, `test_publish_outage_sets_the_signal_per_state`, `test_publish_outage_without_a_status_is_inactive`, `test_a_running_hold_is_stopped_exactly_once`, `test_enforcement_writes_nothing_during_an_outage`, `test_a_running_run_is_stopped_once_the_gate_opens`, `test_the_single_stage_send_passes_the_flag`, `test_all_three_call_sites_pass_the_flag`

### #2815: Replan at once on grid restoration and restore the reserve

- tests/test_coordinator_outage_state.py: `test_one_refresh_on_active_to_normal_only`, `test_flapping_requests_one_refresh_per_restoration`, `test_active_to_none_requests_no_refresh`, `test_reserve_and_floor_hold_are_restored_in_the_restoring_refresh`

### #2821: Confirmed outage: floor value is the protection floor only (no learned raise)

- tests/test_floor_hold_outage_no_raise.py: `test_confirmed_outage_is_protection_floor_max_readback`, `test_without_confirmed_outage_the_raise_still_applies`, `test_unreadable_cutoff_is_none`

### #2831: Tag outage quarters and exclude them from settlement and learning

- tests/test_ems_outage_quarters.py: `test_latch_flags_quarter_active_at_any_refresh`, `test_latch_active_at_start_restored_mid_quarter_and_prunes`, `test_flagged_quarter_is_stored_with_outage_true`, `test_feed_weekly_ledger_skips_flagged_quarter`, `test_ingest_teaches_only_unflagged_quarters`, `test_boundary_skips_outdoor_and_indoor_for_a_flagged_closing_quarter`, `test_boundary_records_outdoor_and_indoor_for_an_unflagged_quarter`

### #2812: Mark backup behaviour as unconfirmed in the emergency dispatch test fake

- tests/test_emergency_dispatch_scenarios.py: `test_the_backup_assumption_is_explicit_and_defaults_to_self_consumption`

### Outage: automatic phase-voltage source

Zero-config detection of the inverter's phase voltages as the outage source, with the confirmation time of `outage_confirm_seconds` (default 30 s). Synthetic tests:

- tests/ems/outage/test_autodetect.py

### Outage: always-present grid outage binary sensor

`binary_sensor.alpha_ems_grid_outage` now exists on every install. Without a source its state is unknown, with the attributes `source`, `detection_state`, `since` and `reason`. The inverter work mode `ups` is no longer a default BAD work mode (unconfirmed). Synthetic tests:

- tests/ems/outage/test_grid_outage_view.py

## Point b: Battery wear and life

Proof level: synthetic test only, not yet proven on a live installation.

### #2792: Publish the wear cost unit and both unit values in the wear_cost diagnostics block

- tests/ems/optimizer/test_wear_derivation.py: `test_capacity_used_is_learned_inside_range`, `test_capacity_falls_back_to_configured_outside_range`, `test_capacity_diagnostics_with_missing_learned`, `test_wear_value_unchanged_by_capacity_inputs`
- tests/ems/test_wear_capacity_inputs.py: `test_capacity_inputs_publish_nominal_learned_used_and_range`, `test_capacity_inputs_default_to_none_and_ignore_bad_values`
- tests/test_diagnostics.py: `test_wear_cost_publishes_both_units_consistently`, `test_wear_cost_units_match_parameter_provenance`, `test_wear_cost_inputs_show_nominal_learned_used_capacity`
- tests/test_ems_bridge.py: `test_hurdle_report_matches_planner_hurdle`, `test_hurdle_report_defaults_with_derived_wear_bind_on_wear`, `test_hurdle_report_high_grid_charge_margin_binds`, `test_hurdle_report_without_battery_spec_has_null_fields`

### #2839: Split technical expected life from warranty terms: new battery_expected_life_cycles option; warranty terms stay 3110 cycles / 10 years

- tests/ems/insight/test_wear_exposure_restart.py: `test_wear_exposure_and_capacity_trend_survive_upgrade_with_old_option_keys`
- tests/ems/optimizer/test_wear_derivation.py: `test_existing_warranty_cycles_option_migrates_to_expected_life`, `test_wear_value_unchanged_after_migration`, `test_new_key_wins_when_both_set`, `test_out_of_range_new_key_falls_back`, `test_warranty_terms_keep_3110_when_life_option_set`
- tests/ems/optimizer/test_wear_marginal_model.py: `test_life_option_does_not_touch_the_sourced_cycles`
- tests/test_config_flow.py: `test_options_economics_form_serialises_with_expected_life`
- tests/test_diagnostics.py: `test_time_bound_uses_warranty_terms_not_life_option`, `test_calendar_ageing_uses_warranty_terms_cycles`

### #2840: Diagnostics: flag when the fallback wear value does not use the residual value

- tests/ems/optimizer/test_wear_derivation.py: `test_residual_applied_flag_in_derived_branch`, `test_residual_applied_flag_in_fallback_branch`

### #2846: Lifetime throughput counter in wear_exposure and an expected life derived from measured cycles per year (display only)

- tests/ems/insight/test_wear_exposure.py: `test_lifetime_throughput_counter_accumulates_past_90_days`, `test_lifetime_counter_restored_from_store`, `test_lifetime_total_equals_folded_plus_window_after_restart_and_prune`, `test_expected_life_binding_limit_time_vs_throughput`, `test_expected_life_status_values`
- tests/ems/insight/test_wear_exposure_restart.py: `test_lifetime_counter_survives_upgrade_from_section_without_counter`
- tests/test_diagnostics.py: `test_wear_cost_time_bound_publishes_expected_life`

### #2848: Publish battery state of health separately and the wear cost per kWh at nominal capacity (display only)

- tests/ems/optimizer/test_wear_derivation.py: `test_soh_reported_separately`, `test_wear_at_nominal_capacity_independent_of_fade`, `test_nominal_wear_respects_floor`, `test_soh_null_without_learned_capacity`
- tests/test_diagnostics.py: `test_wear_cost_publishes_soh_and_nominal_wear`

### #2829: Battery payback and wear default use the net investment of 9,750 EUR (11,000 minus 1,250 subsidy) when the options are unset

- tests/ems/optimizer/test_wear_derivation.py: `test_defaults_give_0_0214_eur_per_kwh_throughput`
- tests/test_battery_investment_default.py: `test_helper_applies_defaults_only_for_unset_values`, `test_default_net_investment_is_9750`, `test_explicit_subsidy_zero_is_kept`, `test_boiler_investment_is_not_in_the_battery_net`
- tests/test_beta42_battery_return.py: `test_payback_uses_default_net_investment`


## Point c: Supplier and tariffs

Proof level: synthetic test only, not yet proven on a live installation.

### #2816: tariffs_updated must reflect user-confirmed tariffs instead of staying unknown

- tests/test_tariffs_updated_sensor.py: `test_user_confirmed_record_shows_its_time_and_source`, `test_confirmation_without_record_is_not_no_period_applied`, `test_record_user_confirmation_writes_store_and_mirror`, `test_auto_record_carries_its_own_source`, `test_flow_finish_records_only_a_changed_confirmation`

### #2844: tariffs_updated must reflect user-confirmed tariffs instead of staying unknown

- Updated existing tests: tests/ems/test_tariffs_auto_confirm.py, tests/test_registry_source.py.

### #2834: Plan on published market prices when the supplier series ends early: published quarters replace forecast fills

- tests/test_ems_price_fill.py: `test_filled_with_published_market_counts_non_contiguous_stored_quarters`, `test_published_quarters_are_priced_not_filled`, `test_published_quarters_are_bounded_by_the_horizon`, `test_market_quarters_before_the_series_end_are_not_counted`, `test_published_day_replaces_the_forecast_when_the_supplier_ends`, `test_published_price_equals_the_supplier_path_for_the_same_market_price`, `test_supplier_prices_win_over_store_prices`, `test_interior_hole_adds_no_published_quarters`, `test_empty_market_quarters_leave_the_series_unchanged`

### #2838: Replan when published prices replace forecast-filled quarters

- tests/test_ems_price_set_replan.py: `test_published_quarters_change_the_price_set_and_trigger_price_set`, `test_the_replan_waits_for_the_debounce_and_fires_once`, `test_an_unchanged_price_set_does_not_replan`

### #2814: Price fill diagnostics: name which horizon quarters are forecast and whether a published source had them

- tests/ems/insight/test_report.py: `test_price_fill_detail_is_whitelisted`
- tests/test_ems_price_fill.py: `test_empty_market_quarters_give_zero`, `test_forecast_first_and_last_start_are_the_filled_range`, `test_no_fill_has_no_forecast_starts`, `test_supplier_tomorrow_state_follows_the_supplier_flag`
- The published-market quarter counting tests this PR added were renamed by #2834 and are covered by the tests listed under #2834.


## Point d: Hold equals execution, reserve floor tolerance, restart burst resume and netting

Proof level: synthetic test only, not yet proven on a live installation.

### #2813: Count the reserve floor as reached when the LP plan SoC is within a small tolerance of the write floor

- tests/test_ems_plan_view_below_floor.py: `test_plan_holding_just_above_the_write_floor_is_reached`, `test_plan_well_above_the_floor_is_not_reached`, `test_step_at_the_tolerance_is_reached_and_beyond_it_is_not`, `test_start_within_the_tolerance_is_reached_at_the_anchor`

### #2807: economic_action fallback must not show export when the battery discharge exceeds the grid export

- tests/test_lp_plan_source_sensors.py: `test_economic_action_attributes_show_export_and_discharge_apart`

### #2836: Resume steering within two quarters after the last restart in a restart burst

- tests/test_restart_burst_streak.py: `test_burst_of_restarts_releases_after_the_first_ok_solve_after_the_last`, `test_a_restored_streak_never_releases_without_a_live_ok_solve`, `test_a_failed_solve_resets_the_streak_and_the_stamp`, `test_a_failing_guard_still_blocks_with_a_restored_streak`, `test_a_stamp_older_than_lp_stale_minutes_is_ignored`, `test_recovery_streak_valid_edges`, `test_chain_restores_a_streak_only_with_an_open_recovery`

### #2827: Add restart_gate.steering_gap diagnostics (gap duration and cause)

- tests/test_ems_live_steering.py: `test_steering_gap_is_all_none_for_a_warm_restart`, `test_steering_gap_cold_start_without_marker`, `test_steering_gap_expired_marker`, `test_steering_gap_ok_streak_below_three`, `test_steering_gap_lp_failure_status`, `test_steering_gap_failing_guard_is_named`, `test_steering_gap_start_survives_repeated_restarts`, `test_steering_gap_never_raises`
- tests/test_restart_reload_warm.py: `test_steering_gap_cause_comes_through_arm_restart`

### #2793: Netting baseline options: constants, coordinator, runner wiring and keymap

- tests/test_ems_runner_year_totals.py: `test_runner_passes_baseline_when_both_set`, `test_runner_ignores_half_set_baseline`, `test_source_config_reads_baseline_options`

### #2808: Netting baseline options form fields and translations on the Advanced page

- tests/test_options_advanced.py: `test_advanced_page_serialises_with_baseline`, `test_baseline_invalid_date_error`, `test_baseline_unparsable_date_is_rejected`, `test_baseline_requires_both_fields`, `test_baseline_valid_values_are_saved`, `test_baseline_clear_stores_none`, `test_baseline_clearing_only_one_field_is_an_error`, `test_baseline_errors_are_translated`


## Point e: Learning

Proof level: synthetic test only, not yet proven on a live installation.

### #2837: Use AC-side battery counters to learn the inverter factor of the efficiency learner and expose source and confidence

- tests/ems/insight/test_counter_side.py: `test_ac_round_trip_from_known_counters`, `test_ac_round_trip_corrects_for_stored_energy`, `test_ac_round_trip_needs_an_ac_verdict`, `test_ac_round_trip_rejects_bad_input_never_zero`
- tests/test_ems_runtime_learned.py: `test_ac_counters_give_counter_round_trip_and_source`, `test_no_counters_configured_keeps_todays_result`, `test_dc_or_undetermined_verdict_keeps_the_fallback`, `test_stored_estimate_without_inverter_source_still_loads`

### #2849: Learned battery data from before the counter-based change survive an upgrade

- tests/test_ems_runtime_learned.py: `test_previous_shape_document_loads_with_all_former_fields_equal`, `test_undetermined_counter_verdict_keeps_stored_round_trip`, `test_accepted_counter_estimate_replaces_round_trip`, `test_out_of_range_counter_estimate_keeps_stored_value`


## Point f: Monitoring and financial validation

Proof level: synthetic test only, not yet proven on a live installation.

### #2811: Replace the dead DP-versus-LP comparison block with a daily plan-versus-reality settlement in euros

- tests/ems/insight/test_report.py: `test_comparison_settles_the_stored_day_in_euros`, `test_comparison_saving_is_model_labelled_when_an_input_is`, `test_comparison_without_a_ladder_has_no_issued_cost`, `test_comparison_names_the_reason_for_a_missing_figure`
- tests/test_diagnostics.py: `test_insight_comparison_settles_the_stored_day`

### #2832: Settlement (insight.comparison) carries one assumptions block (efficiency, wear, sources) and flags a mismatch

- tests/ems/insight/test_daily_evaluation.py: `test_settlement_assumptions_stored_once`
- tests/ems/insight/test_report.py: `test_settlement_assumptions_block`, `test_settlement_old_record_loads`, `test_settlement_assumption_mismatch_flagged`

### #2830: daily_performance: one set of assumptions (efficiency and wear from diagnostics) for planned, actual, baseline and optimum

- tests/tools/test_daily_performance_assumptions.py: `test_all_four_results_share_efficiency`, `test_assumption_mismatch_refused`, `test_efficiency_source_named`, `test_sensitivity_line_separate`, `test_missing_efficiency_flagged`, `test_round_trip_maps_to_every_band`, `test_round_trip_changes_dc_discharge_and_flags_spec_bands`, `test_optimum_unavailable_without_package`, `test_spec_file_bands_are_overridden_and_flagged`

### #2828: Pure daily financial row builder and week/month/year/per-version aggregates

- tests/ems/insight/test_day_history.py: `test_build_day_row_fields`, `test_row_none_not_zero`, `test_aggregate_week_month_year`, `test_aggregate_per_version`, `test_aggregate_partial_days`, `test_row_decode_tolerant`, `test_module_imports_without_homeassistant`

### #2835: Persistent day-history store, sealed at the local day close, 400+ days, survives restart and upgrade

- tests/test_beta42_day_finalisation.py: `test_sealing_a_day_seals_its_finance_row_once`
- tests/test_ems_finance_day_store.py: `test_finance_rows_survive_restart`, `test_finance_rows_survive_schema_upgrade`, `test_finance_retention_400_days`, `test_sealed_row_not_replaced`, `test_finance_store_unknown_version_read_only`, `test_finance_store_malformed_is_read_only`, `test_seal_row_input_sources`, `test_day_close_seals_row_dst`, `test_seal_row_failure_never_raises`, `test_shutdown_flushes_finance_despite_failures`, `test_finance_flushed_on_ha_stop`, `test_finance_flushed_on_unload`, `test_entry_removal_removes_finance_store`

### #2842: Source cost_without_battery_eur of the finance day row from the measured no-battery counterfactual of the realised window

- tests/ems/insight/test_day_history.py: `test_no_battery_cost_non_finite_is_none_with_reason`
- tests/test_beta42_day_finalisation.py: `test_finance_row_cost_without_battery_is_the_measured_counterfactual`, `test_no_battery_cost_none_without_prices`, `test_no_battery_cost_none_when_a_quarter_misses_load_or_pv`

### #2847: Diagnostics publish the generation time of the current plan (plan_meta.generated_at)

- tests/test_diagnostics.py: `test_plan_meta_generated_at`, `test_plan_meta_without_plan`

### #2851: Diagnostics expose the finance day rows and week, month, year and per-version aggregates

- tests/test_diagnostics.py: `test_diagnostics_finance_days_rows`, `test_diagnostics_finance_days_aggregates`, `test_diagnostics_finance_days_empty_reason`

### #2852: daily_performance: run from history plus snapshot directory, report table and chart data, refuse a plan newer than the snapshot

- tests/tools/test_daily_performance_snapshots.py: `test_snapshot_dir_report_and_chart`, `test_snapshot_mode_with_statistics_runs_optimum`, `test_plan_after_snapshot_rejected`, `test_plan_time_unknown_flagged`, `test_utc_local_conversion_exact`, `test_dst_change_days_snapshot_times`, `test_plan_snapshot_time_default_is_1730_local`, `test_times_state_zone`, `test_explicit_plan_and_current_files`, `test_history_file_overrides_finance_days`, `test_argument_combinations_validated`, `test_help_documents_new_arguments`, `test_offline_without_homeassistant`

### Daily financial measurement (detailed test tables)

The daily financial measurement work gives every figure one set of assumptions, seals one finance row per local day in a persistent store, publishes the rows in diagnostics and lets the daily report tool run from snapshots. Every test below uses synthetic data only.

#### Net investment default (#2818)

| Test | File | What it proves |
| --- | --- | --- |
| `test_default_net_investment_is_9750` | tests/test_battery_investment_default.py | With no investment and no subsidy option the net battery investment is 9,750 EUR (11,000 gross minus 1,250 subsidy). |
| `test_explicit_subsidy_zero_is_kept` | tests/test_battery_investment_default.py | An explicitly stored subsidy of 0 wins over the default. |
| `test_payback_uses_default_net_investment` | tests/test_beta42_battery_return.py | The battery payback uses the default net investment instead of being unavailable. |

#### One set of assumptions in the report tool (#2819)

| Test | File | What it proves |
| --- | --- | --- |
| `test_all_four_results_share_efficiency` | tests/tools/test_daily_performance_assumptions.py | Planned, actual, baseline and optimum use the same efficiency and wear. |
| `test_assumption_mismatch_refused` | tests/tools/test_daily_performance_assumptions.py | Results with differing assumptions are refused, or flagged with the allow-mismatch option. |
| `test_efficiency_source_named` | tests/tools/test_daily_performance_assumptions.py | The output names the round-trip source and the wear source. |
| `test_sensitivity_line_separate` | tests/tools/test_daily_performance_assumptions.py | The sensitivity line is labelled and does not change the four main results. |
| `test_missing_efficiency_flagged` | tests/tools/test_daily_performance_assumptions.py | A missing efficiency in diagnostics is flagged, not silently defaulted. |
| `test_round_trip_maps_to_every_band` | tests/tools/test_daily_performance_assumptions.py | A round-trip percentage gives charge times discharge efficiency equal to it in every band and keeps the band boundaries. |
| `test_optimum_unavailable_without_package` | tests/tools/test_daily_performance_assumptions.py | Without the integration package the tool still reports the other results and flags the optimum as unavailable. |

#### Settlement assumptions (#2820)

| Test | File | What it proves |
| --- | --- | --- |
| `test_settlement_assumptions_block` | tests/ems/insight/test_report.py | `insight.comparison` states the efficiency and wear with their sources once, and each section refers to it. |
| `test_settlement_old_record_loads` | tests/ems/insight/test_report.py | A stored record without the field loads and gives no assumptions plus an unrecorded flag. |
| `test_settlement_assumption_mismatch_flagged` | tests/ems/insight/test_report.py | A section that recorded different assumptions sets the mismatch flag and names the fields. |
| `test_settlement_assumptions_stored_once` | tests/ems/insight/test_daily_evaluation.py | Only one resolved assumption set is stored per day record. |

#### Finance day row builder (#2817)

| Test | File | What it proves |
| --- | --- | --- |
| `test_build_day_row_fields` | tests/ems/insight/test_day_history.py | A synthetic day gives a row with all its fields. |
| `test_row_none_not_zero` | tests/ems/insight/test_day_history.py | An unavailable input gives None plus a reason, never 0. |
| `test_aggregate_week_month_year` | tests/ems/insight/test_day_history.py | Week, month and year aggregates sum correctly. |
| `test_aggregate_per_version` | tests/ems/insight/test_day_history.py | The per-version aggregate separates software versions. |
| `test_row_decode_tolerant` | tests/ems/insight/test_day_history.py | Decoding accepts a row with a missing optional field. |

#### Persistent finance day store (#2822)

| Test | File | What it proves |
| --- | --- | --- |
| `test_finance_rows_survive_restart` | tests/test_ems_finance_day_store.py | After flush, a new store and a load all rows are present and identical. |
| `test_finance_rows_survive_schema_upgrade` | tests/test_ems_finance_day_store.py | A file from a previous schema version loads without loss. |
| `test_finance_retention_400_days` | tests/test_ems_finance_day_store.py | 450 days keep the newest 400. |
| `test_sealed_row_not_replaced` | tests/test_ems_finance_day_store.py | A sealed row is never replaced by a different row for the same date. |
| `test_finance_store_unknown_version_read_only` | tests/test_ems_finance_day_store.py | A store with an unknown newer version is read-only and not overwritten. |
| `test_day_close_seals_row_dst` | tests/test_ems_finance_day_store.py | A row is sealed once at the local day close, also on days of 23 and 25 hours. |
| `test_entry_removal_removes_finance_store` | tests/test_ems_finance_day_store.py | Removing the config entry removes the finance store. |
| `test_finance_flushed_on_ha_stop` | tests/test_ems_finance_day_store.py | A sealed day survives the Home Assistant stop event, and a failing finance flush does not stop the other flushes. |
| `test_finance_flushed_on_unload` | tests/test_ems_finance_day_store.py | A sealed day survives an entry unload. |
| `test_seal_row_input_sources` | tests/test_ems_finance_day_store.py | The row inputs come from the named sources, and a missing source gives None plus a reason. |

#### Plan generation time (#2823)

| Test | File | What it proves |
| --- | --- | --- |
| `test_plan_meta_generated_at` | tests/test_diagnostics.py | `plan_meta.generated_at` equals the time the plan view was built, with its offset. |
| `test_plan_meta_without_plan` | tests/test_diagnostics.py | Without a plan view `generated_at` is None and a reason says why. |

#### Finance days in diagnostics (#2824)

| Test | File | What it proves |
| --- | --- | --- |
| `test_diagnostics_finance_days_rows` | tests/test_diagnostics.py | Diagnostics list all stored rows of a synthetic store. |
| `test_diagnostics_finance_days_aggregates` | tests/test_diagnostics.py | The week, month, year and version aggregates are published and the versions are separated. |
| `test_diagnostics_finance_days_empty_reason` | tests/test_diagnostics.py | An absent store gives empty rows and a reason. |

#### Daily report from snapshots (#2825)

| Test | File | What it proves |
| --- | --- | --- |
| `test_plan_after_snapshot_rejected` | tests/tools/test_daily_performance_snapshots.py | A plan generated after the snapshot time is refused (exit 2, `plan_after_snapshot`). |
| `test_utc_local_conversion_exact` | tests/tools/test_daily_performance_snapshots.py | UTC to Europe/Amsterdam conversion is exact on a winter and a summer day. |
| `test_dst_change_days_snapshot_times` | tests/tools/test_daily_performance_snapshots.py | The 17:30 local snapshot time is exact on both DST change days. |
| `test_snapshot_dir_report_and_chart` | tests/tools/test_daily_performance_snapshots.py | A snapshot directory gives the report table and the chart data files. |
| `test_times_state_zone` | tests/tools/test_daily_performance_snapshots.py | Every printed time carries zone and offset, and the snapshot time is shown. |
| `test_argument_combinations_validated` | tests/tools/test_daily_performance_snapshots.py | Every invalid argument combination exits 2. |
| `test_plan_time_unknown_flagged` | tests/tools/test_daily_performance_snapshots.py | A plan snapshot without `plan_meta` is flagged `plan_time_unknown`. |

### Quarter battery values from the flow meter, SoC cross-check (#2855, #2856)

The quarter battery power and energy of a closed quarter come from `BatteryFlowMeter` only. The runner keeps a closed quarter pending until the meter holds it, so the order of the meter sample and the refresh does not matter. A quarter below `MIN_QUARTER_COVERAGE`, without a meter quarter or without a meter is null with `measured_reason` (`low_coverage`, `no_samples`, `no_meter`); no instant-sample value is stored, held forward or read as a fallback (the evidence store, the hold counters, achievable-power learning, advice and wear exposure read only the resolved value). Each `quarter_history` row gets `measured_source`, `measured_reason`, `measured_coverage`, `soc_delta_kwh` and `soc_mismatch` (a flag only); see `QUARTER_WATCH_FIELDS.md`.

| Test | File | What it proves |
| --- | --- | --- |
| `test_values_come_from_the_meter_and_ignore_the_instant_samples` | tests/ems/insight/test_plan_execution.py | Energy and power are the meter's, not the instant samples'. |
| `test_close_stores_no_instant_measurement_and_is_pending` | tests/ems/insight/test_plan_execution.py | A closed quarter stores no instant value until it is resolved. |
| `test_coverage_exactly_at_the_minimum_is_measured` | tests/ems/insight/test_plan_execution.py | Coverage below the minimum is null with `low_coverage`. |
| `test_meter_without_the_quarter_gives_no_samples` | tests/ems/insight/test_plan_execution.py | A quarter the meter lacks is null with `no_samples`. |
| `test_hold_counters_wait_for_resolve_and_follow_the_meter` | tests/ems/insight/test_plan_execution.py | The hold counters read the resolved meter value. |
| `test_step_from_4_to_10_kw_gives_the_integral_not_the_instant_mean` | tests/ems/insight/test_battery_flow_meter.py | A power step gives the integral, not the instant mean. |
| `test_one_held_sample_and_a_long_gap_are_not_measured` | tests/ems/insight/test_battery_flow_meter.py | A held sample and a long gap are never measured. |
| `test_both_orders_resolve_the_same_value_from_the_meter` | tests/ems/test_plan_execution_runner_wiring.py | Meter sample before or after the refresh gives the same value. |
| `test_every_consumer_reads_the_resolved_quarter_once` | tests/ems/test_plan_execution_runner_wiring.py | Every consumer reads the resolved quarter. |
| `test_runner_never_falls_back_to_a_live_power_read` | tests/ems/insight/test_wear_exposure.py | Wear exposure counts a null quarter as missing. |
| `test_soc_cross_check_flags_the_beta72_export_quarter` | tests/ems/insight/test_evidence_sections.py | The beta.72.3 quarter is flagged. |
| `test_runner_passes_the_configured_capacity_to_the_history_row` | tests/ems/insight/test_evidence_sections.py | The runner passes the configured capacity. |

## Point g: Test drift repairs

Proof level: synthetic test only, not yet proven on a live installation.

### #2843: test(upgrade): allow payback_battery unknown without realised benefit

- Fixture change in tests/upgrade_fixtures.py (KNOWN_OPTIONAL_SENSOR_KEYS); no test added.

## Grid outage: emergency reserve fixes

Five fixes make up the grid outage work. Each is proven by synthetic tests only, not yet proven on a live installation. Each PR was merged as a single squash commit on agent/ems-beta73; the short sha below is that merge commit.

### 1. Grid outage detection via phase voltage, with an always-present grid-outage binary sensor

- Issue #2800, PR #2833, merge commit `1a99f93` (phase voltage default source, configurable work-mode BAD list). Synthetic tests:
  - tests/ems/outage/test_detection.py: `test_one_zero_phase_among_good_ones_is_unknown_not_bad`, `test_zero_phase_with_an_unknown_phase_is_unknown`, `test_all_phases_zero_is_bad`, `test_unknown_phase_vetoes_a_bad_phase`, `test_numeric_and_text_codes_match_a_configured_list`, `test_numeric_ups_code_is_not_bad_by_default`, `test_numeric_ups_code_is_bad_only_when_enabled`, `test_unusable_work_mode_is_unknown_even_when_enabled`
  - tests/test_alphaess_recognition.py: `test_phase_voltage_key_assigns_only_grid_phases`, `test_discover_phase_voltages_without_anchor_is_empty`, `test_discover_phase_voltages_on_the_battery_device`
  - tests/test_config_flow.py: `test_emergency_step_work_mode_options_serialise_and_store`, `test_emergency_step_clearing_the_bad_list_removes_it`
  - tests/test_coordinator_outage_state.py: `test_discovered_phases_are_the_default_source`, `test_no_discovery_and_no_option_keeps_detection_off`, `test_configured_phases_win_over_discovered`, `test_misfire_guard_never_confirms`, `test_stale_phase_never_confirms`, `test_valid_fresh_low_readings_confirm_after_the_confirm_time`, `test_phase_only_default_confirms_and_releases`, `test_phase_only_misfire_never_confirms`, `test_one_zero_phase_with_a_bad_work_mode_never_confirms`, `test_work_mode_options_reach_the_publisher`, `test_empty_bad_list_falls_back_to_the_default_list`, `test_grid_status_unknown_stays_unknown`
  - tests/test_diagnostics.py: `test_outage_block_always_carries_the_grid_entry`
- Issue #2805, PR #2845, merge commit `e37f58d` (zero-config phase-voltage source auto-detection). Synthetic tests:
  - tests/ems/outage/test_autodetect.py: `test_three_phases_of_inverter_and_child_sorted`, `test_hidden_entity_is_skipped`, `test_more_than_three_is_capped`, `test_no_matching_entity_is_empty`, `test_no_inverter_is_empty_and_never_raises`, `test_modules_hold_no_entity_id_literal`
  - tests/ems/outage/test_outage_const.py: `test_default_confirm_seconds_match_the_state_machine_default`
  - tests/ems/outage/test_state.py: `test_phase_only_dip_shorter_than_confirm_time_returns_to_normal`, `test_phase_only_confirms_after_confirm_time`
  - tests/test_coordinator_outage_state.py: `test_autodetected_phases_used_when_option_empty`, `test_manual_option_overrides_autodetection`, `test_registry_event_invalidates_and_no_event_means_no_reread`, `test_empty_result_is_retried_only_after_the_interval`, `test_unreadable_source_is_unknown_and_flagged`, `test_stale_source_is_unknown`
- Issue #2806, PR #2850, merge commit `379702a` (always-present grid outage binary sensor). Synthetic tests:
  - tests/ems/outage/test_detection.py: `test_ups_work_mode_is_good_with_the_default_list`
  - tests/ems/outage/test_grid_outage_view.py: `test_every_state_maps`, `test_no_data_is_unknown`, `test_all_sources_unknown_is_never_on`, `test_unexpected_source_and_state_values_are_contained`
  - tests/ems/outage/test_outage_const.py: `test_ups_is_not_a_default_bad_work_mode`
  - tests/test_binary_sensor.py: `test_grid_outage_exists_without_any_source_and_is_unknown`, `test_grid_outage_follows_a_phase_source`, `test_grid_outage_with_unreadable_work_mode_source_is_unknown`, `test_grid_outage_entity_id_is_english_under_language_nl`

### 2. During a suspected or confirmed outage no writes that limit discharge, and a running hold stops at once

- Issue #2794, PR #2809, merge commit `cc4111b` (one 'outage active or suspected' signal gates all dispatch writes; a running hold is stopped exactly once). Synthetic tests:
  - tests/test_outage_gate.py: `test_the_classifier_accepts_stop_and_cleanup_only`, `test_partial_writes_are_not_cleanup_and_are_refused`, `test_the_gate_refuses_a_hold_and_makes_no_service_call`, `test_the_gate_still_sends_the_stop_and_cleanup_sets`, `test_a_closed_gate_leaves_the_writes_unchanged`, `test_the_gate_does_not_depend_on_the_executor_wiring`, `test_an_active_outage_models_self_consume_whatever_else`, `test_a_non_hold_row_is_still_not_applicable_during_an_outage`, `test_publish_outage_sets_the_signal_per_state`, `test_publish_outage_without_a_status_is_inactive`, `test_a_running_hold_is_stopped_exactly_once`, `test_enforcement_writes_nothing_during_an_outage`, `test_a_running_run_is_stopped_once_the_gate_opens`, `test_the_single_stage_send_passes_the_flag`, `test_all_three_call_sites_pass_the_flag`
  - Most relevant: `test_the_gate_refuses_a_hold_and_makes_no_service_call`, `test_enforcement_writes_nothing_during_an_outage`, `test_a_running_hold_is_stopped_exactly_once`, `test_a_running_run_is_stopped_once_the_gate_opens` in tests/test_outage_gate.py.

### 3. Hold decisions take the outage into account

- Issue #2794, PR #2809, merge commit `cc4111b` (same change as fix 2: `decide_hold_execution` gets an `outage_active` input and models self-consumption during an outage). Synthetic tests: in tests/test_outage_gate.py `test_an_active_outage_models_self_consume_whatever_else`, `test_a_non_hold_row_is_still_not_applicable_during_an_outage`, `test_publish_outage_sets_the_signal_per_state`; the outage scenario in tests/test_emergency_dispatch_scenarios.py was updated.

### 4. During an outage only the protection floor applies (the inverter's own cutoff, no learned raise)

- Issue #2799, PR #2821, merge commit `9b57b64` (a confirmed outage uses the protection floor only, never below the read-back inverter cutoff and never raised). Synthetic tests:
  - tests/test_floor_hold_outage_no_raise.py: `test_confirmed_outage_is_protection_floor_max_readback`, `test_without_confirmed_outage_the_raise_still_applies`, `test_unreadable_cutoff_is_none`

### 5. Outage quarters are excluded from cost and learning data, with a replan after the grid returns

- Issue #2801, PR #2831, merge commit `8ed6a09` (outage quarters tagged and excluded from settlement and learning). Synthetic tests:
  - tests/test_ems_outage_quarters.py: `test_latch_flags_quarter_active_at_any_refresh`, `test_latch_active_at_start_restored_mid_quarter_and_prunes`, `test_flagged_quarter_is_stored_with_outage_true`, `test_feed_weekly_ledger_skips_flagged_quarter`, `test_ingest_teaches_only_unflagged_quarters`, `test_boundary_skips_outdoor_and_indoor_for_a_flagged_closing_quarter`, `test_boundary_records_outdoor_and_indoor_for_an_unflagged_quarter`
- Issue #2802, PR #2815, merge commit `98a85aa` (replan at once on grid restoration and restore the reserve). Synthetic tests:
  - tests/test_coordinator_outage_state.py: `test_one_refresh_on_active_to_normal_only`, `test_flapping_requests_one_refresh_per_restoration`, `test_active_to_none_requests_no_refresh`, `test_reserve_and_floor_hold_are_restored_in_the_restoring_refresh`

All five fixes have merged code and named tests; none is marked "not in this release". Fixes 2 and 3 were delivered in one PR.

## Daily report points

The director's five daily-report points, mapped to merged issues, PRs (squash merge commit) and synthetic tests. Synthetic proof only. Issue numbers were checked against the `Closes` lines of the merge commits.

### (a) Net investment default of 9,750 EUR

- Issue #2818, PR #2829, merge commit `7f0190c` (net investment default). Synthetic tests:
  - tests/ems/optimizer/test_wear_derivation.py: `test_defaults_give_0_0214_eur_per_kwh_throughput`
  - tests/test_battery_investment_default.py: `test_helper_applies_defaults_only_for_unset_values`, `test_default_net_investment_is_9750`, `test_explicit_subsidy_zero_is_kept`, `test_boiler_investment_is_not_in_the_battery_net`
  - tests/test_beta42_battery_return.py: `test_payback_uses_default_net_investment`

### (b) One set of assumptions for planned, actual, baseline and optimum

- Issue #2819, PR #2830, merge commit `4f97359` (daily_performance shares one set of assumptions). Synthetic tests:
  - tests/tools/test_daily_performance_assumptions.py: `test_all_four_results_share_efficiency`, `test_assumption_mismatch_refused`, `test_efficiency_source_named`, `test_sensitivity_line_separate`, `test_missing_efficiency_flagged`, `test_round_trip_maps_to_every_band`, `test_round_trip_changes_dc_discharge_and_flags_spec_bands`, `test_optimum_unavailable_without_package`, `test_spec_file_bands_are_overridden_and_flagged`
- Issue #2820, PR #2832, merge commit `933234a` (settlement carries one assumptions block and flags a mismatch). Synthetic tests:
  - tests/ems/insight/test_daily_evaluation.py: `test_settlement_assumptions_stored_once`
  - tests/ems/insight/test_report.py: `test_settlement_assumptions_block`, `test_settlement_old_record_loads`, `test_settlement_assumption_mismatch_flagged`

### (c) daily_performance tool operational

- Issue #2825, PR #2852, merge commit `8a82974` (history plus snapshot directory, report table and chart data). Synthetic tests:
  - tests/tools/test_daily_performance_snapshots.py: `test_snapshot_dir_report_and_chart`, `test_snapshot_mode_with_statistics_runs_optimum`, `test_plan_after_snapshot_rejected`, `test_plan_time_unknown_flagged`, `test_utc_local_conversion_exact`, `test_dst_change_days_snapshot_times`, `test_plan_snapshot_time_default_is_1730_local`, `test_times_state_zone`, `test_explicit_plan_and_current_files`, `test_history_file_overrides_finance_days`, `test_argument_combinations_validated`, `test_help_documents_new_arguments`, `test_offline_without_homeassistant`
- Issue #2819, PR #2830, merge commit `4f97359` (one set of assumptions). Synthetic tests:
  - tests/tools/test_daily_performance_assumptions.py: `test_all_four_results_share_efficiency`, `test_assumption_mismatch_refused`, `test_efficiency_source_named`, `test_sensitivity_line_separate`, `test_missing_efficiency_flagged`, `test_round_trip_maps_to_every_band`, `test_round_trip_changes_dc_discharge_and_flags_spec_bands`, `test_optimum_unavailable_without_package`, `test_spec_file_bands_are_overridden_and_flagged`

### (d) One time zone, and no plan newer than its snapshot

- Issue #2823, PR #2847, merge commit `09f6ce6` (plan_meta.generated_at). Synthetic tests:
  - tests/test_diagnostics.py: `test_plan_meta_generated_at`, `test_plan_meta_without_plan`
- Issue #2825, PR #2852, merge commit `8a82974` (local-time snapshot handling and refusal of a plan newer than its snapshot). Synthetic tests:
  - tests/tools/test_daily_performance_snapshots.py: `test_snapshot_dir_report_and_chart`, `test_snapshot_mode_with_statistics_runs_optimum`, `test_plan_after_snapshot_rejected`, `test_plan_time_unknown_flagged`, `test_utc_local_conversion_exact`, `test_dst_change_days_snapshot_times`, `test_plan_snapshot_time_default_is_1730_local`, `test_times_state_zone`, `test_explicit_plan_and_current_files`, `test_history_file_overrides_finance_days`, `test_argument_combinations_validated`, `test_help_documents_new_arguments`, `test_offline_without_homeassistant`

### (e) Persistent finance history per day, week, month, year and version

- Issue #2817, PR #2828, merge commit `8b96bbd` (finance row builder and aggregates). Synthetic tests:
  - tests/ems/insight/test_day_history.py: `test_build_day_row_fields`, `test_row_none_not_zero`, `test_aggregate_week_month_year`, `test_aggregate_per_version`, `test_aggregate_partial_days`, `test_row_decode_tolerant`, `test_module_imports_without_homeassistant`
- Issue #2822, PR #2835, merge commit `892d3a5` (persistent day-history store). Synthetic tests:
  - tests/test_beta42_day_finalisation.py: `test_sealing_a_day_seals_its_finance_row_once`
  - tests/test_ems_finance_day_store.py: `test_finance_rows_survive_restart`, `test_finance_rows_survive_schema_upgrade`, `test_finance_retention_400_days`, `test_sealed_row_not_replaced`, `test_finance_store_unknown_version_read_only`, `test_finance_store_malformed_is_read_only`, `test_seal_row_input_sources`, `test_day_close_seals_row_dst`, `test_seal_row_failure_never_raises`, `test_shutdown_flushes_finance_despite_failures`, `test_finance_flushed_on_ha_stop`, `test_finance_flushed_on_unload`, `test_entry_removal_removes_finance_store`
- Issue #2824, PR #2851, merge commit `0f7835e` (rows and aggregates in diagnostics). Synthetic tests:
  - tests/test_diagnostics.py: `test_diagnostics_finance_days_rows`, `test_diagnostics_finance_days_aggregates`, `test_diagnostics_finance_days_empty_reason`
- Issue #2841, PR #2842, merge commit `ec82357` (cost_without_battery_eur sourced from the measured counterfactual). Synthetic tests:
  - tests/ems/insight/test_day_history.py: `test_no_battery_cost_non_finite_is_none_with_reason`
  - tests/test_beta42_day_finalisation.py: `test_finance_row_cost_without_battery_is_the_measured_counterfactual`, `test_no_battery_cost_none_without_prices`, `test_no_battery_cost_none_when_a_quarter_misses_load_or_pv`

## Proof on historical data

**Proof on historical data (7 days, installed version 1.0.0-beta.72.3, evaluated with the beta.73 code)**

- Wear: over 7 days (167.7 h measured) the battery moved 235 kWh DC throughput, i.e. 5.16 equivalent full cycles (269 per year). At a net investment of EUR 9,750 and 10,000 technical-life cycles the wear cost is EUR 0.0430 per kWh discharged (EUR 0.0215 per kWh of throughput), about EUR 5.3 for the week, EUR 0.76 per day. The installed version already resolved the same value, because the stored gross investment and subsidy net to EUR 9,750. At this pace the technical life is about 37 years, so the 10-year warranty time limit binds (the warranty throughput of 3,110 cycles equals 311 cycles per year). Planner, monitoring and the daily settlement all resolve wear through one function and one unit (EUR per DC kWh discharged).
- Throughput counter: the state-of-charge based counter and the measured throughput agree within 2.2 %.
- Plan versus execution: over 593 quarters the planned and read-back battery power differ by 219 kWh in total. In 225 hold quarters before the hold fixes, the battery moved more than 0.1 kW in 136 (60 %), 0.79 kW on average, 40.6 kWh in total. No full hold quarter occurred after the installation of the fixes, so hold behaviour at 0 kW is verified live after installation.
- Emergency reserve: the state of charge never fell below the inverter cutoff (minimum 10.4 %). It was below the then-published reserve for 520 minutes on a single morning, when that reserve was 12–21 % instead of 30 %. It has not fallen below the published 40 % winter reserve since that level applied. The reserve-floor tolerance (0.05 kWh) counts a plan within tolerance of the floor as reached, where the previous strict comparison did not; verified on real floor and start values with a reconstructed plan trajectory. The real plan trajectory is verified live after installation.
- Verified live after installation (not claimed here): hold at about 0 kW over several hold quarters, the reserve-floor time on real plan trajectories, the same wear value in planner and monitoring in one diagnostics snapshot, and the expected-life display (needs 30 days of data).

## Upgrade notes

- New options: `battery_expected_life_cycles` (technical expected life, separate from the warranty terms), the netting baseline options on the Advanced page, and the configurable inverter work-mode BAD list in the emergency step. All have defaults; nothing must be changed.
- New entities and keys: `binary_sensor.alpha_ems_grid_outage` (exists on every install, unknown without a source), plus diagnostics for `plan_meta.generated_at`, `restart_gate.steering_gap`, the finance day rows and aggregates, the wear cost block (state of health, nominal-capacity wear, lifetime throughput, expected life) and the price fill report.
- Stored learned data from before the counter-based change and the day-history store survive the upgrade.
- The battery investment default is now always set (net 9,750 EUR), so `payback_battery` exists and can be unknown until a realised benefit exists.
- The owner's inverter discharge cutoff is untouched: the reserve only adds protection above it.
- Nothing the user must change.

## Known limitations

- The physical outage test is still pending with the owner. Outage behaviour, including how the backup supply behaves, is unconfirmed on a real installation.
- Inverter work mode 2 (`ups`) detection is not active: it is not a default BAD work mode.
- All proof in these notes is synthetic.
