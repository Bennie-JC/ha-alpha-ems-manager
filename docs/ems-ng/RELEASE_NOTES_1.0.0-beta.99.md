# Release notes 1.0.0-beta.99

This is a small release on top of 1.0.0-beta.98. It contains one fix: a financial hold restored after a restart now waits, instead of ending, while the battery SoC is unknown, steering is inactive or the outage gate is pending. It includes everything from 1.0.0-beta.98.

**EV and boiler stay in shadow mode.** Nothing is sent to the charger, the car or the boiler. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched. Register 0x0850 is written only through the managed backup reserve writer. No reserve level, threshold or write gate changes in this release.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof; practice proof on the installation is still open. The gates are
listed as evidence, not as pass. The route is: the full CI run of the release PR
to main, then Nightly on main after the merge, then Restart cycle on main, one
after the other. `release.yml` is dispatched with `prerelease=false` only when
they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: unchanged by this release; the finance day store and replay tests run in the full CI), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: a restored financial hold waits while SoC is unknown, steering is inactive or the outage gate is pending; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 only through the backup reserve writer; tests/test_backup_reserve_startup_path.py, tests/test_backup_reserve_writer.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics: the `backup_reserve` block has one new key, `restored_hold_state`; tests/test_diagnostics_backup_reserve_eps.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Restored hold waits instead of ending (#3887).** After a restart, a restored financial hold is no longer ended when the SoC is unknown, steering is inactive or the outage gate is pending. The writer keeps the hold and waits. Diagnostics show the state in the new `restored_hold_state` key of the `backup_reserve` block (see `docs/en/diagnostics.md` and `docs/nl/diagnostics.md`).

## Install steps

- Install through HACS and do a full Home Assistant restart (not only a reload of the integration). There is no required options step and no config migration.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.99 for the full list with issue numbers.

## Proof

The fix is proven by synthetic tests only (unit tests and CI). It is not proven in practice on the installation yet; practice proof follows after installation.
