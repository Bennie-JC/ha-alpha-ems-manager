# Release notes 1.0.0-beta.121

Programme line beta.121 on top of 1.0.0-beta.120. It adds one new option for the financial hold reserve, fixes one false alarm in the reserve diagnostics and fixes the start and restart behaviour of the load forecast metric `since_install`.

1.0.0-beta.121 is published as a full release (Latest) with `prerelease` false.

No new inverter register is written and no cutoff or threshold is changed by this release. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Merged changes

- #5387, #5388: option `financial_keep_adjacent_hold` (default OFF). When the plan row covering now is no longer a hold but the plan holds again within the next quarter, the financial reserve stays at the hold level and no `financial_end` is written. Writer gates (interval, daily cap, last slot, end write) are unchanged; with the option off nothing changes. Documented in en and nl.
- #5389 (closes #5386): `backup_reserve.unprotected_valuable_hold` stays inactive when a fresh reserve readback already covers the hold. The cover is judged by the floor of the SoC only, not by the target comparison. Documented in en and nl.
- #5393 (closes #5390): load forecast metric `since_install` starts at a fixed 2027-01-02 local time and keeps its state over a restart.
- #5392 (closes #5391): documentation only: beta.120 release notes backfilled, `holiday_period_day_type` moved in the changelog and the D-0552 rollback criteria recorded.

## Options

- `financial_keep_adjacent_hold`: new, default OFF. No behaviour change until you switch it on.

## Rollback criteria (D-0552, D-0579)

On 31-12-2026 and 1-1-2027 a load forecast deviation above 20 % is not a trigger for a rollback, because the holidays distort consumption. The criteria for real faults (exceptions, sensors, execution) apply from installation.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no price, tariff or finance code is changed)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (entities: no entity is added or removed)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.
- Do not update during the night charge window (02:15-05:00 UTC).
