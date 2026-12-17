"""Evidence sections of a closed quarter (invented data)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
    execution_entry,
    history_entry,
    merge_quarter,
    plan_entry,
    quarter_key,
)
from custom_components.alpha_ems_manager.ems.insight.ledger import LedgerSample
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    PlanExecutionTrace,
    QuarterTrace,
)
from custom_components.alpha_ems_manager.ems.planner.committed import SequencedSample
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
NOW = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
ENTRY = "entry1"


def _trace(**kw: Any) -> QuarterTrace:
    base = {
        "slot_start": T0,
        "planned_battery_kwh": 0.5,
        "measured_battery_kwh": 0.45,
        "samples": 15,
        "commanded_battery_kw": 2.0,
        "measured_battery_kw": 1.8,
        "measured_grid_kw": 0.1,
        "first_response_s": 30.0,
    }
    base.update(kw)
    return QuarterTrace(**base)


def _sample(seq: int, slot: datetime = T0, source: str = "lp") -> SequencedSample:
    return SequencedSample(seq, LedgerSample(source, slot, 1.0, 0, 0, 0.5, 0))


def test_sample_returns_the_closed_trace_only_on_close() -> None:
    trace = PlanExecutionTrace()
    trace.plan(T0, 0.5)
    assert trace.sample(T0, 2000.0, 0.0) is None
    assert trace.sample(T0 + timedelta(minutes=5), 2000.0, 0.0) is None
    assert trace.sample(T0 + timedelta(minutes=5), None, None) is None
    closed = trace.sample(T0 + timedelta(minutes=15), 2000.0, 0.0)
    assert closed is not None and closed is trace.traces[-1]


def test_entries_are_labelled_and_hold_no_price() -> None:
    plan = plan_entry(_trace(), [_sample(3), _sample(4, T0 + timedelta(minutes=15))])
    assert plan["planned_battery_kwh"] == {"value": 0.5, "label": "model"}
    assert plan["sources"] == ["lp"] and plan["sequence"] == 3
    ex = execution_entry(_trace())
    assert ex["measured_battery_kwh"] == {"value": 0.45, "label": "measured"}
    assert ex["measured_grid_kw"]["label"] == "measured"
    assert ex["samples"] == 15
    text = json.dumps([plan, ex])
    assert "eur" not in text and "price" not in text


def test_quarter_without_samples_is_not_computed_never_zero() -> None:
    ex = execution_entry(
        _trace(
            measured_battery_kwh=None,
            measured_battery_kw=None,
            measured_grid_kw=None,
            samples=0,
        )
    )
    for k in ("measured_battery_kwh", "measured_battery_kw"):
        assert ex[k] == {"label": "not computed", "reason": "no_samples"}
    assert ex["measured_grid_kw"]["label"] == "not computed"
    assert ex["samples"] == 0


def test_merge_quarter_replaces_same_key() -> None:
    day = merge_quarter(None, "10:00", {"a": 1})
    day = merge_quarter(day, "10:15", {"a": 2})
    day = merge_quarter(day, "10:00", {"a": 3})
    assert day == {"quarters": {"10:00": {"a": 3}, "10:15": {"a": 2}}}


def test_quarter_key_uses_local_day() -> None:
    from zoneinfo import ZoneInfo

    t = _trace(slot_start=datetime(2030, 1, 1, 23, 15, tzinfo=UTC))
    assert quarter_key(t, ZoneInfo("Europe/Amsterdam")) == ("2030-01-02", "00:15")


def _runner(samples: list[SequencedSample]) -> ShadowRunner:
    runner = ShadowRunner()
    runner.committed_samples = samples
    return runner


async def test_runner_records_once_and_survives_restart(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    coord = SimpleNamespace(evidence_store=store)
    runner = _runner([_sample(1)])
    for _ in range(2):  # a repeated quarter must not duplicate
        runner._record_closed_quarter(coord, _trace(), UTC)
    runner._record_closed_quarter(
        coord, _trace(slot_start=T0 + timedelta(minutes=15)), UTC
    )
    day = store.get_day("2030-01-01")
    assert set(day) == {"plans", "execution", "quarter_history"}
    assert list(day["plans"]["quarters"]) == ["10:00", "10:15"]
    assert runner.evidence_quarters_recorded == 3
    await store.async_flush()
    fresh = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await fresh.async_load()
    assert fresh.get_day("2030-01-01") == day
    again = _runner([])
    again._record_closed_quarter(SimpleNamespace(evidence_store=fresh), _trace(), UTC)
    # the replaced plan entry now has no committed sample behind it
    plans = fresh.get_day("2030-01-01")["plans"]["quarters"]
    assert plans["10:00"]["sequence"] is None
    assert list(fresh.get_day("2030-01-01")["execution"]["quarters"]) == [
        "10:00",
        "10:15",
    ]


async def test_read_only_store_causes_no_write_and_no_error(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    key = f"alpha_ems_manager.{ENTRY}.ev.2030-01"
    hass_storage[key] = {
        "version": 99,
        "minor_version": 1,
        "key": key,
        "data": {"days": {}},
    }
    before = json.dumps(hass_storage[key], sort_keys=True)
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    runner = _runner([])
    runner._record_closed_quarter(SimpleNamespace(evidence_store=store), _trace(), UTC)
    await store.async_flush()
    assert store.get_day("2030-01-01") is None
    assert runner.evidence_sections_written == 0
    assert json.dumps(hass_storage[key], sort_keys=True) == before


@pytest.mark.parametrize("store", [None, object()])
def test_missing_or_broken_store_never_raises(store: Any) -> None:
    runner = _runner([])
    runner._record_closed_quarter(SimpleNamespace(evidence_store=store), _trace(), UTC)
    assert runner.evidence_sections_written == 0


HISTORY_FIELDS = {
    "quarter_start",
    "planned_action",
    "planned_battery_kw",
    "planned_battery_kwh",
    "price",
    "measured_battery_kw",
    "measured_battery_kwh",
    "soc_start_pct",
    "soc_end_pct",
    "command_written",
}


def test_history_entry_has_every_field_and_unmeasured_is_null() -> None:
    row = history_entry(_trace(measured_battery_kwh=None, measured_battery_kw=None))
    assert set(row) == HISTORY_FIELDS
    assert row["quarter_start"] == "2030-01-01T10:00:00+00:00"
    assert row["measured_battery_kwh"] is None and row["price"] is None
    assert row["planned_action"] is None and row["command_written"] is None
    json.dumps(row, allow_nan=False)


def test_history_entry_planned_kw_is_kwh_over_a_quarter_hour() -> None:
    row = history_entry(
        _trace(
            planned_battery_kwh=-0.3,
            planned_action="discharge",
            price=0.21,
            soc_start_pct=50.0,
            soc_end_pct=47.0,
            command_written=True,
        )
    )
    assert row["planned_battery_kw"] == pytest.approx(-1.2)
    assert row["planned_battery_kwh"] == -0.3
    assert (row["planned_action"], row["price"], row["command_written"]) == (
        "discharge",
        0.21,
        True,
    )
    assert (row["soc_start_pct"], row["soc_end_pct"]) == (50.0, 47.0)


async def test_runner_writes_one_history_row_and_replaces_on_repeat(
    hass: Any, hass_storage: dict[str, Any]
) -> None:
    store = EmsEvidenceStore(hass, ENTRY, now=lambda: NOW)
    await store.async_load()
    coord = SimpleNamespace(evidence_store=store)
    runner = _runner([])
    runner._record_closed_quarter(coord, _trace(price=0.1), UTC)
    runner._record_closed_quarter(coord, _trace(price=0.2), UTC)
    quarters = store.get_day("2030-01-01")["quarter_history"]["quarters"]
    assert list(quarters) == ["10:00"]
    assert quarters["10:00"]["price"] == 0.2
