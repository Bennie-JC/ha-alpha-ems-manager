"""The plan view carries the central expectation (synthetic data only)."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

TZ = ZoneInfo("Europe/Amsterdam")
N = 192
NOW = datetime(2026, 6, 10, 10, 7, tzinfo=TZ)


def _plan(loads=None, pv=0.0):
    steps = tuple(StepPlan(i, 0.3, 0.0, 0, 0, pv, 0, 0, 0, 0) for i in range(N))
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


def _problem():
    return SimpleNamespace(
        step_h=0.25,
        import_price=[0.3] * N,
        export_price=[0.05] * N,
        load_kwh=[0.1] * N,
        pv_kwh=[0.0] * N,
        soc0_kwh=1.0,
    )


def test_view_expectation_parts_sum_to_total_every_quarter() -> None:
    loads = {"ev": (4.0,) * 8 + (0.0,) * (N - 8), "boiler": (1.0,) * N}
    view = build_plan_view(_plan(loads, pv=0.2), _problem(), NOW, TZ)
    exp = view.expectation
    assert exp is not None and exp.today is not None
    assert set(exp.today.components_kwh) == {"ev", "boiler"}
    for day in (exp.today, exp.tomorrow, *exp.horizon):
        assert day is not None
        flow = day.flow
        for q, total in enumerate(flow.total):
            parts = flow.base[q] + sum(c[q] for c in flow.components.values())
            parts += flow.residual[q]
            assert abs(parts - total) < 1e-9
    assert exp.max_deviation_kwh < 1e-9


def test_without_equipment_expectation_is_base_load_only() -> None:
    view = build_plan_view(_plan(), _problem(), NOW, TZ)
    exp = view.expectation
    assert exp is not None and exp.today is not None
    assert exp.today.components_kwh == {}
    assert abs(exp.today.total_kwh - exp.today.base_kwh) < 1e-9
    assert exp.today.base_kwh > 0


def test_view_without_tz_has_no_expectation() -> None:
    assert build_plan_view(_plan(), _problem(), NOW).expectation is None


def test_view_carries_measured_actual_without_changing_remaining() -> None:
    zero = build_plan_view(_plan(), _problem(), NOW, TZ).expectation
    three = build_plan_view(
        _plan(), _problem(), NOW, TZ, actual_so_far_kwh=3.0
    ).expectation
    assert zero is not None and three is not None
    assert three.actual_so_far_kwh == 3.0
    assert three.remaining_kwh == zero.remaining_kwh == three.today.total_kwh


def test_runner_passes_measured_actual_to_the_plan_view() -> None:
    from custom_components.alpha_ems_manager.ems_runner import (
        _measured_so_far_kwh,
        _plan_view_with_expectation,
    )

    view = _plan_view_with_expectation(_plan(), _problem(), NOW, TZ, 3.0)
    assert view.expectation is not None
    assert view.expectation.actual_so_far_kwh == 3.0
    ok = SimpleNamespace(today_forecast=SimpleNamespace(actual_so_far_kwh=3.0))
    assert _measured_so_far_kwh(ok) == 3.0


def test_missing_today_forecast_gives_zero_without_raising() -> None:
    from custom_components.alpha_ems_manager.ems_runner import _measured_so_far_kwh

    for coordinator in (
        SimpleNamespace(),
        SimpleNamespace(today_forecast=None),
        SimpleNamespace(today_forecast=SimpleNamespace(actual_so_far_kwh=None)),
        SimpleNamespace(today_forecast=SimpleNamespace(actual_so_far_kwh=-2.0)),
    ):
        assert _measured_so_far_kwh(coordinator) == 0.0


def test_runner_cycle_passes_price_low_confidence_to_the_plan_view() -> None:
    import inspect

    from custom_components.alpha_ems_manager import ems_runner

    src = inspect.getsource(ems_runner)
    assert "modelled_price=snapshot.price_low_confidence" in src
    flags = (False,) * 90 + (True,) * 6
    view = ems_runner._plan_view_with_expectation(
        _plan({"boiler_buffer": (2.0,) * N}), _problem(), NOW, TZ, 0.0, flags
    )
    assert view.modelled_price[:96] == flags
    assert view.expectation.tomorrow.modelled_quarters == 6
    assert view.expectation.tomorrow.boiler_kwh_excluded_modelled == 3.0
