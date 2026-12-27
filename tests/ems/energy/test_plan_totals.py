"""Per-period totals over the active LP series (#4519). Invented data only."""

from __future__ import annotations

import copy
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.energy.plan_totals import (
    QUANTITIES,
    period_totals,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_series_rows,
)

TZ = ZoneInfo("Europe/Amsterdam")
ANCHOR = datetime(2030, 1, 10, 21, 0, tzinfo=UTC)  # 22:00 local
NOW = ANCHOR + timedelta(minutes=7)
N = 192
MODELLED_FROM = 150


class _Limits:
    def soc_for_energy(self, energy_kwh: float) -> float:
        return 100.0 * energy_kwh / 10.0

    def energy_for_soc(self, soc_percent: float) -> float:
        return soc_percent * 10.0 / 100.0


def _step(i: int) -> SimpleNamespace:
    # Night pattern: charge, hold-ish smoothing, self_consume, export, import.
    phase = i % 8
    charge = 1.0 if phase in (0, 1) else 0.0
    discharge = 0.8 if phase in (4, 5) else 0.0
    export = 0.4 if phase == 6 else 0.0
    return SimpleNamespace(
        step=i,
        import_kwh=1.2 if charge else 0.1234567,
        export_kwh=export,
        charge_ac_kwh=charge,
        discharge_ac_kwh=discharge,
        pv_used_kwh=0.0,
        grid_charge_kwh=charge,
        curtailed_kwh=0.0,
        spill_kwh=0.0,
        soc_kwh=3.0 + (i % 5) * 0.4,
        stored_energy_value_eur_kwh=0.1,
    )


@pytest.fixture
def view() -> LpPlanView:
    steps = tuple(_step(i) for i in range(N))
    return LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=SimpleNamespace(steps=steps, simultaneous_steps=()),
        import_price=tuple(0.25 + 0.001 * (i % 9) for i in range(N)),
        export_price=tuple(0.05 + 0.001 * (i % 5) for i in range(N)),
        load_kwh=tuple(0.15 + 0.01 * (i % 6) for i in range(N)),
        pv_kwh=tuple(0.3 if 30 < i % 96 < 60 else 0.0 for i in range(N)),
        soc0_kwh=3.0,
        modelled_price=tuple(i >= MODELLED_FROM for i in range(N)),
    )


def _coordinator(view: LpPlanView | None) -> MagicMock:
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.lp_plan_view.return_value = view
    coord.display_plan_view.return_value = view
    coord.hold_not_executed_record = None
    coord.hold_execution_record = None
    coord.battery_plan = SimpleNamespace(state=SimpleNamespace(limits=_Limits()))
    coord.config = SimpleNamespace(allow_grid_charging=True, has_pv=True)
    return coord


@pytest.fixture
def rows(view):
    return sensor_module._lp_series(_coordinator(view))


def test_fixture_has_hold_and_self_consume_rows(rows):
    actions = {r["action"] for r in rows}
    assert {"hold", "self_consume"} <= actions


def test_charge_and_discharge_split_the_signed_battery_power(view, rows):
    result = period_totals(view, rows, TZ, NOW)["periods"]["horizon"]
    assert result["charge"] == pytest.approx(
        sum(max(r["battery_kw"], 0) * 0.25 for r in rows), abs=1e-9
    )
    assert result["discharge"] == pytest.approx(
        sum(max(-r["battery_kw"], 0) * 0.25 for r in rows), abs=1e-9
    )
    assert result["charge"] > 0 and result["discharge"] > 0


def test_periods_add_up_to_the_horizon_and_to_the_rows(view, rows):
    out = period_totals(view, rows, TZ, NOW)["periods"]
    key = {
        "pv": "pv_kw",
        "house": "house_load_kw",
        "import": "import_kw",
        "export": "export_kw",
    }
    for q in QUANTITIES:
        parts = sum(out[p][q] for p in ("rest_of_today", "tomorrow", "after_tomorrow"))
        assert parts == pytest.approx(out["horizon"][q], abs=1e-9)
        if q in key:
            assert out["horizon"][q] == pytest.approx(
                sum(r[key[q]] * 0.25 for r in rows), abs=1e-9
            )


def test_each_period_equals_the_sum_of_its_rows(view, rows):
    out = period_totals(view, rows, TZ, NOW)["periods"]
    day = {
        "rest_of_today": datetime(2030, 1, 10).date(),
        "tomorrow": datetime(2030, 1, 11).date(),
    }
    for name, date in day.items():
        picked = [
            r
            for r in rows
            if datetime.fromisoformat(r["start"]).astimezone(TZ).date() == date
        ]
        assert out[name]["import"] == pytest.approx(
            sum(r["import_kw"] * 0.25 for r in picked), abs=1e-9
        )
        assert out[name]["pv"] == pytest.approx(
            sum(r["pv_kw"] * 0.25 for r in picked), abs=1e-9
        )
    assert len([r for r in rows if r["start"] < "2030-01-10T23:00"]) == 8


def test_totals_match_the_unrounded_plan_within_row_rounding(view, rows):
    out = period_totals(view, rows, TZ, NOW)["periods"]["horizon"]
    steps = view.plan.steps
    tol = 0.000125 * len(rows)
    assert abs(out["import"] - sum(s.import_kwh for s in steps)) <= tol
    assert abs(out["export"] - sum(s.export_kwh for s in steps)) <= tol


def test_prices_estimated_from_is_the_first_modelled_start(view, rows):
    result = period_totals(view, rows, TZ, NOW)
    assert result["prices_estimated_from"] == rows[MODELLED_FROM]["start"]
    assert result["horizon_start"] == rows[0]["start"]
    end = datetime.fromisoformat(rows[-1]["start"]) + timedelta(hours=0.25)
    assert datetime.fromisoformat(result["horizon_end"]) == end


def test_prices_estimated_from_is_none_without_modelled_prices(view, rows):
    from dataclasses import replace

    clean = replace(view, modelled_price=(False,) * N)
    assert period_totals(clean, rows, TZ, NOW)["prices_estimated_from"] is None
    bare = replace(view, modelled_price=())
    assert period_totals(bare, rows, TZ, NOW)["prices_estimated_from"] is None


def test_rest_of_today_follows_now(view, rows):
    early = period_totals(view, rows, TZ, NOW)["periods"]["rest_of_today"]
    late = period_totals(view, rows, TZ, NOW + timedelta(hours=1))["periods"][
        "rest_of_today"
    ]
    assert late["house"] < early["house"]


def test_empty_rows_give_zero_totals_and_no_bounds(view):
    out = period_totals(view, [], TZ, NOW)
    assert out["horizon_start"] is None and out["horizon_end"] is None
    assert out["periods"]["horizon"]["import"] == 0.0


def test_rows_are_the_lp_series_and_not_mutated(view, rows):
    before = copy.deepcopy(rows)
    period_totals(view, rows, TZ, NOW)
    assert rows == before
    direct = lp_series_rows(
        view,
        _Limits(),
        True,
        hold_execution=None,
        not_executed=None,
        max_discharge_kw=getattr(
            _coordinator(view).config, "battery_max_discharge_kw", None
        ),
        executed_floor_percent=None,
        effective_reserve_percent=None,
        financial_cap=False,
    )
    # Default config: the executed battery rows (charge/discharge/hold) and the
    # reserve inputs are what lp_series_rows gives; the totals add nothing to them.
    assert [(r["action"], r["battery_kw"]) for r in direct] == [
        (r["action"], r["battery_kw"]) for r in rows
    ]


def test_no_new_lp_series_rows_call_in_the_change():
    root = Path(sensor_module.__file__).parent
    text = (root / "ems/energy/plan_totals.py").read_text()
    assert not re.search(r"lp_series_rows\s*\(", text)
    sensor_calls = re.findall(
        r"\blp_series_rows\(", Path(sensor_module.__file__).read_text()
    )
    assert len(sensor_calls) == 1  # only the memoised _lp_series


def test_sensors_expose_the_totals_through_the_real_call_site(view, rows, monkeypatch):
    real = sensor_module.period_totals
    monkeypatch.setattr(
        sensor_module,
        "period_totals",
        lambda v, r, tz, now: real(v, r, TZ, NOW),
    )
    coord = _coordinator(view)
    by_key = {d.key: d for d in sensor_module.EXPECTATION_TOTAL_SENSORS}
    attrs = by_key["expected_net_import"].attributes_fn(coord)
    expected = period_totals(view, rows, TZ, NOW)
    assert set(attrs) >= {
        "plan_totals",
        "horizon_start",
        "horizon_end",
        "prices_estimated_from",
    }
    assert attrs["prices_estimated_from"] == expected["prices_estimated_from"]
    assert attrs["plan_totals"]["horizon"]["charge"] == pytest.approx(
        expected["periods"]["horizon"]["charge"], abs=0.005
    )
    rest = expected["periods"]["rest_of_today"]
    pv = next(d for d in sensor_module.EXPECTATION_SENSORS if d.key == "expected_pv")
    assert pv.value_fn(coord) == pytest.approx(rest["pv"], abs=0.005)
    net = rest["import"] - rest["export"]
    assert by_key["expected_net_import"].value_fn(coord) == pytest.approx(
        max(net, 0), abs=0.005
    )
    assert by_key["expected_net_export"].value_fn(coord) == pytest.approx(
        max(-net, 0), abs=0.005
    )
