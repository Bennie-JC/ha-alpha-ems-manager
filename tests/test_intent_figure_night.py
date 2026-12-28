"""Night fixture for the row-size figure investigation (#4804, #4808).

Mode: shadow. Documentation, a pin test and no code change: the same synthetic
night problem gives the same battery rows and reserve on every solve, and the
refused-start replay writes nothing.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_beta24_live_charge import LiveSurface
from .test_deadman_review_after_stop import _refusals, _start_after_a_stop
from .test_investment_plan_unchanged import _night_problem, _wear


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


def test_night_battery_rows_and_reserve_are_unchanged() -> None:
    first = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    second = build_and_solve(_night_problem(_wear({}).eur_per_dc_kwh))
    assert float(first.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(first.charge_ac_kwh, second.charge_ac_kwh)
    assert np.array_equal(first.discharge_ac_kwh, second.discharge_ac_kwh)
    assert np.array_equal(first.soc_kwh, second.soc_kwh)
    assert first.emergency_floor_kwh == second.emergency_floor_kwh
    assert first.physical_floor_kwh == second.physical_floor_kwh


async def test_refused_start_night_writes_nothing(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator, written = await _start_after_a_stop(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        guard=False,
        rest_landed=True,
    )
    assert _refusals(coordinator) == ["deadman_not_short"]
    assert written == []
