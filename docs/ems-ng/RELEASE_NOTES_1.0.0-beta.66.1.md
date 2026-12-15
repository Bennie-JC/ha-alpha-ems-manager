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

- The EMS's own floor hold no longer blocks its own LP runs (#2113).
- A planned start whose cutoff is below the read-back inverter discharge cutoff is refused, also when it replaces a floor hold (#2113).
- The inverter discharge cutoff is also read from the sensor variant, and the floor is never lowered below it (#2115).
- The restored control mode is set before the first refresh (#2114).
- A minimal floor hold record survives a restart (#2116).
- While the LP steers a hold step at the floor, the volatile floor hold is written and renewed (#2126).
- Auto-generated dashboard device cards show only relevant entities (#2122).
- The EV plan sensors are not created while EV planning is off (#2125).
- `minimum_soc_forecast` explains an unavailable value with `not_reached_within_horizon` when a plan exists (#2124).
- A 404 from a price source is logged at DEBUG, not WARNING (#2123).

## Upgrade notes

- No manual action is needed.
- The owner's inverter discharge cutoff is unchanged and remains a hard limit.
- The two EV plan sensors disappear while EV planning is off.

## Gate evidence

- The upgrade from beta.66 needs no migration; the earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
