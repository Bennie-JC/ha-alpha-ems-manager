# Release notes 1.0.0-beta.77.1

Hotfix on 1.0.0-beta.77. Every point below is proven by synthetic tests only. None of it is yet proven on a live installation.

Points: (a) a short dispatch dead-man renewed every minute, (b) the outage input age, (c) a faster hold release on an outage, (d) the next action follows the hold.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; this release changes no money figure)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py; the emergency-reserve test sets are unchanged, see "Safety" below)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## What changed

### Fixed

- Dispatch dead-man: the inverter dispatch command now carries a 180 s / 150 s dead-man (alternating) that is renewed every 60 s, with a fail-safe fallback of 5 and 10 minutes. If Home Assistant stops, the inverter returns to its own control within minutes. The `deadman_fallback_active` value in the diagnostics shows whether the inverter took the short dead-man. (#2946)
- Grid outage: the age of the outage inputs is taken from `last_reported`, and the diagnostics show the age and the reason per phase. (#2956)
- Grid outage: a running hold is released within seconds when an outage starts while the outage source baseline is UNKNOWN, and the hold lapses while a configured outage source stays blind. (#2957)
- The `next_action` sensor follows the hold execution record. (#2958)

## Tests

- tests/test_dispatch_deadman_short.py `test_no_inverter_register_0x0850_0x0712_0x084f_is_ever_written`

## Safety (release gate conditions)

Proof level: synthetic test only.

1. The regression test `tests/test_dispatch_deadman_short.py::test_no_inverter_register_0x0850_0x0712_0x084f_is_ever_written` is present and green. It fails on any write to inverter registers 0x0850, 0x0712 or 0x084F.
2. The inverter's own 10 % discharge cutoff and the reserves are unchanged and are not written by the EMS.
3. No write limits discharge during a grid outage.

## Upgrade notes

No option migration. Stored options, the reserves and the learned data stay as they are.

## Known limitations

- All proof is synthetic until the post-install check.
- The faster hold release works only while Home Assistant itself runs.
