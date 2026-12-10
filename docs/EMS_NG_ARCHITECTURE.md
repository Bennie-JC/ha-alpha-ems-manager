# EMS Next Generation: architecture and rollout rules

This document fixes the design rules of EMS Next Generation (EMS-NG) so that
every later change builds against the same constraints. If a change alters a
rule below, it must update this document in the same pull request.

See also [`ARCHITECTURE.md`](ARCHITECTURE.md) for the existing integration and
[`ems-ng/README.md`](ems-ng/README.md) for the development branch.

## 1. Package layout

All new code lives under `custom_components/alpha_ems_manager/ems/`. The
modules `forecast.py` and `execution.py` already exist at the top level of the
integration, so packages with those names at the top level would shadow them.
Nothing new is added next to the existing modules.

| Subpackage | Responsibility | Allowed imports | Home Assistant |
| --- | --- | --- | --- |
| `ems/tariffs` | Price and tariff models: buy and sell price per interval, fees, taxes | standard library, `ems` siblings (relative) | forbidden |
| `ems/assets` | Physical asset models: battery, PV, load, grid limits, with efficiencies and limits | standard library, `ems/tariffs` (relative) | forbidden |
| `ems/forecast` | Forecasts of load, PV and prices. The pure part (models, error handling, scenarios) is separate from adapters that read integration data | pure part: standard library, `ems/assets`, `ems/tariffs`; adapters: may use the integration | pure part forbidden; adapters allowed |
| `ems/optimizer` | The optimisation core: builds and solves the plan (LP) from assets, tariffs and forecasts | standard library, solver libraries, `ems/assets`, `ems/tariffs`, pure `ems/forecast` | forbidden |
| `ems/planner` | Runs the optimizer on a schedule, holds the current plan, shadow mode and the decision switch | `ems/*`, integration modules | allowed |
| `ems/execution` | Turns a plan interval into a setpoint for the existing actuator path | `ems/planner`, integration modules | allowed |
| `ems/insight` | Explanations, comparisons and diagnostics shown to the user | `ems/*`, integration modules | allowed |

Direction of dependencies: `tariffs` and `assets` depend on nothing in `ems`
except each other as listed; `optimizer` depends on those and on pure
`forecast`; `planner`, `execution` and `insight` sit on top. No lower layer
imports an upper one.

### Module ownership

| Area | Owner (module) | Must not be touched by |
| --- | --- | --- |
| Prices and tariffs | `ems/tariffs` | optimizer (reads only) |
| Asset physics | `ems/assets` | planner, execution |
| Forecast models | `ems/forecast` | optimizer (reads only) |
| Plan computation | `ems/optimizer` | execution, insight |
| Scheduling, shadow mode, switch | `ems/planner` | optimizer |
| Setpoints toward the actuator | `ems/execution` | planner (hands over plans only) |
| User-facing explanations | `ems/insight` | everything else |
| Existing safety layers, dispatch | existing top-level modules | all of `ems/` (unchanged) |

## 2. No Home Assistant import in the optimizer core

`ems/tariffs`, `ems/assets`, `ems/optimizer` and the pure parts of
`ems/forecast` must not import `homeassistant`, and they use relative imports
only.

Why: importing any subpackage of the integration first runs the integration's
`__init__.py`, which imports Home Assistant. The digital twin
(`experiments/twin/`) has no Home Assistant installed. It loads these packages
with a stubbed parent package, which only works if the code inside does not
reach outside `ems` and does not use absolute imports of the integration name.
This also keeps the core fast to test and free of runtime state.

## 3. Control chain and shadow mode

1. The new planner first runs in **shadow mode**: it computes plans and records
   them for comparison, and it **never sends a command** to any device.
2. A switch decides who steers: the existing controller or the new planner.
   The default is the existing controller.
3. When the new planner steers and cannot deliver a valid plan, the fallback
   chain applies, in this order:
   1. the new LP plan;
   2. the existing DP planner;
   3. the AlphaESS own mode (the inverter's built-in behaviour).

Each step is taken only when the previous one is unavailable or invalid.

## 4. Actuator and safety

Dispatch mode 2 stays the only actuator. The existing safety layers (limits,
reserve, SoC coherence, validation) are not changed and not bypassed; new
plans pass through them like any other request.

## 5. Domain, config entries and stored data

EMS-NG keeps the same integration domain. Config-entry and Store changes
follow the existing migration rules: versions only go up, a migration never
discards existing settings or learned data, and an older entry must keep
working after the update. New data uses its own Store keys and versions.

## 6. Privacy

The repository is public, and so are all its branches. Tests, fixtures,
examples and documentation use synthetic, generic data only. Never commit
measurements, derived statistics or specifications of a real installation,
nor entity names or addresses that reveal a location. Private calibration is
read at runtime from a file outside the repository.

## 7. Testing

Contributors run targeted tests only: the test files that cover the change,
plus `ruff check` and `ruff format --check` on the changed files. The full
suite (about 4,000 tests, about 2 hours) runs in CI.

## 8. Licence and provenance

EMS-NG draws ideas from other energy-management projects. This section says
what may be taken over. It is guidance, not legal advice; re-check the licence
terms of a project before proposing any reuse.

- Code under the MIT or Apache-2.0 licence may be taken over, but only with
  attribution: the source project, its licence and the original file or link
  go in the header of the file and in the documentation.
- OpenEMS is licensed under the AGPL. Take ideas and published concepts only.
  Never copy its code, and never make a translated copy of it.
- Predbat is licensed for personal use only. Take ideas only, never code.
- Code under any other licence needs the written approval of the repository
  owner before it is used.
