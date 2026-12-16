# Release notes 1.0.0-beta.68

Feature release on top of 1.0.0-beta.67.5: the 2027 regime and tariff gate, the season strategy, the charge audit with meter reconciliation, emergency reserve diagnostics, and a persisted read-back inverter discharge cutoff. The per-change list is in [`CHANGELOG.md`](../../CHANGELOG.md).

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- 2027 regime and tariff gate: a pure tariff-gate state and a `tariff_gate` diagnostics block; the year change is tested per quarter under its own regime.
- Season strategy: a season resolver (`strategy_season` diagnostics field) and a season factor on the grid-charge margin of the single LP.
- Charge audit and meter reconciliation: double counting check and a per-quarter delta of the configured grid import energy counter.
- Emergency reserve diagnostics show where the percentage comes from and which sources are unavailable.
- The last read-back inverter discharge cutoff is persisted; the restart marker is refreshed on the 60 s safety tick.
- `reserve_pct` attribute on `lp_plan_series`.
- Fix: a partial submit of the advanced options step no longer wipes meter and learned-override values.

## Upgrade notes

- Home Assistant 2025.6.0 or newer is required (was 2025.1.0); older cores could not register the contract-comparison service.
- No manual action is needed.
- The inverter's own discharge cutoff is never written, changed or lowered. It is only read. No persistent inverter or battery setting is written.

## Gate evidence

- The earlier upgrade gates still hold: `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- All tests use synthetic values.
