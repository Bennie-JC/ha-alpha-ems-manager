"""Option ``quarter_start_same_tick`` (#4795): replay of the 16:45:00-16:45:30 start.

Cause (27-12, beta.113): from a quarter start the physical tick returns
``skipped_awaiting_refresh`` until the boundary refresh has completed (#4400), and
that refresh takes about 30 s. A row already in the frozen schedule was therefore
acted on only at the next 30 s tick. Synthetic values, no household data.

Write order replayed at the boundary tick (refresh not yet completed):
  option off: no write at 16:45:00, first write only at 16:45:30
  option on:  row two's setpoint is written at 16:45:00, no stop, no restart
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_ENABLE,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.const import (
    CONF_QUARTER_START_SAME_TICK,
    DEFAULT_QUARTER_START_SAME_TICK,
    TICK_SKIPPED_AWAITING_REFRESH,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import install, quarter_at

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def test_option_is_off_by_default() -> None:
    assert DEFAULT_QUARTER_START_SAME_TICK is False
    assert CONF_QUARTER_START_SAME_TICK == "quarter_start_same_tick"
    assert SourceConfig.__dataclass_fields__["quarter_start_same_tick"].default is False


def _record_sends(coordinator) -> list:
    sent: list = []
    original = coordinator._async_send_locked

    async def recording(steps, **kwargs):
        sent.extend(steps)
        return await original(steps, **kwargs)

    coordinator._async_send_locked = recording
    return sent


async def _replay(coordinator, hass, surface, *, option, offset_s: int, back_to_back):
    """Tick ``offset_s`` after the 16:45 boundary, the boundary refresh not done."""
    first = quarter_at(16, 30, battery=2.0, authorised=2.0)
    install(coordinator, first)
    admitted = local(NORMAL, 16, 0)
    rows = [coordinator._plan.rows[0]]
    if back_to_back:
        rows.append(
            dataclasses.replace(
                rows[0],
                start=first.quarter_end,
                end=first.quarter_end + timedelta(minutes=15),
                battery_kwh=3.0,
                grid_authorised_kwh=3.0,
            )
        )
    coordinator._plan = dataclasses.replace(
        coordinator._plan, rows=tuple(rows), admitted_at=admitted
    )
    if option is not None:
        coordinator.config = dataclasses.replace(
            coordinator.config, quarter_start_same_tick=option
        )
    tick = local(NORMAL, 16, 45) + timedelta(seconds=offset_s)
    coordinator._last_start_write = tick - timedelta(seconds=600)
    # The boundary refresh is still running: it completes after the tick.
    coordinator._last_refresh_completed_at = local(NORMAL, 16, 44)
    coordinator._quarter = first
    coordinator._applied_setpoint_kw = 2.0
    sent = _record_sends(coordinator)
    surface.sent = sent
    await coordinator._async_physical_tick(tick)
    await hass.async_block_till_done()
    return sent


async def test_replay_option_on_writes_the_new_row_at_the_boundary_tick(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-2/AC-3: first write for the new quarter at 16:45:00, no stop between."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    sent = await _replay(
        coordinator, hass, live_surface, option=True, offset_s=0, back_to_back=True
    )
    assert coordinator._tick_outcome.reason != TICK_SKIPPED_AWAITING_REFRESH
    assert [x for x in sent if x.entity_id == DISPATCH_ENABLE] == []
    power = [x for x in sent if x.entity_id == DISPATCH_POWER]
    assert power, "row two's setpoint must be written in the boundary tick"
    assert coordinator._applied_setpoint_kw != 2.0


@pytest.mark.parametrize("option", [None, False])
async def test_replay_option_off_waits_until_the_next_tick(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    option,
) -> None:
    """The pre-fix behaviour: nothing at 16:45:00; the 16:45:30 tick writes."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    sent = await _replay(
        coordinator, hass, live_surface, option=option, offset_s=0, back_to_back=True
    )
    assert coordinator._tick_outcome.reason == TICK_SKIPPED_AWAITING_REFRESH
    assert [x for x in sent if x.entity_id == DISPATCH_POWER] == []
    assert coordinator._applied_setpoint_kw == 2.0


async def test_option_on_without_a_row_at_the_boundary_still_waits(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """Nothing in the frozen schedule starts at 16:45: the tick waits as before."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    await _replay(
        coordinator, hass, live_surface, option=True, offset_s=0, back_to_back=False
    )
    assert coordinator._tick_outcome.reason == TICK_SKIPPED_AWAITING_REFRESH


async def test_option_on_schedule_admitted_after_the_boundary_still_waits(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """A schedule admitted at or after the boundary is the refresh's to settle."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    first = quarter_at(16, 30, battery=2.0, authorised=2.0)
    install(coordinator, first)
    row_two = dataclasses.replace(
        coordinator._plan.rows[0],
        start=first.quarter_end,
        end=first.quarter_end + timedelta(minutes=15),
    )
    coordinator._plan = dataclasses.replace(
        coordinator._plan,
        rows=(coordinator._plan.rows[0], row_two),
        admitted_at=local(NORMAL, 16, 45),
    )
    coordinator.config = dataclasses.replace(
        coordinator.config, quarter_start_same_tick=True
    )
    coordinator._last_refresh_completed_at = local(NORMAL, 16, 44)
    assert coordinator._awaiting_boundary_refresh(local(NORMAL, 16, 45)) is True
