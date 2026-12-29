"""Mode: shadow. The finance EV repair never touches the plan (#5035).

Finance bookkeeping only: running the repair leaves the solved night plan, the
SoC rows and the reserve floors exactly as they were.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_finance_day_store import FinanceDayStore
from custom_components.alpha_ems_manager.ems_runtime import finance_backfill as fb
from tests.test_investment_plan_unchanged import _night_problem, _wear


@pytest.fixture(autouse=True)
def _utc_days():
    before = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(UTC)
    yield
    dt_util.set_default_time_zone(before)


EVP = "sensor.ev_power"


class _Recorder:
    async def async_add_executor_job(self, func, *args):
        start = datetime(2027, 3, 5, tzinfo=UTC)
        return {
            EVP: [{"start": start + timedelta(hours=i), "mean": 2.0} for i in range(24)]
        }


async def test_night_plan_identical_with_the_ev_repair_present(hass) -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    store = FinanceDayStore(hass, "E")
    await store.async_load()
    assert store.put_row(
        "2027-03-05",
        {"date": "2027-03-05", "data_source": "sealed", "reasons": {}, "ev_kwh": None},
    )
    coord = SimpleNamespace(
        hass=SimpleNamespace(
            config=SimpleNamespace(components={"recorder"}),
            states=SimpleNamespace(
                get=lambda e: SimpleNamespace(attributes={"unit_of_measurement": "kW"})
            ),
        ),
        entry=SimpleNamespace(data={}, options={"ev_power_entity": EVP}),
        finance_day_store=store,
    )
    with patch(
        "homeassistant.components.recorder.get_instance", return_value=_Recorder()
    ):
        changed = await fb.async_repair_finance_ev(
            coord, datetime(2027, 3, 10, 12, tzinfo=UTC)
        )
    after = build_and_solve(_night_problem(wear))
    assert changed == 1 and store.get_row("2027-03-05")["ev_kwh"] == 48.0
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
