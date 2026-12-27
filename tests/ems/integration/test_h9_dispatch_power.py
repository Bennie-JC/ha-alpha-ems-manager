"""H9 proof: export and charge quarters are delivered per the energy balance.

Drives the real ``admit_quarter``, ``AlphaEmsCoordinator._quarter_progress``,
``decide_export`` / ``decide_charge`` and ``lp_export_target`` /
``lp_target_classified`` (invented data only). The carried quarter is turned into
``QuarterProgress`` by the helper execution uses, never by hand-made numbers.

Covers AC-2 (export balance (a)-(f)), AC-3 (charge balance) and AC-4 (gap).
The same-start replan (#4493) and seamless boundary (#4500) proofs need those
fixes on the line and are not part of this file yet.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    DISPATCH_LIMIT_GRID_LIMIT,
    DISPATCH_LIMIT_INVERTER_AC,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.dispatch import (
    ChargeLimits,
    decide_charge,
    decide_export,
    net_grid_kw,
)
from custom_components.alpha_ems_manager.ems.execution.translate import RowSpec
from custom_components.alpha_ems_manager.execution import (
    QuarterRow,
    admit_quarter,
)

START = datetime(2030, 1, 10, 12, 0, tzinfo=UTC)
TICK_S = 60
HOURS = 0.25
AC_MAX = 10.0


def _carried(intent: str, *, battery: float, grid: float):
    row = QuarterRow(
        start=START,
        end=START + timedelta(minutes=15),
        battery_kwh=battery,
        grid_authorised_kwh=grid if intent == EXECUTION_INTENT_GRID_CHARGE else 0.0,
        grid_export_target_kwh=grid if intent == EXECUTION_INTENT_NET_EXPORT else 0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.4,
    )
    return admit_quarter(
        row,
        intent=intent,
        run_id="run-h9",
        plan_id="plan-h9",
        revision=1,
        now=START,
        frozen_remaining_kwh=None,
    )


@dataclass
class Delivered:
    first_applied_kw: float
    first_net_kw: float
    first_limit: str | None
    grid_kwh: float
    battery_kwh: float


def _play_quarter(
    quarter,
    *,
    house: float,
    pv: float,
    grid_limit: float | None = None,
    ac_max: float | None = AC_MAX,
) -> Delivered:
    """Run one full quarter in 60 s ticks through the real progress helper."""
    state = SimpleNamespace(
        _quarter=quarter,
        _quarter_grid_export_kwh=0.0,
        _quarter_grid_import_kwh=0.0,
        _quarter_objective_kwh=0.0,
        _retainable_kwh=lambda _q: None,
    )
    export = quarter.intent == EXECUTION_INTENT_NET_EXPORT
    first = None
    grid_total = battery_total = 0.0
    last_applied = None
    now = START
    while now < quarter.quarter_end:
        progress = AlphaEmsCoordinator._quarter_progress(state, now)
        assert progress is not None
        if export:
            d = decide_export(
                progress=progress,
                house_load_kw=house,
                pv_kw=pv,
                max_discharge_kw=AC_MAX,
                reserve_headroom_kwh=None,
                grid_export_limit_kw=grid_limit,
                inverter_ac_max_kw=ac_max,
                last_applied_kw=last_applied,
            )
        else:
            d = decide_charge(
                progress=progress,
                house_load_kw=house,
                pv_kw=pv,
                limits=ChargeLimits(),
                last_applied_kw=last_applied,
            )
        net = net_grid_kw(
            house_load_kw=house,
            pv_kw=pv,
            battery_kw=d.applied_kw,
            ac_max_kw=ac_max,
        )
        if first is None:
            first = (d.applied_kw, net, getattr(d, "limited_by", None))
        last_applied = d.applied_kw
        dt = TICK_S / 3600.0
        battery_total += abs(d.applied_kw) * dt
        grid_total += abs(net) * dt
        state._quarter_objective_kwh += abs(d.applied_kw) * dt
        if export:
            state._quarter_grid_export_kwh += max(0.0, -net) * dt
        else:
            state._quarter_grid_import_kwh += max(0.0, net) * dt
        now += timedelta(seconds=TICK_S)
    assert first is not None
    return Delivered(first[0], first[1], first[2], grid_total, battery_total)


# --- AC-2: export balance, cases (a)-(f), each in a full carried quarter -------


def test_a_net_export_target_sets_the_setpoint_from_the_balance() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=1.45, grid=1.2)
    out = _play_quarter(q, house=1.0, pv=0.0)
    assert out.first_applied_kw == pytest.approx(5.8, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-4.8, abs=1e-3)
    assert out.grid_kwh == pytest.approx(1.2, abs=0.1)
    assert out.battery_kwh == pytest.approx(1.45, abs=0.1)
    assert out.first_applied_kw * HOURS == pytest.approx(1.45, abs=1e-3)


def test_b_optimum_above_the_ac_limit_nets_minus_nine_kw() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=2.5, grid=2.25)
    out = _play_quarter(q, house=1.0, pv=3.0)
    assert out.first_limit == DISPATCH_LIMIT_INVERTER_AC
    assert out.first_applied_kw == pytest.approx(7.0, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-9.0, abs=1e-3)
    assert out.grid_kwh == pytest.approx(9.0 * HOURS, abs=0.1)


def test_c_house_two_kw_dispatches_ten_and_nets_minus_eight() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=2.5, grid=2.0)
    out = _play_quarter(q, house=2.0, pv=0.0)
    assert out.first_applied_kw == pytest.approx(10.0, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-8.0, abs=1e-3)
    assert out.grid_kwh == pytest.approx(8.0 * HOURS, abs=0.1)


def test_d_binding_grid_limit_lowers_the_dispatch() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=2.5, grid=0.75)
    out = _play_quarter(q, house=1.0, pv=0.5, grid_limit=3.0)
    assert out.first_limit == DISPATCH_LIMIT_GRID_LIMIT
    assert out.first_applied_kw == pytest.approx(3.0 + 1.0 - 0.5, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-3.0, abs=1e-3)
    assert out.grid_kwh == pytest.approx(3.0 * HOURS, abs=0.1)


@pytest.mark.parametrize(
    ("house", "pv", "battery", "grid"),
    [(1.0, 0.0, 1.45, 1.2), (1.0, 3.0, 2.5, 2.25), (2.0, 0.5, 0.75, 0.5)],
)
def test_e_battery_plus_pv_minus_house_equals_net(house, pv, battery, grid) -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=battery, grid=grid)
    out = _play_quarter(q, house=house, pv=pv)
    # Sign convention: net < 0 is export, so net = house - pv - battery.
    assert out.first_net_kw == pytest.approx(
        house - pv - out.first_applied_kw, abs=1e-3
    )


def test_f_without_an_export_limit_house_1_3_nets_minus_8_7_kw() -> None:
    q = _carried(EXECUTION_INTENT_NET_EXPORT, battery=2.5, grid=2.175)
    out = _play_quarter(q, house=1.3, pv=0.0, grid_limit=None)
    assert out.first_applied_kw == pytest.approx(10.0, abs=1e-6)
    assert out.first_net_kw == pytest.approx(-8.7, abs=1e-3)
    assert out.grid_kwh == pytest.approx(8.7 * HOURS, abs=0.1)


# --- AC-3: a replanned charge quarter is delivered per the balance --------------


def test_charge_quarter_is_delivered_per_the_balance() -> None:
    # The replanned row (1.0 kWh into the battery, 2.0 kWh import ceiling).
    q = _carried(EXECUTION_INTENT_GRID_CHARGE, battery=1.0, grid=2.0)
    out = _play_quarter(q, house=1.0, pv=0.5)
    charge_kw = abs(out.first_applied_kw)
    # grid = battery charge + house - PV
    assert out.first_net_kw == pytest.approx(charge_kw + 1.0 - 0.5, abs=1e-3)
    # The decision loop may finish a few percent short of the row (one tick).
    assert out.battery_kwh == pytest.approx(1.0, abs=0.2)
    assert out.grid_kwh == pytest.approx(
        out.battery_kwh + (1.0 - 0.5) * HOURS, abs=0.05
    )


# --- AC-4: the executable window stops at the first gap -------------------------

GAP = timedelta(days=1)


def _row(offset: int, action: str, kwh: float = 0.5) -> RowSpec:
    start = START + timedelta(minutes=15 * offset)
    return RowSpec(
        start=start,
        end=start + timedelta(minutes=15),
        action=action,
        battery_kwh=kwh,
        grid_authorised_kwh=kwh if action == "charge" else 0.0,
        grid_export_target_kwh=kwh if action == "export" else 0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.4,
    )


def _rows(action: str, first: int, count: int = 4) -> list[RowSpec]:
    return [_row(first + i, action) for i in range(count)]


def _starts(target) -> list[datetime]:
    return [datetime.fromisoformat(r["start"]) for r in target["quarter_schedule"]]


def test_export_window_ends_at_the_gap() -> None:
    rows = _rows("export", 0) + _rows("export", 96)  # one day later
    t = ems_runner.lp_export_target(rows, START, 0.0)
    end = START + timedelta(hours=1)
    assert datetime.fromisoformat(t["window_end"]) == end
    assert datetime.fromisoformat(t["campaign_end"]) == end
    assert len(_starts(t)) == 4
    assert all(s < end for s in _starts(t))
    assert not any(s >= START + GAP for s in _starts(t))


def test_charge_window_ends_at_the_gap() -> None:
    rows = _rows("charge", 0) + _rows("charge", 96)
    t, _klass = ems_runner.lp_target_classified(rows, START, 0.0)
    assert t is not None
    end = START + timedelta(hours=1)
    assert datetime.fromisoformat(t["window_end"]) == end
    assert all(s < end for s in _starts(t))
    assert not any(s >= START + GAP for s in _starts(t))
