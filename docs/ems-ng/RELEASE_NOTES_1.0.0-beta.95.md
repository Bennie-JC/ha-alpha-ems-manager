# Release notes 1.0.0-beta.95

This release covers the director's six priorities: the financial hold and reserve write budget, the noise floor for the battery phantom power, a more accurate consumption forecast, aligned financial calculations, the 2027 year-transition test and practice validation. It also fixes two bugs (#3504 and #3508). It includes everything from 1.0.0-beta.94.1.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof; practice proof follows after installation. The gates are listed
as evidence, not as pass. The route is: the full CI run of the release PR to
main, then Nightly on main after the merge, then Restart cycle on main, one
after the other. `release.yml` is dispatched with `prerelease=false` only when
they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the financial hold budget, the aligned finance day row and aggregates and the year-boundary rows; tests/test_ems_finance_day_store.py, tests/ems/insight/test_day_history.py, tests/test_beta42_day_finalisation.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: financial raises go through the managed writer only; the 10 % inverter cutoff and the other registers are untouched; tests/test_backup_reserve_writer.py, tests/test_financial_reserve_handover.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (diagnostics: the new fields for unwritten holds, the load backtest, return levels and recurring faults; tests/test_diagnostics.py, tests/test_diagnostics_ems.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including the forecast, accounting and finance tests changed on this line), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md), required green before release.yml is dispatched

## What changed for you

- **Financial hold and reserve write budget.** The financial raise is kept through a charge quarter when another hold follows (#3480). The last raise slot of the day is reserved for a valuable hold (#3495). A new diagnostics field lists planned holds that were not written (#3499). The restart gate no longer stays shut on a refused charge row far ahead (#3502, same fix as 1.0.0-beta.94.1).
- **Noise floor for the battery phantom (#3483).** Battery power at or below 120 W is register noise and is ignored in the accounting feeds (#3492). Steering, reserve guards and the power sensor are unchanged.
- **More accurate consumption forecast.** Causal backtest in diagnostics (#3494), weather-path base profile with recency and day-type weights (#3497), heating spread over the day (#3503), persisted component bias (#3506), a P10/P90 band for the base load (#3507) and temperature- and day-type-aware boiler and air-conditioning add-back (#3510).
- **Aligned financial calculations.** The evaluation path uses the same flows and the sealed rates of the seal path (#3498, #3500), the day check is a two-route check (#3465), the finance day row gains sealed SoC and rate, hindsight cost, fault causes, gross cash saving, load-basis offset and revaluation term (#3453, #3454, #3458, #3459, #3462, #3501), plus `return_levels` and `recurring_faults` (#3457, #3460), and the aggregates gain the net-result terms (#3496). Definitions are corrected in the docs (#3464, #3472, #3481, #3493, #3463).
- **2027 year transition.** End-to-end replay across 31 December and 1 January (#3466, #3482), finance rows and aggregates across the boundary (#3490) and the feed-in value of negative-price quarters (#3491).
- **Practice validation.** The new diagnostics make the update checkable on the installation; see the proof section.
- **Bugfix #3504.** The decision explanation lost `reserve_level`, `level_source` and `recovery_mode` when the battery is held at the reserve. It keeps them now (#3505).
- **Bugfix #3508.** The expected-boiler sensor showed unknown while `plan_rows` held a full boiler plan, because `boiler_buffer` was not mapped to the boiler category. It is mapped now (#3509).

## Install steps

- Install through HACS and do a full Home Assistant restart (not only a reload of the integration). There is no new options step and no dashboard rebuild.

## What changed

See [`CHANGELOG.md`](../../CHANGELOG.md) section 1.0.0-beta.95 for the full list with issue numbers.

## Proof

All proof is synthetic (unit tests). Nothing in this release is proven in practice on the installation yet; practice proof follows after installation.
