# Release notes 1.0.0-beta.105

This release contains two small fixes: the EV plan sensors report unknown with the reason `not_connected` when no car is connected, and the battery wear figure for today exposes its DC discharge basis with a clearer cost per cycle definition. It also carries the three CI drift fixes of 1.0.0-beta.104 (tests, and the diagnostics `gap_breakdown.per_quarter` capped at 16 rows with a new `per_quarter_total`).

1.0.0-beta.105 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the wear change only exposes the DC discharge basis already used for the wear figure, and no tariff calculation is changed), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, register or write path is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the EV plan sensor reason and the new wear attribute, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR; the LP, learned days and stored history are unchanged), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **EV plan sensors (#4139):** the EV plan sensors show unknown with the reason `not_connected` when no car is connected, and the stale EV plan is dropped.
- **Battery wear today (#4140):** the DC discharge basis behind the wear figure is exposed, and the cost per cycle definition states that equivalent cycles count charge and discharge, so it assumes an equal split.

## Install steps

- Install through HACS and restart Home Assistant. No automation change is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.105 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). None of the items is proven in practice on the installation yet.
