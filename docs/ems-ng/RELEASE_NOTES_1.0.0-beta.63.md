# Release notes 1.0.0-beta.63

## Release gates 7-10

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)

## Gate evidence

- The programme gate check on the release tip passed.
- `scripts/programme_health.py` passed.
- `tests/ems/financial_validation`: 93 passed, 0 xfailed.
- The targeted selection outside `tests/ems`: 2487 passed.
