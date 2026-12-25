"""The airco LP reads a per-step outdoor series from the weather selection."""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.ems.forecast.weather_fallback import (
    WeatherSelection,
    WeatherStatus,
)
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime.weather_refresh import (
    WeatherState,
)

from .test_ems_bridge_airco import OPTS, _coord, _inputs, _snap
from .test_ems_price_fill import CONFIG_FIELDS, NOW, TARIFF, _view

CLOCK = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)
STATUS = WeatherStatus(1, "primary", 0.5, 192, False)


def _selection(value: float = 3.0, status: WeatherStatus = STATUS) -> WeatherSelection:
    n = b.MAX_STEPS
    return WeatherSelection((value,) * n, (0.0,) * n, status)


def _weather() -> SimpleNamespace:
    return SimpleNamespace(primary=None, secondary=None, status=None)


def _wcoord(states=None):
    c = _coord(states or {"sensor.out": ("10.0", {})})
    c.ems_learned = SimpleNamespace(weather={})
    return c


@pytest.fixture
def captured(monkeypatch):
    calls: list[tuple] = []
    result = {"value": _selection()}

    def stub(*args, **kwargs):
        calls.append((args, kwargs))
        value = result["value"]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(r, "select_weather", stub)
    return SimpleNamespace(calls=calls, result=result)


def test_signature_and_call_site(monkeypatch):
    import inspect

    sig = inspect.signature(r.airco_from_options)
    assert list(sig.parameters) == [
        "coordinator",
        "options",
        "horizon_steps",
        "now",
        "weather",
        "room",
        "step_times",
        "tz",
        "shadow",
    ]
    assert sig.parameters["now"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig.parameters["weather"].kind is inspect.Parameter.KEYWORD_ONLY
    # room / step_times / tz: per-room airco inputs, added by #3962 (45a177b).
    for extra in ("room", "step_times", "tz"):
        assert sig.parameters[extra].kind is inspect.Parameter.KEYWORD_ONLY
    # shadow: read-only climate-shadow mode, added by #4016; off by default.
    assert sig.parameters["shadow"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig.parameters["shadow"].default is False

    seen: dict = {}

    def spy(coordinator, options, horizon_steps=b.MAX_STEPS, **kw):
        seen.update(kw)
        return None

    monkeypatch.setattr(r, "airco_from_options", spy)
    weather = _weather()
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    coord = SimpleNamespace(config=cfg, weather=weather)
    r.snapshot_from_refresh(coord, NOW, _view())
    assert seen["now"] == NOW and seen["weather"] is weather
    # The planning call site never enables shadow mode (#4016): only
    # airco_room_shadow does, so the planning gate stays in force.
    assert "shadow" not in seen


def test_select_weather_call_args(captured):
    weather = _weather()
    r.airco_from_options(_wcoord(), OPTS, now=CLOCK, weather=weather)
    ((args, kwargs),) = captured.calls
    assert args[0] == datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    assert args[1] == b.MAX_STEPS
    assert kwargs["current_c"] == 10.0


def test_t_out_length_and_passthrough(captured):
    series = tuple(float(i % 7) for i in range(b.MAX_STEPS))
    captured.result["value"] = WeatherSelection(series, (0.0,) * b.MAX_STEPS, STATUS)
    a = r.airco_from_options(_wcoord(), OPTS, now=CLOCK, weather=_weather())
    assert a.t_out_c == series and len(a.t_out_c) == b.MAX_STEPS
    assert all(v is not None and not math.isnan(v) for v in a.t_out_c)


def test_no_weather_entity_old_behaviour(captured):
    a = r.airco_from_options(_wcoord(), OPTS, now=CLOCK, weather=None)
    assert a.t_out_c == (10.0,) * b.MAX_STEPS
    assert captured.calls == []


def test_t_out_no_none(captured):
    captured.result["value"] = None
    a = r.airco_from_options(_wcoord(), OPTS, now=CLOCK, weather=_weather())
    assert a.t_out_c == (10.0,) * b.MAX_STEPS
    assert None not in a.t_out_c


def test_without_now_old_behaviour(captured):
    a = r.airco_from_options(_wcoord(), OPTS, weather=_weather())
    assert a.t_out_c == (10.0,) * b.MAX_STEPS and captured.calls == []


def test_lp_solves_with_weather_series():
    def energy(t_out):
        problem = b.build_problem_inputs(_snap(airco=_inputs(0.0, t_out_c=t_out)))
        load_problem = problem.inputs.problem
        (load,) = load_problem.loads
        raw = build_and_solve(load_problem)
        assert raw.status == "Optimal"
        x = raw.load_values[load.name]
        return sum(x[: 2 * load.steps])

    cold = energy((-5.0,) * b.MAX_STEPS)
    mild = energy((15.0,) * b.MAX_STEPS)
    assert cold != mild and cold > mild


def test_modelled_roles_without_now(captured):
    assert r._modelled_roles(_wcoord(), OPTS) == frozenset({"airco"})
    assert captured.calls == []


def test_modelled_roles_agree_with_snapshot(captured, monkeypatch):
    monkeypatch.setattr(r, "_airco_unreadable_logged", True)
    coord = _wcoord({"sensor.out": ("unavailable", {})})
    assert r._modelled_roles(coord, OPTS) == frozenset()
    assert r.airco_from_options(coord, OPTS, now=CLOCK, weather=_weather()) is None
    assert captured.calls == []


def test_status_stored(captured):
    weather = _weather()
    r.airco_from_options(_wcoord(), OPTS, now=CLOCK, weather=weather)
    assert weather.status is STATUS
    other = WeatherStatus(2, "secondary", 1.0, 100, True)
    captured.result["value"] = None
    weather.status = other
    r.airco_from_options(_wcoord(), OPTS, now=CLOCK, weather=weather)
    assert weather.status is other


def test_unreadable_without_selection(captured, monkeypatch, caplog):
    monkeypatch.setattr(r, "_airco_unreadable_logged", False)
    coord = _wcoord({"sensor.out": ("unavailable", {})})
    with caplog.at_level(logging.INFO, logger=r.__name__):
        for value in (_selection(), None):
            captured.result["value"] = value
            assert (
                r.airco_from_options(coord, OPTS, now=CLOCK, weather=_weather()) is None
            )
    assert len([m for m in caplog.records if m.levelno == logging.INFO]) == 1


def test_weather_error_falls_back(captured):
    captured.result["value"] = RuntimeError("boom")
    weather = _weather()
    a = r.airco_from_options(_wcoord(), OPTS, now=CLOCK, weather=weather)
    assert a.t_out_c == (10.0,) * b.MAX_STEPS and weather.status is None


def test_real_selection_with_a_stored_forecast():
    """No stub: the real chain reads the stored forecast through the state."""
    start = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    coord = _wcoord()
    coord.ems_learned = SimpleNamespace(
        weather={
            "last_forecast": {
                "issued_at": (CLOCK - timedelta(hours=1)).isoformat(),
                "start": start.isoformat(),
                "temperature_c": [-2.0] * b.MAX_STEPS,
            }
        }
    )
    weather = WeatherState()
    a = r.airco_from_options(coord, OPTS, now=CLOCK, weather=weather)
    assert a.t_out_c == (-2.0,) * b.MAX_STEPS
    assert weather.status is not None


def _fetch(temp: float):
    from custom_components.alpha_ems_manager.ems.forecast.weather import WeatherPoint
    from custom_components.alpha_ems_manager.weather_source import WeatherFetch

    points = tuple(
        WeatherPoint(
            datetime(2027, 1, 5, 10, tzinfo=UTC) + timedelta(hours=h),
            temp,
            None,
            None,
            None,
            None,
        )
        for h in range(48)
    )
    return WeatherFetch("weather.x", "hourly", CLOCK, points, None)


def _first_temperature(error_table):
    from custom_components.alpha_ems_manager import weather_select as ws

    coord = _wcoord()
    coord.ems_learned = SimpleNamespace(weather={"error_table": error_table})
    weather = SimpleNamespace(primary=_fetch(10.0), secondary=None)
    out = ws.select_inputs(coord, weather, CLOCK)
    return out["primary"].quarters[0].temperature_c


def test_runner_passes_bias_table(monkeypatch):
    from custom_components.alpha_ems_manager import weather_select as ws

    seen: list = []
    real = ws.merged_quarters

    def spy(fetch, start, now, bias_table=None):
        seen.append(bias_table)
        return real(fetch, start, now, bias_table)

    monkeypatch.setattr(ws, "merged_quarters", spy)
    table = {"0": {"n": 100, "bias_k": 1.5, "sigma_k": 1.0}}
    assert _first_temperature(table) == 10.0 - 1.5
    assert seen == [table]
    # A corrupt or absent table is ignored: raw temperature.
    assert _first_temperature("corrupt") == 10.0
    assert _first_temperature({"0": {"bias_k": "x"}}) == 10.0
    assert _first_temperature(None) == 10.0
