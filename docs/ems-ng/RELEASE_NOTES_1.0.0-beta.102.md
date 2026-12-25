# Release notes 1.0.0-beta.102

This release contains three changes: the release-workflow fix, the charge-slot horizon fix for the backup reserve, and the move of the climate automation switches from the device controls to configuration.

1.0.0-beta.102 is published as a full release (Latest) with the new `release.yml` default (`prerelease` is false unless set), not via a manual flag. That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no savings or tariff calculation is changed), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the charge-slot horizon fix only limits how far a financial charge slot is protected; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the moved climate switches are config options, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Release workflow (#4034):** a release is a full release (Latest) by default; `prerelease` is an explicit input, and `promote_existing` promotes an existing pre-release.
- **Charge-slot horizon (#4035):** the backup reserve protects a financial charge slot only up to the next local midnight, because the budget resets daily.
- **Climate switches moved to configuration (#4040):** the central and per-room climate automation switches are no longer in the device controls. They are moved to configuration, not removed; behaviour is unchanged. Control Mode and the EV controls stay in the controls.

## Install steps

- Install through HACS and restart Home Assistant. Set the climate automation switches under the integration configuration from now on.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.102 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). None of the items is proven in practice on the installation yet.
