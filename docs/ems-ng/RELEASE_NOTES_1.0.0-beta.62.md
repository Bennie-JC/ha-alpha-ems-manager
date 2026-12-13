# Release notes: v1.0.0-beta.62

beta.62 adds a guided setup wizard, automatic installation discovery, installation health
checks, supplier and tariff confirmation and a managed dashboard. It also fixes a price
problem of beta.61 and migrates your config entry automatically. Shadow mode stays the
default and nothing starts steering by itself. See "Upgrade and migration" before you
update.

## Highlights

- **Price fix.** Trading and steering are blocked until your tariffs and supplier profile
  are confirmed, so the planner no longer works with the bare market price.
- **Setup wizard and discovery.** Alpha EMS reads the Home Assistant registries, proposes
  your equipment and asks you to confirm the safety-critical choices.
- **Health checks.** A system status sensor and repair notices show what is wrong and
  what to do.
- **Managed dashboard.** Created and updated automatically at `/alpha-ems`.
- **Automatic migration.** Config entry 2.5 to 2.7 with a backup marker.

## What is in this release

### Tariffs and prices

- Trading and steering are blocked while tariffs or the supplier profile are unconfirmed
  (LP-builder block, plus a second check in the runner before any target is published)
  (#1205, #1244, #1309).
- The statutory export floor stays in the live price (#1314).
- Tariff rule set per effective date, with a status per value (confirmed, announced,
  missing), a per-field status in diagnostics and the 2026/2027 table with sources
  (#1199, #1203, #1320).
- An empty tariff rules date means automatic rules; the date is no longer a form field
  (#1197, #1315).
- Supplier catalogue with confirmed public terms, fixed contracts and 2027 feed-in rules;
  confirm or enter an amount per unconfirmed component (#1193, #1206, #1331).
- Price provider with per-source health and fallback history, and a repair notice when
  all price sources are down (#1191, #1213, #1317).

### Setup and discovery

- Discovery from the registries: grid meter, house load, PV, battery, inverter, EV and
  charger, UPS, network equipment and price sources, with sign and unit detection and a
  redacted profile export in diagnostics (#1154, #1173, #1202, #1204, #1211, #1214).
- Setup wizard: detected installation, missing data, safety-critical confirmation,
  supplier/contract and personal preferences. The classic setup steps and aliases are
  removed (#1099, #1182, #1198, #1215, #1319).

### Planner and battery

- Battery throughput cost default is 0.005 EUR/kWh (#1241).
- One reserve model for the dynamic reserve, the emergency reserve and outage hours, a
  learned emergency reserve and a normal reserve resolved from override or learned value
  (#1137, #1313, #1316).
- Split charge/discharge efficiency with a confidence value; the manual efficiency input is
  hidden and kept as fallback (#1143, #1321).
- Forecast-error guard that releases the battery in charge rows (#1263); a tiny new
  grid-charge run is refused unless the reserve is breached or compelled (#1335).

### Sensors

- New: `decision_explanation` (what the plan does now and its benefit),
  `system_status` (`ok`, `warning`, `problem`) and `battery_efficiency` (learned versus
  configured). Sensor names are translated and use the Home Assistant currency (#1209,
  #1311, #1334).
- The household total comes from one provider and includes EV (#1196, #1212).
- Price sensors carry an `unavailable_reason` (#1222, #1337).
- Retired: the duplicate Throughput today sensor (use `battery_throughput`), and the
  `learning_confidence` and `forecast_error_7d` sensors of beta.61 stay retired. Their
  registry entries are removed at setup; the recorder history stays (#1195, #1208).

### Health

- Health check engine: sensors available, units and signs, energy balance, solver and
  writer conflicts, with a repair layer in NL and EN (#1130, #1184, #1207, #1300, #1305,
  #1312).

### Dashboard and tests

- Managed dashboard generated from the entity registry, a dashboard e2e check and an
  install-type test matrix with an end-to-end proof from discovery to dashboard
  (#1233, #1283, #1289, #1296, #1318).

## Upgrade and migration

Create a full Home Assistant backup first (Settings > System > Backups). It is the only
supported way back; see [BACKUP_AND_ROLLBACK.md](BACKUP_AND_ROLLBACK.md).

- **Automatic migration.** The config entry goes from minor version 2.5 to 2.7 at the
  first start. It changes options only: your learned data, history, stores and unique ids
  are kept. A `migration_backup` options marker records the source version, a timestamp
  and what was dropped or moved. To roll back, restore the Home Assistant backup; beta.61
  loads a 2.6/2.7 entry as it is and ignores the new keys.
- **Price fix.** In beta.61, without confirmed tariff rules, the planner could compute with
  the bare market price (buy equals sell). In beta.62 trading and steering are blocked
  while tariffs or the supplier profile are unconfirmed, and a repair notice asks you to
  confirm them on the economics page of the options. The statutory export floor is kept.
- **Battery throughput cost.** The default changes from 0.0 to 0.005 EUR/kWh. A stored
  exact 0.0 is dropped on upgrade so the new default applies; the old value is kept in the
  migration backup. To go back, open Configure, find "Battery wear cost per kWh" and set
  0. Any other value you had set is kept.
- **Automatic dashboard.** It is on by default and creates a dashboard at `/alpha-ems`.
  To switch it off, turn off "Create and update the Alpha EMS dashboard" in the options
  (`auto_dashboard`); an existing dashboard is then left as it is.
- **Tariff rules date.** An empty date means automatic rules: netting until 2027-01-01,
  then the post-netting rules. The 2027 energy tax is only announced, so a notice may
  appear around 1 January. A date stored earlier stays as an override.
- **Retired options and new sensors.** The retired options `ev_label` and
  `boiler_control_confirmed` move into a `_retired_options` store inside the options and
  keep their value. New sensors: `decision_explanation`, `system_status` and
  `battery_efficiency`. The duplicate Throughput today sensor is retired.
- **Shadow mode stays the default.** Nothing starts steering by itself, and automatic
  emergency-power control stays OFF.

## Known limitations

- The 2027 energy tax and some supplier tariffs are unconfirmed and are shown as such.
- Until you confirm tariffs or the supplier profile, nothing is traded or steered.
- The boiler and airco execution gates are closed; only the shadow call sites exist.
- The dashboard e2e check and the discovery of unusual installations need a real Home
  Assistant; discovery only proposes, you confirm.

## What you still need to fill in

- Confirm your supplier terms and any unconfirmed tariff component on the economics page.
- Confirm the safety-critical choices in the setup wizard (battery, grid meter, limits).
- Check "Battery wear cost per kWh" if you want a value other than 0.005.
- Decide whether to keep the managed dashboard on.
- Enable automatic emergency-power and EV control yourself, once you trust the shadow
  results; both are off by default.
