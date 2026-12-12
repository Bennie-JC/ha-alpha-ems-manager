# Release notes: v1.0.0-beta.60

This pre-release makes the LP the only optimizer and builds its own day-ahead prices.
Anything that writes to a device is still off by default.

## What is on and what is off

- **On by design:** the LP is the only optimizer (steering `ems_lp`) and the own price
  engine leads the price path (`own_price_source_enabled`).
- **Off by default:** control execution; EV, boiler and airco planning and control;
  weather-driven load; the 96 h horizon; grid charging and battery export; the new
  `dry_run` option; export price floor empty; feed-in fee 0.

## Upgrading

The config entry migrates automatically to minor 2.5 (`CONFIG_ENTRY_MINOR_VERSION = 5`):

- 2.1 to 2.2 adds the defaulted `steering` option;
- 2.2 to 2.3 rewrites the former default steering value to `ems_lp`;
- 2.3 to 2.4 moves an FQP setup to `supplier_id` and `contract_id` (the Frank supplier
  profile) and the own price engine, and raises the repair notice
  `fqp_no_longer_needed`;
- 2.4 to 2.5 removes the retired sensors from the entity registry.

Frank Quarter Prices is optional now. See
[Migrating from Frank Quarter Prices](../en/migration-frank-quarter-prices.md). Entity
replacements are listed in the
[entity docs](../en/entities.md#migration-and-replacement-table).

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
- **Test coverage.**
  - The tests that only asserted dynamic-programming behaviour were removed.
  - The live-execution safety tests (restart adoption, dead-man, stop order, zero
    writes, 60 s correction, export, grid pace, ledger) were ported to LP-sourced
    targets.
  - 180 previously skipped tests run again.
  - 9 tests that assert dynamic-programming-only behaviour stay skipped and are
    listed for beta.61.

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

## Other changes in this release

- **Own price engine:** Nord Pool, then Energy-Charts, with an optional ENTSO-E token;
  Frank Quarter Prices is the fallback. New sensors `import_price` and `export_price`
  are pinned to the LP tariffs. The supplier profile is applied in the runner, with a
  repair issue when the profile changes.
- **Mirror sensors:** `house_load_power`, `solar_power`, `grid_power`, `battery_power`
  and `battery_soc`. Grid: positive = importing. Battery: positive = charging. The
  others are zero or positive. Attributes `source_entity` and `sign_convention`.
- **Problem sensor:** `binary_sensor.alpha_ems_problem` with an `issues` attribute.
- **Throughput:** `battery_throughput` (no device class, no state class);
  `ng_throughput_today` is deprecated.
- **Deprecations:** `learning_days` and `forecast_error_yesterday` are deprecated with
  informational repair notices; `forecast_error_7d` gains the yesterday attributes.
- **Planning sensors:** LP house-load series on `expected_house_load_today` and
  `expected_house_load_tomorrow`; realised attributes of `economic_value` from the LP
  ledger; one ISO UTC instant format everywhere; the entity docs show the LP source per
  planning attribute.
- **Planning:** price staleness is judged by coverage; the reserve-floor projection
  explains when the floor is not reached; new sensor `minimum_soc_forecast`.
- **Dry run:** new option, off by default. The control path runs and the command list is
  logged instead of written.
- **Accounting:** net-return flows are priced in their own quarter.
- **Contract comparison:** annual cost simulation per contract, a per-contract LP re-run,
  and the `compare_contracts` service. See [Contract comparison](../en/contract-comparison.md).
- **Storage:** new layout, migration engine and verification, a dual write behind an
  internal flag (default off), an atomic sealed cursor and a reader adapter for the EMS
  runner readers. **All of it is passive in beta.60**: readers stay on the old store
  until beta.61.
- **Docs:** generic dashboard YAML, the migration guide and refreshed entity docs (EN/NL).

## Known limitations, deferred to beta.61

- The remaining readers and diagnostics on the new stores, and the storage layout
  documentation.
- The per-campaign trade result.
- The weather entity texts.
- Review the 9 remaining skipped tests that assert dynamic-programming-only behaviour.

## Rollback

See [BACKUP_AND_ROLLBACK](../ems-ng/BACKUP_AND_ROLLBACK.md) for returning to
beta.59.
