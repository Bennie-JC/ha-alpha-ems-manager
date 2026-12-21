"""The fixable dashboard_outdated repair and its DashboardRebuildRepairFlow."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import voluptuous_serialize
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.json import json_dumps
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.dashboard.ownership import DashboardAction
from custom_components.alpha_ems_manager.ems_runtime import dashboard_sync as ds
from custom_components.alpha_ems_manager.repairs import (
    DashboardRebuildRepairFlow,
    async_create_fix_flow,
)

LIVE = {"views": [{"title": "My own view", "cards": []}]}


class FakeBackend:
    def __init__(self, live: dict[str, Any] | None) -> None:
        self.live = live
        self.fail = False

    async def async_load(self) -> dict[str, Any] | None:
        return self.live

    async def async_save(self, config: dict[str, Any]) -> None:
        if self.fail:
            raise OSError("disk full")
        self.live = config


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> Any:
    return ir.async_get(hass).async_get_issue(
        DOMAIN, ds.dashboard_outdated_issue_id(entry.entry_id)
    )


async def _sync(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    action: DashboardAction | None,
    stored: str | None,
    generated: str = "2.0",
) -> None:
    async def fake(*_a: Any, info: dict[str, Any], **_k: Any) -> Any:
        info.update(stored_version=stored, generated_version=generated)
        return action

    with patch.object(ds, "async_sync_dashboard", fake):
        await ds.async_run_dashboard_sync(hass, entry)


async def test_owner_modified_with_a_different_version_raises_a_fixable_issue(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await _sync(hass, setup_integration, DashboardAction.OWNER_MODIFIED, "1.0")
    issue = _issue(hass, setup_integration)
    assert issue is not None
    assert issue.is_fixable is True
    assert issue.translation_key == "dashboard_outdated"
    assert issue.data == {"entry_id": setup_integration.entry_id}
    assert issue.severity == ir.IssueSeverity.WARNING


async def test_missing_stored_version_counts_as_differing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await _sync(hass, setup_integration, DashboardAction.OWNER_MODIFIED, None)
    assert _issue(hass, setup_integration) is not None


@pytest.mark.parametrize(
    ("action", "stored"),
    [
        (DashboardAction.OWNER_MODIFIED, "2.0"),
        (DashboardAction.UPDATE, "1.0"),
        (DashboardAction.UNCHANGED, "2.0"),
        (None, "1.0"),
    ],
)
async def test_other_cases_raise_nothing_and_remove_an_existing_issue(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    action: DashboardAction | None,
    stored: str,
) -> None:
    await _sync(hass, setup_integration, DashboardAction.OWNER_MODIFIED, "1.0")
    assert _issue(hass, setup_integration) is not None
    await _sync(hass, setup_integration, action, stored)
    assert _issue(hass, setup_integration) is None


async def test_stale_cleanup_keeps_outdated_and_removes_legacy(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await _sync(hass, setup_integration, DashboardAction.OWNER_MODIFIED, "1.0")
    legacy = ds.dashboard_issue_id(setup_integration.entry_id)
    ir.async_create_issue(
        hass,
        DOMAIN,
        legacy,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="dashboard_modified",
    )
    ds.clear_stale_dashboard_issues(hass)
    assert ir.async_get(hass).async_get_issue(DOMAIN, legacy) is None
    assert _issue(hass, setup_integration) is not None


async def test_stale_cleanup_is_the_first_call_of_a_sync(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    order: list[str] = []
    with (
        patch.object(
            ds, "clear_stale_dashboard_issues", lambda _h: order.append("clear")
        ),
        patch.object(
            ds, "_run_locked", AsyncMock(side_effect=lambda *a: order.append("run"))
        ),
    ):
        await ds.async_run_dashboard_sync(hass, setup_integration)
    assert order == ["clear", "run"]


async def test_unload_clears_both_issue_ids(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await _sync(hass, setup_integration, DashboardAction.OWNER_MODIFIED, "1.0")
    legacy = ds.dashboard_issue_id(setup_integration.entry_id)
    ir.async_create_issue(
        hass,
        DOMAIN,
        legacy,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="dashboard_modified",
    )
    ds.clear_dashboard_issue(hass, setup_integration.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, legacy) is None
    assert _issue(hass, setup_integration) is None


async def _start(
    hass: HomeAssistant, entry: MockConfigEntry, backend: FakeBackend
) -> Any:
    await _sync(hass, entry, DashboardAction.OWNER_MODIFIED, "1.0")
    issue = _issue(hass, entry)
    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    assert isinstance(flow, DashboardRebuildRepairFlow)
    flow.hass = hass
    flow.handler = DOMAIN
    return flow


async def test_form_serialises_like_the_frontend(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    flow = await _start(hass, setup_integration, FakeBackend(LIVE))
    result = await flow.async_step_init()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "confirm"
    json_dumps(
        voluptuous_serialize.convert(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    )


async def test_confirm_rebuilds_with_backup_removes_issue_keeps_options(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    backend = FakeBackend(LIVE)
    flow = await _start(hass, setup_integration, backend)
    options = dict(setup_integration.options)
    with patch.object(ds, "LovelaceBackend", lambda _h: backend):
        result = await flow.async_step_confirm({})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert backend.live != LIVE
    backup = await ds.dashboard_backup_store(
        hass, setup_integration.entry_id
    ).async_load()
    assert backup["config"] == LIVE
    assert _issue(hass, setup_integration) is None
    assert dict(setup_integration.options) == options


async def test_failed_rebuild_aborts_and_keeps_issue_and_backup(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    backend = FakeBackend(LIVE)
    backend.fail = True
    flow = await _start(hass, setup_integration, backend)
    with patch.object(ds, "LovelaceBackend", lambda _h: backend):
        result = await flow.async_step_confirm({})
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "rebuild_failed"
    assert _issue(hass, setup_integration) is not None
    backup = await ds.dashboard_backup_store(
        hass, setup_integration.entry_id
    ).async_load()
    assert backup["config"] == LIVE
    assert ds.dashboard_state(setup_integration.runtime_data)["state"] == (
        "user_modified"
    )


async def test_unknown_entry_aborts_and_no_notification_is_created(
    hass: HomeAssistant,
) -> None:
    flow = await async_create_fix_flow(
        hass, "dashboard_outdated_nope", {"entry_id": "nope"}
    )
    flow.hass = hass
    result = await flow.async_step_init()
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "entry_not_found"
    assert not hass.states.async_entity_ids("persistent_notification")


def test_translations_exist_in_en_and_nl() -> None:
    import json
    from pathlib import Path

    base = Path(ds.__file__).parents[1] / "translations"
    for lang in ("en", "nl"):
        issue = json.loads((base / f"{lang}.json").read_text())["issues"][
            "dashboard_outdated"
        ]
        assert issue["title"]
        confirm = issue["fix_flow"]["step"]["confirm"]
        assert confirm["title"] and confirm["description"]
        assert set(issue["fix_flow"]["abort"]) == {"entry_not_found", "rebuild_failed"}
