"""Rebuilding the Alpha EMS dashboard: backup, write, options step, diagnostics."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import CONF_AUTO_DASHBOARD
from custom_components.alpha_ems_manager.dashboard.generator import config_hash
from custom_components.alpha_ems_manager.diagnostics import (
    _DASHBOARD_BACKUP_CAP_BYTES,
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems_runtime import dashboard_sync as ds

LIVE = {"views": [{"title": "My own view", "cards": []}]}


class FakeBackend:
    """Records the order of loads, saves and backups; can fail the save."""

    def __init__(self, live: dict[str, Any] | None, calls: list[str]) -> None:
        self.live = live
        self.calls = calls
        self.fail = False

    async def async_load(self) -> dict[str, Any] | None:
        return self.live

    async def async_save(self, config: dict[str, Any]) -> None:
        self.calls.append("live_save")
        if self.fail:
            raise OSError("disk full")
        self.live = config


@pytest.fixture
def calls() -> list[str]:
    return []


@pytest.fixture
async def entry(
    hass: HomeAssistant, setup_integration: MockConfigEntry, calls: list[str]
) -> MockConfigEntry:
    real = ds.dashboard_backup_store(hass, setup_integration.entry_id)
    original = type(real).async_save

    async def spy(self: Any, data: Any) -> None:
        if self.key == real.key:
            calls.append("backup_save")
        await original(self, data)

    with patch.object(type(real), "async_save", spy):
        yield setup_integration


async def _stored(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    return await ds.dashboard_store(hass, entry.entry_id).async_load() or {}


async def test_backup_is_saved_before_the_live_write(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    await ds.dashboard_store(hass, entry.entry_id).async_save(
        {"hash": "old", "version": "0.9", "language": "en"}
    )
    backend = FakeBackend(LIVE, calls)
    assert await ds.async_rebuild_dashboard(hass, entry, backend) is True
    assert calls == ["backup_save", "live_save"]
    backup = await ds.dashboard_backup_store(hass, entry.entry_id).async_load()
    assert backup["config"] == LIVE
    assert backup["version"] == "0.9"
    assert backup["stored_hash"] == "old"
    assert backup["saved_at"]


async def test_after_a_rebuild_the_state_is_managed_and_sync_is_unchanged(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    backend = FakeBackend(LIVE, calls)
    assert await ds.async_rebuild_dashboard(hass, entry, backend)
    stored = await _stored(hass, entry)
    assert stored["hash"] == ds.config_hash(backend.live)
    state = ds.dashboard_state(entry.runtime_data)
    assert state["state"] == "managed"
    assert state["stored_hash"] == state["live_hash"] == stored["hash"]
    assert state["stored_version"] == state["generated_version"] == stored["version"]
    assert state["backup_present"] is True
    # no repair about the dashboard is raised
    assert not [i for i in ir.async_get(hass).issues if "dashboard" in str(i)]

    integration_version = stored["version"]
    profile, resolver, _v, language = ds._sync_inputs(
        hass, entry, type("I", (), {"version": integration_version})()
    )
    info: dict[str, Any] = {}
    action = await ds.async_sync_dashboard(
        hass,
        entry.entry_id,
        enabled=True,
        profile=profile,
        version=integration_version,
        backend=backend,
        resolve=resolver,
        language=language,
        info=info,
    )
    assert action is ds.DashboardAction.UNCHANGED
    assert info["stored_version"] == integration_version


async def test_second_rebuild_keeps_only_the_last_backup(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    backend = FakeBackend(LIVE, calls)
    await ds.async_rebuild_dashboard(hass, entry, backend)
    generated = backend.live
    await ds.async_rebuild_dashboard(hass, entry, backend)
    backup = await ds.dashboard_backup_store(hass, entry.entry_id).async_load()
    assert backup["config"] == generated


async def test_no_live_config_means_no_backup(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    backend = FakeBackend(None, calls)
    assert await ds.async_rebuild_dashboard(hass, entry, backend)
    assert calls == ["live_save"]
    assert await ds.dashboard_backup_store(hass, entry.entry_id).async_load() is None


async def test_failed_write_keeps_backup_and_leaves_hash_and_state(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    await ds.dashboard_store(hass, entry.entry_id).async_save(
        {"hash": "old", "version": "0.9", "language": "en"}
    )
    ds._record_state(entry.runtime_data, True, ds.DashboardAction.UNCHANGED)
    backend = FakeBackend(LIVE, calls)
    backend.fail = True
    assert await ds.async_rebuild_dashboard(hass, entry, backend) is False
    assert (await _stored(hass, entry))["hash"] == "old"
    assert ds.dashboard_state(entry.runtime_data)["state"] == "managed"
    backup = await ds.dashboard_backup_store(hass, entry.entry_id).async_load()
    assert backup["config"] == LIVE


async def test_unavailable_backend_returns_false(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    class Gone(FakeBackend):
        async def async_load(self) -> dict[str, Any] | None:
            raise ds.DashboardUnavailable("no lovelace")

    assert await ds.async_rebuild_dashboard(hass, entry, Gone(None, calls)) is False
    assert calls == []


async def test_auto_dashboard_off_writes_nothing(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    entry.runtime_data.config = replace(entry.runtime_data.config, auto_dashboard=False)
    backend = FakeBackend(LIVE, calls)
    assert await ds.async_rebuild_dashboard(hass, entry, backend) is False
    assert calls == []
    assert await ds.dashboard_backup_store(hass, entry.entry_id).async_load() is None
    assert await _stored(hass, entry) == {}


async def test_rebuild_waits_for_a_running_sync(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    import asyncio

    backend = FakeBackend(LIVE, calls)
    async with ds._sync_lock(entry):
        task = hass.async_create_task(ds.async_rebuild_dashboard(hass, entry, backend))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert calls == []
        assert not task.done()
    assert await task is True
    assert calls == ["backup_save", "live_save"]


async def _open_step(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "advanced_menu"}
    )
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "dashboard_rebuild"}
    )


async def test_form_serialises_like_the_frontend_and_defaults_do_nothing(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await _open_step(hass, entry)
    assert result["type"] is FlowResultType.FORM
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )
    with patch.object(ds.LovelaceBackend, "async_save") as save:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
    save.assert_not_called()
    assert result["type"] is FlowResultType.MENU


async def test_confirm_rebuilds_and_keeps_options(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    before = dict(entry.options)
    result = await _open_step(hass, entry)
    with patch(
        "custom_components.alpha_ems_manager.config_flow.async_rebuild_dashboard",
        return_value=True,
    ) as rebuild:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"confirm": True}
        )
    rebuild.assert_awaited_once()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == before
    assert dict(entry.options) == before


async def test_failed_rebuild_shows_the_error(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    result = await _open_step(hass, entry)
    with patch(
        "custom_components.alpha_ems_manager.config_flow.async_rebuild_dashboard",
        return_value=False,
    ):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"confirm": True}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "rebuild_failed"}


async def test_auto_dashboard_off_shows_its_error(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    entry.runtime_data.config = replace(entry.runtime_data.config, auto_dashboard=False)
    result = await _open_step(hass, entry)
    with patch(
        "custom_components.alpha_ems_manager.config_flow.async_rebuild_dashboard"
    ) as rebuild:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"confirm": True}
        )
    rebuild.assert_not_called()
    assert result["errors"] == {"base": "auto_dashboard_off"}
    assert CONF_AUTO_DASHBOARD not in entry.options


async def test_diagnostics_show_the_dashboard_fields_and_backup(
    hass: HomeAssistant, entry: MockConfigEntry, calls: list[str]
) -> None:
    block = (await async_get_config_entry_diagnostics(hass, entry))["dashboard"]
    assert block["backup_present"] is False
    await ds.async_rebuild_dashboard(hass, entry, FakeBackend(LIVE, calls))
    block = (await async_get_config_entry_diagnostics(hass, entry))["dashboard"]
    for key in (
        "stored_hash",
        "live_hash",
        "generated_version",
        "stored_version",
        "language",
        "backup_saved_at",
    ):
        assert block[key]
    assert block["backup_present"] is True
    assert "config" not in block
    # Issue #3341: the backup content and its hash are exposed read-only.
    assert block["backup_config"] == LIVE
    assert block["backup_hash"] == config_hash(LIVE)


async def _diag_dashboard(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    return (await async_get_config_entry_diagnostics(hass, entry))["dashboard"]


async def _save_backup(hass: HomeAssistant, entry: MockConfigEntry, cfg: Any) -> None:
    await ds.dashboard_backup_store(hass, entry.entry_id).async_save(
        {"version": "1", "saved_at": "2026-01-01T00:00:00+00:00", "config": cfg}
    )


async def test_diagnostics_backup_absent_gives_none(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    block = await _diag_dashboard(hass, entry)
    assert block["backup_config"] is None
    assert block["backup_hash"] is None


async def test_diagnostics_backup_load_error_gives_none(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    store = type(ds.dashboard_backup_store(hass, entry.entry_id))
    with patch.object(store, "async_load", side_effect=OSError("boom")):
        block = await _diag_dashboard(hass, entry)
    assert block["backup_config"] is None
    assert block["backup_hash"] is None


async def test_diagnostics_backup_non_dict_config_gives_none(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    await _save_backup(hass, entry, ["not", "a", "dict"])
    block = await _diag_dashboard(hass, entry)
    assert block["backup_present"] is True
    assert block["backup_config"] is None
    assert block["backup_hash"] is None


async def test_diagnostics_backup_redacts_nested_secrets_keeps_hash(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    cfg = {
        "views": [
            {
                "title": "v",
                "cards": [
                    {
                        "type": "x",
                        "token": "t0",
                        "password": "p0",
                        "api_key": "k0",
                        "secret": "s0",
                        "email": "a@b.c",
                        "latitude": 1.5,
                        "longitude": 2.5,
                        "entsoe_token": "e0",
                        "nested": {"cards": [{"my_Password": "p1", "name": "ok"}]},
                    }
                ],
            }
        ]
    }
    await _save_backup(hass, entry, cfg)
    block = await _diag_dashboard(hass, entry)
    card = block["backup_config"]["views"][0]["cards"][0]
    for key in (
        "token",
        "password",
        "api_key",
        "secret",
        "email",
        "latitude",
        "longitude",
        "entsoe_token",
    ):
        assert card[key] == "**REDACTED**", key
    assert card["nested"]["cards"][0]["my_Password"] == "**REDACTED**"
    assert card["nested"]["cards"][0]["name"] == "ok"
    assert card["type"] == "x"
    assert block["backup_hash"] == config_hash(cfg)
    assert "t0" not in json.dumps(block)


def _sized(target: int) -> dict[str, Any]:
    base = {"pad": ""}
    over = target - len(json.dumps(base, sort_keys=True))
    return {"pad": "a" * over}


async def test_diagnostics_backup_at_cap_is_kept(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    cfg = _sized(_DASHBOARD_BACKUP_CAP_BYTES)
    await _save_backup(hass, entry, cfg)
    block = await _diag_dashboard(hass, entry)
    assert block["backup_config"] == cfg
    assert block["backup_hash"] == config_hash(cfg)


async def test_diagnostics_backup_over_cap_gives_marker_and_hash(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    cfg = _sized(_DASHBOARD_BACKUP_CAP_BYTES + 1)
    await _save_backup(hass, entry, cfg)
    block = await _diag_dashboard(hass, entry)
    assert block["backup_config"] == {
        "truncated": True,
        "size_bytes": _DASHBOARD_BACKUP_CAP_BYTES + 1,
        "cap_bytes": 204800,
    }
    assert block["backup_hash"] == config_hash(cfg)
    assert block["backup_present"] is True
