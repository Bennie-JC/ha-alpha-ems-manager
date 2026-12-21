# Release notes 1.0.0-beta.90

Release on 1.0.0-beta.89 that reports a tariff component confirmed by the user as source `user`, and updates the tariff catalogue (NextEnergy 2026 fixed monthly fee, Zonneplan feed-in fee). Both catalogue values are unconfirmed.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
gates are listed as evidence, not as pass. The route is: the full CI run of the
release PR to main, then Nightly on main after the merge, then Restart cycle on
main, one after the other. `release.yml` is dispatched with `prerelease=false`
only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no tariff amount is used from an unconfirmed catalogue value; the new unconfirmed catalogue values are not counted by the calculator; tests/ems/test_tariffs_terms.py and tests/ems/test_tariffs_registry.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no change to the backup reserve or to any inverter write in this release; the reserve tests run in the full shards), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (sensor values and diagnostics: the `field_status` rows with `source` `user`; tests/ems/test_tariffs_confirmation_scope.py and tests/test_registry_notice.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including the tariff registry tests), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md; no restart behaviour changes in this release), required green before release.yml is dispatched

## What changed

### Tariffs

- `field_status` (`ems/tariffs/terms.py`): a component whose catalogue value is not confirmed, but whose kind the user confirmed, now reports `status` `confirmed`, `source` `user` and `reason` `user_confirmed`. A confirmed catalogue value still reports `catalogue` / `catalogue_confirmed`; a user override, a missing value and an unconfirmed condition are unchanged. No amount is carried and no gap becomes 0. (#3367, #3368, #3369, #3370)
- Catalogue `data_version` 16 → 17 (`registry.json`, with `registry_index.json` hash updated).
- NextEnergy 2026 dynamic: `fixed_monthly` 5.99 → 7.99 eur, profile version 1 → 2. Status `assumed`, not confirmed: the source page gives no VAT basis, no period and no effective date. (#3371)
- Zonneplan dynamic profiles: new `feed_in_fee_per_kwh` 0.0 eur per kWh (two entries). Status `assumed`, not confirmed: the source excludes only fixed feed-in costs, so variable ones are not ruled out. (#3371)

### Tests and documentation

- New and updated tests pin the user-confirmed status and the catalogue values; no other production code changed.
