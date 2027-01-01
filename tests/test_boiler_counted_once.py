"""The boiler energy enters the LP load exactly once, in every planning state.

Active: the boiler is an LP asset (``_modelled_roles`` holds it), so neither the
learned add-back nor the weather boiler part carries it. Any other state
(``no_temperature_signal``, ``off``): the LP has no
boiler asset and the learned boiler energy is added back exactly once. Mature
learner phase only (two finalised days here, so the flat role mean applies).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
    CONF_DEVICE_ROLES,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from tests.test_ems_load_wiring import (
    BASE,
    HEATING_OK,
    _boiler_day,
    _gate,
    _trained_state,
    _wcoord,
)
from tests.test_ems_shadow_runner import NOW, _view

ENTITY = "sensor.boiler_temp"
#: Non-default role mean per quarter slot: 0.37 * (1 + slot % 4) kWh.
KWH = 0.37

STATES = {
    "active": {"temp": "50"},
    "no_temperature_signal": {"temp": None},
    # 20 C in a 1000 l tank at 0.5 kW used to be "legionella_unreachable"; the
    # EMS no longer plans the heat-up, so the boiler is simply an LP asset.
    "formerly_unreachable": {
        "temp": "20",
        "power": 0.5,
        "volume": 1000,
    },
    "off": {"temp": "50", "planning": False},
}


def _options(spec: dict) -> dict:
    return {
        CONF_DEVICE_ROLES: {"sensor.boiler_energy": "boiler"},
        CONF_BOILER_PLANNING_ENABLED: spec.get("planning", True),
        CONF_BOILER_TEMPERATURE_ENTITY: ENTITY,
        CONF_BOILER_POWER_MAX_KW: spec.get("power", 3.0),
        CONF_BOILER_VOLUME_L: spec.get("volume", 200),
    }


def _coord(state: str, weather: bool):
    spec = STATES[state]
    coord = _wcoord(enabled=weather, extra=_options(spec))
    reading = spec["temp"]
    coord.hass.states = SimpleNamespace(
        get=lambda eid: (
            SimpleNamespace(state=reading, attributes={})
            if eid == ENTITY and reading is not None
            else None
        )
    )
    days = [_boiler_day(2, KWH), _boiler_day(1, KWH)]
    coord.store.learned_days.return_value = days
    thermal = {"base": BASE, "heating": dict(HEATING_OK)}
    # The weather load steers only after its promotion gate is met (#4357).
    extra = {"challenger": _gate(True)} if weather else {}
    coord.ems_learned = LearnedState(
        load=_trained_state(), thermal=thermal, extra=extra
    )
    return coord


def _expected(i: int, start) -> float:
    t = (start + timedelta(minutes=15 * i)).astimezone(_view().tz)
    return KWH * (1 + (t.hour * 4 + t.minute // 15) % 4)


def _add_back_extra(coord) -> list[float]:
    """What ``_add_back`` puts on top of an all-zero load series."""
    view = _view()
    zero = ems_runner.snapshot_from_refresh(coord, NOW, view).load_forecast
    zero = replace(zero, p10=(0.0,) * 8, p50=(0.0,) * 8, p90=(0.0,) * 8)
    flex = frozenset({"boiler"})
    return list(ems_runner._add_back(coord, zero, flex, view.tz).p50)


def _quarters(coord):
    options = ems_runner.entry_options(coord)
    return ems_runner._boiler_quarters(coord, options, _view(), NOW, 8)


@pytest.mark.parametrize("state", list(STATES))
def test_planning_state_is_the_one_under_test(state):
    coord = _coord(state, weather=False)
    options = ems_runner.entry_options(coord)
    expected = "active" if state == "formerly_unreachable" else state
    assert ems_runner.boiler_planning_state(coord, options) == expected


def test_active_boiler_is_the_lp_asset_and_not_added_back():
    coord = _coord("active", weather=False)
    options = ems_runner.entry_options(coord)
    inputs = ems_runner.boiler_from_options(coord, options)
    assert inputs is not None  # the LP holds the buffer load
    assert sum(inputs.draw_kwh_th) > 0
    assert "boiler" in ems_runner._modelled_roles(coord, options)
    assert _add_back_extra(coord) == [0.0] * 8
    assert _quarters(coord) is None


@pytest.mark.parametrize("state", ["no_temperature_signal"])
def test_unplannable_boiler_is_added_back_once_without_buffer_load(state):
    coord = _coord(state, weather=False)
    options = ems_runner.entry_options(coord)
    assert ems_runner.boiler_from_options(coord, options) is None  # no buffer load
    assert "boiler" not in ems_runner._modelled_roles(coord, options)
    start = ems_runner.snapshot_from_refresh(coord, NOW, _view()).load_forecast.start
    extra = _add_back_extra(coord)
    assert extra == pytest.approx([_expected(i, start) for i in range(8)])
    quarters = _quarters(coord)
    assert quarters is not None
    assert quarters[:8] == pytest.approx([_expected(i, NOW) for i in range(8)])


def test_off_boiler_is_added_back_once():
    coord = _coord("off", weather=False)
    options = ems_runner.entry_options(coord)
    assert ems_runner.boiler_from_options(coord, options) is None
    assert "boiler" not in ems_runner._modelled_roles(coord, options)
    start = ems_runner.snapshot_from_refresh(coord, NOW, _view()).load_forecast.start
    extra = _add_back_extra(coord)
    assert extra == pytest.approx([_expected(i, start) for i in range(8)])
    assert _quarters(coord) is not None


@pytest.mark.parametrize("state", list(STATES))
def test_learned_path_adds_back_through_load_series_unscaled(state, monkeypatch):
    """Through the real picker: the add-back sees the boiler iff it is not an asset."""
    coord = _coord(state, weather=False)
    seen: list[frozenset] = []
    real = ems_runner.add_back_flexible

    def spy(base, role_means, modelled):
        seen.append(modelled)
        out = real(base, role_means, modelled)
        seen.append(frozenset(r for r in role_means if any(out)))
        return out

    monkeypatch.setattr(ems_runner, "add_back_flexible", spy)
    legacy = ems_runner.snapshot_from_refresh(coord, NOW, _view()).load_forecast
    _series, source = ems_runner._load_series_unscaled(coord, NOW, _view(), legacy)
    assert source == ems_runner.LOAD_SOURCE_LEARNED
    # The picker and the alignment record each call the add-back: same outcome.
    assert len(seen) == 4
    assert seen[:2] == seen[2:]
    modelled, added = seen[:2]
    if state in ("active", "formerly_unreachable"):
        assert modelled == frozenset({"boiler"})
        assert added == frozenset()
    else:
        assert modelled == frozenset()
        assert added == frozenset({"boiler"})


@pytest.mark.parametrize("state", list(STATES))
def test_weather_path_boiler_part_is_never_summed_with_the_add_back(state, monkeypatch):
    """AC-4: exactly one of the two carries the boiler, in every state."""
    coord = _coord(state, weather=True)
    seen = {}
    real = ems_runner.compose_load

    def spy(*args, **kwargs):
        seen["boiler"] = args[2]
        return real(*args, **kwargs)

    add_backs = []
    real_add_back = ems_runner._add_back

    def add_back_spy(*args, **kwargs):
        add_backs.append(args)
        return real_add_back(*args, **kwargs)

    monkeypatch.setattr(ems_runner, "compose_load", spy)
    monkeypatch.setattr(ems_runner, "_add_back", add_back_spy)
    legacy = ems_runner.snapshot_from_refresh(coord, NOW, _view()).load_forecast
    _series, source = ems_runner._load_series_unscaled(coord, NOW, _view(), legacy)
    assert source == ems_runner.LOAD_SOURCE_WEATHER
    # #5039 added a weather add-back for airco/deferrable only (shadow, default off);
    # the boiler role must never be part of it.
    assert all("boiler" not in args[2] for args in add_backs)
    if state in ("active", "formerly_unreachable"):
        assert seen["boiler"] is None
    else:
        assert seen["boiler"] is not None
        assert seen["boiler"][:8] == pytest.approx(
            [_expected(i, ems_runner._quarter_floor(NOW)) for i in range(8)]
        )


@pytest.mark.parametrize("state", list(STATES))
def test_exactly_one_carrier_per_state(state):
    coord = _coord(state, weather=False)
    options = ems_runner.entry_options(coord)
    asset = ems_runner.boiler_from_options(coord, options) is not None
    added = any(_add_back_extra(coord))
    quarters = _quarters(coord) is not None
    assert asset == (state in ("active", "formerly_unreachable"))
    assert added is (not asset)
    assert quarters is (not asset)


def _immature_coord(state: str):
    """Same set-up, but every learner bucket is immature (young learner)."""
    from tests.test_ems_load_addback_immature import _young_state

    coord = _coord(state, weather=False)
    thermal = coord.ems_learned.thermal
    coord.ems_learned = LearnedState(load=_young_state(range(3, 4)), thermal=thermal)
    return coord


@pytest.mark.parametrize("state", list(STATES))
def test_immature_buckets_carry_the_boiler_exactly_once(state):
    """All buckets immature: the series is the legacy total (boiler inside).

    Active: the boiler is an LP asset, so its mean leaves the series (floored
    at 0). Any other state: no asset, so the total keeps the boiler once.
    """
    coord = _immature_coord(state)
    legacy = ems_runner.snapshot_from_refresh(coord, NOW, _view()).load_forecast
    series, source = ems_runner._load_series_unscaled(coord, NOW, _view(), legacy)
    assert source == ems_runner.LOAD_SOURCE_LEARNED
    skipped = coord._ems_addback_skipped
    step = timedelta(minutes=legacy.step_minutes)
    immature = [
        i
        for i in range(len(legacy.p50))
        if (legacy.start + i * step).astimezone(UTC).isoformat() in skipped
    ]
    assert len(immature) > 180  # only the single mature hour is left out
    for i in immature:
        role = _expected(i, legacy.start)
        for got, raw in (
            (series.p10, legacy.p10),
            (series.p50, legacy.p50),
            (series.p90, legacy.p90),
        ):
            want = max(0.0, raw[i] - role) if state == "active" else raw[i]
            assert got[i] == pytest.approx(want)
            assert got[i] >= 0.0
