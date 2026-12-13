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
