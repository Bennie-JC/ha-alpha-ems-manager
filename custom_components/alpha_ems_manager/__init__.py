"""The Alpha EMS Manager integration.

Source fusion, household-load learning, forecasting, a battery recommendation,
and the full control pipeline that executes it -- translation, safety gate,
command planning and authorization.

**Commands do reach the battery, under three independent gates.** This docstring
said the opposite until beta.33: it was written when the final step was genuinely
unreachable, and stayed unchanged through beta.24, which shipped the Live charge,
and beta.27, which shipped the Live export. A safety claim that has quietly become
false is worse than none, because it is exactly the sentence a reader auditing the
integration stops at.

What actually holds: nothing is sent unless the user has enabled sending commands,
the control mode is Active, and the safety gate authorises the specific action --
and every command carries a vendor dead-man that expires on its own if this
integration stops talking. See ``CONTROL_EXECUTION_AVAILABLE`` for what the
release can perform at all.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from .airco_write import restore_airco_units
from .boiler_sources import mapped_role_boiler_sources
from .boiler_write import async_send_base_setpoint
from .const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_BOILER_COMFORT_C,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_POWER_ENTITY,
    CONF_CLIMATE_CENTRAL_ON,
    CONF_CLIMATE_EXCLUDED_ROOMS,
    CONF_CONTRACT_ID,
    CONF_CONTROL_MODE,
    CONF_EV_ENERGY_CORRECTION,
    CONF_FRANK_ENTRY_ID,
    CONF_REGRET_GAP_TOLERANT_ISSUED,
    CONF_STEERING,
    CONF_SUPPLIER_ID,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DEFAULT_STEERING,
    DOMAIN,
    DOMAIN_FRANK,
    EMS_STORE_DATA_KEY,
    LAST_RELOAD_REASON_DATA_KEY,
    LEDGER_STORE_DATA_KEY,
    LEGACY_CONF_MARKER,
    LEGACY_UNTOUCHED_WEAR_DEFAULT,
    PENDING_BOILER_RELEASE_KEY,
    PENDING_RELEASE_DATA_KEY,
    PLATFORMS,
    RELOAD_TOKEN_DATA_KEY,
    RESERVE_ENFORCEMENT_ISSUE_ID,
    SERVICE_TAKE_OVER,
    STEERING_EMS_LP,
)
from .coordinator import AlphaEmsCoordinator, SourceConfig
from .ems.assets.boiler_comfort import resolve_boiler_comfort
from .ems.ev.const import CONF_EV_ENERGY_ADDED_ENTITY
from .ems.ev.detect import home_battery_counter_reason, suggest_ev_entities
from .ems.execution.room_block import (
    RoomBlockState,
    apply_climate_options,
    excluded_room_ids,
)
from .ems.execution.rooms import read_rooms
from .ems.planner.fallback import FallbackReason
from .ems.planner.restart_marker import options_hash
from .ems.tariffs.netting_period import resolve_period_start
from .ems.tariffs.registry_source import async_setup_registry_update
from .ems_bridge import entry_options
from .ems_decision_day_store import DecisionDayStore
from .ems_finance_day_store import FinanceDayStore
from .ems_flow_store import NetReturnStore
from .ems_hold_gate_comparison_store import HoldGateComparisonStore
from .ems_learning_journal_store import LearningJournalStore
from .ems_ledger_store import LedgerStore
from .ems_migration_marker_store import (
    DUPLICATE_SENSORS_MARKER,
    MigrationMarkerStore,
)
from .ems_price_store import PriceStore
from .ems_purchase_value_store import PurchaseValueStore
from .ems_reserve_write_lifetime_store import ReserveWriteLifetimeStore
from .ems_restart_marker_store import (
    RestartMarkerStore,
    async_load_reload_reason,
    async_save_reload_reason,
)
from .ems_runner import async_clear_ev_limit_on_unload
from .ems_runtime import (
    clear_deprecation_issues,
    clear_owner_issues,
    remove_retired_sensor_entries,
    restore_component_bias,
    restore_learned_battery,
    sync_deprecation_issues,
)
from .ems_runtime.boiler_plan_error import BoilerPlanErrorStore
from .ems_runtime.dashboard_sync import (
    async_run_dashboard_sync,
    async_track_language_change,
    async_track_registry_changes,
    clear_dashboard_issue,
    dashboard_store,
    drop_sync_lock,
)
from .ems_runtime.finance_backfill import async_backfill_finance_days
from .ems_runtime.health_collect import run_health
from .ems_runtime.health_notices import clear_health_issues
from .ems_runtime.missed import (
    async_repair_planned_cost,
    complete_open_finance_rows,
)
from .ems_shadow_log_store import ShadowLogStore
from .ems_store import (
    AircoWriteStore,
    BoilerWriteStore,
    EmsLearnedStore,
    EvPlanStore,
    EvWriteStore,
    OutageApprovalStore,
    PlanExecutionHoldStore,
    RoomControlStore,
)
from .ems_write_budget_shadow_store import WriteBudgetShadowStore
from .entity_cleanup import (
    disable_duplicate_sensor_entries,
    remove_retired_config_entities,
    remove_sensor_registry_entries,
)
from .history_store import ForecastHistoryStore
from .log_capture import attach_handler as attach_log_handler
from .log_capture import detach_handler as detach_log_handler
from .migration import (
    MIGRATION_BACKUP_KEY,
    apply_mapping,
    map_airco_devices,
    map_control_mode,
    map_ev_control_stage,
    map_permit_options,
    map_rooms,
    pick_climate_entity,
)
from .reload_reason import (
    REASON_ENTRY_RELOAD,
    REASON_HA_STOP,
    REASON_OPTIONS_UPDATE,
    REASON_STARTUP,
    START_WARM,
    build_record,
    changed_keys,
    valid_record,
)
from .services import async_register_services, async_unregister_services
from .storage import LearningStore
from .storage_dual_write import converge_sealed_cursor
from .storage_migration import (
    async_activate_storage,
    async_load_marker,
    async_remove_marker,
    needs_activation,
)

_LOGGER = logging.getLogger(__name__)


async def _async_activate_in_background(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: AlphaEmsCoordinator
) -> None:
    """Run the storage activation and refresh the coordinator's marker.

    Never raises into the caller: a failure is logged at warning level and the
    marker stays as saved. A cancel (unload) is passed on.
    """
    try:
        from homeassistant.loader import async_get_integration

        integration = await async_get_integration(hass, DOMAIN)
        await async_activate_storage(
            hass, entry.entry_id, str(integration.version), dt_util.utcnow()
        )
    except asyncio.CancelledError:
        raise
    except Exception as err:
        _LOGGER.warning("Storage activation failed: %s", err)
    try:
        coordinator.storage_marker = await async_load_marker(hass, entry.entry_id)
    except Exception as err:
        _LOGGER.warning("Storage marker refresh failed: %s", err)
    _converge_sealed_cursor(coordinator)


async def _flush_purchase_value(coordinator: AlphaEmsCoordinator) -> None:
    """Write the purchase-value inventory; never raises."""
    store = getattr(coordinator, "purchase_value_store", None)
    if store is None:
        return
    try:
        await store.async_flush()
    except Exception:
        _LOGGER.exception("Purchase value store could not be flushed to disk")


def _converge_sealed_cursor(coordinator: AlphaEmsCoordinator) -> None:
    """Bring the new sealed cursor up to the old one; never raises."""
    flow_store = getattr(coordinator, "net_return_store", None)
    if flow_store is None:
        return
    try:
        converge_sealed_cursor(
            learning=coordinator.store, flow_store=flow_store, coord=coordinator
        )
    except Exception as err:
        _LOGGER.warning("Sealed cursor convergence failed: %s", err)


type AlphaEmsConfigEntry = ConfigEntry[AlphaEmsCoordinator]


async def async_migrate_entry(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> bool:
    """Refuse to load a config entry written by the previous source model.

    Version 1 configured six individual Frank entities, a cumulative daily
    house-load counter and a battery capacity entity. Version 2 configures an
    instantaneous house-load power sensor, sign conventions and config-entry
    references. The two share **no** keys, and none of the v1 values can be
    mapped onto a v2 field without inventing a selection on the user's behalf.

    Returning ``False`` puts the entry into a visible migration-failed state.
    That is deliberately louder than the alternative: loading it would produce
    four healthy-looking sensors attached to no source at all, learning nothing
    and logging nothing.
    """
    if entry.version < CONFIG_ENTRY_VERSION:
        legacy = LEGACY_CONF_MARKER in entry.data
        _LOGGER.error(
            "Alpha EMS Manager config entry %s uses the version %s source "
            "model%s, which cannot be converted to the version %s model: the "
            "two share no configuration keys. Remove this entry and add the "
            "integration again to select the new sources. No other Home "
            "Assistant data is affected, but note that learning history is "
            "stored per config entry: the replacement entry starts a fresh "
            "history rather than inheriting this one",
            entry.title,
            entry.version,
            " (it still selects a cumulative daily house-load counter)"
            if legacy
            else "",
            CONFIG_ENTRY_VERSION,
        )
        return False

    # Nothing newer than the current major version is understood either.
    if entry.version != CONFIG_ENTRY_VERSION:
        return False

    # A newer minor version (a downgrade) is left exactly as it is.
    hash_before = options_hash(entry.options)
    while entry.minor_version < CONFIG_ENTRY_MINOR_VERSION:
        step = _MINOR_STEPS.get((entry.version, entry.minor_version))
        if step is None:
            return False
        step(hass, entry)
    if options_hash(entry.options) != hash_before:
        # One-shot, in memory only: the first restart arm after a migration
        # that changed the options may still honour a fresh marker (the
        # options hash differs by construction; age and profile still apply).
        hass.data.setdefault(RELOAD_TOKEN_DATA_KEY, {})[entry.entry_id] = (
            dt_util.utcnow()
        )
    return True


def _migrate_2_1_to_2_2(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Add the defaulted ``steering`` option; ``data`` and the stores are untouched."""
    options = dict(entry.options)
    options.setdefault(CONF_STEERING, DEFAULT_STEERING)
    hass.config_entries.async_update_entry(entry, options=options, minor_version=2)


def _migrate_2_2_to_2_3(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Rewrite the former default steering option to ``ems_lp``; nothing else."""
    options = dict(entry.options)
    # The only place that still names the retired value.
    if options.get(CONF_STEERING) == "legacy_dp":
        options[CONF_STEERING] = STEERING_EMS_LP
    hass.config_entries.async_update_entry(entry, options=options, minor_version=3)


#: Repairs issue shown after the FQP setup was mapped onto the own engine.
ISSUE_FQP_NO_LONGER_NEEDED = "fqp_no_longer_needed"
#: The bundled tariff-registry profile an FQP (Frank) setup maps onto.
FRANK_SUPPLIER_ID = "frank-energie"
FRANK_CONTRACT_ID = "dynamic"


def _migrate_2_3_to_2_4(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Map an FQP setup onto the own price engine and the Frank supplier profile.

    Only adds keys: a key the user already set is kept, ``frank_entry_id`` stays,
    and ``data``, unique ids and the stores are untouched. The supplier profile
    is added only for an entry that names an FQP entry and has no supplier
    chosen yet; the user confirms the terms in the options flow.
    """
    options = dict(entry.options)
    has_frank = bool(
        entry.options.get(CONF_FRANK_ENTRY_ID) or entry.data.get(CONF_FRANK_ENTRY_ID)
    )
    if has_frank and CONF_SUPPLIER_ID not in options:
        options[CONF_SUPPLIER_ID] = FRANK_SUPPLIER_ID
        options.setdefault(CONF_CONTRACT_ID, FRANK_CONTRACT_ID)
    hass.config_entries.async_update_entry(entry, options=options, minor_version=4)
    if has_frank:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ISSUE_FQP_NO_LONGER_NEEDED,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ISSUE_FQP_NO_LONGER_NEEDED,
        )


def _clear_fqp_notice(hass: HomeAssistant) -> None:
    """Drop the FQP notice once the user removed FQP or dismissed the notice."""
    issue = ir.async_get(hass).async_get_issue(DOMAIN, ISSUE_FQP_NO_LONGER_NEEDED)
    if issue is None:
        return
    if issue.dismissed_version is not None or not hass.config_entries.async_entries(
        DOMAIN_FRANK
    ):
        ir.async_delete_issue(hass, DOMAIN, ISSUE_FQP_NO_LONGER_NEEDED)


def _clear_reserve_enforcement_notice(hass: HomeAssistant) -> None:
    """Delete the stored repair issue of the retired reserve enforcement notice.

    Nothing raises that issue any more; one stored by an earlier release would
    stay in the repairs list. Deleting an absent issue is a silent no-op.
    """
    ir.async_delete_issue(hass, DOMAIN, RESERVE_ENFORCEMENT_ISSUE_ID)


def _migrate_2_4_to_2_5(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Remove the three registry entries of the retired DP-tied sensors.

    The keys are plain string literals on purpose: the constants are gone with the
    sensors. Registry unique ids are ``<entry_id>_<key>``, matched exactly, and only
    within this config entry and the sensor platform. Nothing
    else is removed: ``economic_value`` and ``battery_planned_power`` live on.
    """
    remove_sensor_registry_entries(
        hass,
        entry,
        ("battery_recommendation", "current_campaign", "last_campaign_result"),
    )
    hass.config_entries.async_update_entry(entry, minor_version=5)


def sweep_fallback_issues(hass: HomeAssistant) -> None:
    """Delete every stored ``ems_fallback_*`` repair issue.

    Raised reasons are free strings and older versions stored reasons that no
    longer exist, so the enum loop alone leaves orphans. The first refresh
    raises again what still holds.
    """
    stored = ir.async_get(hass).issues
    for domain, issue_id in list(stored):
        if domain == DOMAIN and issue_id.startswith("ems_fallback_"):
            ir.async_delete_issue(hass, DOMAIN, issue_id)


#: Options nothing reads any more; their stored values are kept, not dropped.
RETIRED_OPTIONS_KEY = "_retired_options"
_RETIRED_OPTION_KEYS = ("ev_label", "boiler_control_confirmed")


def _migrate_2_6_to_2_7(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Move the two retired option keys into ``options["_retired_options"]``.

    Only keys that are present are copied, an existing entry there is never
    overwritten and no empty container is invented. ``data`` is untouched.
    """
    options = dict(entry.options)
    present = [key for key in _RETIRED_OPTION_KEYS if key in options]
    if present:
        retired = dict(options.get(RETIRED_OPTIONS_KEY) or {})
        for key in present:
            value = options.pop(key)
            retired.setdefault(key, value)
        options[RETIRED_OPTIONS_KEY] = retired
        marker = options.get(MIGRATION_BACKUP_KEY)
        if isinstance(marker, dict):
            recorded = {item.get("key") for item in marker.get("dropped", [])}
            marker = {
                **marker,
                "dropped": [
                    *marker.get("dropped", []),
                    *(
                        {
                            "key": key,
                            "value": retired[key],
                            "target": RETIRED_OPTIONS_KEY,
                        }
                        for key in present
                        if key not in recorded
                    ),
                ],
            }
            options[MIGRATION_BACKUP_KEY] = marker
    hass.config_entries.async_update_entry(entry, options=options, minor_version=7)


def _migrate_2_5_to_2_6(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Back up what changes, apply the key mapping, then the throughput default.

    The ``migration_backup`` marker is written first and only if absent, so a
    rerun keeps the first one. ``KEY_MAPPING`` is applied next (built from
    ``config_keymap.RENAMED_KEYS``). Then the new non-zero throughput-cost default
    reaches old installs: the old default was 0.0 and the options form stores
    what it shows, so an untouched install holds exactly 0.0. That value is
    dropped and the default applies; any other stored value is a deliberate
    choice and stays. Options only: ``data``, unique ids and stores are untouched.
    """
    options, dropped = apply_mapping(dict(entry.options))
    stored = options.get(CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH)
    if (
        isinstance(stored, int | float)
        and not isinstance(stored, bool)
        and stored == 0.0
    ):
        del options[CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH]
        dropped.append(
            {
                "key": CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
                "value": stored,
                "target": None,
            }
        )
    if MIGRATION_BACKUP_KEY not in options:
        options[MIGRATION_BACKUP_KEY] = {
            "source_minor_version": entry.minor_version,
            "timestamp": dt_util.utcnow().isoformat(),
            "dropped": dropped,
        }
    hass.config_entries.async_update_entry(entry, options=options, minor_version=6)


def _migrate_2_7_to_2_8(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Fill source sensors that were never stored from discovery.

    Only keys absent from both options and data are added (never overwritten),
    and what was filled is recorded under ``migration_backup["filled"]``.
    Supplier terms and their confirmation are deliberately not touched. A
    discovery failure leaves the entry as it is; the version is bumped anyway.
    """
    options = dict(entry.options)
    filled: dict[str, str] = {}
    try:
        from .ems.discovery.classify import run_classifiers
        from .ems.discovery.reader import read_snapshot
        from .option_suggestions import suggest_source_options

        profile = run_classifiers(read_snapshot(hass))
        filled = suggest_source_options(profile, entry.options, entry.data)
    except Exception:  # discovery must never block setup
        _LOGGER.warning("Source discovery failed during migration; nothing filled")
    if filled:
        options.update(filled)
        marker = options.get(MIGRATION_BACKUP_KEY)
        marker = (
            dict(marker)
            if isinstance(marker, dict)
            else {
                "source_minor_version": entry.minor_version,
                "timestamp": dt_util.utcnow().isoformat(),
                "dropped": [],
            }
        )
        marker["filled"] = {**marker.get("filled", {}), **filled}
        options[MIGRATION_BACKUP_KEY] = marker
    hass.config_entries.async_update_entry(entry, options=options, minor_version=8)


#: Sensor keys removed from the registry by the 2.8 -> 2.9 step (plain strings:
#: the constants of removed features are gone). Filled by the issues that retire
#: a sensor.
_RETIRED_SENSOR_KEYS_2_9: tuple[str, ...] = ("dynamic_battery_reserve",)
#: Option keys dropped by the 2.8 -> 2.9 step and recorded in
#: ``migration_backup["dropped"]`` (no notice; not the ``_RETIRED_OPTION_KEYS``
#: mechanism of 2.6 -> 2.7).
_RETIRED_OPTION_KEYS_2_9: tuple[str, ...] = (
    "emergency_has_backup",
    "emergency_backup_max_kw",
    "outage_detect_ups_bypass",
)


def _device_climate_resolver(hass: HomeAssistant) -> Callable[[str], str | None]:
    """Return a resolver from a device id to a climate entity id (registry)."""
    registry = er.async_get(hass)

    def resolve(device_id: str) -> str | None:
        entries = er.async_entries_for_device(
            registry, device_id, include_disabled_entities=True
        )
        return pick_climate_entity(
            device_id, [(e.entity_id, e.disabled_by is not None) for e in entries]
        )

    return resolve


def _migrate_2_8_to_2_9(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Add an empty ``value_origin`` and apply the retirement tables.

    ``value_origin`` is add-only; an existing one is kept. Option keys in
    ``_RETIRED_OPTION_KEYS_2_9`` are dropped and recorded once in the
    ``migration_backup`` marker (an existing marker is never rewritten except for
    appending keys not yet recorded). Registry entries of
    ``_RETIRED_SENSOR_KEYS_2_9`` are removed after the update.
    """
    options = dict(entry.options)
    options.setdefault("value_origin", {})
    options = map_permit_options(options)
    options = map_ev_control_stage(options)
    options = map_airco_devices(options)
    options = map_rooms(options, _device_climate_resolver(hass))
    present = [key for key in _RETIRED_OPTION_KEYS_2_9 if key in options]
    if present:
        dropped = [
            {"key": key, "value": options.pop(key), "target": None} for key in present
        ]
        marker = options.get(MIGRATION_BACKUP_KEY)
        if isinstance(marker, dict):
            recorded = {item.get("key") for item in marker.get("dropped", [])}
            marker = {
                **marker,
                "dropped": [
                    *marker.get("dropped", []),
                    *(item for item in dropped if item["key"] not in recorded),
                ],
            }
        else:
            marker = {
                "source_minor_version": entry.minor_version,
                "timestamp": dt_util.utcnow().isoformat(),
                "dropped": dropped,
            }
        options[MIGRATION_BACKUP_KEY] = marker
    hass.config_entries.async_update_entry(entry, options=options, minor_version=9)
    remove_sensor_registry_entries(hass, entry, _RETIRED_SENSOR_KEYS_2_9)


def _migrate_2_9_to_2_10(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Drop the old untouched wear default; wear is derived from the purchase now.

    Every untouched install stored the old form default exactly. That value is
    removed and recorded in ``migration_backup``; any other stored value is a
    deliberate override and stays. Options only; a rerun changes nothing.
    """
    options = dict(entry.options)
    stored = options.get(CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH)
    if (
        isinstance(stored, int | float)
        and not isinstance(stored, bool)
        and stored == LEGACY_UNTOUCHED_WEAR_DEFAULT
    ):
        del options[CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH]
        item = {
            "key": CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
            "value": stored,
            "target": None,
        }
        marker = options.get(MIGRATION_BACKUP_KEY)
        if isinstance(marker, dict):
            recorded = marker.get("dropped")
            options[MIGRATION_BACKUP_KEY] = {
                **marker,
                "dropped": [*(recorded if isinstance(recorded, list) else []), item],
            }
        else:
            options[MIGRATION_BACKUP_KEY] = {
                "source_minor_version": entry.minor_version,
                "timestamp": dt_util.utcnow().isoformat(),
                "dropped": [item],
            }
    hass.config_entries.async_update_entry(entry, options=options, minor_version=10)


def _migrate_2_10_to_2_11(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Copy the boiler role pair into the boiler sensor options.

    Only when exactly one device has role ``boiler`` and a power entity is
    mapped for it; ``setdefault`` only, nothing is deleted or guessed.
    """
    options = dict(entry.options)
    energy, power = mapped_role_boiler_sources(options)
    if energy is not None and power is not None:
        options.setdefault(CONF_BOILER_ENERGY_ENTITY, energy)
        options.setdefault(CONF_BOILER_POWER_ENTITY, power)
    hass.config_entries.async_update_entry(entry, options=options, minor_version=11)


def _migrate_2_11_to_2_12(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Store ``ev_control_stage`` explicitly as shadow when it is absent.

    An existing value is kept; no option key is dropped.
    """
    options = map_ev_control_stage(dict(entry.options))
    hass.config_entries.async_update_entry(entry, options=options, minor_version=12)


_RETIRED_OPTION_KEYS_2_13 = ("control_horizon_minutes",)


def _migrate_2_12_to_2_13(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Move the unread ``control_horizon_minutes`` into ``_retired_options``.

    Same rules as the 2.6 step: only a present key moves, an existing entry in
    ``_retired_options`` wins and no empty container is invented.
    """
    options = dict(entry.options)
    present = [key for key in _RETIRED_OPTION_KEYS_2_13 if key in options]
    if present:
        retired = dict(options.get(RETIRED_OPTIONS_KEY) or {})
        for key in present:
            retired.setdefault(key, options.pop(key))
        options[RETIRED_OPTIONS_KEY] = retired
    hass.config_entries.async_update_entry(entry, options=options, minor_version=13)


def _migrate_2_13_to_2_14(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Drop the stored ``own_price_source_enabled``: the own price service is always on.

    Removes the key from options and data; idempotent (an absent key is a no-op).
    """
    options = dict(entry.options)
    data = dict(entry.data)
    options.pop("own_price_source_enabled", None)
    data.pop("own_price_source_enabled", None)
    hass.config_entries.async_update_entry(
        entry, data=data, options=options, minor_version=14
    )


def _migrate_2_14_to_2_15(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Derive a ``rooms`` option from ``airco_devices`` for entries that skipped 2.9.

    Reuses the idempotent ``map_rooms``: an existing ``rooms`` option is kept, an
    entry without airco units gets no ``rooms`` key. Writes options only.
    """
    options = map_rooms(dict(entry.options), _device_climate_resolver(hass))
    hass.config_entries.async_update_entry(entry, options=options, minor_version=15)


def _charger_session_energy(hass: HomeAssistant) -> str | None:
    """Return an Easee session-energy sensor id, or None (never invented)."""
    registry = er.async_get(hass)
    states = []
    for state in hass.states.async_all("sensor"):
        reg = registry.async_get(state.entity_id)
        if reg is not None and str(reg.platform).lower() == "easee":
            states.append(state)
    tokens = ("sessie_energie", "session_energy", "energy_session")
    states = [s for s in states if any(t in s.entity_id.lower() for t in tokens)]
    found = suggest_ev_entities(states).get(CONF_EV_ENERGY_ADDED_ENTITY)
    if found and home_battery_counter_reason(found) is None:
        return found
    return None


def _migrate_2_15_to_2_16(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Drop the retired ``ev_charge_limit`` and fix a battery-counter EV energy.

    ``ev_target_soc`` stays: it is only the fallback target. A stored
    ``ev_energy_added_entity`` that is a home-battery counter is remapped to an
    Easee session-energy sensor when one exists, else cleared; the correction
    is recorded under ``ev_energy_correction`` (diagnostics only). A correct
    entity is untouched. Writes options only.
    """
    options = dict(entry.options)
    options.pop("ev_charge_limit", None)
    wrong = options.get(CONF_EV_ENERGY_ADDED_ENTITY)
    if isinstance(wrong, str) and wrong:
        reg = er.async_get(hass).async_get(wrong)
        reason = home_battery_counter_reason(
            wrong, reg.platform if reg is not None else None
        )
        if reason is not None:
            replacement = _charger_session_energy(hass)
            if replacement is not None:
                options[CONF_EV_ENERGY_ADDED_ENTITY] = replacement
            else:
                options.pop(CONF_EV_ENERGY_ADDED_ENTITY, None)
            options[CONF_EV_ENERGY_CORRECTION] = {
                "entity": wrong,
                "action": "remapped" if replacement else "cleared",
                "replacement": replacement,
                "reason": reason,
            }
    hass.config_entries.async_update_entry(entry, options=options, minor_version=16)


def _migrate_2_16_to_2_17(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Add ``inverter_ac_max_kw`` (10.0) and ``inverter_model`` when missing.

    A stored value is kept; data and every other option stay untouched.
    """
    options = dict(entry.options)
    options.setdefault("inverter_ac_max_kw", 10.0)
    options.setdefault("inverter_model", "SMILE-G3-T10")
    hass.config_entries.async_update_entry(entry, options=options, minor_version=17)


def _migrate_2_17_to_2_18(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Add ``boiler_comfort_c`` (derived default) when missing.

    The value is the midpoint of the configured boiler band, also for an entry
    without a boiler (the default band applies). A stored value is kept; data
    and every other option stay untouched. Shadow: no consumer reads it yet.
    """
    options = dict(entry.options)
    options.setdefault(CONF_BOILER_COMFORT_C, resolve_boiler_comfort(options).comfort_c)
    hass.config_entries.async_update_entry(entry, options=options, minor_version=18)


#: Table-driven minor steps keyed by (major, minor) they migrate *from*.
_MINOR_STEPS = {
    (2, 1): _migrate_2_1_to_2_2,
    (2, 2): _migrate_2_2_to_2_3,
    (2, 3): _migrate_2_3_to_2_4,
    (2, 4): _migrate_2_4_to_2_5,
    (2, 5): _migrate_2_5_to_2_6,
    (2, 6): _migrate_2_6_to_2_7,
    (2, 7): _migrate_2_7_to_2_8,
    (2, 8): _migrate_2_8_to_2_9,
    (2, 9): _migrate_2_9_to_2_10,
    (2, 10): _migrate_2_10_to_2_11,
    (2, 11): _migrate_2_11_to_2_12,
    (2, 12): _migrate_2_12_to_2_13,
    (2, 13): _migrate_2_13_to_2_14,
    (2, 14): _migrate_2_14_to_2_15,
    (2, 15): _migrate_2_15_to_2_16,
    (2, 16): _migrate_2_16_to_2_17,
    (2, 17): _migrate_2_17_to_2_18,
}


async def _async_disable_duplicate_sensors(
    hass: HomeAssistant, entry: AlphaEmsConfigEntry
) -> None:
    """One-off: disable the duplicate sensors' registry entries (#5314).

    Runs before the sensor platform loads, once per entry; the marker keeps a
    sensor the user re-enabled afterwards enabled.
    """
    from .sensor import DUPLICATE_SENSOR_KEYS

    store = MigrationMarkerStore(hass, entry.entry_id)
    if await store.async_is_done(DUPLICATE_SENSORS_MARKER):
        return
    disable_duplicate_sensor_entries(hass, entry, DUPLICATE_SENSOR_KEYS)
    await store.async_mark_done(DUPLICATE_SENSORS_MARKER)


def _migrate_climate_options(
    hass: HomeAssistant, entry: AlphaEmsConfigEntry, state: RoomBlockState
) -> None:
    """Copy the stored climate switches into the options that lack them.

    Only absent keys are written, in one update, and only when a key is
    missing, so a second setup is a no-op. The update listener is registered
    at the end of setup, so this write triggers no reload. The store and the
    other options are left untouched.
    """
    missing: dict[str, Any] = {}
    if CONF_CLIMATE_CENTRAL_ON not in entry.options:
        missing[CONF_CLIMATE_CENTRAL_ON] = state.central_on
    if CONF_CLIMATE_EXCLUDED_ROOMS not in entry.options:
        missing[CONF_CLIMATE_EXCLUDED_ROOMS] = excluded_room_ids(
            state, [room.id for room in read_rooms(entry.options)]
        )
    if missing:
        hass.config_entries.async_update_entry(
            entry, options={**entry.options, **missing}
        )


async def async_setup_entry(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> bool:
    """Set up one Alpha EMS Manager instance."""
    _clear_fqp_notice(hass)
    _clear_reserve_enforcement_notice(hass)
    # A reload must not leave a pending release behind.
    hass.data.get(PENDING_RELEASE_DATA_KEY, {}).pop(entry.entry_id, None)
    # A reload never writes: drop the parked boiler release of this entry.
    hass.data.get(PENDING_BOILER_RELEASE_KEY, {}).pop(entry.entry_id, None)
    attach_log_handler()
    config = SourceConfig.from_entry(entry)

    # Nothing downstream can learn without this, and an integration that loads
    # cleanly while quietly measuring nothing is the worst possible failure.
    if not config.house_load_entity:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="house_load_source_missing",
        )

    coordinator = AlphaEmsCoordinator(hass, entry)
    await coordinator.async_prepare()
    # Read-only: the marker is loaded before the first refresh, never written.
    coordinator.storage_marker = await async_load_marker(hass, entry.entry_id)
    coordinator.last_reload_reason = await _consume_reload_reason(hass, entry)
    # Activation runs after setup returns; setup never waits for it. A rolled
    # back, refused, complete or verified marker is left alone, so a restart
    # never undoes a rollback. Unload cancels the task.
    if needs_activation(coordinator.storage_marker):
        entry.async_create_background_task(
            hass,
            _async_activate_in_background(hass, entry, coordinator),
            name=f"{DOMAIN}_storage_activation_{entry.entry_id}",
        )
    entry.runtime_data = coordinator

    # The learned state is loaded before the first refresh so nothing that runs
    # during it can see an unloaded state. A missing or corrupt file yields an
    # empty state and leaves the stored file untouched (read-only store).
    ems_store = EmsLearnedStore(hass, entry.entry_id)
    coordinator.ems_learned = await ems_store.async_load()
    coordinator.ems_store = ems_store
    restore_learned_battery(coordinator)
    restore_component_bias(coordinator)
    hass.data.setdefault(EMS_STORE_DATA_KEY, {})[entry.entry_id] = ems_store

    # The last written EV charger limit is restored (never written) so an off
    # intent can still clear a limit written before the restart.
    # The owner's outage simulation approval (loaded only; just the options
    # form saves it). It feeds the validation gate of automatic control.
    outage_approval_store = OutageApprovalStore(hass, entry.entry_id)
    coordinator.outage_approval_store = outage_approval_store
    coordinator.outage_approval = await outage_approval_store.async_load()

    ev_write_store = EvWriteStore(hass, entry.entry_id)
    coordinator.ev_write_store = ev_write_store
    coordinator.ems_shadow.ev_write.restore(
        await ev_write_store.async_load(), dt_util.utcnow()
    )

    # Flagged hold-leak quarters survive a restart (record-only evidence).
    hold_store = PlanExecutionHoldStore(hass, entry.entry_id)
    coordinator.plan_execution_hold_store = hold_store
    coordinator.ems_shadow.plan_execution.restore_leaks(await hold_store.async_load())
    coordinator.ems_shadow.plan_execution.on_leak_added = (
        coordinator.schedule_hold_leak_save
    )

    # The EV side plan is only loaded here; restore_ev_plan keeps the dict.
    ev_plan_store = EvPlanStore(hass, entry.entry_id)
    coordinator.ev_plan_store = ev_plan_store
    coordinator.ems_shadow.restore_ev_plan(await ev_plan_store.async_load())

    # The last written boiler and airco setpoints are restored the same way
    # (never written) so a restart can still clear them.
    boiler_write_store = BoilerWriteStore(hass, entry.entry_id)
    coordinator.boiler_write_store = boiler_write_store
    coordinator.ems_shadow.boiler_write.restore(
        await boiler_write_store.async_load(), dt_util.utcnow()
    )
    airco_write_store = AircoWriteStore(hass, entry.entry_id)
    coordinator.airco_write_store = airco_write_store
    airco_saved = await airco_write_store.async_load()
    coordinator.ems_shadow.airco_write.restore(airco_saved, dt_util.utcnow())
    restore_airco_units(
        coordinator.ems_shadow.airco_units, airco_saved, dt_util.utcnow()
    )
    # Manual room blocks are restored only; the EMS never lifts them.
    room_control_store = RoomControlStore(hass, entry.entry_id)
    coordinator.room_control_store = room_control_store
    stored_room_state = await room_control_store.async_load()
    _migrate_climate_options(hass, entry, stored_room_state)
    coordinator.room_block_state = apply_climate_options(
        stored_room_state,
        entry.options,
        [room.id for room in read_rooms(entry.options)],
    )

    # The weekly shadow ledger has its own file; a missing or unreadable file
    # starts an empty ledger.
    ledger = LedgerStore(hass, entry.entry_id)
    await ledger.async_load()
    ledger.period_start = resolve_period_start(
        coordinator.config.netting_period_start_month,
        coordinator.config.netting_period_start_day,
    )[:2]
    coordinator.ledger = ledger
    hass.data.setdefault(LEDGER_STORE_DATA_KEY, {})[entry.entry_id] = ledger

    # The realized-flow accumulator keeps its totals across restarts.
    net_return_store = NetReturnStore(hass, entry.entry_id)
    await net_return_store.async_load()
    coordinator.net_return_store = net_return_store
    finance_day_store = FinanceDayStore(hass, entry.entry_id)
    await finance_day_store.async_load()
    coordinator.finance_day_store = finance_day_store
    # One-time, read only reconstruction of past days; background, never blocks
    # setup (the store exists only here, after the coordinator's own prepare).
    entry.async_create_background_task(
        hass, async_backfill_finance_days(coordinator), "alpha_ems_finance_backfill"
    )
    shadow_log_store = ShadowLogStore(hass, entry.entry_id)
    await shadow_log_store.async_load()
    coordinator.shadow_log_store = shadow_log_store
    decision_day_store = DecisionDayStore(hass, entry.entry_id)
    await decision_day_store.async_load()
    coordinator.decision_day_store = decision_day_store
    learning_journal_store = LearningJournalStore(hass, entry.entry_id)
    await learning_journal_store.async_load()
    coordinator.learning_journal_store = learning_journal_store
    hold_gate_store = HoldGateComparisonStore(hass, entry.entry_id)
    await hold_gate_store.async_load()
    coordinator.hold_gate_comparison_store = hold_gate_store
    write_budget_shadow_store = WriteBudgetShadowStore(hass, entry.entry_id)
    await write_budget_shadow_store.async_load()
    coordinator.write_budget_shadow_store = write_budget_shadow_store
    reserve_lifetime_store = ReserveWriteLifetimeStore(hass, entry.entry_id)
    await reserve_lifetime_store.async_load()
    # One-time seed: the ledger (writes_total) counted before this store existed.
    reserve_lifetime_store.seed(
        coordinator.backup_reserve.ledger_total,
        dt_util.now().date().isoformat(),
    )
    coordinator.reserve_write_lifetime_store = reserve_lifetime_store
    coordinator.backup_reserve.lifetime_store = reserve_lifetime_store
    plan_error_store = BoilerPlanErrorStore(hass, entry.entry_id)
    await plan_error_store.async_load()
    coordinator.boiler_plan_error_store = plan_error_store
    purchase_value_store = PurchaseValueStore(hass, entry.entry_id)
    await purchase_value_store.async_load()
    coordinator.purchase_value_store = purchase_value_store
    coordinator.restore_cycle_state()
    complete_open_finance_rows(coordinator)
    if entry_options(coordinator).get(CONF_REGRET_GAP_TOLERANT_ISSUED) is True:
        # Report-only repair of recent planned costs; never awaited by setup.
        hass.async_create_task(
            async_repair_planned_cost(coordinator, dt_util.get_default_time_zone())
        )
    try:
        from homeassistant.loader import async_get_integration

        coordinator.integration_version = str(
            (await async_get_integration(hass, DOMAIN)).version
        )
    except Exception as err:
        _LOGGER.debug("Integration version unavailable for finance rows: %s", err)
    if not needs_activation(coordinator.storage_marker):
        _converge_sealed_cursor(coordinator)

    # Fallback notices are kept in memory only, so one raised before a restart or
    # reload would never be cleared. The first refresh raises again what holds.
    for reason in FallbackReason:
        ir.async_delete_issue(hass, DOMAIN, f"ems_fallback_{reason.value}")

    from .ems_runtime.registry_notice import async_load_registry, async_prime_registry
    from .ems_runtime.tariff_auto_confirm import async_auto_confirm
    from .ems_runtime.tariff_notice import remove_retired_tariff_issues

    await async_prime_registry(hass, entry.entry_id)
    await async_auto_confirm(hass, entry, await async_load_registry(hass))
    sweep_fallback_issues(hass)
    remove_retired_tariff_issues(hass)
    # The detected profile feeds diagnostics; a discovery failure gives an empty one.
    from .setup_profile import async_discovery_snapshot_profile

    coordinator.installation_profile = await async_discovery_snapshot_profile(hass)
    from .ems_runtime.device_functions import async_apply_device_functions

    await async_apply_device_functions(hass, entry)
    # Restore the stored mode before the first refresh, so a restart does not run
    # one refresh in ``off`` (which tears down the EMS's own run). A plain
    # assignment: ``set_control_mode`` would write the option and reload the entry.
    coordinator.control_mode = map_control_mode(entry.options)[CONF_CONTROL_MODE]
    await coordinator.async_config_entry_first_refresh()
    # Also covers an options change: the update listener reloads the entry.
    run_health(coordinator)

    await _async_disable_duplicate_sensors(hass, entry)
    # The climate switches and the EV departure time are options now: drop their
    # registry entries before the platforms are set up.
    remove_retired_config_entities(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await remove_retired_sensor_entries(hass, entry.entry_id)
    sync_deprecation_issues(hass, entry.entry_id)

    # Listeners and timers are registered after the platforms exist, and every
    # one of them is unregistered by async_on_unload on reload. Nothing is
    # tracked in a module-level structure, so two instances never interfere and
    # a reload cannot leave a duplicate behind.
    coordinator.async_start()

    unsub_stop: CALLBACK_TYPE | None = None

    async def _flush_on_stop(_event: Event) -> None:
        """Persist learning data when Home Assistant shuts down."""
        nonlocal unsub_stop
        unsub_stop = None  # the bus removed this one-time listener itself
        await async_save_reload_reason(
            hass,
            entry.entry_id,
            build_record(REASON_HA_STOP, dt_util.utcnow()),
        )
        await coordinator.async_shutdown_store()
        await _flush_purchase_value(coordinator)

    unsub_stop = hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _flush_on_stop)

    @callback
    def _unsub_stop_if_pending() -> None:
        if unsub_stop is not None:
            unsub_stop()

    entry.async_on_unload(_unsub_stop_if_pending)
    entry.async_on_unload(async_setup_registry_update(hass, entry))
    # The dashboard needs Lovelace, which can come up after this entry on a
    # cold start: sync now, and once more when Home Assistant has started.
    entry.async_create_background_task(
        hass,
        async_run_dashboard_sync(hass, entry),
        name=f"{DOMAIN}_dashboard_sync_{entry.entry_id}",
    )
    if not hass.is_running:
        unsub_started: CALLBACK_TYPE | None = None

        async def _sync_dashboard_when_started(_event: Event) -> None:
            # A listen_once listener is removed by the bus when it fires; the
            # unload must not call its stale handle again.
            nonlocal unsub_started
            unsub_started = None
            await async_run_dashboard_sync(hass, entry)

        unsub_started = hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STARTED, _sync_dashboard_when_started
        )

        @callback
        def _unsub_started_if_pending() -> None:
            if unsub_started is not None:
                unsub_started()

        entry.async_on_unload(_unsub_started_if_pending)
    entry.async_on_unload(async_track_language_change(hass, entry))
    entry.async_on_unload(async_track_registry_changes(hass, entry))
    entry.async_on_unload(
        entry.add_update_listener(
            _reload_unless_mode_only(dict(entry.options), dict(entry.data))
        )
    )
    if not hass.services.has_service(DOMAIN, SERVICE_TAKE_OVER):
        async_register_services(hass)
    return True


def _record_unload_reason(
    hass: HomeAssistant, entry: AlphaEmsConfigEntry
) -> dict[str, Any] | None:
    """Keep a pending record, else name the unload; never breaks the unload."""
    try:
        pending = hass.data.setdefault(LAST_RELOAD_REASON_DATA_KEY, {})
        record = valid_record(pending.get(entry.entry_id))
        if record is None:
            reason = REASON_HA_STOP if hass.is_stopping else REASON_ENTRY_RELOAD
            record = build_record(reason, dt_util.utcnow())
            pending[entry.entry_id] = record
        return record
    except Exception:
        _LOGGER.debug("unload reason not recorded", exc_info=True)
        return None


async def _consume_reload_reason(
    hass: HomeAssistant, entry: AlphaEmsConfigEntry
) -> dict[str, Any]:
    """Pop the pending unload record, else the persisted one (cold).

    The persisted record is cleared once read, so a later crash restart is not
    blamed on an old stop. Nothing valid means a cold ``startup``.
    """
    now = dt_util.utcnow()
    try:
        pending = hass.data.get(LAST_RELOAD_REASON_DATA_KEY)
        raw = pending.pop(entry.entry_id, None) if isinstance(pending, dict) else None
        record = valid_record(raw)
        if record is not None:
            await async_save_reload_reason(hass, entry.entry_id, None)
            return build_record(
                record["reason"], now, record["changed_keys"], START_WARM
            )
    except Exception:
        _LOGGER.debug("reload reason unreadable", exc_info=True)
    persisted = await async_load_reload_reason(hass, entry.entry_id)
    if persisted is not None:
        await async_save_reload_reason(hass, entry.entry_id, None)
        return build_record(persisted["reason"], now, persisted["changed_keys"])
    return build_record(REASON_STARTUP, now)


async def async_unload_entry(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> bool:
    """Tear down one Alpha EMS Manager instance."""
    coordinator = entry.runtime_data
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        # A normal unload (stop, reload, upgrade) keeps a financially raised
        # backup reserve; only a disabled entry returns it to the emergency
        # level. Both run before the coordinator shuts down (best effort).
        kept = False
        if entry.disabled_by is not None:
            await coordinator.async_release_financial_reserve()
            await coordinator.async_release_boiler_setpoint()
        else:
            kept = await coordinator.async_keep_financial_reserve() is True
            # In memory only: a removal of this entry sends the base setpoint.
            boiler_record = coordinator.ems_shadow.boiler_release_record(
                coordinator, dt_util.now()
            )
            if boiler_record is not None:
                hass.data.setdefault(PENDING_BOILER_RELEASE_KEY, {})[entry.entry_id] = (
                    boiler_record
                )
        # Best effort and bounded: clear the Easee limit the EMS last wrote.
        await async_clear_ev_limit_on_unload(coordinator)
        # Cheap insurance. Recent cores register this themselves, but on the
        # declared minimum a refresh debounced by the quarter-hour tick
        # could otherwise fire after teardown and run against a dead entry.
        await coordinator.async_shutdown()
        clear_owner_issues(hass, entry.entry_id)
        clear_health_issues(hass, entry.entry_id)
        clear_dashboard_issue(hass, entry.entry_id)
        clear_deprecation_issues(hass, entry.entry_id)
        from .ems_runtime.registry_notice import clear_price_supplier_issue

        clear_price_supplier_issue(hass, entry.entry_id)
        from .ems_runtime.device_functions import clear_device_function_issues

        clear_device_function_issues(hass, entry.entry_id)
        # Flush before the entry goes away so a reload resumes from the last
        # finalised interval rather than from the last debounced write.
        await coordinator.async_shutdown_store()
        if kept:
            # In memory only: a removal of this entry releases the raise.
            hass.data.setdefault(PENDING_RELEASE_DATA_KEY, {})[entry.entry_id] = (
                coordinator
            )
        ems_store = hass.data.get(EMS_STORE_DATA_KEY, {}).pop(entry.entry_id, None)
        if ems_store is not None:
            await ems_store.async_flush()
        ledger = hass.data.get(LEDGER_STORE_DATA_KEY, {}).pop(entry.entry_id, None)
        if ledger is not None:
            await ledger.async_flush()
        flow_store = getattr(coordinator, "net_return_store", None)
        if flow_store is not None:
            await flow_store.async_flush()
        await _flush_purchase_value(coordinator)
        lifetime_store = getattr(coordinator, "reserve_write_lifetime_store", None)
        if lifetime_store is not None:
            try:
                await lifetime_store.async_flush()
            except Exception:
                _LOGGER.exception("Reserve write lifetime store could not be flushed")
        # In-memory only: lets the next setup of this entry tell an in-process
        # reload from a boot (a process restart loses it, so a boot stays cold).
        hass.data.setdefault(RELOAD_TOKEN_DATA_KEY, {})[entry.entry_id] = (
            dt_util.utcnow()
        )
        unload_record = _record_unload_reason(hass, entry)
        if unload_record is not None:
            # Persisted too, so a full HA restart can still name the cause.
            await async_save_reload_reason(hass, entry.entry_id, unload_record)
        price_store = getattr(coordinator, "price_store", None)
        if price_store is not None:
            await price_store.async_flush()
        # The services are shared by every entry: drop them only with the last.
        others = [
            e
            for e in hass.config_entries.async_loaded_entries(DOMAIN)
            if e.entry_id != entry.entry_id
        ]
        if not others:
            async_unregister_services(hass)
            detach_log_handler()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Delete the stored history belonging to a removed entry.

    Every store key is scoped to the entry id, so without this each removed
    entry leaves documents behind in ``.storage`` that nothing can ever reach
    again -- up to a year of quarter-hour history plus a year of forecast
    evidence per orphan. A removal is an explicit instruction to forget this
    instance, so all of it goes.

    The forecast history is partitioned by month, so it must be loaded before it
    is removed: the index is what names the partitions, and without reading it
    first every month file but the current one would survive.
    """
    pending = hass.data.get(PENDING_RELEASE_DATA_KEY, {}).pop(entry.entry_id, None)
    if pending is not None:
        # Before any store removal; best effort, never raises.
        await pending.async_release_financial_reserve(path="released_on_remove")
    boiler = hass.data.get(PENDING_BOILER_RELEASE_KEY, {}).pop(entry.entry_id, None)
    if boiler is not None and boiler.get("permitted") is True:
        # Best effort and bounded; never raises.
        await async_send_base_setpoint(hass, boiler["entity"], boiler["base_c"])
    _clear_fqp_notice(hass)
    await LearningStore(hass, entry.entry_id).async_remove()
    await EmsLearnedStore(hass, entry.entry_id).async_remove()
    await EvWriteStore(hass, entry.entry_id).async_remove()
    await PlanExecutionHoldStore(hass, entry.entry_id).async_remove()
    await EvPlanStore(hass, entry.entry_id).async_remove()
    await OutageApprovalStore(hass, entry.entry_id).async_remove()
    await BoilerWriteStore(hass, entry.entry_id).async_remove()
    await AircoWriteStore(hass, entry.entry_id).async_remove()
    await RoomControlStore(hass, entry.entry_id).async_remove()
    # A fresh instance: unload already popped the live one from ``hass.data``.
    await LedgerStore(hass, entry.entry_id).async_remove()
    await NetReturnStore(hass, entry.entry_id).async_remove()
    await FinanceDayStore(hass, entry.entry_id).async_remove()
    await ShadowLogStore(hass, entry.entry_id).async_remove()
    await DecisionDayStore(hass, entry.entry_id).async_remove()
    await LearningJournalStore(hass, entry.entry_id).async_remove()
    await PurchaseValueStore(hass, entry.entry_id).async_remove()
    await PriceStore(hass, entry.entry_id).async_remove()
    await HoldGateComparisonStore(hass, entry.entry_id).async_remove()
    await WriteBudgetShadowStore(hass, entry.entry_id).async_remove()
    await ReserveWriteLifetimeStore(hass, entry.entry_id).async_remove()
    await BoilerPlanErrorStore(hass, entry.entry_id).async_remove()
    # Unload persists the unload reason here, so removal must delete it too.
    await RestartMarkerStore(hass, entry.entry_id).async_remove()
    await MigrationMarkerStore(hass, entry.entry_id).async_remove()
    # Only our record of the dashboard; the dashboard itself stays (it is the
    # user's).
    await dashboard_store(hass, entry.entry_id).async_remove()
    await async_remove_marker(hass, entry.entry_id)
    drop_sync_lock(entry.entry_id)

    history = ForecastHistoryStore(hass, entry.entry_id)
    await history.async_load()
    await history.async_remove()


_LIVE_OPTION_KEYS = (
    CONF_CONTROL_MODE,
    CONF_CLIMATE_CENTRAL_ON,
    CONF_CLIMATE_EXCLUDED_ROOMS,
    # Provenance record only: it changes together with the key it stamps.
    "value_origin",
)


def _without_live_keys(options: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``options`` without the keys that are applied in place."""
    return {k: v for k, v in options.items() if k not in _LIVE_OPTION_KEYS}


def _reload_unless_mode_only(
    initial: Mapping[str, Any], initial_data: Mapping[str, Any] | None = None
):
    """Return an update listener that skips a reload for a live-key change.

    ``control_mode`` and the two climate options are applied in place by their
    writers, so reloading the entry would only drop state. Any
    other change reloads, including a change of the entry data (a reconfigure).
    """
    seen = (_without_live_keys(initial), dict(initial_data or {}))

    async def _listener(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
        nonlocal seen
        current = (_without_live_keys(entry.options), dict(entry.data))
        if current == seen:
            return
        keys = changed_keys(seen, current)
        seen = current
        try:
            hass.data.setdefault(LAST_RELOAD_REASON_DATA_KEY, {})[entry.entry_id] = (
                build_record(REASON_OPTIONS_UPDATE, dt_util.utcnow(), keys)
            )
        except Exception:
            _LOGGER.debug("options update reason not recorded", exc_info=True)
        await async_reload_entry(hass, entry)

    return _listener


async def async_reload_entry(hass: HomeAssistant, entry: AlphaEmsConfigEntry) -> None:
    """Reload the entry after an options change."""
    await hass.config_entries.async_reload(entry.entry_id)
