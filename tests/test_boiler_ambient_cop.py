"""Ambient helper and band-dependent COP in the boiler model (issue 5459)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    BOILER_AMBIENT_C,
    BOILER_HEATUP_BANDS_KEY,
    BOILER_LOSS_PER_STEP,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
)
from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad
from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
    WATER_KWH_PER_L_K,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems.forecast.boiler_thermal import (
    BAND_COP_MAX,
    BAND_COP_MIN,
    band_cop,
)
from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    DEFAULT_COP_HEATING,
    cop_heating,
)

NOW = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
N = 8
OPTIONS = {
    CONF_BOILER_PLANNING_ENABLED: True,
    CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
    CONF_BOILER_POWER_MAX_KW: 2.0,
    CONF_BOILER_VOLUME_L: 200,
    CONF_BOILER_T_MIN_C: 40,
    CONF_BOILER_T_MAX_C: 60,
}


def _coord(ambient=None, bands=None):
    def get(eid):
        return (
            SimpleNamespace(state="50.0", attributes={})
            if eid == "sensor.tank"
            else None
        )

    extra = {} if bands is None else {BOILER_HEATUP_BANDS_KEY: bands}
    coord = SimpleNamespace(
        hass=SimpleNamespace(states=SimpleNamespace(get=get)),
        legionella_tracker=LegionellaTracker(),
        ems_learned=SimpleNamespace(extra=extra),
    )
    if ambient is not None:
        coord.boiler_ambient_c = ambient
    return coord


def _inputs(coord):
    inp = r.boiler_from_options(coord, OPTIONS, N, now=NOW)
    assert inp is not None
    return inp


def _load(inp, cop_by_step=None, **kw):
    return BoilerBufferLoad(
        steps=N,
        step_hours=0.25,
        power_max_kw=inp.power_max_kw,
        volume_l=inp.volume_l,
        t_min_c=inp.t_min_c,
        t_max_c=inp.t_max_c,
        start_temp_c=inp.start_temp_c,
        loss_per_step=inp.loss_per_step,
        t_amb_c=inp.t_amb_c[:N],
        draw_kwh_th=inp.draw_kwh_th[:N],
        cop_by_step=cop_by_step,
        **kw,
    )


@pytest.mark.parametrize(
    "bad", [None, True, "20", math.nan, math.inf, -60.0, 80.0, object()]
)
def test_ambient_helper_falls_back_to_the_constant(bad) -> None:
    coord = _coord()
    if bad is not None:
        coord.boiler_ambient_c = bad
    assert r.boiler_ambient_c(coord) == BOILER_AMBIENT_C


def test_ambient_helper_uses_a_valid_value() -> None:
    assert r.boiler_ambient_c(_coord(ambient=21)) == 21.0


def _due_coord(ambient):
    coord = _coord(ambient=ambient)
    coord.legionella_tracker.last_cycle = NOW - timedelta(days=7) + timedelta(hours=12)
    coord.config = SimpleNamespace(boiler_kwh_day_override=5.0)
    return coord


def test_ambient_reaches_t_amb_c_in_the_inputs() -> None:
    cold, warm = _inputs(_coord(ambient=5.0)), _inputs(_coord(ambient=25.0))
    assert set(cold.t_amb_c) == {5.0} and set(warm.t_amb_c) == {25.0}


def test_ambient_reaches_the_draw_detail_cop_and_standing_loss() -> None:
    cold = r._boiler_draw_detail(_due_coord(5.0), 40, 60, 200, NOW)
    warm = r._boiler_draw_detail(_due_coord(25.0), 40, 60, 200, NOW)
    assert cold.source == "override"
    # reference COP site (cop_heating at the ambient) and standing-loss site
    assert cold.factor == pytest.approx(cop_heating(5.0, DEFAULT_COP_HEATING))
    assert warm.factor == pytest.approx(cop_heating(25.0, DEFAULT_COP_HEATING))
    assert cold.loss_th_day > warm.loss_th_day  # warmer ambient: less loss
    mid = (40 + 60) / 2
    assert warm.loss_th_day == pytest.approx(
        BOILER_LOSS_PER_STEP * (mid - 25.0) * 200 * WATER_KWH_PER_L_K * 96
    )


def test_ambient_reaches_the_legionella_expected_share() -> None:
    cold = r.boiler_from_options(_due_coord(5.0), OPTIONS, 48, now=NOW)
    warm = r.boiler_from_options(_due_coord(25.0), OPTIONS, 48, now=NOW)
    assert cold is not None and warm is not None
    cold_kwh = sum(cold.legionella_expected_kwh)
    warm_kwh = sum(warm.legionella_expected_kwh)
    assert cold_kwh > 0
    extra = r.legionella_extra_kwh(_due_coord(5.0))
    assert cold_kwh == pytest.approx(extra * cop_heating(5.0, DEFAULT_COP_HEATING))
    assert warm_kwh == pytest.approx(extra * cop_heating(25.0, DEFAULT_COP_HEATING))
    assert warm_kwh > cold_kwh


def test_warmer_ambient_lowers_the_step_standing_loss() -> None:
    cold, warm = _inputs(_coord(ambient=5.0)), _inputs(_coord(ambient=25.0))
    from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
        step_temperature,
    )

    a = step_temperature(_load(cold), 0, 55.0, 0.0)
    b = step_temperature(_load(warm), 0, 55.0, 0.0)
    assert b > a  # less temperature lost with a warmer surrounding


def test_hotter_band_gives_a_lower_cop() -> None:
    cap = 200 * WATER_KWH_PER_L_K
    low = band_cop(cap / 3.0, 200, 3.0)
    high = band_cop(cap / 2.0, 200, 3.0)
    assert low == pytest.approx(3.0) and high == pytest.approx(2.0)
    assert high < low


@pytest.mark.parametrize("value", [None, 0, -1.0, math.nan, math.inf, True, "x"])
def test_band_cop_bad_value_falls_back_bounded(value) -> None:
    assert band_cop(value, 200, 3.0) == 3.0
    assert band_cop(value, 200, 0.2) == BAND_COP_MIN
    assert band_cop(value, 200, 99.0) == BAND_COP_MAX
    assert band_cop(0.1, 0.0, 3.0) == 3.0


def test_band_cop_is_bounded() -> None:
    assert band_cop(1e-9, 200, 3.0) == BAND_COP_MAX
    assert band_cop(1e9, 200, 3.0) == BAND_COP_MIN


def _bands(low, high, conf=0.9):
    return {
        "low": {"heat_kwh_el_per_k": low, "confidence": conf},
        "high": {"heat_kwh_el_per_k": high, "confidence": conf},
    }


def test_runner_passes_cop_by_step_from_learned_bands() -> None:
    cap = 200 * WATER_KWH_PER_L_K
    # mid band 50 C -> "low" band is the reference
    inp = _inputs(_coord(bands=_bands(cap / 2.5, cap / 2.0)))
    assert len(inp.cop_by_step) == N
    assert {round(v, 6) for v in inp.cop_by_step} == {2.5}


def test_runner_without_or_with_weak_bands_keeps_ambient_cop() -> None:
    cap = 200 * WATER_KWH_PER_L_K
    assert _inputs(_coord()).cop_by_step is None
    assert (
        _inputs(_coord(bands=_bands(cap / 2.5, cap / 2.0, conf=0.1))).cop_by_step
        is None
    )
    assert _inputs(_coord(bands={"low": "x"})).cop_by_step is None


def test_cop_by_step_drives_the_lp_and_is_bounded() -> None:
    inp = _inputs(_coord())
    base = _load(inp)
    same = _load(inp, cop_by_step=base.cop)
    assert same.cop == base.cop
    high = _load(inp, cop_by_step=(50.0,) * N)
    low = _load(inp, cop_by_step=(0.2,) * N)
    assert high.cop[0] <= 6.0 and low.cop[0] == 1.0
    from custom_components.alpha_ems_manager.ems.assets.boiler_buffer import (
        step_temperature,
    )

    hot = step_temperature(_load(inp, cop_by_step=(3.0,) * N), 0, 45.0, 2.0)
    cool = step_temperature(_load(inp, cop_by_step=(2.0,) * N), 0, 45.0, 2.0)
    assert hot > cool
    with pytest.raises(ValueError, match="cop_by_step"):
        _load(inp, cop_by_step=(3.0,) * (N - 1))


def test_hotter_tank_band_gives_a_lower_cop_through_the_runner() -> None:
    cap = 200 * WATER_KWH_PER_L_K
    bands = _bands(cap / 3.0, cap / 2.0)  # low band cheaper per K than high
    cool = dict(OPTIONS, **{CONF_BOILER_T_MIN_C: 30, CONF_BOILER_T_MAX_C: 50})
    hot = dict(OPTIONS, **{CONF_BOILER_T_MIN_C: 55, CONF_BOILER_T_MAX_C: 65})
    a = r.boiler_from_options(_coord(bands=bands), cool, N, now=NOW)
    b = r.boiler_from_options(_coord(bands=bands), hot, N, now=NOW)
    assert a is not None and b is not None
    assert a.cop_by_step[0] == pytest.approx(3.0)
    assert b.cop_by_step[0] == pytest.approx(2.0)
    assert b.cop_by_step[0] < a.cop_by_step[0]
