"""Energy expectation built from a plan (synthetic data only)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.energy.expectation import (
    build_expectation,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)

TZ = ZoneInfo("Europe/Amsterdam")


def _plan(n, loads=None, pv=0.0, imp=0.3, exp=0.0):
    steps = tuple(StepPlan(i, imp, exp, 0, 0, pv, 0, 0, 0, 0) for i in range(n))
    return PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps,
        0.0,
        0.0,
        0.0,
        loads=loads or {},
    )


def _midnight(y, m, d):
    return datetime(y, m, d, tzinfo=TZ)


def test_base_only_installation():
    start = _midnight(2026, 1, 10)
    e = build_expectation(_plan(192), [0.1] * 192, 0.0, start, TZ)
    assert e.today.quarters == 96 and e.tomorrow.quarters == 96
    assert e.today.components_kwh == {}
    assert e.today.total_kwh == pytest.approx(9.6)
    assert e.today.base_kwh == pytest.approx(9.6)
    assert e.horizon == ()


def test_unexpected_ev_goes_to_ev_only():
    start = _midnight(2026, 1, 10)
    ev = [0.0] * 192
    ev[10:14] = [4.0] * 4  # kW
    e = build_expectation(_plan(192, {"ev": tuple(ev)}), [0.1] * 192, 0, start, TZ)
    assert e.today.components_kwh["ev"] == pytest.approx(4.0)
    assert e.today.base_kwh == pytest.approx(9.6)
    assert e.today.total_kwh == pytest.approx(9.6 + 4.0)
    assert e.max_deviation_kwh <= 1e-9


def test_components_sum_per_quarter():
    start = _midnight(2026, 1, 10)
    loads = {
        "ev": (2.0,) * 96,
        "airco": (1.0,) * 96,
        "boiler": (0.4,) * 96,
        "washer": (0.4,) * 96,
    }
    e = build_expectation(_plan(96, loads), [0.1] * 96, 0, start, TZ)
    d = e.today
    assert set(d.components_kwh) == {"ev", "airco", "boiler", "other"}
    for i in range(96):
        parts = d.flow.base[i] + sum(s[i] for s in d.flow.components.values())
        assert parts == pytest.approx(d.flow.total[i])
    assert d.total_kwh == pytest.approx(d.base_kwh + sum(d.components_kwh.values()))


@pytest.mark.parametrize(
    ("day", "quarters"), [((2026, 3, 29), 92), ((2026, 10, 25), 100)]
)
def test_dst_days(day, quarters):
    start = _midnight(*day)
    e = build_expectation(_plan(200), [0.1] * 200, 0, start, TZ)
    assert e.today.quarters == quarters
    assert (
        e.today.quarters + e.tomorrow.quarters + sum(h.quarters for h in e.horizon)
        == 200
    )


def test_remaining_never_negative_and_net_and_cost():
    start = _midnight(2026, 1, 10)
    plan = _plan(96, pv=0.1, imp=0.3, exp=0.1)
    e = build_expectation(
        plan,
        [0.1] * 96,
        5.0,
        start,
        TZ,
        import_price=[0.2] * 96,
        export_price=[0.1] * 96,
    )
    assert e.actual_so_far_kwh == 5.0
    assert e.remaining_kwh == pytest.approx(e.today.total_kwh)
    assert e.today.net_import_kwh == pytest.approx(96 * 0.2)
    assert e.today.pv_kwh == pytest.approx(9.6)
    assert e.today.cost_eur == pytest.approx(96 * (0.3 * 0.2 - 0.1 * 0.1))
    big = build_expectation(plan, [0.1] * 96, 50.0, start, TZ)
    assert big.remaining_kwh == pytest.approx(big.today.total_kwh)
    assert big.today.cost_eur is None


def test_gap_and_short_series():
    start = _midnight(2026, 1, 10)
    base = [0.1] * 96
    base[3] = None
    e = build_expectation(_plan(96), base, 0, start, TZ)
    assert e.today.flow.total[3] is None
    assert e.today.total_kwh == pytest.approx(9.5)
    with pytest.raises(ValueError, match="shorter"):
        build_expectation(_plan(96), [0.1] * 10, 0, start, TZ)
