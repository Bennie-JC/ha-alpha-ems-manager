# Release notes 1.0.0-beta.111

This release relabels the realised saving basis in `return_levels`, adds a `savings_reconciliation` diagnostics block, keeps the restart marker valid across a config migration, shows the last known intent with a recovery marker in `next_action` during restart recovery, and measures hold settlement above the active reserve.

1.0.0-beta.111 is a full release (Latest, prerelease false). That keeps the Home Assistant update entity from offering an older version as an update.

No inverter register, cutoff, reserve level or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The route is: the full CI run of the release PR to main, then
Nightly on main after the merge, then Restart cycle on main, one after the
other. `release.yml` is dispatched only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff calculation is changed; the realised saving basis is only relabelled, the savings reconciliation sums stored figures, and the hold settlement only changes which floor `hold_kwh` is measured above), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no reserve level, cutoff or threshold is changed; the 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics and entities: the `savings_reconciliation` block, the `restart_gate` marker fields and the `next_action` recovery attributes, with the entity and docs checks), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards on the release PR, including the restart marker, config migration, next_action recovery and hold settlement tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Return levels (#4301):** the `realised_saving` basis is labelled `realised_incl_stored_value` instead of `realised_cash`.
- **Savings reconciliation (#4302):** diagnostics show per date the ledger saving next to the evaluation saving.
- **Restart marker (#4304):** a config migration no longer makes the first start cold; `restart_gate` shows `marker_present` and `marker_invalid_reason`.
- **next_action (#4305):** during restart recovery it shows the last known intent with `recovery`, `recovery_reason` and `readback_age_s`. Display only.
- **Hold settlement (#4307):** `hold_kwh` is measured above the active reserve, not above the 10 % physical floor.

## Install steps

- Install through HACS and restart Home Assistant. No manual step is needed.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.111 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests and CI). Nothing here is proven in practice on an installation yet.
