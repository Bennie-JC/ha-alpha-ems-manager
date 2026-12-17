# Release notes 1.0.0-beta.74

Every point below is proven by synthetic tests only. None of it is yet proven on a live installation; synthetic proof and real-world proof stay separate. The test names are given as file followed by test name.

Points: (a) self-adjusting marginal wear cost, (b) quarter battery energy from the flow meter, (c) safety, unchanged.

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
`calendar_life_years`, `expected_life_cycles`, `capacity_kwh` and its source,
`value_per_kwh_throughput` and `cost_per_full_cycle`.

The dispatch hurdle stays max(margin, wear), not a sum.

Tests:

TODO-2871-TESTS

## Point b: Quarter battery energy from the flow meter

Proof level: synthetic test only, not yet proven on a live installation.

### #2855 and #2856: Quarter battery power and energy from the battery flow meter, SoC cross-check

Quarter battery power and energy now come from the battery flow meter. Each
quarter carries a coverage figure and a reason, and no value is carried
forward over a gap. The SoC cross-check sets `soc_mismatch`. Merged in b077b6c.

Tests:

TODO-2855-2856-TESTS

## Safety (release gate conditions)

Proof level: synthetic test only. These conditions are unchanged by this release.

1. Outage detection keeps the phase-voltage source; work mode 2 is not enabled as a source. Tests: tests/test_coordinator_outage_state.py `test_discovered_phases_are_the_default_source`, tests/test_coordinator_outage_state.py `test_one_zero_phase_with_a_bad_work_mode_never_confirms`, tests/ems/outage/test_outage_const.py `test_ups_is_not_a_default_bad_work_mode`.
2. Outage behaviour is not weakened: no write limits discharge, a hold stops at once, and the only floor is the inverter cutoff. The emergency-reserve and outage test sets are unchanged. Tests: tests/test_outage_gate.py `test_the_gate_refuses_a_hold_and_makes_no_service_call`, tests/test_outage_gate.py `test_a_running_hold_is_stopped_exactly_once`, tests/test_floor_hold_outage_no_raise.py `test_confirmed_outage_is_protection_floor_max_readback`.
3. Reserves 30 % normal, 40 % winter, the weather reserve and the 10 % inverter floor are unchanged; stored options, API keys and learned data are kept. Tests: tests/test_reserve_rule_matrix.py `test_upgrade_keeps_the_reserve_options_and_raises_no_enforcement_issue`, tests/test_beta6_upgrade.py `test_the_stored_configuration_is_untouched`, tests/test_beta6_upgrade.py `test_the_learned_history_is_read_back_intact`.

## Upgrade notes

Two new options with defaults: `calendar_life_years` (15) and `marginal_wear_floor` (0.25). Nothing else changes: reserves, stored options, API keys and learned data stay as they are.

## Known limitations

- Live proof follows after installation. The synthetic and the live sections stay separate.
- The marginal wear factor needs days of data; until then the 14-day prior applies.
