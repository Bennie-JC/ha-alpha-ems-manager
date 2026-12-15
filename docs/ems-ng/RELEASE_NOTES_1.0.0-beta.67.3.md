# Release notes 1.0.0-beta.67.3

Corrective release for 1.0.0-beta.67.2. Below the emergency reserve the battery could still discharge further: the floor hold was kept away by a plan step that was never executed, and the planned recovery charge was dropped when a newer plan moved it one quarter on. This release closes those gaps and marks the EMS's own floor hold as its own, so the next planned run can start over it (#2113). It also retries a missed net-return day seal, makes the minimum SoC forecast reachable with an active reserve, lets the EV and boiler sensors follow their planning options, and stops the weather warnings source from staying in a timeout error.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- The battery is held at the reserve floor in more situations (#2113, PR #2177). A plan step that is too small to execute (below the minimum delivery, or a refused charge) used to count as "the plan is doing something", so the floor hold was not written while nothing actually controlled the battery. Such a step now counts as a hold. A planned run that has been accepted but has not started yet (its window is still closed, or it is open and commands nothing) no longer counts as busy either.
- The planned reserve recovery charge now runs (#2113, PR #2177). When a newer plan moved its recovery charge one quarter later, it told the current quarter to hold because the battery is below the reserve. That hold used to cancel the recovery charge that was already accepted for this quarter, so the battery never recharged. The accepted recovery charge now runs at its own limited rate. Any other charge next to a hold is still dropped.
- The EMS recognises its own floor hold (#2113, PR #2181). Every time it writes the floor hold, it first marks the hold as its own and records it. If the write does not land, it restores the previous record. The next planned run therefore sees the hold as its own and can start over it instead of being blocked. While the battery is below the reserve floor, the hold is renewed and written again after it expires or is reset.
- A missed net-return day is still sealed (#2171, PR #2174). When a day could not be sealed because the start state of charge or the energy flows were not available yet, the next refresh on the same day tries again. While learned days exist but none is sealed yet, the savings, net-return and payback sensors say `sealing_pending`.
- The minimum SoC forecast can be reached again (#2172, PR #2178). It now reports when the plan reaches the reserve floor while the emergency reserve is active, instead of a lower floor the plan never goes down to.
- The weather warnings source recovers from a slow provider (#2150, PR #2180). It gets enough time to try its fallback provider and to keep its last good report within the grace window. Before, a fixed outer limit always stopped it first, and it stayed in an error with cause `timeout`.

## Sensors that follow their options

- The expected EV charging today and tomorrow sensors are only created when EV planning is enabled, like the expected EV need sensor since 1.0.0-beta.67.2 (#2125, PR #2175). With EV planning off they are removed, and the generated dashboard no longer shows the EV expectation cards.
- The expected boiler sensor tells you why the boiler is not planned (#2173, PR #2179): invalid boiler planning options, no usable temperature reading, or a legionella temperature that cannot be reached in the planning horizon. Its dashboard card is shown only when boiler planning is on; a boiler device alone no longer adds it. The payback boiler view is unchanged.

## Upgrade notes

- No manual action is needed.
- The inverter's own discharge cutoff is never written, changed or lowered. It stays the owner's hard limit. The floor hold and the recovery charge write only the volatile dispatch registers, and the hold is never written below the read-back inverter cutoff. No persistent inverter or battery setting is written.
- With an EV charger but EV planning turned off, the expected EV charging today and tomorrow sensors are no longer created. Enable EV planning to get them back.
- With boiler planning off, the expected-boiler card no longer appears on the generated dashboard.

## Technical details

### Floor hold and recovery charge (#2113, PRs #2177 and #2181)

- `decide_lp_floor_hold` takes the power the quarter's frozen decision executes (`executed_battery_kw`). A raw LP step above the hold epsilon blocks the hold only when that decision executes it too.
- `_run_owns_battery` counts only a run record. An admitted run without a record and its open quarter no longer keep the hold away, neither in `_floor_enforcement_attempt` nor in the physical tick (`_async_correct_setpoint`). A run that arms still replaces the hold, and a run record still blocks it.
- `align_with_decision(..., recovery_charge=...)`: a `hold` / `below_reserve` decision no longer vetoes a charge the caller marks as the admitted quarter's reserve-recovery buy. `_recovery_quarter_open` is true only for an open quarter that was frozen at admission with intent `grid_charge` and purchase reason `reserve_recovery_buy`. It is read from the admitted quarter, never from a later plan.
- `plan_dispatch_floor_hold` claims the owner marker first, then the parameters, with the enable last, like an own arm. This applies at every hold-writing site: the enforcement, the renewal after an expiry or an enable-off reset, and the row-end stop. The renewal of an active hold claims the marker again, because a reset can clear the marker while the dispatch keeps running.
- `_async_write_floor_hold` records the hold claim (the in-memory hold and its persisted copy, never a run's execution record) before the first write, and restores the previous claim when the write does not land.
- `ownership_of`: with the marker on, an exact own-hold match gives `own_hold`; without that match the marker alone stays `unproven`. The marker-off branch is unchanged, so holds written before this release still work.
- Cutoff values, rounding helpers and gates are unchanged. Only volatile dispatch registers and the local owner marker are written. The inverter's own discharge cutoff is never written.

### Net-return sealing and diagnostics (#2171, PR #2174)

- A day skipped because the start SoC or the flows were missing is retried at the next refresh on the same local day. A day is marked handled only after it was processed, and a sealed day is not processed again.
- New reason `sealing_pending` for the LP ledger, net-return, savings and payback sensors, with text in every reason table and both translations. Without learned history the earlier reasons (`first_day_in_progress`, `no_finalised_days` and the others) are unchanged.
- Diagnostics: `net_return_last_seal` (date, outcome and reason of the last seal attempt) and an `ems_runtime_store` block with `loaded`, `read_only` and `load_error_trend_samples`. This block holds counts only, no stored values.

### Minimum SoC forecast (#2172, PR #2178)

- `minimum_soc_forecast` uses the effective floor, the larger of the hard minimum SoC and the plan's reserve floor. With the reserve off the behaviour is unchanged, a floor not reached within the horizon still reports `not_reached_within_horizon`, and a start below the floor uses the existing below-floor branch.

### EV and boiler sensors (#2125, PR #2175; #2173, PR #2179)

- The EV day expectation sensors are registered only when `CONF_EV_PLANNING_ENABLED` is true. Their registry entries are removed at setup while it is off. The dashboard profile carries a new `ev_planning` flag, filled from the entry's data and options.
- The expected boiler sensor maps the boiler planning state to the reasons `invalid_options`, `no_temperature_signal` and `legionella_unreachable`. An active state without boiler load stays `not_planned`. The dashboard profile carries a new `has_boiler_plan` flag, set by the coordinator and passed through the dashboard sync and the profile stub. The thermal expected-boiler card uses it.

### Weather warnings source (refs #2150, PR #2180)

- `weather_warnings.py` adds `FETCH_BUDGET_S` (three request timeouts for the primary and fallback provider, plus a margin) and `SOURCE_TIMEOUT_S` (the budget plus a margin). The source exposes the latter as `timeout_s`. `async_fetch` runs under `asyncio.timeout(FETCH_BUDGET_S)`, and a budget hit goes through `_error(now, "timeout")`, so the grace window and the sanitised cause apply. Cancellation is still raised as before.
- `SourceRefresher` reads a per-source `timeout_s`, and the default for other sources is unchanged. The outer cap stays as a hard limit. When it fires, it goes through the existing failure path (the cached report is kept as stale, with cause `timeout`).

## Gate evidence

- The upgrade from beta.67.2 needs no migration. The earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- The floor hold gaps and the recovery charge are covered by
  `tests/ems/execution/test_lp_floor_hold.py`, `tests/test_floor_hold_gap.py`,
  `tests/test_floor_enforcement_lp_steering.py` and `tests/test_reserve_recovery_run.py`.
  The owner marker and the renewal are covered by `tests/test_floor_hold_owner_marker.py`,
  `tests/test_floor_hold_ownership.py` and `tests/test_floor_hold_quarter_boundary.py`.
- The sealing retry and the diagnostics are covered by `tests/test_net_return_soc_source.py`,
  `tests/test_net_return_first_day.py`, `tests/test_payback_sensors.py` and
  `tests/test_diagnostics.py`. The reason texts are covered by
  `tests/test_every_unknown_has_reason.py`.
- The minimum SoC forecast is covered by `tests/test_reserve_published.py`.
- The EV and boiler sensor gates are covered by `tests/test_expectation_sensors.py`,
  `tests/test_ev_upgrade.py`, `tests/test_dashboard_generator_entities.py` and
  `tests/test_auto_dashboard_option.py`.
- The weather warnings source is covered by
  `tests/ems/test_emergency_source_weather_warnings.py` and
  `tests/ems/test_emergency_reserve_runtime.py`.
- All tests use synthetic values.
