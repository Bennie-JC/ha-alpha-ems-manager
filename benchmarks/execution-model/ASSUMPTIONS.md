# Execution model assumptions (simulated level)

All outputs are labelled `simulated`. The model is read-only: it writes no
register and calls no service.

- Quarter planning: one plan row per 15 minutes (`battery_kw` > 0 discharge,
  < 0 charge, `price_eur_kwh`). Cost per quarter is `-executed_kwh * price`.
- Effective floor: the highest of `floor_pct`, `inverter_cutoff_pct` and the
  regime reserve level. The SoC never drops below it. The inverter cutoff is an
  input, never changed or lowered, and no value is hardcoded.
- Regime levels (`regime_levels`, example 30/40/60/80/100) are inputs. The
  integration's `backup_reserve.py` has no constant for them, so they are
  listed in `example_input.json` only.
- Replan cadence: the setpoint is refreshed every `replan_every_quarters`
  quarters and held in between (source: the integration's planner interval;
  the real value is a private input).
- Cooldown: after a change of direction, a new direction is held off for
  `cooldown_quarters` quarters; the row is cut to idle (source: the managed
  reserve writer's spacing between writes; the real value is a private input).
- Dispatch limits: `max_charge_kw` and `max_discharge_kw` cap each quarter.
- Deviation: planned minus executed kWh per quarter, with `limited_by` naming
  the cause (`replan_cadence`, `cooldown`, `dispatch_limit`, `reserve_floor`,
  `capacity`).
- Simplifications: no PV or load model, a single round-trip efficiency applied
  on charge, no wear cost.
- Privacy: installation specs (battery size, power, floor, cadence) are read at
  run time from a path outside git (`--input`). Nothing real is committed, and
  no `calibration.*.json` or raw run output belongs in this folder.
- Command: `python benchmarks/execution-model/execution_model.py --input
  <private config> --plan <plan json>`.
