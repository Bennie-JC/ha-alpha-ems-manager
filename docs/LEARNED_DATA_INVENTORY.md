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
| Quarter store | `QUARTER_STORAGE_KEY` (const) | `QUARTER_STORAGE_VERSION` = 1 | `ems_quarter_store.py:EmsQuarterStore` |
| Ledger | `LEDGER_STORAGE_KEY` (const) | `LEDGER_STORAGE_VERSION` = 1 | `ems_ledger_store.py:LedgerStore` |
| Evidence | `EVIDENCE_STORAGE_KEY` (const) | `EVIDENCE_STORAGE_VERSION` = 1 | none yet (no optimizer-path reader; no prices). Sections `plans` and `execution`: per closed quarter, labelled, written by `ems_runner.py:_record_closed_quarter` via `ems/insight/evidence_sections.py`. Section `regret`: per closed day the cost ladder (realised, issued decisions replayed on actuals, constrained and unconstrained hindsight) and the regret split into execution, forecast and model_threshold components plus a per-quarter diagnostic, written by `ems_runtime/missed.py:async_close_day` via `ems/insight/regret_ladder.py`; a failed rung gives `not computed` with the reason and the split `unavailable`; no prices stored. Section `evaluation`: one record per closed day (realised cost, hindsight optimum, self-consumption baseline, end SoC per variant, LP objective, regret, bound label), written by `ems_runtime/missed.py:async_close_day` via `ems/insight/daily_evaluation.py`; replaced on a second close, no prices stored. Section `findings`: per closed day the quarters whose absolute regret is at least `QUARTER_FINDING_MIN_EUR` (0.10) and the day when its absolute regret is at least `DAY_FINDING_MIN_EUR` (0.50), each with value label and reason code (dominant regret component); `not computed` with a reason when the split is unavailable; derived from the `regret` section by `ems/insight/findings.py` (reporting filters only, never steer control), written by `ems_runtime/missed.py` right after `regret`, no prices stored. `ems_evidence_store.py:EmsEvidenceStore` |
| Runtime | `RUNTIME_STORAGE_KEY` (const) | `RUNTIME_STORAGE_VERSION` = 1 | `ems_runtime_store.py:EmsRuntimeStore`. Section `achievable_power` (additive, version unchanged): per SoC band and direction a lowering-only achievable-power limit with status, confirmations and a bounded sample of underdelivered requested quarters (`ems/forecast/power_learn.py`, `ems/insight/achievable_power.py`); expires and retests; only an `active` limit is applied, as `min(configured, learned)` on the planner charge and discharge power (`ems_runner._planner_power_limits`, reported as `applied_by` in the diagnostics), SoC floors untouched, nothing is written to the inverter. Section `wear_exposure` (additive, version unchanged): daily buckets (pruned to 90 days) of throughput, C-rate samples, hours above/below the SoC exposure edges and temperature when a source exists; exposure counts only, no inverter write (`ems/insight/wear_exposure.py`) |
| Prices | `PRICE_STORAGE_KEY` (const) | `PRICE_STORAGE_VERSION` = 1 | `ems_price_store.py:PriceStore` |
| Registry cache | `REGISTRY_CACHE_STORAGE_KEY` (const) | `REGISTRY_CACHE_STORAGE_VERSION` = 1 | `ems/tariffs/registry_source.py:RegistryCache` |
| Net return | `NET_RETURN_STORAGE_KEY` (ems_flow_store) | `NET_RETURN_STORAGE_VERSION` = 1 | `ems_flow_store.py:NetReturnStore` |
| beta.60 partition | `S1_PARTITION_KEY` (storage_migration) | 1 (store opened with version 1 in `verify_migration`) | `storage_migration.py:step_s1`, `storage_migration.py:verify_migration` |
| beta.60 learned carry | `LEARNED_CARRY_KEY` (storage_migration) | none pinned (carried copy of the EMS learned state) | `storage_migration.py:step_learned` |

Config entry: no `learned_*` option exists in `const.py`. `learned_efficiency`
in `config_flow.py` is a display value derived from `coordinator.learned_battery`.
The issue registry only clears `ems_fallback_*` issues and holds no learned data.
