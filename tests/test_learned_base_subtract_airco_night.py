"""Option ``learned_base_subtract_airco`` (#5136): night fixture, off vs on.

The planner reads the learned base through the forecast. On a synthetic night
(22:00-06:00, airco running 0.10 kWh per quarter, house 0.40 kWh per quarter) the
forecast intervals that feed the plan load are compared for the option absent,
at its default (off) and on.

* absent == default off, interval for interval (so the battery rows and the
  reserve, which only read this series, cannot move);
* on: every night quarter drops by exactly the airco energy removed (0.10 kWh),
  quarters without airco energy are unchanged. That is the only change: a lower
  base load.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_DEVICE_ROLES,
    CONF_LEARNED_BASE_SUBTRACT_AIRCO,
    DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO,
)
from custom_components.alpha_ems_manager.ems.forecast.device_roles import (
    learned_base_subtract_roles,
)
from custom_components.alpha_ems_manager.forecast import (
    build_forecast,
    collect_forecast_inputs,
)

from .synthetic import TZ, empty_day

TODAY = date(2026, 8, 19)
AIRCO_KWH = 0.10
HOUSE_KWH = 0.40
ROLES = {CONF_DEVICE_ROLES: {"sensor.airco_energy": "airco"}}


def _is_night(index: int) -> bool:
    return index < 24 or index >= 88


def _history():
    records = []
    for offset in range(1, 8):
        record = empty_day(TODAY - timedelta(days=offset), TZ)
        for index in range(record.interval_count):
            record.record_interval(
                index,
                measured_kwh=HOUSE_KWH,
                ev_kwh=0.0,
                ev_expected=True,
                role_kwh={"airco": AIRCO_KWH if _is_night(index) else 0.0},
            )
        records.append(record)
    return records


def _forecast(options):
    records = _history()
    roles = learned_base_subtract_roles(options)
    inputs = collect_forecast_inputs(records, TODAY, roles)
    return build_forecast(records, TODAY, TODAY + timedelta(days=1), TZ, inputs)


def test_absent_equals_default_off_and_on_differs_by_the_airco_energy() -> None:
    absent = _forecast(dict(ROLES))
    default = _forecast(
        {**ROLES, CONF_LEARNED_BASE_SUBTRACT_AIRCO: DEFAULT_LEARNED_BASE_SUBTRACT_AIRCO}
    )
    on = _forecast({**ROLES, CONF_LEARNED_BASE_SUBTRACT_AIRCO: True})

    assert absent.available and on.available
    assert absent.intervals == default.intervals
    assert absent.filled == default.filled
    assert absent.intervals[0] == pytest.approx(HOUSE_KWH)

    for index, (before, after) in enumerate(
        zip(absent.intervals, on.intervals, strict=True)
    ):
        removed = AIRCO_KWH if _is_night(index) else 0.0
        assert before - after == pytest.approx(removed), index
