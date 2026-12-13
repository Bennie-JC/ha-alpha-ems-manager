# Release notes: v1.0.0-beta.61

beta.61 adds outage (emergency power) management, an automatic emergency reserve in the
LP, universal EV optimisation and a central energy expectation behind the forecast
sensors. Everything that writes to a device is still off by default. Storage is
unchanged. Normally an upgrade needs no action; see "Upgrade and migration".

## Highlights

- **Outage management.** A confirmed-outage state machine, an energy budget, per-device
  priorities and actions, and shedding of non-essential equipment. It runs in shadow mode
  by default.
- **Automatic emergency reserve.** The LP keeps a time-dependent emergency SoC floor
  from risk sources (weather warnings, grid outages, a calendar).
- **Universal EV optimisation.** One LP model for any charger, with a charge-now switch.
- **Central expectation.** All expectation sensors read one source; new sensors cover
  components, totals, import/export, cost and reliability.
- **Tariffs 2027.** Confirmed registry profiles and the statutory feed-in floor.

## What is in this release

### Outage (emergency power) management

- State and sources: a confirmed-outage state machine with hysteresis (2 of 3 sources),
  local grid-loss sources, typed detection and context inputs (#953, #905, #963).
- Priorities and configuration: a priority and allowed-action schema (P0 is never off),
  a device-over-area resolver, a hard protected set, a configuration store and options
  steps (#904, #958, #967, #955, #962, #968).
- Decisions: a usable-energy budget, UPS and network telemetry and autonomy, an outage
  duration model (P50/P90), mode selection by energy feasibility, a per-device action
  plan including vital mode, and step-back-up when energy is added (#965, #971, #973,
  #966, #972, #975, #974, #969).
- Safety: physical safety rules, an actuation gate, a gate-only action type, a recording
  dry-run executor, user ownership during an outage, a recovery register and a restore of
  normal mode at window end, on error and on loss of communication (#977, #982, #976,
  #985, #987, #992).
- Actuators: generic Home Assistant service actuators, safe PoE and network-port
  actuation, PV switch and PV curtail through the existing adapter path, and intelligent
  shedding of non-essential equipment (#991, #993, #988, #998).
- Shadow mode and validation: a shadow run, a shadow decision report with a diagnostic
  sensor, a shadow export, a deterministic simulation engine, a private-run simulation
  command, golden scenarios, invariant property tests and a privacy guard (#978, #994,
  #997, #979, #981, #980, #983, #984).
- Control: auto-control behind the validation gate, execution through the gate,
  suspension and hand-back of LP steering, fall-back to shadow mode on failure, and a
  temporary priority override service (#1035, #1047, #1043, #1045, #1030).
- Surface: sensors for state, mode, autonomy, savings and per-area and per-device status,
  dashboard cards, NL/EN translations and the handbook with a safety-validation guide
  (#989, #1022, #1026, #1034, #970, #1040, #1041, #1046).

### Automatic emergency reserve in the LP

- Shared types, a source protocol and constants (#851).
- Sources: a keyless KNMI/MeteoAlarm weather-warning feed with an optional KNMI Open Data
  key, a Liander outage feed per PC4 (other operators report an explicit "unsupported"
  status), and an optional Home Assistant calendar for announced interruptions
  (#865, #864, #866); registered in the runtime factory (#941).
- Model: a risk level with hysteresis and safe handling of stale sources, the expected
  backup duration, and a reserve sized per LP step from load, capacity and backup
  capability (#862, #867, #861).
- LP: a time-dependent emergency SoC floor per step, separate from the physical floor
  and the economic reserve, and the financial impact of the reserve (solve with and
  without the floor) (#869, #873).
- Surface: options flow, optional sensors (reserve, backup hours, reason, warnings,
  interruptions, next change, cost, sources), handbook, dashboard cards and privacy
  notes (#871, #863, #874).
- Safety and integration tests for physical limits, source failure fall-back, no rapid
  toggling and outage availability (#957, #918, #903).

### Universal EV optimisation

- Core: a charge need from SoC, kWh or km with per-weekday departures, sensor
  plausibility and staleness, charger capabilities and schedule conflict detection
  (#1024, #1027).
- LP: a hard minimum plus a soft target SoC via a priced shortfall column, and the EV
  load built from SoC, fall-back, weekday departure and sensor health (#1025, #1039).
- Charger: a generic adapter behind the existing write gates replaces the brand-specific
  write path, plus a charge-now switch within the same gates (#1048, #1054).
- Outage rule: EV charging is allowed only in outage state NORMAL; otherwise EV writes
  are blocked and the EV load is zero (#1049).
- Options and docs: options flow parts 1 and 2 (NL+EN), dashboard sensors (charge plan,
  expected SoC at departure, decision reason) and the EV docs and safety checklist
  (#1029, #1033, #1044, #1059).

### Sensor and forecast modernisation

- Central expectation: one source (today, tomorrow, horizon) built from the LP plan,
  carried on the plan view, with a single base-load derivation for training and a
  load-flow separation module with a sum invariant (#1031, #1050, #1032, #1028).
- Day-type model for the house load of day +2 and +3 (#1053).
- New sensors: `expected_base_load`, `expected_pv`, `expected_heating_cooling`,
  `expected_boiler`, `expected_ev_need`, `actual_load_so_far`, `expected_remaining_load`,
  `expected_net_import`, `expected_net_export`, `expected_energy_cost` and
  `forecast_reliability`. `expected_house_load_today` = `actual_load_so_far` +
  `expected_remaining_load`.
- Retired: `learning_confidence`, `forecast_error_7d` and legacy DP residue; see the
  migration section.
- Forecast quality: a rolling error trend per forecaster for load, PV and COP, with
  sensors and diagnostics; a challenger gate for the weather-load choice; drift
  detection and a holiday bucket; a COP learner and a daily RC fit (#964, #990, #959,
  #806, #812, #808, #954, #995, #1023).
- Backtest tool: `scripts/backtest_energy_expectation.py` replays the old and the new
  house-load expectation from recorder statistics, with private-run safeguards
  (#1038, #1042).
- Docs: the dashboard example and the NL/EN pages follow the central expectation.

### LP control and economics

- LP: an optional grid import limit, charge from PV only and PV curtail with grid and
  export limits, a joint battery/EV/boiler/airco test and flexible loads in the
  per-contract rerun (#1021, #920, #793, #789).
- Execution: minimum dwell and safe mode transitions, no stale target after a restart,
  idempotent writes, PV-only charge (mode 1) through the adapter path, a persisted last
  boiler and airco write, and the AlphaESS dispatch mode and register map (#875, #872,
  #961, #868, #870).
- Economics: a minimum charge-campaign size with a spread-after-wear threshold, a
  campaign-starts-per-day sensor, a per-campaign trade result, published round-trip
  efficiency and plan horizons, and a base balance score on the steady-state pass rate
  (#877, #798, #791, #799, #796, #815).

### Tariffs 2027

- Confirmed 2027 registry profiles for all five suppliers with a continuity test, a
  local registry override with bundled fallback, and a source URL per rule value with an
  explicit status for unconfirmed values (#906, #829, #831).
- Feed-in: compensation and per-kWh fee stay separate, net metering ends at the legal
  date, and the fractional feed-in markup is read as a statutory floor (#841, #832,
  #830, #1057).
- Unconfirmed components are never a silent zero; they are reported as uncertain. A
  repair issue and a diagnostics flag appear when the registry is invalid, missing or
  expired. A user-configurable tax reduction with a valid-from date was added (#888,
  #858, #889, #956).

### Flexible loads

- Boiler and airco setpoint write call sites are wired in the shadow runner; the gates
  stay closed (#800, #859).
- A default-off AlphaESS firmware and model allowlist gate with PV-switch readback
  (#878).

### Storage

- Readers (coordinator, diagnostics, load model, battery learning) use the new stores;
  an activation step with backup, verification and rollback, and documentation of the
  layout (#739, #751, #752, #786, #810, #788). Behaviour for users is unchanged.

### Diagnostics

- `fallback_reason` is always filled while a fallback is active, price-hole days are
  repaired from the persisted price store, and a privacy scan covers entity ids, tokens
  and addresses (#807, #795, #783).

### Tests and CI repairs

- LP boundary and reserve tests, integration tests across 2027 tariffs, reserve floor and
  executable rows, an end-to-end storage activation test on invented data, per-module
  coverage reporting, and the beta.61 CI repairs (#753, #784, #805, #919, #816, #817,
  #1055, #1056, #1058).

## Upgrade and migration

Normally you do nothing. Update through HACS and restart.

- **Retired sensors.** `learning_confidence` is replaced by `forecast_error_trend_load`.
  `forecast_error_7d` is replaced by `forecast_reliability`. `forecast_error_yesterday`
  is repointed to `forecast_reliability` and kept as a deprecated sensor. A repair notice
  names each replacement when your registry still holds the entity; registry entries and
  history stay. Update dashboards and automations that use them (the example is
  `docs/dashboards/alpha-ems.yaml`).
- **New sensors.** The expectation sensors listed above, the emergency-reserve sensors
  (optional), the outage sensors and the EV dashboard sensors. `expected_heating_cooling`,
  `expected_boiler` and `expected_ev_need` exist only when the equipment is set up.
- **Options.** New option steps cover the emergency reserve, outage management, the tax
  reduction and the EV vehicle and charger. Unset options keep their defaults and your
  existing options are untouched.
- **Storage is unchanged.** See [BACKUP_AND_ROLLBACK.md](BACKUP_AND_ROLLBACK.md).
- **Automatic control is OFF by default.** Automatic emergency-power control and EV
  control are off, and shadow mode is the default: the integration decides and reports but
  writes nothing until you enable it.

## Known limitations

- The validation gate for outage auto-control needs only a shadow export plus owner
  approval; it does not require 30 shadow days.
- The boiler and airco execution gates are closed; only the shadow call sites exist.
- The 2027 energy tax and some supplier tariffs are unconfirmed and are shown as such.
- The component expectation sensors cover the remaining plan of today only.
- The backtest tool needs your own recorder statistics; none are shipped.
