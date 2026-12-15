# Release notes 1.0.0-beta.67

Feature release: a composed, temperature-aware load forecast (on by default), weekly legionella planning for the boiler in shadow mode, and several diagnostics and sensor-reason fixes. It includes beta.66.1 and beta.66.2.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- The load forecast is composed from base, heating and boiler parts with per-component bias and a safe fallback to the plain learned load (#2137, #2139, #2110, #2156). Diagnostics show the per-component forecast, bias, fit status and fallback reason (#2140).
- The temperature-aware load model (`weather_load_enabled`) is on by default; the forecast model version is 3 (#2143).
- Boiler: weekly legionella cycle in shadow planning (#2107, #2097), `t_max` above 60 C rejected or clamped (#2108), default `t_max` 60 C (#2106).
- Return and payback sensors report `no_finalised_days` instead of `first_day_in_progress` when learned history exists (#2158); sealed net-return days are restored per record and the restore outcome is in the diagnostics (#2157).
- Weather warnings: sanitised failure cause in the diagnostics, first failure logged at warning level, `source_unavailable:<name>` for a feed that never succeeded (#2159).
- Dashboard device cards omit unavailable or unknown entities (#2155); the forecast reliability sensor appears once enough samples exist (#2154); no start-up deprecation warning in the discovery reader (#2153).

## Includes 1.0.0-beta.66.1 and 1.0.0-beta.66.2

Users who skip 66.x get these safety fixes with this release:

- The EMS's own floor hold no longer blocks the EMS's own LP runs and stays `own_hold` at every quarter boundary, also for a hold step or a hold restored after a restart (#2113, #2126).
- A planned start whose volatile cutoff is below the read-back inverter discharge cutoff is refused (#2113); the cutoff is also read from the sensor variant and the floor never goes below it (#2115).
- The restored control mode is set before the first refresh (#2114); a minimal floor hold record is persisted and restored (#2116).
- Dashboard device cards show only relevant entities (#2122); the EV plan sensors are not created while EV planning is disabled (#2125).

## Upgrade notes

- No manual action is needed.
- The owner's inverter discharge cutoff is unchanged and remains a hard limit; nothing new is written to the inverter.
- The temperature-aware load model is now on by default; switch `weather_load_enabled` off in the options to keep the previous behaviour.

## Gate evidence

- The upgrade from beta.66.2 needs no migration; the earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
