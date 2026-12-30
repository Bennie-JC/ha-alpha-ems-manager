"""Closing record of the last campaign across a restart (#5233).

Mode: shadow. Diagnostics only: the same synthetic night problem gives the same
battery rows and reserve whatever closing record was stored or restored.
"""

from __future__ import annotations

from collections import deque
from datetime import timedelta

import numpy as np
import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.storage import (
    MAX_COMPLETED_CAMPAIGN_ROWS,
    sanitise_completed_campaign,
    sanitise_diagnostics_counters,
)

from .test_campaign_battery_kwh import ROW_OPENS, _closing
from .test_diagnostics import _counters_coordinator, _FakeStore
from .test_investment_plan_unchanged import _night_problem, _wear


def _closed():
    c = _closing(objective=2.0, start=100.0, end=101.5, reason="campaign_complete")
    c._close_campaign(ROW_OPENS, "campaign_complete")
    return c._closed_campaign


def _restart(store):
    coordinator = _counters_coordinator(store)
    coordinator._restore_diagnostics_counters()
    return coordinator


def test_completed_campaign_round_trips_through_the_counters_block() -> None:
    """AC-1: the record published after a restart equals the one filed before."""
    record = _closed()
    store = _FakeStore()
    first = _counters_coordinator(store)
    first._closed_campaign = record
    first._schedule_counters_save()
    assert store.saves == 1
    assert _restart(store)._closed_campaign == record


def test_closing_a_campaign_schedules_the_existing_counters_save() -> None:
    """AC-1/AC-4: the close site queues the existing debounced save only."""
    c = _closing(objective=2.0, start=100.0, end=101.5, reason="campaign_complete")
    c.store = _FakeStore()
    c._last_saved_counters = None
    c._control_events = []
    c._dispatch_gap_records = []
    c._reserve_decisions = []
    c._export_refusals = {}
    c._recent_stops = deque(maxlen=10)
    c._restart_count = 0
    c._close_campaign(ROW_OPENS, "campaign_complete")
    assert c.store.saves == 1
    assert c.store.diagnostics_counters["completed_campaign"] == c._closed_campaign


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "x",
        4,
        [],
        {},
        {"ended_at": 5},
        {"ended_at": "x", "nested": {"a": 1}},
        {"ended_at": "x", "text": "y" * 5000},
        {"ended_at": "x", "n": float("nan")},
        {"ended_at": "x", "rows": [1]},
        {"ended_at": "x", "rows": [{"a": object()}]},
        {"ended_at": "x", "rows": [{"a": 1}] * (MAX_COMPLETED_CAMPAIGN_ROWS + 1)},
        {"ended_at": "x", **{f"k{i}": 1 for i in range(200)}},
    ],
)
def test_malformed_or_oversized_record_is_dropped(bad) -> None:
    """AC-2: dropped, no exception, through the counters sanitiser too."""
    assert sanitise_completed_campaign(bad) is None
    block = sanitise_diagnostics_counters({"day": None, "completed_campaign": bad})
    assert block["completed_campaign"] is None
    assert (
        _restart(_store_with({"day": None, "completed_campaign": bad}))._closed_campaign
        is None
    )


def _store_with(block):
    store = _FakeStore()
    store.diagnostics_counters = block
    return store


def _published(coordinator) -> dict:
    coordinator._lifecycle_block = lambda: {}
    coordinator._open_campaign_block = lambda: None
    report = {"execution": {}}
    coordinator._settle_execution_payload(report)
    return report["execution"]


def test_restored_record_is_current_only_when_filed_this_cycle() -> None:
    """AC-1/AC-3: published as stored; older than the refresh reads false."""
    record = _closed()
    ended = dt_util.parse_datetime(record["ended_at"])
    coordinator = _restart(_store_with({"day": None, "completed_campaign": record}))

    coordinator.last_refresh_at = None
    execution = _published(coordinator)
    assert execution["completed_campaign"] == record
    assert execution["completed_campaign_is_current"] is False

    coordinator.last_refresh_at = ended + timedelta(days=1)
    assert _published(coordinator)["completed_campaign_is_current"] is False

    coordinator.last_refresh_at = ended - timedelta(seconds=1)
    assert _published(coordinator)["completed_campaign_is_current"] is True


def test_night_battery_rows_and_reserve_unchanged_with_completed_campaign() -> None:
    """AC-5: a stored or restored closing record cannot move the executed plan."""
    before = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    _restart(_store_with({"day": None, "completed_campaign": _closed()}))
    after = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
