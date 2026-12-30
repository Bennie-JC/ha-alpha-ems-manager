"""The read-back diagnostics field changes no plan, reserve or boiler write.

Night fixture of ``test_hold_peak_shadow_night``: the same synthetic night is
solved before and after the ``readback_capability`` block is built, and the
diagnostics build writes no boiler setpoint.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager import boiler_write
from custom_components.alpha_ems_manager.diagnostics import (
    _boiler_readback_capability,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_with_the_readback_field_present() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    calls: list[tuple] = []

    async def _call(*args, **kwargs):
        calls.append(args)

    hass = SimpleNamespace(
        services=SimpleNamespace(
            has_service=lambda d, s: True,
            async_call=_call,
        ),
        states=SimpleNamespace(
            get=lambda eid: SimpleNamespace(
                state="heat", attributes={"temperature": 45}
            )
        ),
    )
    coord = SimpleNamespace(
        hass=hass,
        entry=SimpleNamespace(data={}, options={"boiler_device": "water_heater.b"}),
        ems_shadow=SimpleNamespace(
            boiler_write=boiler_write.BoilerWriteState(),
        ),
    )
    block = _boiler_readback_capability(coord)
    assert block["temperature_attribute_readable"] is True
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
    assert calls == []
    assert coord.ems_shadow.boiler_write.last_written_c is None
