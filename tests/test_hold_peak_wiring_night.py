"""Shadow hold-peak tracker (#4886) leaves the executed battery plan unchanged.

Mode: shadow. The same synthetic night problem gives the same battery charge,
discharge and soc rows and the same reserve floors with the option off and on,
and the driven coordinator sends no write while a hold peak is recorded.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_EXECUTION_POST_STOP_PEAK_SHADOW,
)
from custom_components.alpha_ems_manager.ems.execution.hold_peak_shadow import (
    HoldPeakAggregator,
    HoldPeakTracker,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear
from .test_mid_peak_shadow import make, tick, timer  # noqa: F401


def _plan(options: dict):
    return build_and_solve(_night_problem(_wear(options).eur_per_dc_kwh))


@pytest.mark.parametrize("value", [False, True])
def test_night_plan_identical_with_the_hold_peak_option_off_and_on(value) -> None:
    default = _plan({})
    other = _plan({CONF_EXECUTION_POST_STOP_PEAK_SHADOW: value})
    assert float(default.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(default.charge_ac_kwh, other.charge_ac_kwh)
    assert np.array_equal(default.discharge_ac_kwh, other.discharge_ac_kwh)
    assert np.array_equal(default.soc_kwh, other.soc_kwh)
    assert default.emergency_floor_kwh == other.emergency_floor_kwh
    assert default.physical_floor_kwh == other.physical_floor_kwh


@pytest.mark.parametrize("option", [False, True])
def test_hold_peak_sends_no_write_and_keeps_dispatch_state(option, timer) -> None:  # noqa: F811
    c = make(option=option)
    c._hold_peak = HoldPeakTracker()
    c._hold_peak_agg = HoldPeakAggregator()
    c._hold_peaks = []
    c._read_soc_percent = lambda: 60.0
    c._read_pv_power_w = lambda: 300.0
    log: list = []
    c._bind_backup_reserve_writer = lambda: type(
        "W",
        (),
        {
            "fresh_readback_pct": lambda s: 58.5,
            "_real": type("R", (), {"write_log": log})(),
        },
    )()
    c.hass.services.async_call.reset_mock()
    for s in range(40):
        tick(c, s, 5000.0 if s < 6 else 0.0, 0.0)
    assert len(c.hold_peak) == (1 if option else 0)
    assert c.hass.services.async_call.call_count == 0
    assert c._applied_setpoint_kw is None and c._last_control_write is None
    assert log == []
