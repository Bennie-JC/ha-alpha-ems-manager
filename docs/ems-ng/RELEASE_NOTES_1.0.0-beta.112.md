# Release notes 1.0.0-beta.112

This release adds diagnostics only: the savings reconciliation rows carry the stored term figures of both days, the dispatch-start probe shows each candidate's offset to HA time, and a `dwell_smoothing` block compares the LP charge total with the published one. It also stops the shadow evidence from reporting a stale `not_recognised` verdict, gives a quarter without a valid plan a `no_plan` history row, and adds a synthetic year-change clock sweep regression test.

1.0.0-beta.112 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the savings reconciliation only shows stored figures and plain differences, and the year-change clock sweep is a synthetic test), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the `savings_reconciliation` row fields, the `dwell_smoothing` block, `deltas_to_now_s` in the dispatch-start probe, the shadow evidence verdict and the `quarter_history` reason `no_plan`, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including the savings reconciliation, dispatch-start probe, quarter history, shadow evidence and year-change clock sweep tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Savings reconciliation (#4322):** each row also shows the stored-value rate, SoC start and end, SoC adjustment, stored value, load basis offset and day path gap of both days, plus the plain rate and SoC end differences. Nothing is recomputed.
- **Dispatch-start probe (#4323):** each sample publishes `deltas_to_now_s` next to `deltas_to_claim_written_s`. Diagnostics only.
- **Dwell smoothing (#4317):** the `dwell_smoothing` block compares the LP charge total with the published one. Numbers only.
- **Shadow evidence (#4314):** `last_verdict` reads `skipped_gate_open` instead of a stale `not_recognised`.
- **Quarter history (#4315):** a quarter with samples but no plan leaves a row with reason `no_plan`.
- **Test (#4313):** a synthetic year-change clock sweep regression test.

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.112 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). Nothing here is proven in practice on an installation yet. The year-change sweep uses synthetic clocks and plan windows; no real year change has been observed.
