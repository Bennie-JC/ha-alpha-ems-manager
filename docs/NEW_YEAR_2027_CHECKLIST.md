# New-year 2027 night checklist

Expected diagnostics values for the seven moments of the night 31-12 to 1-1.
All values are derived from code; a value that cannot be derived is marked
`to confirm`. Clock times are UTC (Z). The Dutch local day changes at 23:00Z
(winter time, UTC+1). Formulas only: no real prices and no installation data.

Where to read: the tariff gate block comes from `_tariff_gate_block` in
`custom_components/alpha_ems_manager/diagnostics.py`; the export attributes come
from `_export_price_attributes` in `custom_components/alpha_ems_manager/sensor.py`;
the regime switch comes from netting_active_at in
`custom_components/alpha_ems_manager/ems/tariffs/rules.py`.

## Import price formula

import price = (market + purchase_markup + energy_tax_excl) x 1.21

- energy_tax_excl is 0.09161 EUR/kWh until 31-12 and 0.08802 EUR/kWh from 1-1
  (energy_tax_at in `custom_components/alpha_ems_manager/ems/tariffs/rules.py`;
  values in `custom_components/alpha_ems_manager/ems/tariffs/data/registry.json`).
- 0.08802 is only the per-kWh part of the 2027 tax. The yearly tax reduction
  (519.58 EUR in 2027, same registry file) is never part of a per-kWh price; it
  is a yearly amount applied on the bill
  (`custom_components/alpha_ems_manager/ems/comparison/simulator.py`).
- The breakdown shows it as `energy_tax_excl_vat` (`_import_price_breakdown_block`
  in `custom_components/alpha_ems_manager/diagnostics.py`).

## 1. Pre-check on 31-12

Source: the daily status check (`tariff_status_check` in the tariff gate block,
`_tariff_gate_block`).

- `next_year_ready`: true.
- `next_year_missing_kinds`: empty list.
- `next_year_unconfirmed_kinds`: empty list.
- Anything else: stop and fix the tariff data before the night. Which kinds
  are still open for the installed contract: `to confirm` against the live block.

## 2. 22:00Z (last hour of the old day, local time before midnight)

Source: `_tariff_gate_block`, build_tariff_gate in
`custom_components/alpha_ems_manager/ems/tariffs/gate.py`.

- `regime_today`: `netting_2026`.
- `regime_window_start`: `netting_2026`.
- `regime_window_end`: `post_netting_2027` once the plan window reaches the new
  year, else `netting_2026` (the gate takes the regime of the last window date).
- `tariff_status`: `confirmed`.
- `blocked_steps`: 0.
- `reasons`: empty list.
- `planning_basis`: `confirmed` (`_PLANNING_BASIS` in `diagnostics.py`).
- `export_basis`: `netting_import_price` (`_export_price_attributes`).
- `plan_export_basis`: `marginal_netting_blend` (P-2211 change in `sensor.py`).
- Import tax part: 0.09161 excl. VAT.

## 3. 22:45Z (last netting quarter)

- `regime_today`: `netting_2026`.
- `regime_window_start`: `netting_2026`; `regime_window_end`: `post_netting_2027`.
- `tariff_status`: `confirmed`; `blocked_steps`: 0; `reasons`: empty list.
- `planning_basis`: `confirmed`.
- `export_basis`: `netting_import_price`.
- `plan_export_basis`: `marginal_netting_blend` (P-2211 change in `sensor.py`: the
  shown quarter is still before the end of netting).
- Import tax part: 0.09161 excl. VAT.

## 4. 23:00Z (first 2027 quarter)

- `regime_today`: `post_netting_2027` (local date is now 1-1).
- `regime_window_start`: `post_netting_2027`; `regime_window_end`:
  `post_netting_2027`.
- `tariff_status`: `confirmed`; `blocked_steps`: 0; `reasons`: empty list.
- `planning_basis`: `confirmed`.
- `export_basis`: `supplier_feed_in`.
- `plan_export_basis`: `supplier_feed_in` (P-2211 change in `sensor.py`).
- Netting headroom: `headroom_kwh` is 0 (`_netting_headroom_block` in
  `diagnostics.py`); the exact value on the live system is `to confirm`.
- No fallback state: `fallback_active` false and `fallback_reason` empty
  (`_netting_headroom_block`); `to confirm` on the live system.
- Import tax part: 0.08802 excl. VAT.

## 5. 23:15Z

- Same values as at 23:00Z for every field above.
- Import tax part: 0.08802 excl. VAT; the import price follows the formula.
- No new `reasons` and `blocked_steps` stays 0.

## 6. Morning of 1-1

- `regime_today`: `post_netting_2027`; `regime_window_start` and
  `regime_window_end`: `post_netting_2027`.
- `tariff_status`: `confirmed`; `blocked_steps`: 0; `reasons`: empty list.
- `planning_basis`: `confirmed`.
- `export_basis` and `plan_export_basis`: `supplier_feed_in`.
- `headroom_kwh`: 0; `fallback_active`: false.
- `next_year_ready`: refers to the following year; its value is `to confirm`.

## 7. Day report

- The report of 1-1 uses the 2027 tax part 0.08802 excl. VAT per kWh for every
  quarter from 23:00Z on, and 0.09161 for the quarters before it
  (energy_tax_at).
- The yearly tax reduction is not in any per-kWh figure of the report.
- Any quarter with a status other than `confirmed` or any entry in `reasons`:
  record it and compare with the formula above; the expected count is zero.

## 8. Finance history across the year change

Source: `tests/test_finance_year_boundary_night.py` (synthetic rows, fixed local clock).

- After 23:00Z the sealed 31-12 row (`_seal_finance_row`) rebuilds the month
  record 2026-12 and the year record 2026; both are `closed` once the local
  date is 1-1. The row count stays the same and a second 31-12 put_row
  returns False.
- A restart at 23:30Z and at 00:10 local keeps every row and record.
- ISO week 2026-W53 is split into `2026-W53:netting_2026` (28-12 to 31-12) and
  `2026-W53:post_netting_2027` (1-1).
- Six figures on 1-1: `yesterday_*` equals the 31-12 figure; `day_*`, `month_*`
  and `year_*` are `null` with a `_reason` until the first 2027 day is sealed;
  `last_year_*` shows 2026 (also per regime, `last_year_netting_2026_*`).
- The plan is identical before and after the seal path
  (test_year_boundary_plan_unchanged).

## Test coverage map

This map ties every sub-point of the new-year work, every H scenario and the
regime replay I to existing tests. It is the authoritative mapping; there is no
separate A-F definition. The evidence is synthetic: the tests run on fixed
synthetic inputs and shifted public prices, on a simulated clock. It is not live
proof and says nothing about the live system; the live values stay `to confirm`
in the sections above. Test names are written as plain text, the file in code
font; every name exists in its file.

Definitions:

- H = the harness scenarios in `tests/ems/e2e_year_boundary/` (one proof per
  H number, source file per row below). H3 is defined by
  `test_h3_plan_continuity_across_midnight.py`: plan and dispatch stay continuous
  across midnight (no earlier definition is traceable). H10 closes the year
  with both restarts in one run.
- I = the regime replay in `tools/simulation/scenarios/regime_replay.py`, tested
  in `tests/test_simulation_regime_replay.py` and by the H8 regime table test.

### Sub-points

| Sub-point | File | Tests |
| --- | --- | --- |
| Export valuation | `tests/test_export_price_basis.py` | test_last_netting_quarter_is_still_netting, test_first_2027_quarter_is_feed_in, test_plan_export_basis_follows_export_basis_regime_at_year_boundary |
| Export valuation | `tests/ems/test_tariffs_marginal_export.py` | test_non_netting_without_feed_in_never_uses_the_import_price, test_non_netting_without_feed_in_uses_the_fallback_price, test_netting_quarter_ignores_the_fallback_price |
| Export valuation | `tests/ems/financial_validation/test_netting_horizon_crossing.py` | test_final_path_prices_exhausted_volume_export_at_feed_in, test_post_netting_export_is_below_import_and_never_all_in, test_netting_quarters_export_equals_import |
| Export valuation | `tests/test_export_fallback_night_unchanged.py` | test_night_netting_exports_and_battery_rows_unchanged |
| All-in 2027 | `tests/test_all_in_price_contract.py` | test_sensors_lp_and_steering_equal_the_service_within_1e9, test_no_production_module_prices_quarters_outside_the_service |
| All-in 2027 | `tests/ems/financial_validation/test_year_change_clock_sweep.py` | test_year_change_clock_sweep, test_literal_taxes_match_the_bundled_rules |
| All-in 2027 | `tests/ems/optimizer/test_2027_financial_optimum.py` | test_a_exports_in_peak_and_alternative_is_worse, test_c_negative_export_price_gives_zero_export |
| No fixed priority (optimizer) | `tests/ems/optimizer/test_no_fixed_priority_audit.py` | test_no_pinned_choice_construct_in_optimizer_or_execution, test_plan_flips_between_hold_and_export_when_only_the_economics_flip |
| LP decision D-0479 (one regime source) | `tests/ems/insight/test_day_settlement_2027.py` | test_lp_flag_and_booking_regime_equal_the_public_gate |
| LP decision D-0479 (one regime source) | `tests/ems/test_regime_single_source_scan.py` | test_no_unlisted_regime_reader, test_no_stale_allowed_reader |
| LP decision D-0479 (horizon) | `tests/ems/financial_validation/test_netting_horizon_crossing.py` | test_window_crosses_the_end_date_at_the_local_midnight, test_admission_depends_on_the_post_netting_quarters_only |
| Booking | `tests/ems/insight/test_day_settlement_2027.py` | test_2027_day_is_settled_without_netting_and_sum_check_is_ok, test_carried_stored_value_is_valued_once_over_midnight, test_close_never_changes_an_existing_regime |
| 23:00Z quarters | `tests/ems/insight/test_day_settlement_2027.py` | test_quarter_at_2300_utc_belongs_to_the_next_local_day, test_quarters_across_midnight_are_split_by_regime_without_double_count |
| 23:00Z quarters | `tests/test_export_price_basis.py` | test_first_2027_quarter_is_feed_in |
| 23:00Z quarters | `tests/test_netting_ytd_counters.py` | test_netting_context_switch_last_netted_quarter_is_2245z, test_netting_context_switch_two_quarters_before_local_midnight |
| Day row 31-12 | `tests/test_net_return_year_boundary.py` | test_year_boundary_day_uses_its_own_last_price, test_two_days_sealed_in_one_round_each_carry_their_own_rate |
| Day row 31-12 | `tests/ems/insight/test_day_settlement_2027.py` | test_year_change_days_settle_under_their_own_regime_with_sum_check |
| Regime switch | `tests/ems/e2e_year_boundary/test_h1_h2_regime.py` | test_h1_regime_switches_at_the_quarter_starting_midnight_nl |
| Regime switch | `tests/ems/test_regime_single_source_scan.py` | test_scan_flags_each_pattern |
| Restarts 23:55 and 00:05 | `tests/ems/e2e_year_boundary/test_h4_h5_h7_resilience.py` | test_h4_restart_at_2355_keeps_plan_intent_and_reserve, test_h4_restart_at_0005_restores_state_and_plans_on_2027_prices |
| Restarts 23:55 and 00:05 | `tests/ems/e2e_year_boundary/test_h10_restarts_close_the_year.py` | test_h10_two_restarts_in_one_run_close_the_year_without_gap |
| Late prices | `tests/ems/e2e_year_boundary/test_h4_h5_h7_resilience.py` | test_h5_late_1_1_prices_hold_a_safe_plan_then_replan |
| Late prices | `tests/test_net_return_year_boundary.py` | test_unpriced_quarter_after_restart_is_incomplete_not_borrowed, test_day_without_known_price_among_several_has_none_figures |
| Reserve | `tests/ems/e2e_year_boundary/test_h4_h5_h7_resilience.py` | test_h7_register_writes_and_soc_floors_over_192_rounds, test_guard_model_stops_house_drain_but_not_a_discharge_dispatch |
| Reserve | `tests/ems/financial_validation/test_netting_horizon_crossing.py` | test_final_path_charges_to_the_reserve_in_a_netting_quarter |
| Counters | `tests/test_netting_ytd_counters.py` | test_counters_reset_on_the_first_slot_of_a_new_local_year, test_nothing_is_netted_or_counted_from_local_2027, test_counters_survive_save_and_reload_and_flag_is_kept |
| Counters | `tests/ems/financial_validation/test_year_change_clock_sweep.py` | test_headroom_is_zero_for_2027_quarters |

### H1-H11 and I

| Scenario | Source file | Tests |
| --- | --- | --- |
| H1 regime switch | `tests/ems/e2e_year_boundary/test_h1_h2_regime.py` | test_h1_regime_switches_at_the_quarter_starting_midnight_nl, test_h1_plan_at_2330_prices_each_side_with_its_own_year_rules |
| H2 all-in value table | `tests/ems/e2e_year_boundary/test_h1_h2_regime.py` | test_h2_all_in_import_and_export_value_table, test_h2_table_fails_when_the_boundary_moves_one_quarter |
| H3 plan and dispatch continuity | `tests/ems/e2e_year_boundary/test_h3_plan_continuity_across_midnight.py` | test_h3_plan_and_dispatch_stay_continuous_across_midnight |
| H3b charge and discharge dispatch continuity | `tests/ems/e2e_year_boundary/test_h3b_charge_discharge_across_midnight.py` | test_h3b_charge_dispatch_stays_continuous_across_midnight, test_h3b_discharge_dispatch_stays_continuous_across_midnight |
| H3c unpriced 2027 quarters | `tests/ems/e2e_year_boundary/test_h3c_unpriced_2027_across_midnight.py` | test_h3c_no_profit_trading_on_2027_when_the_energy_tax_is_unknown, test_h3c_control_with_the_tax_known_plans_a_charge_on_cheap_2027, test_h3c_published_prices_swallows_the_unknown_tax_and_adds_nothing, test_h3c_extend_prices_swallows_the_unknown_tax_and_adds_nothing |
| H4 restarts | `tests/ems/e2e_year_boundary/test_h4_h5_h7_resilience.py` | test_h4_restart_at_2355_keeps_plan_intent_and_reserve, test_h4_restart_at_0005_restores_state_and_plans_on_2027_prices |
| H5 late prices | `tests/ems/e2e_year_boundary/test_h4_h5_h7_resilience.py` | test_h5_late_1_1_prices_hold_a_safe_plan_then_replan |
| H6 day reports and saving | `tests/ems/e2e_year_boundary/test_h6_h8_reports.py` | test_h6_day_reports_exist_once_and_aggregate_once, test_h6_saving_is_continuous_across_midnight |
| H7 register writes and floors | `tests/ems/e2e_year_boundary/test_h4_h5_h7_resilience.py` | test_h7_register_writes_and_soc_floors_over_192_rounds, test_h7_scan_fails_on_a_forbidden_write |
| H8 regime difference table | `tests/ems/e2e_year_boundary/test_h6_h8_reports.py` | test_h8_two_harness_runs_regime_difference_table |
| H9 closed period | `tests/ems/e2e_year_boundary/test_h9_closed_period_regime.py` | test_h9_closed_day_keeps_row_regime_and_aggregates, test_h9_missing_day_stays_none_in_every_aggregate |
| H10 restarts close the year | `tests/ems/e2e_year_boundary/test_h10_restarts_close_the_year.py` | test_h10_two_restarts_in_one_run_close_the_year_without_gap, test_h10_net_return_is_continuous_over_both_restarts |
| H11 dashboard sensors | `tests/ems/e2e_year_boundary/test_h6_h8_reports.py` | test_h11_dashboard_sensors_across_the_year_change |
| I regime replay | `tests/test_simulation_regime_replay.py` | test_regimes_come_from_the_gate_and_the_dates_are_shifted, test_force_regime_selects_the_replayed_regimes, test_default_force_regime_equals_both, test_single_regime_run_still_asserts_both_date_sets |
| I regime replay | `tests/ems/e2e_year_boundary/test_h6_h8_reports.py` | test_h8_two_harness_runs_regime_difference_table |
| Finance history 31-12 to 1-1 | `tests/test_finance_year_boundary_night.py` | test_seal_across_23z_builds_month_and_year_records, test_restart_keeps_all_records, test_one_january_six_figures_and_week_split, test_year_boundary_plan_unchanged |
