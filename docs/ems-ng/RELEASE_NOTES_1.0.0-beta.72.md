# Release notes 1.0.0-beta.72

Feature and fix release on top of 1.0.0-beta.71. It carries what is merged on the beta.72 programme branch: a reserve that is enforced physically after a restart and when idle, one shared export rule, options steps that keep stored settings, a winter reserve that reaches the planner per step, derived wear cost with an export margin, and netting and tariff fixes. The per-change list is in [`CHANGELOG.md`](../../CHANGELOG.md). The evidence per gate point is in [`RELEASE_GATE_BETA72.md`](RELEASE_GATE_BETA72.md).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Release type

Publish beta.72 as a full release: `release.yml` is dispatched with the input `prerelease=false`. The workflow itself is unchanged.

## Highlights

- Reserve: plan and battery commands wait until the reserve attempt after a restart has completed; a 0 kW floor hold is written when the LP command is unknown and SoC is within the re-arm margin of the floor; the manual minimum SoC no longer lowers the floor while the automatic reserve is on; LP, projection, battery plan and command floor read one resolved floor.
- Export: one shared rule closes the planner's battery export for any closed gate reason; the extended dispatch gate needs no shadow evidence in active mode; execution refuses a `net_export` while the gate is closed.
- Options: every options step keeps stored values and API keys when a field is absent, with an explicit clear checkbox and a guard that never stores the redaction marker.
- Winter reserve: the season level is passed to the sizer and per LP step, and a change of the season level of the current step triggers a re-plan with a dwell against flapping.
- Wear and export margin: the wear cost can be derived from investment, warranty cycles and residual value and is charged once per cycle; a documented export margin and a capped forecast-uncertainty margin apply to battery-sourced export only, so self-consumption wins ties.
- Netting and tariffs: planned export consumes the netting headroom; the 2026 feed-in and purchase markup of one supplier have one consistent VAT basis.
- Planning: quarters without a battery command are planned as natural self-consumption.
- Diagnostics: `emergency_reserve.floor_hold` block, configured minimum, inverter cutoff and binding value reported separately, a `wear_cost` block, per-quarter measured throughput, and the dashboard state.
- Dashboard: the `dashboard_modified` repair is removed and stale ones are cleared at setup; cards are not created for sensors that deliberately do not exist.

## Moved to the next release

These open issues are not part of this release: #2482, #2576, #2577, #2544, #2557, #2558, #2559, #2578, #2579, #2580.

## Upgrade notes

- No manual action is needed.
- The inverter's own discharge cutoff is never written, changed or lowered. It is only read.

## Gate evidence

- Per gate point: [`RELEASE_GATE_BETA72.md`](RELEASE_GATE_BETA72.md). Practice evidence is collected after installation and is not yet observed.
- All tests use synthetic values.
