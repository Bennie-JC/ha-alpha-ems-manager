# Release notes 1.0.0-beta.64

## Release gates 7-10

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)

## Gate evidence

- The financial gate covers the recovery to the minimum SoC floor with confirmed tariffs
  (soft, charge-only floor, LP start from the measured SoC), proven by
  `tests/test_lp_recovery_charge.py`.
- The release PR runs the full CI; the programme gate check runs on the release tip.
