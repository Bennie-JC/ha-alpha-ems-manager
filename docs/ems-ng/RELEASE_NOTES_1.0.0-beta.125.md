# Release notes 1.0.0-beta.125

Programme line beta.125 on top of 1.0.0-beta.124. The notes cover the `tolerate_role_gaps` option now read by the heating fit and the double-count alignment, the finance reconciliation work, the dashboard fixes, the reserve writer and hold counter fixes, the read-only write-budget shadow, and a distinct `quarter_decision` reason when the daily write budget is spent.

1.0.0-beta.125 is published as a pre-release (`prerelease` true, not Latest).

No new inverter register is written and no cutoff or threshold is changed. The 10 % inverter cutoff and the registers 0x0712 and 0x084F are untouched; 0x0850 is written only through the backup reserve writer.

## Options that are off by default

None of the options below is switched on by a migration, and none is switched on at install of this release. Option keys are those of `const.py`.

- `tolerate_role_gaps` (advanced options): off at install. On, up to 4 missing airco or boiler role quarters per day are filled for the heating-fit base load, and a day with at least 72 covered quarters of 96 counts for the double-count check. The option is now read by the learner (#5626, #5634, #5651).
- `financial_raise_min_benefit_floor`: off at install, absent equals off. With it on, a financial reserve raise that does not protect a planned charge and whose known benefit is below EUR 0.10 is skipped with `hold_below_min_benefit`. Pinned by a regression test (#5635); no behaviour change.
- `release_last_slot_without_night_charge`: off at install, absent equals off. Releases the last financial reserve-write slot when no grid-fed charge lies ahead and no day-long hold is planned. Criteria are in `docs/en/configuration.md`. Pinned by a regression test (#5635); no behaviour change.

## Heating fit and double-count alignment

- The heating fit reads `tolerate_role_gaps` and tolerates missing role quarters per day when building `base_kwh` (#5626).
- The alignment day coverage is lowered by the same option, so the double-count check can reach 3 valid days (#5634).
- Option label, help text and docs (EN and NL) now describe the option as read by the learner (#5651).

## Finance reconciliation

- Savings are reconciled over the days that have a row figure, and the excluded days are marked (#5625). The fields `excluded_dates` and `excluded_count` are always present, also on early-return paths.
- The per-day savings reach the reconciliation, and the excluded days are published on the sensor (`reconciliation_excluded_dates`, `reconciliation_excluded_count`) and in diagnostics (#5641).
- Finance days without a figure are listed by one shared helper used for the dashboard line and diagnostics (#5646).
- Closed gap reasons and a net result rebuild, with per-field gap counts per figure (#5618, #5638).

## Dashboard (Dutch)

- Six-figure tables: one-line amounts, real headers and a fixed column ratio (#5637).
- Legend line with the plain input name and day range (#5621); today is shown from its own regime (#5620); the year net-return card is described as markdown (#5622).
- Technical texts rewritten in plain Dutch for the director (#5640).
- Boiler cards show the real control state instead of "apparaat in schaduwmodus" (#5642).

## Reserve writer and hold counter

- Hold discharge is counted only while the reserve is binding; the rest goes to a separate counter (#5614, #5627).
- The real gate's worthy verdict is passed to the comparison (#5615, #5627).
- `write_history` keeps every reserve write of the last 7 days across the daily roll and a restart; the reserve decision log reads from it (#5616, #5639). Diagnostics and accounting only.

## Write-budget shadow

- A pure evaluator of the four per-day figures (#5636), fed read-only from the hold gate (#5644), persisted in its own Store (#5647).
- The `write_budget_shadow` diagnostics block with documented field names (#5648); see `docs/en/diagnostics.md`. It steers nothing and writes nothing.
- A replay test of the new-year evening hold asserts the shadow figures (#5649).
- The two options it depends on, `financial_raise_min_benefit_floor` and `release_last_slot_without_night_charge`, stay off by default (see above).

## Quarter decision reason

- When a worthy hold is refused because the daily write budget is spent, `quarter_decision` shows the distinct reason `hold_not_executed_write_budget` (#5650). Display and diagnostics only.

## Release gates 7-11

These lines are checked by the release workflow (see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic, not live proof.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: no price or tariff code is changed; all options above are off by default; the targeted tests are in the CI run)
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no cutoff or threshold is changed; the 10 % inverter cutoff is never written or lowered by the EMS, the registers 0x0712 and 0x084F are untouched and 0x0850 is written only through the backup reserve writer)
- Gate 9: evidence full CI run of the release PR to main (sensor values: the new sensor attributes only report excluded days; no existing sensor value is changed)
- Gate 10: evidence full CI run of the release PR to main (regression), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR, required green before release.yml is dispatched

## Install steps

- Install through HACS and restart Home Assistant.
- No option has to be switched on; all options above stay off.
- Do not update during the night charge window (02:15-05:00 UTC).
- Installation figures are reported separately and are not part of these notes.
