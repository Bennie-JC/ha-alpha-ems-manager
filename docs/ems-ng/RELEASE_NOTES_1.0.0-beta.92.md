# Release notes 1.0.0-beta.92

Release on 1.0.0-beta.91 that prepares the tariff gate for the 2027 year boundary (confirmed 2027 energy tax and reduction, Frank Energie dynamic 2027 components, a gate that no longer blocks on non-blocking unconfirmed kinds) and makes the financial reserve writes cheaper and explainable (low-benefit holds are skipped, every write reports its reason and benefit, the planned charge protection keeps its write budget).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
gates are listed as evidence, not as pass. The route is: the full CI run of the
release PR to main, then Nightly on main after the merge, then Restart cycle on
main, one after the other. `release.yml` is dispatched with `prerelease=false`
only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the 2027 tariff gate and the financial hold write budget; tests/ems/test_tariffs_frank_2027_boundary.py, tests/ems/test_tariffs_statutory.py, tests/test_backup_reserve_writer.py and tests/ems/execution/test_financial_reserve_target.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: the financial hold raise is skipped below a minimum benefit and keeps write budget for the planned charge protection; the 10 % inverter cutoff and the registers are untouched; tests/test_backup_reserve_writer.py and tests/test_financial_reserve_handover.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics: the awaited 2027 components in the gate diagnostics and the reason, benefit and daily summary of every financial reserve write; tests/test_diagnostics.py, tests/test_reserve_decision_log.py and tests/test_ems_runner_tariff_gate.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including tests/ems/test_tariffs_registry.py and tests/ems/test_tariffs_frank_2027_boundary.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md; the backup reserve state gains additive optional keys that must round-trip through a restart), required green before release.yml is dispatched

## What changed for you

- The tariff gate knows which 2027 components are still awaited and from when it blocks, and shows that in its diagnostics.
- The 2027 energy tax (0.08802) and the tax reduction (519.58) are confirmed in the catalogue. The source is the Ministry of Finance document; the statute text was not read. A component is only confirmed when a primary source shows it.
- Frank Energie dynamic 2027: `purchase_markup` and `fixed_monthly` (EUR 7.25/month) are confirmed in the catalogue.
- A confirmed 2027 profile that lists only non-blocking kinds (for example `fixed_monthly`) as unconfirmed no longer blocks the gate.
- A financial hold raise whose expected benefit is below a minimum is skipped, and hold is not toggled for a single quarter. This means fewer reserve writes.
- Every financial reserve write reports its reason and expected benefit in diagnostics, with a daily summary of low-benefit writes and skipped holds.
- When raising for intraday holds, the write budget for the planned charge protection is kept.

## Install steps

- Install through HACS and restart Home Assistant, as for any version. There is no new steps file, no options step and no dashboard rebuild.
- No storage migration and no schema change. The backup reserve state gains two additive optional keys, `low_benefit_writes_today` and `hold_skips_today`, and the write log entries carry `benefit_eur`. A state stored by an earlier version loads unchanged: a missing key reads as empty or zero, and the counters reset on a new day.
- Tariff catalogue `data_version` is 20 (it was 17 in beta.91; it moved 17 to 20 in this line for the confirmed 2027 components). Learning data and stored days are kept on upgrade.

## What changed

### Tariff gate and catalogue (2027 readiness)

- Year-boundary regression tests for the gate: confirmed, missing markup, announced energy tax. (#3387)
- `RULES_2027` constant notes reconciled with the registry; the status stays announced. (#3388)
- Gate diagnostics show the awaited 2027 components and from when the gate blocks. (#3389)
- Energy tax 0.08802 and tax reduction 519.58 for 2027 confirmed from the Ministry of Finance document. (#3390)
- An unconfirmed non-blocking kind such as `fixed_monthly` no longer blocks the gate. (#3395)
- Frank Energie dynamic 2027 `purchase_markup` confirmed. (#3396)
- Frank Energie dynamic 2027 `fixed_monthly` 7.25 confirmed. (#3397)

### Financial reserve hold write budget

- Low-benefit holds are skipped and there are no single-quarter toggles. (#3384)
- Reason and benefit per write in diagnostics, with a persistent daily summary. (#3385)
- Budget kept for the planned charge protection when raising for intraday holds. (#3386)

## Not in this release

- #3338 is blocked and its change was reverted. It is not part of this release.

## Proof

All proof is synthetic (unit tests). Nothing on this line is proven in practice on the installation yet: the 2027 gate behaviour only shows at the year boundary, and the write savings need live Shadow/Live days to measure.
