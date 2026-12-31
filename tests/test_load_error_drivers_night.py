"""Mode: shadow. Recording the load error drivers never touches the plan (#5127).

The night plan is identical before and after the drivers are filled and
aggregated, and the airco/EV energy is read from the learning day record only.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import numpy as np

from custom_components.alpha_ems_manager.ems.forecast.load_components import (
    driver_flags,
    error_by_driver,
)
from custom_components.alpha_ems_manager.ems.insight.decision_row import (
    build_decision_row,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems_runtime import missed
from custom_components.alpha_ems_manager.storage import DayRecord
from tests.test_investment_plan_unchanged import _night_problem, _wear

DAY = date(2026, 3, 3)  # a Tuesday; synthetic


def _record() -> DayRecord:
    return DayRecord(
        day=DAY,
        tz_key="Europe/Amsterdam",
        role_kwh={"airco": [0.1] * 96, "boiler": [None] * 96},
        ev=[0.2] * 96,
    )


def _coord(calls: list) -> SimpleNamespace:
    def learned(coord, before=None):
        calls.append(coord)
        return [_record()]

    return SimpleNamespace(
        flex_bias_shadow_rows=[{"day": DAY.isoformat(), "absence_flag": True}],
        _learned=learned,
    )


def test_night_plan_identical_before_and_after_drivers_filled(monkeypatch) -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    calls: list = []
    monkeypatch.setattr(
        missed, "learned_days", lambda c, before=None: (calls.append(c), [_record()])[1]
    )
    drivers = missed._load_error_drivers(_coord(calls), DAY, 14.0, 10.0)
    error_by_driver([{"date": DAY.isoformat(), "load_error_drivers": drivers}], 7)
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


def test_energy_comes_from_the_learning_day_record_only(monkeypatch) -> None:
    """AC-3: role energy goes through ``learned_days``; no other source is read."""
    calls: list = []
    monkeypatch.setattr(
        missed, "learned_days", lambda c, before=None: (calls.append(c), [_record()])[1]
    )
    coord = _coord(calls)  # any other attribute read raises AttributeError
    d = missed._load_error_drivers(coord, DAY, 14.0, 10.0)
    assert len(calls) == 1
    assert d["airco_kwh"] == 9.6 and d["ev_kwh"] == 19.2
    assert d["boiler_kwh"] is None and d["reasons"]["boiler_kwh"] == "no_role_series"
    assert d["deferrable_kwh"] is None
    assert d["error_kwh"] == 4.0 and d["actual_kwh"] == 10.0
    assert d["weekday"] == 1 and d["holiday"] is False and d["absent"] is True
    assert d["outdoor_mean_c"] is None and d["reasons"]["outdoor_mean_c"] == "no_source"


def test_no_learning_record_gives_none_with_reason(monkeypatch) -> None:
    monkeypatch.setattr(missed, "learned_days", lambda c, before=None: [])
    d = missed._load_error_drivers(
        SimpleNamespace(flex_bias_shadow_rows=[]), DAY, 1.0, 2.0
    )
    assert d["airco_kwh"] is None and d["reasons"]["airco_kwh"] == "no_record"
    assert d["absent"] is None and d["reasons"]["absent"] == "no_shadow_row"


async def test_decision_external_fills_the_drivers_at_day_close(
    hass, setup_integration, monkeypatch
) -> None:
    """#5127: the day-close call site hands the day's figures to the drivers."""
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.history_store import DayIndexRow

    coord = setup_integration.runtime_data
    summary = {"c": 4, "as": 8.0, "ps": 8.56, "ae": 4.0}
    coord.history.days[DAY] = DayIndexRow(summary=dict(summary))
    coord.flex_bias_shadow_rows = [{"day": DAY.isoformat(), "absence_flag": True}]
    monkeypatch.setattr(missed, "learned_days", lambda c, before=None: [_record()])
    monkeypatch.setattr(ems_runner, "_day_mean_temps", lambda c, recs, v: {DAY: 7.5})
    ext = missed._decision_external(coord, DAY)
    d = ext["load_error_drivers"]
    assert d["actual_kwh"] == 8.0 and d["error_kwh"] == 0.56
    assert d["airco_kwh"] == 9.6 and d["absent"] is True
    assert d["outdoor_mean_c"] == 7.5  # a real temperature, not the fallback
    flags = driver_flags(d)
    assert flags["heating_day"] is True and flags["absent"] is True
    # Counter-proof: a day without actuals records no drivers at all.
    coord.history.days[DAY] = DayIndexRow(summary={"c": 0, "as": 0.0, "ps": 0.0})
    assert "load_error_drivers" not in missed._decision_external(coord, DAY)
    row = build_decision_row(DAY.isoformat(), {}, None, {})
    assert row["load_error_drivers"] is None
    assert row["reasons"]["load_error_drivers"] == "no_source"
