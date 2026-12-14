"""The control_mode option, its select mirror and its one-time migration."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from custom_components.alpha_ems_manager.const import (
    CONF_CONTROL_EXECUTION_ENABLED,
    CONF_CONTROL_MODE,
    CONTROL_MODE_ACTIVE,
    CONTROL_MODE_OFF,
    CONTROL_MODE_OPTIONS,
    CONTROL_MODE_SHADOW,
    CONTROL_MODE_TRIAL,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.outage.const import (
    CONF_OUTAGE_AUTOMATIC_CONTROL,
)
from custom_components.alpha_ems_manager.migration import map_control_mode
from custom_components.alpha_ems_manager.select import AlphaEmsControlModeSelect


def _coordinator(options: dict) -> SimpleNamespace:
    """A coordinator stand-in that runs the real ``set_control_mode``."""
    entry = SimpleNamespace(options=dict(options))
    hass = MagicMock()

    def update(target, *, options):
        target.options = dict(options)

    hass.config_entries.async_update_entry.side_effect = update
    coord = SimpleNamespace(
        entry=entry, hass=hass, control_mode=CONTROL_MODE_OFF, async_refresh=AsyncMock()
    )
    coord.set_control_mode = lambda mode: AlphaEmsCoordinator.set_control_mode(
        coord, mode
    )
    return coord


@pytest.fixture(autouse=True)
def _no_platform_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    """The coordinator-entity base wiring needs a real hass; skip just that."""

    async def noop(self) -> None:
        return None

    monkeypatch.setattr(CoordinatorEntity, "async_added_to_hass", noop)


def _select(coord: SimpleNamespace, restored: str | None) -> AlphaEmsControlModeSelect:
    select = object.__new__(AlphaEmsControlModeSelect)
    select.coordinator = coord
    select.async_write_ha_state = MagicMock()
    last = None if restored is None else SimpleNamespace(state=restored)

    async def get_last_state():
        return last

    select.async_get_last_state = get_last_state
    return select


def test_options_are_off_trial_active() -> None:
    assert CONTROL_MODE_OPTIONS == ("off", "trial", "active")
    select = _select(_coordinator({}), None)
    assert select._attr_options == ["off", "trial", "active"]


@pytest.mark.parametrize(
    ("restored", "executed", "expected"),
    [
        (None, None, "off"),
        ("off", True, "off"),
        ("unknown", True, "off"),
        ("shadow", None, "trial"),
        ("shadow", True, "trial"),
        ("trial", None, "trial"),
        ("active", True, "active"),
        ("active", False, "trial"),
        ("active", None, "trial"),
        ("active", "yes", "trial"),
    ],
)
def test_mapping_table_cell_by_cell(restored, executed, expected) -> None:
    options = {"other": 1}
    if executed is not None:
        options[CONF_CONTROL_EXECUTION_ENABLED] = executed
    new = map_control_mode(options, restored)
    assert new[CONF_CONTROL_MODE] == expected
    # control_mode is the only key that is added or rewritten.
    assert {k: v for k, v in new.items() if k != CONF_CONTROL_MODE} == options


@pytest.mark.parametrize(
    ("stored", "expected"),
    [("shadow", "trial"), ("trial", "trial"), ("active", "active"), ("x", "off")],
)
def test_a_stored_option_wins_over_the_restored_state(stored, expected) -> None:
    new = map_control_mode({CONF_CONTROL_MODE: stored}, "active")
    assert new[CONF_CONTROL_MODE] == expected


async def test_a_new_install_starts_off_and_persists_it() -> None:
    coord = _coordinator({})
    await _select(coord, None).async_added_to_hass()
    assert coord.control_mode == CONTROL_MODE_OFF
    assert coord.entry.options[CONF_CONTROL_MODE] == "off"


async def test_restored_shadow_without_option_becomes_trial() -> None:
    coord = _coordinator({})
    await _select(coord, "shadow").async_added_to_hass()
    assert coord.control_mode == CONTROL_MODE_TRIAL
    assert coord.entry.options[CONF_CONTROL_MODE] == "trial"


async def test_restored_active_needs_the_old_execution_flag() -> None:
    no_flag = _coordinator({})
    await _select(no_flag, "active").async_added_to_hass()
    assert no_flag.control_mode == CONTROL_MODE_TRIAL
    flagged = _coordinator({CONF_CONTROL_EXECUTION_ENABLED: True})
    await _select(flagged, "active").async_added_to_hass()
    assert flagged.control_mode == CONTROL_MODE_ACTIVE


async def test_the_option_is_read_first_and_the_restore_is_ignored() -> None:
    coord = _coordinator({CONF_CONTROL_MODE: "off"})
    await _select(coord, "active").async_added_to_hass()
    assert coord.control_mode == CONTROL_MODE_OFF


async def test_the_select_mirrors_and_writes_the_option() -> None:
    coord = _coordinator({})
    select = _select(coord, None)
    await select.async_select_option("active")
    assert coord.control_mode == "active"
    assert coord.entry.options[CONF_CONTROL_MODE] == "active"
    coord.async_refresh.assert_awaited_once()
    with pytest.raises(ValueError, match="unknown control mode"):
        await select.async_select_option("shadow")


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (CONTROL_MODE_SHADOW, "trial"),
        ("bogus", "off"),
        ("", "off"),
        ("trial", "trial"),
    ],
)
def test_set_control_mode_coerces(given, expected) -> None:
    coord = _coordinator({})
    coord.set_control_mode(given)
    assert coord.control_mode == expected
    assert coord.entry.options[CONF_CONTROL_MODE] == expected


@pytest.mark.parametrize("outage", [None, False])
def test_mode_changes_never_touch_other_options(outage) -> None:
    base = {"keep": 1}
    if outage is not None:
        base[CONF_OUTAGE_AUTOMATIC_CONTROL] = outage
    coord = _coordinator(base)
    coord.set_control_mode("active")
    assert {
        k: v for k, v in coord.entry.options.items() if k != CONF_CONTROL_MODE
    } == base
    assert coord.entry.options.get(CONF_OUTAGE_AUTOMATIC_CONTROL) is outage
    new = map_control_mode(base, "active")
    assert new.get(CONF_OUTAGE_AUTOMATIC_CONTROL) is outage
