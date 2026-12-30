# Configuring EMS Next Generation

All options are in **Settings → Devices & services → Alpha EMS Manager →
Configure**. Labels below are the ones shown in the options form, with the
option key in backticks. Entity ids are examples (`weather.test_primary`);
use your own.

## Everything is off by default

An installation that has not changed any of these options behaves as before:

| Option (label) | Key | Default |
| --- | --- | --- |
| Who steers | `steering` | `ems_lp` ("EMS LP optimizer (default)") |
| Allow Alpha EMS to send commands | `control_execution_enabled` | off |
| Plan EV charging | `ev_planning_enabled` | off |
| Allow EV charger control | `ev_control_enabled` | off |
| Plan the boiler (shadow) | `boiler_planning_enabled` | off |
| Allow boiler control | `boiler_control_enabled` | off |
| Plan the airco (shadow) | `airco_planning_enabled` | off |
| Allow airco control | `airco_control_enabled` | off |
| Weather load (only once proven better) | `weather_load_enabled` | on |
| Extended planning horizon (96 h) | `horizon_extended_enabled` | off |
| Tariff rules date (not a form field; shown read-only) | `tariff_rules_from` | empty (automatic) |

A test proves the first part of this: `tests/test_ems_ng_default_off_control.py`.

## 1. Choose the weather source

Two optional entities of the `weather` domain, on the Control page:

- **Weather entity (optional)**, `weather_entity`: the primary forecast source,
  for example `weather.test_primary`.
- **Second weather entity (optional)**, `weather_fallback_entity`: used when the
  primary has no fresh forecast, for example `weather.test_backup`.

Test each entity before you select it. In **Developer tools → Actions** run
`weather.get_forecasts` with `type: hourly` against the entity. A list of
forecast entries must come back; an error or an empty list means the entity
cannot serve as a source. A stale forecast is ignored (the hourly limit is 3 h,
the daily limit 12 h).

The forecast comes from a five-step chain, tried in order: (1) the primary
entity, (2) the second entity, (3) the stored forecast (future part only, at most
12 h old), (4) a seasonal profile per month and local hour, (5) the current
temperature repeated. A source whose forecast is stale (older than 3 h hourly or
12 h daily) is skipped. When the forecast comes from step 3, 4 or 5, the
`weather_degraded` repair issue is raised.

## 2. Check the tariff rules status

You do not enter a tariff date. The built-in statutory rules are selected by
date. The Supplier and prices page (menu entry *Supplier and tariff*) shows, read-only, the date the 2027 rules
apply from, its source (automatic or a stored override) and the fields that are
not confirmed. A `tariff_rules_from` date stored by an older version is kept as
an override. Set prices and taxes on the same page.

## 3. Watch shadow planning first

Set the **Control Mode** entity to **Shadow**. The planner then computes plans
and reports what it would have done, and sends nothing. Optional shadow
features, each on its own switch and each independent of the others:

- **Weather load (only once proven better)** (`weather_load_enabled`, on by default):
  allows the weather-driven house load (weather forecast plus the learned temperature
  signature) to drive the plan, but only once it has proven better than the learned load
  over enough closed days. Until then it is scored in shadow and the learned load is
  used; the same applies without a temperature or enough history. Switch it off here to
  keep it in shadow only. It is skipped when the airco is modelled separately.
- **Weather load: add back flex roles** (`weather_load_add_back_flex`, off by default):
  adds the measured but unmodelled airco and deferrable energy back onto the weather
  load, which otherwise leaves it out. Off keeps the series exactly as before. The
  per-day kWh it would add is always shown in diagnostics as
  `weather_addback_shadow_kwh_per_day`.
- **Plan the boiler (shadow)** (`boiler_planning_enabled`), **Plan the airco
  (shadow)** (`airco_planning_enabled`) and **Plan EV charging**
  (`ev_planning_enabled`): each needs its own entities and limits on its page.
- **Extended planning horizon (96 h)** (`horizon_extended_enabled`).

Boiler planning does not depend on the boiler control permit
(`permit_boiler`). With planning on and control off the boiler is still a
forecast load in the joint plan: its energy is part of the planned grid
import and shapes the battery row. The permit only decides whether commands
may be written, so switching it changes no plan. With the legacy house-load
forecast (no learned load series) the whole-house baseline is not reduced by
the boiler's own energy, so that energy is probably counted twice in the plan;
this is pinned by an expected-failure test and left for a follow-up.

Compare the plans with what you expect for a few days (see the diagnostics
documentation) before you go on.

## 4. Switch steering

**Who steers** (`steering`) has two values: `ems_lp` (default,
"EMS LP optimizer") and `alphaess_own`. Choose `ems_lp` to let the
new optimizer plan the battery. This is a separate axis from the control mode:
steering decides who plans, the control mode and the switches below decide
whether anything is sent. You can switch between them at any time.

## 5. Enable control, one at a time

Control needs two consents that do not imply each other: the **Control Mode**
entity set to **Live**, and **Allow Alpha EMS to send commands**
(`control_execution_enabled`). Enable them in this order, and watch a few
planning cycles after each step:

1. **Allow Alpha EMS to send commands** (`control_execution_enabled`), with the
   Control Mode still on **Shadow**.
2. Control Mode to **Live**.
3. Only then, one device at a time, a device switch: **Allow EV charger
   control** (`ev_control_enabled`), **Allow boiler control**
   (`boiler_control_enabled`) or **Allow airco control**
   (`airco_control_enabled`). The boiler and airco also need their device
   chosen and a confirmation where the form asks for it.

Whether a given release can actually write to a device is a release matter; see
[`RELEASE_READINESS.md`](RELEASE_READINESS.md) and
[`SAFETY_CHECKLIST.md`](SAFETY_CHECKLIST.md). To stop everything at once, set
the Control Mode to **Off**.
