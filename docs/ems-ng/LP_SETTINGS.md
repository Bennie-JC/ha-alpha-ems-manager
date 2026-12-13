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
- `battery_throughput_cost_eur_per_kwh`: legacy charges
  `option * (charge_ac + discharge_ac)`. The LP counts wear once, per DC kWh
  discharged, so the option is converted with
  `wear_dc = option * (eta_discharge + 1 / eta_charge)`
  (`wear_dc_from_ac_option`). Over one round trip both give the same cost. The
  missed-value replay uses the same helper.

Under the default steering `ems_lp` the LP is the only optimizer. Nothing is sent
to a device until control execution is switched on.
