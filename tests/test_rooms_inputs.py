"""Per-room AircoInputs, comfort band and load names in the shadow airco LP."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.ems.energy.expectation import _category
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

T0 = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
STEPS = 120
TIMES = [T0 + timedelta(minutes=15 * i) for i in range(STEPS)]

BASE = {
    "airco_planning_enabled": True,
    "airco_outdoor_temperature_entity": "sensor.out",
}


def _coord(states: dict[str, str]):
    def get(eid):
        if eid not in states:
            return None
        return SimpleNamespace(state=states[eid], attributes={})

    return SimpleNamespace(hass=SimpleNamespace(states=SimpleNamespace(get=get)))


def _room(rid: str, **kw) -> dict:
    return {"id": rid, "airco_entity": f"climate.{rid}", **kw}


def _inputs(coord, options):
    return r.airco_room_inputs(coord, options, STEPS, step_times=TIMES, tz=UTC)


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


def _ai(t_out: float, start: float, **kw) -> b.AircoInputs:
    return b.AircoInputs(
        t_out_c=(t_out,) * STEPS,
        start_temp_c=start,
        power_max_kw=2.0,
        heat_below_c=14.0,
        cool_above_c=18.0,
        **kw,
    )


# AC-1, AC-2
def test_each_room_has_its_own_start_temperature_and_band():
    opts = {
        **BASE,
        "rooms": [
            _room("lounge", temperature_sensor="sensor.l", comfort_temperature_c=21),
            _room("study", temperature_sensor="sensor.s", comfort_temperature_c=19),
        ],
    }
    res = _inputs(
        _coord({"sensor.out": "5", "sensor.l": "20.5", "sensor.s": "18"}), opts
    )
    assert [rid for rid, _ in res] == ["lounge", "study"]
    lounge, study = res[0][1], res[1][1]
    assert (lounge.start_temp_c, study.start_temp_c) == (20.5, 18.0)
    assert lounge.t_out_c == study.t_out_c  # outdoor series stays shared
    assert len(lounge.t_min_c) == len(lounge.t_max_c) == STEPS
    # 12:00 UTC is day: comfort +- band half width, per room.
    assert (lounge.t_min_c[0], lounge.t_max_c[0]) == (19.0, 23.0)
    assert (study.t_min_c[0], study.t_max_c[0]) == (17.0, 21.0)


def test_band_reaches_the_aircoload_per_step():
    room = _room("lounge", temperature_sensor="sensor.l", comfort_temperature_c=21)
    ((rid, inp),) = _inputs(
        _coord({"sensor.out": "5", "sensor.l": "21"}), {**BASE, "rooms": [room]}
    )
    res = b.build_problem_inputs(_snap(aircos=(inp,), airco_room_ids=(rid,)))
    (load,) = res.inputs.problem.loads
    n = load.steps
    assert load.t_min_by_step == tuple(inp.t_min_c[:n])
    assert load.t_max_by_step == tuple(inp.t_max_c[:n])
    # Night steps (22:00 UTC = step 40) carry the lowered band.
    assert load.t_min_by_step[0] > load.t_min_by_step[44]
    rows = load.rows(n, 0)
    # last two rows of step-0 slack pair: lower bound of temp[0] is band[0]
    assert rows[n].lower == load.t_min_by_step[0]
    assert rows[n + 2 * 5].lower == load.t_min_by_step[4]


def test_scalar_band_and_default_band():
    scalar = b.build_problem_inputs(
        _snap(airco=_ai(10.0, 22.0, t_min_c=18.0, t_max_c=26.0))
    ).inputs.problem.loads[0]
    assert (scalar.t_min_c, scalar.t_max_c) == (18.0, 26.0)
    default = b.build_problem_inputs(_snap(airco=_ai(10.0, 22.0))).inputs.problem
    assert (default.loads[0].t_min_c, default.loads[0].t_max_c) == (20.0, 24.0)
    assert default.loads[0].t_min_by_step is None


# AC-6
def test_external_sensor_falls_back_to_internal_then_skips():
    opts = {
        **BASE,
        "rooms": [
            _room("a", temperature_sensor="sensor.ext", internal_sensor="sensor.int"),
            _room("b", temperature_sensor="sensor.ext2", internal_sensor="sensor.int2"),
            _room("c", temperature_sensor="sensor.gone"),
        ],
    }
    states = {
        "sensor.out": "5",
        "sensor.ext": "unavailable",
        "sensor.int": "19.5",
        "sensor.ext2": "22",
        "sensor.int2": "10",
    }
    res = _inputs(_coord(states), opts)
    assert [(rid, i.start_temp_c) for rid, i in res] == [("a", 19.5), ("b", 22.0)]
    # Readable external wins over a readable internal sensor.
    states["sensor.ext"] = "21"
    assert _inputs(_coord(states), opts)[0][1].start_temp_c == 21.0
    # Both unreadable: no load for that room, planning continues for the rest.
    states.update({"sensor.ext": "unknown", "sensor.int": "unavailable"})
    assert [rid for rid, _ in _inputs(_coord(states), opts)] == ["b"]


def test_stage_off_rooms_are_skipped_and_names_follow_planned_order():
    opts = {
        **BASE,
        "rooms": [
            _room("a", temperature_sensor="sensor.a", stage="off"),
            _room("b", temperature_sensor="sensor.b"),
            _room("c", temperature_sensor="sensor.c"),
        ],
    }
    res = _inputs(
        _coord(
            {"sensor.out": "5", "sensor.a": "20", "sensor.b": "20", "sensor.c": "20"}
        ),
        opts,
    )
    ids = [rid for rid, _ in res]
    assert ids == ["b", "c"]
    assert r.airco_load_names(ids) == {"b": "airco", "c": "airco_2"}


# AC-3
def test_fallback_rooms_keep_the_legacy_path_and_names():
    opts = {
        **BASE,
        "airco_indoor_temperature_entity": "sensor.in",
        "airco_devices": ["climate.one", "climate.two"],
    }
    coord = _coord({"sensor.out": "5", "sensor.in": "21"})
    assert _inputs(coord, opts) == ()
    single = r.airco_from_options(coord, opts)
    assert single.t_min_c is None and single.t_max_c is None
    units = r._airco_units(single, opts)
    assert units == (single, single)
    res = b.build_problem_inputs(_snap(airco=single, aircos=units))
    assert [x.spec.name for x in res.inputs.problem.loads] == ["airco", "airco_2"]
    assert all(
        x.t_min_by_step is None and (x.t_min_c, x.t_max_c) == (20.0, 24.0)
        for x in res.inputs.problem.loads
    )
    assert res.inputs.problem.loads[0].start_temp_c == 21.0


# AC-4
def test_each_room_reads_its_own_load_for_its_intent():
    runner = r.ShadowRunner()
    cold = _ai(5.0, 18.0)
    hot = _ai(25.0, 25.0)
    inputs = SimpleNamespace(airco=cold, aircos=(cold, hot), airco_room_ids=("a", "b"))
    outcome = SimpleNamespace(
        status=r.STATUS_OK,
        plan=SimpleNamespace(loads={"airco": [1.5, 0.0], "airco_2": [0.7, 0.0]}),
    )
    ia = runner._airco_intent_for(T0, outcome, inputs, "a")
    ib = runner._airco_intent_for(T0, outcome, inputs, "b")
    assert (ia.mode, ib.mode) == ("heat", "cool")
    assert runner._airco_intent_for(T0, outcome, inputs, "zzz") is None
    # Without a room id the first load is read, as before.
    assert runner._airco_intent_for(T0, outcome, inputs).mode == "heat"


# AC-5 with real solver output
def test_real_two_room_plan_has_both_loads_and_counts_as_airco():
    opts = {
        **BASE,
        "rooms": [
            _room("a", temperature_sensor="sensor.a"),
            _room("b", temperature_sensor="sensor.b"),
        ],
    }
    res = _inputs(_coord({"sensor.out": "5", "sensor.a": "16", "sensor.b": "21"}), opts)
    snap = _snap(
        airco=res[0][1],
        aircos=tuple(i for _, i in res),
        airco_room_ids=tuple(rid for rid, _ in res),
    )
    built = b.build_problem_inputs(snap)
    assert built.reason == "ok"
    plan = b.solve_joint(built.inputs.problem)
    assert set(plan.loads) >= {"airco", "airco_2"}
    assert {_category(k) for k in ("airco", "airco_2", "airco_10")} == {"airco"}
    assert _category("airco_x") == "other"
    # The cold room heats (starts 4 C below its band), the warm one need not.
    assert sum(plan.loads["airco"]) > sum(plan.loads["airco_2"])
    assert plan.loads["airco"][0] > 0


# AC-7
def test_planning_state_and_modelled_roles_see_rooms_without_house_indoor():
    opts = {**BASE, "rooms": [_room("a", temperature_sensor="sensor.a")]}
    coord = _coord({"sensor.out": "5", "sensor.a": "20"})
    assert "airco" in r._modelled_roles(coord, opts)


@pytest.mark.parametrize("key", ["airco", "heat_pump"])
def test_existing_categories_unchanged(key):
    assert _category(key) == "airco"
