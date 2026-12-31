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


# --- export_row_trace: one case per row_class value (#4939) -----------------


def _xrow(i: int, action: str = "export", **kw):
    from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec

    start = D_NOW.replace(minute=0, second=0, microsecond=0) + Q * i
    return RowSpec(start, start + Q, action, 1.0, 1.0, 1.0, 0.0, 0.0, **kw)


def test_row_class_values_are_exactly_the_documented_set():
    assert set(ems_runner.EXPORT_ROW_CLASSES) == {
        "absent",
        "modelled_price",
        "leading_run",
        "not_executable",
        "none",
    }


def test_row_class_absent_when_no_row_covers_the_quarter():
    now = _xrow(0).start
    rec = ems_runner.export_row_trace([_xrow(3)], now, commanded_battery_kw=0.0)
    assert rec["row_class"] == "absent"
    assert "present" not in rec
    assert rec["commanded_battery_kw"] == 0.0
    assert rec["quarter_start"] == now.isoformat()


def test_row_class_modelled_price():
    row = _xrow(0)
    rec = ems_runner.export_row_trace([row], row.start, frozenset({row.start}))
    assert rec["row_class"] == "modelled_price"
    assert rec["not_executable"] == "modelled_price"


def test_row_class_leading_run_when_cut_by_a_gap():
    rows = [_xrow(0), _xrow(2)]  # quarter 1 missing: the second row is cut
    rec = ems_runner.export_row_trace(rows, rows[1].start)
    assert rec["row_class"] == "leading_run"
    assert ems_runner.export_row_trace(rows, rows[0].start)["row_class"] == "none"


def test_row_class_not_executable_keeps_the_hold_reason():
    row = _xrow(
        0, "self_consume", not_executable="hold_not_executable", hold_reason="dwell"
    )
    rec = ems_runner.export_row_trace([row], row.start)
    assert rec["row_class"] == "not_executable"
    assert rec["not_executable"] == "hold_not_executable"
    assert rec["hold_reason"] == "dwell"


def test_row_class_none_for_a_published_export_row():
    row = _xrow(0)
    rec = ems_runner.export_row_trace([row], row.start)
    assert rec["row_class"] == "none"
    assert rec["not_executable"] is None


def test_export_row_trace_never_changes_the_published_target():
    rows = [_xrow(0), _xrow(1), _xrow(3)]
    modelled = frozenset({rows[1].start})
    before = ems_runner.lp_export_target(rows, rows[0].start, 1.0, modelled)
    snapshot = list(rows)
    ems_runner.export_row_trace(rows, rows[0].start, modelled, 1.0)
    assert rows == snapshot
    assert ems_runner.lp_export_target(rows, rows[0].start, 1.0, modelled) == before


# --- export_campaign_min_kwh: runs adjacent in time (#5171) -----------------


def _kxrow(i: int, kwh: float, action: str = "export"):
    from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec

    start = D_NOW.replace(minute=0, second=0, microsecond=0) + Q * i
    return RowSpec(
        start, start + Q, action, kwh, 0.0, kwh if action == "export" else 0.0, 0.0, 0.0
    )


def _shape_1345() -> list:
    """The 13:45Z shape: one 0.029 kWh row, self-consume quarters, a later run."""
    small = [_kxrow(0, 0.029)]
    gap = [_kxrow(i, 0.0, "self_consume") for i in range(1, 9)]
    later = [_kxrow(i, 1.0) for i in range(9, 13)]
    return small + gap + later


def test_min_zero_keeps_the_merged_campaign():
    rows = _shape_1345()
    target = ems_runner.lp_export_target(rows, rows[0].start, 1.0)
    assert target is not None
    assert target["window_start"] == rows[0].start.isoformat()
    assert target["window_end"] == rows[-1].end.isoformat()
    assert (
        ems_runner.lp_export_target(rows, rows[0].start, 1.0, min_campaign_kwh=0.0)
        == target
    )


def test_min_publishes_only_the_later_run():
    rows = _shape_1345()
    target = ems_runner.lp_export_target(rows, rows[0].start, 1.0, min_campaign_kwh=0.3)
    assert target is not None
    assert target["window_start"] == rows[9].start.isoformat()
    assert target["window_end"] == rows[12].end.isoformat()
    assert target["battery_target_kwh"] == pytest.approx(4.0)
    assert all(
        q["start"] >= rows[9].start.isoformat() for q in target["quarter_schedule"]
    )


def test_min_above_every_run_publishes_nothing():
    rows = _shape_1345()
    assert (
        ems_runner.lp_export_target(rows, rows[0].start, 1.0, min_campaign_kwh=10.0)
        is None
    )
    only_small = [_kxrow(0, 0.029), _kxrow(1, 0.0, "self_consume")]
    assert (
        ems_runner.lp_export_target(
            only_small, only_small[0].start, 1.0, min_campaign_kwh=0.3
        )
        is None
    )


def test_min_splits_export_rows_around_a_self_consume_row():
    rows = [_kxrow(0, 0.2), _kxrow(1, 0.0, "self_consume"), _kxrow(2, 0.2)]
    # Each run alone is below 0.3; merged they would be 0.4 and pass.
    assert ems_runner.lp_export_target(rows, rows[0].start, 1.0) is not None
    assert (
        ems_runner.lp_export_target(rows, rows[0].start, 1.0, min_campaign_kwh=0.3)
        is None
    )
    adjacent = [_kxrow(0, 0.2), _kxrow(1, 0.2)]
    target = ems_runner.lp_export_target(
        adjacent, adjacent[0].start, 1.0, min_campaign_kwh=0.3
    )
    assert target is not None and target["battery_target_kwh"] == pytest.approx(0.4)


@pytest.mark.parametrize("raw", [None, "x", -1, float("nan"), float("inf"), 0, "0"])
def test_export_campaign_min_cleans_unusable_values_to_off(raw):
    assert ems_runner.export_campaign_min(raw) == 0.0


def test_export_campaign_min_keeps_a_positive_value():
    assert ems_runner.export_campaign_min("0.3") == pytest.approx(0.3)
