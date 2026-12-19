# Release notes 1.0.0-beta.79.1

Hotfix on 1.0.0-beta.79. Every point below is proven by synthetic tests only. None of it is yet proven on a live installation: the physical behaviour of the corrected reserve has not been observed on a real installation.

Points: (a) the protection floor is a fixed 10 %, (b) in managed mode the EMS reserve equals the written target, (c) the diagnostics field `floor_source`.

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

With `managed_backup_reserve` on, the EMS took the inverter's discharge-cutoff read-back as the physical floor. In managed mode that read-back is the backup reserve the EMS itself writes to register 0x0850, so the EMS fed its own output back in as an input. It then added a 4 h load margin on top: a target of 40 % became a reserve of 52.6 %. That caused an unneeded grid charge and could raise the written reserve in steps.

## What changed

- The physical/protection floor is always the fixed 10 % (`OWNER_PROTECTION_FLOOR_PERCENT`). It is never read from 0x0850 or the cutoff sensor, also with the option off.
- In managed mode the EMS reserve equals the target written to the inverter, with no load margin. The reserve sensor, the LP floor, `battery_plan` and recovery all use that one figure.
- Writes stay minimal: the loop tests show no second write, also after a restart or an options reload.

## Diagnostics

- `emergency_reserve.floor_source` is now `hard_minimum` (the fixed protection binds) or `configured_minimum` (the option binds), and `default` when the cutoff cannot be read.
- `inverter_register` is no longer reported. The cutoff is only shown in `inverter_cutoff_percent` and is never used as a floor.
- `emergency_reserve.binding` is `configured_min` or `hard_minimum`.

## Tests

- tests/test_managed_reserve_floor_loop.py (new: loop, restart and options reload)
- tests/ems/test_emergency_reserve_runtime.py
- tests/ems/test_floor_never_below_cutoff.py
- tests/ems/test_discharge_floor_reserve.py
- tests/ems/test_lp_emergency_floor.py
- tests/ems/integration/test_reserve_lp_cutoff.py
- tests/test_reserve_on_physical_floor.py
- tests/test_control_pipeline.py
- tests/test_diagnostics.py

## Safety (release gate conditions)

Proof level: synthetic test only.

1. Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer (`backup_reserve.py`), and only when `managed_backup_reserve` is on.
2. The owner's 10 % inverter cutoff is not changed, lowered or overridden by the EMS; the reserve is never below the fixed 10 % protection.
3. No write limits discharge during a grid outage.

## Upgrade notes

- After installing, `managed_backup_reserve` can be switched on again.
- Stored options, the reserves and the learned data stay as they are.
- Tooling that reads `floor_source` from the diagnostics no longer sees `inverter_register`.

## Known limitations

- All proof is synthetic until the post-install check; the physical behaviour on a real installation is still to be proven.
