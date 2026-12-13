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
| `inverters` | `max_power_kw`, `is_hybrid` |
| `batteries` | `capacity_kwh_net`, `max_charge_kw`, `max_discharge_kw`, `sign_convention`, `soc_entity` |
| `grid_meter` (single) | `power_entity`, `connection_limit_kw`, `sign_convention` |
| `house_load` (single, no `ref`) | `power_entity` |
| `pv` | `power_entity`, `peak_kwp` |
| `pv_forecast` | `provider` |
| `evs` | `soc_entity`, `capacity_kwh` |
| `chargers` | `max_power_kw`, `phases` |
| `climate` (air-conditioning, heat pumps) | `kind`, `power_entity` |
| `boilers` | `power_kw`, `capacity_l` |
| `temperatures` | `role` |
| `ups` | `battery_entity` |
| `network` | `role` |
| `price_sources` | `kind` |
| `history` (single, no `ref`) | `recorder_available`, `days_available` |

## Wizard safety step

The guided setup wizard always shows a safety step, also when every item was
detected with high confidence. It asks for battery capacity, maximum charge and
discharge power, the grid connection limit and both sign conventions. Detected
values are only suggested; a limit the profile does not give has no default, and
nothing is stored until the user submits the step. Out-of-range values and
unknown sign conventions give a field error. The confirmed values are stored as
the same flat keys the classic setup writes, and the later missing-data step
does not ask for them again.
