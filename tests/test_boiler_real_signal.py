"""Boiler planning needs a real temperature reading (no silent start value)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_DEVICE,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
    CONF_PERMIT_BOILER,
    CONTROL_MODE_ACTIVE,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
ON = {CONF_BOILER_PLANNING_ENABLED: True}
SIGNAL = {**ON, CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}


def _coord(states: dict[str, str]):
    def get(eid):
        if eid not in states:
            return None
        return SimpleNamespace(state=states[eid], attributes={})

    return SimpleNamespace(hass=SimpleNamespace(states=SimpleNamespace(get=get)))


def _snap(boiler) -> b.BridgeSnapshot:
    p = ForecastSeries(T0, T0, 15, (0.2,) * 192, (0.2,) * 192, (0.2,) * 192)
    return b.BridgeSnapshot(
        now=T0,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=T0,
        import_prices=(0.3,) * 192,
        export_prices=(0.1,) * 192,
        market_prices=(0.1,) * 192,
        load_forecast=p,
        pv_forecast=p,
        boiler=boiler,
    )


@pytest.mark.parametrize(
    "options",
    [ON, {**ON, CONF_BOILER_TEMPERATURE_ENTITY: "sensor.gone"}],
)
def test_no_reading_gives_no_boiler_and_no_lp_load(options) -> None:
    coordinator = _coord({})
    assert r.boiler_from_options(coordinator, options) is None
    assert r.boiler_planning_state(coordinator, options) == "no_temperature_signal"
    snap = _snap(r.boiler_from_options(coordinator, options))
    problem = b.build_problem_inputs(snap).inputs.problem
    assert not any("boiler" in load.name for load in problem.loads)


def test_reading_gives_unchanged_inputs_and_active_state() -> None:
    coordinator = _coord({"sensor.tank": "48.0"})
    inp = r.boiler_from_options(coordinator, SIGNAL)
    assert inp is not None
    assert inp.start_temp_c == 48.0
    assert inp.t_amb_c[0] == 15.0
    assert sum(inp.draw_kwh_th[:96]) == pytest.approx(4.0)
    assert r.boiler_planning_state(coordinator, SIGNAL) == "active"
    problem = b.build_problem_inputs(_snap(inp)).inputs.problem
    assert any("boiler" in load.name for load in problem.loads)


def test_other_states() -> None:
    coordinator = _coord({"sensor.tank": "48.0"})
    assert r.boiler_planning_state(coordinator, {}) == "off"
    bad = {**SIGNAL, CONF_BOILER_VOLUME_L: 0}
    assert r.boiler_planning_state(coordinator, bad) == "invalid_options"


def test_no_reading_makes_no_write() -> None:
    options = {
        **ON,
        CONF_PERMIT_BOILER: True,
        CONF_BOILER_DEVICE: "synthetic-device",
    }
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    hass.states.get = lambda _eid: None
    coord = SimpleNamespace(
        hass=hass,
        control_mode=CONTROL_MODE_ACTIVE,
        entry=SimpleNamespace(data={}, options=options),
        boiler_write_store=None,
    )
    inputs = SimpleNamespace(boiler=r.boiler_from_options(coord, options))
    outcome = SimpleNamespace(
        status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [2.0, 2.0]})
    )
    runner = r.ShadowRunner()
    asyncio.run(runner._write_boiler(coord, T0, inputs, outcome))
    assert inputs.boiler is None
    hass.services.async_call.assert_not_called()


def _fresh_tracker(monkeypatch):
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )

    tracker = LegionellaTracker()
    monkeypatch.setattr(r, "_legionella_tracker", tracker)
    return tracker


def test_unknown_cycle_plans_earliest_reachable_step(monkeypatch) -> None:
    _fresh_tracker(monkeypatch)
    inp = r.boiler_from_options(_coord({"sensor.tank": "48.0"}), SIGNAL, now=T0)
    assert inp is not None
    assert inp.legionella_by_step is not None
    assert inp.legionella_by_step > 1
    problem = b.build_problem_inputs(_snap(inp)).inputs.problem
    assert any("boiler" in load.name for load in problem.loads)


def test_recent_cycle_gives_later_due_step_and_report(monkeypatch) -> None:
    from datetime import timedelta

    tracker = _fresh_tracker(monkeypatch)
    coordinator = _coord({"sensor.tank": "48.0"})
    unknown = r.boiler_from_options(coordinator, SIGNAL, now=T0)
    tracker.last_cycle = T0 - timedelta(days=6, hours=20)
    recent = r.boiler_from_options(coordinator, SIGNAL, now=T0)
    assert recent.legionella_by_step > unknown.legionella_by_step
    report = r.boiler_legionella_report(coordinator, SIGNAL, now=T0)
    assert report["by_step"] == recent.legionella_by_step
    assert report["last_cycle"] == tracker.last_cycle.isoformat()
    assert report["next_due"] == (tracker.last_cycle + timedelta(days=7)).isoformat()


def test_hot_reading_never_sets_last_cycle_in_planning_or_report(monkeypatch) -> None:
    tracker = _fresh_tracker(monkeypatch)
    hot = _coord({"sensor.tank": "61.0"})
    r.boiler_legionella_report(hot, SIGNAL, now=T0)
    r.boiler_planning_state(hot, SIGNAL)
    r.boiler_from_options(hot, SIGNAL, now=T0)
    assert tracker.last_cycle is None


def test_coordinator_tracker_wins_over_module_fallback(monkeypatch) -> None:
    from datetime import timedelta

    fallback = _fresh_tracker(monkeypatch)
    coordinator = _coord({"sensor.tank": "48.0"})
    coordinator.legionella_tracker = type(fallback)()
    coordinator.legionella_tracker.last_cycle = T0 - timedelta(days=2)
    report = r.boiler_legionella_report(coordinator, SIGNAL, now=T0)
    assert report["last_cycle"] == coordinator.legionella_tracker.last_cycle.isoformat()
    assert fallback.last_cycle is None


def test_unreachable_setup_is_a_state_not_an_error(monkeypatch) -> None:
    _fresh_tracker(monkeypatch)
    opts = {
        **SIGNAL,
        r.CONF_BOILER_POWER_MAX_KW: r.MIN_BOILER_POWER_MAX_KW,
        CONF_BOILER_VOLUME_L: r.MAX_BOILER_VOLUME_L,
    }
    coordinator = _coord({"sensor.tank": "30.0"})
    assert r._boiler_build(coordinator, opts, 1)[0] == "legionella_unreachable"
    assert r.boiler_from_options(coordinator, opts) is None
    assert r.boiler_legionella_report(coordinator, opts)["by_step"] is None


def test_planning_off_has_no_legionella_values(monkeypatch) -> None:
    _fresh_tracker(monkeypatch)
    report = r.boiler_legionella_report(_coord({}), {}, now=T0)
    assert report == {
        "last_cycle": None,
        "next_due": None,
        "peak_c": None,
        "window_count": 0,
        "by_step": None,
        "extra_kwh": {"learned": None, "default": 1.6, "used": 1.6},
        # Added by #4922 (e87c73c): the cycle list and the planned-by-EMS flag.
        "cycles": [],
        "planned_by_ems": None,
    }
    assert r.boiler_planning_state(_coord({}), {}) == "off"


def _boiler_name(problem) -> str:
    return next(x.spec.name for x in problem.loads if "boiler" in x.spec.name)


def _solve_boiler(inp):
    """Solve the joint problem for ``inp``; return (steps, temperature series)."""
    from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

    problem = b.build_problem_inputs(_snap(inp)).inputs.problem
    raw = build_and_solve(problem)
    assert raw.status.lower() == "optimal"
    n = problem.steps
    return n, raw.load_values[_boiler_name(problem)][n : 2 * n + 1]


def test_solved_plan_reaches_60c_by_the_due_step(monkeypatch) -> None:
    _fresh_tracker(monkeypatch)
    inp = r.boiler_from_options(_coord({"sensor.tank": "48.0"}), SIGNAL, now=T0)
    assert inp.legionella_by_step is not None
    _, temps = _solve_boiler(inp)
    assert temps[inp.legionella_by_step] >= 60.0 - 1e-6


def test_no_cycle_is_skipped_over_a_seven_day_schedule(monkeypatch) -> None:
    """Plan once a day for 8 days; every solved plan must meet its due step."""
    from datetime import timedelta

    tracker = _fresh_tracker(monkeypatch)
    temp = 48.0
    cycles: list[datetime] = []
    for day in range(8):
        now = T0 + timedelta(days=day)
        inp = r.boiler_from_options(_coord({"sensor.tank": str(temp)}), SIGNAL, now=now)
        assert inp is not None
        _, temps = _solve_boiler(inp)
        by_step = inp.legionella_by_step
        if by_step is not None:
            assert temps[by_step] >= 60.0 - 1e-6
        # Walk the planned day: the first >= 60 C step stands for a recognised
        # run (the run recogniser itself is tested in test_boiler_legionella).
        for k in range(1, 97):
            if temps[k] >= 60.0 - 1e-6:
                stamp = now + timedelta(minutes=15 * k)
                if tracker.last_cycle is None or stamp - tracker.last_cycle > timedelta(
                    hours=12
                ):
                    tracker.last_cycle = stamp
                    cycles.append(stamp)
        temp = round(float(temps[96]), 2)
    assert cycles, "a cycle must happen"
    stamps = cycles
    # Consecutive cycles are never more than 7 days apart (first one is early).
    assert stamps[0] <= T0 + timedelta(days=1)
    for a, c in pairwise(stamps):
        assert c - a <= timedelta(days=7, minutes=15)
    assert T0 + timedelta(days=8) - stamps[-1] <= timedelta(days=7, minutes=15)


def test_planning_makes_no_service_call_at_runtime(monkeypatch) -> None:
    _fresh_tracker(monkeypatch)
    coordinator = _coord({"sensor.tank": "48.0"})
    coordinator.hass.services = MagicMock()
    coordinator.hass.states.async_set = MagicMock()
    r.boiler_from_options(coordinator, SIGNAL, now=T0)
    r.boiler_planning_state(coordinator, SIGNAL)
    r.boiler_legionella_report(coordinator, SIGNAL, now=T0)
    assert coordinator.hass.services.mock_calls == []
    coordinator.hass.states.async_set.assert_not_called()


def test_report_carries_peak_and_window_count(monkeypatch) -> None:
    tracker = _fresh_tracker(monkeypatch)
    coordinator = _coord({"sensor.tank": "48.0"})
    report = r.boiler_legionella_report(coordinator, SIGNAL, now=T0)
    assert report["peak_c"] is None
    assert report["window_count"] == 0
    tracker.peak_c = 63.5
    tracker.windows = [{"start": "a", "end": "b", "peak_c": 63.5}]
    report = r.boiler_legionella_report(coordinator, SIGNAL, now=T0)
    assert report["peak_c"] == 63.5
    assert report["window_count"] == 1
