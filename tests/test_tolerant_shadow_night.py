"""`tolerant_shadow` is display only: the night plan stays put."""

from __future__ import annotations

import numpy as np

from custom_components.alpha_ems_manager.const import CONF_TOLERATE_ROLE_GAPS
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .ems.integration.conftest import requires_solver
from .test_investment_plan_unchanged import _night_problem, _wear
from .test_tolerant_shadow import TODAY, _record, _run

pytestmark = requires_solver


def test_night_plan_equal_with_option_absent_false_true_and_shadow_run() -> None:
    plans = []
    for options in (
        {},
        {CONF_TOLERATE_ROLE_GAPS: False},
        {CONF_TOLERATE_ROLE_GAPS: True},
    ):
        if options.get(CONF_TOLERATE_ROLE_GAPS):
            _run([_record(1), _record(2, gaps=2)])  # tolerant_shadow runs only here
        plans.append(build_and_solve(_night_problem(_wear(options).eur_per_dc_kwh)))
    base = plans[0]
    assert float(base.charge_ac_kwh.sum()) > 0.0
    assert TODAY
    for other in plans[1:]:
        assert np.array_equal(base.charge_ac_kwh, other.charge_ac_kwh)
        assert np.array_equal(base.discharge_ac_kwh, other.discharge_ac_kwh)
        assert np.array_equal(base.soc_kwh, other.soc_kwh)
        assert base.emergency_floor_kwh == other.emergency_floor_kwh
