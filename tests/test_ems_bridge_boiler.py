"""Boiler input in the bridge: default off, validation, local readings."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    BOILER_ABOVE_BAND_DEFAULT_FACTOR,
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
from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    DEFAULT_COP_HEATING,
    cop_heating,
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
    # The boiler runs its own legionella cycle: no forced heat-up, no element.
    assert inp.legionella_by_step is None
    assert not inp.element_steps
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


# --- legionella run: extra energy on the due day (P-1610) ---


def _legionella_coord(last_cycle):
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )

    tracker = LegionellaTracker()
    tracker.last_cycle = last_cycle
    coord = _coord({"sensor.tank": "45.0"})  # at the comfort minimum: no slack
    coord.legionella_tracker = tracker
    return coord


COP = cop_heating(r.BOILER_AMBIENT_C, DEFAULT_COP_HEATING)
_DUE_TOMORROW = T0 + timedelta(days=-6, hours=12)  # due on day 2 at 12:00
_CHEAP = range(150, 166)  # inside the due day in every test time zone


def _cheap_snap(inp) -> b.BridgeSnapshot:
    prices = tuple(0.12 if i in _CHEAP else 0.3 for i in range(192))
    return _snap(boiler=inp, import_prices=prices)


def _boiler_kw(inp) -> list[float]:
    problem = _loads(_cheap_snap(inp))
    return list(solve_plan(problem).loads["boiler_buffer"])


def _due_steps() -> list[int]:
    day = dt_util.as_local(_DUE_TOMORROW + timedelta(days=7)).date()
    return [
        i
        for i in range(192)
        if dt_util.as_local(T0 + timedelta(minutes=15 * i)).date() == day
    ]


def _with_and_without_run(monkeypatch, options):
    coord = _legionella_coord(_DUE_TOMORROW)
    with_run = r.boiler_from_options(coord, options, now=T0)
    monkeypatch.setattr(r, "BOILER_LEGIONELLA_EXTRA_KWH", 0.0)
    return with_run, r.boiler_from_options(coord, options, now=T0)


def test_due_day_draw_carries_the_expected_extra_energy(monkeypatch) -> None:
    # The boiler heats itself; the EMS only counts the expected energy as load
    # on the due-day steps (learned first, default fallback), no temperature bound.
    with_run, no_run = _with_and_without_run(monkeypatch, SIGNAL)
    steps = _due_steps()
    diff = [
        a - c for a, c in zip(with_run.draw_kwh_th, no_run.draw_kwh_th, strict=True)
    ]
    assert sum(diff) == pytest.approx(1.6 * COP)  # electric kWh at the COP
    assert all(d == 0 for i, d in enumerate(diff) if i not in steps)
    assert with_run.legionella_by_step is None
    assert not with_run.element_steps


def test_due_day_plan_follows_the_expected_energy(monkeypatch) -> None:
    with_run, no_run = _with_and_without_run(monkeypatch, SIGNAL)
    assert sum(_boiler_kw(with_run)) > sum(_boiler_kw(no_run))


def test_due_day_forces_no_temperature_at_or_above_60(monkeypatch) -> None:
    """AC-1: no step carries a forced legionella bound."""
    with_run, _ = _with_and_without_run(monkeypatch, SIGNAL)
    problem = _loads(_cheap_snap(with_run))
    (load,) = problem.loads
    assert load.legionella_by_step is None


def test_unknown_next_due_leaves_the_plan_unchanged() -> None:
    coord = _legionella_coord(None)
    inp = r.boiler_from_options(coord, SIGNAL, now=T0)
    assert inp.draw_kwh_th == (4.0 / 96,) * 192
    assert r.boiler_legionella_due_in_horizon(coord, SIGNAL, now=T0) is False


def test_due_day_outside_the_horizon_leaves_the_plan_unchanged() -> None:
    coord = _legionella_coord(T0 + timedelta(days=3))
    inp = r.boiler_from_options(coord, SIGNAL, now=T0)
    assert inp.draw_kwh_th == (4.0 / 96,) * 192
    assert r.boiler_legionella_due_in_horizon(coord, SIGNAL, now=T0) is False


def test_due_in_horizon_flag_and_no_setpoint_above_60(monkeypatch) -> None:
    coord = _legionella_coord(_DUE_TOMORROW)
    assert r.boiler_legionella_due_in_horizon(coord, SIGNAL, now=T0) is True
    assert r.boiler_legionella_due_in_horizon(coord, {}, now=T0) is False
    inp = r.boiler_from_options(coord, {**SIGNAL, CONF_BOILER_T_MAX_C: 65}, now=T0)
    assert inp.t_max_c <= 60
    problem = _loads(_cheap_snap(inp))
    (load,) = problem.loads
    raw = build_and_solve(problem)
    n = load.steps
    assert all(t <= 60.0 + 1e-6 for t in raw.load_values[load.name][n : 2 * n + 1])


def _band_coord(low, high, conf=1.0, high_conf=None):
    coord = _coord(TANK)
    coord.ems_learned = SimpleNamespace(
        extra={
            "boiler_heatup_bands": {
                "split_c": 55.0,
                "low": {"heat_kwh_el_per_k": low, "episodes": 10, "confidence": conf},
                "high": {
                    "heat_kwh_el_per_k": high,
                    "episodes": 10,
                    "confidence": conf if high_conf is None else high_conf,
                },
            }
        }
    )
    return coord


def _planned_factor(coord) -> float:
    """Factor of the load that the real runner and bridge path build."""
    inp = r.boiler_from_options(coord, SIGNAL)
    (load,) = _loads(_snap(boiler=inp)).loads
    return load.above_band_factor


def test_learned_above_band_factor_reaches_the_lp_load() -> None:
    # 0.0625 / 0.05 - 1 = 0.25, not the default 0.03.
    coord = _band_coord(0.05, 0.0625)
    assert r.boiler_from_options(coord, SIGNAL).above_band_factor == pytest.approx(0.25)
    assert _planned_factor(coord) == pytest.approx(0.25)


def test_dropped_pass_through_in_boiler_load_is_detected() -> None:
    inp = b.BoilerInputs(**{**_boiler().__dict__, "above_band_factor": 0.4})
    load = b._boiler_load(inp, 192)
    assert load.above_band_factor == pytest.approx(0.4)
    assert b._boiler_load(_boiler(), 192).above_band_factor == (
        BOILER_ABOVE_BAND_DEFAULT_FACTOR
    )


@pytest.mark.parametrize(
    "coord",
    [
        _coord(TANK),
        _band_coord(None, 0.06),
        _band_coord(0.05, None),
        _band_coord(0.05, 0.06, conf=0.4),
        _band_coord(0.05, 0.06, high_conf=0.1),
        _band_coord(0, 0.06),
    ],
)
def test_default_factor_without_data_or_confidence(coord) -> None:
    assert r.boiler_from_options(coord, SIGNAL).above_band_factor is None
    assert _planned_factor(coord) == BOILER_ABOVE_BAND_DEFAULT_FACTOR


@pytest.mark.parametrize(
    ("low", "high", "expected"), [(0.05, 0.2, 1.0), (0.05, 0.04, 0.0)]
)
def test_learned_above_band_factor_is_clamped(low, high, expected) -> None:
    assert _planned_factor(_band_coord(low, high)) == expected


# --- boiler before the EV charge quarters (shadow joint, #4430) ---


def _night(*, ordered: bool, peak=None, relax=False, stop=None):
    """Joint problem: cheap quarters 16-31, the boiler needs heat before step 36."""
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger

    price = tuple(0.10 if 16 <= t < 32 else 0.30 for t in range(192))
    draw = [0.0] * 192
    draw[36] = 1.2 if not relax else 40.0
    snap = _snap(
        import_prices=price,
        boiler=_boiler(start_temp_c=46.0, draw_kwh_th=tuple(draw)),
    )
    base = _loads(snap)
    ev = EvCharger(
        steps=base.steps,
        plugged_in=True,
        departure_step=stop if stop is not None else 40,
        required_kwh=6.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
        min_kwh=6.0,
        soft_target_kwh=6.0,
        shortfall_cost_eur_per_kwh=1.0,
    )
    problem = b.shadow_joint_problem(
        base,
        ev,
        None,
        None,
        None,
        price,
        boiler_before_ev=ordered,
        element_peak_kw=peak,
    )
    return replace(problem, all_in_import_price=price), price


def _series(raw, name):
    return [float(v) for v in raw.load_kw[name]]


@pytest.mark.parametrize("stop", [None, 24])
def test_boiler_quarters_are_strictly_before_the_first_ev_quarter(stop) -> None:
    # stop=None: no charge-stop bound (departure only); 24: an early stop bound
    problem, _ = _night(ordered=True, stop=stop)
    assert problem.boiler_before_ev is True
    raw = build_and_solve(problem)
    boiler = _series(raw, "boiler_buffer")
    ev = _series(raw, "ev")
    first_ev = min(t for t, v in enumerate(ev) if v > 1e-6)
    heating = [t for t, v in enumerate(boiler) if v > 1e-6]
    assert heating and max(heating) < first_ev
    assert not raw.ordering_relaxed
    # never in the same quarter, and the car need is met
    assert not any(boiler[t] > 1e-6 and ev[t] > 1e-6 for t in range(192))
    assert sum(ev) * 0.25 >= 6.0 - 1e-6
    assert max(t for t, v in enumerate(ev) if v > 1e-6) < (stop or 40)
    load = next(x for x in problem.loads if isinstance(x, BoilerBufferLoad))
    n = load.steps
    temps = raw.load_values[load.name][n : 2 * n + 1]
    assert all(t >= load.t_min_c - 1e-6 for t in temps)


def test_ordering_costs_a_little_against_the_free_solve() -> None:
    ordered, _ = _night(ordered=True)
    free, _ = _night(ordered=False)
    assert free.boiler_before_ev is False
    a, f = build_and_solve(ordered), build_and_solve(free)
    extra = a.objective - f.objective
    assert 0.0 < extra < 1.0
    fb, fe = _series(f, "boiler_buffer"), _series(f, "ev")
    first_ev = min(t for t, v in enumerate(fe) if v > 1e-6)
    # without the ordering the boiler takes the cheap quarters of the EV block
    assert max(t for t, v in enumerate(fb) if v > 1e-6) > first_ev


def test_flag_is_off_without_a_boiler_or_without_the_option() -> None:
    from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger

    base = _loads(_snap())
    ev = EvCharger(
        steps=base.steps,
        plugged_in=True,
        departure_step=40,
        required_kwh=2.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
    )
    assert (
        b.shadow_joint_problem(base, ev, boiler_before_ev=True).boiler_before_ev
        is False
    )
    assert b.shadow_joint_problem(base, ev).boiler_before_ev is False


def test_infeasible_ordering_is_relaxed_and_keeps_the_boiler_alive() -> None:
    # Step 1 draw empties the tank unless it heats at once; the car may start at
    # step 0 only: with the ordering the boiler cannot be before the first EV
    # quarter, so the ordering is dropped.
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger

    problem, _ = _night(ordered=True)
    ev_k = next(k for k, x in enumerate(problem.loads) if isinstance(x, EvCharger))
    ev = problem.loads[ev_k]
    only_first = replace(
        ev,
        departure_step=1,
        required_kwh=1.0,
        min_kwh=1.0,
        soft_target_kwh=1.0,
        shortfall_cost_eur_per_kwh=1.0,
        power_min_kw=1.0,
    )
    loads = list(problem.loads)
    loads[ev_k] = only_first
    tight = replace(problem, loads=tuple(loads))
    raw = build_and_solve(tight)
    assert raw.ordering_relaxed is True
    boiler = _series(raw, "boiler_buffer")
    ev_kw = _series(raw, "ev")
    assert not any(boiler[t] > 1e-6 and ev_kw[t] > 1e-6 for t in range(192))
    load = next(x for x in tight.loads if isinstance(x, BoilerBufferLoad))
    n = load.steps
    assert all(
        t >= load.t_min_c - 1e-6 for t in raw.load_values[load.name][n : 2 * n + 1]
    )


def test_element_peak_replaces_the_per_step_heat_pump_bound() -> None:
    from dataclasses import replace

    problem, _ = _night(ordered=True, peak=None)
    load = next(x for x in problem.loads if isinstance(x, BoilerBufferLoad))
    capped = replace(load, power_max_kw_by_step=(0.55,) * load.steps)
    base = replace(
        problem,
        loads=tuple(
            capped if isinstance(x, BoilerBufferLoad) else x for x in problem.loads
        ),
        boiler_before_ev=False,
    )
    ev = next(x for x in base.loads if x.spec.name == "ev")
    plain = replace(base, loads=tuple(x for x in base.loads if x is not ev))
    with_peak = b.shadow_joint_problem(
        plain, ev, None, None, None, None, boiler_before_ev=True, element_peak_kw=2.0
    )
    without = b.shadow_joint_problem(
        plain, ev, None, None, None, None, boiler_before_ev=True, element_peak_kw=None
    )
    got = next(x for x in with_peak.loads if isinstance(x, BoilerBufferLoad))
    kept = next(x for x in without.loads if isinstance(x, BoilerBufferLoad))
    assert got.power_max_kw_by_step is None
    assert kept.power_max_kw_by_step == (0.55,) * load.steps


# --- Trace verdict (docs/BOILER_JOINT_PLAN_TRACE.md) ---


def test_trace_verdict_main_plan_has_the_boiler_without_ev_or_ordering() -> None:
    """Main plan: boiler present (battery-joint LP), EV and ordering absent."""
    main = _loads(_snap(boiler=_boiler()))
    assert [type(x) for x in main.loads] == [BoilerBufferLoad]
    assert main.boiler_before_ev is False
    assert main.all_in_import_price is None
    assert build_and_solve(main).status == "Optimal"


def test_trace_verdict_shadow_joint_reuses_the_main_boiler_and_adds_ev() -> None:
    """Shadow joint: same boiler load object, plus the EV and the ordering flag."""
    from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger

    main = _loads(_snap(boiler=_boiler()))
    ev = EvCharger(
        steps=main.steps,
        plugged_in=True,
        departure_step=40,
        required_kwh=2.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
    )
    shadow = b.shadow_joint_problem(main, ev, boiler_before_ev=True)
    assert len(shadow.loads) == 2
    assert shadow.loads[0] is main.loads[0]
    assert shadow.boiler_before_ev is True
    # Without a boiler in the main plan the shadow joint has none to order.
    no_boiler = b.shadow_joint_problem(_loads(_snap()), ev, boiler_before_ev=True)
    assert len(no_boiler.loads) == 1
    assert no_boiler.boiler_before_ev is False
