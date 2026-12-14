# Installation discovery

The pure package `ems/discovery` describes what was found in a Home Assistant
installation. It has no Home Assistant import. The wizard and the health check
consume the `InstallationProfile`. `PROFILE_SCHEMA_VERSION` is `1`.

## Input snapshot

`RegistrySnapshot` holds tuples of frozen `ConfigEntrySnap` (entry_id, domain,
title), `DeviceSnap` (device_id, name, manufacturer, model, config_entry_ids,
sw_version, via_device_id), `EntitySnap` (entity_id, platform, device_id,
device_class, unit, original_name, state_class, disabled, domain,
original_device_class, entity_category, translation_key, hidden, capabilities)
and `StateSnap` (entity_id, state, attributes).

## Discovered values

Every value is a `Discovered[T]` with `value`, `confidence`
(`certain|likely|uncertain`), `source` (`kind` plus `ref` to the entity or
device), `needs_confirmation` and `safety_critical`.

- `combine()` returns the lowest confidence of its inputs.
- A safety-critical field below `certain` always has `needs_confirmation` set
  and is never accepted automatically (`is_auto_accepted()` is false).
- Safety-critical fields: `batteries.capacity_kwh_net` (net capacity),
  `batteries.max_charge_kw`, `batteries.max_discharge_kw`,
  `batteries.sign_convention`, `grid_meter.connection_limit_kw`,
  `grid_meter.sign_convention`.
- `profile.confirmations_needed()` lists the pending safety-critical fields,
  such as `batteries[0].max_charge_kw`.
- `profile.to_dict()` is deterministic (sorted keys, enums as strings) and
  JSON-serialisable.

## Profile sections

Every item has a `ref` (device or entity id) unless noted; all other fields are
optional `Discovered` values defaulting to `None`.

| Section | Fields |
| --- | --- |
| `inverters` | `max_power_kw`, `is_hybrid`, `model`, `sw_version`, `control_capabilities` |
| `batteries` | `capacity_kwh_net`, `max_charge_kw`, `max_discharge_kw`, `sign_convention`, `soc_entity`, `power_entity`, `net_basis`, `round_trip_efficiency`, `inverter_ref` (plain string) |
| `grid_meter` (single) | `power_entity`, `connection_limit_kw`, `sign_convention` |
| `house_load` (single, no `ref`) | `power_entity` |
| `pv` | `power_entity`, `peak_kwp`, `total_ref`, `string_refs`, `balance_ready` |
| `pv_forecast` | `provider` |
| `evs` | `soc_entity`, `capacity_kwh`, `plug_entity`, `charger_ref` (plain string) |
| `chargers` | `max_power_kw`, `phases`, `power_entity`, `switch_entity`, `current_entity`, `current_min_a`, `current_max_a`, `steerable` |
| `climate` (air-conditioning, heat pumps) | `kind`, `power_entity`, `climate_entity` |
| `boilers` | `power_kw`, `capacity_l`, `entity`, `power_entity` |
| `temperatures` | `role`, `unit`, `needs_normalisation` (plain bool) |
| `ups` | `battery_entity`, `status_entity`, `runtime_entity`, `runtime_s`, `load_entity` |
| `network` | `role`, `power_entities`, `port_count` |
| `price_sources` | `kind`, `has_future_prices`, `history_days` |
| `history` (single, no `ref`) | `recorder_available`, `days_available` |

## Wizard safety step

The guided setup wizard always shows a safety step, also when every item was
detected with high confidence. It asks for battery capacity, maximum charge and
discharge power, the grid connection limit and both sign conventions. Detected
values are only suggested; a limit the profile does not give has no default, and
nothing is stored until the user submits the step. Out-of-range values and
unknown sign conventions give a field error. The confirmed values are stored as
the same flat keys the options pages edit, and the later missing-data step
does not ask for them again.

## History evidence (sign conventions and units)

`ems/discovery/signs.py` derives the sign conventions and unit factors from
short history samples. It is pure and does not read the recorder: callers pass
samples as lists of `(timestamp, value)` (a `datetime` or epoch seconds).

- **Grid sign:** `detect_grid_sign(grid, pv, load)` correlates grid power with
  the PV surplus (`pv - load`). Positive correlation gives `export_positive`,
  negative gives `import_positive`.
- **Battery sign:** `detect_battery_sign(power, soc)` correlates battery power
  with the SoC trend. Positive gives `charge_positive`, negative
  `discharge_positive`.
- **Pairing:** samples of two series are paired by nearest timestamp within
  300 s. All series must be in the same unit (see below).
- **Confidence:** `certain` needs at least 24 paired samples and
  `|r| >= 0.8`; `likely` needs at least 8 and `|r| >= 0.5`; anything else is
  `uncertain`. Flat or unpaired data returns no convention at all. Detection
  never defaults to `certain`.
- **Units:** `unit_factor` and `convert_samples` scale to W (`W` 1, `kW` 1000,
  `MW` 1e6) or kWh (`Wh` 0.001, `kWh` 1, `MWh` 1000); unknown units give no
  factor. `detect_unit` takes `(timestamp, unit)` observations, reports the
  newest unit and flags `changed` when the unit differed over time.
- **Profile update:** `apply_sign_detection(profile, SignDetection(grid=...,
  battery=...))` returns a new profile. The battery result is applied to every
  battery. A detected value replaces an existing sign field only when that
  field is unset or not more confident, so a `certain` field is never
  downgraded; a result without a value changes nothing. The written fields are
  safety-critical with source `history`, so anything below `certain` needs
  confirmation (`confirmations_needed()`).

## Redacted export (diagnostics)

`redacted_profile(profile)` in `ems/discovery/export.py` returns a dict that is
safe to post in a public issue. It is built from allow-listed keys only: per
field the confidence, the source kind, `needs_confirmation`, `safety_critical`
and `has_value`, plus category `counts`, the `sections` and the
`pending_confirmations`. Entity ids, device names, serials, firmware strings
and every discovered value are dropped. Identifiers (`ref`, `*_entity` values,
source refs) become `entity_1`, `entity_2`, ... in the order of the
deterministic `to_dict()` traversal, so the same profile gives identical
output. The diagnostics download carries it as `installation_profile`, which
is `null` until `AlphaEmsCoordinator.installation_profile` is set and in the
not-loaded path.

## Classifiers (grid meter, house load, PV, PV forecast)

`ems/discovery/classify/` holds pure classifiers. `run_classifiers(snapshot)`
runs every classifier in `CLASSIFIERS` and returns an `InstallationProfile`;
later classifiers add one entry to that tuple.

`classify/grid_pv.py` (`classify_grid_pv`) fills `grid_meter`, `house_load`,
`pv` and `pv_forecast` from device_class, unit, state_class, device grouping,
translation keys and name tokens. It reads no entity ids and uses no brand
names, so renamed entities with identical metadata give the same result.

- **Grid:** a power sensor with a grid-like name, or on a device that also has
  import and export energy counters (`total_increasing`). Two equal candidates
  give `uncertain` with `needs_confirmation`. The sign convention is always
  `uncertain` with `needs_confirmation`, so `apply_sign_detection` can refine
  it. The connection limit is never inferred (`None`).
- **House load:** a power sensor with a load-like name that is not on the grid
  or PV device and not another asset or a net value. Several candidates give
  `uncertain`; no hint gives no house load.
- **PV:** per device, plus device-less sensors that carry a PV or inverter
  name, a power or energy sensor with a PV-like name. Forecast sensors are
  never a measurement. Total power and per-string power (`pv1`, `mppt2`) are
  kept apart: a total is chosen and never counted together with its strings;
  strings alone are listed in `string_refs` to be summed. When both exist the
  profile carries `balance_ready` (`total_ref`, `string_refs`) so the balance
  step can check for double counting. A hybrid inverter that is also the grid
  device still yields PV.
- **PV forecast:** an energy sensor with a forecast-like translation key or
  forecast-shaped attributes (`wh_period`, `forecast`); the provider is the
  config entry domain of its device.

## Classifiers (battery and inverter)

`classify/battery_inverter.py` (`classify_battery_inverter`) fills `inverters`
and `batteries`. It is brand-free and reads no entity ids.

- **Inverter:** a device with an inverter-like name. `model` and `sw_version`
  come from the device registry. `control_capabilities` lists generic names
  (`set_charge_power_limit`, `set_discharge_power_limit`, `set_export_limit`,
  `set_import_limit`, `set_min_soc`, `set_max_soc`, `select_operating_mode`,
  `toggle_grid_charging`, `toggle_export`) derived from `number`, `select` and
  `switch` entities on the inverter device and the devices that hang under it
  through `via_device`.
- **Battery:** a `device_class=battery` sensor in `%` that is not an EV or UPS.
  It is linked to an inverter through the device itself (hybrid) or its
  `via_device` chain (`inverter_ref`).
- **Safety-critical values** (`capacity_kwh_net`, `max_charge_kw`,
  `max_discharge_kw`) are never `certain` without a verified spec row. A `kWh`
  sensor or a number entity with a power unit and a `max` capability gives
  `likely`; a gross-labelled capacity, a number without `max`, conflicting
  values or an unverified spec row give `uncertain`. All of them are listed by
  `confirmations_needed()`. `net_basis` is `reported` when the sensor says
  net/usable and `assumed` otherwise.
- **Spec table:** `ems/discovery/specs.py` holds `SPECS`, keyed by
  (manufacturer, model). It is stdlib-only and empty by default; only generic,
  documented rows may be added. A row gives `certain` only with `verified=True`.
- **Round-trip efficiency** is a hint (`uncertain`, needs confirmation).

## EV and charger classifier

`classify/ev_charger.py` separates vehicle devices (battery `%` sensor with
vehicle tokens, plug state, optional `kWh` capacity sensor) from charger
devices (power sensor, switch, current `number` in `A` with min/max). A vehicle
without a plug state and without a charger link is `uncertain` (it may be a
PHEV or e-bike battery). A capacity from a sensor is `likely`; otherwise it is
left unset and the user must enter it. A charger without a current control gets
`steerable = False`. Its matching rules overlap with `ems/ev/detect.py`, which
stays unchanged and keeps feeding form defaults.

## Climate, boiler and temperature classifier

`classify/thermal.py` fills `climate`, `boilers` and `temperatures`.

- **Heat pump vs air-conditioning:** from name tokens and the `hvac_modes`
  state attribute. `likely` only when they do not conflict and a power sensor
  sits on the same device; reversible modes (heat and cool) decide nothing on
  their own. Otherwise `uncertain` (default `air_conditioner`).
- **Boilers:** `water_heater` entities, climate entities with boiler tokens and
  switches with boiler tokens, grouped per device. A litre capacity sensor
  gives `capacity_l` (`likely`).
- **Temperatures:** `device_class=temperature` sensors in `°C` or `°F`;
  `diagnostic` and `config` category sensors are excluded. The role comes from
  tokens or translation key (indoor/outdoor), a match with the climate entity's
  `current_temperature` (indoor) or the device being a boiler. Weather-platform
  sensors are outdoor, `likely` at most. Anything else is `other`, `uncertain`.
  `°F` sensors have `needs_normalisation = True`.

### UPS, network equipment and price sources

- **UPS:** a device named or tagged `ups`, or with a UPS-like status enum plus battery or runtime sensors. Runtime is read in time units and stored in seconds.
- **Network:** a device with a switch/port grouping and PoE or port power sensors.
- **Price sources:** sensors with a monetary device class, a `…/kWh`-like unit or price arrays in their attributes. Only candidates with future-price arrays are `likely`; plain monetary sensors (running costs) stay `uncertain`.
- **History:** `run_classifiers(snapshot, history=HistoryAvailability({...}))` attaches the recorded days per price candidate. The mapping is a caller input; discovery does no recorder access.
- Integration names (`nut`, `snmp`, `nordpool`, `entsoe`) are hints: they lift `uncertain` to `likely`, never to `certain`, and none of these fields is safety-critical.
