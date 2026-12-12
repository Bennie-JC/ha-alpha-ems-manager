# 1.0.0-beta.60: LP only, own price engine

This pre-release makes the LP the only optimizer and builds its own day-ahead prices.
Anything that writes to a device is still off by default.

## What is on and what is off

- **On by design:** the LP is the only optimizer (steering `ems_lp`; the DP optimizer
  no longer steers and the inverter's own mode is the fallback), and the own price
  engine leads the price path (`own_price_source_enabled`).
- **Off by default:** control execution; EV, boiler and airco planning and control;
  weather-driven load; the 96 h horizon; grid charging and battery export; the new
  `dry_run` option; export price floor empty; feed-in fee 0.

## Upgrading

- The config entry migrates automatically to minor 2.5 (`CONFIG_ENTRY_MINOR_VERSION = 5`):
  2.1 to 2.2 adds the `steering` option; 2.2 to 2.3 rewrites `legacy_dp` to `ems_lp`;
  2.3 to 2.4 maps an FQP setup onto the own price engine and the Frank supplier
  profile (repair notice `fqp_no_longer_needed`); 2.4 to 2.5 removes the retired
  sensors from the entity registry.
- Frank Quarter Prices is optional now. See
  [Migrating from Frank Quarter Prices](../en/migration-frank-quarter-prices.md).
- Entity replacements are listed in the
  [entity docs](../en/entities.md#migration-and-replacement-table).

## Highlights

- **DP removal, part 1:** the DP optimizer no longer steers. `safety_buy` is removed
  (the `safety_buy_kwh` attribute and the `safety_buy` value of `economic_action` and
  `next_planned_action`). `battery_recommendation`, `current_campaign` and
  `last_campaign_result` are retired. `battery_planned_power` now shows the LP step
  power. The fallback reason `dp_unavailable` is gone.
- **Own price engine:** Nord Pool, then Energy-Charts, with an optional ENTSO-E token;
  Frank Quarter Prices is the fallback. New sensors `import_price` and `export_price`
  are pinned to the LP tariffs.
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
  ledger; one ISO UTC instant format everywhere.
- **Planning:** price staleness is judged by coverage; the reserve-floor projection
  explains when the floor is not reached; new sensor `minimum_soc_forecast`.
- **Dry run:** new option, off by default. The control path runs and the command list is
  logged instead of written.
- **Accounting:** net-return flows are priced in their own quarter.
- **Contract comparison:** annual cost simulation per contract, a per-contract LP re-run,
  and the `compare_contracts` service. See [Contract comparison](../en/contract-comparison.md).
- **Storage:** the quarter-measurement and price stores are new. The storage migration
  is **passive groundwork and not active in this release**; nothing calls it and no
  stored data is migrated by it.
- **Docs:** generic dashboard YAML, the migration guide and refreshed entity docs (EN/NL).

Previous release: [1.0.0-beta.59](RELEASE_NOTES_1.0.0-beta.59.md).
