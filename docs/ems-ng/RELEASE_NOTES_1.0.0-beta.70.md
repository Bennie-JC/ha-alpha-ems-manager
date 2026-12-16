# Release notes 1.0.0-beta.70

Feature and fix release on top of 1.0.0-beta.69. It carries everything merged on the beta.70 programme branch: night-charge fixes, a charge headroom margin and ceiling flag, two safety fixes around the export gate and the own floor hold, forecast and learning fixes, dashboard fixes and tariff option changes. The per-change list is in [`CHANGELOG.md`](../../CHANGELOG.md).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- Night charge: a charge that hits the load guard is reduced or paused instead of stopping the whole row (#2396); the dead-man expected end is fixed (#2373); the last execution stop and its stop tick are persisted so the stop reason stays visible (#2407).
- Charge ceiling and margin: the optimizer has a charge headroom margin and a ceiling flag (#2393); the reported catch-up request is capped at the inverter ceiling and the uncapped rate stays as its own diagnostic (#2379).
- Export gate: the planner no longer plans battery export while export is refused (#2418).
- Hold release: the own 0 kW floor hold is released while SoC is above the floor and the admitted action is not executed (#2422).
- Forecast and learning: the load and PV forecast-error trends now get samples (#2413); the bias correction is bounded and automatic (#2388); the weather error table is merged instead of replaced (#2392); the previous capacity, the last heat-pump COP and the previous standby loss are kept when the learner has no usable result (#2394, #2397, #2395); the round trip is estimated per 7-day window with median and minimum evidence (#2421); an inverter-loss component and an automatically detected inverter class with a built-in efficiency table were added (#2414, #2419); the sensors show the real reason instead of `learning_in_progress` (#2411).
- Learning chain: the battery efficiency is resolved from the configured value as anchor, a last-trusted value, its age and an expiry (#2425, issue #2299); the daily battery job uses the 7-day window round trip (#2424, issue #2298); the last trusted round trip is persisted and used by the planner (#2428, issue #2300); the diagnostics expose source, confidence and age per learner (#2429, issue #2307); four red learning tests were repaired (tests only, #2427).
- Monitoring: new diagnostics block `learning.learners.*` (per learner: source, confidence, `last_trusted_age_days`) and the new fields `battery_efficiency.resolved.last_trusted_age_days` and `battery_efficiency.resolved.not_used_reason`.
- Dashboard: battery discharge in `self_consume` rows shows in the upcoming actions (#2333); dispatch mode labels resolve from the select's own options (#2335); the next emergency-reserve change sensor is merged into the reason sensor (#2415).
- Tariff options: the supplier terms step offers the next upcoming tariff profile before its start date (#2349); the tariffs-updated sensor is only created when the contract can get an auto-confirmed period (#2343); the total payback sensor is only registered when it adds information (#2330); the VAT basis of the Frank Energie 2026 dynamic entries is corrected (#2342); padded price quarters no longer copy the import price as the export price (#2408).
- The recorder backfills missing past price days once at startup, bounded and read-only (#2339).

## Not included

Issue #2308 (restart and upgrade regression suite per learner) is not part of this release.

## Upgrade notes

- No manual action is needed.
- The inverter's own discharge cutoff is never written, changed or lowered. It is only read. No persistent inverter or battery setting is written.

## Gate evidence

- The earlier upgrade gates still hold: `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- All tests use synthetic values.
