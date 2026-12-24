"""The boiler temperature filter and its two call sites. Synthetic data only."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_TEMPERATURE_ENTITY,
)
from custom_components.alpha_ems_manager.ems.forecast.boiler_temp_filter import (
    BoilerTempFilter,
)

T0 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


def _run(series):
    flt = BoilerTempFilter()
    return [flt.update(v, T0 + timedelta(minutes=i)) for i, v in enumerate(series)]


def test_isolated_spike_and_dip_are_removed():
    series = [48, 48.2, 47.9, 48.1, 60, 48.0, 48.2, 38.5, 48.1, 48.0]
    out = _run(series)
    assert 60 not in out
    assert 38.5 not in out
    assert out[4] == 48.1 and out[7] == 48.2


def test_fast_rise_is_kept():
    series = [40, 40, 41, 44, 47, 50, 53, 56, 59]
    assert _run(series) == series


def test_gradual_fall_is_kept():
    series = [58 - 0.5 * i for i in range(40)]
    assert _run(series) == series


def test_persisting_jump_is_accepted_after_third_sample():
    out = _run([48, 48, 48, 60, 60.5, 60.2, 60.3])
    assert out[3:5] == [48, 48]
    assert out[5] == 60.2
    assert out[6] == 60.3


def test_downward_persisting_jump_is_accepted():
    out = _run([60, 60, 60, 45, 45.5, 44.8])
    assert out[-1] == 44.8


def test_scattered_outliers_do_not_get_accepted():
    out = _run([48, 48, 48, 60, 30, 70, 48])
    assert out[:6] == [48] * 6


def test_dedupe_by_stamp():
    flt = BoilerTempFilter()
    for i in range(3):
        flt.update(48, T0 + timedelta(seconds=i))
    # the same stamp repeated never counts as three agreeing samples
    for _ in range(5):
        assert flt.update(60, T0 + timedelta(minutes=1)) == 48


def test_under_three_samples_unfiltered():
    flt = BoilerTempFilter()
    assert flt.update(60) == 60
    assert flt.update(20) == 20


def test_non_numeric_gives_previous_or_none():
    flt = BoilerTempFilter()
    assert flt.update("hot") is None
    assert flt.update(float("nan")) is None
    flt.update(50)
    assert flt.update(None) == 50


def _coord(hass_state, flt):
    states = SimpleNamespace(get=lambda _e: hass_state)
    ns = SimpleNamespace(
        hass=SimpleNamespace(states=states), boiler_temp_filter=flt, config=None
    )
    ns.filtered_boiler_temp_c = lambda e: flt.update(
        float(hass_state.state), hass_state.last_updated
    )
    return ns


def test_runner_start_uses_the_filtered_value():
    entity = "sensor.b"
    flt = BoilerTempFilter()
    for i, v in enumerate((48, 48.2, 47.9)):
        flt.update(v, T0 + timedelta(minutes=i))
    state = SimpleNamespace(
        state="60", attributes={}, last_updated=T0 + timedelta(minutes=9)
    )
    coord = _coord(state, flt)
    options = {
        CONF_BOILER_PLANNING_ENABLED: True,
        CONF_BOILER_TEMPERATURE_ENTITY: entity,
    }
    inputs = ems_runner._boiler_build(coord, options, 8, T0)[1]
    assert inputs is not None
    assert inputs.start_temp_c == 47.9


def test_runner_unavailable_still_none():
    state = SimpleNamespace(state="unavailable", attributes={}, last_updated=T0)
    coord = _coord(state, BoilerTempFilter())
    options = {
        CONF_BOILER_PLANNING_ENABLED: True,
        CONF_BOILER_TEMPERATURE_ENTITY: "sensor.b",
    }
    assert ems_runner._boiler_build(coord, options, 8, T0)[1] is None
