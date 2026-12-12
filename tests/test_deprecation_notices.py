"""One informational repair issue per deprecated sensor."""

from __future__ import annotations

import json
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems_runtime import (
    clear_deprecation_issues,
    sync_deprecation_issues,
)
from custom_components.alpha_ems_manager.ems_runtime.deprecation_notices import (
    DEPRECATED_SENSORS,
)

IDS = {f"deprecated_sensor_{key}" for key, _ in DEPRECATED_SENSORS}


def _ours(hass: HomeAssistant) -> dict:
    registry = ir.async_get(hass)
    return {
        issue_id: registry.async_get_issue(DOMAIN, issue_id)
        for issue_id in IDS
        if registry.async_get_issue(DOMAIN, issue_id) is not None
    }


def test_the_table_names_every_deprecated_sensor() -> None:
    assert dict(DEPRECATED_SENSORS) == {
        "learning_days": "learning_confidence",
        "forecast_error_yesterday": "forecast_error_7d",
        "ng_throughput_today": "battery_throughput",
    }


def issue_id_key(issue) -> str:
    return issue.issue_id.removeprefix("deprecated_sensor_")


async def test_one_informational_issue_per_sensor(hass: HomeAssistant) -> None:
    sync_deprecation_issues(hass, "e1")
    issues = _ours(hass)
    assert set(issues) == IDS
    for issue in issues.values():
        assert issue.is_fixable is False
        assert issue.severity == ir.IssueSeverity.WARNING
        expected = (
            "deprecated_sensor_energy"
            if issue_id_key(issue) == "ng_throughput_today"
            else "deprecated_sensor"
        )
        assert issue.translation_key == expected


async def test_repeated_sync_does_not_duplicate(hass: HomeAssistant) -> None:
    for _ in range(3):
        sync_deprecation_issues(hass, "e1")
    registry = ir.async_get(hass)
    count = sum(1 for key in registry.issues if key[0] == DOMAIN and key[1] in IDS)
    assert count == len(IDS)


async def test_clear_removes_every_issue(hass: HomeAssistant) -> None:
    sync_deprecation_issues(hass, "e1")
    clear_deprecation_issues(hass, "e1")
    assert _ours(hass) == {}


async def test_setup_creates_and_unload_clears(
    hass: HomeAssistant, setup_integration
) -> None:
    assert set(_ours(hass)) == IDS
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
        energy = data["issues"]["deprecated_sensor_energy"]
        assert "{sensor}" in energy["title"]
        assert "{replacement}" in energy["description"]
