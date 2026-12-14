# Learned-data inventory

Learned data must survive the beta.63/64 to beta.65 upgrade and stay in use.
`tests/test_learned_data_guard.py` pins every store below by (module, name,
version) and fails when one is named in a `RETIRED_*` table or touched by
`_migrate_2_8_to_2_9`. Change a pinned version deliberately, in both places.

| Store | Constant (module) | Version | Optimizer-path reader (file:symbol) |
| --- | --- | --- | --- |
| Learning history | `STORAGE_KEY_TEMPLATE` (const) | `STORAGE_VERSION` = 2 | `storage.py:LearningStore`, `storage_reader.py:learned_days`, `ems_runner.py:_load_series` |
| EMS learned state (load, pv, thermal, price, battery, weather, extra) | `EMS_STORAGE_KEY` (const) | `STORAGE_VERSION_EMS` = 1 | `ems_store.py:EmsLearnedStore`, `ems_runner.py:_load_series`, `ems_runner.py:_pv_series`, `ems_bridge.py:effective_round_trip_percent` |
| Forecast history | `FORECAST_INDEX_KEY_TEMPLATE`, `FORECAST_MONTH_KEY_TEMPLATE` (const) | `FORECAST_STORAGE_VERSION` = 1 | `forecast_history.py:ForecastHistoryStore` |
| Quarter store | `QUARTER_STORAGE_KEY` (const) | none pinned | `ems_quarter_store.py:EmsQuarterStore` |
| Ledger | `LEDGER_STORAGE_KEY` (const) | none pinned | `storage_migration.py` (beta.60 carry) |
| Runtime | `RUNTIME_STORAGE_KEY` (const) | none pinned | `storage_migration.py` (beta.60 carry) |
| Prices | `PRICE_STORAGE_KEY` (const) | none pinned | `const.py:PRICE_STORAGE_KEY` users in the price path |
| Registry cache | `REGISTRY_CACHE_STORAGE_KEY` (const) | none pinned | discovery registry cache |
| Net return | `NET_RETURN_STORAGE_KEY` (ems_flow_store) | `NET_RETURN_STORAGE_VERSION` = 1 | `ems_flow_store.py:NetReturnStore` |
| beta.60 partition | `S1_PARTITION_KEY` (storage_migration) | none pinned | `storage_migration.py` |
| beta.60 learned carry | `LEARNED_CARRY_KEY` (storage_migration) | none pinned | `storage_migration.py` |

Config entry: no `learned_*` option exists in `const.py`. `learned_efficiency`
in `config_flow.py` is a display value derived from `coordinator.learned_battery`.
The issue registry only clears `ems_fallback_*` issues and holds no learned data.
