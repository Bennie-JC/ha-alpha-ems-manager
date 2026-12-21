"""#3331: a young run is not stopped for a row whose own quarter still runs."""

from __future__ import annotations

import dataclasses
import logging
from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    QUARTER_END_EXPIRED,
    QUARTER_EXPIRED_MIN_AGE_S,
    SHORTFALL_QUARTER_EXPIRED,
    TICK_STOPPED_QUARTER_EXPIRED,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .forecast_helpers import NORMAL, local
from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import install, quarter_at

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def _early(coordinator) -> list[dict]:
    return [r for r in coordinator.dispatch_gap_report if r["kind"] == "early_stop"]


async def _replanned_tick(coordinator, hass, tick, *, age_s: float):
    """Tick after a re-plan: the plan no longer yields the running row."""
    quarter = quarter_at(10, 45, battery=2.0, authorised=2.0)
    install(coordinator, quarter)
    coordinator._last_start_write = tick - timedelta(seconds=age_s)
    plan = coordinator._plan
    later = dataclasses.replace(
        plan.rows[0],
        start=quarter.quarter_end + timedelta(minutes=15),
        end=quarter.quarter_end + timedelta(minutes=30),
    )
    coordinator._plan = dataclasses.replace(plan, rows=(later,))
    coordinator._quarter = quarter
    await coordinator._async_physical_tick(tick)
    await hass.async_block_till_done()
    return quarter


async def test_replanned_young_run_keeps_its_quarter_at_27_seconds(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-1, AC-5, AC-6: the live sequence (re-plan, boundary start, tick at 27 s)."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    tick = local(NORMAL, 10, 45) + timedelta(seconds=27)
    carried = coordinator._carried

    quarter = await _replanned_tick(coordinator, hass, tick, age_s=27)

    assert coordinator._tick_outcome.reason != TICK_STOPPED_QUARTER_EXPIRED
    assert coordinator._quarter is quarter
    assert coordinator._carried is carried
    records = _early(coordinator)
    assert [(r["site"], r["prevented"]) for r in records] == [("ended_row", True)]
    assert records[0]["plan_id"] == quarter.plan_id
    assert records[0]["row_start"] == quarter.quarter_start.isoformat()
    assert records[0]["row_end"] == quarter.quarter_end.isoformat()


async def test_replanned_old_run_is_stopped_as_before(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-3: at the minimum age the same scenario stops."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    tick = local(NORMAL, 10, 46)

    await _replanned_tick(coordinator, hass, tick, age_s=QUARTER_EXPIRED_MIN_AGE_S)

    assert coordinator._tick_outcome.reason == TICK_STOPPED_QUARTER_EXPIRED
    assert coordinator._quarter is None


async def test_replanned_young_run_is_stopped_once_its_quarter_ended(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-3: ``now >= quarter_end`` stops, and the young stop is recorded."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    tick = local(NORMAL, 11, 0)

    await _replanned_tick(coordinator, hass, tick, age_s=30)

    assert coordinator._tick_outcome.reason == TICK_STOPPED_QUARTER_EXPIRED
    records = _early(coordinator)
    assert records and records[0]["prevented"] is False


async def test_end_row_does_not_stop_or_complete_a_premature_row(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-2: ``_async_end_row(stop=True)`` leaves a young, in-quarter row running."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    now = local(NORMAL, 10, 46)
    snapshot = coordinator_module.read_snapshot(
        hass, options=coordinator._schedule_options
    )
    quarter = quarter_at(10, 45, battery=2.0, authorised=2.0)
    install(coordinator, quarter)
    coordinator._last_start_write = now - timedelta(seconds=20)
    completed = len(coordinator.store.__dict__.get("rows", []) or [])
    writes = len(live_surface.calls)
    recorded: list = []
    coordinator._record_completed_quarter = lambda *a, **k: recorded.append(a)

    await coordinator._async_end_row(quarter, now, snapshot, stop=True)

    assert recorded == []
    assert len(live_surface.calls) == writes
    assert completed == len(coordinator.store.__dict__.get("rows", []) or [])
    records = _early(coordinator)
    assert [(r["site"], r["prevented"]) for r in records] == [("end_row", True)]


@pytest.mark.parametrize(
    "site", ["end_row", "end_quarter", "refresh_stop", "tick_orphan"]
)
async def test_every_stop_site_logs_and_records_plan_and_row(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    caplog,
    site: str,
) -> None:
    """AC-4: end_row, end_quarter, tick_orphan and refresh each write both."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    now = local(NORMAL, 10, 46)
    quarter = quarter_at(10, 45, battery=2.0, authorised=2.0)
    snapshot = coordinator_module.read_snapshot(
        hass, options=coordinator._schedule_options
    )
    install(coordinator, quarter)
    coordinator._last_start_write = now - timedelta(seconds=20)
    coordinator._dispatch_gap_records.clear()

    async def end_row():
        # ``quarter_end`` passed: the row is no longer premature.
        late = now + timedelta(minutes=15)
        await coordinator._async_end_row(quarter, late, snapshot, stop=True)

    async def end_quarter():
        await coordinator._async_end_quarter(
            now, snapshot, QUARTER_END_EXPIRED, SHORTFALL_QUARTER_EXPIRED
        )

    async def refresh():
        coordinator._quarter = None
        await coordinator._async_hold_at_zero(now, snapshot, "quarter_satisfied")

    async def tick_orphan():
        plan = coordinator._plan
        row = dataclasses.replace(
            plan.rows[0],
            start=now - timedelta(minutes=30),
            end=now - timedelta(minutes=15),
        )
        coordinator._plan = dataclasses.replace(plan, rows=(row,))
        coordinator._quarter = None
        await coordinator._async_physical_tick(now)

    call = {
        "end_row": end_row,
        "end_quarter": end_quarter,
        "refresh_stop": refresh,
        "tick_orphan": tick_orphan,
    }[site]
    if site == "end_row":
        coordinator._last_start_write = (
            now + timedelta(minutes=15) - timedelta(seconds=20)
        )
    with caplog.at_level(logging.INFO, logger=coordinator_module.__name__):
        await call()

    records = [r for r in _early(coordinator) if r["site"] == site]
    assert len(records) == 1, _early(coordinator)
    record = records[0]
    assert record["prevented"] is False
    assert record["plan_id"] and record["row_start"] and record["row_end"]
    lines = [m for m in caplog.messages if f"at {site}:" in m]
    assert len(lines) == 1, caplog.messages
    assert record["plan_id"] in lines[0] and record["row_end"] in lines[0]
    if site in ("end_row", "end_quarter"):
        assert record["plan_id"] == quarter.plan_id
        assert record["row_end"] == quarter.quarter_end.isoformat()


async def test_early_stop_record_is_written_at_24s_then_evicted_by_newer_records(
    hass: HomeAssistant, config_data: dict, source_entities: None, frank, live_surface
) -> None:
    """AC-5 finding: the record exists at 24 s; the bounded trail drops it later.

    ``_note_early_quarter_stop`` fired on the unfixed code too, so a missing
    record in the snapshot is explained by the 16-record newest-first trail
    (``MAX_CONTROL_EVENTS_REPORTED``), which one record per tick pushes out.
    """
    from custom_components.alpha_ems_manager.const import MAX_CONTROL_EVENTS_REPORTED

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    now = local(NORMAL, 10, 45) + timedelta(seconds=24)
    coordinator._last_start_write = now - timedelta(seconds=24)
    quarter = quarter_at(10, 45, battery=2.0, authorised=2.0)

    coordinator._note_early_quarter_stop(now, "end_row", row=quarter)
    assert [r["age_seconds"] for r in _early(coordinator)] == [24.0]

    for i in range(MAX_CONTROL_EVENTS_REPORTED):
        coordinator._note_dispatch_gap({"kind": "tick_return", "n": i})
    assert _early(coordinator) == []
