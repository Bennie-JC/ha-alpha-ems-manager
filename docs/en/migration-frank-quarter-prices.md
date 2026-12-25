# Migrating from Frank Quarter Prices to the own price sensors

**Applies to beta.60 and later.** Alpha EMS now builds its own all-in prices per quarter.
The separate Frank Quarter Prices (FQP) integration is no longer needed. Entity ids below
are examples; check yours under **Settings → Devices & services**.

## What changes in beta.60

- The own price engine is **on by default and leads**. Frank Quarter Prices is only a
  fallback.
- An existing beta.59 entry is **migrated automatically** (config entry minor version 2.1 up to 2.5; the Frank step is 2.3 → 2.4, and 2.4 → 2.5 only cleans up retired sensors in the entity registry):
  - The own price service is always on; there is no option to turn it off.
  - If the entry had a `frank_entry_id`, the supplier is set to `frank-energie` with
    contract `dynamic`.
  - A repair notice `fqp_no_longer_needed` tells you the old integration can go.
- The Frank Quarter Prices field in setup and options is **optional**. It is only shown
  while an FQP entry exists, and you can clear it.

## What replaces what

| Old (Frank Quarter Prices) | New (Alpha EMS) |
|---|---|
| FQP current all-in buy price sensor (for example `sensor.example_fqp_buy_price`) | `sensor.alpha_ems_import_price` |
| FQP current feed-in price sensor (for example `sensor.example_fqp_sell_price`) | `sensor.alpha_ems_export_price` |
| FQP per-quarter price list attributes | The `prices` and `known_until` attributes of the two sensors above |
| Option `frank_entry_id` (Frank Quarter Prices instance) | Own price source options (supplier, contract); clear the Frank field |

See also the [entity docs](entities.md#migration-and-replacement-table).

## Steps, in order

1. **Update** Alpha EMS to beta.60. The migration runs on its own; nothing to configure.
2. **Verify** that `sensor.alpha_ems_import_price` and `sensor.alpha_ems_export_price` have
   a value and that `known_until` reaches into the next quarters.
3. **Compare for a few days.** Put the old FQP sensors and the new sensors side by side on
   a history graph. Small rounding differences are normal; large steady gaps are not.
   Check the supplier and contract in the Alpha EMS options if they differ.
4. **Switch** your automations, templates and dashboards from the FQP sensors to
   `sensor.alpha_ems_import_price` and `sensor.alpha_ems_export_price`.
5. **Clear the Frank field** in the Alpha EMS options (**Configure**). Alpha EMS keeps
   working from its own prices.
6. **Remove** the Frank Quarter Prices integration. The repair notice
   `fqp_no_longer_needed` then closes.

## Rollback

If the own prices do not look right, you can go back at any point before step 6:

1. Open the Alpha EMS options and select your Frank Quarter Prices instance again in the
   Frank field.
2. Switch automations and dashboards back to the FQP sensors.
3. Note that the own price source cannot be turned off; Frank stays a supplier-side
   source next to it.

After step 6, reinstall Frank Quarter Prices first, then follow the rollback above.

## No data is lost

- The history of the old integration's sensors stays in the Home Assistant recorder. Alpha
  EMS does not delete it.
- The own price store fills forward from the moment the own source runs. It does not
  rewrite the past.
- The new price sensors start their own history; the old and new graphs can be shown next
  to each other.
