# Release notes: v1.0.0-beta.60

## The dynamic-programming optimizer is removed

The dynamic-programming optimizer is gone (decision D-0229). The linear-programming
(LP) optimizer with capability bounds is now the only economic decision maker.

- **LP is the default.** A new or upgraded entry steers with `ems_lp`. A stored
  value of the former default steering option is rewritten to `ems_lp` by config
  entry migration 2.2 to 2.3, so no manual step is needed.
- **Native AlphaESS fallback.** When the LP cannot deliver a valid plan, the
  inverter's own mode (`alphaess_own`) takes over. There is no intermediate planner
  in the fallback chain any more: LP, then AlphaESS own mode.
- **Retired sensors.** `battery_recommendation`, `current_campaign` and
  `last_campaign_result` are removed. Their registry entries are cleaned up by
  migration 2.4 to 2.5. `battery_planned_power` keeps its unique ID and is fed by
  the current LP plan step. `economic_value` keeps its unique ID too; its
  plan-based figures are unavailable until the LP supplies them, and the
  `today_accounting` block is dropped.
- **Removed attribute groups.**
  - `data["economic"]` (the output of the dynamic-programming solve) is no longer
    published.
  - `safety_buy_kwh` in the campaign classification and in the lifecycle and
    removed event payloads.
  - `safety_buy_ac_kwh` in the diagnostics purchase split.
  - The `safety_buy` state of `economic_action` and `next_planned_action`.
  - `campaign_id` of dynamic-programming campaigns (LP campaigns carry their own
    LP campaign ID).
  - The dynamic-programming comparison ring and the `last_comparison_skip`
    diagnostics key.
  - The `dp_unavailable` fallback reason.

## What the LP does on its own

The LP needs none of the fixed rules the dynamic-programming optimizer carried:

- **Dynamic reserve.** The reserve follows from the battery value function: energy
  in the battery is valued for the hours that need it, so it is bought when that
  is worth it and kept when it is not.
- **Grid instead of battery.** When the grid is cheaper than discharging, the house
  draws from the grid.
- **No needless cycles.** At negative prices or with a PV surplus the battery is
  not cycled for nothing.
- **No fixed reservation rules.** There is no separate safety-purchase rule; a
  purchase for the reserve is simply a charge the LP finds worth making.

## Rollback

See [BACKUP_AND_ROLLBACK](../ems-ng/BACKUP_AND_ROLLBACK.md) for returning to
beta.59.
