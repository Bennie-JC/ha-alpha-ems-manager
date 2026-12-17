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
- Wear is resolved once by `resolve_wear_dc`: the derived marginal value is the
  source and the stored option is only a floor, `value = max(derived, floor)`.
  The unit everywhere is EUR per kWh throughput (charge and discharge each
  counted, wear once per cycle). The default basis is an installation
  investment of 11000 EUR minus a 1250 EUR subsidy, net 9750 EUR (inverter and installation included, so an upper
  bound for the module cost; a hybrid boiler excluded) and a rated life of
  10000 cycles at 22.8 kWh, about 9750 / (10000 x 22.8 x 2) = 0.0214 EUR per
  kWh. These are defaults the user can change. In general terms:
  `derived = (investment - subsidy) x (1 - residual) / (cycles x capacity_kwh)`
  from `battery_investment_eur`, `battery_subsidy_eur`,
  `battery_residual_value_percent` (default 40) and the cycle count, times the
  marginal factor of the learned usage ratio (history against the warranty
  terms) and the bounded capacity-trend raise. The capacity is the learned one
  when it passes the sanity range, else `battery_capacity_kwh`. Without a known
  net investment (or with a capacity of zero) the value is the fixed fallback
  0.06 per DC kWh.
- Warranty terms are sourced (AlphaESS SMILE-G3 EU warranty conditions, PDF
  20260115044658444_1083101_685473): years (10), guaranteed throughput (3.11
  MWh per kWh, 3110 cycles) and end capacity (70 %) are `confirmed`; residual
  value (40 %) and product family are `assumption`. Residual value is
  economic and lowers the euro wear; end-of-warranty capacity is physical and
  never feeds the euro value.
- Wear is charged once per cycle, on the DC discharge leg only: the LP carries
  it on the discharge columns and the grid-charge hurdle subtracts
  `wear x eta_charge`, so no charge-leg or house-leg term exists.
- `battery_throughput_cost_eur_per_kwh` is an optional **floor** with its legacy
  unit, `option * (charge_ac + discharge_ac)` (EUR per AC kWh, both ways). It is
  converted with `wear_dc = option * (eta_discharge + 1 / eta_charge)`
  (`wear_dc_from_ac_option`) and only binds when it is above the derived value.
  A stored 0.0 (or a negative or non-numeric value) is inert and gives the same
  result as no option. Clearing the option returns to the derived value. The
  planner, the missed-value replay and the net return use the same resolver. The
  diagnostics block `wear_cost` reports the source (`derived`, `fallback` or
  `floor`), the justification, the warranty terms and where the floor comes from.

Under the default steering `ems_lp` the LP is the only optimizer. Nothing is sent
to a device until control execution is switched on.
