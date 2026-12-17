"""Planned grid flows of the previous solve feed the netting headroom (#2530)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems.tariffs.year_totals import YearTotals
from custom_components.alpha_ems_manager.ems_plan_view import (
    build_plan_view,
    planned_grid_flows,
)

from .test_ems_bridge import D0, D_NOW, NY, _net_snap, _problem
from .test_ems_shadow_runner import NOW, _coordinator, _view

Q = timedelta(minutes=15)


def _real_view(now: datetime = D_NOW):
    """A view built from a real solve (december peak, battery full)."""
    n = 400
    start = (now - D0) // Q
    market = [0.05] * n
    for i in range(start + 4, start + 12):
        market[i] = 0.5
    snap = _net_snap(
        10_000.0, soc_kwh=9.0, market_prices=tuple(market), battery_capacity_kwh=10.0
    )
    problem = _problem(snap)
    plan = solve_plan(problem)
    return build_plan_view(plan, problem, now), plan


def test_no_view_or_failed_solve_gives_empty_series():
    view, _ = _real_view()
    assert planned_grid_flows(None, "ok", D_NOW, 8) == ((), ())
    assert planned_grid_flows(view, "error", D_NOW, 8) == ((), ())
    assert planned_grid_flows(view, None, D_NOW, 8) == ((), ())


def test_non_quarter_step_gives_empty_series():
    view, _ = _real_view()
    hourly = replace(view, step_h=1.0)
    assert planned_grid_flows(hourly, "ok", D_NOW, 8) == ((), ())


def test_view_anchored_two_quarters_earlier_is_shifted_and_zero_padded():
    view, plan = _real_view()
    assert sum(s.export_kwh for s in plan.steps) > 0  # the peak is exported
    first = view.anchor + 2 * Q
    steps = len(plan.steps)
    exp, imp = planned_grid_flows(view, "ok", first, steps)
    assert len(exp) == len(imp) == steps
    assert list(exp[: steps - 2]) == pytest.approx(
        [s.export_kwh for s in plan.steps[2:]]
    )
    assert list(imp[: steps - 2]) == pytest.approx(
        [s.import_kwh for s in plan.steps[2:]]
    )
    assert exp[-2:] == (0.0, 0.0) and imp[-2:] == (0.0, 0.0)
    # Longer than the old horizon: zero-padded, lengths follow the new horizon.
    exp, _ = planned_grid_flows(view, "ok", first, steps + 5)
    assert len(exp) == steps + 5 and exp[-5:] == (0.0,) * 5


def test_first_before_anchor_or_off_grid_is_unknown():
    view, _ = _real_view()
    assert planned_grid_flows(view, "ok", view.anchor - Q, 8) == ((), ())
    assert planned_grid_flows(view, "ok", view.anchor + Q / 2, 8) == ((), ())


def test_shift_is_by_utc_quarter_across_the_local_new_year():
    # 31 Dec 23:00 UTC is 00:00 local on 1 Jan 2027 (Amsterdam is UTC+1).
    now = datetime(2026, 12, 31, 22, 0, tzinfo=UTC)
    view, plan = _real_view(now)
    first = NY - Q  # 23:45 UTC, local 00:45 on 1 Jan
    shift = (first - view.anchor) // Q
    assert shift == 7
    exp, _ = planned_grid_flows(view, "ok", first, 10)
    assert list(exp[: len(plan.steps) - shift][:10]) == pytest.approx(
        [s.export_kwh for s in plan.steps[shift : shift + 10]][: len(exp)]
    )


def _coord_with_view(view, status="ok"):
    coord = _coordinator()
    coord.ems_shadow.last_plan_view = view
    coord.ems_shadow.last_solve_status = status
    return coord


def _anchored(view, anchor):
    return replace(view, anchor=anchor)


def test_snapshot_carries_series_and_netting_exports_receives_them():
    real, plan = _real_view()
    view = _anchored(real, ems_runner._quarter_floor(NOW) - 2 * Q)
    coord = _coord_with_view(view)
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    n = len(snap.import_prices)
    assert len(snap.planned_export_kwh) == len(snap.planned_import_kwh) == n
    kept = min(n, len(plan.steps) - 2)
    assert list(snap.planned_export_kwh[:kept]) == pytest.approx(
        [s.export_kwh for s in plan.steps[2 : 2 + kept]]
    )
    # Hand the snapshot to the bridge: marginal_export_prices gets the series.
    snap = replace(
        snap,
        year_totals=YearTotals(5.0, 0.0, "statistics", False),
        feed_in_prices=(0.2,) * n,
        netting_quarters=(True,) * n,
    )
    seen = {}
    real_fn = b.marginal_export_prices

    def spy(*args, **kw):
        seen.update(kw)
        return real_fn(*args, **kw)

    with patch.object(b, "marginal_export_prices", spy):
        b._netting_exports(snap, [0.35] * n, [0.3] * n, 0, 12.0)
    assert list(seen["export_consumption_kwh"]) == list(snap.planned_export_kwh)
    assert list(seen["planned_import_kwh"]) == list(snap.planned_import_kwh)


def test_snapshot_without_view_or_after_failed_solve_has_empty_series():
    real, _ = _real_view()
    view = _anchored(real, ems_runner._quarter_floor(NOW))
    for coord in (_coordinator(), _coord_with_view(view, "error")):
        snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
        assert snap.planned_export_kwh == () and snap.planned_import_kwh == ()


def test_two_consecutive_solves_keep_the_headroom_estimate_stable():
    # Feed the plan of solve 1 into solve 2 one quarter later: the shifted
    # series is the same plan, so a second shift stays consistent.
    view, plan = _real_view()
    steps = len(plan.steps)
    e1, _ = planned_grid_flows(view, "ok", view.anchor + Q, steps)
    e2, _ = planned_grid_flows(view, "ok", view.anchor + 2 * Q, steps)
    assert e1[1 : steps - 1] == e2[: steps - 2]
