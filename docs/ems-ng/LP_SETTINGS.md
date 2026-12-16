# Settings the LP honours under steering `ems_lp`

The LP reads the same settings as the legacy planner:

- `allow_grid_charging`: when off, the LP cannot charge from the grid
  (`grid_charge` is bound to zero and `charge_ac <= pv_used`), so the battery
  charges from PV only. Translation also refuses any charge row with grid
  energy (`grid_charging_disabled`) as a second line of defence; other rows stay
  valid.
- `minimum_trade_gain_eur`, `grid_charge_margin_eur_per_kwh` and the wear option
  become one hurdle, `effective_hurdle(...)`, charged per AC kWh charged from
  the grid. PV charging carries no hurdle.
- Wear is resolved once by `resolve_wear_dc`, in EUR per DC kWh discharged:
  `derived = (investment - subsidy) x (1 - residual) / (warranty_cycles x
  capacity_kwh)` from `battery_investment_eur`, `battery_subsidy_eur`,
  `battery_residual_value_percent` (default 40) and `battery_warranty_cycles`
  (default 3110). The capacity is the learned one when it passes the sanity
  range, else `battery_capacity_kwh`. Without a known net investment (or with a
  capacity of zero) the value is the fixed fallback 0.06 per DC kWh.
- Wear is charged once per cycle, on the DC discharge leg only: the LP carries
  it on the discharge columns and the grid-charge hurdle subtracts
  `wear x eta_charge`, so no charge-leg or house-leg term exists.
- `battery_throughput_cost_eur_per_kwh` is an optional override with its legacy
  meaning, `option * (charge_ac + discharge_ac)`. It is converted with
  `wear_dc = option * (eta_discharge + 1 / eta_charge)`
  (`wear_dc_from_ac_option`); the planner, the missed-value replay and the net
  return use the same resolver.

Under the default steering `ems_lp` the LP is the only optimizer. Nothing is sent
to a device until control execution is switched on.
