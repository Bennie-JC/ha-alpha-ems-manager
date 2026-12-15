# Release notes 1.0.0-beta.66.1

Corrective release for 1.0.0-beta.66. The floor-hold ownership fix that the beta.66 notes claimed did not ship there; it ships here.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- The EMS's own floor hold no longer blocks its own LP runs (#2119, test `tests/test_floor_hold_ownership.py`).
- The inverter discharge cutoff is also read from the sensor variant, and the floor is never lowered below it (#2118, test `tests/test_discharge_cutoff_read.py`).
- The restored control mode is set before the first refresh (#2120, test `tests/test_ems_learned_wiring.py`).
- A minimal floor hold record survives a restart (#2116, tests `tests/test_persistence.py` and `tests/test_floor_hold_ownership.py`).

## Upgrade notes

- No manual action is needed.
- The owner's inverter discharge cutoff is unchanged and remains a hard limit.

## Gate evidence

- The upgrade from beta.66 needs no migration; the earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
