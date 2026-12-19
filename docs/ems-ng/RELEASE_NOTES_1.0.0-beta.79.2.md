# Release notes 1.0.0-beta.79.2

Hotfix on 1.0.0-beta.79.1. Every point below is proven by synthetic tests only. None of it is yet proven on a live installation: the physical behaviour of the renewed runs has not been observed on a real installation.

Points: (a) an own running run renews its dead-man on every minute tick, (b) the floor hold leaves a run start that is still settling alone, (c) the open admitted quarter resumes after a restart or an options reload. Refs #2946.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; this release changes no money figure)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## What was wrong

- Running charges and discharges stopped 2.5-5 minutes into a quarter. The dispatch dead-man is 180/150 s, but a run was only re-armed by the quarter refresh. The dispatch went inactive, ownership went with it, and the minute tick returned `dispatch_not_active` until the next quarter.
- The vendor dispatch-start register goes active tens of seconds after an arm. A tick a few seconds after a run started saw no active dispatch beside the fresh record, so the floor hold wrote over the run and dropped its record: an off/on of the run right after it started.
- After a Home Assistant restart or an options reload, an adopted run whose quarter progress was unknown was stopped instead of continued for the rest of its quarter.

## What changed

- The minute tick renews the dead-man of an own admitted run on every tick until its real end, whichever guard holds the reserve (`inverter` or `ems_fallback`), also in the hold-at-zero rest. The renewal rides on the write the tick already makes (after a power step, or on its own when the power is unchanged). It is only done for an active dispatch whose record names the executing authority's run, with ownership proven, coherent measurements and no outage. A lapsed timer is never restarted. No new write site.
- A dispatch record whose enable is on and that is younger than the ownership claim window owns the battery, so the floor hold does not write over it. A start that never goes active still gets the hold once that window has passed.
- After a restart or an options reload, when the first refresh still admits the open charge or discharge row for the adopted run, that row is admitted for the rest of its quarter only: the power stays at plan power, every energy figure is scaled to the share of the quarter still ahead, and there is no catch-up. A dispatch that still runs is taken over in place; one whose dead-man lapsed during the restart is armed once. Before the first refresh the tick leaves an adopted dispatch alone; its own short dead-man bounds it meanwhile. No plan, an outage, a row not admitted or no authority still stops the run.

## Tests

- tests/test_run_renewal_every_minute.py (new: renewal until the real end, reload in every guard and hold state, settling start, restart resume)
- tests/test_beta25_runtime.py
- tests/test_beta30_execution_architecture.py
- tests/test_execution_stop_evidence.py

## Safety (release gate conditions)

Proof level: synthetic test only.

1. Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer (`backup_reserve.py`), and only when `managed_backup_reserve` is on.
2. The owner's 10 % inverter cutoff is not changed, lowered or overridden by the EMS; the reserve is never below the fixed 10 % protection.
3. No write limits discharge during a grid outage: a run is not renewed or resumed during an outage.

## Upgrade notes

- Stored options, the reserves and the learned data stay as they are.
- The first restart after installing may resume an open admitted quarter for its rest; this is the new behaviour, not a catch-up.

## Known limitations

- All proof is synthetic until the post-install check; the physical behaviour on a real installation is still to be proven.
