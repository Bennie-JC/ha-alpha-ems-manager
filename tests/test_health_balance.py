"""The energy-balance health check is fed from the last closed day."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import patch

from custom_components.alpha_ems_manager.ems.health import (
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    HealthInputs,
)
from custom_components.alpha_ems_manager.ems.health.checks_inputs import (
    BALANCE_KEY,
    EnergyBalanceCheck,
)
from custom_components.alpha_ems_manager.ems_runtime import health_collect
from custom_components.alpha_ems_manager.ems_runtime.health_collect import (
    balance_snapshot,
    build_registry,
)
from custom_components.alpha_ems_manager.storage import DayRecord

TODAY = date(2026, 12, 13)
N = 96


def _rec(day, measured=0.5, ev=0.1, expected=True, n=N):
    return DayRecord(
        day=day,
        tz_key="UTC",
        interval_count=n,
        measured=[measured] * n,
        ev=[ev] * n,
        ev_expected=[expected] * n,
    )


def _store(*recs):
    return SimpleNamespace(days={r.day: r for r in recs})


def _check(snap):
    return EnergyBalanceCheck().run(
        HealthInputs(now=datetime(2026, 12, 13, tzinfo=UTC), values={BALANCE_KEY: snap})
    )


def test_ev_below_total_is_ok():
    snap = balance_snapshot(_store(_rec(date(2026, 12, 12))), TODAY)
    (r,) = _check(snap)
    assert r.severity == SEVERITY_OK
    assert r.fix_key == "health.balance_ok"


def test_ev_above_total_is_a_problem_with_residual():
    rec = _rec(date(2026, 12, 12))
    rec.ev[10] = 0.9
    (r,) = _check(balance_snapshot(_store(rec), TODAY))
    assert r.severity == SEVERITY_PROBLEM
    assert r.fix_key == "health.balance_open"
    assert r.params["residual_kwh"] == 0.4


def test_ev_component_follows_ev_expected():
    off = balance_snapshot(_store(_rec(date(2026, 12, 12), expected=False)), TODAY)
    assert off.components == {}
    rec = _rec(date(2026, 12, 12), expected=False)
    rec.ev_expected[5] = True
    assert "ev" in balance_snapshot(_store(rec), TODAY).components


def test_no_closed_day_or_empty_measured_gives_none():
    assert balance_snapshot(_store(), TODAY) is None
    assert balance_snapshot(SimpleNamespace(days={}), TODAY) is None
    assert balance_snapshot(_store(_rec(TODAY)), TODAY) is None
    empty = _rec(date(2026, 12, 12))
    empty.measured = []
    assert balance_snapshot(_store(empty), TODAY) is None
    assert _check_none(None) == []


def _check_none(_):
    return EnergyBalanceCheck().run(
        HealthInputs(now=datetime(2026, 12, 13, tzinfo=UTC), values={})
    )


def test_wrong_length_gives_none():
    rec = _rec(date(2026, 12, 12))
    rec.measured = rec.measured[:10]
    assert balance_snapshot(_store(rec), TODAY) is None


def test_latest_closed_day_wins_and_today_is_skipped():
    old = _rec(date(2026, 12, 10), measured=0.5)
    new = _rec(date(2026, 12, 12), measured=0.7)
    snap = balance_snapshot(_store(old, new, _rec(TODAY, measured=0.9)), TODAY)
    assert snap.total[0] == 0.7


def test_registry_has_the_check():
    ids = {c.check_id for checks in build_registry().values() for c in checks}
    assert "energy_balance" in ids


def test_collect_inputs_feeds_balance_key():
    now = datetime(2026, 12, 13, 12, tzinfo=UTC)
    coord = SimpleNamespace(
        store=_store(_rec(date(2026, 12, 12))),
        config={},
        control_report=None,
    )
    with (
        patch.object(health_collect.dt_util, "utcnow", return_value=now),
        patch.object(health_collect, "_sensor_snapshots", return_value=()),
        patch.object(health_collect, "safety_snapshot", side_effect=ValueError),
    ):
        inputs = health_collect.collect_inputs(coord)
    assert isinstance(inputs.values[BALANCE_KEY].total, tuple)
    coord.store = _store(_rec(TODAY))
    with (
        patch.object(health_collect.dt_util, "utcnow", return_value=now),
        patch.object(health_collect, "_sensor_snapshots", return_value=()),
        patch.object(health_collect, "safety_snapshot", side_effect=ValueError),
    ):
        assert BALANCE_KEY not in health_collect.collect_inputs(coord).values
