# Release notes 1.0.0-beta.65

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Gate evidence

- The upgrade from beta.63 and beta.64 leaves no leftovers and keeps the learned data:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- The dispatch at a quarter boundary is covered by `tests/test_stage_b_quarter_overrun.py`.
- The release PR runs the full CI; the programme gate check runs on the release tip.
