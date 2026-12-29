"""The planned boiler kWh per quarter is stored per day for later settlement (#3852)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import MAX_HISTORY_DAYS
from custom_components.alpha_ems_manager.ems.insight.boiler_cost import (
    BOILER_MIN_COVERAGE,
    boiler_day_cost,
)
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


# --- #4255: a usable shadow-boiler day survives migration, restart and pruning ---

_USABLE_QUARTERS = 77  # ceil(BOILER_MIN_COVERAGE * 96)


def _usable_record(day: date, covered: int = _USABLE_QUARTERS) -> DayRecord:
    """Synthetic day: ``covered`` measured boiler quarters plus a full shadow plan."""
    record = DayRecord(day=day, tz_key=TZ_KEY, interval_count=96)
    record.role_kwh["boiler"] = [0.2 + 0.001 * i for i in range(covered)] + [None] * (
        96 - covered
    )
    record.boiler_planned_kwh = [0.1 + 0.002 * i for i in range(96)]
    record.boiler_planned_at = "2027-01-04T10:00:00+00:00"
    return record


def _assert_usable(record: DayRecord, expected: DayRecord) -> None:
    assert record.role_kwh["boiler"] == expected.role_kwh["boiler"]
    assert record.boiler_planned_kwh == expected.boiler_planned_kwh
    assert record.boiler_planned_at == expected.boiler_planned_at
    kwh, cost, flat = boiler_day_cost(record.role_kwh["boiler"], [0.25] * 96, 96)
    assert kwh == pytest.approx(sum(v for v in expected.role_kwh["boiler"] if v))
    assert cost is not None and flat is not None
    covered = sum(v is not None for v in record.role_kwh["boiler"])
    assert covered == _USABLE_QUARTERS
    assert covered >= BOILER_MIN_COVERAGE * 96


async def test_usable_day_survives_restart_migration_and_pruning(
    hass: HomeAssistant,
) -> None:
    """AC-1/2/3: 77 boiler quarters and the plan stay intact end to end."""
    day = date(2027, 1, 4)
    original = _usable_record(day)
    store = LearningStore(hass, "entry-4255")
    store.days[day] = _usable_record(day)
    await store.async_save_now()

    # AC-1: restart with a new store instance.
    reloaded = LearningStore(hass, "entry-4255")
    await reloaded.async_load(TZ_KEY)
    assert reloaded.reset_by_migration is False
    _assert_usable(reloaded.days[day], original)

    # AC-2: the migration hook hands a v2 document back as the same object.
    document = reloaded.to_dict()
    backend = reloaded._store
    assert await backend._async_migrate_func(2, 1, document) is document
    assert backend.discarded_legacy_document is False
    migrated = DayRecord.from_dict(day, document["days"][day.isoformat()], TZ_KEY)
    assert migrated is not None
    _assert_usable(migrated, original)
    # The one lossy case: a major-1 document is discarded.
    assert await backend._async_migrate_func(1, 1, document) == {
        "days": {},
        "balance": {},
        "last_finalized": None,
    }
    assert backend.discarded_legacy_document is True

    # AC-3: inside the window the day stays and is usable; outside it is pruned.
    old_day = day - timedelta(days=MAX_HISTORY_DAYS + 5)
    reloaded.days[old_day] = _usable_record(old_day)
    reloaded.prune(reference=day)
    assert old_day not in reloaded.days
    _assert_usable(reloaded.days[day], original)
    # One more restart after pruning: still unchanged.
    await reloaded.async_save_now()
    again = LearningStore(hass, "entry-4255")
    await again.async_load(TZ_KEY)
    assert old_day not in again.days
    _assert_usable(again.days[day], original)


async def test_a_solve_stores_the_plan_components_on_the_day(
    hass: HomeAssistant,
) -> None:
    """#4900 AC-1 through the real runner: the day record holds the split."""
    from custom_components.alpha_ems_manager.storage import BOILER_COMPONENT_KEYS

    coord = _coord(SIGNAL, solver=lambda p, s: _plan_for(p, 1.0))
    store = await _solve(coord, hass)
    comps = store.days[TODAY].boiler_components
    assert comps is not None and set(comps) == set(BOILER_COMPONENT_KEYS)
    assert comps["element"] + comps["heat_pump"] == pytest.approx(
        comps["draw"] + comps["losses"] + comps["heat_up"] + comps["legionella_extra"],
        abs=0.01,
    )
    await store.async_save_now()
    reloaded = LearningStore(hass, "entry-bp")
    await reloaded.async_load(TZ_KEY)
    assert reloaded.days[TODAY].boiler_components == comps
