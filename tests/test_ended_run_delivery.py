"""An ended run publishes the energy it delivered, not a permanent zero (#2113).

Synthetic values only. ``execution.carried.last_ended`` takes its figures from
the ``_completed_quarters`` row inside the ended run's window. A carried run
executed without an admitted quarter never gets such a row, so its record stayed
``pending_completed_quarters_row`` with ``battery_realized_kwh`` 0.0 for good,
while ``execution.progress`` had measured the delivery and the state of charge
had risen. Without a row the record now carries the run's own measured delivery,
the figure ``execution.progress`` published for it when it ended.

Driven end to end: the real coordinator ends the run on its window end
(``window_ended``) and the next refresh admits the next run.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import EXECUTION_STOP_WINDOW_ENDED
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import BATTERY_POWER, BATTERY_SOC, set_sensor
from .forecast_helpers import NORMAL, history_before, local, refresh_at, seed
from .frank_capture import synthetic_day
from .test_beta24_live_charge import LiveSurface, charge_now_price, live_coordinator
from .test_economic_published import allow_trading

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: Synthetic charging power and state of charge before and after the run.
CHARGE_W = 2000
SOC_BEFORE = 55
SOC_AFTER = 57


async def _coordinator(hass, config_data, frank, monkeypatch):
    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    return coordinator


async def _refresh(hass, coordinator, surface: LiveSurface, moment) -> dict:
    surface.at(moment)
    await refresh_at(coordinator, moment)
    await hass.async_block_till_done()
    return coordinator.control_report or {}


async def _admitted(hass, coordinator, surface: LiveSurface) -> None:
    """The two refreshes before the campaign's charge quarter: nothing armed."""
    for minute in (0, 15):
        report = await _refresh(hass, coordinator, surface, local(NORMAL, 10, minute))
        assert (report.get("authorization") or {}).get("authorized") is False
    assert coordinator.store.execution_record is None


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def _run_to_its_window_end(hass, config_data, frank, monkeypatch, surface):
    """Start a charge at 10:41, measure it, and end it at its 10:45 window end."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    set_sensor(hass, BATTERY_SOC, SOC_BEFORE, "%", "battery")
    await _admitted(hass, coordinator, surface)
    report = await _refresh(hass, coordinator, surface, local(NORMAL, 10, 41))
    assert (report.get("authorization") or {}).get("authorized") is True
    carried = coordinator._carried
    assert carried is not None
    # A run planned for this one quarter window only.
    coordinator._carried = dataclasses.replace(
        carried,
        target=dataclasses.replace(carried.target, window_end=local(NORMAL, 10, 45)),
    )
    set_sensor(hass, BATTERY_POWER, -CHARGE_W, "W", "power")
    assert coordinator._canonical_battery_power_w() == CHARGE_W  # charging
    for minute in range(41, 46):
        coordinator._sample(local(NORMAL, 10, minute))
    set_sensor(hass, BATTERY_SOC, SOC_AFTER, "%", "battery")
    report = await _refresh(hass, coordinator, surface, local(NORMAL, 10, 45, 5))
    assert coordinator._last_ended["run_id"] == carried.run_id
    return coordinator, report, carried


def _execution(report: dict) -> dict:
    return report.get("execution") or {}


async def test_a_run_ended_by_its_window_publishes_its_delivered_energy(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """Red on main: ``battery_realized_kwh`` 0.0 and ``pending`` for good."""
    coordinator, report, _run = await _run_to_its_window_end(
        hass, config_data, frank, monkeypatch, live_surface
    )
    execution = _execution(report)
    carried = execution["carried"]
    assert carried["ended_reason"] == EXECUTION_STOP_WINDOW_ENDED
    # No quarter row covers the run: it was executed without an admitted quarter.
    assert not coordinator._completed_quarters
    delivered = execution["progress"]["battery_realized_kwh"]
    assert delivered > 0.0
    ended = carried["last_ended"]
    assert ended["reason"] == EXECUTION_STOP_WINDOW_ENDED
    assert ended["battery_realized_kwh"] == pytest.approx(delivered, abs=1e-3)
    assert ended["remaining_battery_kwh"] == pytest.approx(
        ended["battery_target_kwh"] - delivered, abs=1e-3
    )
    assert ended["figures_source"] == "run_progress"
    assert ended["run_realized_kwh"] == pytest.approx(delivered, abs=1e-3)
    assert ended["run_realized_basis"] is not None

    # The next refresh admits the next run; the ended run's figure stays.
    report = await _refresh(hass, coordinator, live_surface, local(NORMAL, 10, 46))
    later = _execution(report)["carried"]["last_ended"]
    assert later["run_id"] == ended["run_id"]
    assert later["battery_realized_kwh"] == pytest.approx(delivered, abs=1e-3)
    assert later["figures_source"] == "run_progress"


async def test_a_quarter_row_inside_the_window_still_wins(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """Counter-proof: a recorded quarter row stays the source of the figures."""
    coordinator, report, _run = await _run_to_its_window_end(
        hass, config_data, frank, monkeypatch, live_surface
    )
    ended = _execution(report)["carried"]["last_ended"]
    coordinator._completed_quarters.append(
        {
            "quarter_start": ended["window_start"],
            "quarter_end": ended["window_end"],
            "planned_battery_kwh": 0.5,
            "realized_battery_kwh": 0.3,
        }
    )
    record = coordinator._ended_run_record()
    assert record["figures_source"] == "completed_quarters"
    assert record["battery_realized_kwh"] == pytest.approx(0.3)
    assert record["remaining_battery_kwh"] == pytest.approx(0.2)


async def test_an_unmeasured_run_stays_pending(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """Counter-proof: nothing measured is not published as a measured zero."""
    coordinator, _report, run = await _run_to_its_window_end(
        hass, config_data, frank, monkeypatch, live_surface
    )
    assert coordinator._execution_run == run.run_id
    # No power series and no plan state: no basis for any figure at all.
    coordinator._battery_charge_accumulator = None
    coordinator._execution_closed_kwh = 0.0

    coordinator._remember_ended_run(
        EXECUTION_STOP_WINDOW_ENDED, run, None, local(NORMAL, 10, 50)
    )

    assert coordinator._last_ended["run_realized_kwh"] is None
    assert coordinator._last_ended["run_realized_basis"] is None
    record = coordinator._ended_run_record()
    assert record["figures_source"] == "pending_completed_quarters_row"
    assert record["battery_realized_kwh"] == 0.0


async def test_another_runs_accumulators_are_neither_read_nor_rebased(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """Counter-proof: remembering an ended run never erases a running measurement.

    ``_execution_progress`` rebases the accumulators for an unfamiliar run id, so
    the ended run's figure is read only while they still belong to it.
    """
    coordinator, _report, run = await _run_to_its_window_end(
        hass, config_data, frank, monkeypatch, live_surface
    )
    coordinator._execution_run = "another-run"
    coordinator._execution_closed_kwh = 0.25

    coordinator._remember_ended_run(
        EXECUTION_STOP_WINDOW_ENDED, run, coordinator._plan, local(NORMAL, 10, 50)
    )

    assert coordinator._execution_run == "another-run"
    assert coordinator._execution_closed_kwh == 0.25
    assert coordinator._last_ended["run_realized_kwh"] is None
    assert coordinator._ended_run_record()["figures_source"] == (
        "pending_completed_quarters_row"
    )


async def test_sample_feeds_the_battery_flow_meter(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """``_sample`` reaches the meter; a missing power sensor leaves it unfed."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    meter = coordinator.battery_flow_meter
    assert meter is not None
    # Setup already sampled at wall-clock time; start on the next quarter after it.
    cursor = meter._charge._cursor
    assert cursor is not None
    start = cursor.replace(minute=cursor.minute // 15 * 15, second=0, microsecond=0)
    start += timedelta(minutes=15)
    set_sensor(hass, BATTERY_POWER, -CHARGE_W, "W", "power")
    coordinator._sample(start + timedelta(minutes=0))
    coordinator._sample(start + timedelta(minutes=5))
    coordinator._sample(start + timedelta(minutes=10))
    coordinator._sample(start + timedelta(minutes=15))
    closed = meter.closed_quarter(start)
    assert closed is not None
    assert closed.charge_kwh == pytest.approx(CHARGE_W * 15 / 60 / 1000, abs=1e-6)
    assert closed.discharge_kwh == 0.0

    hass.states.async_remove(BATTERY_POWER)
    assert coordinator._canonical_battery_power_w() is None
    coordinator._sample(start + timedelta(minutes=20))  # must not raise
    coordinator._sample(start + timedelta(minutes=30))
    unfed = meter.closed_quarter(start + timedelta(minutes=15))
    assert unfed is not None
    assert unfed.charge_kwh == pytest.approx(CHARGE_W * 5 / 60 / 1000, abs=1e-6)
    assert unfed.coverage < 1.0


async def test_a_run_change_keeps_the_meter_and_resets_the_run_accumulator(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """The meter is day-scoped: a new run clears only the run accumulator."""
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    meter = coordinator.battery_flow_meter
    assert meter is not None
    cursor = meter._charge._cursor
    assert cursor is not None
    start = cursor.replace(minute=cursor.minute // 15 * 15, second=0, microsecond=0)
    start += timedelta(minutes=15)
    set_sensor(hass, BATTERY_POWER, -CHARGE_W, "W", "power")
    coordinator._execution_progress("run-a", None)
    for minute in (0, 5, 10, 15, 20):
        coordinator._sample(start + timedelta(minutes=minute))
    closed = meter.closed_quarter(start)
    assert closed is not None
    assert coordinator._execution_closed_kwh > 0.0

    coordinator._execution_progress("run-b", None)

    assert coordinator._execution_closed_kwh == 0.0  # run accumulator reset
    assert meter.closed_quarter(start) == closed  # meter untouched
