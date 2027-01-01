"""Outlook price and clamp in ``plan_terminal_detail`` (#5571).

Mode: shadow. The five new fields are diagnostics only: on the synthetic night
the battery charge/discharge/hold rows and the reserve are identical with and
without them (``terminal_outlook`` set or absent, detail built or not).
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.insight.report import insight_report
from custom_components.alpha_ems_manager.ems.insight.snapshot import terminal_detail
from custom_components.alpha_ems_manager.ems.optimizer import (
    build_and_solve,
    terminal_from_outlook,
)
from custom_components.alpha_ems_manager.ems.optimizer.terminal import (
    conservative_clamp_detail,
    conservative_import_price,
)

from .test_investment_plan_unchanged import _night_problem, _wear

LATER = [0.20] * 72 + [0.60] * 24
TRAILING = [0.30, 0.05, 0.10, 0.60, 0.50, 0.55]


def _problem(with_detail: bool):
    base = _night_problem(_wear({}).eur_per_dc_kwh)
    detail = conservative_clamp_detail(LATER, TRAILING)
    terminal = terminal_from_outlook(
        LATER,
        [0.05] * 96,
        8.0,
        0.0,
        base.battery,
        max_high_import_eur_kwh=conservative_import_price(LATER, TRAILING),
    )
    return dataclasses.replace(
        base,
        terminal=terminal,
        terminal_basis="conservative_outlook",
        terminal_outlook=detail if with_detail else None,
    )


def test_night_plan_identical_with_and_without_the_new_fields() -> None:
    with_fields = build_and_solve(_problem(True))
    without = build_and_solve(_problem(False))
    assert float(without.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(with_fields.charge_ac_kwh, without.charge_ac_kwh)
    assert np.array_equal(with_fields.discharge_ac_kwh, without.discharge_ac_kwh)
    assert np.array_equal(with_fields.soc_kwh, without.soc_kwh)
    assert with_fields.emergency_floor_kwh == without.emergency_floor_kwh
    assert with_fields.physical_floor_kwh == without.physical_floor_kwh


def test_night_detail_fields_reach_the_published_report() -> None:
    problem = _problem(True)
    result = build_and_solve(problem)
    det = terminal_detail(
        problem.terminal,
        float(result.end_soc_kwh),
        0.0,
        problem.terminal_basis,
        problem.terminal_outlook,
    )
    out = insight_report(type("S", (), {"plan_terminal_detail": det})(), None, None)
    d = out["plan_terminal_detail"]
    assert d["clamp_binding"] == "p25"
    assert d["clamp_eur_kwh"] == min(
        d["outlook_p25_eur_kwh"], d["trailing_mean_eur_kwh"]
    )
    eta_d = problem.battery.nominal_efficiencies()[1]
    wear = problem.battery.wear_eur_per_dc_kwh
    assert problem.terminal.slopes_eur_kwh[0] == pytest.approx(
        d["clamp_eur_kwh"] * eta_d - wear
    )
