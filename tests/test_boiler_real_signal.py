"""Boiler planning needs a real temperature reading (no silent start value)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_CONTROL_ENABLED,
    CONF_BOILER_DEVICE,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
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


@pytest.fixture
def released(monkeypatch):
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.const.BOILER_CONTROL_EXECUTION_AVAILABLE",
        True,
    )


def test_no_reading_makes_no_write(released) -> None:
    options = {
        **ON,
        CONF_BOILER_CONTROL_ENABLED: True,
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
