# EMS-NG safety checklist

This checklist lists every write-like call in `custom_components/alpha_ems_manager/`.
`tests/test_ems_write_sites.py` scans the package by AST, by called attribute
name, and fails when a site is missing from the block below or when a block
entry has no site. An issue that adds a write site updates the block in the
same pull request.

Classes: `service` = `async_call`; `storage` = `async_save`, `async_delay_save`,
`async_remove`; `config` = `async_update_entry`; `event` = `async_fire`.
`async_write_ha_state` only publishes entity state and is excluded.
Ids are `path::function::callname`; the scan classifies by name, so a
harmless method that shares a name is listed too and its guard says so.

## 1. Write sites

Each line of the block is `id class guard`. The guard column says what stands
between the call and the effect. Who may call: only the code path named in the
id. Behaviour in shadow mode: no `service` site runs; the other classes keep
their ordinary behaviour (learned state, logbook entries) and never touch the
inverter.

<!-- write-sites
__init__.py::_migrate_2_1_to_2_2::async_update_entry config one-off options schema migration at setup; touches options only
__init__.py::_migrate_2_2_to_2_3::async_update_entry config one-off options schema migration at setup; rewrites a stored legacy_dp steering to ems_lp, touches options only
__init__.py::_migrate_2_3_to_2_4::async_update_entry config one-off options schema migration at setup; adds the own-engine and Frank supplier options for an FQP setup, never overwrites, touches options only
entity_cleanup.py::_remove_registry_entries::async_remove storage registry cleanup at setup; removes only sensor entries of this config entry (matched by exact unique_id), nothing else
number.py::async_setup_entry::async_remove storage registry cleanup at setup; removes only the stale number entry of this config entry (exact unique_id <entry_id>_ev_target_soc), nothing else
__init__.py::_migrate_2_4_to_2_5::async_update_entry config one-off minor-version bump after the registry cleanup; touches nothing else
__init__.py::_migrate_2_5_to_2_6::async_update_entry config one-off options schema migration at setup; writes the backup marker, applies the key mapping, sets the default battery throughput cost when absent, bumps the minor version; touches options only
__init__.py::_migrate_2_6_to_2_7::async_update_entry config one-off options migration at setup; moves two retired option keys into _retired_options, touches options only
__init__.py::_migrate_2_7_to_2_8::async_update_entry config one-off options migration at setup; adds discovered source sensors for keys never stored and records them in the backup marker, touches options only
__init__.py::_migrate_2_8_to_2_9::async_update_entry config one-off options migration at setup; adds the add-only value_origin mapping, touches options only
__init__.py::_migrate_2_9_to_2_10::async_update_entry config one-off options migration at setup; drops the old untouched wear default and records it in the backup marker, touches options only
__init__.py::_migrate_2_10_to_2_11::async_update_entry config one-off options migration at setup; copies the boiler role's energy and power entities into the boiler sensor options with setdefault only, deletes nothing, touches options only
__init__.py::_migrate_2_11_to_2_12::async_update_entry config one-off options migration at setup; stores ev_control_stage as shadow when absent, deletes nothing, touches options only
__init__.py::_migrate_2_12_to_2_13::async_update_entry config one-off options migration at setup; moves the unread control_horizon_minutes into _retired_options (existing entry wins), deletes nothing else, touches options only
__init__.py::_migrate_2_13_to_2_14::async_update_entry config one-off options and data migration at setup; drops the stored own_price_source_enabled key (the own price service is always on), idempotent, bumps the minor version
__init__.py::_migrate_2_14_to_2_15::async_update_entry config one-off options migration at setup; maps the legacy airco_devices list to a rooms option, idempotent, bumps the minor version
__init__.py::_migrate_2_15_to_2_16::async_update_entry config one-off options migration at setup; drops the retired ev_charge_limit key, touches options only, idempotent, bumps the minor version
__init__.py::_migrate_2_16_to_2_17::async_update_entry config one-off options migration at setup; adds inverter_ac_max_kw and inverter_model with setdefault only, deletes nothing, touches options only, idempotent, bumps the minor version
__init__.py::_migrate_2_17_to_2_18::async_update_entry config one-off options migration at setup; adds boiler_comfort_c with setdefault only (derived midpoint, shadow: nothing reads it), deletes nothing, touches options only, idempotent, bumps the minor version
config_flow.py::AlphaEmsOptionsFlow.async_step_outage_priorities::async_save storage saves the user's outage priorities in our own outage store; no actuator effect
__init__.py::async_remove_entry::async_remove storage runs only when the user removes the config entry; deletes our own stores
ems_hold_gate_comparison_store.py::HoldGateComparisonStore.schedule_save::async_delay_save storage saves the old-against-new hold-gate day records in our own store; diagnostics only, no actuator effect
ems_hold_gate_comparison_store.py::HoldGateComparisonStore.async_flush::async_save storage writes the hold-gate day records on unload and stop; diagnostics only, no actuator effect
ems_hold_gate_comparison_store.py::HoldGateComparisonStore.async_remove::async_remove storage deletes our own hold-gate day records on entry removal; no actuator effect
ems_write_budget_shadow_store.py::WriteBudgetShadowStore.schedule_save::async_delay_save storage saves the write-budget shadow day records in our own store; diagnostics only, no actuator effect
ems_write_budget_shadow_store.py::WriteBudgetShadowStore.async_flush::async_save storage writes the write-budget shadow day records on unload and stop; diagnostics only, no actuator effect
ems_write_budget_shadow_store.py::WriteBudgetShadowStore.async_remove::async_remove storage deletes our own write-budget shadow day records on entry removal; no actuator effect
ems_reserve_write_lifetime_store.py::ReserveWriteLifetimeStore.schedule_save::async_delay_save storage saves the 0x0850 lifetime write counts in our own store; diagnostics only, no actuator effect
ems_reserve_write_lifetime_store.py::ReserveWriteLifetimeStore.async_flush::async_save storage writes the 0x0850 lifetime write counts on unload and stop; diagnostics only, no actuator effect
ems_reserve_write_lifetime_store.py::ReserveWriteLifetimeStore.async_remove::async_remove storage deletes our own 0x0850 lifetime write counts on entry removal; no actuator effect
ems_runtime/boiler_plan_error.py::BoilerPlanErrorStore.schedule_save::async_delay_save storage saves the bounded boiler plan-error day records in our own store; shadow, no reader, no actuator effect
ems_runtime/boiler_plan_error.py::BoilerPlanErrorStore.async_flush::async_save storage writes the boiler plan-error day records on unload and stop; shadow, no actuator effect
ems_runtime/boiler_plan_error.py::BoilerPlanErrorStore.async_remove::async_remove storage deletes our own boiler plan-error day records on entry removal; no actuator effect
ems_runtime/dashboard_sync.py::LovelaceBackend.async_save::async_save storage saves the generated dashboard config into the integration's own "alpha-ems" Lovelace dashboard, only when the live config is empty or still hashes to the stored hash; never touches another dashboard; no actuator effect
ems_runtime/dashboard_sync.py::_save_config_and_hash::async_save storage saves the hash and integration version of the dashboard config we last wrote in our own store; no actuator effect
ems_runtime/dashboard_sync.py::async_rebuild_dashboard::async_save storage saves the live dashboard config, its version and a timestamp into the backup store of this entry before a confirmed rebuild writes anything; only the last backup is kept; no actuator effect
backup_reserve.py::async_write_backup_reserve::async_call service the only write of the managed AlphaESS backup reserve (D-0380): the core modbus service write_register on the single register BACKUP_RESERVE_WRITE_REGISTER with the resolved emergency-reserve target (an integer percent in 10..100) times the confirmed scale; backup_reserve_write_refusal refuses first (any other register, the two forbidden registers, any other level); needs option managed_backup_reserve (default off) and a probe hub; only on a level change against a fresh read-back, at most 6 per day on the emergency path (financial writes have their own budget of 16 per day, raises 16) and 15 minutes apart, never during an outage or with an unknown outage source; one read-back after the write, a mismatch means no retry and no further write until the next level change; the time-period enable is only read, never written
alphaess_adapter.py::_send_write::async_call service the only inverter write (the single service call, reached from `async_execute` and its queued retry); capability check, executable-set check and dispatch value check refuse first; its coordinator callers (`_async_send_locked` and the refresh path `_async_dispatch`) skip it entirely while the option dry_run (default off) is on; no PV-off (curtail) command is written; a PV-off claim left over from an earlier version is only released by sending the PV switch on (see Extended AlphaESS dispatch); a test-only, fail-closed redirect to `sim_inverter` targets exists at send time (`write_targets.resolve_step`)
easee_write.py::_call_limit::async_call service legacy device-specific EV charger write (deprecated, superseded by the generic adapter below, used only when no generic charger entity is configured), the one literal `set_charger_dynamic_limit` call (`_call_limit`), payload carries time_to_live (EV_WRITE_TIME_TO_LIVE_MINUTES); needs option ev_control_enabled (default off) and control mode active; refuses while the battery owner is not automatic; writes on change only; yields for 4 h when the limit was changed externally; fails closed when the limit cannot be read; runs through the shared actuation layer (permission, read-back, one retry on a mismatch, then fallback `verify_failed`); the same test-only, fail-closed `sim_inverter` redirect applies to its call
easee_write.py::_call_action::async_call service legacy device-specific EV charger resume: the one literal `action_command` call (`_call_action`, callers pass only `resume`), sent by EV charge now to resume a paused Easee charger and confirm that charging starts, else switch off; same gates as the limit write (option ev_control_enabled, default off, control mode active), same test-only, fail-closed `sim_inverter` redirect
ev_adapter.py::_call_service::async_call service generic EV charger write of the configured switch, number or select entity through a fixed service table (the service domain must match the entity domain, else refused before the call); same gates as the legacy path: option ev_control_enabled (default off), control mode active and battery owner automatic; skips on a reported conflict, honours min-on and min-off times, writes on change only, yields for 4 h after an external change, fails closed when the read-back is unavailable; runs through the shared actuation layer: one retry on a read-back mismatch, then fallback `verify_failed`, a failing call is never retried
boiler_write.py::_call_set_temperature::async_call service the only boiler write, one literal call to the water heater set-temperature service (shared by the cycle write and the one base-setpoint send on entry removal); needs option boiler_control_enabled (default off) and control mode active; writes on change only
airco_write.py::async_write_airco_setpoint::async_call service the only airco write, one literal call to the climate set-temperature service; needs option airco_control_enabled (default off) and control mode active; writes on change only; yields to an external change
outage_write.py::HassServiceActuator._execute::async_call service generic outage actuator; applies only gate-approved actions (ApprovedAction) through a fixed switch, climate, number or select service table, one call per action, never retried; a failure or timeout is logged and returned as a failed result with an error code
coordinator.py::AlphaEmsCoordinator._async_store_site_selection::async_update_entry config stores the chosen site in options; no actuator effect
coordinator.py::AlphaEmsCoordinator.set_control_mode::async_update_entry config mirrors the selected control mode into the control_mode option; a mode change never turns on outage automatic control
coordinator.py::AlphaEmsCoordinator._fire_lifecycle::async_fire event campaign lifecycle event on the bus; informational only
ems_runtime/learned.py::persist_learned::async_save storage hands the learned state to our own learned-state store (delayed save); no actuator effect
ems_runtime/learned.py::learn_battery::async_save storage schedules a delayed write of the learned battery estimate in our own learned-state store; no actuator effect
ems_flow_store.py::NetReturnStore.async_flush::async_save storage writes our own realized-flow store on unload; no actuator effect
ems_flow_store.py::NetReturnStore.async_remove::async_remove storage method sharing the name; deletes our own realized-flow store on entry removal
ems_flow_store.py::NetReturnStore.schedule_save::async_delay_save storage delayed write of our own realized-flow store
ems_ledger_store.py::LedgerStore.async_flush::async_save storage writes our own weekly-ledger store on unload; no actuator effect
ems_ledger_store.py::LedgerStore.async_remove::async_remove storage method sharing the name; deletes our own weekly-ledger store on entry removal
ems_ledger_store.py::LedgerStore.schedule_save::async_delay_save storage delayed write of our own weekly-ledger store
ems_store.py::EmsLearnedStore.async_flush::async_save storage writes our own learned-state store; no actuator effect
ems_store.py::EmsLearnedStore.async_remove::async_remove storage method sharing the name; deletes our own store on entry removal
ems_restart_marker_store.py::RestartMarkerStore.async_save_marker::async_save storage writes the last-good-plan marker (timestamp, release, options hash, profile version; marker only) after an LP cycle; no actuator effect
ems_restart_marker_store.py::RestartMarkerStore.async_save_plan::async_save storage writes the last-valid-plan snapshot (compact per-quarter kWh, no owner data) next to the marker; no actuator effect
ems_restart_marker_store.py::RestartMarkerStore.async_save_recovery::async_save storage writes the recovery start, reload count and the stamped ok streak with its time (timestamps and counters only, no plan data; a stamp younger than LP_STALE_MINUTES restores at most RECOVERY_CYCLES - 1 after a restart, the gate guards stay live); no actuator effect
ems_restart_marker_store.py::async_save_reload_reason::async_save storage writes or clears the last unload reason record (reason text and timestamp only) in the restart marker document; no actuator effect
ems_restart_marker_store.py::RestartMarkerStore.async_remove::async_remove storage deletes our own restart marker document on entry removal; no actuator effect
ems_migration_marker_store.py::MigrationMarkerStore.async_mark_done::async_save storage writes the one-off migration done flag (a boolean per migration name, no owner data); no actuator effect
ems_migration_marker_store.py::MigrationMarkerStore.async_remove::async_remove storage deletes our own migration marker document on entry removal; no actuator effect
ems_runner.py::ShadowRunner._persist_ev_plan::async_save storage hands the EV side plan to our own EV plan store; no actuator effect, the charger is not called
ems_runner.py::ShadowRunner._persist_ev_write::async_save storage hands the last written EV limit to our own EV write-state store; no actuator effect, the charger is not called
ems_store.py::EvPlanStore.async_remove::async_remove storage method sharing the name; deletes our own EV plan store on entry removal
ems_store.py::EvPlanStore.async_save::async_save storage writes our own EV side plan store; restoring it never writes to the charger
ems_store.py::EvWriteStore.async_remove::async_remove storage method sharing the name; deletes our own EV write-state store on entry removal
ems_store.py::EvWriteStore.async_save::async_save storage writes our own last-written EV limit store; restoring it never writes to the charger
ems_store.py::PlanExecutionHoldStore.async_remove::async_remove storage method sharing the name; deletes our own hold-leak evidence store on entry removal
ems_store.py::PlanExecutionHoldStore.async_save::async_save storage writes our own hold-leak evidence store (record-only); never an actuator write
ems_store.py::PlanExecutionHoldStore.schedule_save::async_delay_save storage delayed write of our own hold-leak evidence store; record-only, no actuator effect
coordinator.py::AlphaEmsCoordinator.async_shutdown_store::async_save storage flushes the hold-leak evidence store on unload through the store method; record-only, no actuator effect
ems_store.py::EvSessionStore.async_save_sessions::async_save storage writes our own learned EV charge session store; no actuator effect
ems_store.py::OutageApprovalStore.async_save::async_save storage writes our own outage approval flag store; no actuator effect
ems_store.py::OutageApprovalStore.async_remove::async_remove storage method sharing the name; deletes our own outage approval flag store on entry removal
ems_runtime/deprecation_notices.py::remove_retired_sensor_entries::async_remove storage idempotent registry cleanup at setup; removes only the retired sensor entries (exact unique id, sensor platform) of this config entry that no automation, script, scene or generated dashboard references, recorder history untouched
ems_runtime/outage_failsafe.py::async_on_failsafe_trip::async_save storage writes only the shadow_forced key of our own outage flag store; no actuator effect
ems_runtime/outage_failsafe.py::async_clear_failsafe::async_save storage clears only the shadow_forced key of our own outage flag store, from the owner re-enable path; no actuator effect
ems_runtime/outage_shadow.py::async_save_evidence::async_save storage writes only the shadow evidence keys (days, cycle count, safety hit count) of our own outage flag store; no actuator effect
ems_runner.py::ShadowRunner._persist_boiler_write::async_save storage hands the last written boiler setpoint to our own boiler write-state store; no actuator effect, the boiler is not called
ems_runner.py::ShadowRunner._persist_airco_write::async_save storage hands the last written airco setpoint to our own airco write-state store; no actuator effect, the airco is not called
__init__.py::_migrate_climate_options::async_update_entry config one-off setup copy of the stored climate switches into absent options keys; touches options only, no actuator effect
entity_cleanup.py::remove_retired_config_entities::async_remove storage idempotent registry cleanup at setup; removes only the retired climate switch and EV departure time CONFIG entries (exact unique id or room_auto_ prefix) of this config entry; no actuator effect
ems_runner.py::ShadowRunner._persist_room_control::async_save storage hands the room block state, after a manual airco change was observed, to our own room control store; no actuator effect, the airco is not called
ems_store.py::BoilerWriteStore.async_remove::async_remove storage method sharing the name; deletes our own boiler write-state store on entry removal
ems_store.py::BoilerWriteStore.async_save::async_save storage writes our own last-written boiler setpoint store; restoring it never writes to the boiler
ems_store.py::AircoWriteStore.async_remove::async_remove storage method sharing the name; deletes our own airco write-state store on entry removal
ems_store.py::AircoWriteStore.async_save::async_save storage writes our own last-written airco setpoint store; restoring it never writes to the airco
ems_store.py::RoomControlStore.async_remove::async_remove storage method sharing the name; deletes our own room control block store on entry removal
ems_store.py::RoomControlStore.async_save::async_save storage writes our own manual room block store; restoring it never writes to the airco
ems_store.py::EmsLearnedStore.async_save::async_delay_save storage delayed write of our own learned-state store
ems/tariffs/registry_source.py::async_check_registry_update::async_save storage hands the last attempt day and a validated candidate to our own registry-cache store; the candidate is never applied, no actuator effect
ems/tariffs/registry_source.py::RegistryCache.async_save::async_save storage writes our own registry-cache store (last attempt day, validated candidate); never applied, no actuator effect
ems/tariffs/registry_source.py::RegistryCache.async_set_last_applied::async_save storage merges the last auto-applied supplier period into our own registry-cache store; informational record for a sensor, no actuator effect
ems_runtime/tariff_auto_confirm.py::async_auto_confirm::async_update_entry config adds the confirmation of a new period whose terms are unchanged (classify_update says same_terms) to the stored user terms; touches the user_terms option only, no actuator effect, idempotent so the reload it triggers happens once
repairs.py::DeviceFunctionRepairFlow.async_step_confirm::async_update_entry config repair fix flow stores the role the user picked for one uncertain device in device_roles and records the id in device_roles_confirmed in one options update; only values of DEVICE_ROLES, never a classifier function, no actuator effect
ems/outage/store.py::OutageConfigStore.async_save::async_save storage writes our own outage-configuration store (validated policy); no actuator effect
ems/outage/store.py::OutageConfigStore.async_save_register::async_save storage writes the outage recovery register rows; no actuator effect
config_flow.py::AlphaEmsOptionsFlow.async_step_climate_automation::async_save storage options step saves the climate automation switches, EV target level and departure time to our own store; no actuator effect
config_flow.py::AlphaEmsOptionsFlow.async_step_emergency::async_save storage options step saves the emergency reserve configuration to our own store; no actuator effect
config_flow.py::AlphaEmsOptionsFlow.async_step_outage_priorities::async_save storage options step saves the outage priorities to our own outage store; no actuator effect
ems_price_store.py::PriceStore.async_flush::async_save storage writes our own price-day store; no actuator effect
ems_price_store.py::PriceStore.async_remove::async_remove storage deletes our own price-day store on entry removal
ems_price_store.py::PriceStore.schedule_save::async_delay_save storage delayed write of our own price-day store
ems_evidence_store.py::EmsEvidenceStore.async_flush::async_save storage writes our own evidence month partitions; no actuator effect
ems_evidence_store.py::EmsEvidenceStore.async_prune::async_remove storage deletes expired, emptied month partitions of our own evidence store
ems_evidence_store.py::EmsEvidenceStore.async_remove::async_remove storage deletes our own writable evidence partitions on entry removal
ems_evidence_store.py::EmsEvidenceStore.schedule_save::async_delay_save storage delayed write of the dirty month partitions of our own evidence store
ems_quarter_store.py::EmsQuarterStore.async_flush::async_save storage writes our own quarter-measurement month partitions; no actuator effect
ems_quarter_store.py::EmsQuarterStore.async_prune::async_remove storage deletes expired month partitions of our own quarter store
ems_quarter_store.py::EmsQuarterStore.async_remove::async_remove storage deletes all our own quarter-measurement partitions on entry removal
ems_quarter_store.py::EmsQuarterStore.schedule_save::async_delay_save storage delayed write of the dirty month partitions of our own quarter store
ems_decision_day_store.py::DecisionDayStore.async_flush::async_save storage writes our own compact decision rows on stop and unload; no actuator effect
ems_decision_day_store.py::DecisionDayStore.async_remove::async_remove storage deletes our own decision day document on entry removal
ems_decision_day_store.py::DecisionDayStore.schedule_save::async_delay_save storage delayed write of our own compact decision rows; no actuator effect
ems_learning_journal_store.py::LearningJournalStore.async_flush::async_save storage writes our own learning journal lines on stop and unload; no actuator effect
ems_learning_journal_store.py::LearningJournalStore.async_remove::async_remove storage deletes our own learning journal document on entry removal
ems_learning_journal_store.py::LearningJournalStore.schedule_save::async_delay_save storage delayed write of our own learning journal lines; no actuator effect
ems_purchase_value_store.py::PurchaseValueStore.async_flush::async_save storage writes our own battery purchase-value inventory on stop and unload; sunk cost, display only, no actuator effect
ems_purchase_value_store.py::PurchaseValueStore.async_remove::async_remove storage deletes our own purchase-value document on entry removal
ems_purchase_value_store.py::PurchaseValueStore.schedule_save::async_delay_save storage delayed write of our own battery purchase-value inventory; no actuator effect
ems_finance_day_store.py::FinanceDayStore.async_flush::async_save storage writes our own sealed daily finance rows on stop and unload; no actuator effect
ems_finance_day_store.py::FinanceDayStore.async_remove::async_remove storage deletes our own finance day document on entry removal
ems_finance_day_store.py::FinanceDayStore.schedule_save::async_delay_save storage delayed write of our own sealed daily finance rows
ems_shadow_log_store.py::ShadowLogStore.async_flush::async_save storage writes our own per-quarter shadow log rows on stop and unload; no actuator effect
ems_shadow_log_store.py::ShadowLogStore.async_remove::async_remove storage deletes our own shadow log document on entry removal
ems_shadow_log_store.py::ShadowLogStore.schedule_save::async_delay_save storage delayed write of our own per-quarter shadow log rows
ems_runtime_store.py::EmsRuntimeStore.async_flush::async_save storage writes our own runtime store (balance, execution, ledger cursor) on unload; no actuator effect
ems_runtime_store.py::EmsRuntimeStore.async_remove::async_remove storage method sharing the name; deletes our own runtime store on entry removal
ems_runtime_store.py::EmsRuntimeStore.schedule_save::async_delay_save storage delayed write of our own runtime store
history_store.py::ForecastHistoryStore.async_drop_empty_months::async_remove storage deletes empty history partitions of our own store
history_store.py::ForecastHistoryStore.async_remove::async_remove storage deletes our own history store on entry removal
history_store.py::ForecastHistoryStore.async_save_now::async_save storage immediate write of our own history store
history_store.py::ForecastHistoryStore.schedule_save::async_delay_save storage delayed write of our own history store
sensor.py::AlphaEmsSensor._file_activity::async_fire event logbook entry only; informational
services.py::async_unregister_services::async_remove storage unregisters our own two services (hass.services.async_remove) with the last entry; no store or actuator effect
ems/emergency_reserve/sources/calendar.py::CalendarSource._fetch::async_call service read-only calendar.get_events query with return_response; no state change
solcast_source.py::read_facts::async_call service read-only query action with return_response; no state change
solcast_source.py::read_forecast::async_call service read-only query action with return_response; no state change
storage_migration.py::_async_save_marker::async_save storage writes the migration marker document; run by the background activation task at setup and by the rollback helper
storage_migration.py::_async_save_target::async_save storage writes one migration target document (month partition, net-return daily, runtime, learned carry-over) whole and atomically; run by the background activation task at setup
storage_migration.py::async_remove_marker::async_remove storage runs only when the user removes the config entry; deletes our own migration marker store
storage.py::LearningStore.async_remove::async_remove storage method sharing the name; deletes our own store on entry removal
storage.py::LearningStore.async_save_now::async_save storage immediate write of our own learning store (also serves the internal compat write)
storage.py::LearningStore.note_boiler_plan::async_delay_save storage delayed write of our own learning store; stores the planned boiler kWh per quarter of today and tomorrow, started quarters stay frozen, nothing is stored without a boiler plan
storage.py::LearningStore.schedule_save::async_delay_save storage delayed write of our own learning store (also serves the internal compat write)
weather_source.py::_get_forecasts::async_call service read-only query action with return_response; no state change; only the weather domain and get_forecasts
-->

`ems/`, `ems_runtime/` and `ems_runner.py` have no `service` site, except the read-only `calendar.get_events` query in `ems/emergency_reserve/sources/calendar.py`. A `Store` import is allowed
only in `storage.py`, `history_store.py`, `ems_store.py`, `ems_ledger_store.py`, `ems_flow_store.py`, `ems_price_store.py`, `ems_evidence_store.py`, `ems_quarter_store.py`, `ems_runtime_store.py`, `ems_restart_marker_store.py`, `ems_migration_marker_store.py`, `ems_shadow_log_store.py` and `storage_migration.py`.

## 2. Default-off flags

- Steering defaults to `ems_lp`; nothing is sent until control execution is on.
- The expectation sensors (`expected_*`, `actual_load_so_far`, `forecast_reliability`) are
  read-only; the retired `learning_confidence` and `forecast_error_7_days` are no longer
  created. None of this is a write site.
- Shadow mode plans and compares only; it never reaches the adapter.
- Outage automatic control (`outage_automatic_control`) is off by default and sits
  behind a validation gate (`ems/outage/validation_gate.py`): it can only be on when
  a shadow export exists and the owner approved the private simulation in the
  options form (`OutageApprovalStore`). No code or service sets that approval; a
  stored True with a closed gate is treated as off at runtime. Even with the gate
  open, the LP is not suspended during a confirmed outage while
  `OUTAGE_EXECUTOR_WIRED` (`ems/outage/const.py`, shipped False) is False, because
  no runtime code executes the outage plan yet; the executor wiring change flips it.
- The extended AlphaESS dispatch features (mode 1, PV switch, curtail) are behind
  the mode-1 flag from `alphaess_adapter.py::mode1_gate`. It opens only when the
  setup recogniser (`alphaess_recognition.py`) says recognised, the Hillview
  helper entities are present, and shadow evidence holds. Shadow evidence is
  a counter (`shadow_evidence.py`): a second LP solve with `pv_only_charge`
  forced on, run only while the flag is closed and recognition holds, counts
  refreshes whose would-be rows are inside the command limits and keep the SoC at
  or above the floor (`rounded_write_floor_percent` combined with the read-back
  cutoff; an unreadable cutoff is no evidence). It is true at
  `SHADOW_EVIDENCE_MIN_REFRESHES`; an out-of-limit row or failed recognition
  resets it. The shadow plan is diagnostics only and never reaches an actuator;
  the count is saved through the existing learning-store save (no new write
  site) and shown under `ems_shadow.shadow_evidence`. The option
  `alphaess_extended_allowlist` is kept but no gate reads it, and the gate does
  not read a last PV command. The separate PV-switch flag
  (`pv_switch_gate`: the mode-1 flag plus the PV read-back; a recorded last PV
  command must equal it, no history does not close it; reasons `mode1_closed`,
  `pv_switch_readback_unavailable`, `pv_switch_readback_mismatch`, `open`) is
  the only flag the PV switch follows, and it is reported as
  `control.pv_switch_gate`. Unknown or
  unreadable means refuse; a refusal keeps the mode-2-only behaviour. The gate
  adds no write site; diagnostics report it as `control.extended_dispatch_gate`.
- The EV charger write path is the generic adapter (`ev_adapter.py::_call_service`,
  the single service call site). It is off by default and has a hard shadow gate
  (`ev_write_allowed`: the option `ev_control_stage` must be exactly `live`, default and
  migrated value `shadow`, result `skipped`/`ev_shadow`) in front of three gates that must
  all hold: the option `ev_control_enabled` (default false), control mode `active` and a
  battery owner that is `automatic`. It actuates the configured switch, number or
  select entity through a fixed service table (`switch` turn on/off, `number` set
  value, `select` select option); the service domain must equal the entity domain,
  else the action is refused before any call. It skips on a reported conflict,
  honours min-on and min-off times, writes on change only, yields for 4 h after an
  external change, fails closed when the read-back is unavailable and never retries.
  Options: the charge switch, current number, power number and mode select entities
  (none by default, nothing is sent without a matching entity) and `ev_max_current_a`
  (default 16 A, the per-phase ceiling). The older device-specific path
  (`easee_write.py`) is kept only as a deprecated fallback behind the same gates.
  EV charging is also blocked unless the outage state is `normal` (an active charge
  is stopped), and the charge-now switch only raises the plan target: it adds no
  write site and every write still passes these gates. The owner confirms the
  service contract before any live use. See `docs/en/ev-charging.md`.
- The boiler write path (`boiler_write.py`) is off by default and has the same
  two gates: the option `boiler_control_enabled` (default false) and control mode
  `active`. It sends one literal service call, `water_heater.set_temperature`,
  with the keys `device_id` and `temperature`, only when the setpoint changed.
  Without a fresh intent for one hour it falls back to the owner's base setpoint.
  Option: `boiler_device` (device id, no default, nothing is sent without it).
  The owner confirms the service contract before any live use.
  The shadow runner now calls it once per cycle (`_write_boiler`), with the
  control mode not `active` by default, so nothing is written. There is no boiler read-back yet, so
  an external change to the boiler is not detected; a yield happens only while
  a yield window is open.
- The airco write path (`airco_write.py`) is off by default and has the same
  two gates: the option `airco_control_enabled` (default false) and control mode
  `active`. It sends one literal service call, `climate.set_temperature`, with
  the keys `device_id` and `temperature` (plus `hvac_mode` for a heat or cool
  intent), only when the value changed, and yields to an external change.
  Without a fresh intent for one hour it falls back to the base setpoint.
  Option: `airco_device` (device id, no default, nothing is sent without it).
  The shadow runner now calls it once per cycle (`_write_airco`), with the gate
  still false, so nothing is written. The base setpoint is a stand-in (the start
  temperature, clamped to 10..35 C) and no `check_airco` result is passed yet.
  The owner confirms the service contract and the `hvac_mode` semantics of the
  unit before any live use.

- The start gate `authorize_start` refuses beginning or continuing a battery run
  (`owner_not_automatic`) while the battery owner is anything other than
  `automatic`; stops, resets and marker releases stay allowed.

- **Dry run** (`dry_run`, default false). When on, the full control path runs but
  both coordinator send paths (`_async_send_locked` for ticks, stop and cleanup, and `_async_dispatch` for the refresh) log the closed-form list of
  service names (no entity ids), counts the steps in diagnostics
  (`control.dry_run.dry_run_commands`), leaves the last-write marker unchanged,
  skips readback and reports success. It never writes, not even stop or cleanup;
  a dispatch armed before the switch is covered by the device dead-man.
  Verified in `tests/test_dispatch_surface.py` and `tests/test_beta39_lifecycle.py`.

## 3. Shadow guarantees

- Shadow mode performs zero actuator writes: the only `service` sites that can
  change anything are the adapter and the gated EV write path, and neither sends
  in shadow mode.
- The existing guards in `tests/test_phase_four_boundaries.py`,
  `tests/test_capability_mutations.py` and `tests/test_safe_discharge_clamp.py`
  pin the set of modules that call services.

## 4. Fallback chain

LP, then the inverter's own mode (`alphaess_own`). The DP planner is gone: there
is no middle step.

- LP steering goes through the existing admission path; it may write only
  what the adapter lets through.
- The inverter's own mode needs no write from us; on failure we stop writing.
- **Trigger.** `FallbackChain` picks the native mode when the LP outcome is
  missing, `timeout`, `infeasible`, `error` or `no_solver`. A stored plan is
  reused on `idle` cycles for at most `LP_STALE_MINUTES` (30); after that the
  reason is `lp_missing`. The LP steers again only after `RECOVERY_CYCLES` (3)
  consecutive ok outcomes (reason `lp_recovering` until then). Idle cycles never
  count towards recovery.
- **Stop and cleanup.** A dispatch in progress ends through
  `plan_dispatch_stop` (enable off) first. Only when the readback confirms the
  enable helper is off does `plan_dispatch_cleanup` (resting values, PV switch
  on, marker off) follow. Two lifecycle transitions are published: `stopped`,
  then `cleanup_complete`.
- **Failed readback (degraded).** The stop is sent, the cleanup is withheld, no
  lifecycle transition is published and the ownership evidence is kept so the
  next refresh retries. The device dead-man (20/25 min) is the backstop, so a
  passive stop can leave a dispatch running for up to 25 minutes.
- **Negative prices (documented behaviour).** The chooser has no price input.
  When the LP is unavailable at a negative price the inverter runs its own
  mode, which is the supplier's mode and not price-optimised. This is current
  behaviour, not a goal.
- No flash-backed helper is written in these paths (see
  `tests/test_phase_four_boundaries.py`).
- Verified by the four-scenario table in `tests/test_dispatch_surface.py`
  (armed dispatch, failed readback, recovery, native at negative prices),
  `tests/test_beta39_lifecycle.py`, `tests/ems/planner/test_fallback.py` and
  `tests/test_ems_fallback_integration.py`.

### Extended AlphaESS dispatch: limits and protections

- **Gate.** Mode 1 (PV-only charge), the PV switch release runs only
  while the mode-1 flag (`mode1_gate`) is open. A setup that is not
  recognised, an unreadable snapshot, a missing helper entity or missing
  shadow evidence refuses, and a lost snapshot (communication loss) closes an
  open gate. Shadow evidence comes from the counter in `shadow_evidence.py`.
- **The first real action (mode 1).** With the flag open, a `pv_only_charge`
  row is armed and renewed in mode 1 with a negative power and the PV switch
  on. The send sites (`_async_send_locked`, `_async_dispatch`) pass the flag to
  `async_execute`, so closed, every mode-1 step is refused there too. Before
  every send and renewal (arm, sustain, tick) the floor guard
  (`mode1_floor_refusal`) reads `max(rounded_write_floor_percent, read-back
  cutoff)`; unreadable means refuse. At or below it a start arms nothing (the
  reserve raise covers the hold) and a running run is stopped and cleaned up.
  A read-back mismatch of the mode, the PV field or the power sign after one
  retry stops the dispatch and cleans up (`_async_stop_failed_mode1`, enable
  off first, cleanup only after the stop reads back). The cutoff setting
  entity is never written. Verified by `tests/test_mode1_live_action.py`.
- **PV off (curtail).** No PV-off command is written any more, and the LP never
  plans a curtail under `ems_lp` steering (`curtail_decision`, reason
  `no_executable_curtail_path`). `_async_pv_switch` only releases a leftover
  claim: a PV-off claim persisted as `pv_off` in the `execution` section of the
  learning store (read through `_holds_pv_off_claim`) is ended by sending PV on,
  first in the physical tick, through the same send site (no new write site). A
  restart with the claim sends PV on before any other write; the end of the
  window, a missing plan, a closed flag and every cleanup end in PV on. Verified
  by `tests/test_pv_curtail_switch.py`.
- **Modes.** Mode 2 stays the only always-executable mode; mode 1 and a mode-2
  arm with the PV switch off are gated. Neither may jump from or to discharge:
  the state passes through hold, and a change inside the dwell is reported.
- **Limits checked before a plan is executable:** battery charge and discharge
  power, SoC window, inverter AC power, export limit, and simultaneous charge
  and discharge. The commanded power is capped at the device ceiling. The
  discharge cutoff rounds up (never below the floor), the charge cutoff rounds
  down (never past the ceiling) and is refused when no ceiling is known.
- **Restore.** Window end, an execution error and a safety stop (including an
  unavailable device or helper) send the enable off first. Only after the
  readback confirms it does the cleanup run, with the PV switch on. A failed
  readback withholds the cleanup and retries.
- **Not available.** No register source was found for battery temperature or
  for charge/discharge current limits, so the integration neither reads nor
  enforces them. It relies on the inverter's own battery management for those.
- Verified by `tests/test_alphaess_extended_dispatch.py`,
  `tests/test_pv_only_charge_dispatch.py` and `tests/test_dispatch_surface.py`.
  No write site was added (`tests/test_ems_write_sites.py`).

- **Restart during a financial hold.** A stored, still valid backup reserve raise is kept to its stored end through a restart, also while the first plan round has no rows (the writer gets the live SoC only, no new target; the 12 h cap and the 0x0850 writer limits still apply). Without a SoC, during an outage or with control off, the raise ends as before. Verified by `tests/test_backup_reserve_startup_path.py`.

## 5. Privacy guards

- No household data in the repository, raw or derived; the repository is public.
- Private runs read their input from outside the repository and the twin
  output guard rejects entity-like strings and oversized output.
- Calibration and private data are never committed (lesson fd8e09e5).
- This checklist names no entity ids; a test enforces it.
- The test-only write redirect (`write_targets.py`) needs two environment markers, is never an option or stored setting, and never targets a non-simulated entity.

## 6. Release gate

A merge to `main` happens only after the director has explicitly approved it. Nothing from the program branch merges to `main` automatically.
