# Release notes 1.0.0-beta.66.2

Corrective release for 1.0.0-beta.66.1. The own-floor-hold ownership fix of beta.66.1 still classified the hold as foreign at a quarter boundary; this release fixes that.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- The EMS's own floor hold stays classified as our own (`own_hold`) at every quarter boundary, also for a hold step or a hold restored after a restart, so it no longer inhibits the next planned charge or discharge run (#2113). Any other dispatch stays foreign.

## Upgrade notes

- No manual action is needed.
- The owner's inverter discharge cutoff is unchanged and remains a hard limit; nothing new is written.

## Gate evidence

- The upgrade from beta.66.1 needs no migration; the earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
