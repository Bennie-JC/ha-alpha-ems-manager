"""The startup price backfill from recorder statistics (synthetic data only)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import ems_price_backfill as bf
from custom_components.alpha_ems_manager.const import (
    BACKFILL_MAX_ATTEMPTS,
    BACKFILL_MAX_DAYS_PER_RUN,
)
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import PriceDay
from custom_components.alpha_ems_manager.ems_price_store import PriceStore

ENTITY = "sensor.test_price"
NOW = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
TODAY = date(2026, 6, 15)


def _store(retention: int = 400) -> PriceStore:
    with patch("custom_components.alpha_ems_manager.ems_price_store.Store"):
        return PriceStore(MagicMock(), "e1", retention, now=lambda: NOW)


def _rows(days: list[date], value: float = 0.2) -> list[dict[str, Any]]:
    rows = []
    for day in days:
        quarters = market_day_quarters(day)
        for hour in range(len(quarters) // 4):
            rows.append({"start": quarters[hour * 4], "mean": value + hour / 1000})
    return rows


class _Recorder:
    def __init__(self, rows: Any = None, fail: int = 0) -> None:
        self.rows, self.fail, self.calls = rows or [], fail, []

    async def async_add_executor_job(self, fn: Any, *args: Any) -> Any:
        self.calls.append((fn, args))
        if len(self.calls) <= self.fail:
            raise RuntimeError("recorder down")
        return {ENTITY: self.rows}


def _run(store: PriceStore, recorder: _Recorder, entity: str | None = ENTITY):
    hass = SimpleNamespace(config=SimpleNamespace(components={"recorder"}))
    hass.services = MagicMock()
    job = bf.PriceBackfill(hass, store, lambda: entity, now=lambda: NOW)
    with (
        patch("homeassistant.components.recorder.get_instance", return_value=recorder),
        patch("asyncio.sleep", new=_nosleep),
    ):
        added = asyncio.run(job.async_run())
    return job, added, hass


async def _nosleep(_: float) -> None:
    return None


def _past(n: int) -> list[date]:
    return [TODAY - timedelta(days=i) for i in range(1, n + 1)]


def test_missing_days_are_added_up_to_the_cap_and_complete_ones_are_kept() -> None:
    store = _store()
    kept = PriceDay(
        TODAY - timedelta(days=1),
        "nordpool",
        tuple((q, 0.9) for q in market_day_quarters(TODAY - timedelta(days=1))),
        True,
    )
    store.put_day(kept, NOW)
    recorder = _Recorder(_rows(_past(40)))
    job, added, _ = _run(store, recorder)
    assert added == BACKFILL_MAX_DAYS_PER_RUN
    assert job.backfilled_days == added
    assert store.get_day(TODAY - timedelta(days=1)) == kept
    assert store.get_day(TODAY - timedelta(days=2)) is not None
    # Newest first: the cap leaves the oldest of the 40 days unfilled.
    assert store.get_day(TODAY - timedelta(days=31)) is not None
    assert store.get_day(TODAY - timedelta(days=32)) is None
    assert job.last_run == NOW and job.reason is None


def test_an_hourly_mean_becomes_four_equal_quarters_marked_hour() -> None:
    store = _store()
    day = TODAY - timedelta(days=1)
    _run(store, _Recorder(_rows([day], 0.3)))
    stored = store.get_day(day)
    assert stored is not None
    assert stored.source == "backfill_recorder"
    assert stored.resolution == "hour"
    assert stored.complete and len(stored.prices) == 96
    for hour in range(24):
        quarter_prices = {p for _, p in stored.prices[hour * 4 : hour * 4 + 4]}
        assert quarter_prices == {0.3 + hour / 1000}


def test_a_day_with_missing_hours_is_not_stored() -> None:
    store = _store()
    day = TODAY - timedelta(days=1)
    job, added, _ = _run(store, _Recorder(_rows([day])[:-1]))
    assert added == 0 and store.get_day(day) is None
    assert job.reason == "source_has_no_history"


def test_a_source_without_history_fills_nothing_and_says_why() -> None:
    store = _store()
    job, added, _ = _run(store, _Recorder([]))
    assert added == 0 and store.days() == []
    assert job.reason == "source_has_no_history"
    job, added, _ = _run(store, _Recorder([]), entity=None)
    assert job.reason == "source_has_no_history"


def test_a_failing_source_is_tried_at_most_max_attempts_and_never_raises() -> None:
    store = _store()
    recorder = _Recorder(_rows(_past(3)), fail=99)
    job, added, _ = _run(store, recorder)
    assert added == 0 and len(recorder.calls) == BACKFILL_MAX_ATTEMPTS
    assert job.reason == "read_failed"
    assert store.days() == []


def test_one_failure_is_retried_and_then_succeeds() -> None:
    store = _store()
    recorder = _Recorder(_rows(_past(2)), fail=1)
    _, added, _ = _run(store, recorder)
    assert added == 2 and len(recorder.calls) == 2


def test_the_recorder_is_read_through_its_executor_and_nothing_is_written() -> None:
    store = _store()
    recorder = _Recorder(_rows(_past(1)))
    _, _, hass = _run(store, recorder)
    fn, args = recorder.calls[0]
    assert fn.__name__ == "read_hourly_statistics"
    assert args[1] == {ENTITY} and args[4] == {"mean"}
    assert hass.services.mock_calls == []


def test_a_read_only_store_or_missing_recorder_fills_nothing() -> None:
    store = _store()
    store._read_only = True
    job, added, _ = _run(store, _Recorder(_rows(_past(1))))
    assert added == 0 and job.reason == "store_read_only"


def test_the_read_helper_passes_the_stat_type_and_hour_period() -> None:
    from custom_components.alpha_ems_manager.year_stats import read_hourly_statistics

    with patch(
        "homeassistant.components.recorder.statistics.statistics_during_period"
    ) as stats:
        read_hourly_statistics("hass", {"a"}, NOW, NOW, {"mean"})
    stats.assert_called_once_with("hass", NOW, NOW, {"a"}, "hour", None, {"mean"})


@pytest.mark.parametrize("retention", [3, 400])
def test_missing_past_days_are_newest_first_within_retention(retention: int) -> None:
    store = _store(retention)
    days = bf.missing_past_days(store, TODAY, retention, 30)
    assert days[0] == TODAY - timedelta(days=1)
    assert len(days) == min(retention, 30)


def test_the_coordinator_resolves_the_frank_current_price_entity() -> None:
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    coord = object.__new__(AlphaEmsCoordinator)
    coord.hass = MagicMock()
    coord.config = SimpleNamespace(frank_entry_id="frank1")
    capability = SimpleNamespace(current_price_entity_id=ENTITY)
    with patch(
        "custom_components.alpha_ems_manager.coordinator.discover_frank",
        return_value=capability,
    ) as discover:
        assert coord._backfill_entity_id() == ENTITY
    assert discover.call_args.args[1] == "frank1"
    coord.config = SimpleNamespace(frank_entry_id=None)
    assert coord._backfill_entity_id() is None


def test_an_unexpected_error_never_escapes_the_background_task() -> None:
    store = _store()
    hass = SimpleNamespace(config=SimpleNamespace(components={"recorder"}))
    job = bf.PriceBackfill(hass, store, lambda: ENTITY, now=lambda: NOW)
    with patch(
        "homeassistant.components.recorder.get_instance", side_effect=ValueError("x")
    ):
        assert asyncio.run(job.async_run()) == 0
    assert job.reason == "read_failed" and job.last_run == NOW
