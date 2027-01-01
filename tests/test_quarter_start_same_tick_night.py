"""Option ``quarter_start_same_tick`` (#4795): default-off night comparison.

Synthetic night fixture (evening quarters 20:30-21:00): the option absent and the
option at its default (False) must give the same executed rows, reserve and
inverter write sequence at the boundary tick.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    DEFAULT_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY,
    DEFAULT_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE,
    DEFAULT_QUARTER_START_SAME_TICK,
    TICK_SKIPPED_AWAITING_REFRESH,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import install, quarter_at

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


async def _night(coordinator, hass, surface, *, set_option: bool, offset_s: int):
    first = quarter_at(20, 30, battery=2.0, authorised=2.0)
    install(coordinator, first)
    row_two = dataclasses.replace(
        coordinator._plan.rows[0],
        start=first.quarter_end,
        end=first.quarter_end + timedelta(minutes=15),
        battery_kwh=3.0,
        grid_authorised_kwh=3.0,
    )
    coordinator._plan = dataclasses.replace(
        coordinator._plan,
        rows=(coordinator._plan.rows[0], row_two),
        admitted_at=local(NORMAL, 20, 0),
    )
    if set_option:
        coordinator.config = dataclasses.replace(
            coordinator.config, quarter_start_same_tick=DEFAULT_QUARTER_START_SAME_TICK
        )
    tick = local(NORMAL, 20, 45) + timedelta(seconds=offset_s)
    coordinator._last_start_write = tick - timedelta(seconds=600)
    coordinator._last_refresh_completed_at = local(NORMAL, 20, 44)
    coordinator._quarter = first
    coordinator._applied_setpoint_kw = 2.0
    sent: list = []
    original = coordinator._async_send_locked

    async def recording(steps, **kwargs):
        sent.extend(steps)
        return await original(steps, **kwargs)

    coordinator._async_send_locked = recording
    await coordinator._async_physical_tick(tick)
    await hass.async_block_till_done()
    return {
        "reason": coordinator._tick_outcome.reason,
        "writes": [(s.service, s.entity_id, s.value) for s in sent],
        "rows": [
            (r.start, r.end, r.battery_kwh, r.grid_authorised_kwh)
            for r in coordinator._plan.rows
        ],
        "reserve": getattr(coordinator._plan, "reserve", None),
        "setpoint": coordinator._applied_setpoint_kw,
    }


@pytest.mark.parametrize("set_option", [False, True])
@pytest.mark.parametrize("offset_s", [0, 30, 60])
async def test_night_option_absent_equals_default(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    offset_s: int,
    set_option: bool,
) -> None:
    """Option absent (False) and the explicit default (True) give the same run.

    Both must show the pre-change outcome: the boundary tick waits for the refresh,
    writes nothing, and leaves the executed rows, reserve and setpoint untouched.
    """
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    if not set_option:
        assert "quarter_start_same_tick" not in coordinator.entry.options
    out = await _night(
        coordinator, hass, live_surface, set_option=set_option, offset_s=offset_s
    )
    assert coordinator.config.quarter_start_same_tick is False
    assert out["reason"] == TICK_SKIPPED_AWAITING_REFRESH
    assert out["writes"] == []
    assert out["setpoint"] == 2.0
    assert [r[2] for r in out["rows"]] == [2.0, 3.0]
    assert out["reserve"] is None


@pytest.mark.parametrize("set_option", [False, True])
@pytest.mark.parametrize("offset_s", [0, 30, 60])
async def test_night_open_row_for_published_grid_charge_absent_equals_default(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    offset_s: int,
    set_option: bool,
) -> None:
    """P-2528: option absent and its default (off) give the pre-change night.

    Same rows, reserve and write sequence as the pre-change expectations of
    ``test_night_option_absent_equals_default``: nothing is written, the rows and
    setpoint are untouched.
    """
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    if set_option:
        coordinator.config = dataclasses.replace(
            coordinator.config,
            open_row_for_published_grid_charge=(
                DEFAULT_OPEN_ROW_FOR_PUBLISHED_GRID_CHARGE
            ),
        )
    else:
        assert "open_row_for_published_grid_charge" not in coordinator.entry.options
    out = await _night(
        coordinator, hass, live_surface, set_option=False, offset_s=offset_s
    )
    assert coordinator.config.open_row_for_published_grid_charge is False
    assert out["reason"] == TICK_SKIPPED_AWAITING_REFRESH
    assert out["writes"] == []
    assert out["setpoint"] == 2.0
    assert [r[2] for r in out["rows"]] == [2.0, 3.0]
    assert out["reserve"] is None


@pytest.mark.parametrize("set_option", [False, True])
@pytest.mark.parametrize("offset_s", [0, 30, 60])
async def test_night_open_row_after_campaign_boundary_absent_equals_default(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    offset_s: int,
    set_option: bool,
) -> None:
    """Option absent and its default (off) give the pre-change night."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    if set_option:
        coordinator.config = dataclasses.replace(
            coordinator.config,
            open_row_after_campaign_boundary=(DEFAULT_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY),
        )
    else:
        assert "open_row_after_campaign_boundary" not in coordinator.entry.options
    out = await _night(
        coordinator, hass, live_surface, set_option=False, offset_s=offset_s
    )
    assert coordinator.config.open_row_after_campaign_boundary is False
    assert out["reason"] == TICK_SKIPPED_AWAITING_REFRESH
    assert out["writes"] == []
    assert out["setpoint"] == 2.0
    assert [r[2] for r in out["rows"]] == [2.0, 3.0]
    assert out["reserve"] is None
