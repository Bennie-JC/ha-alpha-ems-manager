"""The LP solves with the weather-driven house load as ``load_kwh``."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from custom_components.alpha_ems_manager.weather_select import learned_sigma_table
from tests.test_ems_load_wiring import _fetch, _wcoord
from tests.test_ems_shadow_runner import NOW, _view


def test_lp_solves_with_weather_load():
    sources: dict[str, str] = {}
    snapshot = ems_runner.snapshot_from_refresh(_wcoord(), NOW, _view(), sources)
    assert sources["load"] == ems_runner.LOAD_SOURCE_WEATHER
    problem = b.build_problem_inputs(snapshot).inputs.problem
    assert tuple(problem.load_kwh) == snapshot.load_forecast.p50[: problem.steps]
    raw = build_and_solve(problem)
    assert raw.status == "Optimal"


def _band(coord) -> float:
    series, source = ems_runner._load_series(coord, NOW, _view(), None)
    assert source == ems_runner.LOAD_SOURCE_WEATHER
    return sum(hi - lo for lo, hi in zip(series.p10, series.p90, strict=True))


def test_learned_sigma_table_widens_the_load_band():
    plain = _wcoord()
    learned = _wcoord()
    # Every lead bucket filled (n >= 48) with an invented, wide sigma.
    table = {
        str(lead): {"n": 60, "sigma_k": 6.0, "bias_k": 0.0}
        for lead in (0, 6, 12, 24, 48, 96)
    }
    learned.ems_learned = dataclasses.replace(
        learned.ems_learned, weather={"error_table": table}
    )
    assert learned_sigma_table(learned) is not None
    assert learned_sigma_table(plain) is None
    assert _band(learned) > _band(plain) > 0


# --- challenger quarter values kept per UTC quarter start -------------------

from datetime import UTC, timedelta  # noqa: E402
from zoneinfo import ZoneInfo  # noqa: E402

_STEP = timedelta(minutes=15)


def _challenger_run(coord, view=None):
    series = ems_runner._weather_load(coord, NOW, view or _view(), None)
    return series


def _with_store(coord):
    coord._ems_issued_challenger = {}
    return coord


def test_challenger_dict_holds_p50_strictly_after_the_current_quarter():
    coord = _with_store(_wcoord())
    series = _challenger_run(coord)
    assert series is not None
    floor = ems_runner._quarter_floor(NOW)
    store = coord._ems_issued_challenger
    assert floor not in store and all(k > floor for k in store)
    assert 0 < len(store) <= 192
    for i, value in enumerate(series.p50):
        key = (series.start + i * _STEP).astimezone(UTC)
        if key > floor:
            assert store[key] == value
    assert all(k.tzinfo is UTC or k.utcoffset() == timedelta(0) for k in store)


def test_challenger_keys_are_utc_with_a_non_utc_view_tz():
    coord = _with_store(_wcoord())
    view = dataclasses.replace(_view(), tz=ZoneInfo("Europe/Amsterdam"))
    _challenger_run(coord, view)
    assert coord._ems_issued_challenger
    for key in coord._ems_issued_challenger:
        assert key.utcoffset() == timedelta(0)
        assert (key - ems_runner._quarter_floor(NOW)) % _STEP == timedelta(0)


def test_challenger_value_is_never_overwritten_and_dict_is_capped():
    coord = _with_store(_wcoord())
    _challenger_run(coord)
    before = dict(coord._ems_issued_challenger)
    changed = _wcoord()
    changed._ems_issued_challenger = coord._ems_issued_challenger
    changed.weather = type(coord.weather)(primary=_fetch(temp=-5.0))
    _challenger_run(changed)
    assert all(coord._ems_issued_challenger[k] == v for k, v in before.items())
    old = {NOW - timedelta(days=9, minutes=15 * i): 1.0 for i in range(300)}
    coord._ems_issued_challenger.update(old)
    _challenger_run(coord)
    assert len(coord._ems_issued_challenger) <= 192


def test_challenger_dict_holds_p50_under_flexible_roles():
    from unittest.mock import patch

    coord = _with_store(_wcoord())
    days = coord.store.learned_days.return_value
    for day in days:
        day.role_kwh = {"airco": [0.02] * 96}
    with patch.object(ems_runner, "flex_roles", return_value=frozenset({"airco"})):
        series = _challenger_run(coord)
    assert series is not None
    floor = ems_runner._quarter_floor(NOW)
    store = coord._ems_issued_challenger
    assert store and all(k > floor for k in store)
    for i, value in enumerate(series.p50):
        key = (series.start + i * _STEP).astimezone(UTC)
        if key > floor:
            assert store[key] == value


def test_challenger_dict_untouched_when_there_is_no_series():
    coord = _with_store(_wcoord())
    coord._ems_issued_challenger[NOW + timedelta(days=1)] = 7.0
    coord.weather = None
    assert ems_runner._weather_load(coord, NOW, _view(), None) is None
    assert coord._ems_issued_challenger == {NOW + timedelta(days=1): 7.0}


# --- the challenger gate chooses the weather load ---------------------------


def _gated(enabled: bool, switched: bool, **kw):
    from custom_components.alpha_ems_manager.ems.forecast import challenger

    coord = _wcoord(enabled=enabled, **kw)
    gate = {"streak": 28 if switched else 3, "last_day": None, "switched": switched}
    coord.ems_learned = challenger.with_gate(coord.ems_learned, gate)
    return coord


def _src(coord):
    return ems_runner._load_series(coord, NOW, _view(), None)[1]


def test_gate_off_option_off_keeps_learned_series():
    assert _src(_gated(False, False)) == "legacy"


def test_gate_switched_option_off_uses_weather():
    assert _src(_gated(False, True)) == ems_runner.LOAD_SOURCE_WEATHER


def test_option_on_ignores_the_gate():
    assert _src(_gated(True, False)) == ems_runner.LOAD_SOURCE_WEATHER
    assert _src(_gated(True, True)) == ems_runner.LOAD_SOURCE_WEATHER


def test_switched_without_inputs_falls_back_without_raising():
    no_base = _gated(False, True)
    no_base.ems_learned = dataclasses.replace(no_base.ems_learned, thermal={})
    assert _src(no_base) != ems_runner.LOAD_SOURCE_WEATHER
    no_weather = _gated(False, True)
    no_weather.weather = None
    assert _src(no_weather) != ems_runner.LOAD_SOURCE_WEATHER
    airco = _gated(
        False,
        True,
        extra={
            "airco_planning_enabled": True,
            "airco_outdoor_temperature_entity": "sensor.test_out",
            "airco_indoor_temperature_entity": "sensor.test_in",
        },
    )
    airco.hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda eid: SimpleNamespace(state="10.0", attributes={})
        )
    )
    assert ems_runner._weather_load(airco, NOW, _view(), None) is None


# --- the comparison-disabled flag (in memory) --------------------------------


def test_comparison_flag_set_when_option_off_and_gate_not_switched():
    coord = _gated(False, False)
    assert ems_runner._weather_load(coord, NOW, _view(), None) is None
    assert coord._ems_comparison_disabled is True


def test_comparison_flag_set_when_the_airco_is_modelled():
    airco = _gated(
        False,
        True,
        extra={
            "airco_planning_enabled": True,
            "airco_outdoor_temperature_entity": "sensor.test_out",
            "airco_indoor_temperature_entity": "sensor.test_in",
        },
    )
    airco.hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda eid: SimpleNamespace(state="10.0", attributes={})
        )
    )
    assert ems_runner._weather_load(airco, NOW, _view(), None) is None
    assert airco._ems_comparison_disabled is True


def test_comparison_flag_cleared_when_the_comparison_is_issued():
    coord = _gated(True, False)
    coord._ems_comparison_disabled = True
    assert ems_runner._weather_load(coord, NOW, _view(), None) is not None
    assert coord._ems_comparison_disabled is False
