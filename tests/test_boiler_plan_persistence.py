"""The planned boiler kWh per quarter is stored per day for later settlement (#3852)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.storage import (
    DayRecord,
    LearningStore,
    expected_quarters_for,
    index_for_start_utc,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_boiler_plan_diagnostics import SIGNAL, _coord, _fresh_tracker  # noqa: F401
from .test_ems_shadow_runner import (  # noqa: F401
    NOW,
    _view,
    no_registry_cache,
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs", "no_registry_cache")

TZ = ZoneInfo("Europe/Amsterdam")
TZ_KEY = "Europe/Amsterdam"
TODAY = NOW.astimezone(TZ).date()


def _boiler(count: int, value: float = 1.0) -> list[float]:
    return [value] * count


async def _solve(coord, hass: HomeAssistant, now: datetime = NOW) -> LearningStore:
    await hass.config.async_set_time_zone(TZ_KEY)
    if not hasattr(coord, "store"):
        coord.store = LearningStore(hass, "entry-bp")
    await coord.ems_shadow.async_run(coord, now, _view())
    return coord.store


async def test_a_solve_stores_the_remaining_quarters(hass: HomeAssistant) -> None:
    """AC-1: every quarter after the running one holds its planned kWh."""
    coord = _coord(SIGNAL, solver=lambda p, s: _plan_for(p, 1.0))
    store = await _solve(coord, hass)
    record = store.days[TODAY]
    planned = record.boiler_planned_kwh
    assert planned is not None and len(planned) == 96
    start = index_for_start_utc(TODAY, NOW.replace(minute=15), TZ)  # 10:15
    assert planned[start - 1] is None  # 10:00, the running quarter
    assert planned[start] == pytest.approx(0.25)  # 1 kW for a quarter
    assert record.boiler_planned_at is not None
    assert all(v is None for v in planned[: start - 1])


def _plan_for(problem, kw: float):
    from .test_boiler_plan_diagnostics import _plan

    return _plan(problem.steps, _boiler(problem.steps, kw))


async def test_a_started_quarter_stays_frozen(hass: HomeAssistant) -> None:
    """AC-2: a later solve rewrites open quarters only."""
    kw = {"value": 1.0}
    coord = _coord(SIGNAL, solver=lambda p, s: _plan_for(p, kw["value"]))
    store = await _solve(coord, hass)
    first = list(store.days[TODAY].boiler_planned_kwh)
    kw["value"] = 2.0
    later = NOW + timedelta(minutes=30)  # 10:37: quarters up to 10:30 started
    await store_run(coord, later)
    now_idx = index_for_start_utc(TODAY, later.replace(minute=30), TZ)
    series = store.days[TODAY].boiler_planned_kwh
    assert series[now_idx - 1] == first[now_idx - 1] == pytest.approx(0.25)
    assert series[now_idx + 1] == pytest.approx(0.5)  # open quarter: latest plan


async def store_run(coord, now) -> None:
    await coord.ems_shadow.async_run(coord, now, _view())


async def test_no_boiler_plan_stores_nothing(hass: HomeAssistant) -> None:
    """AC-4: no boiler row in the plan, no stored series."""
    coord = _coord(SIGNAL, boiler=None)
    store = await _solve(coord, hass)
    assert TODAY not in store.days or store.days[TODAY].boiler_planned_kwh is None
    assert "bp" not in (store.days[TODAY].to_dict() if TODAY in store.days else {})


async def test_restart_restores_the_series(hass: HomeAssistant) -> None:
    """AC-3: a fresh store loads the saved series."""
    coord = _coord(SIGNAL, solver=lambda p, s: _plan_for(p, 1.0))
    store = await _solve(coord, hass)
    expected = list(store.days[TODAY].boiler_planned_kwh)
    at = store.days[TODAY].boiler_planned_at
    await store.async_save_now()
    reloaded = LearningStore(hass, "entry-bp")
    await reloaded.async_load(TZ_KEY)
    assert reloaded.days[TODAY].boiler_planned_kwh == expected
    assert reloaded.days[TODAY].boiler_planned_at == at


def test_old_format_record_loads_with_none() -> None:
    """AC-6: a document without the field loads, the field is None."""
    raw = {"m": [0.1] * 96, "n": 96, "tz": TZ_KEY}
    record = DayRecord.from_dict(date(2027, 1, 4), raw, TZ_KEY)
    assert record is not None
    assert record.boiler_planned_kwh is None
    assert "bp" not in record.to_dict()


@pytest.mark.parametrize(
    ("day", "count"), [(date(2026, 3, 29), 92), (date(2026, 10, 25), 100)]
)
async def test_dst_days_store_the_right_length(
    hass: HomeAssistant, day: date, count: int
) -> None:
    """AC-7: 92 and 100 quarter days keep a list of that length after reload."""
    assert expected_quarters_for(day, TZ) == count
    store = LearningStore(hass, "entry-dst")
    assert store.note_boiler_plan(day, TZ, {count - 1: 0.4, 0: 0.1}, 0, "t")
    assert len(store.days[day].boiler_planned_kwh) == count
    await store.async_save_now()
    reloaded = LearningStore(hass, "entry-dst")
    await reloaded.async_load(TZ_KEY)
    series = reloaded.days[day].boiler_planned_kwh
    assert len(series) == count and series[count - 1] == pytest.approx(0.4)


def test_store_never_rewrites_a_started_quarter() -> None:
    record = DayRecord(day=date(2027, 1, 5), tz_key=TZ_KEY, interval_count=96)
    assert record.note_boiler_plan({10: 0.1, 11: 0.2}, 10, "a")
    assert record.note_boiler_plan({9: 0.9, 10: 0.5, 11: 0.3}, 11, "b")
    assert record.boiler_planned_kwh[9] is None
    assert record.boiler_planned_kwh[10] == pytest.approx(0.1)
    assert not record.note_boiler_plan({}, 0, "c")
