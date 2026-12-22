# Release notes 1.0.0-beta.94

This release fixes a block of trading at the 2027 year boundary, completes the wear and finance day row bookkeeping, makes the financial reserve start in the right round after a restart, and adds three diagnostics fields. It includes everything from 1.0.0-beta.93.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
gates are listed as evidence, not as pass. The route is: the full CI run of the
release PR to main, then Nightly on main after the merge, then Restart cycle on
main, one after the other. `release.yml` is dispatched with `prerelease=false`
only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the year-boundary tariff gate, the settlement baseline and the finance day row; tests/ems/test_tariffs_frank_2027_boundary.py, tests/ems/test_tariffs_status_check.py, tests/test_ems_finance_day_store.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the backup reserve step and the financial raise after a restart go through the managed writer only; the 10 % inverter cutoff and the other registers are untouched; tests/test_backup_reserve_writer.py, tests/test_financial_reserve_handover.py, tests/test_financial_reserve_recovery_round.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics: the new fields next_year_block_reason, executed_basis and own_mode_far_row_guard, and next_year_ready; tests/test_diagnostics.py, tests/test_diagnostics_ems.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including the wear, day history and tariff tests changed on this line), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md; one start-up back-fill of stored wear and finance rows), required green before release.yml is dispatched

## What changed for you

- **2027 year boundary.** A supplier profile for next year now counts as confirmed when every blocking kind in it is confirmed by the tariff catalogue, so the tariff gate no longer blocks trading when the year rolls over. A tariff update that only switches the unit of a kind is reported as `unit_changed:<kind>`. A regression test covers the day that spans midnight from 31 December to 1 January.
- **Diagnostics `next_year_ready`** now includes the next-year profile confirmation, so it never reads ready while the gate would block. New field `next_year_block_reason` (`none`, `kind_missing`, `kind_unconfirmed` or `profile_unconfirmed`) in the tariff gate block, in the daily next-year check and in the per-contract list.
- **Reserve after a restart.** The backup reserve step runs again in the refresh where the LP becomes the live source, so the financial hold starts in that round. The first financial raise after a restart is logged as kind `financial` with its benefit, and the reassert budget stays correct.
- **Wear.** An unknown cycles-per-year estimate resolves to a fixed prior (one cycle per day), never to factor 1.0. The wear exposure history is back-filled once, idempotently, from measured battery counters. The wear fields of the finance day row are completed after the day is sealed, and existing rows are back-filled.
- **Finance day row and settlement.** The settlement baseline uses the real AC load instead of the house load with conversion losses. Execution faults are reported apart from the structural hindsight gap (`missed_execution_eur`, `missed_planning_eur`). The day row carries a rolling 7- and 30-day missed value per regime as a shadow signal.
- **Night charge diagnostics.** `executed_basis` names the basis of the executed night-charge totals (`dc`). `own_mode_far_row_guard` reports (diagnostic only, no steering effect) whether own mode was engaged for a blocked modelled-price row far ahead: status `idle`, `ok` or `violated`.

## Install steps

- Install through HACS and do a full Home Assistant restart (not only a reload of the integration). There is no new options step and no dashboard rebuild.
- No schema change and no new options. On the first start the stored wear history and finance day rows are completed once; learning data and stored days are kept.

## What changed

- Fix: next-year profile confirmed by the catalogue when every blocking kind is catalogue-confirmed; `unit_changed:<kind>` in classify_update; midnight-spanning 31-12 to 1-1 regression test. (#3434, #3436)
- Fix: `next_year_ready` includes the profile confirmation; new `next_year_block_reason`. (#3435, #3437)
- Wear: unknown cycles-per-year resolves to a fixed prior. (#3409, #3421)
- Wear: back-fill of the exposure history from measured battery counters. (#3410, #3418)
- Wear: tests for the seal deferral cap boundary (refreshes 11, 12, 13) and the planner wear value with unknown cycles per year. (#3412, #3422)
- Settlement: baseline on the real AC load, with coverage persisted in the evidence record. (#3411, #3413, #3414, #3419)
- Finance day row: rolling 7- and 30-day missed value per regime. (#3415, #3423)
- Finance day row: execution faults reported apart from the hindsight gap. (#3416, #3424)
- Finance day row: wear fields completed once after the seal, and existing rows back-filled. (#3430, #3431, #3432, #3433)
- Reserve: backup reserve step re-run in the round where the LP becomes live. (#3426, #3428)
- Reserve: first financial raise after a restart logged as kind `financial` with its benefit; reassert budget kept correct. (#3427, #3429)
- Diagnostics: `executed_basis` and `own_mode_far_row_guard`. (#3417, #3420)
- Sync: release 1.0.0-beta.93 merged into this line. (#3425)

## Proof

All proof is synthetic (unit tests). Nothing on this line is proven in practice on the installation yet.
