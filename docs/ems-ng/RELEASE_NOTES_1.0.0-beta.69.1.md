# Release notes 1.0.0-beta.69.1

Patch release on top of 1.0.0-beta.69. It changes the charge load guard and the dead-man check. The per-change list is in [`CHANGELOG.md`](../../CHANGELOG.md).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- Charge load guard: when the projected grid import exceeds the plan plus the margin, the charge power is reduced to keep the import within the plan. If the allowed power falls below the minimum control power, the charge is paused for that tick. The row is no longer stopped; it keeps its ownership and resumes when the load drops.
- Dead-man: the timer is judged against the expected end of the last duration write (write time plus written minutes), with a 60 second tolerance for vendor rounding and lag.

## Upgrade notes

- No manual action is needed.
- The inverter's own discharge cutoff is never written, changed or lowered. It is only read.

## Gate evidence

- The earlier upgrade gates still hold: `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- All tests use synthetic values.
