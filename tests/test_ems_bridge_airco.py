"""Airco load in the bridge: default off, thresholds, local readings."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    AIRCO_THERMAL_A,
    AIRCO_THERMAL_B,
    AIRCO_THERMAL_C,
)
from custom_components.alpha_ems_manager.ems.assets.airco import AircoLoad
from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    DEFAULT_COP_COOLING,
    DEFAULT_COP_HEATING,
    CopParams,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)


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
        "import_prices": (0.3,) * 120,
        "export_prices": (0.1,) * 120,
        "market_prices": (0.1,) * 120,
        "load_forecast": _fc(120, 0.2),
        "pv_forecast": _fc(120, 0.1),
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _inputs(t: float, **kw) -> b.AircoInputs:
    base = {
        "t_out_c": (t,) * b.MAX_STEPS,
        "start_temp_c": 22.0,
        "power_max_kw": 2.0,
        "heat_below_c": 14.0,
        "cool_above_c": 18.0,
    }
    base.update(kw)
    return b.AircoInputs(**base)


def _airco(t: float, **kw) -> AircoLoad:
    res = b.build_problem_inputs(_snap(airco=_inputs(t, **kw)))
    assert res.reason == "ok"
    (load,) = res.inputs.problem.loads
    assert load.spec.steps == res.inputs.problem.steps
    return load


def _caps(load: AircoLoad):
    n = load.steps
    bounds = load.bounds(n)
    return [u for _, u in bounds[:n]], [u for _, u in bounds[n : 2 * n]]


def test_default_off_has_no_loads():
    res = b.build_problem_inputs(_snap())
    assert res.inputs.problem.loads == ()


def test_heat_mode():
    load = _airco(10.0)
    heat, cool = _caps(load)
    assert load.name == "airco" and load.spec.power_max_kw == 2.0
    assert all(c == 0.0 for c in cool)
    assert heat == pytest.approx([2.0 * c for c in load.cop_heat])


def test_cool_mode():
    load = _airco(30.0)
    heat, cool = _caps(load)
    assert all(h == 0.0 for h in heat)
    assert cool == pytest.approx([2.0 * c for c in load.cop_cool])


@pytest.mark.parametrize("t", [16.0, 14.0, 18.0])
def test_dead_band_and_edges_are_idle(t):
    heat, cool = _caps(_airco(t))
    assert all(h == 0.0 for h in heat) and all(c == 0.0 for c in cool)


def test_start_temp_passed_through():
    assert _airco(10.0, start_temp_c=19.5).start_temp_c == 19.5


def test_short_series_adds_no_airco_but_stays_ok():
    res = b.build_problem_inputs(_snap(airco=_inputs(10.0, t_out_c=(10.0,) * 5)))
    assert res.reason == "ok" and res.inputs.problem.loads == ()


def test_airco_without_gates_unchanged():
    load = AircoLoad(
        steps=4,
        t_out_c=(5.0,) * 4,
        start_temp_c=22.0,
        a=0.9,
        b=0.5,
        c=0.1,
        power_max_kw=2.0,
    )
    heat, cool = _caps(load)
    assert heat == pytest.approx([2.0 * c for c in load.cop_heat])
    assert cool == pytest.approx([2.0 * c for c in load.cop_cool])


def test_gate_length_validated():
    with pytest.raises(ValueError, match="heat_allowed"):
        AircoLoad(
            steps=4,
            t_out_c=(5.0,) * 4,
            start_temp_c=22.0,
            a=0.9,
            b=0.5,
            c=0.1,
            power_max_kw=2.0,
            heat_allowed=(True,),
        )


def _coord(states: dict[str, tuple[str, dict]], *, indoor: bool = True):
    if indoor:
        states = {"sensor.in": ("21.0", {}), **states}

    def get(eid):
        if eid not in states:
            return None
        st, attrs = states[eid]
        return SimpleNamespace(state=st, attributes=attrs)

    return SimpleNamespace(hass=SimpleNamespace(states=SimpleNamespace(get=get)))


OPTS = {
    "airco_planning_enabled": True,
    "airco_outdoor_temperature_entity": "sensor.out",
    "airco_indoor_temperature_entity": "sensor.in",
}


def test_runner_reads_sensor_and_indoor():
    c = _coord({"sensor.out": ("10.0", {}), "sensor.in": ("21.5", {})})
    a = r.airco_from_options(
        c, {**OPTS, "airco_indoor_temperature_entity": "sensor.in"}
    )
    assert a.t_out_c[0] == 10.0 and a.start_temp_c == 21.5
    assert (a.power_max_kw, a.heat_below_c, a.cool_above_c) == (2.0, 14.0, 18.0)


def test_runner_reads_weather_attribute():
    c = _coord(
        {"weather.home": ("sunny", {"temperature": 31.0}), "sensor.in": ("20.0", {})}
    )
    o = {
        **OPTS,
        "airco_outdoor_temperature_entity": "weather.home",
        "airco_indoor_temperature_entity": "sensor.in",
    }
    a = r.airco_from_options(c, o)
    assert a.t_out_c[0] == 31.0 and a.start_temp_c == 20.0


def test_runner_off_or_absent():
    c = _coord({"sensor.out": ("10.0", {})})
    assert r.airco_from_options(c, {}) is None
    assert r.airco_from_options(c, {**OPTS, "airco_planning_enabled": False}) is None


@pytest.mark.parametrize("state", ["unavailable", "unknown", "abc", "nan", "99", "-50"])
def test_runner_unreadable_logs_once(state, caplog, monkeypatch):
    monkeypatch.setattr(r, "_airco_unreadable_logged", False)
    c = _coord({"sensor.out": (state, {})})
    with caplog.at_level(logging.INFO, logger=r.__name__):
        assert r.airco_from_options(c, OPTS) is None
        assert r.airco_from_options(c, OPTS) is None
    msgs = [m for m in caplog.records if m.levelno == logging.INFO]
    assert len(msgs) == 1 and "sensor.out" not in msgs[0].getMessage()


def test_runner_missing_entity_config(monkeypatch):
    monkeypatch.setattr(r, "_airco_unreadable_logged", True)
    c = _coord({})
    assert r.airco_from_options(c, {"airco_planning_enabled": True}) is None


@pytest.mark.parametrize(("t_out", "gated_off"), [(10.0, "cool"), (30.0, "heat")])
def test_lp_solves_with_the_airco_in_the_shared_problem(t_out, gated_off):
    res = b.build_problem_inputs(_snap(airco=_inputs(t_out)))
    problem = res.inputs.problem
    (load,) = problem.loads
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    x = raw.load_values[load.name]
    n = load.steps
    heat, cool = x[:n], x[n : 2 * n]
    off, on = (cool, heat) if gated_off == "cool" else (heat, cool)
    assert all(abs(v) <= 1e-9 for v in off)
    assert sum(on) > 0


def test_lp_solves_with_the_airco_in_the_dead_band():
    problem = b.build_problem_inputs(_snap(airco=_inputs(16.0))).inputs.problem
    (load,) = problem.loads
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"
    x = raw.load_values[load.name]
    assert all(abs(v) <= 1e-9 for v in x[: 2 * load.steps])


LEARNED = {
    "rc": {"status": "learned", "a": 0.93, "b": 0.4, "c": -0.05},
    "cop": {
        "heating": {"status": "learned", "c0": 3.1, "c1": 0.07},
        "cooling": {"status": "default"},
    },
}


def _from_thermal(thermal):
    c = _coord({"sensor.out": ("10.0", {}), "sensor.in": ("21.0", {})})
    c.ems_learned = SimpleNamespace(thermal=thermal)
    return r.airco_from_options(
        c, {**OPTS, "airco_indoor_temperature_entity": "sensor.in"}
    )


def _load_for(thermal) -> AircoLoad:
    res = b.build_problem_inputs(_snap(airco=_from_thermal(thermal)))
    assert res.reason == "ok"
    (load,) = res.inputs.problem.loads
    return load


def test_learned_params_used():
    load = _load_for(LEARNED)
    assert (load.a, load.b, load.c) == (0.93, 0.4, -0.05)
    assert load.cop_heating_params == CopParams(3.1, 0.07)
    assert load.cop_cooling_params == DEFAULT_COP_COOLING


@pytest.mark.parametrize(
    "thermal",
    [
        None,
        {},
        {"rc": {"status": "default"}, "cop": {"heating": {"status": "default"}}},
        {"rc": {"a": 0.93, "b": 0.4, "c": 0.0}},
        "junk",
    ],
)
def test_default_constants_kept(thermal):
    load = _load_for(thermal)
    assert (load.a, load.b, load.c) == (
        AIRCO_THERMAL_A,
        AIRCO_THERMAL_B,
        AIRCO_THERMAL_C,
    )
    assert load.cop_heating_params == DEFAULT_COP_HEATING
    assert load.cop_cooling_params == DEFAULT_COP_COOLING


def test_partial_params_fallback():
    load = _load_for({"cop": LEARNED["cop"]})
    assert (load.a, load.b, load.c) == (
        AIRCO_THERMAL_A,
        AIRCO_THERMAL_B,
        AIRCO_THERMAL_C,
    )
    assert load.cop_heating_params == CopParams(3.1, 0.07)
    only_rc = _load_for({"rc": LEARNED["rc"]})
    assert only_rc.a == 0.93 and only_rc.cop_heating_params == DEFAULT_COP_HEATING


@pytest.mark.parametrize(
    "rc",
    [
        {"a": 1.2, "b": 0.4, "c": 0.0},
        {"a": 0.4, "b": 0.4, "c": 0.0},
        {"a": 0.9, "b": 0.0, "c": 0.0},
        {"a": 0.9, "b": -1.0, "c": 0.0},
        {"a": float("nan"), "b": 0.4, "c": 0.0},
        {"a": 0.9, "b": 0.4, "c": float("inf")},
        {"a": 0.9, "b": 0.4},
        {"a": "0.9", "b": 0.4, "c": 0.0},
    ],
)
def test_invalid_learned_param_ignored(rc):
    load = _load_for({"rc": {"status": "learned", **rc}})
    assert (load.a, load.b, load.c) == (
        AIRCO_THERMAL_A,
        AIRCO_THERMAL_B,
        AIRCO_THERMAL_C,
    )


@pytest.mark.parametrize(
    "heating",
    [
        {"status": "learned", "c0": 3.0, "c1": -0.1},
        {"status": "learned", "c0": float("nan"), "c1": 0.1},
        {"status": "learned", "c0": 3.0},
    ],
)
def test_invalid_learned_cop_ignored(heating):
    load = _load_for({"cop": {"heating": heating}})
    assert load.cop_heating_params == DEFAULT_COP_HEATING


def test_airco_from_options_learned_thermal():
    a = _from_thermal(LEARNED)
    assert a.thermal == {"a": 0.93, "b": 0.4, "c": -0.05}
    assert a.cop_heating == CopParams(3.1, 0.07)
    assert a.cop_cooling is None
    for empty in (None, {}):
        a = _from_thermal(empty)
        assert (a.thermal, a.cop_heating, a.cop_cooling) == (None, None, None)


@pytest.mark.parametrize("learned", ["absent", None, object(), SimpleNamespace()])
def test_airco_from_options_without_ems_learned(learned):
    c = _coord({"sensor.out": ("10.0", {})})
    if learned != "absent":
        c.ems_learned = learned
    a = r.airco_from_options(c, OPTS)
    assert (a.thermal, a.cop_heating, a.cop_cooling) == (None, None, None)


def test_runner_solves_with_learned_airco_params():
    res = b.build_problem_inputs(_snap(airco=_from_thermal(LEARNED)))
    raw = build_and_solve(res.inputs.problem)
    assert raw.status == "Optimal"


def test_gain_scales_with_pv():
    pv = [0.0, 0.5, 1.0, 2.0]
    gain = b._solar_gain(pv, 0.8, 4)
    assert gain == pytest.approx((0.0, 0.2, 0.4, 0.8))
    assert max(gain) == pytest.approx(0.8)
    assert b._solar_gain([*pv, 9.0], 0.8, 4) == pytest.approx(gain)  # first steps only


def test_zero_pv_zero_gain():
    assert b._solar_gain([0.0] * 4, 0.5, 4) is None


def test_short_pv_no_gain():
    assert b._solar_gain([1.0] * 3, 0.5, 4) is None
    assert b._solar_gain(None, 0.5, 4) is None


def test_pv_series_untouched():
    pv = [0.0, 1.0, 2.0, 1.0]
    before = list(pv)
    load = b._airco_load(_inputs(10.0, solar_gain_c_per_step=0.5), 4, pv)
    assert pv == before
    assert load.gain_c == pytest.approx((0.0, 0.25, 0.5, 0.25))


def test_default_k_zero_is_noop():
    inputs = _inputs(10.0)
    assert inputs.solar_gain_c_per_step == 0.0
    with_pv = b._airco_load(inputs, 4, [0.0, 1.0, 2.0, 1.0])
    assert with_pv == b._airco_load(inputs, 4)
    assert with_pv.gain_c is None


def test_gain_changes_plan():
    ramp = ForecastSeries(
        T0,
        T0,
        15,
        *(tuple(0.0 if i < 40 else 3.0 for i in range(120)),) * 3,
    )

    def solve(k):
        res = b.build_problem_inputs(
            _snap(
                pv_forecast=ramp,
                airco=_inputs(5.0, start_temp_c=20.0, solar_gain_c_per_step=k),
            )
        )
        raw = build_and_solve(res.inputs.problem)
        assert raw.status == "Optimal"
        return raw.load_values["airco"]

    assert solve(0.4) != pytest.approx(solve(0.0))


def test_two_aircos_are_two_loads_with_unique_names() -> None:
    res = b.build_problem_inputs(
        _snap(aircos=(_inputs(10.0), _inputs(10.0, power_max_kw=1.0)))
    )
    names = [x.spec.name for x in res.inputs.problem.loads]
    assert names == ["airco", "airco_2"]


def test_single_airco_keeps_the_legacy_name_and_load() -> None:
    one = b.build_problem_inputs(_snap(airco=_inputs(10.0))).inputs.problem
    listed = b.build_problem_inputs(_snap(aircos=(_inputs(10.0),))).inputs.problem
    assert one.loads == listed.loads
    assert one.loads[0].spec.name == "airco"


def test_loads_carry_room_id_per_unit():
    res = b.build_problem_inputs(
        _snap(aircos=(_inputs(10.0), _inputs(10.0)), airco_room_ids=("a", "b"))
    )
    loads = [x for x in res.inputs.problem.loads if isinstance(x, AircoLoad)]
    assert [(x.name, x.room_id) for x in loads] == [("airco", "a"), ("airco_2", "b")]


def test_single_airco_load_has_no_room_id():
    assert _airco(10.0).room_id is None
