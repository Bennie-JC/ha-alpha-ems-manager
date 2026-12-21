"""Install and update the managed "Alpha EMS" dashboard.

The dashboard is created once in Home Assistant's own Lovelace dashboards
(storage mode, url path ``alpha-ems``). The hash, integration version and title
language of the config we last wrote are kept in a Store. A later version, or a
change of Home Assistant's language, regenerates the dashboard only while the
live config still hashes to the stored value; an edited dashboard is never
overwritten; that state is reported in diagnostics (no repair issue is raised).
No other dashboard is ever read or written.

Lovelace internals are not a stable API, so everything that touches them sits
behind :class:`DashboardBackend`; when it is unavailable the sync logs and skips.
The dashboard itself is deliberately left in place on unload and removal: it
belongs to the user's Home Assistant.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from homeassistant.const import (
    EVENT_CORE_CONFIG_UPDATE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from ..const import DOMAIN
from ..dashboard import (
    DashboardAction,
    InstallationProfile,
    build_dashboard,
    config_hash,
    decide_dashboard_action,
    registry_resolver,
)
from ..dashboard.profile_stub import DeviceView
from ..dashboard.titles import DEFAULT_LANGUAGE, normalize_language
from ..ems.forecast.device_roles import has_deferrable_device
from .device_functions import (
    async_apply_device_functions,
    device_function_results,
)

_LOGGER = logging.getLogger(__name__)

Resolver = Callable[[str], str | None]

DASHBOARD_URL_PATH = "alpha-ems"
DASHBOARD_TITLE = "Alpha EMS"
DASHBOARD_ICON = "mdi:lightning-bolt"
DASHBOARD_STORAGE_VERSION = 1
DASHBOARD_STORAGE_KEY = f"{DOMAIN}.dashboard.{{entry_id}}"
DASHBOARD_BACKUP_STORAGE_KEY = f"{DOMAIN}.dashboard_backup.{{entry_id}}"
ISSUE_TRANSLATION_KEY = "dashboard_modified"


class DashboardUnavailable(Exception):
    """The Lovelace dashboards cannot be reached on this Home Assistant."""


class DashboardBackend(Protocol):
    """The only Lovelace surface used; always for ``DASHBOARD_URL_PATH``."""

    async def async_load(self) -> dict[str, Any] | None:
        """Return the live config, or ``None`` when there is none (yet)."""

    async def async_save(self, config: dict[str, Any]) -> None:
        """Create the dashboard if needed and store ``config`` in it."""


class LovelaceBackend:
    """Backend over Home Assistant's lovelace dashboards."""

    def __init__(self, hass: Any) -> None:
        self._hass = hass

    def _dashboards(self) -> dict[str | None, Any]:
        try:
            from homeassistant.components.lovelace.const import LOVELACE_DATA
        except ImportError as err:  # pragma: no cover - depends on the core
            raise DashboardUnavailable("lovelace is not importable") from err
        data = self._hass.data.get(LOVELACE_DATA)
        if data is None:
            raise DashboardUnavailable("lovelace is not set up")
        return data.dashboards

    async def async_load(self) -> dict[str, Any] | None:
        existing = self._dashboards().get(DASHBOARD_URL_PATH)
        if existing is None:
            return None
        if existing.mode != "storage":
            # A YAML dashboard at our path is the user's, and cannot be saved to.
            raise DashboardUnavailable("the dashboard path is not in storage mode")
        from homeassistant.components.lovelace.dashboard import ConfigNotFound

        try:
            return await existing.async_load(False)
        except ConfigNotFound:
            return None

    async def async_save(self, config: dict[str, Any]) -> None:
        dashboards = self._dashboards()
        if DASHBOARD_URL_PATH not in dashboards:
            await self._async_create(dashboards)
        await dashboards[DASHBOARD_URL_PATH].async_save(config)

    async def _async_create(self, dashboards: dict[str | None, Any]) -> None:
        """Create the dashboard entry the way the lovelace setup does.

        The lovelace collection is not reachable from ``hass.data``, so a second
        collection over the same store creates the item, and the dashboard and
        panel are registered here.
        """
        try:
            from homeassistant.components.lovelace import _register_panel
            from homeassistant.components.lovelace.dashboard import (
                DashboardsCollection,
                LovelaceStorage,
            )
        except ImportError as err:  # pragma: no cover - depends on the core
            raise DashboardUnavailable("lovelace API changed") from err

        collection = DashboardsCollection(self._hass)
        await collection.async_load()
        item = next(
            (
                i
                for i in collection.async_items()
                if i.get("url_path") == DASHBOARD_URL_PATH
            ),
            None,
        )
        if item is None:
            item = await collection.async_create_item(
                {
                    "url_path": DASHBOARD_URL_PATH,
                    "title": DASHBOARD_TITLE,
                    "icon": DASHBOARD_ICON,
                    "show_in_sidebar": True,
                    "require_admin": False,
                    "allow_single_word": False,
                }
            )
        dashboards[DASHBOARD_URL_PATH] = LovelaceStorage(self._hass, item)
        try:
            _register_panel(self._hass, DASHBOARD_URL_PATH, "storage", item, False)
        except ValueError:
            _LOGGER.warning("Alpha EMS dashboard panel was already registered")


def dashboard_store(hass: Any, entry_id: str) -> Store[dict[str, Any]]:
    """The Store holding the hash and version of the config we last wrote."""
    return Store(
        hass,
        DASHBOARD_STORAGE_VERSION,
        DASHBOARD_STORAGE_KEY.format(entry_id=entry_id),
    )


def dashboard_backup_store(hass: Any, entry_id: str) -> Store[dict[str, Any]]:
    """The Store holding the last live config saved before a rebuild."""
    return Store(
        hass,
        DASHBOARD_STORAGE_VERSION,
        DASHBOARD_BACKUP_STORAGE_KEY.format(entry_id=entry_id),
    )


def dashboard_issue_id(entry_id: str) -> str:
    """Issue id of the "dashboard was edited" repair issue of one entry."""
    return f"dashboard_modified_{entry_id}"


def dashboard_outdated_issue_id(entry_id: str) -> str:
    """Issue id of the fixable "dashboard is outdated" repair of one entry."""
    return f"dashboard_outdated_{entry_id}"


def clear_dashboard_issue(hass: Any, entry_id: str) -> None:
    """Delete the legacy and the outdated repair issue (entry unload)."""
    ir.async_delete_issue(hass, DOMAIN, dashboard_issue_id(entry_id))
    ir.async_delete_issue(hass, DOMAIN, dashboard_outdated_issue_id(entry_id))


def clear_stale_dashboard_issues(hass: Any) -> None:
    """Delete every ``dashboard_modified_*`` repair left by an earlier version."""
    registry = ir.async_get(hass)
    for domain, issue_id in list(registry.issues):
        if domain == DOMAIN and issue_id.startswith("dashboard_modified_"):
            ir.async_delete_issue(hass, DOMAIN, issue_id)


async def _save_config_and_hash(
    backend: Any, store: Any, generated: Any, version: str, language: str
) -> None:
    await backend.async_save(generated)
    await store.async_save(
        {
            "hash": config_hash(generated),
            "version": version,
            "language": language,
        }
    )


async def async_sync_dashboard(
    hass: Any,
    entry_id: str,
    *,
    enabled: bool,
    profile: InstallationProfile,
    version: str,
    backend: DashboardBackend | None = None,
    resolve: Resolver | None = None,
    language: str | None = DEFAULT_LANGUAGE,
    info: dict[str, Any] | None = None,
) -> DashboardAction | None:
    """Install or update the dashboard; ``None`` when nothing was decided.

    ``info``, when given, is filled with ``stored_hash``, ``live_hash``,
    ``stored_version``, ``generated_version`` and ``language``.

    ``language`` is Home Assistant's configured language; the titles follow it
    (``nl`` or ``en``, anything else English). A record without a language was
    written in English. Never raises for an unreachable Lovelace: it logs and
    skips.
    """
    language = normalize_language(language)
    if not enabled:
        return None
    backend = backend or LovelaceBackend(hass)
    store = dashboard_store(hass, entry_id)
    stored = await store.async_load() or {}
    try:
        live = await backend.async_load()
        live_hash = config_hash(live) if live else None
        generated = build_dashboard(profile, resolve, language)
        if info is not None:
            info.update(
                stored_hash=stored.get("hash"),
                live_hash=live_hash,
                stored_version=stored.get("version"),
                generated_version=version,
                language=language,
            )
        action = decide_dashboard_action(
            stored_hash=stored.get("hash"),
            stored_version=stored.get("version"),
            live_hash=live_hash,
            current_version=version,
        )
        if (
            action is DashboardAction.UNCHANGED
            and stored.get("language", DEFAULT_LANGUAGE) != language
        ):
            # Still our own output (live hash matches the record): follow the
            # new language. An edited dashboard never gets here.
            action = DashboardAction.UPDATE
        if action is DashboardAction.UNCHANGED and live_hash != config_hash(generated):
            # Still our own output, but the profile changed (a renamed device
            # or a moved area): follow it. An edited dashboard never gets here.
            action = DashboardAction.UPDATE
        if (
            action is DashboardAction.OWNER_MODIFIED
            and stored.get("hash") is None
            and live_hash == config_hash(generated)
        ):
            # Our own output, only the record is gone (store removed): adopt it.
            action = DashboardAction.UPDATE
        if action in (DashboardAction.INSTALL, DashboardAction.UPDATE):
            # Shielded as one step: a cancel (unload) between the config save
            # and the hash write would leave a false OWNER_MODIFIED behind.
            await asyncio.shield(
                _save_config_and_hash(backend, store, generated, version, language)
            )
            if info is not None:
                info.update(
                    stored_hash=config_hash(generated),
                    live_hash=config_hash(generated),
                    stored_version=version,
                )
    except DashboardUnavailable as err:
        _LOGGER.info("Alpha EMS dashboard not managed: %s", err)
        return None
    return action


def profile_from_config(
    config: Any,
    devices: tuple[DeviceView, ...] = (),
    ev_planning: bool = True,
    has_start_advice: bool = True,
) -> InstallationProfile:
    """The equipment the dashboard shows, from the effective source config."""
    return InstallationProfile(
        has_pv=bool(config.has_pv),
        has_battery=bool(config.battery_soc_entity),
        has_ev=bool(config.ev_power_entity),
        ev_planning=ev_planning,
        has_heating_cooling=bool(config.has_heating_cooling),
        has_boiler=bool(config.has_boiler),
        has_boiler_plan=bool(config.has_boiler_plan),
        boiler_temperature_entity=str(config.boiler_temperature_entity or ""),
        has_outage_management=bool(config.has_outage_management),
        has_start_advice=has_start_advice,
        devices=tuple(devices),
    )


def _merged_entry_options(entry: Any) -> dict[str, Any]:
    return {
        **(getattr(entry, "data", None) or {}),
        **(getattr(entry, "options", None) or {}),
    }


def _has_start_advice(entry: Any) -> bool:
    """True when a deferrable device is mapped, so the start advice exists."""
    return has_deferrable_device(_merged_entry_options(entry))


def _ev_planning_enabled(entry: Any) -> bool:
    """True when EV planning is on in the entry's data and options (#2125)."""
    merged = {
        **(getattr(entry, "data", None) or {}),
        **(getattr(entry, "options", None) or {}),
    }
    return merged.get("ev_planning_enabled", False) is True


def _is_live(hass: Any, entity_id: str) -> bool:
    """True when the entity has a state that is not unavailable or unknown."""
    state = hass.states.get(entity_id)
    return state is not None and state.state not in (
        STATE_UNAVAILABLE,
        STATE_UNKNOWN,
    )


def _device_views(coordinator: Any, hass: Any) -> tuple[DeviceView, ...]:
    """Stored device-function results as profile views.

    Entities that are unavailable, unknown or missing from the state machine
    are dropped; a device left without entities gets no card. States are only
    read at sync time (setup, the started event, registry or language
    changes), not on state changes: a device that comes online after the
    started-event sync appears at the next registry event, language change or
    restart.
    """
    return tuple(
        DeviceView(
            name=r.name,
            area=r.area,
            function=str(r.function),
            confidence=str(getattr(r.confidence, "value", r.confidence)),
            entity_ids=tuple(eid for eid in r.card_entity_ids if _is_live(hass, eid)),
        )
        for r in device_function_results(coordinator)
    )


#: Sync locks per entry id. Module level so a reload (a new coordinator) keeps
#: the lock of the old instance: both then exclude each other (#3090).
_SYNC_LOCKS: dict[str, asyncio.Lock] = {}


def _sync_lock(entry: Any) -> asyncio.Lock:
    """The lock that serialises dashboard syncs of one entry id, across reloads."""
    return _SYNC_LOCKS.setdefault(entry.entry_id, asyncio.Lock())


def drop_sync_lock(entry_id: str) -> None:
    """Forget the sync lock of a removed entry (not of a reload)."""
    _SYNC_LOCKS.pop(entry_id, None)


def dashboard_state(coordinator: Any) -> dict[str, Any]:
    """Last dashboard sync outcome of an entry, for diagnostics."""
    state = getattr(coordinator, "_dashboard_state", None)
    if not isinstance(state, dict):
        return {"state": "not_synced", "action": None}
    return dict(state)


def _record_state(
    coordinator: Any,
    enabled: bool,
    action: DashboardAction | None,
    info: dict[str, Any] | None = None,
) -> None:
    if not enabled:
        state = "disabled"
    elif action is None:
        state = "unavailable"
    elif action is DashboardAction.OWNER_MODIFIED:
        state = "user_modified"
    else:
        state = "managed"
    previous = getattr(coordinator, "_dashboard_state", None)
    if state == "user_modified" and not (
        isinstance(previous, dict) and previous.get("state") == "user_modified"
    ):
        _LOGGER.info("Alpha EMS dashboard was edited; leaving your version untouched")
    with contextlib.suppress(AttributeError):
        coordinator._dashboard_state = {
            "state": state,
            "action": action.value if action is not None else None,
            **(info or {}),
        }


async def async_run_dashboard_sync(hass: Any, entry: Any) -> None:
    """Sync once for ``entry``; never raises (a dashboard must not stop setup).

    Syncs of one entry run one at a time: each loads the stored hash, decides,
    saves and writes the new hash, so an overlapping run would otherwise compare
    a stale stored hash with the config the first run just saved.
    """
    from homeassistant.loader import async_get_integration

    try:
        clear_stale_dashboard_issues(hass)
        async with _sync_lock(entry):
            await _run_locked(hass, entry, async_get_integration)
    except Exception as err:
        _LOGGER.warning("Alpha EMS dashboard sync failed: %s", err)


def _sync_inputs(
    hass: Any, entry: Any, integration: Any
) -> tuple[InstallationProfile, Resolver, str, str]:
    """Profile, resolver, version and language shared by a sync and a rebuild."""
    config = entry.runtime_data.config
    resolver = registry_resolver(
        er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id),
        entry.entry_id,
    )
    profile = profile_from_config(
        config,
        _device_views(entry.runtime_data, hass),
        ev_planning=_ev_planning_enabled(entry),
        has_start_advice=_has_start_advice(entry),
    )
    language = getattr(hass.config, "language", None) or DEFAULT_LANGUAGE
    return profile, resolver, str(integration.version), language


async def _run_locked(hass: Any, entry: Any, async_get_integration: Any) -> None:
    integration = await async_get_integration(hass, DOMAIN)
    config = entry.runtime_data.config
    profile, resolver, version, language = _sync_inputs(hass, entry, integration)
    info: dict[str, Any] = {}
    action = await async_sync_dashboard(
        hass,
        entry.entry_id,
        enabled=bool(config.auto_dashboard),
        profile=profile,
        version=version,
        resolve=resolver,
        language=language,
        info=info,
    )
    _record_state(entry.runtime_data, bool(config.auto_dashboard), action, info)
    state = dashboard_state(entry.runtime_data)
    issue_id = dashboard_outdated_issue_id(entry.entry_id)
    if (
        config.auto_dashboard
        and action is DashboardAction.OWNER_MODIFIED
        and state.get("stored_version") != state.get("generated_version")
    ):
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key="dashboard_outdated",
            data={"entry_id": entry.entry_id},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)


async def async_rebuild_dashboard(
    hass: Any, entry: Any, backend: DashboardBackend | None = None
) -> bool:
    """Back up the live dashboard, then overwrite it with the generated one.

    Returns True when the generated config was written and recorded. Refuses
    (False, nothing written) when ``auto_dashboard`` is off. A failed write
    keeps the backup and leaves the stored hash and state untouched. Never
    raises.
    """
    from homeassistant.loader import async_get_integration

    config = entry.runtime_data.config
    if not config.auto_dashboard:
        _LOGGER.info("Alpha EMS dashboard rebuild skipped: auto_dashboard is off")
        return False
    try:
        integration = await async_get_integration(hass, DOMAIN)
        async with _sync_lock(entry):
            backend = backend or LovelaceBackend(hass)
            store = dashboard_store(hass, entry.entry_id)
            stored = await store.async_load() or {}
            live = await backend.async_load()
            backup_info: dict[str, Any] = {}
            if live:
                saved_at = datetime.now(UTC).isoformat()
                await dashboard_backup_store(hass, entry.entry_id).async_save(
                    {
                        "config": live,
                        "version": stored.get("version"),
                        "saved_at": saved_at,
                        "stored_hash": stored.get("hash"),
                    }
                )
                backup_info = {
                    "backup_present": True,
                    "backup_version": stored.get("version"),
                    "backup_saved_at": saved_at,
                }
            profile, resolver, version, language = _sync_inputs(
                hass, entry, integration
            )
            generated = build_dashboard(profile, resolver, language)
            await asyncio.shield(
                _save_config_and_hash(backend, store, generated, version, language)
            )
            generated_hash = config_hash(generated)
            _record_state(
                entry.runtime_data,
                True,
                DashboardAction.UPDATE,
                {
                    "stored_hash": generated_hash,
                    "live_hash": generated_hash,
                    "stored_version": version,
                    "generated_version": version,
                    "language": language,
                    **backup_info,
                },
            )
            ir.async_delete_issue(
                hass, DOMAIN, dashboard_outdated_issue_id(entry.entry_id)
            )
    except DashboardUnavailable as err:
        _LOGGER.info("Alpha EMS dashboard rebuild skipped: %s", err)
        return False
    except Exception as err:
        _LOGGER.warning("Alpha EMS dashboard rebuild failed: %s", err)
        return False
    return True


#: Seconds a burst of registry events is collected into one sync.
REGISTRY_DEBOUNCE_SECONDS = 5.0


def _own_entity_ids(hass: Any, entry: Any) -> set[str]:
    """Entity ids registered by this config entry."""
    registry = er.async_get(hass)
    return {
        reg.entity_id
        for reg in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


def _profile_ids(hass: Any, entry: Any) -> tuple[set[str], set[str], bool]:
    """Entity ids, their device ids and whether any device shows an area."""
    results = device_function_results(entry.runtime_data)
    entity_ids = {eid for r in results for eid in r.entity_ids}
    registry = er.async_get(hass)
    device_ids = set()
    for eid in entity_ids:
        reg_entry = registry.async_get(eid)
        if reg_entry is not None and reg_entry.device_id:
            device_ids.add(reg_entry.device_id)
    return entity_ids, device_ids, any(r.area for r in results)


def async_track_registry_changes(hass: Any, entry: Any) -> Callable[[], None]:
    """Re-sync the dashboard when a listed device, entity or area changes.

    Only updates touching the devices of the profile count (a rename or a move
    to another area); a burst is debounced into one sync. The sync itself
    leaves an edited dashboard untouched. Returns the unsubscribe callback.
    """
    cancel_timer: CALLBACK_TYPE | None = None
    # Entity ids of this entry's own entities: a removed registry entry no
    # longer says whom it belonged to, so remember them (#2500).
    own_ids = _own_entity_ids(hass, entry)

    async def _refresh_and_sync() -> None:
        # Stored device names and areas are a snapshot: refresh them first.
        await async_apply_device_functions(hass, entry)
        await async_run_dashboard_sync(hass, entry)

    @callback
    def _fire(_now: Any) -> None:
        nonlocal cancel_timer
        cancel_timer = None
        # Tied to the entry: HA cancels it at unload.
        entry.async_create_background_task(
            hass,
            _refresh_and_sync(),
            name=f"{DOMAIN}_registry_dashboard_sync_{entry.entry_id}",
        )

    @callback
    def _schedule() -> None:
        nonlocal cancel_timer
        if cancel_timer is not None:
            cancel_timer()
        cancel_timer = async_call_later(hass, REGISTRY_DEBOUNCE_SECONDS, _fire)

    @callback
    def _relevant(event: Any) -> bool:
        data = event.data or {}
        action = data.get("action")
        if event.event_type == er.EVENT_ENTITY_REGISTRY_UPDATED and action in (
            "create",
            "remove",
        ):
            # An own sensor appears or disappears: the cards that name it must
            # follow (a sensor dropped by an option change, #2500).
            eid = data.get("entity_id")
            if action == "remove":
                known = eid in own_ids
                own_ids.discard(eid)
                return known
            own_ids.update(_own_entity_ids(hass, entry))
            return eid in own_ids
        if action != "update":
            return False
        entity_ids, device_ids, has_area = _profile_ids(hass, entry)
        if event.event_type == dr.EVENT_DEVICE_REGISTRY_UPDATED:
            return data.get("device_id") in device_ids
        if event.event_type == er.EVENT_ENTITY_REGISTRY_UPDATED:
            return (
                data.get("entity_id") in entity_ids
                or data.get("old_entity_id") in entity_ids
            )
        return has_area  # area registry

    @callback
    def _on_event(event: Any) -> None:
        if _relevant(event):
            _schedule()

    unsubs = [
        hass.bus.async_listen(dr.EVENT_DEVICE_REGISTRY_UPDATED, _on_event),
        hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, _on_event),
        hass.bus.async_listen(ar.EVENT_AREA_REGISTRY_UPDATED, _on_event),
    ]

    @callback
    def _unsubscribe() -> None:
        nonlocal cancel_timer
        for unsub in unsubs:
            unsub()
        if cancel_timer is not None:
            cancel_timer()
            cancel_timer = None

    return _unsubscribe


def async_track_language_change(hass: Any, entry: Any) -> Callable[[], None]:
    """Re-sync the dashboard when Home Assistant's language changes.

    Returns the unsubscribe callback. The sync itself decides whether the
    dashboard may follow (only while it is still our own output).
    """

    @callback
    def _on_core_config_update(event: Any) -> None:
        if "language" in (event.data or {}):
            # Tied to the entry: HA cancels it at unload.
            entry.async_create_background_task(
                hass,
                async_run_dashboard_sync(hass, entry),
                name=f"{DOMAIN}_language_dashboard_sync_{entry.entry_id}",
            )

    return hass.bus.async_listen(EVENT_CORE_CONFIG_UPDATE, _on_core_config_update)
