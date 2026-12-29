"""Option ``execution_post_stop_peak_shadow`` (mid records) is shadow only (#4758).

Mode: shadow. The same synthetic night problem gives the same battery charge,
discharge and hold rows and the same reserve with the option off and on, and
the mid-peak shadow sends no write.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_EXECUTION_POST_STOP_PEAK_SHADOW,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear
from .test_mid_peak_shadow import drive, make, timer  # noqa: F401


def _plan(options: dict):
    return build_and_solve(_night_problem(_wear(options).eur_per_dc_kwh))


@pytest.mark.parametrize("value", [False, True])
def test_night_plan_identical_with_the_option_off_and_on(value) -> None:
    default = _plan({})
    other = _plan({CONF_EXECUTION_POST_STOP_PEAK_SHADOW: value})
    assert float(default.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(default.charge_ac_kwh, other.charge_ac_kwh)
    assert np.array_equal(default.discharge_ac_kwh, other.discharge_ac_kwh)
    assert np.array_equal(default.soc_kwh, other.soc_kwh)
    assert default.emergency_floor_kwh == other.emergency_floor_kwh
    assert default.physical_floor_kwh == other.physical_floor_kwh


@pytest.mark.parametrize("option", [False, True])
def test_mid_shadow_sends_no_write_and_keeps_dispatch_state(option, timer) -> None:  # noqa: F811
    c = make(option=option)
    c.hass.services.async_call.reset_mock()
    log: list = []
    c._bind_backup_reserve_writer = lambda: type(
        "W",
        (),
        {
            "fresh_readback_pct": lambda s: 99.0,
            "_real": type("R", (), {"write_log": log})(),
        },
    )()
    drive(c)
    assert c.hass.services.async_call.call_count == 0
    assert c._applied_setpoint_kw is None and c._last_control_write is None
    assert log == []


def test_source_config_differs_only_in_the_option_field() -> None:
    class _Entry:
        def __init__(self, options=None):
            self.data = {}
            self.options = options or {}

    base = dataclasses.asdict(SourceConfig.from_entry(_Entry()))
    on = dataclasses.asdict(
        SourceConfig.from_entry(_Entry({CONF_EXECUTION_POST_STOP_PEAK_SHADOW: True}))
    )
    base_off = dataclasses.asdict(
        SourceConfig.from_entry(_Entry({CONF_EXECUTION_POST_STOP_PEAK_SHADOW: False}))
    )
    # D-0497: the measurement is on by default; an explicit owner value stays.
    assert base.pop("execution_post_stop_peak_shadow") is True
    assert base_off.pop("execution_post_stop_peak_shadow") is False
    assert on.pop("execution_post_stop_peak_shadow") is True
    assert base_off == on
    assert base == on


def test_margin_fields_do_not_change_plan_or_reserve_and_write_nothing(
    timer,  # noqa: F811
) -> None:
    """#4884: the night plan is equal option off/on; margin fields add no write."""
    off = _plan({CONF_EXECUTION_POST_STOP_PEAK_SHADOW: False})
    on = _plan({CONF_EXECUTION_POST_STOP_PEAK_SHADOW: True})
    assert np.array_equal(off.charge_ac_kwh, on.charge_ac_kwh)
    assert np.array_equal(off.discharge_ac_kwh, on.discharge_ac_kwh)
    reserves = []
    for option in (False, True):
        c = make(option=option)
        c.hass.services.async_call.reset_mock()
        drive(c)
        assert c.hass.services.async_call.call_count == 0
        assert c._applied_setpoint_kw is None
        reserves.append(c._bind_backup_reserve_writer().fresh_readback_pct())
        if option:
            assert c.post_stop_peak[0]["margin_pct"] == 0.4
            assert "margin_bins" in c.mid_peak_day
        else:
            assert c.post_stop_peak == []
            assert c.mid_peak_day["margin_bins"]["lt1"] == {"seconds": 0.0, "peaks": 0}
    assert reserves[0] == reserves[1] == 99.0
