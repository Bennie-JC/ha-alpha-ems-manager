"""One repair issue while the battery is owned manually or externally."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems_runtime import owner_notices
from custom_components.alpha_ems_manager.ems_runtime.owner_notices import (
    clear_owner_issues,
    sync_owner_issue,
)

SOURCE = "automation:input_boolean.test_family_a"


@pytest.fixture
def spies():
    with (
        patch.object(owner_notices.ir, "async_create_issue") as create,
        patch.object(owner_notices.ir, "async_delete_issue") as delete,
    ):
        yield create, delete


def test_external_creates_one_issue_with_the_placeholders(spies):
    create, _ = spies
    hass = MagicMock(data={})
    sync_owner_issue(hass, "e1", "external", SOURCE)
    assert create.call_count == 1
    args, kwargs = create.call_args
    assert args == (hass, DOMAIN, "battery_owner_external")
    assert kwargs["translation_key"] == "battery_owner"
    assert kwargs["translation_placeholders"] == {
        "state": "external",
        "source": SOURCE,
    }
    assert kwargs["is_fixable"] is False


def test_repeated_syncs_in_one_state_create_nothing_more(spies):
    create, _ = spies
    hass = MagicMock(data={})
    for _ in range(5):
        sync_owner_issue(hass, "e1", "external", SOURCE)
    assert create.call_count == 1


def test_external_to_manual_swaps_the_ids(spies):
    create, delete = spies
    hass = MagicMock(data={})
    sync_owner_issue(hass, "e1", "external", SOURCE)
    create.reset_mock()
    delete.reset_mock()
    sync_owner_issue(hass, "e1", "manual", None)
    assert create.call_args.args[2] == "battery_owner_manual"
    assert [c.args[2] for c in delete.call_args_list] == ["battery_owner_external"]


@pytest.mark.parametrize("state", ["automatic", "returning"])
def test_automatic_deletes_both(spies, state):
    _create, delete = spies
    hass = MagicMock(data={})
    sync_owner_issue(hass, "e1", "manual", None)
    delete.reset_mock()
    sync_owner_issue(hass, "e1", state, None)
    assert {c.args[2] for c in delete.call_args_list} == {
        "battery_owner_manual",
        "battery_owner_external",
    }
    # And a further call in the same state does nothing.
    delete.reset_mock()
    sync_owner_issue(hass, "e1", state, None)
    assert delete.call_count == 0


def test_clear_deletes_both_and_forgets_the_state(spies):
    create, delete = spies
    hass = MagicMock(data={})
    sync_owner_issue(hass, "e1", "external", SOURCE)
    delete.reset_mock()
    clear_owner_issues(hass, "e1")
    assert {c.args[2] for c in delete.call_args_list} == {
        "battery_owner_manual",
        "battery_owner_external",
    }
    create.reset_mock()
    sync_owner_issue(hass, "e1", "external", SOURCE)
    assert create.call_count == 1


async def test_unload_deletes_both_and_the_tick_creates_one(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
):
    with (
        patch.object(owner_notices.ir, "async_create_issue") as create,
        patch.object(owner_notices.ir, "async_delete_issue") as delete,
    ):
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        coord = mock_config_entry.runtime_data
        coord.battery_owner.observe(coord.hass.loop.time(), frozenset({SOURCE}))
        coord._step_battery_owner(reading=False)
        assert create.call_args.args[2] == "battery_owner_external"
        assert create.call_args.kwargs["translation_placeholders"]["source"] == SOURCE
        delete.reset_mock()
        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
        assert {c.args[2] for c in delete.call_args_list} >= {
            "battery_owner_manual",
            "battery_owner_external",
        }


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_both_translation_files_have_the_issue_keys(lang):
    path = (
        Path(__file__).parents[1]
        / "custom_components"
        / DOMAIN
        / "translations"
        / f"{lang}.json"
    )
    issue = json.loads(path.read_text(encoding="utf-8"))["issues"]["battery_owner"]
    assert issue["title"]
    assert "{state}" in issue["description"] and "{source}" in issue["description"]
