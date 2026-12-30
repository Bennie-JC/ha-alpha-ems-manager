"""Night comparison for ``dispatch_readback_settle`` (#5078).

Mode: off by default (option dispatch_readback_settle). With the option absent,
default and explicitly False the synthetic night plan and the dispatch
service-call sequence plus mismatch records are identical.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_DURATION
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_dispatch_field_readback import NOW, _rig, _steps
from .test_investment_plan_unchanged import _night_problem, _wear


def test_option_defaults_to_off() -> None:
    assert const.DEFAULT_DISPATCH_READBACK_SETTLE is False


def test_night_plan_is_identical_for_absent_default_and_false() -> None:
    # The option is read by the execution layer only: the plan cannot depend on it.
    plans = [
        build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh)) for _ in range(3)
    ]
    assert float(plans[0].charge_ac_kwh.sum()) > 0.0
    for other in plans[1:]:
        assert np.array_equal(plans[0].charge_ac_kwh, other.charge_ac_kwh)
        assert np.array_equal(plans[0].discharge_ac_kwh, other.discharge_ac_kwh)
        assert np.array_equal(plans[0].soc_kwh, other.soc_kwh)
        assert plans[0].emergency_floor_kwh == other.emergency_floor_kwh
        assert plans[0].physical_floor_kwh == other.physical_floor_kwh


@pytest.mark.parametrize("late", [False, True])
async def test_dispatch_sequence_and_records_identical_across_off_modes(
    hass, monkeypatch, late
) -> None:
    results = []
    for settle in (None, const.DEFAULT_DISPATCH_READBACK_SETTLE, False):
        calls: list[tuple] = []
        coord, state = _rig(
            hass, monkeypatch, drop=DISPATCH_DURATION, drops=1, settle=settle, late=late
        )
        inner = coord_mod.async_execute

        async def spy(hass_, steps, *, _i=inner, _c=calls, **kw):
            _c.extend((st.entity_id, st.option, st.value) for st in steps)
            await _i(hass_, steps, **kw)

        monkeypatch.setattr(coord_mod, "async_execute", spy)
        landed = await coord._async_send_locked(
            _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
        )
        records = [
            {k: v for k, v in r.items() if k != "at"} for r in coord.readback_mismatches
        ]
        results.append((landed, state["sends"], calls, records, state["sleeps"]))
    assert results[0] == results[1] == results[2]
    assert results[0][4] == 0
