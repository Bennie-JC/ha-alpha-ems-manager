# 1.0.0-beta.59: EMS Next Generation

This pre-release brings the EMS Next Generation program into the integration: an
LP-based planner that runs next to the legacy planner, a battery owner state machine, a
weather forecasting chain with fallbacks, an airco model, a weather-driven house load,
gated write paths (EV charger, boiler, airco), the 2027 tariff options and new insight
diagnostics.

**The default behaviour does not change.** Steering stays on the legacy planner and
every new feature that plans or writes is off by default.

## New active control is OFF by default

Nothing new plans or writes until you opt in: steering = `legacy_dp`; control execution
off; EV, boiler and airco planning and control off; `weather_load_enabled` off; 96 h
horizon off; export price floor empty; feed-in fee 0. This is proven for an upgrade from
beta.58 and for a fresh install by
[`tests/test_ems_ng_default_off_control.py`](https://github.com/Bennie-JC/ha-alpha-ems-manager/blob/main/tests/test_ems_ng_default_off_control.py).

## Highlights

- **LP planning:** HiGHS LP with a 48 h horizon, an optional 96 h horizon with a 48 h
  fallback, a fallback chain LP, then DP, then the inverter's own mode, and export and
  inverter limits fed into the plan.
- **Battery owner:** a `battery_owner` sensor and `take_over` and `release` services.
  While the owner is not `automatic`, no run starts or continues. See
  [BATTERY_OWNER.md](https://github.com/Bennie-JC/ha-alpha-ems-manager/blob/main/docs/ems-ng/BATTERY_OWNER.md).
- **Weather:** a primary and an optional second weather entity, with a fallback to the
  last stored forecast, a seasonal profile and the current temperature.
- **Airco and house load:** an airco model with a learned COP behind an evidence gate,
  and a weather-driven house load source.
- **EV gating:** charger writes are refused while the owner is not `automatic` and yield
  to an external change of the limit.
- **Tariffs 2027:** an optional export price floor, a feed-in fee and the
  `tariff_rules_from` option.
- **Insight:** weekly reconciliation, a `weather` diagnostics section, forecast quality
  and richer campaign events.
- **CI:** Guard checks, recursive shard planning so `tests/ems/` runs in CI, a HiGHS
  smoke on aarch64 and a Home Assistant 2026.11 integration smoke on amd64 and aarch64.

The full list is in the
[CHANGELOG](https://github.com/Bennie-JC/ha-alpha-ems-manager/blob/main/CHANGELOG.md).

## Upgrade notes (from 1.0.0-beta.58)

- **Back up first.** Copy the learning store, the forecast index and months, and
  `core.config_entries`, or take a full Home Assistant backup.
- **Config entry:** version 2, minor 1 to minor 2. Existing options are kept.
- **Learned state:** the learned-state document gains a weather section (v2 to v3).
  Program-only files (`.ems`, `.ledger`) are created next to the existing ones.
- **New hard requirement:** `highspy==1.16.1`. If it cannot be installed, Home
  Assistant refuses to load the integration.
- **Set `tariff_rules_from`** before the 2027 rules start (see limitations).

Steps: [INSTALLATION.md](https://github.com/Bennie-JC/ha-alpha-ems-manager/blob/main/docs/ems-ng/INSTALLATION.md). Options:
[CONFIGURATION.md](https://github.com/Bennie-JC/ha-alpha-ems-manager/blob/main/docs/ems-ng/CONFIGURATION.md).

## Rollback

Remove the build, install beta.58 through HACS, stop Home Assistant, restore the
learning file, the forecast index, the month files and `core.config_entries` from the
pre-upgrade backup, and start Home Assistant. Because everything new is off by default,
a lighter first step is to disable the options you enabled. Details:
[BACKUP_AND_ROLLBACK.md](https://github.com/Bennie-JC/ha-alpha-ems-manager/blob/main/docs/ems-ng/BACKUP_AND_ROLLBACK.md).

## Known limitations

- The heavy test suite runs on Home Assistant 2026.2.3. Home Assistant 2026.11 is
  covered only by the startup/integration smoke (amd64 and aarch64) and the HiGHS
  solver smoke.
- No COP samples are produced yet: the COP gate reads `ems_cop_samples` and nothing
  writes it, so every airco mode keeps its prior COP.
- Load R² is in-sample, so it is an upper estimate.
- The 13 NG sensors only appear after installation.
- `tariff_rules_from` must be set before the 2027 rules start; while it is empty,
  supplier prices stay as they are.
- Temperature forecasts beyond the 48 h planning horizon are not used.
- The EV charger cannot report the car's state of charge, so the required energy is a
  user option.

## Release gate

Gate status for switching the default steering: No gate has a recorded result in the repository; unsigned.
The six gates are listed in [RELEASE_READINESS.md](https://github.com/Bennie-JC/ha-alpha-ems-manager/blob/main/docs/ems-ng/RELEASE_READINESS.md):

1. Shadow history
2. Weekly result
3. Solve time
4. HiGHS on the target platform
5. Safety checklist
6. Soak test
