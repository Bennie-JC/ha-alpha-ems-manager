"""Boiler LP with a comfort target (#5455). Mode: shadow, synthetic data."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_COMFORT_C,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
)
from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve

N = 48
KEY = "boiler_buffer"


def _load(comfort, start=50.0, draw=0.05, **kw):
    return BoilerBufferLoad(
        steps=N,
        step_hours=0.25,
        power_max_kw=3.0,
        volume_l=200.0,
        t_min_c=40.0,
        t_max_c=65.0,
        start_temp_c=start,
        loss_per_step=0.004,
        t_amb_c=(20.0,) * N,
        draw_kwh_th=(draw,) * N,
        legionella_min_c=60.0,
        legionella_by_step=None,
        t_comfort_c=comfort,
        **kw,
    )


def _solve(load, price):
    bat = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.0,
        max_soc_frac=0.001,
        bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        wear_eur_per_dc_kwh=0.02,
    )
    raw = build_and_solve(
        Problem(
            steps=N,
            step_h=0.25,
            import_price=list(price),
            export_price=[0.0] * N,
            load_kwh=[0.2] * N,
            pv_kwh=[0.0] * N,
            battery=bat,
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=0.0,
            loads=[load],
        )
    )
    assert raw.status.lower() == "optimal"
    v = np.asarray(raw.load_values[KEY], dtype=float)
    return v[:N], v[N : 2 * N + 1]


FLAT = [0.25] * N
SPREAD = [0.05] * 16 + [0.60] * 32


def test_flat_prices_hold_around_comfort_not_max():
    _, temp = _solve(_load(52.0), FLAT)
    assert temp[1:].min() >= 52.0 - 0.5
    assert temp.max() < 55.0


def test_floor_never_violated_even_with_low_comfort_and_cold_start():
    _, temp = _solve(_load(48.0, start=41.0, draw=0.1), FLAT)
    assert temp.min() >= 40.0 - 1e-6


def test_no_extra_storage_without_price_spread_but_with_spread_it_pays():
    _, flat = _solve(_load(48.0), FLAT)
    _, cheap = _solve(_load(48.0), [0.0001] * 16 + [0.9] * 32)
    assert cheap[16] > flat[16] + 1.0


def test_small_spread_does_not_pay_for_extra_storage():
    _, temp = _solve(_load(48.0), [0.25] * 16 + [0.26] * 32)
    assert temp[1:].max() < 50.0


def test_comfort_none_matches_plain_band():
    a = _solve(_load(None), SPREAD)
    b = _solve(_load(None), SPREAD)
    assert np.array_equal(a[0], b[0])
    assert len(_load(None).variables(N)) == 4 * N + 2
    assert len(_load(50.0).variables(N)) == 5 * N + 3


def test_comfort_validation():
    with pytest.raises(ValueError, match="must"):
        _load(39.0)
    with pytest.raises(ValueError, match="must"):
        _load(66.0)
    with pytest.raises(ValueError, match="must"):
        _load(50.0, comfort_penalty_eur_per_c=2000.0)
    with pytest.raises(ValueError, match="must"):
        BoilerBufferLoad(
            steps=2,
            step_hours=0.25,
            power_max_kw=1.0,
            volume_l=100.0,
            start_temp_c=50.0,
            loss_per_step=0.0,
            t_amb_c=(20.0,) * 2,
            draw_kwh_th=(0.0,) * 2,
            legionella_min_c=60.0,
            legionella_by_step=None,
            t_min_c=60.0,
            t_max_c=50.0,
        )


def test_runner_passes_no_comfort_for_derived_or_invalid_values():
    opts = {CONF_BOILER_T_MIN_C: 40, CONF_BOILER_T_MAX_C: 60}
    assert r._boiler_comfort_target(opts, 40.0, 60.0) is None
    assert r._boiler_comfort_target({**opts, CONF_BOILER_COMFORT_C: 50}, 40, 60) is None
    assert r._boiler_comfort_target({**opts, CONF_BOILER_COMFORT_C: 70}, 40, 60) is None
    assert r._boiler_comfort_target({**opts, CONF_BOILER_COMFORT_C: 52}, 40, 60) == 52.0


def test_invalid_options_still_reject_min_above_max():
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.const import (
        CONF_BOILER_PLANNING_ENABLED,
        CONF_BOILER_TEMPERATURE_ENTITY,
    )

    opts = {
        CONF_BOILER_PLANNING_ENABLED: True,
        CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
        CONF_BOILER_T_MIN_C: 60,
        CONF_BOILER_T_MAX_C: 50,
        CONF_BOILER_COMFORT_C: 55,
    }
    coord = SimpleNamespace(
        hass=SimpleNamespace(
            states=SimpleNamespace(
                get=lambda e: SimpleNamespace(state="47.0", attributes={})
            )
        )
    )
    assert r.boiler_from_options(coord, opts, N) is None
