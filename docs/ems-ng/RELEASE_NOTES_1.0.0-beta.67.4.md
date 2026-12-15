# Release notes 1.0.0-beta.67.4

Corrective release for 1.0.0-beta.67.3. Below the emergency reserve the planned recovery charge could stay refused: the EMS's own floor hold and its renewal armed the start cooldown, so every planned start was refused with `cooldown` while the hold was kept. A refused or failed start could also leave the battery with neither a charge nor a floor hold. This release closes both gaps (#2113, PR #2189).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- The floor hold no longer blocks the planned recovery charge (#2113, PR #2189). The start cooldown used to count from the last control write of any kind. The own floor hold, its renewal and the stop or hold at the end of a planned row are control writes too, so while the hold was kept below the reserve floor, every planned start was refused. The cooldown now counts only from the last start or power increase that actually landed. Two real starts close together are still refused.
- A refused start leaves the battery held at the floor (#2113, PR #2189). When a planned charge was refused, the floor hold still treated the planned power as running and was not written. It now looks at what the inverter reports as running, so a refused start gets the floor hold.
- A failed start leaves the battery held at the floor (#2113, PR #2189). When a start write failed or could not be confirmed, its run record stayed behind and counted as busy, although nothing ran. A run record now counts as busy only while its dispatch is active, so the floor hold is written and replaces the leftover record.

## Known limitation

- If a start fails while the own floor hold is still active, the renewal of that hold stops. The previous hold keeps the floor cutoff until it expires (its dead-man duration of about 20 minutes, at most 25 minutes), and then a fresh hold is written. The battery is not released below the floor in that time.

## Upgrade notes

- No manual action is needed.
- The inverter's own discharge cutoff is never written, changed or lowered. It stays the owner's hard limit. The floor hold writes only the volatile dispatch registers, and the hold is never written below the read-back inverter cutoff. No persistent inverter or battery setting is written.

## Technical details

### Start cooldown and floor hold (#2113, PR #2189)

- New `_last_start_write`: set on the staged send only when the write carried an authorised start or power increase (`_pending_starts_or_increases`) and landed. The control gate's `seconds_since_last_write` reads it instead of `_last_control_write`. The own floor hold, its renewal, row-end stops, cleanups and a re-arm of a running run do not move it. `_last_control_write` keeps its diagnostic meaning.
- `_floor_enforcement_attempt` under LP steering passes the read-back setpoint of a running own dispatch as `executed_battery_kw` (`0.0` when no dispatch is active) instead of the frozen decision power. `decide_lp_floor_hold` blocks the hold only for a running own charge or discharge above the hold epsilon; when the executed power is unknown, a raw LP step above the epsilon still blocks it.
- `_run_owns_battery(now, snapshot)` is true only for a run record whose dispatch is active, or a run record without a read-back (a run that may be running is never overwritten). The enforcement, its LP decision and the physical tick use it.
- When the enforcement writes the hold over a run record with nothing running, it clears that record first, so the renewal and the ownership rule see the hold.
- Cutoff values, rounding helpers and gates are unchanged. Only volatile dispatch registers and the local owner marker are written. The inverter's own discharge cutoff is never written.

## Gate evidence

- The upgrade from beta.67.3 needs no migration. The earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- The start cooldown is covered by `tests/test_floor_hold_start_cooldown.py`.
- The refused and failed start paths are covered by `tests/test_floor_hold_refused_start.py`,
  `tests/ems/execution/test_lp_floor_hold.py`, `tests/test_floor_hold_gap.py`,
  `tests/test_floor_hold_owner_marker.py`, `tests/test_floor_enforcement_lp_steering.py`,
  `tests/test_floor_enforcement_own_mode.py` and `tests/test_reserve_recovery_run.py`.
- All tests use synthetic values.
