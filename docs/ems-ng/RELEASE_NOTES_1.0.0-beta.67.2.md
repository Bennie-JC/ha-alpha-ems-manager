# Release notes 1.0.0-beta.67.2

Corrective release for 1.0.0-beta.67.1. After an HA restart the floor hold could still be written below the emergency reserve while the plan floor was missing; this release closes that gap (#2113). It also recovers a reserve deficit below 1 kWh, keeps the learned forecast error trend across a restart, and fixes three smaller sensor and start-up issues.

## Release gates 7-11

These lines are checked by the release workflow
(see [`RELEASE_READINESS.md`](RELEASE_READINESS.md)).

- Gate 7: evidence FINANCIAL_RELEASE_VALIDATION.md (pass or fail is set by the release step only; recovery to the floor with confirmed tariffs: tests/test_lp_recovery_charge.py)
- Gate 8: pass (reserve protection, evidence: tests/ems/test_emergency_reserve_*.py)
- Gate 9: pass (sensor values, evidence: scripts/dashboard_e2e/expect.py and tests/test_expectation_sensors.py)
- Gate 10: pass (practice regression, evidence: tests/test_release_regressions.py)
- Gate 11: evidence scripts/restart_cycle/ and POST_RESTART_CHECKLIST.md (restart cycle result JSON; pass or fail is set by the release step only)

## Highlights

- The floor hold is never written below the emergency reserve while the plan floor is missing (#2113, PR #2169). This covers the first cycles after an HA restart: the plan is unknown, its data is still loading, or the plan is known but carries no discharge floor of its own yet because the first reserve decision did not exist when it was built.
- A reserve deficit below 1 kWh is recovered (#2167, PR #2168). The grid-charge quarters that cover the reserve shortfall are exempt from the minimum-delivery rounding (the per-quarter minimum and the 1 kWh charge-campaign minimum), so they are no longer rounded to hold. An ordinary small charge campaign below 1 kWh is still dropped.
- The learned load-error trend survives a restart (#2146, PR #2165). The runtime store is now created by the coordinator, loaded at setup (the stored trend is restored before the sensors read it) and flushed at shutdown, so the forecast reliability sensor can publish right after a restart.
- The savings, net-return and payback sensors report `no_finalised_days` instead of `no_day_data` when learned history exists and no day is sealed yet, under every steering mode (#2151, PR #2164). A genuine first day without learned history still reports `first_day_in_progress`.
- The expected EV need sensor (`sensor.alpha_ems_expected_ev_need`) is only created when EV planning is enabled, like the other EV plan sensors (#2125, PR #2166). An EV charger alone no longer creates it.
- The start-up deprecation warning about the device registry is gone: the discovery reader no longer uses the deprecated `devices.values()` access (#2145, PR #2163).

## Restart floor rule

After an HA restart the floor hold cutoff is the highest of:

- the plan floor, when the plan carries one;
- the rounded emergency reserve, once the first reserve decision exists;
- the read-back inverter discharge cutoff.

While the plan floor is missing, the last known hold (or, without one, the cutoff of an active dispatch) also keeps its floor, so a restart never lowers the hold. Once the plan carries its floor, a hold above it may settle to that plan floor; the last known hold only applies while the plan floor is missing. The hold is never written below the read-back inverter cutoff, and with nothing known no hold is written while the plan is unknown or loading. A confirmed outage still releases the reserve to the house, as before.

The rule is checked over every combination of plan state (unknown, loading, known without floor, known with floor), last hold (known or not) and reserve (read or not), 16 cases in `tests/test_floor_hold_restart_matrix.py`, all with synthetic values.

## Vendor dispatch failsafe automation

Some installations run a vendor or user automation that resets the battery dispatch after an HA restart as a failsafe. The integration does not change, replace or disable such an automation. It re-establishes its own volatile floor hold within one control cycle after the reset, and that hold is never written below the reserve. No persistent inverter setting is written for this.

## Upgrade notes

- No manual action is needed.
- The owner's inverter discharge cutoff is unchanged and remains a hard limit; only the volatile dispatch floor hold is written, never below the read-back inverter cutoff.
- With an EV charger but EV planning turned off, `sensor.alpha_ems_expected_ev_need` is no longer created. Enable EV planning to get it back.

## Gate evidence

- The upgrade from beta.67.1 needs no migration; the earlier upgrade gates still hold:
  `tests/test_beta65_release_gate.py` and `tests/test_learned_data_release_gate.py`.
- The floor hold fix is covered by `tests/test_floor_hold_reserve_floor.py` and
  `tests/test_floor_hold_restart_matrix.py`.
- The small-deficit recovery is covered by `tests/ems/optimizer/test_hold_rounding.py`
  and `tests/test_recovery_scenarios.py`.
- The runtime store wiring is covered by `tests/test_forecast_trend_setup_reload.py`
  and `tests/test_ems_runtime_store.py`.
- The sensor reasons are covered by `tests/test_payback_sensors.py` and
  `tests/test_net_return_first_day.py`; the EV need gate by
  `tests/test_expectation_sensors.py`, `tests/test_emergency_reserve_sensors.py` and
  `tests/test_ev_upgrade.py`; the discovery reader by
  `tests/ems/discovery/test_reader.py`.
