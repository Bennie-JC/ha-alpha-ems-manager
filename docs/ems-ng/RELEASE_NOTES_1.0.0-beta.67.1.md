# Release notes 1.0.0-beta.67.1

Corrective release for 1.0.0-beta.67. The EMS's own floor hold still kept control `inhibited`, and after a restart the hold could be written below the reserve; this release fixes both (#2113).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- The EMS's own floor hold (`own_hold`) counts as ours in the safety gate, so control no longer stays `inhibited` with `dispatch_active` while the hold is in place, and a planned charge, discharge or export is not blocked by it (#2113). A dispatch without a matching own hold record still inhibits.
- After a restart the floor hold is never written below the last known reserve: while the plan data is still loading, the restored hold keeps its floor (never below the read-back inverter cutoff) instead of being ended at the read-back cutoff (#2113).
- While the plan loads, no stop, renew, abort, reset or Off path lowers the active dispatch cutoff. A stop over an active dispatch keeps a floor hold at the higher of the dispatch cutoff and the read-back inverter cutoff; once the plan is known, the normal path moves the hold to the plan floor or ends it (#2113).

## Upgrade notes

- No manual action is needed.
- The owner's inverter discharge cutoff is unchanged and remains a hard limit; only the volatile dispatch floor hold is written, never below the read-back inverter cutoff.

## Gate evidence

- The upgrade from beta.67 needs no migration; the earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- The fixes are covered by `tests/test_own_hold_safety_inhibit.py` and
  `tests/test_floor_hold_restart_plan_floor.py`.
