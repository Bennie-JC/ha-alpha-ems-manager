# Release notes 1.0.0-beta.71

Feature and fix release on top of 1.0.0-beta.70. It carries everything merged on the beta.71 programme branch: learning and ledger fixes, forecast and price diagnostics, planner explanation fixes, a repair cleanup, a diagnostics log summary and test and CI alignment. The per-change list is in [`CHANGELOG.md`](../../CHANGELOG.md).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Release type (#2457)

beta.70 was published as a pre-release, so HACS and the Home Assistant update entity did not name it as the latest version. #2457 is resolved by publishing beta.71 as a full release: `release.yml` is dispatched with the input `prerelease=false`. The workflow itself is unchanged.

## Highlights

- Learning: the learned round trip is kept over a learning round without valid windows (#2441).
- Ledger: the stored-energy valuation in the net-return ledger is capped at price x one-way efficiency and the plan's terminal value (#2442).
- Prices: tomorrow availability and its reason are derived in the own-led price forecast (#2443); the export price sensor names the real export basis under netting (#2446).
- Forecast: the reliability sensor exposes why it is unknown (#2444); the three 'today' house-load totals are traceable in `battery_plan.forecast.today` (#2445); the load forecast error trend has a restart round-trip test and scored-quarter diagnostics (#2467).
- Export permission: the planner no longer plans battery sales while `allow_battery_export` is off, and the control diagnostics name what closed the export bound in `battery_export_plan_gate` (issue #2476).
- Export permission: execution refuses a Live `net_export` with `battery_export_not_allowed` while `allow_battery_export` is off; planner and execution use one shared rule (issue #2477).
- Planner: a reason is recorded for planned grid-charge quarters that never opened (#2447); the floor-hold rearm margin scales with maximum discharge power and tick length (#2448); `self_consume` quarters are described as discharge for own use (#2464).
- Repairs: the `fqp_no_longer_needed` repair is cleared once the user has dismissed it (#2463).
- Payback: `payback_battery` shows `sample_days` and `needed_days` while history is insufficient (#2465).
- Inverter recognition: the AlphaESS recogniser accepts the documented dispatch modes and version sensors are informational (#2466); the real mode-1 dispatch label is recognised by number (#2470).
- Diagnostics: a bounded, privacy-safe log summary of the integration's own warnings and errors, with an error counter (#2471).
- Tests and CI: an options-flow menu walk test (#2473) and CI alignment fixes (#2469, #2474).
- Documentation: the CHANGELOG states the removal of `emergency_next_change` and the conditional `payback_total` (#2468).

## Upgrade notes

- No manual action is needed.
- The inverter's own discharge cutoff is never written, changed or lowered. It is only read. No persistent inverter or battery setting is written.

## Gate evidence

- The earlier upgrade gates still hold: `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- All tests use synthetic values.
