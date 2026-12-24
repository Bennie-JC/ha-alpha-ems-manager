# Release notes 1.0.0-beta.99

This small release is beta.98 plus one fix: a financial hold that was restored after a Home Assistant restart now waits, instead of ending, while the battery SoC is unknown, steering is inactive or the outage gate is still pending. Nothing else changes compared with 1.0.0-beta.98.

**EV and boiler stay in shadow mode.** Nothing is sent to the charger, the car or the boiler. No inverter register, cutoff, reserve level, threshold or write gate is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof; practice proof on the installation is still open. The gates are
listed as evidence, not as pass. The route is: the full CI run of the release PR
to main, then Nightly on main after the merge, then Restart cycle on main, one
after the other. `release.yml` is dispatched with `prerelease=false` only when
they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: unchanged from beta.98; the restored hold no longer ends early, tests/test_backup_reserve_startup_path.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: a restored financial hold waits while SoC is unknown, steering is inactive or the outage gate is pending; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; tests/test_backup_reserve_startup_path.py, tests/test_backup_reserve_writer.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics: the backup reserve section gains the restored_hold_state key; tests/test_diagnostics_backup_reserve_eps.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Restored hold waits.** After a restart, a restored financial hold is no longer ended while the SoC is unknown, steering is inactive or the outage gate is pending; it waits and continues once the state is known (#3887). The backup reserve diagnostics show `restored_hold_state`.

## Install steps

- Install through HACS and do a full Home Assistant restart. There is no options step and no migration.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.99 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). The fix is not proven in practice on the installation yet; practice proof is still open and follows after installation.
