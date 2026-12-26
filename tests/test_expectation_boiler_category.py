"""The planned ``boiler_buffer`` load counts as boiler energy (#3508).

Synthetic data only. Goes through ``build_plan_view`` (the real call site of
``build_expectation``) and the expected-boiler sensor.
"""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

TZ = ZoneInfo("Europe/Amsterdam")
N = 192
NOW = datetime(2026, 6, 10, 0, 0, tzinfo=TZ)
OTHERS = {
    "ev": (4.0,) * 8 + (0.0,) * (N - 8),
    "airco": (0.5,) * N,
    "washer": (0.2,) * N,
}


def _view(loads):
    steps = tuple(StepPlan(i, 0.3, 0.0, 0, 0, 0.2, 0, 0, 0, 0) for i in range(N))
    plan = PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps,
        0.0,
        0.0,
        0.0,
        loads=loads,
    )
    problem = SimpleNamespace(
        step_h=0.25,
        import_price=[0.3] * N,
        export_price=[0.05] * N,
        load_kwh=[0.1] * N,
        pv_kwh=[0.0] * N,
        soc0_kwh=1.0,
    )
    return build_plan_view(plan, problem, NOW, TZ)


def _coordinator(view):
    return SimpleNamespace(
        lp_plan_view=lambda: view,
        display_plan_view=lambda: view,
        today_forecast=SimpleNamespace(
            actual_so_far_kwh=0.0, forecast_remaining_kwh=None
        ),
        tomorrow_forecast=None,
        ev_configured=False,
        data={},
    )


def test_boiler_buffer_feeds_the_expected_boiler_sensor() -> None:
    # 2 kW for 96 quarters (24 h at 0.25 h) = 48 kWh today; 1 kW tomorrow = 24.
    loads = {"boiler_buffer": (2.0,) * 96 + (1.0,) * 96}
    coordinator = _coordinator(_view(loads))
    sensor = sensor_module.EXPECTATION_BOILER_SENSOR
    assert sensor.value_fn(coordinator) == pytest.approx(12.0 * 4, abs=0.01)
    attrs = sensor.attributes_fn(coordinator)
    assert attrs["tomorrow_kwh"] == pytest.approx(24.0, abs=0.01)
    assert attrs["covers"] == "plan_remaining_today"


def test_no_boiler_energy_keeps_unknown_not_planned() -> None:
    coordinator = _coordinator(_view({}))
    sensor = sensor_module.EXPECTATION_BOILER_SENSOR
    assert sensor.value_fn(coordinator) is None
    assert sensor.attributes_fn(coordinator)["unavailable_reason"] in (
        "not_planned",
        "not_configured",
    )


def test_other_categories_are_unchanged_by_the_boiler_buffer() -> None:
    without = _view(OTHERS).expectation.today
    with_boiler = _view({**OTHERS, "boiler_buffer": (1.0,) * N}).expectation.today
    for key in ("ev", "airco", "other"):
        assert with_boiler.components_kwh[key] == pytest.approx(
            without.components_kwh[key]
        )
    assert with_boiler.components_kwh["boiler"] == pytest.approx(24.0)
    assert "boiler" not in without.components_kwh
    assert with_boiler.base_kwh == pytest.approx(without.base_kwh)


def _view_masked(loads, flags):
    steps = tuple(StepPlan(i, 0.3, 0.0, 0, 0, 0.2, 0, 0, 0, 0) for i in range(N))
    plan = PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        steps,
        0.0,
        0.0,
        0.0,
        loads=loads,
    )
    problem = SimpleNamespace(
        step_h=0.25,
        import_price=[0.3] * N,
        export_price=[0.05] * N,
        load_kwh=[0.1] * N,
        pv_kwh=[0.0] * N,
        soc0_kwh=1.0,
    )
    return build_plan_view(plan, problem, NOW, TZ, modelled_price=flags)


def test_modelled_price_mask_rule() -> None:
    from custom_components.alpha_ems_manager.ems.energy.expectation import (
        modelled_price_mask,
    )

    assert modelled_price_mask(None, 3) == (False,) * 3
    assert modelled_price_mask((), 3) == (False,) * 3
    assert modelled_price_mask((False, True), 4) == (False, True, False, False)
    assert modelled_price_mask((True,) * 5, 2) == (True, True)


def test_no_flags_leaves_everything_unchanged() -> None:
    loads = {"boiler_buffer": (2.0,) * 96 + (1.0,) * 96, **OTHERS}
    plain = _view(loads).expectation
    for flags in (None, (False,) * N):
        masked = _view_masked(loads, flags).expectation
        for a, b in ((plain.today, masked.today), (plain.tomorrow, masked.tomorrow)):
            assert a.components_kwh == b.components_kwh
            assert a.total_kwh == b.total_kwh
            assert a.base_kwh == b.base_kwh
            assert b.modelled_quarters == 0
            assert b.boiler_kwh_excluded_modelled == 0.0


def test_partially_modelled_tomorrow_drops_boiler_energy_and_stays_consistent() -> None:
    loads = {"boiler_buffer": (2.0,) * 96 + (1.0,) * 96, **OTHERS}
    plain = _view(loads).expectation.tomorrow
    # Tomorrow's last 8 quarters (steps 184..191) are modelled: 1 kW * 0.25 h each.
    flags = (False,) * 184 + (True,) * 8
    view = _view_masked(loads, flags)
    day = view.expectation.tomorrow
    assert day.modelled_quarters == 8
    assert day.boiler_kwh_excluded_modelled == pytest.approx(2.0)
    assert day.components_kwh["boiler"] == pytest.approx(
        plain.components_kwh["boiler"] - 2.0
    )
    assert plain.total_kwh - day.total_kwh == pytest.approx(2.0)
    assert day.total_kwh == pytest.approx(
        day.base_kwh + sum(day.components_kwh.values())
    )
    assert day.cost_eur == plain.cost_eur
    assert day.import_kwh == plain.import_kwh
    assert view.expectation.today.modelled_quarters == 0
    assert view.modelled_price == flags
    sensor = sensor_module.EXPECTATION_BOILER_SENSOR
    attrs = sensor.attributes_fn(_coordinator(view))
    assert attrs["tomorrow_kwh"] == pytest.approx(22.0, abs=0.01)
    assert attrs["modelled_price_quarters"] == {"today": 0, "tomorrow": 8}
    assert attrs["boiler_kwh_excluded_modelled"]["tomorrow"] == pytest.approx(2.0)
    assert attrs["boiler_kwh_excluded_modelled"]["today"] == 0.0


def test_fully_modelled_tomorrow_shows_zero_not_none() -> None:
    loads = {"boiler_buffer": (2.0,) * 96 + (1.0,) * 96}
    view = _view_masked(loads, (False,) * 96 + (True,) * 96)
    attrs = sensor_module.EXPECTATION_BOILER_SENSOR.attributes_fn(_coordinator(view))
    assert attrs["tomorrow_kwh"] == 0.0
    assert attrs["modelled_price_quarters"]["tomorrow"] == 96
    assert attrs["boiler_kwh_excluded_modelled"]["tomorrow"] == pytest.approx(24.0)


def test_plan_rows_skip_modelled_quarters(monkeypatch) -> None:
    from homeassistant.util import dt as dt_util

    monkeypatch.setattr(dt_util, "now", lambda: NOW)
    monkeypatch.setattr(dt_util, "as_local", lambda d: d.astimezone(TZ))
    monkeypatch.setattr(sensor_module, "entry_options", lambda c: {})
    import custom_components.alpha_ems_manager.ems_runner as runner

    monkeypatch.setattr(runner, "boiler_from_options", lambda *a, **k: None)
    loads = {"boiler_buffer": (2.0,) * 192}
    flags = (False,) * 144 + (True,) * 48  # tomorrow from 12:00 is modelled
    rows = sensor_module._boiler_plan_rows(_coordinator(_view_masked(loads, flags)))
    # Runs are keyed by their start day; the run crosses midnight and ends at
    # the first modelled quarter (tomorrow 12:00).
    assert sum(r["kwh"] for r in rows) == pytest.approx(2.0 * 0.25 * 144)
    assert rows[-1]["end"] == "12:00"
    plain = sensor_module._boiler_plan_rows(_coordinator(_view(loads)))
    assert sum(r["kwh"] for r in plain) == pytest.approx(2.0 * 0.25 * 192)
