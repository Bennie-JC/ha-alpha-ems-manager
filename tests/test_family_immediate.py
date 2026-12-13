"""A conflict family turning on mid-quarter stands the coordinator down at once."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from homeassistant.core import Context, HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_FORCE_EXPORT,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, frozen, local
from .test_beta24_live_charge import (
    LiveSurface,
    assert_full_charge_reset,
    live_coordinator,
    owned_live_charge,
    progress_of,
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

FAMILIES = (
    ("family_a", "input_boolean.test_family_a"),
    ("family_b", "input_boolean.test_family_b"),
    ("family_c", "input_boolean.test_family_c"),
)
COMPANIONS = ("input_boolean.test_family_a_hold",)


@pytest.fixture
async def coord(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
):
    """Set up the integration with invented family ids and return its coordinator."""
    with (
        patch.object(coordinator_module, "CONFLICTING_FAMILIES", FAMILIES),
        patch.object(coordinator_module, "CONFLICTING_COMPANIONS", COMPANIONS),
    ):
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        yield mock_config_entry.runtime_data


class _Gate:
    """Wrap ``async_refresh``: count calls and optionally hold the first one."""

    def __init__(self, coord, *, hold: bool = False) -> None:
        self.calls = 0
        self.release = asyncio.Event()
        if not hold:
            self.release.set()
        self._real = coord.async_refresh
        coord.async_refresh = self

    async def __call__(self) -> None:
        self.calls += 1
        await self.release.wait()
        await self._real()


async def _set(hass: HomeAssistant, entity_id: str, state: str) -> None:
    hass.states.async_set(entity_id, state, context=Context(user_id="test-user"))
    await hass.async_block_till_done()


async def test_the_first_on_transition_refreshes_at_once(hass: HomeAssistant, coord):
    gate = _Gate(coord, hold=True)
    await _set(hass, FAMILIES[0][1], "off")
    assert gate.calls == 0
    hass.states.async_set(FAMILIES[0][1], "on")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    # Started without waiting for any debounce cooldown.
    assert gate.calls == 1
    gate.release.set()
    await hass.async_block_till_done()


async def test_three_families_while_one_refresh_runs_give_two_in_total(
    hass: HomeAssistant, coord
):
    gate = _Gate(coord, hold=True)
    for _, eid in FAMILIES:
        await _set(hass, eid, "off")
    for _, eid in FAMILIES:
        hass.states.async_set(eid, "on")
        await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert gate.calls == 1
    gate.release.set()
    await hass.async_block_till_done()
    assert gate.calls == 2
    assert coord._family_refresh_running is False
    assert coord._family_refresh_pending is False


async def test_companion_on_and_family_off_trigger_no_refresh(
    hass: HomeAssistant, coord
):
    await _set(hass, FAMILIES[0][1], "on")
    gate = _Gate(coord)
    await _set(hass, COMPANIONS[0], "off")
    await _set(hass, COMPANIONS[0], "on")
    await _set(hass, FAMILIES[0][1], "off")
    await hass.async_block_till_done()
    assert gate.calls == 0


# == the real execution path: a run that arms, and one that is stood down ========


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


#: The LP route only steers on its third consecutive healthy solve, so the first
#: two quarters observe and the plan arms on the refresh after them.
WARMUPS = (local(NORMAL, 10, 0), local(NORMAL, 10, 15))
MOMENT = local(NORMAL, 10, 30)


async def _armable(hass, config_data, frank, live_surface):
    """Return a Live coordinator whose plan arms on a refresh at ``MOMENT``."""
    from .forecast_helpers import history_before, seed
    from .frank_capture import synthetic_day
    from .test_beta24_live_charge import charge_now_price
    from .test_economic_published import allow_trading

    coord = await live_coordinator(hass, config_data)
    seed(coord, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(coord, allow_grid_charging=True, allow_battery_export=True)
    for warmup in WARMUPS:
        live_surface.at(warmup)
        with frozen(warmup):
            await coord.async_refresh()
        await hass.async_block_till_done()
    live_surface.at(MOMENT)
    return coord


def _refresh_at_moment(coord, calls: list[int]) -> None:
    """Make every ``async_refresh`` run at the frozen instant and count it."""
    real = coord.async_refresh

    async def wrapped() -> None:
        calls.append(1)
        with frozen(MOMENT):
            await real()

    coord.async_refresh = wrapped


async def test_the_setup_arms_without_a_conflict(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    """Control: the same plan really arms when no family is on."""
    coord = await _armable(hass, config_data, frank, live_surface)
    select = patch.object(coord.ems_live, "select", wraps=coord.ems_live.select)
    with select as spy:
        with frozen(MOMENT):
            await coord.async_refresh()
        await hass.async_block_till_done()
    # The arming came from the LP route, not from a stubbed-out publication.
    assert spy.call_count >= 1
    assert coord.ems_live.source == "lp"
    assert DISPATCH_ENABLE in {c.data["entity_id"] for c in live_surface.calls}
    assert (coord.control_report or {}).get("authorization", {}).get("authorized")


async def test_family_on_runs_the_real_update_and_arms_nothing(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface
):
    coord = await _armable(hass, config_data, frank, live_surface)
    hass.states.async_set(BOOLEAN_FORCE_EXPORT, "off")
    await hass.async_block_till_done()
    refreshes: list[int] = []
    _refresh_at_moment(coord, refreshes)
    updates: list[int] = []
    real_update = coord._async_update_data

    async def update_spy():
        updates.append(1)
        return await real_update()

    with patch.object(coord, "_async_update_data", update_spy):
        hass.states.async_set(
            BOOLEAN_FORCE_EXPORT, "on", context=Context(user_id="test-user")
        )
        await hass.async_block_till_done()
        assert refreshes == [1]
        assert updates == [1]
    # The refresh saw the conflict and stood down: nothing was armed.
    written = {c.data["entity_id"] for c in live_surface.calls}
    assert DISPATCH_ENABLE not in written and DISPATCH_DURATION not in written
    report = coord.control_report or {}
    assert not (report.get("authorization") or {}).get("authorized")
    assert "force_export" in (report.get("device") or {}).get("conflicting_active", [])


async def test_a_reset_of_the_own_dispatch_still_runs_during_a_conflict(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface, monkeypatch
):
    coord = await owned_live_charge(hass, config_data, frank, live_surface)
    monkeypatch.setattr(
        type(coord), "_execution_progress", lambda self, run_id, plan: progress_of(999)
    )
    moment = local(NORMAL, 10, 45)
    live_surface.at(moment)
    real = coord.async_refresh

    async def wrapped() -> None:
        with frozen(moment):
            await real()

    coord.async_refresh = wrapped
    hass.states.async_set(BOOLEAN_FORCE_EXPORT, "off")
    await hass.async_block_till_done()
    live_surface.calls.clear()
    hass.states.async_set(
        BOOLEAN_FORCE_EXPORT, "on", context=Context(user_id="test-user")
    )
    await hass.async_block_till_done()
    report = coord.control_report or {}
    assert "force_export" in (report.get("device") or {}).get("conflicting_active", [])
    assert_full_charge_reset(hass, live_surface, report, reason="target_reached")
