"""The own floor hold never keeps a planned start refused by the cooldown (#2113).

Synthetic values only. The start cooldown refuses a start or a power increase
within a quarter of the previous start. Its anchor used to be the last control
write of any kind, and the EMS's own floor hold (its write, its renewal every
ten minutes, and the row-end stop and hold of the previous run) is a control
write. So while the floor hold was kept below the reserve, every planned
recovery charge start was refused ``cooldown`` and nothing ever charged.

Driven end to end: the real coordinator, the real authorisation and the real
staged send, against a control surface that answers what is written to it.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_POWER,
    plan_dispatch_floor_hold,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_COOLDOWN_SECONDS,
    CONTROL_STATE_EXECUTING,
    FLOOR_HOLD_RENEW_MINUTES,
    OWNERSHIP_FOREIGN,
    REFUSE_COOLDOWN,
    STOP_SCOPE_ROW,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
from .frank_capture import synthetic_day
from .test_beta24_live_charge import LiveSurface, charge_now_price, live_coordinator
from .test_economic_published import allow_trading

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: A synthetic rounded reserve floor the hold keeps.
FLOOR = 30


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def _coordinator(hass, config_data, frank, monkeypatch):
    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    # The battery sits below this floor: every hold write keeps it.
    monkeypatch.setattr(coordinator, "_held_floor_percent", lambda snapshot=None: FLOOR)
    monkeypatch.setattr(
        coordinator, "_floor_hold_needed_now", lambda floor, holding: True
    )
    return coordinator


def _snapshot(hass, coordinator):
    return coord_mod.read_snapshot(hass, options=coordinator._schedule_options)


async def _refresh(hass, coordinator, surface: LiveSurface, moment) -> dict:
    surface.at(moment)
    await refresh_at(coordinator, moment)
    await hass.async_block_till_done()
    return coordinator.control_report or {}


async def _hold(hass, coordinator, surface: LiveSurface, moment) -> None:
    """Write the own floor hold, as the enforcement does, at ``moment``."""
    surface.at(moment)
    assert await coordinator._async_write_floor_hold(
        plan_dispatch_floor_hold(FLOOR, 20), FLOOR, now=moment, verify=None
    )
    assert coordinator._floor_hold == (FLOOR, moment)


def _charge_writes(surface: LiveSurface, since: int) -> list[float]:
    return [
        float(call.data["value"])
        for call in surface.calls[since:]
        if call.data["entity_id"] == DISPATCH_POWER and float(call.data["value"]) < 0.0
    ]


def _assert_started(hass, report: dict, surface: LiveSurface, since: int) -> None:
    authorization = report.get("authorization") or {}
    assert authorization.get("refusal") != REFUSE_COOLDOWN, authorization
    assert authorization.get("authorized") is True, authorization
    # Stage one claimed the marker, stage two wrote the charge power.
    assert hass.states.get(BOOLEAN_EXECUTION_OWNER).state == "on"
    assert _charge_writes(surface, since), surface.calls[since:]
    assert report.get("state") == CONTROL_STATE_EXECUTING
    execution = report.get("execution") or {}
    assert (execution.get("ownership") or {}).get("state") != OWNERSHIP_FOREIGN


async def _admitted(hass, coordinator, surface: LiveSurface) -> None:
    """The two refreshes before the campaign's charge quarter: nothing armed."""
    for minute in (0, 15):
        report = await _refresh(hass, coordinator, surface, local(NORMAL, 10, minute))
        assert (report.get("authorization") or {}).get("authorized") is False
    assert coordinator.store.execution_record is None


#: The refresh whose charge the campaign starts.
START = local(NORMAL, 10, 30)


async def test_a_start_over_the_renewed_own_hold_is_not_refused_by_the_cooldown(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """The live shape: the hold is written and renewed, then the start comes."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    # beta.77.1: renewal is 1 minute after the write, so the write is later to keep
    # the renewed hold inside the cooldown of the start.
    written = local(NORMAL, 10, 16)
    await _hold(hass, coordinator, live_surface, written)
    renewed = written + timedelta(minutes=FLOOR_HOLD_RENEW_MINUTES)
    live_surface.at(renewed)
    await coordinator._async_renew_floor_hold(renewed, _snapshot(hass, coordinator))
    # The renewal landed: a hold write well within a cooldown of the start.
    assert coordinator._floor_hold == (FLOOR, renewed)
    assert coordinator._last_control_write == renewed
    assert (START - renewed).total_seconds() < CONTROL_COOLDOWN_SECONDS
    assert coordinator._last_control_power_kw is None  # so the charge is a start
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, START)
    _assert_started(hass, report, live_surface, since)
    assert coordinator.store.execution_record is not None


@pytest.mark.parametrize("previous_kw", [None, 1.0], ids=["unknown", "smaller"])
async def test_a_start_after_the_row_end_hold_is_not_refused_by_the_cooldown(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    previous_kw,
) -> None:
    """The previous run ends at its row end and holds the floor; the next starts.

    The row-end stop and hold land seconds after the quarter turned, and the next
    charge starts on the next refresh: well within a cooldown of the hold. The
    next charge is a start or an increase: the previous run's power is unknown
    (it is in memory only, as after the restart into a new release) or smaller.
    """
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    await _admitted(hass, coordinator, live_surface)
    report = await _refresh(hass, coordinator, live_surface, START)
    assert (report.get("authorization") or {}).get("authorized") is True
    row_end = local(NORMAL, 10, 45, 12)
    live_surface.at(row_end)
    assert await coordinator._async_stop_dispatch(
        row_end, _snapshot(hass, coordinator), "row", scope=STOP_SCOPE_ROW
    )
    assert coordinator._floor_hold == (FLOOR, row_end)
    assert coordinator._last_control_write == row_end
    coordinator._last_control_power_kw = previous_kw
    nxt = local(NORMAL, 11, 0, 5)
    assert (nxt - row_end).total_seconds() < CONTROL_COOLDOWN_SECONDS
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, nxt)
    _assert_started(hass, report, live_surface, since)


async def test_two_starts_within_a_quarter_are_still_refused_by_the_cooldown(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """Counter-proof: without a hold in between, the cooldown still holds."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    # No floor applies: the stop below returns to rest, no hold is written.
    monkeypatch.setattr(coordinator, "_held_floor_percent", lambda snapshot=None: None)
    await _admitted(hass, coordinator, live_surface)
    report = await _refresh(hass, coordinator, live_surface, START)
    assert (report.get("authorization") or {}).get("authorized") is True
    assert coordinator._last_start_write == START
    stop = START + timedelta(minutes=5)
    live_surface.at(stop)
    assert await coordinator._async_stop_dispatch(
        stop, _snapshot(hass, coordinator), "row", scope=STOP_SCOPE_ROW
    )
    assert coordinator._floor_hold is None
    # The stop is not a start: the anchor stays on the first start.
    assert coordinator._last_start_write == START
    coordinator._last_control_power_kw = None  # the second charge is a start
    since = len(live_surface.calls)
    second = START + timedelta(minutes=10)
    report = await _refresh(hass, coordinator, live_surface, second)
    assert (report.get("authorization") or {}).get("refusal") == REFUSE_COOLDOWN
    assert not _charge_writes(live_surface, since)
    # A quarter after the first start the same start is allowed again.
    later = START + timedelta(seconds=CONTROL_COOLDOWN_SECONDS)
    report = await _refresh(hass, coordinator, live_surface, later)
    assert (report.get("authorization") or {}).get("refusal") != REFUSE_COOLDOWN
