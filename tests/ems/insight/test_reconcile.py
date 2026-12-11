"""Tests for the per-quarter energy-balance reconciliation."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.insight import reconcile as mod
from custom_components.alpha_ems_manager.ems.insight.reconcile import (
    QuarterFlows,
    reconcile_balance,
)

AMS = ZoneInfo("Europe/Amsterdam")
T0 = datetime(2027, 6, 1, 12, 0, tzinfo=AMS)


def q(start=T0, **kw):
    base = {
        "grid_import_kwh": 0.30,
        "grid_export_kwh": 0.10,
        "pv_kwh": 0.50,
        "battery_discharge_kwh": 0.20,
        "battery_charge_kwh": 0.40,
        "load_kwh": 0.35,
        "ev_kwh": 0.10,
        "boiler_kwh": 0.05,
        "airco_kwh": 0.0,
    }
    base.update(kw)
    return QuarterFlows(start=start, **base)


def big(**kw):
    base = {
        "grid_import_kwh": 0.5,
        "grid_export_kwh": 0.9,
        "pv_kwh": 2.0,
        "battery_discharge_kwh": 0.0,
        "battery_charge_kwh": 0.5,
        "load_kwh": 1.0,
        "ev_kwh": 0.1,
        "boiler_kwh": 0.0,
        "airco_kwh": 0.0,
    }
    base.update(kw)
    return q(**base)


def day(quarters, tz=AMS, index=0):
    return reconcile_balance(quarters, tz).days[index]


def test_closing_quarter_passes():
    d = day([q()])
    assert d.flagged_quarters == ()
    assert d.signed_residual_kwh == pytest.approx(0.0)
    assert d.status == "ok"


def test_absolute_tolerance_branch():
    assert day([q(load_kwh=0.45)]).flagged_quarters == (T0,)
    assert day([q(load_kwh=0.36)]).flagged_quarters == ()


def test_relative_tolerance_branch():
    assert day([big(load_kwh=1.05)]).flagged_quarters == ()
    assert day([big(load_kwh=1.07)]).flagged_quarters == (T0,)


def test_residual_sign_convention():
    assert day([q(load_kwh=0.25)]).signed_residual_kwh == pytest.approx(0.10)
    assert day([q(load_kwh=0.45)]).signed_residual_kwh == pytest.approx(-0.10)


@pytest.mark.parametrize("bad", [None, float("nan"), -0.1, float("inf")])
def test_unknown_quarters_are_neither_pass_nor_fail(bad):
    t1 = T0 + timedelta(minutes=15)
    d = day([q(), q(start=t1, load_kwh=bad)])
    assert d.quarters_known == 1
    assert d.quarters_unknown == 1
    assert d.flagged_quarters == ()
    assert d.deviation_fraction == pytest.approx(0.0)


def _day_quarters(residual):
    return [
        QuarterFlows(
            T0 + timedelta(minutes=15 * i),
            25.0,
            0.0,
            0.0,
            0.0,
            0.0,
            25.0 - residual,
            0.0,
            0.0,
            0.0,
        )
        for i in range(4)
    ]


def test_one_percent_rule_denominator_and_inclusive_boundary():
    ok = day(_day_quarters(0.25))
    assert ok.deviation_fraction == pytest.approx(0.01)
    assert ok.status == "ok"
    assert day(_day_quarters(0.3125)).status == "deviation"


def test_day_without_known_quarters_and_zero_supply():
    assert day([q(load_kwh=None)]).status == "unknown"
    zero = QuarterFlows(T0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    d = day([zero])
    assert d.deviation_fraction == 0.0
    assert d.status == "ok"


def test_dst_days_expected_quarters():
    spring = datetime(2027, 3, 28, 12, tzinfo=AMS)
    fall = datetime(2027, 10, 31, 12, tzinfo=AMS)
    normal = datetime(2027, 6, 1, 12, tzinfo=AMS)
    r = reconcile_balance([q(spring), q(fall), q(normal)], AMS)
    assert [d.quarters_expected for d in r.days] == [92, 96, 100]
    assert r.days[0].quarters_missing == 91
    assert r.days[1].quarters_seen == 1


def test_local_day_grouping():
    late = datetime(2027, 6, 1, 22, 30, tzinfo=UTC)  # 00:30 local on 2 June
    early = datetime(2027, 6, 1, 21, 30, tzinfo=UTC)  # 23:30 local on 1 June
    r = reconcile_balance([q(late), q(early)], AMS)
    assert [str(d.date) for d in r.days] == ["2027-06-01", "2027-06-02"]


def test_duplicate_start_raises():
    with pytest.raises(ValueError, match="duplicate"):
        reconcile_balance([q(), q()], AMS)


def test_reconcile_module_is_pure():
    tree = ast.parse(Path(mod.__file__).read_text())
    names = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            names.append(n.module or "")
    for name in names:
        assert not name.startswith("homeassistant")
        assert not name.startswith("custom_components")
        assert "energy_balance" not in name
