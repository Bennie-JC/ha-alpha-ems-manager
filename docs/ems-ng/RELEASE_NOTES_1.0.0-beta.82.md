# Release notes 1.0.0-beta.82

Feature release on 1.0.0-beta.81.2. The proof is synthetic only.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)). The proof is synthetic,
not live proof. The full CI follows on the release PR, so the gates are listed
as evidence with a test reference, not as pass. Practice validation on the
installation follows after installation.

- Gate 7: evidence (finance and holding: tests/ems/test_lp_hold_threshold.py, tests/ems/insight/test_decision_benefit.py, tests/ems/optimizer/test_export_vs_self_consumption.py and tests/ems/test_hold_quarter_end_to_end.py; the full CI on the release PR decides pass; practice validation follows after the installation)
- Gate 8: evidence (reserve protection: tests/test_backup_reserve_startup_path.py, tests/test_backup_reserve_writer.py and tests/test_diagnostics_backup_reserve_eps.py; the full CI on the release PR decides pass; practice validation follows after the installation)
- Gate 9: evidence (sensors and diagnostics: tests/test_diagnostics.py, tests/test_ems_bridge_horizon_reason.py and tests/test_ems_runner_export_limit_shadow.py; practice validation follows after the installation)
- Gate 10: evidence (regression: tests/test_ems_bridge_room_for_solar.py, tests/test_ems_bridge_terminal.py, tests/test_ems_pv_wiring.py and tests/test_release_regressions.py; the full CI on the release PR decides pass; practice validation follows after the installation)
- Gate 11: evidence carried over from 1.0.0-beta.81.2 ([`RELEASE_NOTES_1.0.0-beta.81.2.md`](RELEASE_NOTES_1.0.0-beta.81.2.md), scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md); no restart-cycle run for this release yet (pass or fail is set by the release step only)

## What changed

### Planning and holding

- Self-consumption is preferred over battery export below a small margin. (#3125)
- Threshold mode for financial holding: off, fixed or dynamic. The default is off. (#3145)
- The financial benefit of holding is exposed in what_if and the explanation. (#3146)
- economic_action follows the current quarter's plan instead of a stale grid_charge intent. (#3163)
- A zero-power dispatch hold is released when the run ends. (#3123)

### Wear and forecasts

- Corrected wear calculation: usable capacity, evidence-gated calendar factor, stress case. (#3124)
- Better fallback household load forecast: day-of-week split, MAE measured. (#3126)
- Day+2 PV forecast; degrades gracefully when the provider lacks it. (#3136)
- Terminal value with a full-day stand-in when the horizon is shorter than 96 quarters. (#3150)
- Synthetic acceptance test: the planner makes room for tomorrow's solar. (#3152)

### Backup reserve

- Raised backup reserve: diagnostics show that it is active, until when, and that it stays if Home Assistant is down; docs corrected; startup-path tests added. (#3135, #3143, #3134)
- The financial_end release does not count against the daily financial write budget. (#3166)
- The 12 h financial reserve anchor is persisted across restarts. (#3167)

### Curtail, export limit and tools

- The LP curtail is forced to 0 under ems_lp steering while no executable PV-curtail path exists. (#3144)
- Docs that still described PV-off being sent are corrected; dead PV-off code removed. (#3148)
- Export-limit shadow: a pure decision function and diagnostics with per-day counters. Diagnostics only, no inverter write. (#3142, #3151)
- Diagnostics: plan horizon length and the reason for a short horizon. (#3149)
- Offline strategy simulation tool: `tools/strategy_sim.py`. (#3147)

### Tests

- The seal-visibility test fixture freezes the wall clock. (#3162)

## How to verify after installation

- Diagnostics show the horizon length and, when short, its reason.
- Diagnostics show the export-limit shadow counters; no inverter register is written for it.
- Diagnostics show the raised backup reserve state while a raise is active.

## Safety

- Nothing writes the inverter registers 0x0712 and 0x084F. Register 0x0850 is written only by the managed backup reserve writer.
- The owner's 10 % inverter cutoff is not changed, lowered or overridden.

## Upgrade notes

No settings or stored data change. The holding threshold mode defaults to off. Make a backup first: see [`BACKUP_AND_ROLLBACK.md`](BACKUP_AND_ROLLBACK.md).
