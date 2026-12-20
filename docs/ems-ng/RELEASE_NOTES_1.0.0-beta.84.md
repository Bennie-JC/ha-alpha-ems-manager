# Release notes 1.0.0-beta.84

Release on 1.0.0-beta.83 that makes the finance figures complete and readable: sealed finance rows are completed when the day evaluation arrives late, the day figures and the SoC term are labelled, every finance figure shows its wear rate with a mismatch check, and a planned charge that did not happen gets a reason. The proof is synthetic only.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The full CI follows on the release PR, so the gates are listed
as evidence with a test reference, not as pass. Practice validation on the
installation follows after installation.

- Gate 7: evidence (financial correctness, finance code changed in this release, so nothing is carried over: tests/test_ems_finance_day_store.py, tests/test_insight_missed_wiring.py, tests/ems/insight/test_day_history.py, tests/test_beta42_battery_return.py, tests/test_realised_savings.py, tests/test_lp_plan_source_sensors.py, tests/test_diagnostics.py and tests/test_docs_financial_release_validation.py; the full CI on the release PR decides pass)
- Gate 8: evidence carried over from 1.0.0-beta.83 ([`RELEASE_NOTES_1.0.0-beta.83.md`](RELEASE_NOTES_1.0.0-beta.83.md)); no backup reserve code changed in this release
- Gate 9: evidence (diagnostics: tests/test_diagnostics.py for `wear_rate_audit` and tests/ems/insight/test_evidence_sections.py for `execution_gap`; the full CI on the release PR decides pass; practice validation follows after the installation)
- Gate 10: evidence (regression: tests/test_release_regressions.py and the new tests of #3178, #3179, #3180 listed under gate 7; the full CI on the release PR decides pass)
- Gate 11: evidence carried over from 1.0.0-beta.81.2 ([`RELEASE_NOTES_1.0.0-beta.81.2.md`](RELEASE_NOTES_1.0.0-beta.81.2.md), scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md); no restart-cycle run for this release yet (pass or fail is set by the release step only)

## What changed

### Finance rows

- A sealed `finance_days` row whose day evaluation arrives after sealing is completed: only `actual_net_cost_eur`, `plain_self_consumption_cost_eur` and `missed_eur` that are still empty are filled, with a finite value; an existing value is never overwritten. This runs when the day is closed and once at setup for rows that are still open. (#3178)

### Day figures

- `battery_return` `daily_delta_eur` entries gain `soc_adjust_eur` and `total_eur`; `daily_delta_eur` stays the realised figure without the SoC revaluation, and the new `daily_delta_basis` is `realised_excluding_soc_revaluation`. Both new values are `null` when the source has no SoC term. (#3179)
- The insight report `comparison` gains `basis` (`baseline_cost_minus_realised_cost`) next to `saving_vs_baseline_eur`. (#3179)

### Wear rate

- The realised savings sensors gain the attribute `wear_rate_applied_now_eur_per_dc_kwh`, next to the sealed minimum and maximum. (#3180)
- Diagnostics: the `wear_cost` block gains `wear_rate_audit` with `applied_now`, `sealed_days`, `evaluation_days` and `mismatch_days` (newest 31 days; a mismatch only when both rates exist and differ by more than 1e-6; `reason` when a source is unreadable). (#3180)

### Plan execution

- Each quarter's `execution` evidence entry gains `execution_gap`: `not_commanded`, `not_executed` or `discharged_instead` when a planned charge reached less than a quarter of the plan, else `null`. (#3181)

## How to verify after installation

- Diagnostics: `wear_cost.wear_rate_audit.mismatch_days` is empty.
- The `battery_return` attributes show `soc_adjust_eur`, `total_eur` and `daily_delta_basis`.

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings change. Stored finance rows are completed in place; no data is removed. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
