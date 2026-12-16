# Release gate evidence 1.0.0-beta.72

Evidence per gate point. Synthetic evidence (tests with synthetic values, run in CI and locally) is kept separate from practice evidence (observed on an installed system). Practice evidence is collected only after installation, so every practice item is "not yet observed".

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

## Also included

- Dashboard (#2596): `tests/test_started_listener_unload.py::test_unload_after_started_logs_no_error_and_syncs_once`.
- Netting (#2555, #2546): `tests/test_ems_runner_planned_export.py::test_snapshot_carries_series_and_netting_exports_receives_them`, `tests/test_netting_ytd_counters.py::test_counters_reset_on_the_first_slot_of_a_new_local_year`.
- Supplier contract, sources and the 2026/2027 date boundary (#2548): `tests/ems/test_tariffs_registry.py::test_bundled_profile_at_both_sides_of_2027`, `tests/ems/test_tariffs_registry.py::test_frank_2026_purchase_markup_pins_value_vat_and_source`.
- Practice evidence for these: not yet observed.

## Not part of this release

Moved to the next release: #2482, #2576, #2577, #2544, #2557, #2558, #2559, #2578, #2579, #2580.
