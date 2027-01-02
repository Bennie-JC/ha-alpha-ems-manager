"""The price-estimate check never changes the executed plan.

Mode: shadow. The same synthetic night problem gives the same battery charge,
discharge and hold rows (soc) and the same reserve with the block computed
through the real diagnostics wiring as without it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    _price_estimate_check_block,
)
from custom_components.alpha_ems_manager.ems.insight.plan_inputs import COLUMNS
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear


def test_night_plan_identical_with_the_block_present(
    setup_integration: MockConfigEntry,
) -> None:
    wear = _wear({}).eur_per_dc_kwh
    absent = build_and_solve(_night_problem(wear))
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start -= timedelta(days=1)

    def rec(flag: int, price: float, made: datetime) -> dict:
        row = [None] * len(COLUMNS)
        row[COLUMNS.index("market_price")] = price
        row[COLUMNS.index("price_estimated")] = flag
        return {
            "t": made.isoformat(),
            "start": start.isoformat(),
            "step_h": 0.25,
            "steps": 1,
            "columns": list(COLUMNS),
            "rows": [row],
        }

    day = start.date().isoformat()
    store = SimpleNamespace(
        days=lambda: [day],
        get_day=lambda d: {
            "plan_inputs": {
                "records": [
                    rec(1, 0.33, start - timedelta(hours=10)),
                    rec(0, 0.27, start - timedelta(hours=1)),
                ]
            },
            "quarter_history": {
                "quarters": {
                    "a": {"quarter_start": start.isoformat(), "grid_net_kwh": 2.0}
                }
            },
        },
    )
    block = _price_estimate_check_block(SimpleNamespace(evidence_store=store))
    assert block["mean_bias_eur_kwh"] == 0.06  # the block really ran
    assert block["grid_import_kwh_on_estimated"] == 2.0
    present = build_and_solve(_night_problem(wear))
    assert float(absent.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(absent.charge_ac_kwh, present.charge_ac_kwh)
    assert np.array_equal(absent.discharge_ac_kwh, present.discharge_ac_kwh)
    assert np.array_equal(absent.soc_kwh, present.soc_kwh)
    assert absent.emergency_floor_kwh == present.emergency_floor_kwh
    assert absent.physical_floor_kwh == present.physical_floor_kwh
