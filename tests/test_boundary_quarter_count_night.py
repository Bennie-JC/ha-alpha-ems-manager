"""Boundary quarter count (#5581): diagnostics only, memory only.

Mode: shadow. The counter only observes; the same synthetic night problem gives
the same battery rows and reserve with the counter filled, and the option
``open_row_after_campaign_boundary`` stays off by default.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import (
    CAMPAIGN_RESTART_MAX_S,
    DEFAULT_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_diagnostics import _counters_coordinator, _FakeStore
from .test_investment_plan_unchanged import _night_problem, _wear

Q = datetime(2027, 1, 1, 12, 30, tzinfo=UTC)


def _coordinator(ended=Q, option=False):
    c = _counters_coordinator(_FakeStore())
    c.config = SimpleNamespace(open_row_after_campaign_boundary=option)
    c._last_campaign_end_at = ended
    c._boundary_quarter_outcomes = {}
    c._boundary_quarter_days = {}
    return c


def _day(c):
    return c.campaign_boundary_quarters_report["days"]


def test_predicate_true_only_within_restart_window() -> None:
    c = _coordinator(ended=None)
    assert c._is_campaign_boundary_quarter(Q) is False
    c._last_campaign_end_at = Q - timedelta(seconds=CAMPAIGN_RESTART_MAX_S)
    assert c._is_campaign_boundary_quarter(Q) is True
    c._last_campaign_end_at = Q + timedelta(seconds=CAMPAIGN_RESTART_MAX_S)
    assert c._is_campaign_boundary_quarter(Q) is True
    c._last_campaign_end_at = Q - timedelta(seconds=CAMPAIGN_RESTART_MAX_S + 1)
    assert c._is_campaign_boundary_quarter(Q) is False


def test_not_started_counted_once_with_reason_and_option_flag() -> None:
    c = _coordinator(option=True)
    c._note_charge_not_started("no_schedule_row", Q, 50.0)
    c._note_charge_not_started("no_schedule_row", Q, 50.0)
    c._note_charge_not_started("no_ownership", Q, 50.0)  # first outcome wins
    (row,) = _day(c)
    assert row == {
        "day": "2027-01-01",
        "published": 1,
        "started": 0,
        "not_started": 1,
        "not_started_reasons": {"no_schedule_row": 1},
        "quarters_option_active": 1,
    }


def test_started_counted_once_and_not_started_after_is_ignored() -> None:
    c = _coordinator()
    c._note_boundary_quarter(Q, "started", None)
    c._note_boundary_quarter(Q, "started", None)
    c._note_charge_not_started("no_schedule_row", Q, 50.0)
    (row,) = _day(c)
    assert (row["published"], row["started"], row["not_started"]) == (1, 1, 0)
    assert row["quarters_option_active"] == 0


def test_non_boundary_quarter_is_not_counted() -> None:
    c = _coordinator()
    c._note_charge_not_started("no_schedule_row", Q + timedelta(minutes=15), 50.0)
    c._last_campaign_end_at = None
    c._note_boundary_quarter(Q, "started", None)
    assert _day(c) == []


def test_published_equals_started_plus_not_started_and_days_bounded() -> None:
    c = _coordinator()
    for i in range(20):
        q = Q + timedelta(days=i)
        c._last_campaign_end_at = q
        c._note_boundary_quarter(q, "started" if i % 2 else "not_started", "x")
    days = _day(c)
    assert len(days) == 14
    assert all(d["published"] == d["started"] + d["not_started"] for d in days)


def test_note_never_raises_on_broken_state() -> None:
    c = _coordinator()
    del c.config
    c._note_charge_not_started("no_schedule_row", Q, 50.0)
    assert c._boundary_quarter_outcomes


def test_option_default_is_off() -> None:
    assert DEFAULT_OPEN_ROW_AFTER_CAMPAIGN_BOUNDARY is False


def test_night_plan_identical_with_counter_filled() -> None:
    before = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    c = _coordinator()
    c._note_charge_not_started("no_schedule_row", Q, 50.0)
    after = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    assert len(_day(c)) == 1
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


@pytest.fixture
def live_surface(hass, control_surface):
    from .test_beta24_live_charge import LiveSurface

    return LiveSurface(hass)


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_started_counted_through_the_real_tick(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """The ``started`` hook runs in the real refresh, not just as a helper."""
    from .test_beta24_live_charge import owned_live_charge, step_once
    from .test_beta27_quarter_execution import quarter_at

    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    q = quarter_at(10, 45, battery=2.0, authorised=2.0).quarter_start
    coordinator._last_campaign_end_at = q
    coordinator._boundary_quarter_outcomes = {}
    coordinator._boundary_quarter_days = {}
    await step_once(hass, coordinator, live_surface, hour=10, minute=45, second=5)
    assert coordinator._quarter is not None
    days = coordinator.campaign_boundary_quarters_report["days"]
    assert [(d["published"], d["started"]) for d in days] == [(1, 1)]
