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

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_ENABLE,
    DISPATCH_POWER,
)
from custom_components.alpha_ems_manager.const import (
    CONF_QUARTER_HANDOVER_CONTINUES,
    DEFAULT_QUARTER_HANDOVER_CONTINUES,
    EXECUTION_INTENT_NET_EXPORT,
    TICK_HELD_RATE_BELOW_RESOLUTION,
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
    # Row one was running at 2 kW when the boundary passed.
    coordinator._applied_setpoint_kw = 2.0
    sent = _record_sends(coordinator)
    writes = len(sent)
    surface.sent = sent
    surface.calls_before = len(surface.calls)
    await coordinator._async_physical_tick(tick)
    await hass.async_block_till_done()
    return (
        coordinator._tick_outcome.reason,
        len(sent) - writes,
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


def _record_sends(coordinator) -> list:
    """Wrap the real send path: every step the coordinator sends is recorded."""
    sent: list = []
    original = coordinator._async_send_locked

    async def recording(steps, **kwargs):
        sent.extend(steps)
        return await original(steps, **kwargs)

    coordinator._async_send_locked = recording
    return sent


def _assert_handed_over_to_row_two(coordinator, surface) -> None:
    """No stop or restart write; row one's 2 kW is replaced by row two's setpoint.

    Row two is below the actuator's resolution, so its setpoint is zero: exactly
    one power step (value 0) is sent through the real write path, and the
    dispatch enable is never written.
    """
    steps = surface.sent
    assert [x for x in steps if x.entity_id == DISPATCH_ENABLE] == []
    power = [x for x in steps if x.entity_id == DISPATCH_POWER]
    assert [x.value for x in power] == [0.0]
    assert coordinator._applied_setpoint_kw == 0.0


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
    reason, _, _ = await _boundary(
        coordinator,
        hass,
        live_surface,
        option=True,
        successor_kwh=0.01,
        successor_executable=False,
        carried=carried,
    )
    assert reason == TICK_HELD_RATE_BELOW_RESOLUTION
    assert coordinator._carried is not None
    _assert_handed_over_to_row_two(coordinator, live_surface)


async def test_option_on_two_executable_rows_continue_on_row_two(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
) -> None:
    """AC-4: with an executable successor the run continues on row two.

    The fixture's owned run is a charge claim, which is the only intent the harness
    can own; an executable successor never reaches the hand-over helper, so this
    pins the ordinary roll with the option on: no stop, and the tick writes row
    two's setpoint instead of leaving row one's.
    """
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    first = quarter_at(20, 30, battery=2.0, authorised=2.0)
    install(coordinator, first)
    row_two = dataclasses.replace(
        coordinator._plan.rows[0],
        start=first.quarter_end,
        end=first.quarter_end + timedelta(minutes=15),
    )
    coordinator._plan = dataclasses.replace(
        coordinator._plan, rows=(coordinator._plan.rows[0], row_two)
    )
    coordinator.config = dataclasses.replace(
        coordinator.config, quarter_handover_continues=True
    )
    tick = local(NORMAL, *_NIGHT_TICK)
    coordinator._last_start_write = tick - timedelta(seconds=600)
    coordinator._last_refresh_completed_at = tick - timedelta(seconds=30)
    coordinator._quarter = first
    coordinator._applied_setpoint_kw = 0.5  # row one's stale setpoint
    before = len(live_surface.calls)

    await coordinator._async_physical_tick(tick)
    await hass.async_block_till_done()

    assert coordinator._tick_outcome.reason != TICK_STOPPED_QUARTER_EXPIRED
    assert coordinator._quarter.quarter_start == local(NORMAL, 20, 45)
    new = live_surface.calls[before:]
    assert [c for c in new if c.data["entity_id"] == DISPATCH_ENABLE] == []
    power = [c.data["value"] for c in new if c.data["entity_id"] == DISPATCH_POWER]
    assert len(power) == 1
    assert power[0] == coordinator._applied_setpoint_kw != 0.5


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


def _evening_export_plan(coordinator, first, *, boundary: tuple[int, int]):
    """Evening export 17:45-20:30 as live on 27-12: 11 consecutive discharge rows.

    The row starting at ``boundary`` is the one Stage A flagged not executable
    (below the minimum delivery); every other row is an ordinary 2 kWh export.
    """
    template = dataclasses.replace(
        coordinator._plan.rows[0], grid_export_target_kwh=2.0, battery_kwh=2.0
    )
    start = local(NORMAL, 17, 45)
    rows = []
    for i in range(11):
        opens = start + timedelta(minutes=15 * i)
        flagged = (opens.hour, opens.minute) == boundary
        rows.append(
            dataclasses.replace(
                template,
                start=opens,
                end=opens + timedelta(minutes=15),
                battery_kwh=0.01 if flagged else 2.0,
                grid_export_target_kwh=0.01 if flagged else 2.0,
                not_executable="below_minimum" if flagged else None,
            )
        )
    coordinator._plan = dataclasses.replace(
        coordinator._plan, rows=tuple(rows), intent=EXECUTION_INTENT_NET_EXPORT
    )


@pytest.mark.parametrize("carried", [True, False])
@pytest.mark.parametrize("boundary", [(18, 0), (18, 15)])
@pytest.mark.parametrize("option", [False, True])
async def test_replay_evening_export_stop_60s_after_boundary(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    option: bool,
    boundary: tuple[int, int],
    carried: bool,
) -> None:
    """Replay of 27-12: an evening export stopped ``quarter_expired`` 60 s after a
    boundary (18:00, 18:15) although the next row was a discharge row as well.

    Option off (beta.113 behaviour, asserted explicitly): the stop is written.
    Option on: no stop write, the run is handed over.
    """
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    prior = quarter_at(
        boundary[0],
        boundary[1],
        intent=EXECUTION_INTENT_NET_EXPORT,
        battery=2.0,
        authorised=0.0,
    )
    prior = dataclasses.replace(
        prior,
        quarter_start=prior.quarter_start - timedelta(minutes=15),
        quarter_end=prior.quarter_start,
    )
    install(coordinator, prior)
    _evening_export_plan(coordinator, prior, boundary=boundary)
    coordinator.config = dataclasses.replace(
        coordinator.config, quarter_handover_continues=option
    )
    tick = local(NORMAL, *boundary) + timedelta(seconds=60)
    coordinator._last_start_write = tick - timedelta(seconds=900)
    coordinator._last_refresh_completed_at = tick - timedelta(seconds=30)
    coordinator._quarter = prior if carried else None
    coordinator._applied_setpoint_kw = 2.0
    live_surface.sent = _record_sends(coordinator)
    writes = len(live_surface.sent)

    await coordinator._async_physical_tick(tick)
    await hass.async_block_till_done()

    if option:
        assert coordinator._tick_outcome.reason == TICK_HELD_RATE_BELOW_RESOLUTION
        _assert_handed_over_to_row_two(coordinator, live_surface)
    else:
        assert coordinator._tick_outcome.reason == TICK_STOPPED_QUARTER_EXPIRED
        assert len(live_surface.sent) > writes
