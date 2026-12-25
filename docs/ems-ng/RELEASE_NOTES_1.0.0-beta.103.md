# Release notes 1.0.0-beta.103

This release contains three changes: post-write peak diagnostics for the backup reserve, Dutch public holidays as weekend day type in the load forecast, and the `self_consume_flat_price` decision reason.

1.0.0-beta.103 is a full release (Latest, prerelease false, the `release.yml` default). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11


These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no savings or tariff calculation is changed), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the post-write peak field is observe-only and writes no register; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the new `post_write_peak` diagnostics field and `day_type_reason`, and the new decision-reason state, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR; the holiday day type affects the load forecast only and the LP, learned days and stored history are unchanged), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Post-write peak diagnostics (#4056):** diagnostics record the peak battery discharge power in the 60 s after a backup-reserve write in `post_write_peak` and flag it above the discharge ceiling. It is observe-only and writes no register.
- **Holidays as weekend (#4057):** Dutch public holidays, including 25-12, 26-12 and 1-1, use the weekend profile in the load forecast. Diagnostics show the chosen day type and its reason in `day_type_reason`. The holiday day type affects the forecast only; the LP, learned days and stored history are unchanged.
- **Flat-price decision reason (#4055):** at a flat price the decision reason shows `self_consume_flat_price` instead of `discharge_high_price`. Automations that match `discharge_high_price` may now see `self_consume_flat_price`.

## Install steps

- Install through HACS and restart Home Assistant. Check any automation that matches the decision reason `discharge_high_price`.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.103 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). None of the items is proven in practice on the installation yet.
