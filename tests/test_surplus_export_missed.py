"""Surplus-export missed value: pure module and the finance-day helper."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coord
from custom_components.alpha_ems_manager.ems.insight import (
    day_history,
    surplus_export_missed,
)
from custom_components.alpha_ems_manager.ems.insight.surplus_export_missed import (
    settle_surplus_export,
)
from custom_components.alpha_ems_manager.storage import utc_midnight

N = 96
KW = {"boiler_max_kw": 2.0, "ev_min_current_a": 6.0, "ev_phases": 1}


def _flat(value, n=N):
    return [value] * n


def _settle(export, planned=None, measured=None, ev=None, conn=None, n=N, **kw):
    args = {**KW, **kw}
    return settle_surplus_export(
        export,
        planned if planned is not None else _flat(0.0, n),
        measured if measured is not None else _flat(0.0, n),
        ev if ev is not None else _flat(0.0, n),
        conn if conn is not None else _flat(None, n),
        _flat(0.30, n),
        _flat(0.05, n),
        n,
        **args,
    )


def test_boiler_part_is_planned_minus_measured_capped() -> None:
    export = _flat(0.0)
    export[10] = 1.0
    export[11] = 5.0
    planned, measured = _flat(0.0), _flat(0.0)
    planned[10], measured[10] = 0.4, 0.1  # room 0.3
    planned[11] = 3.0  # room 3.0, cap 0.5
    got = _settle(export, planned, measured)
    assert got.boiler_kwh == pytest.approx(0.3 + 0.5)
    assert got.car_kwh == 0.0
    assert got.missed_eur == pytest.approx(0.8 * 0.25)


def test_car_needs_connection_and_minimum_power() -> None:
    export = _flat(0.0)
    export[0] = 0.40  # 1.6 kW >= 1.38 kW
    export[1] = 0.30  # 1.2 kW < 1.38 kW
    export[2] = 0.40
    conn = _flat(False)
    conn[0] = conn[1] = True
    got = _settle(export, conn=conn)
    assert got.car_kwh == pytest.approx(0.345)  # capped at min power: 1.38*0.25
    # quarter 2: not connected, quarter 1: below the minimum
    assert got.missed_kwh == pytest.approx(0.345)


def test_car_cap_uses_ev_max_and_subtracts_measured() -> None:
    export = _flat(0.0)
    export[0] = 5.0
    ev = _flat(0.0)
    ev[0] = 0.5
    conn = _flat(True)
    got = _settle(export, ev=ev, conn=conn, ev_max_kw=4.0)
    assert got.car_kwh == pytest.approx(1.0 - 0.5)
    ev[0] = 2.0  # already above the cap: never negative
    assert _settle(export, ev=ev, conn=conn, ev_max_kw=4.0).car_kwh == 0.0


def test_boiler_takes_first_then_car_gets_the_rest() -> None:
    export = _flat(0.0)
    export[0] = 1.0
    planned = _flat(0.0)
    planned[0] = 0.2
    got = _settle(export, planned, conn=_flat(True), ev_max_kw=11.0)
    assert got.boiler_kwh == pytest.approx(0.2)
    assert got.car_kwh == pytest.approx(0.8)


def test_three_phase_minimum_is_higher() -> None:
    export = _flat(0.0)
    export[0] = 0.5  # 2 kW: ok on 1 phase, below 4.14 kW on 3
    conn = _flat(True)
    assert _settle(export, conn=conn).car_kwh > 0
    assert _settle(export, conn=conn, ev_phases=3).car_kwh == 0.0


def test_unknown_inputs_and_low_coverage_give_none() -> None:
    export = _flat(1.0)
    got = _settle(export, conn=_flat(True))
    assert got.coverage == 1.0
    assert all(v is None for v in _settle(_flat(None)).summary().values())
    partial = [1.0] * 50 + [None] * 46
    assert _settle(partial).missed_kwh is None
    assert _settle(None).summary()["coverage"] is None


@pytest.mark.parametrize("n", [92, 100])
def test_dst_quarters(n: int) -> None:
    got = _settle(_flat(1.0, n), conn=_flat(True, n), n=n)
    assert got.coverage == 1.0


def test_unknown_connection_reports_boiler_only() -> None:
    export = _flat(1.0)
    planned = _flat(0.5)
    got = _settle(export, planned)
    assert got.car_kwh == 0.0 and got.boiler_kwh == pytest.approx(0.5 * N)


def test_module_is_pure() -> None:
    text = Path(surplus_export_missed.__file__).read_text()
    assert "homeassistant" not in text and "230" not in text


# --- finance-day helper -----------------------------------------------------


def _record(export, ev=None, planned=None, boiler=None):
    n = len(export)
    return SimpleNamespace(
        interval_count=n,
        grid_export_at=lambda i: export[i],
        boiler_planned_kwh=planned,
        role_kwh={"boiler": boiler},
        ev=ev if ev is not None else [0.0] * n,
    )


def _coordinator(sessions=None, options=None):
    return SimpleNamespace(
        _prices_for_day=lambda day, count: ([0.30] * count, [0.05] * count, "x"),
        entry=SimpleNamespace(data={}, options=options or {}),
        ev_sessions=sessions or [],
    )


def test_day_helper_boiler_only_without_sessions() -> None:
    record = _record([1.0] * N, planned=[0.2] * N, boiler=[0.0] * N)
    out = coord._surplus_export_missed_day(_coordinator(), record, date(2026, 12, 1))
    assert out["boiler_kwh"] == pytest.approx(0.2 * N)
    assert out["car_kwh"] == 0.0


def test_day_helper_uses_sessions_and_options() -> None:
    day = date(2026, 12, 1)
    midnight = utc_midnight(day, dt_util.get_default_time_zone())
    session = SimpleNamespace(
        plug_in=midnight, unplug=midnight + timedelta(hours=1), run_end=None
    )
    record = _record([1.0] * N, planned=[0.0] * N, boiler=[0.0] * N)
    opts = {"ev_max_current_a": 16, "ev_phases": 1}
    out = coord._surplus_export_missed_day(_coordinator([session], opts), record, day)
    # four connected quarters, each capped at 16 A * 230 V = 3.68 kW
    assert out["car_kwh"] == pytest.approx(4 * 3.68 * 0.25)


def test_day_helper_never_raises_and_none_without_prices() -> None:
    day = date(2026, 12, 1)
    bad = SimpleNamespace(_prices_for_day=lambda d, c: None)
    assert coord._surplus_export_missed_day(bad, _record([1.0] * N), day) is None
    assert coord._surplus_export_missed_day(object(), object(), day) is None


def test_row_field_round_trips_as_dict_and_is_not_required() -> None:
    assert "surplus_export_missed" in day_history.DICT_EXTRA_FIELDS
    assert "surplus_export_missed" not in day_history.REQUIRED_FIELDS
    summary = {"missed_kwh": 1.0, "missed_eur": 0.25, "coverage": 1.0}
    row = day_history.build_day_row(
        date(2026, 6, 1),
        "1",
        None,
        4.0,
        "",
        1.0,
        0.4,
        0.5,
        surplus_export_missed=summary,
    )
    back = day_history.decode_row(day_history.encode_row(row))
    assert back is not None and back.surplus_export_missed == summary
    bare = day_history.build_day_row(
        date(2026, 6, 1), "1", None, 4.0, "", 1.0, 0.4, 0.5
    )
    assert bare.surplus_export_missed is None
