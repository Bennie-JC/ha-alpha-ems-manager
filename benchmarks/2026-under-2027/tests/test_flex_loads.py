"""Tests of the EV and boiler flexibility models. Synthetic data and the example
calibration only: no household data, no private path. The clock is never read."""

from __future__ import annotations

import ast
import dataclasses
import json
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "scripts"))

import flex_loads as fl  # noqa: E402
import strategies as st  # noqa: E402

EXAMPLE = _BASE / "config" / "calibration.example.json"
SPEC = fl.load_flex_spec(EXAMPLE)
CAL = st.load_calibration(EXAMPLE)
TZ = SPEC.tz
Q = timedelta(minutes=15)


def grid(first: date, days: int, tz=TZ) -> list[datetime]:
    """Contiguous UTC quarters of ``days`` local days from local midnight."""
    a = datetime(first.year, first.month, first.day, tzinfo=tz).astimezone(UTC)
    nxt = first + timedelta(days=days)
    b = datetime(nxt.year, nxt.month, nxt.day, tzinfo=tz).astimezone(UTC)
    out = []
    while a < b:
        out.append(a)
        a += Q
    return out


def local_hour(ts: datetime) -> float:
    loc = ts.astimezone(TZ)
    return loc.hour + loc.minute / 60


def measured(starts, ev_kwh_per_night=20.0, boiler_day=1.5, leg=None):
    """EV: ev_kwh_per_night spread 20:00-23:00; boiler: boiler_day per day, 08:00-10:00,
    plus one legionella block on the Sunday of each week (the model removes it)."""
    leg = SPEC.boiler.legionella_kwh if leg is None else leg
    ev, bo = [], []
    for ts in starts:
        loc = ts.astimezone(TZ)
        h = local_hour(ts)
        ev.append(ev_kwh_per_night / 12 if 20 <= h < 23 else 0.0)
        b = boiler_day / 8 if 8 <= h < 10 else 0.0
        if loc.weekday() == 6 and 12 <= h < 14:
            b += leg / 8
        bo.append(b)
    return ev, bo


def prices(starts):
    """Cheap night (0.10), expensive evening peak (0.40), else 0.25 EUR/kWh."""
    out = []
    for ts in starts:
        h = local_hour(ts)
        out.append(0.10 if (h >= 23 or h < 5) else 0.40 if 17 <= h < 21 else 0.25)
    return out


WEEK = date(2026, 4, 13)  # Monday, one ISO week


@pytest.fixture(scope="module")
def week():
    starts = grid(WEEK, 7)
    ev, bo = measured(starts)
    prob = fl.build_problem(SPEC, starts, ev, bo, [0.1] * len(starts))
    price = prices(starts)
    return starts, ev, bo, prob, price, fl.solve(prob, price)


def with_spec(**kw):
    ev = dataclasses.replace(SPEC.ev, **kw.pop("ev", {}))
    bo = dataclasses.replace(SPEC.boiler, **kw.pop("boiler", {}))
    return dataclasses.replace(SPEC, ev=ev, boiler=bo, **kw)


# ---------------------------------------------------------------- AC-1


def test_ac1_week_meets_every_ev_and_boiler_constraint(week):
    starts, _ev, _bo, prob, _price, sched = week
    assert sched.total_shortfall_kwh <= fl.TOL_KWH
    assert len(prob.ev_need_kwh) == 7
    for day, need in prob.ev_need_kwh.items():
        got = sum(e for e, d in zip(sched.ev_kwh, prob.ev_day, strict=True) if d == day)
        assert got == pytest.approx(need, abs=fl.TOL_KWH)
    cap = SPEC.boiler.capacity_kwh_th
    assert all(-1e-6 <= e <= cap + 1e-6 for e in sched.tank_th)
    # EV energy only inside the plug-in window, within the power limit
    for e, in_win in zip(sched.ev_kwh, prob.ev_window, strict=True):
        assert in_win or e < 1e-9
        assert e <= SPEC.ev.max_kw * fl.DT_H + 1e-9
    for ts, e in zip(starts, sched.ev_kwh, strict=True):
        h = local_hour(ts)
        assert e < 1e-9 or h >= SPEC.ev.plugin_hour or h < SPEC.ev.end_hour


def test_ac1_equal_start_and_end_state(week):
    *_, sched = week
    assert sched.tank_th[-1] == pytest.approx(sched.tank_start_th, abs=1e-6)
    boiler_el = sum(sched.boiler_kwh) + sum(sched.legionella_kwh)
    _starts, _ev, bo, *_ = week
    assert boiler_el == pytest.approx(sum(bo), abs=fl.TOL_KWH)  # energy conserved


def test_ac1_flexible_schedule_is_cheaper_than_measured_timing(week):
    _s, _e, _b, prob, price, sched = week
    base = fl.measured_cost_eur(prob, price)
    flex_ev = fl.cost_eur(sched.ev_kwh, price)
    flex_bo = fl.cost_eur(sched.boiler_kwh, price) + fl.cost_eur(
        sched.legionella_kwh, price
    )
    assert flex_ev < base["ev_eur"] - 0.5
    assert flex_bo < base["boiler_eur"]
    # the EV avoids the evening peak (17-21 local) entirely
    peak = sum(
        e
        for ts, e in zip(prob.starts, sched.ev_kwh, strict=True)
        if 17 <= local_hour(ts) < 21
    )
    assert peak == pytest.approx(0.0, abs=1e-6)


def test_ac1_ev_shortfall_is_reported_in_kwh():
    spec = with_spec(ev={"max_kw": 1.0})
    starts = grid(WEEK, 3)
    ev, bo = measured(starts, ev_kwh_per_night=30.0)
    prob = fl.build_problem(spec, starts, ev, bo)
    sched = fl.solve(prob, prices(starts))
    # window 18:00-02:30 = 8.5 h at 1 kW; the first day's morning part is cut by the
    # horizon start (only 00:00-02:30 of day -1) and the last day's by the horizon end
    window_kwh = 8.5 * 1.0
    first, last = sorted(prob.ev_need_kwh)[0], sorted(prob.ev_need_kwh)[-1]
    mid = sorted(prob.ev_need_kwh)[1]
    assert sched.ev_shortfall_kwh[mid] == pytest.approx(
        prob.ev_need_kwh[mid] - window_kwh, abs=fl.TOL_KWH
    )
    assert sched.ev_shortfall_kwh[mid] > 20
    assert first in sched.ev_shortfall_kwh and last in sched.ev_shortfall_kwh
    delivered = sum(
        e for e, d in zip(sched.ev_kwh, prob.ev_day, strict=True) if d == mid
    )
    assert delivered + sched.ev_shortfall_kwh[mid] == pytest.approx(
        prob.ev_need_kwh[mid], abs=fl.TOL_KWH
    )


def test_ac1_boiler_comfort_shortfall_is_reported():
    spec = with_spec(boiler={"element_kw": 0.05})  # 3.6 kWh_th per day < the heat draw
    starts = grid(WEEK, 7)
    ev, bo = measured(starts, boiler_day=3.0)
    prob = fl.build_problem(spec, starts, ev, bo)
    sched = fl.solve(prob, prices(starts))
    assert sched.boiler_shortfall_kwh_th > 1.0
    assert all(e >= -1e-9 for e in sched.tank_th)


def test_ac1_grid_headroom_is_shared_and_shortfall_reported():
    starts = grid(WEEK, 3)
    ev, bo = measured(starts, ev_kwh_per_night=30.0)
    # the house itself uses the whole grid limit in the evenings: no room
    base = [
        SPEC.grid_limit_kw * fl.DT_H if 18 <= local_hour(s) < 24 else 0.0
        for s in starts
    ]
    prob = fl.build_problem(SPEC, starts, ev, bo, base)
    sched = fl.solve(prob, prices(starts))
    for t, b in enumerate(base):
        grid_kwh = sched.ev_kwh[t] + sched.boiler_kwh[t] + sched.legionella_kwh[t]
        assert b + grid_kwh <= SPEC.grid_limit_kw * fl.DT_H + 1e-6
    # EV can only charge 00:00-02:30 (2.5 h at 7.4 kW = 18.5 kWh) < the 30 kWh need
    mid = sorted(prob.ev_need_kwh)[1]
    assert sched.ev_shortfall_kwh[mid] == pytest.approx(30.0 - 18.5, abs=fl.TOL_KWH)


def test_dst_day_has_92_quarters_and_solves_with_equal_state():
    starts = grid(date(2026, 3, 28), 3)  # 29 March: 23 h
    assert len(starts) == 96 + 92 + 96
    ev, bo = measured(starts)
    prob = fl.build_problem(SPEC, starts, ev, bo)
    sched = fl.solve(prob, prices(starts))
    assert sched.tank_th[-1] == pytest.approx(sched.tank_start_th, abs=1e-6)
    assert sched.boiler_shortfall_kwh_th <= fl.TOL_KWH


def test_ev_need_edge_cases():
    starts = grid(WEEK, 3)
    ev = [0.0] * len(starts)
    ev[10] = 0.2  # below min_session_kwh: sensor noise, not a session
    for i in range(len(starts)):
        if 22 <= i % 96 / 4 < 23 and 96 <= i < 192:
            ev[i] = 100.0 / 4  # 100 kWh on day 2: above 0.8 x battery
    ev[96 + 60] = 1.0  # 15:00 local: outside the plug-in window
    bo = [0.0] * len(starts)
    prob = fl.build_problem(SPEC, starts, ev, bo)
    assert list(prob.ev_need_kwh.values()) == [pytest.approx(SPEC.ev.max_session_kwh)]
    assert prob.ev_clipped_kwh == pytest.approx(101.0 - SPEC.ev.max_session_kwh)
    # the 15:00 kWh and the 0.2 kWh noise quarter (02:30 = window end) are outside
    assert prob.ev_outside_window_kwh == pytest.approx(1.2)


def test_non_contiguous_grid_is_refused():
    starts = grid(WEEK, 1)
    del starts[5]
    with pytest.raises(ValueError, match="contiguous"):
        fl.build_problem(SPEC, starts, [0.0] * len(starts), [0.0] * len(starts))


def test_blocked_quarters_get_no_flex_load_unless_price_is_negative():
    starts = grid(WEEK, 3)
    ev, bo = measured(starts)
    prob = fl.build_problem(SPEC, starts, ev, bo)
    price = prices(starts)
    cheap = [t for t, p in enumerate(price) if p == 0.10]
    blocked = [False] * len(starts)
    for t in cheap:
        blocked[t] = True
    s1 = fl.solve(prob, price)
    assert any(s1.ev_kwh[t] > 0 for t in cheap)
    s2 = fl.solve(prob, price, blocked)
    assert all(
        s2.ev_kwh[t] + s2.boiler_kwh[t] + s2.legionella_kwh[t] < 1e-9 for t in cheap
    )
    # a negative all-in price lifts the block (net cheaper)
    neg = [-0.05 if p == 0.10 else p for p in price]
    s3 = fl.solve(prob, neg, blocked)
    assert any(s3.ev_kwh[t] > 0 for t in cheap)
    assert fl.may_overlap_grid_charge(-0.01) and not fl.may_overlap_grid_charge(0.0)


# ---------------------------------------------------------------- AC-2


def test_ac2_legionella_counted_exactly_once_per_week():
    starts = grid(date(2026, 4, 13), 21)  # three whole ISO weeks
    ev, bo = measured(starts)
    prob = fl.build_problem(SPEC, starts, ev, bo)
    sched = fl.solve(prob, prices(starts))
    assert len(sched.legionella_by_week) == 3
    for kwh in sched.legionella_by_week.values():
        assert kwh == pytest.approx(SPEC.boiler.legionella_kwh, abs=fl.TOL_KWH)
    assert sum(sched.legionella_kwh) == pytest.approx(
        3 * SPEC.boiler.legionella_kwh, abs=fl.TOL_KWH
    )
    assert sum(sched.legionella_shortfall_kwh.values()) <= fl.TOL_KWH


def test_ac2_week_spanning_two_months_is_counted_in_one_month_only():
    # week 27 Apr - 3 May 2026 has its Thursday (30 Apr) in April
    apr = grid(date(2026, 4, 1), 30)
    may = grid(date(2026, 5, 1), 31)
    keys = []
    for starts in (apr, may):
        ev, bo = measured(starts)
        prob = fl.build_problem(SPEC, starts, ev, bo)
        sched = fl.solve(prob, prices(starts))
        keys.append(set(sched.legionella_by_week))
        for kwh in sched.legionella_by_week.values():
            assert kwh == pytest.approx(SPEC.boiler.legionella_kwh, abs=fl.TOL_KWH)
    assert keys[0].isdisjoint(keys[1])
    assert (2026, 18) in keys[0] and (2026, 18) not in keys[1]
    # every ISO week touching April or May is owned by exactly one month
    all_weeks = {fl.week_key(s.astimezone(TZ)) for s in apr + may}
    assert keys[0] | keys[1] == all_weeks


def test_ac2_legionella_not_scheduled_outside_its_owned_week():
    starts = grid(date(2026, 4, 1), 30)
    ev, bo = measured(starts)
    prob = fl.build_problem(SPEC, starts, ev, bo)
    sched = fl.solve(prob, prices(starts))
    owned = {i for idx in prob.weeks.values() for i in idx}
    assert all(
        sched.legionella_kwh[t] < 1e-9 for t in range(len(starts)) if t not in owned
    )


def test_ac2_measured_legionella_is_not_double_counted_in_daily_heat():
    starts = grid(WEEK, 7)
    ev, bo = measured(starts)
    prob = fl.build_problem(SPEC, starts, ev, bo)
    bd = SPEC.boiler
    heat_el = sum(bo) - bd.legionella_kwh  # the week's one legionella block is removed
    expected = heat_el * bd.cop - bd.standing_loss_kw * 24 * 7
    assert sum(prob.boiler_draw_th) == pytest.approx(expected, rel=1e-6)


# ---------------------------------------------------------------- AC-3


def test_ac3_battery_is_never_used_below_the_reserve():
    r, ed = CAL.reserve_kwh, CAL.eff_discharge
    assert fl.battery_available_to_flex_kwh(r, r, ed) == 0.0
    assert fl.battery_available_to_flex_kwh(CAL.floor_kwh, r, ed) == 0.0
    assert fl.battery_available_to_flex_kwh(r + 1.0, r, ed) == pytest.approx(ed)
    assert CAL.floor_kwh <= r  # the reserve keeps the hard floor as well


def test_ac3_schedule_uses_no_battery_and_writes_no_register(week):
    *_, sched = week
    assert sched.battery_discharge_kwh == 0.0
    assert sched.register_writes == ()
    with pytest.raises(AssertionError):
        dataclasses.replace(sched, battery_discharge_kwh=0.1)
    with pytest.raises(AssertionError):
        dataclasses.replace(sched, register_writes=(("0x0850", 1),))


def test_ac3_module_has_no_device_access():
    tree = ast.parse((_BASE / "scripts" / "flex_loads.py").read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    bad = [
        n
        for n in names
        if any(
            w in n.lower() for w in ("modbus", "socket", "requests", "homeassistant")
        )
        or (n.lower().startswith("write") and n != "write_text")
    ]
    assert bad == []
    assert not [n for n in names if n.startswith("custom_components")]


# ---------------------------------------------------------------- AC-4 and config


def test_ac4_example_calibration_is_generic_and_flex_section_loads():
    raw = json.loads(EXAMPLE.read_text())
    assert set(raw["flex"]) == {"ev", "boiler"}
    assert EXAMPLE.name.endswith(".example.json")
    assert SPEC.ev.battery_kwh == 60.0 and SPEC.boiler.tank_litres == 150.0
    # the strategy runner still reads the same file (extra section is ignored)
    assert st.load_calibration(EXAMPLE).capacity_kwh == 10.0


def test_spec_validation_and_missing_section(tmp_path):
    with pytest.raises(ValueError, match="plugin_hour"):
        dataclasses.replace(SPEC.ev, plugin_hour=9.0)
    with pytest.raises(ValueError, match="t_min"):
        dataclasses.replace(SPEC.boiler, t_min_c=70.0)
    p = tmp_path / "cal.json"
    p.write_text(json.dumps({"grid_limit_kw": 14.0}))
    with pytest.raises(ValueError, match="no 'flex'"):
        fl.load_flex_spec(p)


def test_stop_time_is_the_binding_window_end():
    ev = dataclasses.replace(SPEC.ev, stop_hour=2.5, departure_hour=7.5)
    assert ev.end_hour == 2.5
    assert dataclasses.replace(ev, departure_hour=1.0).end_hour == 1.0


def test_ac2_week_without_measured_boiler_energy_has_no_cycle():
    starts = grid(date(2026, 4, 13), 14)
    ev, bo = measured(starts)
    half = len(starts) // 2
    bo = [0.0] * half + bo[half:]  # sensor absent in the first week
    prob = fl.build_problem(SPEC, starts, ev, bo)
    sched = fl.solve(prob, prices(starts))
    assert set(sched.legionella_by_week) == {(2026, 17)}
    assert sum(sched.legionella_kwh) == pytest.approx(
        SPEC.boiler.legionella_kwh, abs=fl.TOL_KWH
    )
