# 1.0.0-beta.60: LP only, own price engine

This pre-release makes the LP the only optimizer and builds its own day-ahead prices.
Anything that writes to a device is still off by default.

## What is on and what is off

- **On by design:** the LP is the only optimizer (steering `ems_lp`; the
  dynamic-programming optimizer is removed and the inverter's own mode is the fallback), and the own price
  engine leads the price path (`own_price_source_enabled`).
- **Off by default:** control execution; EV, boiler and airco planning and control;
  weather-driven load; the 96 h horizon; grid charging and battery export; the new
  `dry_run` option; export price floor empty; feed-in fee 0.

## Upgrading

- The config entry migrates automatically to minor 2.5 (`CONFIG_ENTRY_MINOR_VERSION = 5`):
  2.1 to 2.2 adds the `steering` option; 2.2 to 2.3 rewrites the former default steering value to `ems_lp`;
  2.3 to 2.4 moves an FQP setup to `supplier_id` and `contract_id` (the Frank supplier
  profile) and the own price engine (repair notice `fqp_no_longer_needed`); 2.4 to 2.5 removes the retired
  sensors from the entity registry.
- Frank Quarter Prices is optional now. See
  [Migrating from Frank Quarter Prices](../en/migration-frank-quarter-prices.md).
- Entity replacements are listed in the
  [entity docs](../en/entities.md#migration-and-replacement-table).

## Highlights

- **DP removal:** the dynamic-programming optimizer is removed; the LP is the only
  optimizer and the default, with the native AlphaESS mode as fallback when it fails.
  A stored former default steering option migrates to LP. 197 Stage-B execution tests
  are temporarily skipped until they are ported to LP-sourced targets in beta.61. `safety_buy` is removed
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
- **Supplier profile:** applied in the runner, with a repair issue when the profile
  changes. The entity docs show the LP source per planning attribute.
- **Storage:** new layout, migration engine and verification, a dual write behind an
  internal flag (default off), an atomic sealed cursor and a reader adapter for the EMS
  runner readers. **All of it is passive in beta.60**: readers stay on the old store
  until beta.61. Rollback to beta.59 is described in
  [BACKUP_AND_ROLLBACK.md](BACKUP_AND_ROLLBACK.md).
- **Docs:** generic dashboard YAML, the migration guide and refreshed entity docs (EN/NL).

## Known limitations, deferred to beta.61

- The remaining readers and diagnostics on the new stores, and the storage layout
  documentation.
- The per-campaign trade result.
- The weather entity texts.
- Porting the skipped execution tests to LP-sourced targets.

Previous release: [1.0.0-beta.59](RELEASE_NOTES_1.0.0-beta.59.md).
