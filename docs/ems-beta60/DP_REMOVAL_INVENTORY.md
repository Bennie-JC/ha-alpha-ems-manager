# DP and safety_buy removal inventory

Management decision D-0229 (supersedes D-0223): the DP optimizer and `safety_buy`
are removed completely in beta.60. The LP with capability bounds is the only
economic decision maker. Physical battery protections stay.

P-319 obsolete, superseded by this chain (#633 to #642, P-369 to P-377).

This document only maps; nothing is removed by the issue that adds it. Each later
step updates its own row when it lands. Line numbers are approximate (state of
the branch when written) and drift; use the symbol names. The guard
`tests/test_no_dp_references.py` is `xfail(strict=False)` until P-375 removes the
marker. It matches constant NAMES of the retired sensors, never their string values.

Step numbers follow the proposal chain: P-369 steering/migration, P-370 runner and
fallback, P-371 coordinator wiring, P-372 sensors and registry, P-373 economic
module, P-374 activity/const/translations, P-375 tests, docs and guard, P-376 and
P-377 cleanup. Where a hit group spans steps the first owner is listed.

## Hit groups

| # | Module | Function / constant | Callers | Tests that pin it | Step |
|---|--------|---------------------|---------|-------------------|------|
| 1 | `economic.py` | `build_horizon` (~1471), `EconomicHorizon` | `coordinator.py` (import ~467, call ~1333) | test_economic_behaviour, test_economic_lattice, test_beta39_neutrality, test_beta39_accounting, test_beta31_winter_chain, test_beta41_coverage, test_terminal_reserve_only, test_beta32_protection_is_not_a_bound, test_economic_margin_wiring, beta32_harness | P-373 |
| 2 | `economic.py` | `build_physics_table` (~639), `PhysicsTable` | `coordinator.py` (~1306) | same family as row 1 | P-373 |
| 3 | `economic.py` | `solve` (~1945) | `economic.py` internals, `coordinator.py` | test_economic_model, test_economic_mutations, test_economic_lattice, test_beta25_* | P-373 |
| 4 | `economic.py` | `build_outcome` (~4587), `EconomicOutcome` | `coordinator.py` (import ~468, call ~1342), `sensor.py`, `activity.py` | test_economic_actions, test_economic_behaviour, test_beta3x/4x neutrality and accounting tests | P-373 |
| 5 | `economic.py` | `_safety_buy_attribution` (~5283), `_safety_buy_runs` (~5378), `safety_buy_runs` / `safety_buy_attribution` fields (56+ mentions) | `coordinator.py` (~11660, ~13393), `sensor.py` (~1081, ~1368-1380) | test_beta40_safety_buy_unchanged, test_beta40_retention_ceiling, test_beta38_neutrality, test_beta39_neutrality, test_beta39_mixed_buy, test_beta34_public_semantics, test_beta42_lifecycle_events | P-373 |
| 6 | `const.py` | `ECONOMIC_ACTION_SAFETY_BUY`, `ECONOMIC_REASON_SAFETY_BUY`, `ACTIVITY_CATEGORY_SAFETY_BUY`, `LIFECYCLE_CLASS_SAFETY_BUY`, `REASON_CODE_PHYSICAL_SAFETY_BUY` (value `physical_safety_buy`) | `activity.py`, `economic.py`, `sensor.py`, `coordinator.py` | test_beta31_activity, test_economic_actions, test_beta42_lifecycle_events | P-374 |
| 7 | `activity.py` | safety-buy category labels and classification (~88-187, ~1527-1586) | activity sensors | test_beta31_activity, test_beta31_winter_chain | P-374 |
| 8 | `coordinator.py` | `safety_buy_attribution` use (~11660, ~13393), campaign lifecycle that closes into `_last_campaign_result` (~2529, ~13075, ~13365) | refresh and campaign events | test_ems_lp_campaign_events, test_beta45_lifecycle, test_beta45_announcement | P-371 |
| 9 | `ems/execution/steering.py` | `Steering.LEGACY_DP = "legacy_dp"` (~15) | `ems_runner.py`, `ems/planner/fallback.py`, options flow, migration | test_steering_option, test_ems_live_steering, test_ems_bridge, test_ems_fallback_integration, test_beta58_rollback_migration, test_ems_ng_beta58_entry_startup, test_boiler_options, test_weather_options, test_external_writer_listener | P-369 (migration keeps the stored literal, see allow-list) |
| 10 | `ems/planner/fallback.py` | `dp_available` argument of `choose` and `Fallback` (~56, ~97), `Source` includes `"dp"` (~19), `FallbackReason.DP_UNAVAILABLE`, `Choice("dp", ...)` | `ems_runner.py` `LiveSelector` | ems/planner/test_fallback, ems/planner/test_committed, test_ems_fallback_integration, ems/test_shadow_soak | P-370 |
| 11 | `ems_runner.py` | `_dp_starts` (~612), `LiveSelector` (~1931, `_dp_cycles`, `DP_UNAVAILABLE_REASON`, `DP_GRACE_CYCLES`), `no_dp_plan` skip reason (~1687), legacy comparison targets | runner refresh | test_ems_live_steering, test_ems_shadow_comparisons, test_ems_runner_insight, test_battery_owner_return, test_ems_bridge, test_lp_plan_source_sensors | P-370 |
| 12 | `sensor.py` | `_dp_next_planned_action_attributes` (~1100) and its call (~1095), `safety_buy` mapping (~1077-1082) | next planned action sensor | test_lp_plan_source_sensors, test_diagnostics_ems | P-372 |
| 13 | `sensor.py` / `const.py` | `SENSOR_CURRENT_CAMPAIGN` (`current_campaign`), `_current_campaign_value/attributes` (~2060-2125) | sensor description (~2398) | test_entity_contract, test_beta5_upgrade_compatibility, test_pv_absorption_and_regression, test_ems_ng_beta58_entry_startup, entity_ids | P-372 (registry cleanup keeps the string value) |
| 14 | `sensor.py` / `const.py` | `SENSOR_LAST_CAMPAIGN_RESULT` (`last_campaign_result`), reads `coordinator._last_campaign_result` (~2167, ~2181) | sensor description | test_entity_contract, test_beta45_lifecycle, test_beta45_announcement, test_beta5_upgrade_compatibility, entity_ids | P-372 |
| 15 | `sensor.py` / `const.py` / `plan.py` | `SENSOR_BATTERY_RECOMMENDATION` (`battery_recommendation`); `plan.py` ~672 publishes the key | sensor description, diagnostics | test_battery_entities, test_entity_contract, test_economic_published, test_reserve_published, test_beta6_upgrade, test_phase_integration | P-372 |
| 16 | `sensor.py` / `const.py` | `SENSOR_BATTERY_PLANNED_POWER` (`battery_planned_power`): **keep unique_id** | sensor description | test_entity_contract, test_beta5_upgrade_compatibility | P-372 (rewire to LP, keep unique_id) |
| 17 | `sensor.py`, `coordinator.py`, `diagnostics.py`, `economic_evidence_store.py`, `realized.py` | `economic_value` sensor and `coordinator.economic_value()`, `economic_value_summary`, `total_economic_value_today_eur`: **keep unique_id** | sensor, diagnostics, evidence store | test_beta37_economic_value, test_beta39_accounting, test_beta38_ledger, test_economic_evidence, test_beta35_stored_value, test_beta37_day_split | P-372 (value source moves to LP, keep unique_id) |
| 18 | `translations/en.json`, `translations/nl.json` | keys and texts for the retired sensors and safety-buy labels | HA frontend | test_translations | P-374 |
| 19 | `docs/en`, `docs/nl`, `docs/ARCHITECTURE.md`, `docs/EMS_NG_ARCHITECTURE.md` | DP, safety_buy and retired-sensor descriptions (entities, economics, diagnostics, how-it-works, troubleshooting) | readers | none (doc) | P-375 |
| 20 | `__init__.py` | `_migrate_2_2_to_2_3` recognises stored `"legacy_dp"` (created by P-369) | config entry migration | test_beta58_rollback_migration | P-369 (the only allow-listed hit) |

## Not DP, not touched, not scanned for by the guard

| Module | Item | Why |
|--------|------|-----|
| `forecast_history.py` (~605) and `forecast_recorder.py` (import ~54, call ~344) | `forecast_history.build_outcome` | Forecast-history recording. Same name as `economic.build_outcome`, unrelated. Stays. The guard forbids `economic.build_outcome` and the `from .economic import ... build_outcome` forms, never the bare name. |

## Physical protections that stay (NOT removed)

- Reserve floor and configured minimum SOC.
- `safety.py` (battery and inverter physical safety).
- SOC clamps and bounds in the execution layer.
- The `physical_safety_buy` reason code is a name to review in P-374: if it only
  labels a DP purchase it goes; any real physical protection keeps its behaviour
  under a name without `safety_buy`.

## Where DP behaviour returns inside the LP

The later steps copy the same text into their issues. Proofs that the LP reserves
before expensive quarters and low-sun days, prefers the grid when cheaper, and
avoids needless cycles at negative prices or PV surplus come from chain F-109.

## Guard allow-list

Exactly one entry: the literal `"legacy_dp"` inside `_migrate_2_2_to_2_3` in
`custom_components/alpha_ems_manager/__init__.py`. Once P-382 has landed it is the
only remaining hit, so the guard can go green.
