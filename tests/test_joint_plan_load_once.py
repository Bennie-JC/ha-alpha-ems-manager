"""Every consumption stream sits in the joint plan load exactly once (#4998).

Per stream: the production builders run on a synthetic fixture (flat 0.1 kWh per
quarter house meter, 20 C so no heating term) and the stream is counted in the
LP load series plus the LP assets. Code references:

* base: ``ems_history.base_quarter_kwh`` / ``ems_runner._base_profile``
* EV: ``ems_runner.ShadowRunner._with_ev_stage`` (live adds the EV asset, shadow
  is LP-neutral, D-0435); the EV is subtracted from the base load
* airco / deferrable: ``ems_runner._add_back`` (learned path) and
  ``ems_runner._weather_load`` (weather path; add-back needs the option)
* boiler: ``ems_runner._boiler_quarters`` and ``tests/test_boiler_counted_once.py``
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from tests.test_boiler_counted_once import STATES as BOILER_STATES
from tests.test_boiler_counted_once import _add_back_extra as _boiler_add_back
from tests.test_boiler_counted_once import _coord as _boiler_coord
from tests.test_ems_load_wiring import WeatherState, _day, _fetch, _wcoord
from tests.test_ems_runner_ev_steps import CHARGER, T0, _patched_runner
from tests.test_ems_shadow_runner import NOW, _view

HOUSE = 0.1  # kWh per quarter on the house meter
ROLE = 0.05  # kWh per quarter of the sub-metered role
EV = 0.03  # kWh per quarter of the EV
DAY = 96


def _coord(role: str | None = None, ev: bool = False, extra: dict | None = None):
    options = dict(extra or {})
    if role:
        options["device_roles"] = {"sensor.synthetic_energy": role}
    coord = _wcoord(extra=options or None)
    coord.weather = WeatherState(primary=_fetch(temp=20.0))
    days = [_day(2), _day(1)]
    for day in days:
        if role:
            day.role_kwh = {role: [ROLE] * DAY}
        if ev:
            day.ev = [EV] * DAY
    coord.store.learned_days.return_value = days
    return coord


def _weather_kwh_per_day(coord) -> float:
    series = ems_runner._weather_load(coord, NOW, _view(), None)
    assert series is not None
    return sum(series.p50[:DAY])


def _add_back_extra(coord, role: str) -> list[float]:
    """What ``_add_back`` puts on top of an all-zero 8-step series."""
    view = _view()
    zero = ems_runner.snapshot_from_refresh(coord, NOW, view).load_forecast
    zero = replace(zero, p10=(0.0,) * 8, p50=(0.0,) * 8, p90=(0.0,) * 8)
    return list(ems_runner._add_back(coord, zero, frozenset({role}), view.tz).p50)


_AIRCO_MODELLED = {
    "airco_planning_enabled": True,
    "airco_outdoor_temperature_entity": "sensor.synthetic_out",
    "airco_indoor_temperature_entity": "sensor.synthetic_in",
}


def _modelled_airco_coord():
    coord = _coord("airco", extra=_AIRCO_MODELLED)
    coord.hass = SimpleNamespace(
        states=SimpleNamespace(
            get=lambda eid: SimpleNamespace(state="10.0", attributes={})
        )
    )
    return coord


# --- base ------------------------------------------------------------------


def test_base_load_is_counted_once():
    """The house meter enters the weather series once: 96 * 0.1 kWh a day."""
    coord = _coord()
    profile = ems_runner._base_profile(coord, _view(), frozenset(), NOW.date(), 0.0)
    assert list(profile) == pytest.approx([HOUSE] * DAY)
    assert _weather_kwh_per_day(coord) == pytest.approx(HOUSE * DAY)


# --- EV --------------------------------------------------------------------


@dataclass(frozen=True)
class _P:
    steps: int = 4
    step_h: float = 0.25
    loads: tuple = ()
    max_import_kw: float | None = None
    discharge_house_only_steps: tuple | None = None


@dataclass(frozen=True)
class _Inp:
    problem: _P
    fallback_problem: object = None


def _ev_stage(monkeypatch, stage: str):
    runner, coordinator = _patched_runner(monkeypatch, None)
    monkeypatch.setattr(ems_runner, "ev_options", lambda c: {"ev_control_stage": stage})
    return runner._with_ev(coordinator, T0, _Inp(_P()))


def test_ev_is_out_of_the_base_load_and_in_the_live_plan_once(monkeypatch):
    coord = _coord(ev=True)
    profile = ems_runner._base_profile(coord, _view(), frozenset(), NOW.date(), 0.0)
    assert list(profile) == pytest.approx([HOUSE - EV] * DAY)
    assert _weather_kwh_per_day(coord) == pytest.approx((HOUSE - EV) * DAY)
    result = _ev_stage(monkeypatch, "live")
    assert result.problem.loads.count(CHARGER) == 1
    assert len(result.problem.loads) == 1


def test_ev_in_shadow_mode_is_neither_in_the_load_nor_in_the_problem(monkeypatch):
    """AC-4: with shadow on the EV is outside the problem load (LP-neutral, D-0435).

    It is out of the base load (subtracted) and not added as an LP asset, so the
    live battery plan does not see the car; the runner only lowers the import
    limit by ``_ev_import_deduct_kw`` to leave it room.
    """
    result = _ev_stage(monkeypatch, "shadow")
    assert result.problem.loads == ()
    coord = _coord(ev=True)
    assert _weather_kwh_per_day(coord) == pytest.approx((HOUSE - EV) * DAY)


# --- airco -----------------------------------------------------------------


def test_airco_unmodelled_is_added_back_once_on_the_learned_path():
    coord = _coord("airco")
    assert "airco" not in ems_runner._modelled_roles(
        coord, ems_runner.entry_options(coord)
    )
    assert _add_back_extra(coord, "airco") == pytest.approx([ROLE] * 8)


def test_airco_modelled_is_not_added_back_and_not_in_the_weather_load():
    coord = _modelled_airco_coord()
    options = ems_runner.entry_options(coord)
    assert "airco" in ems_runner._modelled_roles(coord, options)
    assert _add_back_extra(coord, "airco") == [0.0] * 8
    assert ems_runner._weather_load(coord, NOW, _view(), None) is None


_ADD_BACK_ON = {"weather_load_add_back_flex": True}


def test_weather_path_unmodelled_airco_is_in_the_series_with_the_option_on():
    """AC-2: a measured, unmodelled airco is in the weather series once.

    ``_base_profile`` subtracts it; with ``weather_load_add_back_flex`` on the
    add-back restores the whole-house 9.6 kWh. Default off keeps the 4.8 kWh
    (``tests/test_weather_addback_flex_night.py``).
    """
    coord = _coord("airco", extra=_ADD_BACK_ON)
    assert _weather_kwh_per_day(coord) == pytest.approx(HOUSE * DAY)


# --- boiler ----------------------------------------------------------------


@pytest.mark.parametrize("state", list(BOILER_STATES))
def test_boiler_has_exactly_one_carrier(state):
    """LP asset, learned add-back or weather boiler part: one of the three."""
    coord = _boiler_coord(state, weather=True)
    options = ems_runner.entry_options(coord)
    asset = ems_runner.boiler_from_options(coord, options) is not None
    added = any(v > 0 for v in _boiler_add_back(coord))
    quarters = ems_runner._boiler_quarters(coord, options, _view(), NOW, 8)
    # The weather path carries the boiler by its own part, not by the add-back.
    assert asset + (quarters is not None) == 1
    assert added is (not asset)


# --- deferrable ------------------------------------------------------------


def test_deferrable_is_added_back_once_on_the_learned_path():
    coord = _coord("deferrable")
    options = ems_runner.entry_options(coord)
    assert "deferrable" not in ems_runner._modelled_roles(coord, options)
    assert _add_back_extra(coord, "deferrable") == pytest.approx([ROLE] * 8)


def test_weather_path_deferrable_is_in_the_series_with_the_option_on():
    coord = _coord("deferrable", extra=_ADD_BACK_ON)
    assert _weather_kwh_per_day(coord) == pytest.approx(HOUSE * DAY)


# --- bias factor and per-role shadow ----------------------------------------


def test_bias_factor_scales_the_load_series_exactly_once(monkeypatch):
    """AC-1: the LP load series carries the bias factor once, via the real callers.

    Goes through ``_load_series`` and ``snapshot_from_refresh`` (the call sites
    of ``_bias_scaled``) with a non-default factor and compares with the
    unscaled series.
    """
    from custom_components.alpha_ems_manager.ems_runtime import learned

    calls: list[str] = []
    factor = [1.5]

    class _State:
        def effective(self, quantity, today):
            calls.append(quantity)
            return factor[-1], "learned", None

    coord = _wcoord(promoted=False)
    view = _view()
    legacy = ems_runner.snapshot_from_refresh(_coord(), NOW, view).load_forecast
    unscaled, source = ems_runner._load_series_unscaled(coord, NOW, view, legacy)
    assert source == ems_runner.LOAD_SOURCE_LEARNED
    monkeypatch.setattr(learned, "restore_bias_correction", lambda c: _State())
    scaled, scaled_source = ems_runner._load_series(coord, NOW, view, legacy)
    assert scaled_source == ems_runner.LOAD_SOURCE_LEARNED
    assert calls == ["load"]
    for got, raw in ((scaled.p10, unscaled.p10), (scaled.p50, unscaled.p50)):
        assert list(got) == pytest.approx([v * 1.5 for v in raw])
    assert list(scaled.p90) == pytest.approx([v * 1.5 for v in unscaled.p90])
    calls.clear()
    snapshot = ems_runner.snapshot_from_refresh(coord, NOW, view)
    assert calls.count("load") == 1
    factor.append(1.0)  # same coordinator, neutral factor: the unscaled series
    flat = ems_runner.snapshot_from_refresh(coord, NOW, view).load_forecast
    assert list(snapshot.load_forecast.p50) == pytest.approx(
        [v * 1.5 for v in flat.p50]
    )


@pytest.mark.parametrize("role", ["airco", "deferrable"])
def test_shadow_by_role_sums_to_the_combined_shadow(role):
    """AC-2: the per-role shadow adds up to the existing per-day shadow."""
    coord = _coord(role, extra=_ADD_BACK_ON)
    _weather_kwh_per_day(coord)
    by_role = coord._ems_weather_addback_shadow_by_role
    assert set(by_role) == {"airco", "deferrable"}
    other = "deferrable" if role == "airco" else "airco"
    assert sum(by_role[other].values()) == 0.0
    assert max(by_role[role].values()) == pytest.approx(ROLE * DAY)
    combined = coord._ems_weather_addback_shadow
    for day, total in combined.items():
        assert sum(r[day] for r in by_role.values()) == pytest.approx(total)
