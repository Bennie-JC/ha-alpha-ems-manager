"""Install and update of the managed dashboard, over a fake Lovelace backend."""

from __future__ import annotations

import json
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.dashboard import (
    DashboardAction,
    InstallationProfile,
    build_dashboard,
    config_hash,
)
from custom_components.alpha_ems_manager.dashboard.profile_stub import DeviceView
from custom_components.alpha_ems_manager.ems_runtime import dashboard_sync as ds

ENTRY = "entry1"
PROFILE = InstallationProfile(has_pv=True, has_battery=True)


def resolve(key):
    return f"sensor.{key}"


GENERATED = build_dashboard(PROFILE, resolve)


class FakeBackend:
    """One dashboard (the managed path) plus a bystander that must stay unread."""

    def __init__(self, live: dict[str, Any] | None = None) -> None:
        self.live = live
        self.saves: list[dict[str, Any]] = []
        self.unavailable = False

    async def async_load(self):
        if self.unavailable:
            raise ds.DashboardUnavailable("no lovelace")
        return self.live

    async def async_save(self, config):
        self.saves.append(config)
        self.live = config


async def sync(hass, backend, *, version="1.0", enabled=True, **extra):
    return await ds.async_sync_dashboard(
        hass,
        ENTRY,
        enabled=enabled,
        profile=extra.pop("profile", PROFILE),
        version=version,
        backend=backend,
        resolve=resolve,
        **extra,
    )


def issue(hass):
    return ir.async_get(hass).async_get_issue(DOMAIN, ds.dashboard_issue_id(ENTRY))


async def test_first_run_creates_the_dashboard(hass: HomeAssistant) -> None:
    backend = FakeBackend()
    assert await sync(hass, backend) is DashboardAction.INSTALL
    assert backend.saves == [GENERATED]
    stored = await ds.dashboard_store(hass, ENTRY).async_load()
    assert stored == {
        "hash": config_hash(GENERATED),
        "version": "1.0",
        "language": "en",
    }
    assert issue(hass) is None


async def test_same_version_changes_nothing(hass: HomeAssistant) -> None:
    backend = FakeBackend()
    await sync(hass, backend)
    assert await sync(hass, backend) is DashboardAction.UNCHANGED
    assert len(backend.saves) == 1


async def test_version_change_with_untouched_hash_updates(
    hass: HomeAssistant,
) -> None:
    backend = FakeBackend()
    await sync(hass, backend, version="1.0")
    assert await sync(hass, backend, version="2.0") is DashboardAction.UPDATE
    assert len(backend.saves) == 2
    stored = await ds.dashboard_store(hass, ENTRY).async_load()
    assert stored["version"] == "2.0"


async def test_edited_dashboard_is_kept_and_raises_no_issue(
    hass: HomeAssistant,
) -> None:
    backend = FakeBackend()
    await sync(hass, backend, version="1.0")
    edited = {"title": "mine", "views": []}
    backend.live = edited
    assert await sync(hass, backend, version="2.0") is DashboardAction.OWNER_MODIFIED
    assert backend.live == edited
    assert len(backend.saves) == 1
    assert issue(hass) is None
    stored = await ds.dashboard_store(hass, ENTRY).async_load()
    assert stored["version"] == "1.0"


async def test_foreign_dashboard_at_the_path_is_not_overwritten(
    hass: HomeAssistant,
) -> None:
    backend = FakeBackend({"views": [{"title": "theirs"}]})
    assert await sync(hass, backend) is DashboardAction.OWNER_MODIFIED
    assert backend.saves == []
    assert issue(hass) is None


async def test_own_output_without_a_record_is_adopted(hass: HomeAssistant) -> None:
    backend = FakeBackend(GENERATED)
    assert await sync(hass, backend) is DashboardAction.UPDATE
    assert issue(hass) is None


async def test_option_off_prevents_install_and_update(hass: HomeAssistant) -> None:
    backend = FakeBackend()
    assert await sync(hass, backend, enabled=False) is None
    assert backend.saves == []
    assert await ds.dashboard_store(hass, ENTRY).async_load() is None
    await sync(hass, backend)
    assert await sync(hass, backend, version="2.0", enabled=False) is None
    assert len(backend.saves) == 1


async def test_unavailable_lovelace_is_skipped(hass: HomeAssistant) -> None:
    backend = FakeBackend()
    backend.unavailable = True
    assert await sync(hass, backend) is None
    assert backend.saves == []


async def test_clear_issue_removes_it(hass: HomeAssistant) -> None:
    ir.async_create_issue(
        hass,
        DOMAIN,
        ds.dashboard_issue_id(ENTRY),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="x",
    )
    assert issue(hass) is not None
    ds.clear_dashboard_issue(hass, ENTRY)
    assert issue(hass) is None


async def test_stale_repairs_of_every_entry_are_cleared(hass: HomeAssistant) -> None:
    for issue_id in ("dashboard_modified_A", "dashboard_modified_B", "keep_me"):
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="x",
        )
    ds.clear_stale_dashboard_issues(hass)
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, "dashboard_modified_A") is None
    assert registry.async_get_issue(DOMAIN, "dashboard_modified_B") is None
    assert registry.async_get_issue(DOMAIN, "keep_me") is not None


class _Coordinator:
    pass


async def test_overlapping_runs_are_serialised_and_see_no_false_edit(
    hass: HomeAssistant, caplog
) -> None:
    """Two concurrent runs must not read a stale stored hash (false edit)."""
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    coordinator = _Coordinator()
    entry = SimpleNamespace(
        entry_id=ENTRY,
        runtime_data=coordinator,
        options={},
    )
    backend = FakeBackend()
    actions = []

    real = ds.async_sync_dashboard
    running = 0
    peak = 0

    async def wrapped(*args, **kwargs):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0)
        kwargs.update(backend=backend, resolve=resolve, profile=PROFILE)
        try:
            action = await real(*args, **kwargs)
        finally:
            running -= 1
        actions.append(action)
        return action

    entry.runtime_data.config = SimpleNamespace(auto_dashboard=True)
    with (
        patch.object(ds, "async_sync_dashboard", wrapped),
        patch.object(ds, "_device_views", return_value=()),
        patch.object(ds, "_ev_planning_enabled", return_value=False),
        patch.object(ds, "profile_from_config", return_value=PROFILE),
        patch(
            "homeassistant.loader.async_get_integration",
            AsyncMock(return_value=SimpleNamespace(version="1.0")),
        ),
        caplog.at_level("INFO"),
    ):
        await asyncio.gather(
            *(ds.async_run_dashboard_sync(hass, entry) for _ in range(3))
        )
    assert peak == 1
    assert actions[0] is DashboardAction.INSTALL
    assert DashboardAction.OWNER_MODIFIED not in actions
    assert ds.dashboard_state(coordinator)["state"] == "managed"
    assert issue(hass) is None
    assert "was edited" not in caplog.text


async def test_sync_passes_the_start_advice_flag_from_the_entry(
    hass: HomeAssistant,
) -> None:
    """The real call site derives has_start_advice from the entry options."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch

    for options, expected in (
        ({}, False),
        ({"device_roles": {"sensor.b": "deferrable"}}, True),
    ):
        entry = SimpleNamespace(
            entry_id=ENTRY,
            runtime_data=_Coordinator(),
            data={},
            options=options,
        )
        entry.runtime_data.config = SimpleNamespace(auto_dashboard=True)
        with (
            patch.object(ds, "async_sync_dashboard", AsyncMock(return_value=None)),
            patch.object(ds, "_device_views", return_value=()),
            patch.object(ds, "profile_from_config") as pfc,
            patch(
                "homeassistant.loader.async_get_integration",
                AsyncMock(return_value=SimpleNamespace(version="1.0")),
            ),
        ):
            await ds.async_run_dashboard_sync(hass, entry)
        assert pfc.call_args.kwargs["has_start_advice"] is expected


async def test_user_edit_is_reported_in_state_and_logged_once(
    hass: HomeAssistant, caplog
) -> None:
    from types import SimpleNamespace

    coordinator = SimpleNamespace()
    caplog.set_level("INFO")
    ds._record_state(coordinator, True, DashboardAction.OWNER_MODIFIED)
    ds._record_state(coordinator, True, DashboardAction.OWNER_MODIFIED)
    assert ds.dashboard_state(coordinator) == {
        "state": "user_modified",
        "action": "owner_modified",
    }
    assert caplog.text.count("was edited") == 1
    ds._record_state(coordinator, False, None)
    assert ds.dashboard_state(coordinator)["state"] == "disabled"


async def test_removing_the_store_leaves_the_dashboard(hass: HomeAssistant) -> None:
    backend = FakeBackend()
    await sync(hass, backend)
    await ds.dashboard_store(hass, ENTRY).async_remove()
    assert await ds.dashboard_store(hass, ENTRY).async_load() is None
    assert backend.live is not None


GENERATED_NL = build_dashboard(PROFILE, resolve, "nl")


def view_titles(config):
    return [view.get("title") for view in config["views"]]


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("nl", GENERATED_NL),
        ("nl-BE", GENERATED_NL),
        ("en", GENERATED),
        (None, GENERATED),
    ],
)
async def test_install_uses_the_configured_language(
    hass: HomeAssistant, language, expected
) -> None:
    backend = FakeBackend()
    assert await sync(hass, backend, language=language) is DashboardAction.INSTALL
    assert backend.saves == [expected]
    stored = await ds.dashboard_store(hass, ENTRY).async_load()
    assert stored["language"] == ("nl" if expected is GENERATED_NL else "en")
    assert stored["hash"] == config_hash(expected)


def test_nl_and_en_dashboards_differ_in_their_titles() -> None:
    assert view_titles(GENERATED_NL) != view_titles(GENERATED)
    assert "Plan en beslissingen" in view_titles(GENERATED_NL)
    assert "Plan en beslissingen" not in view_titles(GENERATED)


async def test_language_change_regenerates_an_owned_dashboard(
    hass: HomeAssistant,
) -> None:
    backend = FakeBackend()
    await sync(hass, backend, language="en")
    assert await sync(hass, backend, language="nl") is DashboardAction.UPDATE
    assert backend.saves == [GENERATED, GENERATED_NL]
    stored = await ds.dashboard_store(hass, ENTRY).async_load()
    assert stored == {
        "hash": config_hash(GENERATED_NL),
        "version": "1.0",
        "language": "nl",
    }
    assert await sync(hass, backend, language="nl") is DashboardAction.UNCHANGED
    assert len(backend.saves) == 2
    assert issue(hass) is None


async def test_language_change_never_overwrites_an_edited_dashboard(
    hass: HomeAssistant,
) -> None:
    backend = FakeBackend()
    await sync(hass, backend, language="en")
    edited = {"title": "mine", "views": [{"title": "My own view"}]}
    backend.live = edited
    result = await sync(hass, backend, language="nl")
    assert result is DashboardAction.OWNER_MODIFIED
    assert backend.live == edited
    assert len(backend.saves) == 1
    assert issue(hass) is None
    stored = await ds.dashboard_store(hass, ENTRY).async_load()
    assert stored["language"] == "en"


async def test_record_without_a_language_counts_as_english(
    hass: HomeAssistant,
) -> None:
    store = ds.dashboard_store(hass, ENTRY)
    await store.async_save({"hash": config_hash(GENERATED), "version": "1.0"})
    backend = FakeBackend(GENERATED)
    assert await sync(hass, backend, language="en") is DashboardAction.UNCHANGED
    assert backend.saves == []
    assert await sync(hass, backend, language="nl") is DashboardAction.UPDATE
    assert backend.saves == [GENERATED_NL]


@pytest.fixture(autouse=True)
def _fresh_sync_locks():
    """The lock registry is module level: keep one test's loop out of the next."""
    ds._SYNC_LOCKS.clear()
    yield
    ds._SYNC_LOCKS.clear()


def _entry():
    from types import SimpleNamespace

    config = SimpleNamespace(
        auto_dashboard=True,
        has_pv=True,
        battery_soc_entity="sensor.x",
        ev_power_entity="",
        has_boiler=False,
        has_boiler_plan=False,
        has_heating_cooling=False,
        has_outage_management=False,
        boiler_temperature_entity="",
    )
    entry = SimpleNamespace(
        entry_id=ENTRY, runtime_data=SimpleNamespace(config=config), bg_tasks=[]
    )

    def _create_background_task(hass, target, name=None, eager_start=True):
        task = hass.async_create_background_task(target, name, eager_start)
        entry.bg_tasks.append(task)
        return task

    entry.async_create_background_task = _create_background_task
    return entry


def _unload(entry) -> None:
    """What HA does to the background tasks of an entry at unload."""
    for task in entry.bg_tasks:
        task.cancel()


@pytest.mark.parametrize(("configured", "passed"), [("nl", "nl"), ("en", "en")])
async def test_run_passes_the_home_assistant_language(
    hass: HomeAssistant, configured, passed
) -> None:
    from unittest.mock import AsyncMock, patch

    hass.config.language = configured
    with patch.object(ds, "async_sync_dashboard", AsyncMock()) as sync_mock:
        await ds.async_run_dashboard_sync(hass, _entry())
    sync_mock.assert_awaited_once()
    assert sync_mock.await_args.kwargs["language"] == passed


async def test_run_without_a_language_falls_back_to_english(
    hass: HomeAssistant,
) -> None:
    from unittest.mock import AsyncMock, patch

    hass.config.language = ""
    with patch.object(ds, "async_sync_dashboard", AsyncMock()) as sync_mock:
        await ds.async_run_dashboard_sync(hass, _entry())
    assert sync_mock.await_args.kwargs["language"] == "en"


async def test_language_listener_resyncs_only_on_a_language_change(
    hass: HomeAssistant,
) -> None:
    from unittest.mock import AsyncMock, patch

    from homeassistant.const import EVENT_CORE_CONFIG_UPDATE

    entry = _entry()
    with patch.object(ds, "async_run_dashboard_sync", AsyncMock()) as run_mock:
        unsub = ds.async_track_language_change(hass, entry)
        hass.bus.async_fire(EVENT_CORE_CONFIG_UPDATE, {"time_zone": "UTC"})
        await hass.async_block_till_done()
        run_mock.assert_not_awaited()
        hass.bus.async_fire(EVENT_CORE_CONFIG_UPDATE, {"language": "nl"})
        await hass.async_block_till_done()
        run_mock.assert_awaited_once_with(hass, entry)
        unsub()
        hass.bus.async_fire(EVENT_CORE_CONFIG_UPDATE, {"language": "en"})
        await hass.async_block_till_done()
        assert run_mock.await_count == 1


class _Bystander:
    mode = "storage"

    async def async_load(self, force):
        raise AssertionError("another dashboard was read")

    async def async_save(self, config):
        raise AssertionError("another dashboard was written")


async def test_lovelace_backend_touches_only_its_own_path(
    hass: HomeAssistant,
) -> None:
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    class Ours(_Bystander):
        saved: dict | None = None

        async def async_load(self, force):
            return self.saved or {}

        async def async_save(self, config):
            self.saved = config

    ours = Ours()
    data = type("D", (), {"dashboards": {None: _Bystander(), "map": _Bystander()}})()
    data.dashboards[ds.DASHBOARD_URL_PATH] = ours
    hass.data[LOVELACE_DATA] = data
    backend = ds.LovelaceBackend(hass)
    assert await backend.async_load() == {}
    await backend.async_save({"views": []})
    assert ours.saved == {"views": []}


async def test_lovelace_backend_without_lovelace_is_unavailable(
    hass: HomeAssistant,
) -> None:
    with pytest.raises(ds.DashboardUnavailable):
        await ds.LovelaceBackend(hass).async_load()


async def test_lovelace_backend_creates_the_dashboard_once(
    hass: HomeAssistant,
) -> None:
    """The real collection creates the item and the dashboard becomes usable."""
    from homeassistant.components.lovelace.const import LOVELACE_DATA

    data = type("D", (), {"dashboards": {None: _Bystander()}})()
    hass.data[LOVELACE_DATA] = data
    backend = ds.LovelaceBackend(hass)
    assert await backend.async_load() is None
    await backend.async_save({"views": [{"title": "x"}]})
    assert ds.DASHBOARD_URL_PATH in data.dashboards
    assert await backend.async_load() == {"views": [{"title": "x"}]}


def _paths(config):
    return {view.get("path") for view in config["views"]}


def _config_with(**flags):
    class Cfg:
        has_pv = False
        battery_soc_entity = None
        ev_power_entity = None
        has_boiler = False
        has_boiler_plan = False
        has_heating_cooling = False
        has_outage_management = False
        boiler_temperature_entity = None

    cfg = Cfg()
    for key, val in flags.items():
        setattr(cfg, key, val)
    return cfg


def test_profile_from_config_copies_the_thermal_and_outage_flags() -> None:
    off = ds.profile_from_config(_config_with())
    assert not (off.has_boiler or off.has_heating_cooling or off.has_outage_management)
    assert off.devices == ()
    base = build_dashboard(off, resolve)
    for flag in ("has_boiler_plan", "has_heating_cooling", "has_outage_management"):
        profile = ds.profile_from_config(_config_with(**{flag: True}))
        assert getattr(profile, flag) is True
        assert build_dashboard(profile, resolve) != base
    assert "thermal" not in _paths(base)
    boiler = build_dashboard(
        ds.profile_from_config(_config_with(has_boiler_plan=True)), resolve
    )
    assert "thermal" in _paths(boiler)
    # #3238: the boiler flag alone renders the boiler card (next legionella run)
    # but not the plan markdown, which needs has_boiler_plan.
    boiler_only = build_dashboard(
        ds.profile_from_config(_config_with(has_boiler=True)), resolve
    )
    assert "thermal" in _paths(boiler_only)
    assert "boiler_plan" not in json.dumps(boiler_only)
    assert "expected_boiler" not in json.dumps(boiler_only)
    assert "expected_boiler" in json.dumps(boiler)
    cooling = build_dashboard(
        ds.profile_from_config(_config_with(has_heating_cooling=True)), resolve
    )
    assert "thermal" in _paths(cooling)
    # The recovery value dict (#5048) names the ``outage_imminent`` recovery
    # mode on the decision cards; it is not outage management.
    no_value_codes = json.dumps(base).lower().replace("outage_imminent", "")
    assert "outage" not in no_value_codes.replace("outage imminent", "")
    outage = build_dashboard(
        ds.profile_from_config(_config_with(has_outage_management=True)), resolve
    )
    assert "outage" in json.dumps(outage).lower()


def test_device_views_carry_entity_ids_unchanged() -> None:
    view = DeviceView("Boiler", "Garage", "boiler", "certain", ("sensor.a", "switch.b"))
    profile = ds.profile_from_config(_config_with(), (view,))
    assert profile.devices == (view,)
    assert profile.devices[0].entity_ids == ("sensor.a", "switch.b")


def test_device_views_from_coordinator_results() -> None:
    from types import SimpleNamespace

    result = SimpleNamespace(
        name="Boiler",
        area="Garage",
        function="boiler",
        confidence=SimpleNamespace(value="certain"),
        entity_ids=("sensor.a",),
        card_entity_ids=("sensor.a",),
    )
    coordinator = SimpleNamespace(device_functions={"stat": result})
    hass = _hass_with({"sensor.a": "1"})
    assert ds._device_views(coordinator, hass) == (
        DeviceView("Boiler", "Garage", "boiler", "certain", ("sensor.a",)),
    )
    assert ds._device_views(SimpleNamespace(), hass) == ()


def _hass_with(states: dict[str, str]) -> Any:
    from types import SimpleNamespace

    return SimpleNamespace(
        states=SimpleNamespace(
            get=lambda eid: (
                SimpleNamespace(state=states[eid]) if eid in states else None
            )
        )
    )


def _coordinator(*cards: tuple[str, ...]) -> Any:
    from types import SimpleNamespace

    results = {
        f"k{i}": SimpleNamespace(
            name=f"Socket {i}",
            area=None,
            function="other",
            confidence="base",
            card_entity_ids=ids,
        )
        for i, ids in enumerate(cards)
    }
    return SimpleNamespace(device_functions=results)


def test_device_views_drop_dead_entities_and_keep_order() -> None:
    hass = _hass_with(
        {
            "sensor.acme_a": "5",
            "sensor.acme_b": "unavailable",
            "sensor.acme_c": "unknown",
            "sensor.acme_d": "0",
        }
    )
    coordinator = _coordinator(
        ("sensor.acme_d", "sensor.acme_b", "sensor.acme_a", "sensor.acme_c"),
        ("sensor.acme_b", "sensor.acme_c", "sensor.acme_missing"),
    )
    views = ds._device_views(coordinator, hass)
    assert views[0].entity_ids == ("sensor.acme_d", "sensor.acme_a")
    assert views[1].entity_ids == ()


def test_device_with_only_dead_entities_gets_no_card() -> None:
    hass = _hass_with({"sensor.acme_a": "unavailable", "sensor.acme_l": "3"})
    views = ds._device_views(_coordinator(("sensor.acme_a",), ("sensor.acme_l",)), hass)
    dashboard = build_dashboard(ds.profile_from_config(_config_with(), views), None)
    text = json.dumps(dashboard)
    assert "sensor.acme_l" in text
    assert "sensor.acme_a" not in text
    assert "Socket 1" in text
    assert "Socket 0" not in text


def _registry_entry(hass: HomeAssistant):
    from types import SimpleNamespace

    entry = _entry()
    entry.runtime_data.device_functions = {
        "stat": SimpleNamespace(
            name="Boiler",
            area="Garage",
            function="boiler",
            confidence="certain",
            entity_ids=("sensor.boiler",),
        )
    }
    return entry


def _fire_registry(hass, kind, data):
    from homeassistant.helpers import area_registry as ar
    from homeassistant.helpers import device_registry as dr
    from homeassistant.helpers import entity_registry as er

    event = {
        "device": dr.EVENT_DEVICE_REGISTRY_UPDATED,
        "entity": er.EVENT_ENTITY_REGISTRY_UPDATED,
        "area": ar.EVENT_AREA_REGISTRY_UPDATED,
    }[kind]
    hass.bus.async_fire(event, {"action": "update", **data})


async def test_registry_burst_causes_one_sync_and_unload_removes_it(
    hass: HomeAssistant,
) -> None:
    from datetime import timedelta
    from unittest.mock import AsyncMock, patch

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = _registry_entry(hass)
    with (
        patch.object(ds, "async_run_dashboard_sync", AsyncMock()) as run_mock,
        patch.object(ds, "async_apply_device_functions", AsyncMock()) as apply_mock,
    ):
        unsub = ds.async_track_registry_changes(hass, entry)
        # Unrelated entity: ignored.
        _fire_registry(hass, "entity", {"entity_id": "sensor.other"})
        await hass.async_block_till_done()
        later = dt_util.utcnow() + timedelta(seconds=ds.REGISTRY_DEBOUNCE_SECONDS + 1)
        async_fire_time_changed(hass, later)
        await hass.async_block_till_done()
        run_mock.assert_not_awaited()
        # A burst of related events: one sync.
        for _ in range(3):
            _fire_registry(hass, "entity", {"entity_id": "sensor.boiler"})
        _fire_registry(hass, "area", {"area_id": "garage"})
        await hass.async_block_till_done()
        run_mock.assert_not_awaited()  # still debouncing
        async_fire_time_changed(hass, later)
        await hass.async_block_till_done()
        run_mock.assert_awaited_once_with(hass, entry)
        apply_mock.assert_awaited_once_with(hass, entry)
        # After unload nothing is scheduled any more.
        _fire_registry(hass, "entity", {"entity_id": "sensor.boiler"})
        unsub()
        async_fire_time_changed(hass, later + timedelta(seconds=60))
        await hass.async_block_till_done()
        assert run_mock.await_count == 1


async def test_registry_change_ignores_non_updates_and_unlisted_devices(
    hass: HomeAssistant,
) -> None:
    from datetime import timedelta
    from unittest.mock import AsyncMock, patch

    from homeassistant.helpers import device_registry as dr
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = _registry_entry(hass)
    with (
        patch.object(ds, "async_run_dashboard_sync", AsyncMock()) as run_mock,
        patch.object(ds, "async_apply_device_functions", AsyncMock()),
    ):
        unsub = ds.async_track_registry_changes(hass, entry)
        hass.bus.async_fire(
            dr.EVENT_DEVICE_REGISTRY_UPDATED,
            {"action": "update", "device_id": "not-listed"},
        )
        hass.bus.async_fire(
            "entity_registry_updated",
            {"action": "create", "entity_id": "sensor.boiler"},
        )
        await hass.async_block_till_done()
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=ds.REGISTRY_DEBOUNCE_SECONDS + 1)
        )
        await hass.async_block_till_done()
        run_mock.assert_not_awaited()
        unsub()


async def test_registry_rename_updates_untouched_and_keeps_edited_dashboard(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A changed profile regenerates an owned dashboard, never an edited one.

    The generator does not render devices yet, so it is made to show them.
    """
    import dataclasses

    def build(profile, resolve, language="en"):
        return {"devices": [(d.name, d.area) for d in profile.devices]}

    monkeypatch.setattr(ds, "build_dashboard", build)
    backend = FakeBackend()
    view = DeviceView("Boiler", "Garage", "boiler", "certain", ("sensor.b",))
    profile = dataclasses.replace(PROFILE, devices=(view,))
    moved = dataclasses.replace(
        profile,
        devices=(DeviceView("Tank", "Shed", "boiler", "certain", ("sensor.b",)),),
    )
    await sync(hass, backend, profile=profile)
    assert await sync(hass, backend, profile=moved) is DashboardAction.UPDATE
    assert backend.live == {"devices": [("Tank", "Shed")]}
    assert await sync(hass, backend, profile=moved) is DashboardAction.UNCHANGED
    edited = {"edited": True}
    backend.live = edited
    assert await sync(hass, backend, profile=profile) is DashboardAction.OWNER_MODIFIED
    assert backend.live == edited
    assert issue(hass) is None


def test_profile_from_config_carries_ev_planning() -> None:
    from types import SimpleNamespace

    cfg = _config_with(ev_power_entity="sensor.synthetic_ev_power")
    assert ds.profile_from_config(cfg).ev_planning is True
    assert ds.profile_from_config(cfg, ev_planning=False).ev_planning is False
    for options, expected in (({}, False), ({"ev_planning_enabled": True}, True)):
        entry = SimpleNamespace(data={}, options=options)
        assert ds._ev_planning_enabled(entry) is expected


def test_profile_from_config_carries_start_advice() -> None:
    cfg = _config_with()
    assert ds.profile_from_config(cfg).has_start_advice is True
    assert ds.profile_from_config(cfg, has_start_advice=False).has_start_advice is False


def test_start_advice_follows_the_deferrable_role() -> None:
    from types import SimpleNamespace

    cases = (
        ({}, False),
        ({"device_roles": {"sensor.a": "base_load"}}, False),
        ({"device_roles": {"sensor.a": "base_load", "sensor.b": "deferrable"}}, True),
    )
    for options, expected in cases:
        entry = SimpleNamespace(data={}, options=options)
        assert ds._has_start_advice(entry) is expected
    # Entry data counts as well as options, like the EV planning flag.
    data_entry = SimpleNamespace(
        data={"device_roles": {"sensor.b": "deferrable"}}, options={}
    )
    assert ds._has_start_advice(data_entry) is True


async def test_own_sensor_removal_and_creation_resync_the_dashboard(
    hass: HomeAssistant,
) -> None:
    """A sensor dropped by an option change must leave the dashboard (#2500)."""
    from datetime import timedelta
    from unittest.mock import AsyncMock, patch

    from homeassistant.helpers import entity_registry as er
    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_fire_time_changed,
    )

    entry = _registry_entry(hass)
    real = MockConfigEntry(domain="alpha_ems_manager", entry_id=entry.entry_id)
    real.add_to_hass(hass)
    registry = er.async_get(hass)
    own = registry.async_get_or_create(
        "sensor",
        "alpha_ems_manager",
        f"{entry.entry_id}_payback_total",
        config_entry=real,
    )
    with (
        patch.object(ds, "async_run_dashboard_sync", AsyncMock()) as run_mock,
        patch.object(ds, "async_apply_device_functions", AsyncMock()),
    ):
        unsub = ds.async_track_registry_changes(hass, entry)
        later = dt_util.utcnow() + timedelta(seconds=ds.REGISTRY_DEBOUNCE_SECONDS + 1)
        # A foreign entity removed: ignored.
        hass.bus.async_fire(
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            {"action": "remove", "entity_id": "sensor.foreign"},
        )
        await hass.async_block_till_done()
        async_fire_time_changed(hass, later)
        await hass.async_block_till_done()
        run_mock.assert_not_awaited()
        # Our own sensor removed: one sync.
        registry.async_remove(own.entity_id)
        await hass.async_block_till_done()
        async_fire_time_changed(hass, later + timedelta(seconds=10))
        await hass.async_block_till_done()
        assert run_mock.await_count == 1
        # Our own sensor created again: another sync.
        registry.async_get_or_create(
            "sensor",
            "alpha_ems_manager",
            f"{entry.entry_id}_payback_total",
            config_entry=real,
        )
        await hass.async_block_till_done()
        async_fire_time_changed(hass, later + timedelta(seconds=30))
        await hass.async_block_till_done()
        assert run_mock.await_count == 2
        unsub()


async def test_sync_lock_is_shared_across_coordinators_of_one_entry(
    hass: HomeAssistant,
) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import patch

    old = _entry()
    new = _entry()
    new.runtime_data = SimpleNamespace(config=old.runtime_data.config)  # reload
    assert new.runtime_data is not old.runtime_data
    release = asyncio.Event()
    entered: list[object] = []

    async def _locked(_hass, entry, _get):
        entered.append(entry)
        await release.wait()

    with patch.object(ds, "_run_locked", _locked):
        first = hass.async_create_task(ds.async_run_dashboard_sync(hass, old))
        await asyncio.sleep(0)
        second = hass.async_create_task(ds.async_run_dashboard_sync(hass, new))
        for _ in range(5):
            await asyncio.sleep(0)
        assert entered == [old]  # the second waits for the first
        release.set()
        await asyncio.gather(first, second)
    assert entered == [old, new]


async def test_unload_cancels_a_running_registry_sync_task(
    hass: HomeAssistant,
) -> None:
    import asyncio
    from datetime import timedelta
    from unittest.mock import patch

    from homeassistant.util import dt as dt_util
    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    entry = _registry_entry(hass)
    started = asyncio.Event()

    async def _block(_hass, _entry):
        started.set()
        await asyncio.Event().wait()

    with patch.object(ds, "async_apply_device_functions", _block):
        unsub = ds.async_track_registry_changes(hass, entry)
        _fire_registry(hass, "entity", {"entity_id": "sensor.boiler"})
        await hass.async_block_till_done()
        later = dt_util.utcnow() + timedelta(seconds=ds.REGISTRY_DEBOUNCE_SECONDS + 1)
        async_fire_time_changed(hass, later)
        await started.wait()
        (task,) = entry.bg_tasks
        assert not task.done()
        unsub()
        _unload(entry)
        await asyncio.wait([task])
        assert task.cancelled()


async def test_unload_cancels_a_running_language_sync(hass: HomeAssistant) -> None:
    import asyncio
    from unittest.mock import patch

    from homeassistant.const import EVENT_CORE_CONFIG_UPDATE

    entry = _entry()
    started = asyncio.Event()

    async def _block(_hass, _entry):
        started.set()
        await asyncio.Event().wait()

    with patch.object(ds, "async_run_dashboard_sync", _block):
        unsub = ds.async_track_language_change(hass, entry)
        hass.bus.async_fire(EVENT_CORE_CONFIG_UPDATE, {"language": "nl"})
        await started.wait()
        (task,) = entry.bg_tasks
        assert not task.done()
        unsub()
        _unload(entry)
        await asyncio.wait([task])
        assert task.cancelled()


async def test_sync_lock_kept_on_reload_dropped_on_remove(hass: HomeAssistant) -> None:
    from custom_components.alpha_ems_manager import async_remove_entry

    entry = _entry()
    lock = ds._sync_lock(entry)
    # A reload (unload + setup) never touches the lock: same object.
    assert ds._sync_lock(_entry()) is lock
    with patch_remove_stores():
        await async_remove_entry(hass, entry)
    assert ENTRY not in ds._SYNC_LOCKS
    assert ds._sync_lock(entry) is not lock
    ds.drop_sync_lock(ENTRY)


def _store_factory():
    from unittest.mock import AsyncMock, MagicMock

    return MagicMock(
        return_value=MagicMock(async_remove=AsyncMock(), async_load=AsyncMock())
    )


def patch_remove_stores():
    from contextlib import ExitStack
    from unittest.mock import AsyncMock, patch

    import custom_components.alpha_ems_manager as comp

    stack = ExitStack()
    for name in (
        "LearningStore",
        "EmsLearnedStore",
        "EvWriteStore",
        "PlanExecutionHoldStore",
        "EvPlanStore",
        "OutageApprovalStore",
        "BoilerWriteStore",
        "AircoWriteStore",
        "LedgerStore",
        "NetReturnStore",
        "FinanceDayStore",
        "PriceStore",
        "ForecastHistoryStore",
    ):
        stack.enter_context(patch.object(comp, name, _store_factory()))
    stack.enter_context(patch.object(comp, "dashboard_store", _store_factory()))
    stack.enter_context(patch.object(comp, "async_remove_marker", AsyncMock()))
    stack.enter_context(patch.object(comp, "_clear_fqp_notice"))
    return stack
