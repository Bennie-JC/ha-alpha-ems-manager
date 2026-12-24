"""Attaching measured connection windows to charge sessions."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.ev.connection import ConnectionWindow
from custom_components.alpha_ems_manager.ems.ev.sessions import (
    ChargeSession,
    attach_windows,
)

T0 = datetime(2026, 1, 7, 18, 0)


def _m(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _run(start_min: int, length_min: int, charging: float | None = None, legacy=False):
    start = _m(start_min)
    return ChargeSession(
        start,
        start.weekday(),
        start.hour,
        5.0,
        7.0,
        "winter",
        run_end=None if legacy else _m(start_min + length_min),
        charging_min=None if legacy else (length_min if charging is None else charging),
    )


WIN = ConnectionWindow(_m(-30), _m(300))


def test_run_inside_closed_window_is_not_clipped() -> None:
    (out,) = attach_windows([_run(0, 60)], [WIN])
    assert (out.plug_in, out.unplug) == (_m(-30), _m(300))
    assert out.available_min == 330
    assert out.charging_min == 60


def test_run_past_unplug_is_clipped() -> None:
    (out,) = attach_windows([_run(240, 120)], [WIN])
    assert out.charging_min == 60
    assert out.charging_min <= out.available_min


def test_two_runs_share_window_with_own_minutes() -> None:
    a, b = attach_windows([_run(0, 30), _run(60, 90)], [WIN])
    assert (a.plug_in, a.unplug) == (b.plug_in, b.unplug)
    assert (a.charging_min, b.charging_min) == (30, 90)


def test_edges_are_inclusive() -> None:
    first, last, before = attach_windows(
        [_run(-30, 15), _run(300, 15), _run(-31, 15)], [WIN]
    )
    assert first.plug_in == _m(-30)
    assert last.plug_in == _m(-30) and last.charging_min == 0
    assert before.plug_in is None


def test_unknown_windows_leave_fields_unknown() -> None:
    run = _run(0, 60)
    (none,) = attach_windows([run], [])
    assert none == run
    (unknown_plug,) = attach_windows([run], [ConnectionWindow(None, _m(300))])
    assert unknown_plug == run
    (opened,) = attach_windows([run], [], open_window=ConnectionWindow(_m(-30), None))
    assert opened.plug_in == _m(-30)
    assert opened.unplug is None and opened.available_min is None
    assert opened.charging_min == 60
    (before_open,) = attach_windows(
        [run], [], open_window=ConnectionWindow(_m(10), None)
    )
    assert before_open == run


def test_incomplete_window_keeps_available_unknown() -> None:
    (out,) = attach_windows([_run(0, 60)], [ConnectionWindow(_m(-30), _m(300), True)])
    assert out.unplug == _m(300)
    assert out.available_min is None


def test_legacy_run_keeps_charging_min_none() -> None:
    (out,) = attach_windows([_run(0, 60, legacy=True)], [WIN])
    assert out.available_min == 330
    assert out.charging_min is None


def test_soc_only_from_supplied_points() -> None:
    run = _run(0, 60)
    (none,) = attach_windows([run], [WIN])
    assert none.soc_plug_in is None and none.soc_unplug is None
    points = [(_m(200), 70.0), (_m(-10), 30.0), (_m(100), 50.0), (_m(400), 99.0)]
    (out,) = attach_windows([run], [WIN], points)
    assert out.soc_plug_in == 30.0
    assert out.soc_unplug == 70.0
    (nowin,) = attach_windows([_run(-100, 10)], [WIN], points)
    assert nowin.soc_plug_in is None


def test_inputs_are_not_mutated() -> None:
    run = _run(0, 60)
    sessions = [run]
    (out,) = attach_windows(sessions, [WIN])
    assert out is not run
    assert sessions == [run] and run.plug_in is None and run.available_min is None
    assert out.kwh == pytest.approx(5.0)


def test_attach_plan_snapshots_matches_plug_in_and_consumes_key() -> None:
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.ev.sessions import (
        ChargeSession,
        attach_plan_snapshots,
    )

    plug = datetime(2026, 6, 2, 10, 0)
    base = ChargeSession(plug, 0, 0, 1.0, 1.0, "w")
    plain = replace(base, plug_in=plug)
    planned = replace(
        base, start=plug + timedelta(days=1), plug_in=plug, plan={"kwh": 1}
    )
    other = replace(
        base, start=plug + timedelta(days=2), plug_in=plug + timedelta(days=2)
    )
    snaps = {plug.isoformat(): {"kwh": 9.0}, "2000-01-01T00:00:00": {"kwh": 2.0}}
    out, rest = attach_plan_snapshots([plain, other], snaps)
    assert out[0].plan == {"kwh": 9.0} and out[1].plan is None
    assert rest == {"2000-01-01T00:00:00": {"kwh": 2.0}}
    out, rest = attach_plan_snapshots([planned], snaps)
    assert out[0].plan == {"kwh": 1}
    assert plug.isoformat() not in rest
