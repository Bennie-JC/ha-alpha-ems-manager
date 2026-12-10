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

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
ON = {CONF_BOILER_PLANNING_ENABLED: True}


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
    inp = r.boiler_from_options(_coord({}), ON)
    assert inp is not None
    assert inp.volume_l == 200
    assert (inp.t_min_c, inp.t_max_c) == (45, 65)
    assert inp.power_max_kw == 2.0
    assert inp.start_temp_c == 55.0
    assert len(inp.t_amb_c) == len(inp.draw_kwh_th) == b.MAX_STEPS == 192
    assert inp.legionella_by_step is None
    assert math.isclose(sum(inp.draw_kwh_th[:96]), 4.0)


@pytest.mark.parametrize(
    ("state", "expected"),
    [("51.5", 51.5), ("unavailable", 55.0), ("150", 55.0), ("-5", 55.0), ("nan", 55.0)],
)
def test_start_temp_from_entity_and_fallback(state, expected) -> None:
    opts = {**ON, CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}
    inp = r.boiler_from_options(_coord({"sensor.tank": state}), opts)
    assert inp is not None
    assert inp.start_temp_c == expected


def test_missing_entity_state_falls_back() -> None:
    opts = {**ON, CONF_BOILER_TEMPERATURE_ENTITY: "sensor.gone"}
    inp = r.boiler_from_options(_coord({}), opts)
    assert inp is not None
    assert inp.start_temp_c == 55.0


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
    inp = r.boiler_from_options(_coord({}), ON)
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
