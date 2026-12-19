# Release notes 1.0.0-beta.79

Feature release on 1.0.0-beta.78. Every point below is proven by synthetic tests only. None of it is yet proven on a live installation: the physical behaviour of the managed backup reserve and of the inverter-side guard has not been observed on a real installation.

Points: (a) the EMS manages the inverter backup reserve register, (b) exactly one reserve guard, (c) a configurable register probe interval.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). A pass below means the
gate's repository tests are green; it is synthetic proof, not live proof.

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## What changed

### Managed backup reserve (#2985)

- New module `backup_reserve.py`: the EMS writes the inverter backup reserve register 0x0850 from the resolved reserve target.
- Option `managed_backup_reserve`, default OFF.
- It writes only when the reserve level changes, not on every cycle, to keep persistent inverter writes to a minimum.
- After settling it reads the register back. It fails safe: on a mismatch there is no retry and the EMS hold stays.
- The level is never below the inverter's permanent protection value (10 % minimum).
- Registers 0x0712 and 0x084F are never written.

### One reserve guard (#2986)

- When the managed reserve read-back is green and fresh, the inverter guards the reserve and the permanent EMS dispatch hold is not used.
- Otherwise the existing EMS hold stays as the fallback.
- Kill switch option `inverter_guards_reserve`, default ON.
- The diagnostics show the active guard: `inverter` or `ems_fallback`.

### Register probe interval (#3010)

- The probe read interval is configurable from 60 to 900 s on the advanced options step (option `probe_interval`, default 900, the previous fixed value).

## Tests

- tests/test_dispatch_deadman_short.py `test_dispatch_paths_never_write_a_reserve_register`
- tests/test_dispatch_deadman_short.py `test_only_the_managed_writer_writes_0x0850_with_an_allowed_level`
- tests/test_backup_reserve_writer.py
- tests/test_reserve_guard_choice.py
- tests/test_register_probe_wiring.py
- tests/test_options_advanced.py

## Safety (release gate conditions)

Proof level: synthetic test only.

1. Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer (`backup_reserve.py`), and only when `managed_backup_reserve` is on.
2. The owner's 10 % inverter cutoff is not changed, lowered or overridden by the EMS; the managed level is never below the inverter's permanent protection value.
3. No write limits discharge during a grid outage.

## Upgrade notes

- After installing, enable `managed_backup_reserve` in the options if you want the EMS to manage the inverter backup reserve. It is OFF by default, so nothing changes until you do.
- `inverter_guards_reserve` defaults to ON. With a green, fresh read-back the inverter guards the reserve; the EMS hold remains the fallback in every other case.
- `probe_interval` defaults to 900 s, as before.
- Stored options, the reserves and the learned data stay as they are.

## Known limitations

- All proof is synthetic until the post-install check; the physical behaviour on a real installation is not yet proven.
- The managed reserve needs a working inverter connection; without a green read-back the EMS hold guards the reserve.
