# Release notes 1.0.0-beta.67.5

Corrective release for 1.0.0-beta.67.4. With the emergency reserve ON, the physical floor now also respects the configured minimum SoC and the read-back inverter discharge cutoff (#2184, #2185, PR #2188). The own floor hold keeps being renewed after a failed or unverified start, which removes the known limitation of 1.0.0-beta.67.4 (#2191, PR #2192). A planned run that continues into the next quarter window is no longer refused by the start cooldown, and the delivered energy of an ended run and of an active forward cap is published as measured (#2113).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- The reserve ON floor respects the configured minimum and the inverter cutoff (#2184, #2185, PR #2188). With the emergency reserve ON, the physical floor used to be the fixed protection floor alone, so a higher configured minimum or a higher inverter discharge cutoff was not part of it. The floor is now the highest of the three. The automatic level floors still sit above it, and the higher floor wins.
- The floor hold keeps being renewed after a failed start (#2191, PR #2192). In 1.0.0-beta.67.4, a start that failed or could not be confirmed while the own floor hold was active stopped the renewal of that hold, and the previous hold kept the floor until it expired. The renewal now ends only when a run really commands the battery, so the hold is renewed without a gap.
- A planned run can continue into the next quarter window (#2113). A run that ran to the end of its window and continues in the same direction in the very next window is no longer refused with `cooldown`. This is a code defect found by tests, not a live observation: a run started late in its window could have its continuation refused when that start fell a few seconds short of the cooldown.
- An ended run shows what it delivered (#2113). When no completed-quarter row covers an ended run, its own measured delivery is published instead of a permanent `0.0`.
- The forward cap shows what it measured (#2113). While a forward cap is in force, `delivered_since_forward_kwh` shows the measured delivery instead of `0.0`.

## Upgrade notes

- No manual action is needed.
- The inverter's own discharge cutoff is never written, changed or lowered. It stays the owner's hard limit. It is only read, as a lower bound for the floor. The floor hold writes only the volatile dispatch registers. No persistent inverter or battery setting is written.

## Technical details

### Reserve ON floor (#2184, #2185, PR #2188)

- `physical_floor` with the reserve ON builds the reserve snapshot with `protection_floor_percent` = max(configured minimum SoC, read-back inverter cutoff, `CONTROL_CUTOFF_MIN_PERCENT`). A readable cutoff gives floor source `inverter_register`, confirmed; an unreadable one keeps source `default`, unconfirmed.
- `build_reserve_snapshot` takes `protection_floor_percent`: it lifts the protection floor above `CONTROL_CUTOFF_MIN_PERCENT` (capped at `CONTROL_CUTOFF_MAX_PERCENT`) and never lowers it. The emergency reserve runtime passes the same value.
- New `ems_runtime/manual_floor.py` (`manual_floor_percent`): the shadow write floor fallback and the outage-shadow budget use the corrected floor instead of the raw manual minimum option.
- The diagnostics publish the physical floor as `protection_floor_percent` instead of the raw configured minimum.

### Floor hold renewal after a failed start (#2191, PR #2192)

- The renewal of the own floor hold uses `_run_owns_battery(now, snapshot)` instead of "a run record exists". A run record whose dispatch is not active (a start that raised or did not read back) commands nothing: the hold is renewed and the leftover record is cleared, as in the enforcement path.

### Start cooldown continuation (#2113)

- The coordinator records the direction and quarter window of the last own start and the reason of the last own stop (the tick stop and the shared teardown).
- `safety.start_continues_previous_window` is true only for a start in the same direction as the last own start, after a later own stop with reason `window_ended`, in the quarter window that begins where the last start's window ended. Such a start is not counted by the cooldown and re-arms it once it lands.
- Two starts in one window, a direction reversal, a power increase in the same window and a start after a stop for any other reason stay under the cooldown. An on-time start exactly one cooldown later was already allowed and stays allowed.

### Ended run delivery (#2113)

- When a run ends, the coordinator captures the run's measured progress (`run_realized_kwh`, `run_realized_basis`), but only while the progress accumulators still belong to that run, so nothing is rebased.
- `execution.carried.last_ended` uses that figure when no completed-quarter row covers the run's window: `battery_realized_kwh`, `remaining_battery_kwh` and `figures_source: run_progress`. A recorded quarter row still wins; an unmeasured run stays `pending_completed_quarters_row`.

### Forward-cap delivery (#2113)

- The authorisation block publishes the forward cap as `_forward_now()` measures it, the same value the binding check uses, instead of the stored cap built with `0.0`.
- `delivered_since_forward_kwh` is `null` when no forward cap is in force (a quarter-authority run, no run, an ended run): it measures from the latest publication boundary, not from the start of a run. The delivered energy per quarter is `quarter.completed_quarters[].realized_battery_kwh`.

## Gate evidence

- The upgrade from beta.67.4 needs no migration. The earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- The reserve ON floor is covered by `tests/ems/test_floor_never_below_cutoff.py`,
  `tests/ems/test_reserve_snapshot.py`, `tests/ems/test_emergency_reserve_runtime.py`
  and `tests/test_diagnostics.py`.
- The floor hold renewal is covered by `tests/test_floor_hold_failed_start_renewal.py`,
  `tests/test_floor_hold_refused_start.py`, `tests/test_floor_hold_start_cooldown.py`
  and `tests/test_reserve_recovery_run.py`.
- The start cooldown continuation is covered by `tests/test_start_cooldown_window_continuation.py`.
- The ended run delivery is covered by `tests/test_ended_run_delivery.py`.
- The forward-cap delivery is covered by `tests/test_forward_cap_published_delivery.py`.
- All tests use synthetic values.
