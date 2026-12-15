"""Boiler input in the bridge: default off, validation, local readings."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    BoilerBufferLoad,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
ON = {CONF_BOILER_PLANNING_ENABLED: True}
SIGNAL = {**ON, CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}
TANK = {"sensor.tank": "51.5"}


def _coord(states: dict[str, str]):
    def get(eid):
        if eid not in states:
            return None
        return SimpleNamespace(state=states[eid], attributes={})

    return SimpleNamespace(hass=SimpleNamespace(states=SimpleNamespace(get=get)))


def test_snapshot_defaults_to_no_boiler() -> None:
    snap = b.BridgeSnapshot(
        now=T0,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
    )
    assert snap.boiler is None


@pytest.mark.parametrize("opts", [{}, {CONF_BOILER_PLANNING_ENABLED: False}])
def test_flag_off_gives_none(opts) -> None:
    assert r.boiler_from_options(_coord({}), opts) is None


def test_flag_must_be_true_not_truthy() -> None:
    assert r.boiler_from_options(_coord({}), {CONF_BOILER_PLANNING_ENABLED: 1}) is None


def test_flag_on_defaults() -> None:
    inp = r.boiler_from_options(_coord(TANK), SIGNAL)
    assert inp is not None
    assert inp.volume_l == 200
    assert (inp.t_min_c, inp.t_max_c) == (45, 60)
    assert inp.power_max_kw == 2.0
    assert inp.start_temp_c == 51.5
    assert len(inp.t_amb_c) == len(inp.draw_kwh_th) == b.MAX_STEPS == 192
    # Unknown last cycle: the earliest reachable step (feasible, never step 1).
    assert inp.legionella_by_step is not None and inp.legionella_by_step > 1
    assert math.isclose(sum(inp.draw_kwh_th[:96]), 4.0)


@pytest.mark.parametrize(
    ("state", "expected"),
    [("51.5", 51.5), ("unavailable", None), ("150", None), ("-5", None), ("nan", None)],
)
def test_start_temp_from_entity_and_no_signal(state, expected) -> None:
    inp = r.boiler_from_options(_coord({"sensor.tank": state}), SIGNAL)
    if expected is None:
        assert inp is None
    else:
        assert inp is not None
        assert inp.start_temp_c == expected


def test_missing_entity_state_gives_no_boiler() -> None:
    opts = {**ON, CONF_BOILER_TEMPERATURE_ENTITY: "sensor.gone"}
    assert r.boiler_from_options(_coord({}), opts) is None


@pytest.mark.parametrize(
    "bad",
    [
        {CONF_BOILER_VOLUME_L: math.nan},
        {CONF_BOILER_VOLUME_L: True},
        {CONF_BOILER_POWER_MAX_KW: True},
        {CONF_BOILER_VOLUME_L: "200"},
        {CONF_BOILER_VOLUME_L: None},
        {CONF_BOILER_VOLUME_L: 0},
        {CONF_BOILER_POWER_MAX_KW: math.inf},
        {CONF_BOILER_POWER_MAX_KW: 50},
        {CONF_BOILER_T_MIN_C: 70, CONF_BOILER_T_MAX_C: 65},
        {CONF_BOILER_T_MAX_C: 55},
    ],
)
def test_invalid_values_leave_the_boiler_out(bad) -> None:
    assert r.boiler_from_options(_coord({}), {**ON, **bad}) is None


def test_default_inputs_build_a_valid_buffer() -> None:
    inp = r.boiler_from_options(_coord(TANK), SIGNAL)
    assert inp is not None
    BoilerBufferLoad(
        steps=len(inp.t_amb_c),
        step_hours=b.STEP_H,
        power_max_kw=inp.power_max_kw,
        volume_l=inp.volume_l,
        t_min_c=inp.t_min_c,
        t_max_c=inp.t_max_c,
        start_temp_c=inp.start_temp_c,
        loss_per_step=inp.loss_per_step,
        t_amb_c=inp.t_amb_c,
        draw_kwh_th=inp.draw_kwh_th,
        legionella_min_c=inp.legionella_min_c,
        legionella_by_step=inp.legionella_by_step,
    )


def test_bridge_builds_a_problem_without_a_boiler() -> None:
    p = (0.2,) * 120
    fc = ForecastSeries(T0, T0, 15, p, p, p)
    snap = b.BridgeSnapshot(
        now=T0,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=T0,
        import_prices=(0.3,) * 120,
        export_prices=(0.1,) * 120,
        market_prices=(0.1,) * 120,
        load_forecast=fc,
        pv_forecast=fc,
        boiler=r.boiler_from_options(_coord({}), {**ON, CONF_BOILER_VOLUME_L: 0}),
    )
    assert snap.boiler is None
    assert b.build_problem_inputs(snap).reason == "ok"


# --- Problem.loads wiring (shadow) ---


def _fc(n: int, v: float) -> ForecastSeries:
    p = (v,) * n
    return ForecastSeries(T0, T0, 15, p, p, p)


def _snap(**kw) -> b.BridgeSnapshot:
    base = {
        "now": T0,
        "soc_kwh": 5.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "prices_start": T0,
        "import_prices": (0.3,) * 192,
        "export_prices": (0.1,) * 192,
        "market_prices": (0.1,) * 192,
        "load_forecast": _fc(192, 0.2),
        "pv_forecast": _fc(192, 0.1),
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _boiler(**kw) -> b.BoilerInputs:
    base = {
        "power_max_kw": 2.0,
        "volume_l": 200.0,
        "t_min_c": 45.0,
        "t_max_c": 65.0,
        "start_temp_c": 55.0,
        "loss_per_step": 0.002,
        "t_amb_c": (18.0,) * 192,
        "draw_kwh_th": (0.0,) * 8 + (0.5,) + (0.0,) * 183,
        "legionella_min_c": 60.0,
        "legionella_by_step": None,
    }
    base.update(kw)
    return b.BoilerInputs(**base)


def _airco() -> b.AircoInputs:
    return b.AircoInputs(
        t_out_c=(10.0,) * 192,
        start_temp_c=20.0,
        power_max_kw=2.0,
        heat_below_c=14.0,
        cool_above_c=18.0,
    )


def _loads(snap: b.BridgeSnapshot):
    res = b.build_problem_inputs(snap)
    assert res.reason == "ok"
    return res.inputs.problem


def test_no_boiler_means_the_same_loads() -> None:
    assert _loads(_snap()).loads == ()
    with_airco = _loads(_snap(airco=_airco())).loads
    assert len(with_airco) == 1
    assert not isinstance(with_airco[0], BoilerBufferLoad)


def test_boiler_load_is_added() -> None:
    problem = _loads(_snap(boiler=_boiler()))
    assert problem.steps == 192
    (load,) = problem.loads
    assert isinstance(load, BoilerBufferLoad)
    assert load.name == "boiler_buffer"


def test_airco_and_boiler_together() -> None:
    problem = _loads(_snap(airco=_airco(), boiler=_boiler()))
    airco, boiler = problem.loads
    assert not isinstance(airco, BoilerBufferLoad)
    assert isinstance(boiler, BoilerBufferLoad)
    assert build_and_solve(problem).status == "Optimal"


def test_boiler_load_returns_none_on_missing_or_invalid_inputs() -> None:
    assert b._boiler_load(None, 192) is None
    assert b._boiler_load(_boiler(t_amb_c=(18.0,) * 100), 192) is None
    assert b._boiler_load(_boiler(draw_kwh_th=(0.0,) * 100), 192) is None
    # Unreachable legionella target at step 1 makes the constructor raise.
    bad = _boiler(legionella_by_step=1, legionella_min_c=65.0, start_temp_c=45.0)
    assert b._boiler_load(bad, 192) is None
    assert b._boiler_load(_boiler(), 192) is not None


def test_lp_solves_and_reports_the_boiler_plan() -> None:
    problem = _loads(_snap(boiler=_boiler()))
    plan = solve_plan(problem)
    kw = plan.loads["boiler_buffer"]
    assert len(kw) == problem.steps
    assert all(-1e-9 <= v <= 2.0 + 1e-9 for v in kw)


def test_comfort_band_is_met() -> None:
    problem = _loads(_snap(boiler=_boiler()))
    (load,) = problem.loads
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    x = raw.load_values[load.name]
    n = load.steps
    temps = x[n : 2 * n + 1]
    assert len(temps) == n + 1
    assert all(45.0 - 1e-6 <= t <= 65.0 + 1e-6 for t in temps)


def test_boiler_role_is_modelled_only_when_valid() -> None:
    assert r._modelled_roles(_coord(TANK), SIGNAL) == {"boiler"}
    assert r._modelled_roles(_coord({}), {}) == frozenset()
    assert r._modelled_roles(_coord({}), {**ON, CONF_BOILER_VOLUME_L: 0}) == set()


def test_stored_t_max_above_device_max_is_planned_at_60_unchanged() -> None:
    opts = {**SIGNAL, CONF_BOILER_T_MAX_C: 65}
    before = dict(opts)
    inp = r.boiler_from_options(_coord(TANK), opts)
    assert inp is not None
    assert inp.t_max_c == 60
    assert opts == before
