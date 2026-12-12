"""Config-entry minor migration (2, 1) -> (2, 3): the defaulted steering, legacy_dp retired."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_migrate_entry
from custom_components.alpha_ems_manager.config_flow import AlphaEmsConfigFlow
from custom_components.alpha_ems_manager.const import (
    CONF_STEERING,
    CONFIG_ENTRY_MINOR_VERSION,
    CONFIG_ENTRY_VERSION,
    DEFAULT_STEERING,
    DOMAIN,
    STEERING_ALPHAESS_OWN,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.history_store import ForecastHistoryStore
from custom_components.alpha_ems_manager.storage import LearningStore


DATA = {"name": "Home", "house_load_entity": "sensor.load"}
OPTIONS = {"control_horizon_minutes": 35, "custom": [1, 2]}


def _entry(hass, *, version=2, minor=1, data=None, options=None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=version,
        minor_version=minor,
        data=dict(DATA if data is None else data),
        options=dict(OPTIONS if options is None else options),
    )
    entry.add_to_hass(hass)
    return entry


def test_versions_are_declared() -> None:
    assert CONFIG_ENTRY_VERSION == 2
    assert CONFIG_ENTRY_MINOR_VERSION == 3
    assert AlphaEmsConfigFlow.VERSION == 2
    assert AlphaEmsConfigFlow.MINOR_VERSION == 3


async def test_2_1_migrates_to_2_3_and_preserves_everything(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, 3)
    assert dict(entry.data) == DATA
    assert dict(entry.options) == {**OPTIONS, CONF_STEERING: STEERING_EMS_LP}
    assert DEFAULT_STEERING == STEERING_EMS_LP


@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("legacy_dp", STEERING_EMS_LP),
        (STEERING_EMS_LP, STEERING_EMS_LP),
        (STEERING_ALPHAESS_OWN, STEERING_ALPHAESS_OWN),
        ("nonsense", "nonsense"),
    ],
)
async def test_2_2_steering_table(
    hass: HomeAssistant, stored: str, expected: str
) -> None:
    entry = _entry(hass, minor=2, options={**OPTIONS, CONF_STEERING: stored})
    assert await async_migrate_entry(hass, entry) is True
    assert (entry.version, entry.minor_version) == (2, 3)
    assert dict(entry.data) == DATA
    assert dict(entry.options) == {**OPTIONS, CONF_STEERING: expected}
    # A second pass changes nothing.
    assert await async_migrate_entry(hass, entry) is True
    assert dict(entry.options) == {**OPTIONS, CONF_STEERING: expected}


async def test_2_2_without_steering_stays_without_it(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=2)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 3
    assert dict(entry.options) == OPTIONS


async def test_existing_steering_is_kept(hass: HomeAssistant) -> None:
    entry = _entry(hass, options={CONF_STEERING: STEERING_EMS_LP})
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 3
    assert entry.options[CONF_STEERING] == STEERING_EMS_LP


async def test_migration_is_idempotent(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    assert await async_migrate_entry(hass, entry) is True
    snapshot = (dict(entry.data), dict(entry.options), entry.minor_version)
    assert await async_migrate_entry(hass, entry) is True
    assert (dict(entry.data), dict(entry.options), entry.minor_version) == snapshot


async def test_v1_is_still_refused(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    entry = _entry(hass, version=1, minor=1)
    with caplog.at_level(logging.ERROR):
        assert await async_migrate_entry(hass, entry) is False
    assert "cannot be converted to the version 2 model" in caplog.text
    assert CONF_STEERING not in entry.options
    assert entry.minor_version == 1


async def test_newer_major_returns_false(hass: HomeAssistant) -> None:
    entry = _entry(hass, version=3, minor=1)
    assert await async_migrate_entry(hass, entry) is False
    assert CONF_STEERING not in entry.options


async def test_newer_minor_is_left_unchanged(hass: HomeAssistant) -> None:
    entry = _entry(hass, minor=4)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 4
    assert dict(entry.data) == DATA
    assert dict(entry.options) == OPTIONS


async def test_migration_never_touches_the_stores(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    boom = AssertionError("store accessed during migration")
    with (
        patch.object(LearningStore, "__init__", side_effect=boom),
        patch.object(ForecastHistoryStore, "__init__", side_effect=boom),
        patch.object(LearningStore, "async_load", side_effect=boom, create=True),
        patch.object(LearningStore, "async_save", side_effect=boom, create=True),
        patch.object(ForecastHistoryStore, "async_load", side_effect=boom, create=True),
        patch.object(ForecastHistoryStore, "async_save", side_effect=boom, create=True),
    ):
        assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == 3
