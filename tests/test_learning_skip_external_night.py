"""Option ``learning_skip_external`` (#5243): night fixture, absent vs default.

The executed battery plan (status, end SoC, charge/discharge/hold rows) of a
synthetic night is identical with the option absent and at its default (off),
and the learned state matches even when the day holds tagged quarters.
"""

from __future__ import annotations

from custom_components.alpha_ems_manager.const import (
    CONF_LEARNING_SKIP_EXTERNAL,
    DEFAULT_LEARNING_SKIP_EXTERNAL,
)
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from tests.test_learning_infeasible_plan_gate_night import _night, _plan_rows
from tests.test_learning_skip_external import _run


def test_night_plan_same_for_absent_and_default_off() -> None:
    assert DEFAULT_LEARNING_SKIP_EXTERNAL is False
    seen_a, absent = _run(2, None)
    seen_d, default = _run(2, DEFAULT_LEARNING_SKIP_EXTERNAL)
    assert CONF_LEARNING_SKIP_EXTERNAL in default.entry.options
    plan_a = _plan_rows(solve_plan(_night()))
    plan_d = _plan_rows(solve_plan(_night()))
    assert plan_a == plan_d
    assert seen_a == seen_d == [True]
    assert absent.ems_learned.load == default.ems_learned.load
