# Release notes 1.0.0-beta.76

Every point below is proven by synthetic tests only. None of it is yet proven on a live installation; synthetic proof and real-world proof stay separate, and all proof stays synthetic until the post-install check. The test names are given as file followed by test name.

Points: (a) grid-outage phase-voltage discovery falls back to the state machine, (b) the phase-voltage choice in the outage options form, (c) safety, unchanged.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; this release changes no financial calculation)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py; the outage and emergency-reserve test sets are unchanged, see "Safety" below)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Point a: Outage phase-voltage discovery

Proof level: synthetic test only, not yet proven on a live installation.

### #2916: Fall back to the state machine when the SoC entity has no registry entry

Grid-outage detection needs one voltage sensor per phase. Discovery looked for
them through the entity registry, starting from the state-of-charge entity of
the inverter. When that entity had no entity-registry entry, no phase voltages
were found and outage detection had no phase-voltage source. Discovery now falls
back to the state machine: it picks exactly one voltage sensor per phase that
shares the prefix of the state-of-charge entity, requires the voltage device
class, leaves out protection limits, counts unavailable sensors, and on a tie
prefers the grid sensor. Entries of other platforms are skipped. When the
registry anchor exists, the registry scope is used as before. The diagnostics
entry `outage.discovery.scope` reads `states` when this fallback found the
phases.

Upgrade impact: additive diagnostics value; no option and no stored data changes.

Tests:

- tests/test_outage_source_resolution.py `test_states_scope_finds_exactly_one_voltage_per_phase`
- tests/test_outage_source_resolution.py `test_states_scope_excludes_protection_limits`
- tests/test_outage_source_resolution.py `test_states_scope_needs_voltage_class_and_same_prefix`
- tests/test_outage_source_resolution.py `test_states_scope_counts_unavailable_and_ties_break_on_grid`
- tests/test_outage_source_resolution.py `test_states_scope_skips_other_platform_registry_entries`
- tests/test_outage_source_resolution.py `test_registry_anchor_keeps_registry_scope`
- tests/test_coordinator_outage_state.py `test_states_scope_summary_is_kept_with_all_phases_found`
- tests/test_outage_write.py `test_states_source_outage_writes_no_discharge_limit`

## Point b: Phase-voltage choice in the outage options form

Proof level: synthetic test only, not yet proven on a live installation.

### #2917: Offer the phase-voltage choice in the options form

The outage step of the options form has three new optional fields, one voltage
sensor for each of phase 1, phase 2 and phase 3. When automatic discovery does
not find the sensors, you can choose them yourself. All three phases are needed
and they must be three different sensors; a form with only one or two phases, or
with a duplicate, is refused with a message. All three empty means automatic
discovery. A manual choice wins over discovery. The form shows the stored choice
when it is opened again, and saving the other outage options keeps it.

Upgrade impact: no option migration; a new optional setting is stored only when you choose it.

Tests:

- tests/test_config_flow.py `test_outage_priorities_phase_voltages_are_stored_as_mapping`
- tests/test_config_flow.py `test_outage_priorities_other_keys_survive_when_only_phases_change`
- tests/test_config_flow.py `test_outage_priorities_all_phases_empty_removes_the_key`
- tests/test_config_flow.py `test_outage_priorities_incomplete_or_duplicate_phases_are_refused`
- tests/test_config_flow.py `test_outage_priorities_form_prefills_the_stored_mapping`
- tests/test_config_flow.py `test_outage_priorities_stale_value_in_another_field_still_saves`
- tests/test_options_form_serialisation.py `test_outage_priorities_phase_voltage_fields_serialise_and_submit`
- tests/test_outage_source_resolution.py `test_stored_form_mapping_round_trips_to_phase_voltage_source`

## Safety (release gate conditions)

Proof level: synthetic test only. These conditions are unchanged by this release.

1. No write limits discharge during a grid outage, also when the phases were found through the state machine. Tests: tests/test_outage_write.py `test_states_source_outage_writes_no_discharge_limit`.
2. A hold stops at once when an outage is confirmed. The outage and emergency-reserve test sets are unchanged.
3. The inverter's own discharge cutoff and the reserves are unchanged and are not written by the EMS.
4. Operating-mode 2 is not an outage source. This release only widens where the phase voltages are found and lets you choose them.

## Upgrade notes

No option migration. Stored options and learned data stay as they are. A manual phase choice, when set, wins over discovery. The diagnostics value `outage.discovery.scope: "states"` is additive. Reserves, API keys and learned data are unchanged.

## Known limitations

- All proof is synthetic until the post-install check. The synthetic and the live sections stay separate.
- A single-phase or two-phase manual choice is not possible through the form; all three phases are needed.
- The physical outage test is not done; it needs the director's consent.
