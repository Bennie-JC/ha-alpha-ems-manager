# Release notes 1.0.0-beta.91

Release on 1.0.0-beta.90 that stops sealing a finished day with the fallback wear rate while the cycles-per-year estimate is unknown, makes the wear rate in the finance day rows and in insight/finance match the planner rate, and records the covered-quarter count of an incomplete daily comparison.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. Nothing in this release is proven on the installation yet. The
gates are listed as evidence, not as pass. The route is: the full CI run of the
release PR to main, then Nightly on main after the merge, then Restart cycle on
main, one after the other. `release.yml` is dispatched with `prerelease=false`
only when they are green.

- Gate 7: evidence full CI run of the release PR to main (financial correctness: the sealed wear rate of a finished day is no longer the fallback while the cycles-per-year estimate is unknown, and the wear rate matches the planner rate; tests/test_net_return_wear_rate.py, tests/test_wear_input_parity.py and tests/test_ems_finance_day_store.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 8: evidence full CI run of the release PR to main (reserve protection: no change to the backup reserve or to any inverter write in this release; the reserve tests run in the full shards), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 9: evidence full CI run of the release PR to main (sensor values and diagnostics: the wear rate in insight/finance, the finance day row fields and the `incomplete_inputs` coverage counts; tests/ems/insight/test_day_history.py, tests/ems/insight/test_daily_evaluation.py and tests/test_insight_missed_wiring.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 10: evidence full CI run of the release PR to main (regression: the full test shards, including tests/ems/tariffs/test_tariff_gate_user_confirmed_frank_2026.py), plus the Nightly run on main after the merge, required green before release.yml is dispatched
- Gate 11: evidence Restart cycle run dispatched on main after the merge of the release PR (restart-cycle harness in scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md; the finance day store round-trips an additive row, no restart behaviour changes), required green before release.yml is dispatched

## What changed for you

- The finance day rows and the wear rate shown in insight/finance now match the rate the planner uses. They are no longer sealed with the fallback rate while the cycles-per-year estimate is still unknown: the seal waits for the estimate (at most 12 refreshes, and never across a month boundary), then seals as before.
- Each finance day row now also keeps the wear rate it was booked at and whether that rate came from a known cycles-per-year basis.
- A daily comparison that is `incomplete_inputs` now says how many quarters were covered and how many are needed.

## Data and storage migration

No migration. The finance day row gains two optional fields (`wear_rate_eur_per_dc_kwh`, `wear_cpy_known`). The row `schema` stays 1 and no storage version changes. The decoder reads a missing field as `None`, so days stored by earlier versions load unchanged. Learning data and stored days are kept on upgrade. Days already sealed with the fallback rate are not rewritten.

## What changed

### Net return and insight

- `net_return.py`: a finished day waits for `wear_inputs.cpy_known` before it is sealed; after 12 consecutive refreshes it is sealed with the fallback. A day from an earlier month is never deferred. The last seal attempt reports `deferred` / `wear_estimate_unknown`. (#3373, #3377)
- `resolved_wear_dc` is called with the shared `WEAR_APPLY_RAISE` at every planner-rate call site. (#3375, #3379)
- `ems/insight/day_history.py`: `FinanceDay` and its encode/decode carry the sealed wear rate and the `wear_cpy_known` flag. (#3376, #3380)
- `ems/insight/daily_evaluation.py`, `ems_runtime/missed.py`: an `incomplete_inputs` record carries `coverage_quarters` and `min_coverage_quarters`. (#3374, #3378)

### Tests and documentation

- New regression test: a user-confirmed Frank Energie 2026 dynamic profile passes the trading gate end to end. (#3381, #3382)
