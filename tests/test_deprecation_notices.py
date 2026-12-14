"""One informational repair issue per deprecated sensor."""

from __future__ import annotations

import json
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems_runtime import (
    clear_deprecation_issues,
    remove_retired_sensor_entries,
    sync_deprecation_issues,
)
from custom_components.alpha_ems_manager.ems_runtime.deprecation_notices import (
    DEPRECATED_SENSORS,
    RETIRED_SENSORS,
)

IDS = {f"deprecated_sensor_{key}" for key, _ in DEPRECATED_SENSORS}
RETIRED_IDS = {f"deprecated_sensor_{key}" for key in RETIRED_SENSORS}
#: What a bare installation raises: retired sensors only count while registered.
LIVE_IDS = IDS - RETIRED_IDS


def _ours(hass: HomeAssistant) -> dict:
    registry = ir.async_get(hass)
    return {
        issue_id: registry.async_get_issue(DOMAIN, issue_id)
        for issue_id in IDS
        if registry.async_get_issue(DOMAIN, issue_id) is not None
    }


def test_the_table_names_every_deprecated_sensor() -> None:
    assert dict(DEPRECATED_SENSORS) == {
        "learning_days": "forecast_error_trend_load",
        "forecast_error_yesterday": "forecast_reliability",
        "ng_throughput_today": "battery_throughput",
        "learning_confidence": "forecast_error_trend_load",
        "forecast_error_7d": "forecast_reliability",
        "dynamic_battery_reserve": "emergency_reserve_kwh",
    }
    assert {
        "learning_confidence",
        "forecast_error_7d",
        "ng_throughput_today",
        "learning_days",
        "forecast_error_yesterday",
        "dynamic_battery_reserve",
    } == RETIRED_SENSORS
    # No row of a still-live sensor points at a retired one.
    live = {k: v for k, v in DEPRECATED_SENSORS if k not in RETIRED_SENSORS}
    assert not set(live.values()) & RETIRED_SENSORS


def issue_id_key(issue) -> str:
    return issue.issue_id.removeprefix("deprecated_sensor_")


def _register(hass: HomeAssistant, entry_id: str, *keys: str) -> dict[str, str]:
    registry = er.async_get(hass)
    return {
        key: registry.async_get_or_create(
            "sensor", DOMAIN, f"{entry_id}_{key}", suggested_object_id=key
        ).entity_id
        for key in keys
    }


async def test_one_informational_issue_per_sensor(hass: HomeAssistant) -> None:
    _register(hass, "e1", *RETIRED_SENSORS)
    sync_deprecation_issues(hass, "e1")
    issues = _ours(hass)
    assert set(issues) == IDS
    for issue in issues.values():
        assert issue.is_fixable is False
        assert issue.severity == ir.IssueSeverity.WARNING
        key = issue_id_key(issue)
        expected = "retired_sensor" if key in RETIRED_SENSORS else "deprecated_sensor"
        assert issue.translation_key == expected
        assert (
            issue.translation_placeholders["replacement"]
            == dict(DEPRECATED_SENSORS)[key]
        )


async def test_no_issue_for_a_retired_sensor_that_is_not_registered(
    hass: HomeAssistant,
) -> None:
    sync_deprecation_issues(hass, "e1")
    assert set(_ours(hass)) == LIVE_IDS


async def test_only_the_registered_retired_sensor_gets_an_issue(
    hass: HomeAssistant,
) -> None:
    _register(hass, "e1", "learning_confidence")
    # An entity of another config entry does not count for this one.
    _register(hass, "other", "forecast_error_7d")
    sync_deprecation_issues(hass, "e1")
    assert set(_ours(hass)) == LIVE_IDS | {"deprecated_sensor_learning_confidence"}


async def test_the_issue_goes_when_the_entity_leaves_the_registry(
    hass: HomeAssistant,
) -> None:
    entities = _register(hass, "e1", "learning_confidence")
    sync_deprecation_issues(hass, "e1")
    assert "deprecated_sensor_learning_confidence" in _ours(hass)
    er.async_get(hass).async_remove(entities["learning_confidence"])
    sync_deprecation_issues(hass, "e1")
    assert set(_ours(hass)) == LIVE_IDS


async def test_upgrade_removes_retired_entries_and_keeps_the_rest(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    """An entry that holds the old entities: retired ones go, the rest stays."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    mock_config_entry.add_to_hass(hass)
    registry = er.async_get(hass)
    entry_id = mock_config_entry.entry_id
    keys = (*sorted(RETIRED_SENSORS), "expected_house_load_today")
    before = {
        key: registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{entry_id}_{key}",
            config_entry=mock_config_entry,
            suggested_object_id=f"alpha_ems_{key}",
        )
        for key in keys
    }
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    # The retired entries are removed at setup, so only the live notices remain.
    assert set(_ours(hass)) == LIVE_IDS
    for key, old in before.items():
        kept = registry.async_get(old.entity_id)
        if key in RETIRED_SENSORS:
            assert kept is None
        else:
            assert kept is not None and kept.unique_id == f"{entry_id}_{key}"
    # The live sensors of the entry are still registered next to the old entries.
    assert registry.async_get_entity_id(
        "sensor", DOMAIN, f"{entry_id}_expected_house_load_today"
    )


async def test_cleanup_removes_only_this_entries_retired_sensors(
    hass: HomeAssistant,
) -> None:
    registry = er.async_get(hass)
    mine = _register(hass, "e1", *RETIRED_SENSORS)
    other_sensor = _register(hass, "e1", "expected_house_load_today")
    foreign = _register(hass, "other", *RETIRED_SENSORS)
    # Same unique id on another platform is not ours to remove.
    number = registry.async_get_or_create(
        "number", DOMAIN, "e1_learning_confidence"
    ).entity_id
    await remove_retired_sensor_entries(hass, "e1")
    assert all(registry.async_get(e) is None for e in mine.values())
    for entity_id in (*other_sensor.values(), *foreign.values(), number):
        assert registry.async_get(entity_id) is not None
    snapshot = set(registry.entities)
    await remove_retired_sensor_entries(hass, "e1")
    assert set(registry.entities) == snapshot


async def test_cleanup_before_sync_leaves_no_retired_issue_only_live_ones(
    hass: HomeAssistant,
) -> None:
    _register(hass, "e1", *RETIRED_SENSORS)
    sync_deprecation_issues(hass, "e1")
    assert set(_ours(hass)) >= RETIRED_IDS
    await remove_retired_sensor_entries(hass, "e1")
    sync_deprecation_issues(hass, "e1")
    assert set(_ours(hass)) == LIVE_IDS


async def test_repeated_sync_does_not_duplicate(hass: HomeAssistant) -> None:
    _register(hass, "e1", *RETIRED_SENSORS)
    for _ in range(3):
        sync_deprecation_issues(hass, "e1")
    registry = ir.async_get(hass)
    count = sum(1 for key in registry.issues if key[0] == DOMAIN and key[1] in IDS)
    assert count == len(IDS)


async def test_clear_removes_every_issue(hass: HomeAssistant) -> None:
    _register(hass, "e1", *RETIRED_SENSORS)
    sync_deprecation_issues(hass, "e1")
    clear_deprecation_issues(hass, "e1")
    assert _ours(hass) == {}


async def test_setup_creates_and_unload_clears(
    hass: HomeAssistant, setup_integration
) -> None:
    assert set(_ours(hass)) == LIVE_IDS
    await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert _ours(hass) == {}


def test_both_translations_carry_the_issue_text() -> None:
    root = Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    for lang in ("en", "nl"):
        data = json.loads((root / "translations" / f"{lang}.json").read_text())
        issue = data["issues"]["deprecated_sensor"]
        for field in (issue["title"], issue["description"]):
            assert "{sensor}" in field or "{replacement}" in field
        assert "{replacement}" in issue["description"]
        retired = data["issues"]["retired_sensor"]
        assert "{sensor}" in retired["title"]
        assert "{sensor}" in retired["description"]
        assert "{replacement}" in retired["description"]


_NO_DASHBOARD = (
    "custom_components.alpha_ems_manager.ems_runtime.dashboard_sync."
    "LovelaceBackend.async_load"
)
_HELPERS = {
    "automation": "homeassistant.components.automation.automations_with_entity",
    "script": "homeassistant.components.script.scripts_with_entity",
    "scene": "homeassistant.components.homeassistant.scene.scenes_with_entity",
}


def _patch_refs(stack, *, users=(), dashboard=None, helper_error=None):
    """Patch the reference sources; ``users`` names the helpers that report a hit."""
    for name, target in _HELPERS.items():
        if helper_error is not None:
            stack.enter_context(patch(target, side_effect=helper_error))
        else:
            hit = ["x.synthetic"] if name in users else []
            stack.enter_context(patch(target, return_value=hit))
    stack.enter_context(patch(_NO_DASHBOARD, return_value=dashboard))


@pytest.mark.parametrize("user", ["automation", "script", "scene"])
async def test_referenced_retired_sensor_keeps_entry_and_notice(
    hass: HomeAssistant, user: str
) -> None:
    registry = er.async_get(hass)
    mine = _register(hass, "e1", *RETIRED_SENSORS)
    with ExitStack() as stack:
        _patch_refs(stack, users=(user,))
        await remove_retired_sensor_entries(hass, "e1")
    assert all(registry.async_get(e) is not None for e in mine.values())
    sync_deprecation_issues(hass, "e1")
    assert set(_ours(hass)) >= RETIRED_IDS


async def test_dashboard_reference_keeps_only_the_referenced_entry(
    hass: HomeAssistant,
) -> None:
    registry = er.async_get(hass)
    mine = _register(hass, "e1", *RETIRED_SENSORS)
    kept_key = sorted(RETIRED_SENSORS)[0]
    config = {"views": [{"cards": [{"entity": mine[kept_key]}]}]}
    with ExitStack() as stack:
        _patch_refs(stack, dashboard=config)
        await remove_retired_sensor_entries(hass, "e1")
    for key, entity_id in mine.items():
        assert (registry.async_get(entity_id) is not None) == (key == kept_key)
    sync_deprecation_issues(hass, "e1")
    assert f"deprecated_sensor_{kept_key}" in _ours(hass)


async def test_unreferenced_retired_sensor_is_removed_and_idempotent(
    hass: HomeAssistant,
) -> None:
    registry = er.async_get(hass)
    mine = _register(hass, "e1", *RETIRED_SENSORS)
    with ExitStack() as stack:
        _patch_refs(stack, dashboard={"views": []})
        await remove_retired_sensor_entries(hass, "e1")
        snapshot = set(registry.entities)
        await remove_retired_sensor_entries(hass, "e1")
    assert all(registry.async_get(e) is None for e in mine.values())
    assert set(registry.entities) == snapshot


async def test_error_in_reference_check_keeps_entry(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    mine = _register(hass, "e1", *RETIRED_SENSORS)
    with ExitStack() as stack:
        _patch_refs(stack, helper_error=RuntimeError("boom"))
        await remove_retired_sensor_entries(hass, "e1")
    assert all(registry.async_get(e) is not None for e in mine.values())


async def test_error_in_dashboard_read_keeps_entry(hass: HomeAssistant) -> None:
    registry = er.async_get(hass)
    mine = _register(hass, "e1", *RETIRED_SENSORS)
    with ExitStack() as stack:
        _patch_refs(stack)
        stack.enter_context(patch(_NO_DASHBOARD, side_effect=ValueError("bad")))
        await remove_retired_sensor_entries(hass, "e1")
    assert all(registry.async_get(e) is not None for e in mine.values())


@pytest.mark.parametrize("key", ["learning_days", "forecast_error_yesterday"])
async def test_the_retired_2026_sensors_are_removed_or_kept_by_reference(
    hass: HomeAssistant, key: str
) -> None:
    """``learning_days`` and ``forecast_error_yesterday`` follow the retired path.

    Unreferenced, the registry entry and the notice go; referenced, both stay,
    and the notice names the replacement.
    """
    assert key in RETIRED_SENSORS
    registry = er.async_get(hass)
    entity_id = _register(hass, "e1", key)[key]
    with ExitStack() as stack:
        _patch_refs(stack, users=("automation",))
        await remove_retired_sensor_entries(hass, "e1")
    assert registry.async_get(entity_id) is not None
    sync_deprecation_issues(hass, "e1")
    issue = _ours(hass)[f"deprecated_sensor_{key}"]
    assert issue.translation_key == "retired_sensor"
    assert (
        issue.translation_placeholders["replacement"] == dict(DEPRECATED_SENSORS)[key]
    )
    with ExitStack() as stack:
        _patch_refs(stack)
        await remove_retired_sensor_entries(hass, "e1")
    assert registry.async_get(entity_id) is None
    sync_deprecation_issues(hass, "e1")
    assert f"deprecated_sensor_{key}" not in _ours(hass)


async def test_dynamic_battery_reserve_is_removed_once_without_a_notice(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
) -> None:
    """The 2.9 migration drops the row, so setup raises no retired-sensor notice."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(mock_config_entry, minor_version=8)
    registry = er.async_get(hass)
    entry_id = mock_config_entry.entry_id
    row = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry_id}_dynamic_battery_reserve",
        config_entry=mock_config_entry,
        suggested_object_id="alpha_ems_dynamic_battery_reserve",
    )
    assert await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(row.entity_id) is None
    assert "deprecated_sensor_dynamic_battery_reserve" not in {
        issue_id for (_, issue_id) in ir.async_get(hass).issues
    }
