"""Energy cost per period, wear and terminal value over a real solved plan.

Synthetic data only. The plan is solved by the real LP; the rows are those of
``sensor._lp_series`` (``lp_series_rows``).
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.energy.plan_totals import (
    period_costs,
    period_totals,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.terminal import TerminalValue
from custom_components.alpha_ems_manager.ems_plan_view import build_plan_view

TZ = ZoneInfo("Europe/Amsterdam")
ANCHOR = datetime(2030, 1, 10, 21, 0, tzinfo=UTC)  # 22:00 local
NOW = ANCHOR + timedelta(minutes=7)
N = 192
WEAR = 0.03
ETA_D = 0.95
TERMINAL_SLOPE = 0.35


class _Limits:
    def soc_for_energy(self, energy_kwh: float) -> float:
        return 100.0 * energy_kwh / 10.0

    def energy_for_soc(self, soc_percent: float) -> float:
        return soc_percent * 10.0 / 100.0


def _prices(i: int) -> tuple[float, float]:
    local_hour = ((i % 96) * 0.25 + 22.0) % 24.0
    imp = 0.12 if 0.0 <= local_hour < 6.0 else 0.38
    return imp, imp - 0.08


@pytest.fixture
def synthetic_night_plan():
    """A two-day plan: cheap night charge, expensive day, evening PV export."""
    prices = [_prices(i) for i in range(N)]
    battery = BatterySpec(
        capacity_kwh=10.0,
        bands=(EfficiencyBand(5.0, 0.95, ETA_D),),
        wear_eur_per_dc_kwh=WEAR,
    )
    problem = Problem(
        steps=N,
        step_h=0.25,
        import_price=[p[0] for p in prices],
        export_price=[p[1] for p in prices],
        load_kwh=[0.2] * N,
        pv_kwh=[0.9 if 40 < (i % 96) < 70 else 0.0 for i in range(N)],
        battery=battery,
        inverter=InverterSpec(max_ac_kw=8.0, curtail_supported=False),
        soc0_kwh=3.0,
        terminal=TerminalValue(
            usable_kwh=battery.usable_kwh,
            breakpoints_kwh=(),
            slopes_eur_kwh=(TERMINAL_SLOPE,),
        ),
    )
    plan = solve_plan(problem)
    view = build_plan_view(plan, problem, NOW, TZ)
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.lp_plan_view.return_value = view
    coord.display_plan_view.return_value = view
    coord.hold_not_executed_record = None
    coord.hold_execution_record = None
    coord.battery_plan = SimpleNamespace(state=SimpleNamespace(limits=_Limits()))
    coord.config = SimpleNamespace(allow_grid_charging=True, has_pv=True)
    rows = sensor_module._lp_series(coord, view)
    return SimpleNamespace(plan=plan, view=view, rows=rows, coord=coord)


def _pin_clock(monkeypatch) -> None:
    """Fixed clock for the sensor call site (never the real one)."""
    real = sensor_module.period_costs
    monkeypatch.setattr(
        sensor_module,
        "period_costs",
        lambda view, rows, tz, now, **kw: real(view, rows, TZ, NOW, **kw),
    )


def _costs(fx, wear=WEAR):
    return period_costs(
        fx.view, fx.rows, TZ, NOW, wear_eur_per_dc_kwh=wear, eta_discharge=ETA_D
    )


def test_fixture_plan_discharges_and_has_a_terminal_value(synthetic_night_plan):
    fx = synthetic_night_plan
    assert any(r["battery_kw"] < 0 for r in fx.rows)
    assert fx.plan.breakdown.wear_eur > 0
    assert fx.plan.breakdown.terminal_eur != 0


def test_energy_cost_is_import_times_price_minus_export_times_price(
    synthetic_night_plan,
):
    fx = synthetic_night_plan
    got = _costs(fx)["rest_of_today"]
    h = 0.25
    expected = 0.0
    for r in fx.rows:
        start = (
            datetime.fromisoformat(r["start"])
            if isinstance(r["start"], str)
            else r["start"]
        )
        if start.astimezone(TZ).date() == NOW.astimezone(TZ).date() and (
            start + timedelta(hours=h) > NOW
        ):
            expected += r["import_kw"] * h * r["import_price"]
            expected -= r["export_kw"] * h * r["export_price"]
    assert got["energy_eur"] == pytest.approx(expected, abs=1e-5)
    assert got["energy_eur"] == pytest.approx(got["import_eur"] + got["export_eur"])


def test_periods_add_up_to_the_horizon(synthetic_night_plan):
    c = _costs(synthetic_night_plan)
    for key in ("import_eur", "export_eur", "energy_eur", "wear_eur"):
        parts = sum(c[p][key] for p in ("rest_of_today", "tomorrow", "after_tomorrow"))
        assert parts == pytest.approx(c["horizon"][key], abs=1e-9)


def test_wear_is_rate_times_discharge_over_eta(synthetic_night_plan):
    fx = synthetic_night_plan
    totals = period_totals(fx.view, fx.rows, TZ, NOW)["periods"]
    c = _costs(fx)
    for p in ("rest_of_today", "tomorrow", "horizon"):
        assert c[p]["wear_eur"] == pytest.approx(
            WEAR * totals[p]["discharge"] / ETA_D, abs=1e-9
        )
    assert c["horizon"]["wear_eur"] > 0


def test_horizon_cost_reconciles_with_plan_net_cost(synthetic_night_plan):
    fx = synthetic_night_plan
    b = fx.plan.breakdown
    net = b.import_eur + b.export_eur + b.wear_eur  # snapshot plan_net_cost_eur
    h = _costs(fx)["horizon"]
    assert h["import_eur"] + h["export_eur"] + h["wear_eur"] == pytest.approx(
        net, abs=0.01
    )
    # The test fails when wear is dropped: the gap is the whole wear cost.
    no_wear = _costs(fx, wear=0.0)["horizon"]
    assert not math.isclose(
        no_wear["import_eur"] + no_wear["export_eur"] + no_wear["wear_eur"],
        net,
        abs_tol=0.01,
    )


def test_attributes_through_the_sensor_call_site(synthetic_night_plan, monkeypatch):
    fx = synthetic_night_plan
    _pin_clock(monkeypatch)
    monkeypatch.setattr(
        sensor_module, "_wear_and_eta", lambda coordinator: (WEAR, ETA_D)
    )
    fx.coord.insight = SimpleNamespace(
        plan_terminal_value_eur=-fx.plan.breakdown.terminal_eur
    )
    by_key = {d.key: d for d in sensor_module.EXPECTATION_TOTAL_SENSORS}
    desc = by_key["expected_energy_cost"]
    attrs = desc.attributes_fn(fx.coord)
    c = _costs(fx)
    assert desc.value_fn(fx.coord) == pytest.approx(
        c["rest_of_today"]["energy_eur"], abs=1e-5
    )
    assert attrs["tomorrow_eur"] == pytest.approx(c["tomorrow"]["energy_eur"], abs=1e-5)
    assert attrs["horizon_eur"] == pytest.approx(c["horizon"]["energy_eur"], abs=1e-5)
    assert attrs["wear_eur"]["horizon"] == pytest.approx(
        c["horizon"]["wear_eur"], abs=1e-5
    )
    terminal = attrs["terminal_value_eur"]
    assert terminal["rest_of_today"] is None
    assert terminal["tomorrow"] is None
    assert terminal["horizon"] == pytest.approx(
        fx.coord.insight.plan_terminal_value_eur, abs=1e-5
    )
    # Wear and terminal value are not part of the state.
    assert desc.value_fn(fx.coord) != pytest.approx(
        c["rest_of_today"]["energy_eur"] + c["rest_of_today"]["wear_eur"], abs=1e-5
    )


def test_battery_plan_is_unchanged_by_the_cost_attributes(
    synthetic_night_plan, monkeypatch
):
    """Display only: evaluating the sensor changes neither the plan nor the rows."""
    fx = synthetic_night_plan
    _pin_clock(monkeypatch)
    plan_before = fx.plan
    battery_before = [(s.charge_ac_kwh, s.discharge_ac_kwh) for s in plan_before.steps]
    rows_before = [dict(r) for r in fx.rows]
    desc = next(
        d
        for d in sensor_module.EXPECTATION_TOTAL_SENSORS
        if d.key == "expected_energy_cost"
    )
    desc.attributes_fn(fx.coord)
    desc.value_fn(fx.coord)
    assert fx.coord.display_plan_view().plan is plan_before
    assert battery_before == [
        (s.charge_ac_kwh, s.discharge_ac_kwh) for s in plan_before.steps
    ]
    assert sensor_module._lp_series(fx.coord) == rows_before
