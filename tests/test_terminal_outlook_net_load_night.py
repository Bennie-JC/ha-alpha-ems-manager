"""Terminal outlook net load (#5572): PV-uncovered load in ``_later_outlook``.

Mode: off by default (option terminal_outlook_net_load). With the option off,
absent or with the new ``pv`` argument passed, the outlook and the battery plan
of a synthetic night are identical. With it on, the expected load is the sum of
max(0, load - pv) over the last 96 quarters.
"""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.optimizer import (
    build_and_solve,
    terminal_from_outlook,
)

from .test_ems_pv_wiring import DAY2, NOW, _day2, _view
from .test_investment_plan_unchanged import _night_problem, _wear

IMPORTS = [0.20] * 72 + [0.60] * 24
EXPORTS = [0.05] * 96


def _view2():
    return dataclasses.replace(_view(), pv_forecasts={DAY2: _day2()})


def _series(values):
    return ems_runner._make(NOW, NOW, list(values))


def _outlook(load, pv=None, **kw):
    return ems_runner._later_outlook(
        _view2(), _series(load), IMPORTS, EXPORTS, False, pv=pv, **kw
    )


def _plan(outlook):
    problem = _night_problem(_wear({}).eur_per_dc_kwh)
    terminal = terminal_from_outlook(
        outlook.import_prices,
        outlook.export_prices,
        outlook.expected_load_kwh,
        outlook.expected_surplus_kwh,
        problem.battery,
    )
    return build_and_solve(dataclasses.replace(problem, terminal=terminal))


def _same(a, b) -> None:
    assert np.array_equal(a.charge_ac_kwh, b.charge_ac_kwh)
    assert np.array_equal(a.discharge_ac_kwh, b.discharge_ac_kwh)
    assert np.array_equal(a.soc_kwh, b.soc_kwh)
    assert a.emergency_floor_kwh == b.emergency_floor_kwh
    assert a.physical_floor_kwh == b.physical_floor_kwh


def test_night_option_absent_false_and_pv_passed_give_the_same_plan() -> None:
    load = [0.2] * 192
    pv = _series([0.1] * 192)
    absent = _outlook(load)
    off = _outlook(load, net_load=False)
    off_pv = _outlook(load, pv, net_load=False)
    assert absent == off == off_pv
    assert absent.expected_load_kwh == pytest.approx(19.2)
    base = _plan(absent)
    assert float(base.charge_ac_kwh.sum()) > 0.0
    _same(base, _plan(off))
    _same(base, _plan(off_pv))


def test_on_uses_the_pv_uncovered_load() -> None:
    load = [0.2] * 192
    out = _outlook(load, _series([0.1] * 192), net_load=True)
    assert out.expected_load_kwh == pytest.approx(9.6)
    total = _outlook(load)
    assert out.expected_load_kwh < total.expected_load_kwh
    # The surplus still refers to the total load.
    assert out.expected_surplus_kwh == total.expected_surplus_kwh


def test_on_sums_max_zero_per_quarter_over_the_last_96() -> None:
    load = [5.0] * 96 + [0.3, 0.1] * 48
    pv = [0.0] * 96 + [0.1, 0.4] * 48  # second quarter of each pair: pv > load
    out = _outlook(load, _series(pv), net_load=True)
    assert out.expected_load_kwh == pytest.approx(48 * 0.2)


def test_on_with_zero_pv_equals_off() -> None:
    load = [0.2] * 192
    on = _outlook(load, _series([0.0] * 192), net_load=True)
    assert on == _outlook(load)
    _same(_plan(on), _plan(_outlook(load)))


def test_on_with_pv_above_load_contributes_zero() -> None:
    out = _outlook([0.2] * 192, _series([0.5] * 192), net_load=True)
    assert out.expected_load_kwh == 0.0


@pytest.mark.parametrize("pv_len", [None, 95, 96, 191, 193])
def test_on_without_usable_pv_falls_back_to_total_load(pv_len) -> None:
    load = [0.2] * 192
    pv = None if pv_len is None else _series([0.1] * pv_len)
    out = _outlook(load, pv, net_load=True)
    assert out == _outlook(load)
