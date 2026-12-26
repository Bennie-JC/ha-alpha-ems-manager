# Release notes 1.0.0-beta.105

This release contains the EV plan sensors reporting unknown with the reason `not_connected` when no car is connected, the battery wear figure for today exposing its DC discharge basis, a quarter-aligned and restart-proof shadow EV plan with its own store, and two new read-only diagnostics blocks, `planned_vs_feasible` and `write_feasibility`. It also carries the three CI drift fixes of 1.0.0-beta.104 (tests, and the diagnostics `gap_breakdown.per_quarter` capped at 16 rows with a new `per_quarter_total`).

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
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the EV plan sensor reason, the new wear attribute and the two new diagnostics blocks, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR; the LP and learned days are unchanged, the only new stored data is the shadow EV plan store, and the new diagnostics blocks are read-only or shadow-only), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **EV plan sensors (#4139):** the EV plan sensors show unknown with the reason `not_connected` when no car is connected, and the stale EV plan is dropped.
- **Battery wear today (#4140):** the DC discharge basis behind the wear figure is exposed, and the cost per cycle definition states that equivalent cycles count charge and discharge, so it assumes an equal split.
- **EV plan quarter boundaries (#4145):** `planned_start` and `expected_end` land on quarter boundaries (:00, :15, :30, :45).
- **EV plan store (#4146):** the shadow EV plan is persisted in its own store, backed up and never migrated.
- **EV plan after a restart (#4147):** the stored plan is restored after a Home Assistant restart, so the planned times do not move. It is dropped when the car is unplugged, the departure, charger limits or efficiency change, or the energy need differs by more than 1.5 kWh.
- **Planned versus feasible (#4149):** a read-only diagnostics block compares the plan with the learned power ceiling per quarter and passes through the skipped-hold counts.
- **Write feasibility (#4150):** a shadow-only diagnostics block replays the hold gate over the planned holds. Nothing steers on it and no write changes.

## Install steps

- Install through HACS and restart Home Assistant. No automation change is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.105 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). None of the items is proven in practice on the installation yet.
