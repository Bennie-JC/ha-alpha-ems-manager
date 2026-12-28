"""Option ``quarter_handover_continues`` (#4776): evening discharge hand-over.

With the option off (the default) the stop sequence at a row boundary is exactly
beta.113's. With it on, an ended discharge row whose successor also discharges and
starts at the boundary hands over without a stop write. Everything else stops.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    CONF_QUARTER_HANDOVER_CONTINUES,
    DEFAULT_QUARTER_HANDOVER_CONTINUES,
    EXECUTION_INTENT_NET_EXPORT,
    TICK_SKIPPED_NO_QUARTER,
    TICK_STOPPED_QUARTER_EXPIRED,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import install, quarter_at

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: Night fixture: evening discharge 20:30-21:00, tick 60 s after the 20:45 boundary.
_NIGHT_TICK = (20, 46)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def test_option_default_is_off_and_absent_key_reads_as_default() -> None:
    assert DEFAULT_QUARTER_HANDOVER_CONTINUES is False
    assert CONF_QUARTER_HANDOVER_CONTINUES == "quarter_handover_continues"
    field = SourceConfig.__dataclass_fields__["quarter_handover_continues"]
    assert field.default is False


async def _boundary(
    coordinator,
    hass,
    surface,
    *,
    option: bool | None,
    successor_kwh: float | None,
    successor_executable: bool,
    carried: bool,
) -> tuple[str, int, bool]:
    """Run one tick 60 s after the 20:45 boundary; return (reason, writes, open)."""
    first = quarter_at(
        20, 30, intent=EXECUTION_INTENT_NET_EXPORT, battery=2.0, authorised=0.0
    )
    install(coordinator, first)
    rows = [coordinator._plan.rows[0]]
    if successor_kwh is not None:
        rows.append(
            dataclasses.replace(
                rows[0],
                start=first.quarter_end,
                end=first.quarter_end + timedelta(minutes=15),
                battery_kwh=successor_kwh,
                grid_export_target_kwh=successor_kwh,
                not_executable=None if successor_executable else "below_minimum",
            )
        )
    plan = dataclasses.replace(
        coordinator._plan, rows=tuple(rows), intent=EXECUTION_INTENT_NET_EXPORT
    )
    coordinator._plan = plan
    # Row one's export objective is its export target as well.
    rows[0] = dataclasses.replace(rows[0], grid_export_target_kwh=2.0)
    coordinator._plan = dataclasses.replace(plan, rows=tuple(rows))
    if option is not None:
        coordinator.config = dataclasses.replace(
            coordinator.config, quarter_handover_continues=option
        )
    tick = local(NORMAL, *_NIGHT_TICK)
    coordinator._last_start_write = tick - timedelta(seconds=600)
    # The boundary refresh has completed, so the tick works (#4400).
    coordinator._last_refresh_completed_at = tick - timedelta(seconds=30)
    coordinator._quarter = first if carried else None
    writes = len(surface.calls)
    await coordinator._async_physical_tick(tick)
    await hass.async_block_till_done()
    return (
        coordinator._tick_outcome.reason,
        len(surface.calls) - writes,
        coordinator._quarter is not None,
    )


@pytest.mark.parametrize("carried", [True, False])
@pytest.mark.parametrize("option", [None, False])
async def test_night_option_absent_and_default_give_the_same_stop_sequence(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    option,
    carried: bool,
) -> None:
    """AC-3/AC-6: absent and default (off) both stop, with the same writes."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    reason, writes, is_open = await _boundary(
        coordinator,
        hass,
        live_surface,
        option=option,
        successor_kwh=0.01,
        successor_executable=False,
        carried=carried,
    )
    assert reason == TICK_STOPPED_QUARTER_EXPIRED
    assert writes >= 1
    assert is_open is False
    assert coordinator.config.quarter_handover_continues is False


@pytest.mark.parametrize("carried", [True, False])
async def test_option_on_discharge_into_discharge_hands_over_without_a_stop(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    carried: bool,
) -> None:
    """AC-4: no stop write at the boundary, the run is not torn down."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    reason, writes, _ = await _boundary(
        coordinator,
        hass,
        live_surface,
        option=True,
        successor_kwh=0.01,
        successor_executable=False,
        carried=carried,
    )
    assert reason == TICK_SKIPPED_NO_QUARTER
    assert writes == 0
    assert coordinator._carried is not None


async def test_option_on_two_executable_discharge_rows_continue_on_row_two(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
) -> None:
    """AC-4: with an executable successor the run continues on row two."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    reason, _, is_open = await _boundary(
        coordinator,
        hass,
        live_surface,
        option=True,
        successor_kwh=2.0,
        successor_executable=True,
        carried=True,
    )
    assert reason != TICK_STOPPED_QUARTER_EXPIRED
    assert is_open is True
    assert coordinator._quarter.quarter_start == local(NORMAL, 20, 45)
    assert coordinator._quarter.battery_target_kwh == 2.0


@pytest.mark.parametrize("carried", [True, False])
@pytest.mark.parametrize("successor_kwh", [0.0, None])
async def test_option_on_non_discharge_successor_or_gap_still_stops(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    successor_kwh,
    carried: bool,
) -> None:
    """AC-5: a non-discharge row or a gap after a discharge row stops."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    reason, writes, is_open = await _boundary(
        coordinator,
        hass,
        live_surface,
        option=True,
        successor_kwh=successor_kwh,
        successor_executable=False,
        carried=carried,
    )
    assert reason == TICK_STOPPED_QUARTER_EXPIRED
    assert writes >= 1
    assert is_open is False
