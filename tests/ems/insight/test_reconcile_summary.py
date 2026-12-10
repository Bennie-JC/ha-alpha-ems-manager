"""Tests for the weekly reconciliation rollup and wear check (invented values)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

from custom_components.alpha_ems_manager.ems.insight.ledger import LedgerSample
from custom_components.alpha_ems_manager.ems.insight.reconcile_money import MoneyReport
from custom_components.alpha_ems_manager.ems.insight.reconcile_summary import (
    WearReport,
    WeekReconciliation,
    check_wear,
    reconciliation_as_dict,
    summarise_week,
)

T0 = datetime(2026, 3, 2, 10, 0, tzinfo=UTC)
D0 = date(2026, 3, 2)


def _s(dis=1.0, mea=1.0, day=0):
    return LedgerSample(
        source="lp",
        slot_start=T0 + timedelta(days=day),
        net_eur=0.0,
        import_kwh=0.0,
        export_kwh=0.0,
        charge_kwh=0.0,
        discharge_kwh=dis,
        measured_discharge_kwh=mea,
    )


def _m(day, ok=True):
    return MoneyReport(
        day=day,
        measured_eur=1.0,
        ledger_eur=1.0,
        delta=0.0,
        ok=ok,
        usable=1,
        unmeasured=0,
        unpriced=0,
    )


def _w(day, ok=True):
    return WearReport(day, 1.0, 1.0, ok)


def _week(n=7):
    return [D0 + timedelta(days=i) for i in range(n)]


def test_wear_mismatch_reported():
    (r,) = check_wear([_s(10.0, 12.0)], wear_eur_per_dc_kwh=0.05, eta_discharge=0.8)
    assert r.day == D0
    assert r.ledger_wear_eur == 0.625
    assert r.measured_wear_eur == 0.75
    assert not r.ok


def test_wear_within_rounding_ok():
    (r,) = check_wear([_s(10.0, 10.05)], wear_eur_per_dc_kwh=0.05, eta_discharge=1.0)
    assert r.ok


def test_none_measured_discharge_skipped():
    samples = [_s(10.0, 10.0), _s(50.0, None)]
    (r,) = check_wear(samples, wear_eur_per_dc_kwh=0.05, eta_discharge=1.0)
    assert r.ledger_wear_eur == r.measured_wear_eur == 0.5
    assert r.ok
    assert (
        check_wear([_s(5.0, None)], wear_eur_per_dc_kwh=0.05, eta_discharge=1.0) == []
    )


def test_week_with_one_failing_day():
    days = _week()
    money = [_m(d, ok=d != days[3]) for d in days]
    out = summarise_week(money, [_w(d) for d in days])
    assert out == WeekReconciliation("failing", (days[3],), 7)


def test_all_ok_week():
    days = _week()
    out = summarise_week(
        [_m(d) for d in days], [_w(d) for d in days], dict.fromkeys(days, True)
    )
    assert out == WeekReconciliation("ok", (), 7)


def test_wear_failure_fails_the_day():
    out = summarise_week([_m(D0)], [_w(D0, ok=False)])
    assert out.status == "failing" and out.failing_days == (D0,)


def test_balance_flag_fails_the_day():
    out = summarise_week([_m(D0)], [_w(D0)], {D0: False})
    assert out.status == "failing" and out.failing_days == (D0,)


def test_empty_is_no_data_not_ok():
    out = summarise_week([], [])
    assert out == WeekReconciliation("no_data", (), 0)
    assert reconciliation_as_dict(out)["reconciliation_ok"] is False


def test_as_dict_is_json_and_none_safe():
    assert reconciliation_as_dict(None) is None
    d = reconciliation_as_dict(WeekReconciliation("failing", (D0,), 7))
    assert d == {
        "reconciliation_ok": False,
        "status": "failing",
        "failing_days": ["2026-03-02"],
        "days": 7,
    }
    json.dumps(d)
