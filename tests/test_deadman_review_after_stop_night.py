"""Night fixture for ``deadman_review_after_stop_guard`` (#4803, #4805).

Mode: on by default (option deadman_review_after_stop_guard), P0 fix. The option and
its dead-man review never touch the plan: the same synthetic night problem gives
the same battery rows and reserve with the option absent, off and on; an absent
key resolves to on.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def _plan(options: dict):
    return build_and_solve(_night_problem(_wear(options).eur_per_dc_kwh))


@pytest.mark.parametrize("value", [False, True])
def test_night_plan_identical_with_the_option_absent_off_and_on(value) -> None:
    default = _plan({})
    other = _plan({const.CONF_DEADMAN_REVIEW_AFTER_STOP_GUARD: value})
    assert float(default.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(default.charge_ac_kwh, other.charge_ac_kwh)
    assert np.array_equal(default.discharge_ac_kwh, other.discharge_ac_kwh)
    assert np.array_equal(default.soc_kwh, other.soc_kwh)
    assert default.emergency_floor_kwh == other.emergency_floor_kwh
    assert default.physical_floor_kwh == other.physical_floor_kwh


def test_default_is_on_and_key_name_is_pinned() -> None:
    assert const.DEFAULT_DEADMAN_REVIEW_AFTER_STOP_GUARD is True
    assert (
        const.CONF_DEADMAN_REVIEW_AFTER_STOP_GUARD == "deadman_review_after_stop_guard"
    )
    fields = {f.name: f for f in dataclasses.fields(SourceConfig)}
    assert fields["deadman_review_after_stop_guard"].default is True
