"""Night fixture for ``planned_action_follows_model`` (#4797).

Mode: off by default (option planned_action_follows_model). With the option
absent and with the default the same synthetic night problem gives the same
battery rows and reserve, and a modelled hold is recorded exactly as before
(label, planned number); an absent key resolves to off.
"""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear
from .test_planned_action_follows_model import _record


def _plan(options: dict):
    return build_and_solve(_night_problem(_wear(options).eur_per_dc_kwh))


def test_night_plan_identical_with_the_option_absent_and_default() -> None:
    absent = _plan({})
    default = _plan({const.CONF_PLANNED_ACTION_FOLLOWS_MODEL: False})
    assert float(absent.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(absent.charge_ac_kwh, default.charge_ac_kwh)
    assert np.array_equal(absent.discharge_ac_kwh, default.discharge_ac_kwh)
    assert np.array_equal(absent.soc_kwh, default.soc_kwh)
    assert absent.emergency_floor_kwh == default.emergency_floor_kwh
    assert absent.physical_floor_kwh == default.physical_floor_kwh


@pytest.mark.parametrize("modelled", [None, -0.40, -0.35])
def test_recorded_rows_identical_with_the_option_absent_and_default(
    monkeypatch, modelled
) -> None:
    """quarter_history input (label, number) is the same absent and default."""
    assert _record(monkeypatch, option=None, modelled=modelled) == _record(
        monkeypatch, option=False, modelled=modelled
    )
