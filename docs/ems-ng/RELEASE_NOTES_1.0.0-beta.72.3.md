# Release notes 1.0.0-beta.72.3

Release on 1.0.0-beta.72.2. The main change: in a hold quarter the battery now stays at 0 kW instead of self-consuming (PR #2732, Closes #2717). The change list is in [`CHANGELOG.md`](../../CHANGELOG.md). The release evidence of beta.72 is in [`RELEASE_GATE_BETA72.md`](RELEASE_GATE_BETA72.md).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). This release changes no gate behaviour; the evidence is the one of beta.72.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Release type

Publish as a full release: `release.yml` is dispatched with the input `prerelease=false`. The workflow itself is unchanged.

## What changed for the owner

Hold quarters now keep the battery at 0 kW. The other changes are below, one per merged PR.

### #2732 (Closes #2717)

In a hold quarter the battery now stays at 0 kW. Before, a plain hold above the reserve with a house deficit fell back to self-consumption and spent energy meant for dearer quarters. If the hold cannot be executed, the quarter stays self-consumption and the plan reasons say `hold_not_executable`.

In `tests/ems/test_hold_quarter_end_to_end.py`:

- `test_ac2_lp_strictly_prefers_keeping_energy_so_the_quarter_stays_at_zero`
- `test_ac4_hold_not_executable_models_self_consumption_and_says_so`
- `test_ac5_flat_prices_still_choose_self_consumption`
- `test_ac8_a_flip_of_hold_executable_resolves_every_time`
- `test_ac9_step_has_no_battery_command_stays_pure_and_default_unchanged`
- `test_ac4_each_failing_precondition_is_not_executable_with_its_reason`
- `test_hold_executable_true_when_all_preconditions_hold`
- `test_ac1_ac6_ac7_end_to_end_hold_quarter`
- `test_ac7_live_targets_feeds_the_flag_into_the_runner`
- `test_ac7_other_select_calls_keep_the_default_false`

In `tests/ems/insight/test_plan_execution.py`:

- `test_executable_hold_quarter_counts_no_hold_divergence`

### #2733 (Closes #2724)

New owner option `emergency_reserve_allow_load_below_target` (default off). When on, the reserve may be sized on the expected load below the level target. Off keeps the level target as a floor (beta.72.2 behaviour).

In `tests/ems/test_emergency_reserve_sizing.py`:

- `test_default_off_low_load_gives_the_level_target`
- `test_allow_load_below_target_uses_the_load_need`
- `test_allow_load_below_target_keeps_the_target_when_load_needs_more`
- `test_allow_load_below_target_never_below_the_physical_floor`

In `tests/ems/test_emergency_reserve_runtime.py`:

- `test_the_load_below_target_option_reaches_sizing_and_diagnostics`

### #2734 (Closes #2730, Closes #2731)

The first export refusal per published net-export quarter is stored and shown in the diagnostics gap report as an `export_not_armed` record, so a planned export that was not executed has its reason on record. Execution stops are stored across restarts.

In `tests/test_export_refusal_records.py`:

- `test_admission_refusal_of_a_net_export_is_recorded_once`
- `test_admission_refusal_of_another_intent_is_not_recorded`
- `test_every_gate_refusal_is_recorded_with_its_exact_constant`
- `test_the_cases_cover_every_refusing_constant`
- `test_abandoned_admission_code_is_recorded`
- `test_only_the_first_refusal_per_quarter_is_kept`
- `test_the_record_dict_is_bounded_and_drops_the_oldest`
- `test_the_note_never_raises`
- `test_round_trip_through_the_counters_block`
- `test_corrupt_or_missing_refusals_restore_as_empty`
- `test_refusals_appear_in_the_diagnostics_gap_report`
- `test_gate_hook_fires_through_a_real_refresh`
- `test_admission_hook_fires_through_a_real_refresh`

In `tests/test_execution_stop_evidence.py`:

- `test_stops_round_trip_through_the_counters_block`
- `test_empty_limited_by_and_missing_stops_restore`
- `test_persisted_stops_are_bounded`
- `test_stand_alone_charge_quarter_survives_its_first_physical_tick`

### #2741 (Closes #2737)

The options steps no longer lose the Frank Energie entry id: it is kept from the entry data across every step and upgrade.

In `tests/test_options_sources_keep.py`:

- `test_frank_id_in_entry_data_is_not_shadowed_by_empty_dropdown`
- `test_flag_only_key_ignores_empty_value_but_honours_the_flag`

### #2742 (Closes #2736)

The Frank Energie 2027 profile only gets `purchase_markup` and `fixed_monthly` from a primary published source; until then it is reported as not ready and never copies the 2026 values.

In `tests/ems/test_tariffs_status_check.py`:

- `test_frank_2027_is_not_ready_while_markup_and_monthly_fee_are_unpublished`
- `test_frank_2027_values_never_copy_2026_unless_confirmed_from_source`

### #2743 (Refs #2738)

`quarter_decision` now reports the plan row's action when the plan row holds, so the decision and the plan series agree.

In `tests/ems/test_hold_quarter_end_to_end.py`:

- `test_2738_decision_action_equals_series_action_for_holds`
- `test_2738_genuine_self_consume_stays_self_consume`
- `test_2738_held_row_only_rewrites_the_not_executable_zero_kw_self_consume`

### #2744 (Closes #2735)

The diagnostics `warranty_terms` block shows the residual value the wear calculation really uses, with its source.

In `tests/ems/optimizer/test_wear_derivation.py`:

- `test_warranty_terms_residual_matches_the_calculation`

### #2745 (Closes #2718)

The diagnostics record, per executed explicit hold quarter, the written command, the read-back power and the SoC (last 96 quarters).

In `tests/test_hold_execution_diagnostics.py`:

- `test_entry_has_all_fields_and_means_the_readbacks`
- `test_quarter_change_closes_the_entry`
- `test_buffer_keeps_96_and_drops_the_oldest`
- `test_held_boundary`
- `test_missing_readback_is_null_never_derived`
- `test_coordinator_feeds_log_and_diagnostics_block`
- `test_coordinator_ignores_hold_that_was_not_written`
- `test_refresh_explicit_hold_row_feeds_the_log_through_the_tick`
- `test_refresh_explicit_hold_row_closes_on_quarter_change`

### #2746 (Closes #2740)

Diagnostics: `configured_min_soc_percent` is split. The plan block and the usable-energy sensor attribute publish `resolved_floor_percent` (the floor the plan and writer use); the reserve block publishes the manual option as `manual_min_soc_stored_percent`. Display only; no floor behaviour changes.

In `tests/test_diagnostics_reserve_min_soc.py`:

- `test_three_distinct_floor_values_land_under_distinct_names`

### #2747 (Closes #2739)

Hold divergence also trips on a sustained battery power deviation in a hold quarter, not only on grid flow.

In `tests/ems/insight/test_plan_execution.py`:

- `test_hold_sustained_small_discharge_is_battery_divergent`
- `test_hold_noise_is_not_battery_divergent`
- `test_hold_alternating_flow_counts_by_absolute_power`
- `test_hold_power_counter_resets_between_quarters`
- `test_hold_quarter_without_samples_stays_unmeasured_not_divergent`

### #2751 (Closes #2748)

The plan-execution trace carries, per closed quarter, the planned action, import price, SoC at start and end, and whether a command was written.

In `tests/ems/insight/test_plan_execution.py`:

- `test_new_trace_fields_default_to_none`
- `test_action_price_soc_and_command_flag_land_on_the_trace`
- `test_soc_does_not_leak_into_the_next_quarter`
- `test_command_with_none_power_is_not_written`

In `tests/ems/test_plan_execution_runner_wiring.py`:

- `test_closed_trace_carries_action_price_and_soc`
- `test_price_comes_from_the_problem_import_price`
- `test_failing_reads_leave_none_and_do_not_raise`
- `test_non_finite_soc_is_dropped`

### #2752 (Closes #2749)

A sub-minimum export quarter is shown as self-consumption / PV pass-through, with its reason, in the plan series.

In `tests/test_lp_plan_series.py`:

- `test_a_192_step_plan_gives_192_rows_with_exactly_the_twelve_keys`
- `test_sub_minimum_export_is_self_consume_with_its_reason`
- `test_sub_minimum_export_current_quarter_gives_negative_self_consume_kw`

In `tests/dashboard/test_plan_section.py`:

- `test_upcoming_shows_a_sub_minimum_export_as_self_consume_from_real_rows`

### #2753 (Closes #2750)

The last 96 executed quarters are persisted and shown in the diagnostics as `quarter_history`.

In `tests/ems/insight/test_evidence_sections.py`:

- `test_history_entry_has_every_field_and_unmeasured_is_null`
- `test_history_entry_planned_kw_is_kwh_over_a_quarter_hour`
- `test_runner_writes_one_history_row_and_replaces_on_repeat`

In `tests/test_diagnostics.py`:

- `test_quarter_history_block_shape_with_and_without_a_store`

In `tests/test_ems_evidence_store.py`:

- `test_recent_quarter_history_bounds_orders_and_keeps_newest`
- `test_recent_quarter_history_survives_flush_and_reload`

### #2762 (Closes #2755)

Diagnostics `insight.missed` falls back to the stored daily evaluation when no in-memory report exists, and states a reason when no figure exists.

In `tests/ems/insight/test_report.py`:

- `test_missed_falls_back_to_the_stored_evaluation`
- `test_missed_memory_report_wins_over_the_stored_record`
- `test_missed_stored_not_computed_gives_its_reason`

In `tests/test_diagnostics.py`:

- `test_insight_missed_reads_stored_evaluation_when_memory_is_empty`

### #2785 (Closes #2769)

The netting headroom lower bound uses a p90 of the daily export, and a successful lower bound reports its own reason `lower_bound_used`.

In `tests/ems/test_netting_headroom.py`:

- `test_lower_bound_reason_is_lower_bound_used`
- `test_empty_coverage_keeps_no_row_at_period_start`

In `tests/test_diagnostics.py`:

- `test_insight_netting_headroom_fallback_shows_reason`

### #2787 (Closes #2773)

The netting headroom resolver accepts a dated manual baseline (import minus export in kWh, read on a local date inside the netting period). The headroom is then the baseline plus the import delta minus the export delta since that date, with source `baseline`. Reliability is `complete` for full coverage and `partial_lower_bound` otherwise. A baseline dated before the period start, in the future, negative or not finite is ignored. Complete statistics with a basis row still win, and the manual-balance path is unchanged when no baseline is given. Not active by default: the only caller, the runner snapshot in `ems_runner.py`, does not pass a baseline yet, so the resolver behaves as before until the owner options that feed it (#2774, #2775) exist; those are not in this release.

In `tests/ems/test_netting_headroom.py`:

- `test_baseline_plus_delta`
- `test_baseline_outside_period_ignored`
- `test_statistics_basis_row_beats_baseline`
- `test_baseline_partial_coverage_is_reliability_partial`

### #2784 (Closes #2768)

The tariff status check reports next-year readiness for every supplier in the catalogue, not only the active one. Each entry names the missing and unconfirmed kinds (names only), and a supplier without a profile for next year is `no_profile` and not ready. Diagnostics expose it as `tariff_status_check_all`; the existing `tariff_status_check` output is unchanged. Documented in `docs/en/diagnostics.md` and `docs/nl/diagnostics.md`.

In `tests/ems/test_tariffs_status_check.py`:

- `test_all_suppliers_ready_and_incomplete_are_told_apart`
- `test_all_suppliers_are_not_ready_while_statutory_fields_are_unconfirmed`
- `test_all_suppliers_without_next_year_profile_is_no_profile`
- `test_all_suppliers_follow_the_year_rule_and_need_local_today`
- `test_all_suppliers_match_the_single_check_for_the_bundled_catalogue`
- `test_all_suppliers_diagnostics_block`

In `tests/test_diagnostics.py`:

- `test_diagnostics_price_block_carries_the_all_supplier_check`

### Test and CI

These entries change tests and the test harness only; no production behaviour changes for the owner.

##### #2783 (Closes #2770, Closes #2771)

Netting headroom is proven one minute before and at the turn of the year 31-12/1-1, and unconfirmed 2027 tariffs mask only 2027 quarters.

In `tests/ems/test_netting_headroom.py`:

- `test_headroom_one_minute_before_new_year`
- `test_headroom_zero_at_new_year`
- `test_restart_at_midnight_is_stateless`

In `tests/ems/financial_validation/test_netting_horizon_crossing.py`:

- `test_unconfirmed_2027_masks_only_2027_quarters_in_bridge`
- `test_unconfirmed_2027_block_does_not_depend_on_the_window_start`

#### #2786 (Closes #2772)

Profitable grid charging is not blocked by the default profit threshold and margins; below break-even it stays blocked.

In `tests/ems/test_optimizer_margins.py`:

- `test_default_margins_allow_charging_above_break_even`
- `test_default_margins_block_charging_below_break_even`

#### #2763 (Refs #2723)

The restart-cycle and dashboard e2e harness pins the Solcast stub PV curve to one instant shared with the price seed, and a redirected switch write keeps its own direction. Test seam only.

In `tests/test_write_targets.py`:

- `test_switch_write_keeps_its_direction`
- `test_only_switch_directions_are_kept`
- `test_harness_mapping_sends_a_stop_as_a_stop`

In `tests/test_dashboard_e2e_harness.py`:

- `test_seed_pins_now_on_the_pv_curve_whatever_the_hour`
- `test_seed_shifts_prices_and_pv_from_one_instant`
- `test_solcast_stub_without_a_shift_follows_the_wall_clock`
- `test_solcast_stub_reads_the_shift_from_its_entry`

#### #2782 (Closes #2764, Closes #2765, Closes #2766)

Tests only, with invented values. They cover the Frank-shaped 2026/2027 boundary with the safe fallback (missing 2027 terms are flagged, not zero-filled), the sign of the feed-in mark-up (added) and the per-kWh feed-in fee (deducted), an unconfirmed bonus never counting, and the fixed monthly fee not being per-kWh and not double-taxed, with missing not treated as zero.

In `tests/ems/test_tariffs_calculator.py`:

- `test_frank_boundary_2027_keeps_safe_fallback`
- `test_frank_boundary_2027_missing_terms_are_flagged_not_zero_filled`
- `test_feed_in_markup_is_added_not_deducted`
- `test_feed_in_fee_per_kwh_is_deducted`
- `test_unconfirmed_bonus_never_counts`
- `test_fixed_monthly_incl_vat_not_double_taxed`
- `test_fixed_monthly_missing_is_not_zero`

#### #2789 (Closes #2767)

New script `scripts/tariff_source_watch.py`: a tariff source watch for the five suppliers. It reads the source URLs from the registry, compares the published amounts with the registry and flags a changed amount as `unconfirmed_change`; an unreadable or amount-less page is `unreadable`, never a guessed value. It never modifies the registry and is a script outside the integration (no HTTP client under `custom_components`).

In `tests/test_tariff_source_watch.py`:

- `test_unchanged_pages_give_no_findings`
- `test_extract_amounts_ignores_script_and_reads_labels`
- `test_changed_amount_is_unconfirmed_change_and_registry_untouched`
- `test_unfetchable_page_is_unreadable`
- `test_page_without_amounts_is_unreadable_not_guessed`
- `test_missing_single_amount_is_unreadable_only_for_that_kind`
- `test_rounded_page_amount_is_not_a_change`
- `test_real_registry_lists_all_five_suppliers_and_is_not_modified`
- `test_main_exit_zero_without_findings`
- `test_integration_has_no_http_client`

## Practice validation after install

After the installation these are checked on the installation. None of them is marked as passed here.

- Hold quarters run at about 0 kW on the meters (battery power and grid flow), and the hold execution diagnostics show the written command and the read-back.
- A planned export is executed, or its refusal reason is recorded as an `export_not_armed` record in the diagnostics.
- The emergency reserve is at the seasonal level (winter 40 %, normal 30 %, elevated 60 %, storm 80 %, announced 100 %).

## Advice for the installer

After the installation Home Assistant restarts. Do not change any option. The new option `emergency_reserve_allow_load_below_target` stays off, so the level target stays the reserve floor.
