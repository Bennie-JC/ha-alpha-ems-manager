"""Expectation and measured-load sensors while trading is blocked (#1342).

Synthetic data only. With the source ``own`` because of unconfirmed tariffs the
plan is still solved: the sensors that describe forecasts keep their value, the
sensors that look like an active plan stay unknown.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view
from custom_components.alpha_ems_manager.ems_runner import (
    BLOCKED_UNCONFIRMED_TARIFFS,
    SOURCE_LP,
    SOURCE_OWN,
    STATUS_OK,
)
from custom_components.alpha_ems_manager.sensor_provider import HouseholdLoad
from tests.synthetic import flat_day
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_lp_plan_source_sensors import decisions_from_view

TZ = ZoneInfo("Europe/Amsterdam")
N = 192
NOW = datetime(2026, 6, 10, 10, 7, tzinfo=TZ)

ALL_SENSORS = {
    d.key: d
    for d in (
        *sensor_module.SENSORS,
        *sensor_module.EXPECTATION_SENSORS,
        *sensor_module.EXPECTATION_TOTAL_SENSORS,
        sensor_module.EXPECTATION_HEATING_COOLING_SENSOR,
        sensor_module.EXPECTATION_BOILER_SENSOR,
        sensor_module.EXPECTATION_EV_SENSOR,
    )
}
DISPLAY_KEYS = (
    "expected_base_load",
    "expected_pv",
    "expected_remaining_load",
    "expected_net_import",
    "expected_net_export",
    "expected_boiler",
    "expected_ev_need",
)
#: Measurements of the stored day: they read the meter record, not the plan, so a
#: blocked or missing plan does not blank them.
MEASURED_KEYS = ("measured_load_so_far", "actual_load_so_far")
DISPLAYED_PLAN_KEYS = (
    "battery_planned_power",
    "next_planned_action",
    "lp_plan_series",
)
PLAN_KEYS = (
    "economic_action",
    "minimum_soc_forecast",
)


@pytest.fixture(autouse=True)
def _household_load(monkeypatch):
    monkeypatch.setattr(
        sensor_module,
        "household_load_today",
        lambda coordinator: HouseholdLoad(total_kwh=1.5, base_kwh=1.5, ev_kwh=0.0),
    )


def _view():
    steps = tuple(StepPlan(i, 0.3, 0.0, 0, 0, 0.2, 0, 0, 0, 0) for i in range(N))
    loads = {"ev": (4.0,) * 8 + (0.0,) * (N - 8), "boiler": (1.0,) * N}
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
        pv_kwh=[0.1] * N,
        soc0_kwh=1.0,
    )
    return build_plan_view(plan, problem, NOW, TZ)


def _coordinator(
    *,
    source=SOURCE_OWN,
    blocked=BLOCKED_UNCONFIRMED_TARIFFS,
    solve_status=STATUS_OK,
    view="default",
):
    """A fake with the real names whose plan-view accessors are the real ones."""
    coord = MagicMock(spec=AlphaEmsCoordinator)
    plan_view = _view() if view == "default" else view
    coord.ems_live = SimpleNamespace(
        source=source,
        blocked_reason=blocked,
        reason=None,
        quarter_decisions=decisions_from_view(plan_view),
    )
    coord.ems_shadow = SimpleNamespace(
        last_plan_view=plan_view,
        last_solve_status=solve_status,
    )
    coord.current_quarter_decision.side_effect = lambda now=None: (
        AlphaEmsCoordinator.current_quarter_decision(coord, now)
    )
    coord.lp_plan_view.side_effect = lambda: AlphaEmsCoordinator.lp_plan_view(coord)
    coord.display_plan_view.side_effect = lambda: AlphaEmsCoordinator.display_plan_view(
        coord
    )
    coord.data = {}
    coord.execution_targets = []
    coord.today_forecast = None
    coord.ev_configured = True
    coord.config = SimpleNamespace(has_pv=True)
    coord.store = SimpleNamespace(
        days={dt_util.now().date(): flat_day(dt_util.now().date(), 1.5)}
    )
    return coord


def add_forecasts(coord, *, pv=(0.5, 0.25, 0.25), has_pv=True) -> None:
    """Give the fake the load and PV forecasts a no-solve day is built from."""
    coord.data = {
        "elapsed_intervals": 0,
        "pv_today": SimpleNamespace(available=True, intervals=pv) if pv else None,
        "pv_tomorrow": SimpleNamespace(available=True, intervals=pv) if pv else None,
    }
    coord.today_forecast = SimpleNamespace(forecast_remaining_kwh=3.0)
    coord.tomorrow_forecast = SimpleNamespace(available=True, total_kwh=4.0)
    coord.config = SimpleNamespace(has_pv=has_pv)


EXPECTATION_KEYS = (
    "expected_base_load",
    "expected_pv",
    "expected_net_import",
    "expected_net_export",
)


def _value(coord, key: str):
    return ALL_SENSORS[key].value_fn(coord)


def _attrs(coord, key: str) -> dict:
    return ALL_SENSORS[key].attributes_fn(coord) or {}


def _assert_plan_sensors_blank(coord) -> None:
    """Sensors that keep reading the executed plan (``lp_plan_view``) stay blank.

    The planned-power, next-action and series sensors are not in this group any
    more: they describe the display-only plan, see
    :func:`_assert_plan_sensors_displayed`. The price sensors are valued under the
    block (flagged market price), so they are not in this group.
    """
    for key in PLAN_KEYS:
        if key in ALL_SENSORS:
            assert _value(coord, key) is None, key
    assert coord.lp_plan_view() is None


def _assert_plan_sensors_displayed(coord) -> None:
    """Under the block with a solved plan the plan sensors show it, unexecuted."""
    for key in DISPLAYED_PLAN_KEYS:
        assert _value(coord, key) is not None, key
        attrs = _attrs(coord, key)
        assert attrs["plan_executed"] is False, key
        assert attrs["plan_display_reason"] == "tariffs_unconfirmed", key
        assert attrs.get("unavailable_reason") is None, key
    assert coord.lp_plan_view() is None


def _assert_displayed_plan_sensors_unknown(coord) -> None:
    for key in DISPLAYED_PLAN_KEYS:
        assert _value(coord, key) is None, key
        attrs = _attrs(coord, key)
        assert "plan_executed" not in attrs, key
        assert "plan_display_reason" not in attrs, key


def test_blocked_with_ok_plan_fills_expectation_and_measured_sensors(
    monkeypatch,
) -> None:
    monkeypatch.setattr(dt_util, "utcnow", lambda: NOW)
    # expected_pv reads the LP series per period since #4547, which uses ``now()``.
    monkeypatch.setattr(dt_util, "now", lambda time_zone=None: NOW)
    coord = _coordinator()
    for key in (*DISPLAY_KEYS, *MEASURED_KEYS):
        if key in ALL_SENSORS:
            assert _value(coord, key) is not None, key
    assert _value(coord, "expected_pv") > 0
    assert _value(coord, "measured_load_so_far") == pytest.approx(1.5)
    _assert_plan_sensors_blank(coord)
    _assert_plan_sensors_displayed(coord)


def test_blocked_with_failed_latest_solve_keeps_everything_unknown() -> None:
    coord = _coordinator(solve_status="timeout")
    for key in DISPLAY_KEYS:
        if key in ALL_SENSORS:
            assert _value(coord, key) is None, key
    _assert_plan_sensors_blank(coord)
    _assert_displayed_plan_sensors_unknown(coord)


def test_blocked_without_a_plan_view_keeps_everything_unknown() -> None:
    coord = _coordinator(view=None)
    assert coord.display_plan_view() is None
    for key in DISPLAY_KEYS:
        if key in ALL_SENSORS:
            assert _value(coord, key) is None, key
    _assert_plan_sensors_blank(coord)
    _assert_displayed_plan_sensors_unknown(coord)


def test_other_fallback_reason_keeps_everything_unknown() -> None:
    coord = _coordinator(blocked=None)
    for key in DISPLAY_KEYS:
        if key in ALL_SENSORS:
            assert _value(coord, key) is None, key
    _assert_plan_sensors_blank(coord)
    _assert_displayed_plan_sensors_unknown(coord)


def test_lp_source_is_unchanged() -> None:
    coord = _coordinator(source=SOURCE_LP, blocked=None)
    assert coord.display_plan_view() is coord.lp_plan_view()
    assert coord.display_plan_view() is not None
    for key in DISPLAYED_PLAN_KEYS:
        attrs = _attrs(coord, key)
        assert "plan_executed" not in attrs, key
        assert "plan_display_reason" not in attrs, key


def test_display_plan_view_is_only_called_from_the_sensor_module() -> None:
    from pathlib import Path

    root = Path(sensor_module.__file__).parent
    callers = {
        p.name
        for p in root.rglob("*.py")
        if "display_plan_view" in p.read_text(encoding="utf-8")
    }
    # diagnostics.py: the read-only plan residual explanation (#4511).
    assert callers == {"sensor.py", "coordinator.py", "diagnostics.py"}
    assert "def display_plan_view" in (root / "coordinator.py").read_text("utf-8")
    assert "display_plan_view(" not in (root / "coordinator.py").read_text(
        "utf-8"
    ).replace("def display_plan_view(", "")


def test_control_readers_work_when_display_plan_view_raises() -> None:
    from custom_components.alpha_ems_manager import sensor_provider

    coord = _coordinator(source=SOURCE_LP, blocked=None)
    coord.display_plan_view.side_effect = AssertionError("control read it")
    assert coord.lp_plan_view() is coord.ems_shadow.last_plan_view
    assert sensor_provider._lp_today(coord) is not None


@pytest.mark.usefixtures("confirmed_tariffs")
def test_shadow_runner_tracks_the_status_of_the_last_real_solve() -> None:
    """Idle cycles keep the plan and its status; a failed solve replaces it."""
    from datetime import timedelta

    from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
    from tests.test_ems_shadow_runner import _coordinator as shadow_coordinator
    from tests.test_ems_shadow_runner import _view as shadow_view

    coord = shadow_coordinator()
    shadow = coord.ems_shadow
    local = datetime(2027, 1, 5, 10, 7, tzinfo=TZ)
    first = asyncio.run(shadow.async_run(coord, local, shadow_view()))
    assert first is not None and first.status == "ok"
    assert shadow.last_solve_status == STATUS_OK
    assert shadow.last_plan_view is not None
    idle = asyncio.run(
        shadow.async_run(coord, local + timedelta(seconds=5), shadow_view())
    )
    assert idle is not None and idle.status == "idle"
    assert shadow.last_solve_status == STATUS_OK
    shadow.loop.step = lambda now, inputs, events=(): PlannerOutcome(
        None, "timeout", 1.0, "quarter"
    )
    failed = asyncio.run(
        shadow.async_run(coord, local + timedelta(minutes=20), shadow_view())
    )
    assert failed is not None and failed.status == "timeout"
    assert shadow.last_solve_status == "timeout"


def test_base_load_sensors_ignore_the_plan_state() -> None:
    """The without-EV sensors read the learned forecast, never the plan (#1364)."""
    today = SimpleNamespace(forecast_total_kwh=7.5)
    tomorrow = SimpleNamespace(available=True, total_kwh=9.25, source_days=6)
    for kwargs in ({"view": None}, {"solve_status": "timeout"}, {"blocked": None}):
        coord = _coordinator(**kwargs)
        coord.today_forecast = today
        coord.tomorrow_forecast = tomorrow
        coord.data = {"today_baseline": SimpleNamespace(source_days=5)}
        assert coord.lp_plan_view() is None or kwargs == {"blocked": None}
        assert _value(coord, "expected_base_load_today") == pytest.approx(7.5)
        assert _value(coord, "expected_base_load_tomorrow") == pytest.approx(9.25)
        attrs = ALL_SENSORS["expected_base_load_tomorrow"].attributes_fn(coord)
        assert attrs["includes"] == ["base"]
        assert attrs["model_days"] == 6
        assert attrs["base_kwh"] == pytest.approx(9.25)
        today_attrs = ALL_SENSORS["expected_base_load_today"].attributes_fn(coord)
        assert today_attrs["model_days"] == 5
        assert today_attrs["source"] == "learned_baseline"


def test_base_load_sensors_are_unknown_without_a_published_forecast() -> None:
    coord = _coordinator()
    coord.today_forecast = SimpleNamespace(forecast_total_kwh=None)
    coord.tomorrow_forecast = SimpleNamespace(available=False, total_kwh=0.0)
    assert _value(coord, "expected_base_load_today") is None
    assert _value(coord, "expected_base_load_tomorrow") is None
    assert ALL_SENSORS["expected_base_load_today"].attributes_fn(coord) == {}


def test_no_solve_expectation_comes_from_the_forecasts() -> None:
    for kwargs in ({"solve_status": "timeout"}, {"view": None}):
        coord = _coordinator(**kwargs)
        add_forecasts(coord)
        assert _value(coord, "expected_base_load") == pytest.approx(3.0)
        assert _value(coord, "expected_pv") == pytest.approx(1.0)
        assert _value(coord, "expected_net_import") == pytest.approx(2.0)
        assert _value(coord, "expected_net_export") == pytest.approx(0.0)
        assert _attrs(coord, "expected_base_load")["tomorrow_kwh"] == pytest.approx(4.0)
        assert _value(coord, "expected_energy_cost") is None


def test_no_solve_without_pv_gives_net_import_not_unknown() -> None:
    coord = _coordinator(view=None)
    add_forecasts(coord, pv=None, has_pv=False)
    assert _value(coord, "expected_pv") == 0.0
    assert _value(coord, "expected_net_import") == pytest.approx(3.0)
    assert _value(coord, "expected_net_export") == 0.0


def test_no_solve_export_when_pv_exceeds_load() -> None:
    coord = _coordinator(view=None)
    add_forecasts(coord, pv=(2.0, 2.0))
    assert _value(coord, "expected_net_import") == 0.0
    assert _value(coord, "expected_net_export") == pytest.approx(1.0)


def test_no_solve_pv_counts_only_the_remaining_intervals() -> None:
    coord = _coordinator(view=None)
    add_forecasts(coord)
    coord.data["elapsed_intervals"] = 1
    assert _value(coord, "expected_pv") == pytest.approx(0.5)


def test_no_solve_without_load_forecast_stays_unknown() -> None:
    coord = _coordinator(view=None)
    add_forecasts(coord)
    coord.today_forecast = None
    for key in EXPECTATION_KEYS:
        assert _value(coord, key) is None, key


def test_solved_plan_values_ignore_the_forecasts() -> None:
    plain = _coordinator()
    forecast = _coordinator()
    add_forecasts(forecast)
    for key in EXPECTATION_KEYS:
        assert _value(forecast, key) == _value(plain, key), key
