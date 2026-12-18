# Release notes 1.0.0-beta.75

Every point below is proven by synthetic tests only. None of it is yet proven on a live installation; synthetic proof and real-world proof stay separate, and all proof stays synthetic until the post-install check. The test names are given as file followed by test name.

Points: (a) a charge run opened too long ago is re-anchored to the next quarter, (b) grid-outage phase-voltage discovery searches every device of the integration, (c) two diagnostics changes: the reason per unsealed finance day and hindsight assumptions recorded for incomplete days, (d) safety, unchanged.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; this release changes no financial calculation)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py; the outage and emergency-reserve test sets are unchanged, see "Safety" below)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Point a: Charge run opened too long ago

Proof level: synthetic test only, not yet proven on a live installation.

### #2893: Re-anchor a charge run opened too long ago to the next quarter

A charge run whose first plan row was the current quarter was refused as
`opened_too_long_ago` when the takeover happened more than 120 seconds into that
quarter. The run then stayed unadmitted and no charge was written. Such a run is
now re-anchored to the next quarter boundary. The new admission outcome is
`reanchored_next_quarter`; it is not a refusal. The target keeps its intent and
energy, delivered energy is frozen into the re-anchored plan, and the open
quarter never executes before the boundary. A schedule with nothing after the
open row, a gap after the open row, and a spent schedule are still refused. A
row opened within the lookback is admitted as before. The plan publishes its
re-anchor flag. A run admitted this late is not re-affirmed; the next
publication replaces it.

New e2e scenario `charge_write_mid_quarter` (dashboard e2e) and new restart-cycle
scenario `planned-charge`, which restarts just before a planned charge and waits
for a write.

Upgrade impact: no option and no stored data changes.

Tests:

- tests/test_admission_mid_quarter_takeover.py `test_a_row_opened_too_long_ago_is_admitted_from_the_next_boundary`
- tests/test_admission_mid_quarter_takeover.py `test_a_row_opened_within_the_lookback_is_admitted_as_before`
- tests/test_admission_mid_quarter_takeover.py `test_a_schedule_with_nothing_after_the_open_row_is_still_refused`
- tests/test_admission_mid_quarter_takeover.py `test_a_gap_after_the_open_row_is_not_stretched_across`
- tests/test_admission_mid_quarter_takeover.py `test_the_reanchored_target_keeps_intent_and_energy`
- tests/test_admission_mid_quarter_takeover.py `test_a_run_admitted_too_late_is_not_re_affirmed`
- tests/test_admission_mid_quarter_takeover.py `test_the_open_quarter_never_executes_before_the_boundary`
- tests/test_admission_mid_quarter_takeover.py `test_delivered_energy_is_frozen_into_the_reanchored_plan`
- tests/test_admission_mid_quarter_takeover.py `test_the_outcome_is_not_a_refusal`
- tests/test_admission_mid_quarter_takeover.py `test_a_spent_schedule_is_still_refused_as_spent`
- tests/test_dashboard_e2e_harness.py `test_mid_quarter_scenario_is_a_write_scenario_run_after_charge_write`
- tests/test_dashboard_e2e_harness.py `test_seed_config_dir_puts_the_trough_on_the_current_quarter`
- tests/test_restart_cycle_scenarios.py `test_planned_charge_restarts_just_before_the_charge_and_waits_for_a_write`
- tests/test_restart_cycle_scenarios.py `test_planned_charge_fails_when_no_charge_is_written`

## Point b: Grid-outage phase-voltage discovery

Proof level: synthetic test only, not yet proven on a live installation.

### #2894: Search every device of the battery's integration

The automatic search for the three grid phase voltages only looked at the device
of the SoC entity. Phase voltages on another device of the same integration were
never found, and the outage source stayed `none`. The search now covers all
devices of the same platform and config entry; the battery's own device is still
searched first, and other config entries and disabled entries are ignored. The
diagnostics carry a new `outage.discovery` summary of the search, without entity
ids. The discovery summary is isolated and rate-limited, and a failing summary
does not change detection. A manually set phase voltage still wins. The EN and
NL emergency-power docs are corrected: the option
`outage_detect_phase_voltages` is not offered in the options form and the
source is discovered automatically.

Upgrade impact: no stored data changes; learned data is kept.

Tests:

- tests/test_alphaess_recognition.py `test_discovery_searches_every_device_of_the_config_entry`
- tests/test_alphaess_recognition.py `test_discovery_ignores_other_config_entries`
- tests/test_alphaess_recognition.py `test_discovery_device_first_wins`
- tests/test_alphaess_recognition.py `test_discovery_summary_reports_ambiguous_and_protection_limit`
- tests/test_alphaess_recognition.py `test_discovery_skips_disabled_entries`
- tests/test_coordinator_outage_state.py `test_detect_outage_finds_phase_voltages_on_another_device`
- tests/test_coordinator_outage_state.py `test_discovery_summary_is_kept_and_rate_limited`
- tests/test_coordinator_outage_state.py `test_manual_phases_run_neither_discovery_function`
- tests/test_coordinator_outage_state.py `test_failing_summary_does_not_change_detection`
- tests/test_diagnostics.py `test_outage_discovery_summary_is_pinned_and_has_no_entity_ids`

## Point c: Diagnostics

Proof level: synthetic test only, not yet proven on a live installation. Both changes affect diagnostics and the stored insight record only; neither changes control or any dispatch decision.

### #2903: Reason per unsealed finance day in the financial diagnostics section

When no finance day is sealed yet, the financial diagnostics block showed only the empty-store message. It now also lists `unsealed_by_reason` (a count per reason), `unsealed_days` (each recent day with its reason) and `seal_pass_blocked_reason` (why the last seal pass refused, if it did). Each part is read-only and is empty or `None` when the coordinator cannot state it; a failing read does not break the diagnostics. A block with sealed days keeps its shape.

Upgrade impact: additive diagnostics keys; no option and no stored data changes.

Tests:

- tests/test_diagnostics.py `test_diagnostics_finance_days_empty_lists_unsealed_reasons`
- tests/test_diagnostics.py `test_diagnostics_finance_days_empty_unsealed_detail_tolerates_failure`
- tests/test_diagnostics.py `test_diagnostics_finance_days_sealed_unchanged_by_unsealed_detail`

### #2905: Hindsight assumptions also recorded when the day inputs are incomplete

A day whose inputs could not be evaluated was stored as `not computed` without the assumptions that applied to it. The assumptions are now stored in that record too, so it is not flagged as unrecorded. A closed day with a few missing quarters is no longer skipped as a whole: a quarter with a missing value is left out (never zero-filled) and the SoC is carried across it. The day is evaluated when at least `MIN_HINDSIGHT_COVERAGE_QUARTERS` (90) quarters are covered; fewer stays `not computed` with its reason. The record and the insight report carry `coverage_quarters`, and a day with fewer covered quarters than the day has gets the flag `partial_coverage`. A complete day is evaluated as before.

Upgrade impact: new optional fields `coverage_quarters` and the `partial_coverage` flag in the stored insight record and report; existing records stay valid.

Tests:

- tests/ems/insight/test_daily_evaluation.py `test_one_missing_quarter_is_a_partial_evaluation`
- tests/ems/insight/test_daily_evaluation.py `test_complete_day_is_not_partial`
- tests/ems/insight/test_daily_evaluation.py `test_failed_day_still_stores_assumptions`
- tests/ems/insight/test_daily_evaluation.py `test_missing_soc_is_not_computed_with_reason`
- tests/ems/insight/test_daily_evaluation.py `test_build_record_flags_partial_coverage_only_below_day_quarters`
- tests/ems/insight/test_report.py `test_not_computed_day_with_assumptions_has_no_unrecorded_flag`
- tests/ems/insight/test_report.py `test_partial_coverage_is_flagged_and_shown`
- tests/ems/test_insight_inputs.py `test_one_missing_quarter_is_a_partial_day_of_95`
- tests/ems/test_insight_inputs.py `test_fewer_than_the_minimum_quarters_stays_not_computed`
- tests/ems/test_insight_inputs.py `test_complete_day_has_full_coverage`

## Safety (release gate conditions)

Proof level: synthetic test only. These conditions are unchanged by this release.

1. Outage detection keeps the phase-voltage source; operating-mode 2 is not an outage source. #2894 only widens where the phase-voltage source is found. Tests: tests/test_coordinator_outage_state.py `test_discovered_phases_are_the_default_source`, tests/test_coordinator_outage_state.py `test_one_zero_phase_with_a_bad_work_mode_never_confirms`, tests/ems/outage/test_outage_const.py `test_ups_is_not_a_default_bad_work_mode`.
2. Outage behaviour is not weakened: no write limits discharge during an outage, and a hold stops at once. The emergency-reserve and outage test sets are unchanged. Tests: tests/test_outage_gate.py `test_the_gate_refuses_a_hold_and_makes_no_service_call`, tests/test_outage_gate.py `test_a_running_hold_is_stopped_exactly_once`, tests/test_floor_hold_outage_no_raise.py `test_confirmed_outage_is_protection_floor_max_readback`.
3. The reserves and the inverter's own discharge cutoff are unchanged and are not written by the EMS; stored options, API keys and learned data are kept. Tests: tests/test_reserve_rule_matrix.py `test_upgrade_keeps_the_reserve_options_and_raises_no_enforcement_issue`, tests/test_beta6_upgrade.py `test_the_stored_configuration_is_untouched`, tests/test_beta6_upgrade.py `test_the_learned_history_is_read_back_intact`.

## Upgrade notes

No option is added or removed. The new admission outcome `reanchored_next_quarter`, the new diagnostics entry `outage.discovery`, the unsealed-day keys in the financial diagnostics, and the insight fields `coverage_quarters` and `partial_coverage` are additive. Nothing else changes: reserves, stored options, API keys and learned data stay as they are.

## Known limitations

- All proof is synthetic until the post-install check. The synthetic and the live sections stay separate.
- The re-anchored charge starts at the next quarter boundary, not inside the quarter in which it was taken over.
