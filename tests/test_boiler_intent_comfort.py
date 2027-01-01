"""Boiler intent comfort level (#5460): invented values only.

Mode: off by default (comfort_c None; boiler write gate off).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.execution.boiler import (
    BoilerIntent,
    boiler_intent,
)

from .test_boiler_write_site import NOW, _hass, _ro_cycle

T0 = datetime(2026, 1, 5, 0, 0, tzinfo=UTC)
BAND = {"low_c": 40.0, "high_c": 55.0}
COMFORT = 48.0


def _kw(kwh: float) -> float:
    return kwh * 4.0


def _run(kws, comfort_c=COMFORT, **extra):
    prev, out = None, []
    for i, kw in enumerate(kws):
        prev = boiler_intent(
            kw,
            prev,
            now=T0 + timedelta(minutes=15 * i),
            comfort_c=comfort_c,
            **BAND,
            **extra,
        )
        out.append(prev)
    return out


def test_ac1_none_equals_two_level_behaviour():
    kws = [0.5, 0, 0, 0.5, 0.5, 0.01, 0, 0, 0.3]
    assert _run(kws, comfort_c=None) == _run_plain(kws)
    assert {i.setpoint_c for i in _run(kws, comfort_c=None)} <= {40.0, 55.0}


def _run_plain(kws):
    prev, out = None, []
    for i, kw in enumerate(kws):
        prev = boiler_intent(kw, prev, now=T0 + timedelta(minutes=15 * i), **BAND)
        out.append(prev)
    return out


def test_levels_floor_comfort_boost():
    assert boiler_intent(0.0, None, now=T0, comfort_c=COMFORT, **BAND) == (
        BoilerIntent(False, 40.0, T0)
    )
    assert boiler_intent(_kw(0.05), None, now=T0, comfort_c=COMFORT, **BAND) == (
        BoilerIntent(False, COMFORT, T0)
    )
    assert boiler_intent(_kw(0.5), None, now=T0, comfort_c=COMFORT, **BAND) == (
        BoilerIntent(True, 55.0, T0)
    )


@pytest.mark.parametrize("comfort", [40.0, 48.0, 55.0])
def test_ac2_setpoints_inside_range_and_ordered(comfort):
    for i in _run([0, 0.5, 0.05, 0, 0.5, 0.2, 0.01, 0] * 3, comfort_c=comfort):
        assert 35.0 <= i.setpoint_c <= 60.0
        assert 40.0 <= i.setpoint_c <= 55.0
        assert i.setpoint_c in (40.0, comfort, 55.0)


@pytest.mark.parametrize(
    ("low", "comfort", "high"),
    [
        (40.0, 39.0, 55.0),
        (40.0, 56.0, 55.0),
        (30.0, 35.0, 50.0),
        (40.0, 61.0, 62.0),
        (40.0, float("nan"), 55.0),
        (40.0, True, 55.0),
    ],
)
def test_ac2_invalid_comfort_rejected(low, comfort, high):
    with pytest.raises(ValueError):
        boiler_intent(0.5, None, now=T0, low_c=low, high_c=high, comfort_c=comfort)


def test_ac3_hysteresis_on_boost():
    on = BoilerIntent(True, 55.0, T0)
    later = T0 + timedelta(hours=2)
    kw = {"comfort_c": COMFORT, **BAND}
    assert boiler_intent(_kw(0.06), on, now=later, **kw).setpoint_c == 55.0
    assert boiler_intent(_kw(0.04), on, now=later, **kw).setpoint_c == COMFORT


def test_ac3_dwell_holds_every_level_change():
    # boost -> comfort inside dwell is held; floor -> comfort likewise.
    r = _run([0.5, 0.05, 0.05, 0.05])
    assert [i.setpoint_c for i in r] == [55.0, 55.0, COMFORT, COMFORT]
    assert r[2].since == T0 + timedelta(minutes=30)
    r = _run([0.0, 0.05, 0.05])
    assert [i.setpoint_c for i in r] == [40.0, 40.0, COMFORT]
    r = _run([0.05, 0.0, 0.0])
    assert [i.setpoint_c for i in r] == [COMFORT, COMFORT, 40.0]


def test_call_site_passes_comfort_only_when_configured():
    for opts, expect in (
        ({}, 60.0),  # no comfort option: two-level, boost -> high
        ({"boiler_comfort_c": 52.0}, 60.0),
    ):
        runner, hass = ems_runner.ShadowRunner(), _hass()
        _ro_cycle(runner, hass, NOW, options={**_open(), **opts})
        assert runner._boiler_intent.setpoint_c == expect
    # zero planned energy: floor without comfort option, floor with it too;
    # 0 < energy < threshold is where the comfort level shows.
    for opts, expect in (({}, 45.0), ({"boiler_comfort_c": 52.0}, 52.0)):
        runner, hass = ems_runner.ShadowRunner(), _hass()
        _ro_cycle(runner, hass, NOW, options={**_open(), **opts}, kw=0.1)
        assert runner._boiler_intent.setpoint_c == expect


def _open():
    return {"permit_boiler": True, "boiler_device": "water_heater.synthetic"}
