"""Negative prices through the bridge: curtailment stays off, other means are used.

All values are synthetic. The floors are the snapshot's configured minimum SoC
and a synthetic emergency-reserve level; no cutoff value is hardcoded.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules

from .test_ems_shadow_runner import no_registry_cache  # noqa: F401

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=10, minutes=7)
FIRST = 40  # absolute quarter index of the first planned step
NEG_FEED_IN = (8, 9, 10, 11)  # planned steps with a negative feed-in price
NEG_IMPORT = (20, 21, 22, 23)  # planned steps with a negative import price
MIN_SOC = 12.0  # configured minimum, synthetic
N_ABS = 400


def _series(values: list[float]) -> ForecastSeries:
    p = tuple(values)
    return ForecastSeries(T0, T0, 15, p, p, p)


def _snap(prices, pv, load, **kw) -> b.BridgeSnapshot:
    base = {
        "now": NOW,
        "soc_kwh": 4.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": MIN_SOC,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "market_prices": tuple(prices),
        "prices_start": T0,
        "load_forecast": _series(load),
        "pv_forecast": _series(pv),
        "tariff": TariffRules(
            energy_tax=0.1, purchase_margin=0.015, export_adjustment=0.0182
        ),
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _prices(feed_in_dip: float = -0.05, import_dip: float | None = None):
    prices = [0.10] * N_ABS
    for s in NEG_FEED_IN:
        prices[FIRST + s] = feed_in_dip
    if import_dip is not None:
        for s in NEG_IMPORT:
            prices[FIRST + s] = import_dip
    return prices


def _pv(per_quarter: float = 1.0) -> list[float]:
    pv = [0.0] * N_ABS
    for s in NEG_FEED_IN:
        pv[FIRST + s] = per_quarter
    return pv


def _problem(snap):
    r = b.build_problem_inputs(snap)
    assert r.reason == "ok" and r.inputs is not None
    return r.inputs.problem


def _scenario(**kw):
    return _snap(_prices(), _pv(), [0.05] * N_ABS, **kw)


@pytest.mark.parametrize(
    ("option", "steering", "allowed", "reason"),
    [
        (True, "ems_lp", False, "steering_ems_lp_no_executable_command"),
        (False, "ems_lp", False, "pv_curtail_not_supported"),
        (False, "alphaess_own", False, "pv_curtail_not_supported"),
        (True, "alphaess_own", True, "allowed"),
    ],
)
def test_curtail_decision_reports_the_reason(option, steering, allowed, reason):
    snap = _scenario(pv_curtail_supported=option, steering=steering)
    assert b.curtail_decision(snap) == (allowed, reason)
    assert b._curtail_allowed(snap) is allowed


def test_ems_lp_never_plans_curtailment_even_with_the_option_on():
    snap = _scenario(pv_curtail_supported=True, steering="ems_lp")
    p = _problem(snap)
    assert p.inverter.curtail_supported is False
    sol = build_and_solve(p)
    assert float(np.sum(sol.curtailed_kwh)) == 0.0


def test_negative_feed_in_quarters_have_no_planned_export_with_battery_room():
    p = _problem(_scenario(pv_curtail_supported=True, steering="ems_lp"))
    neg = [t for t, x in enumerate(p.export_price) if x < 0]
    assert set(NEG_FEED_IN) <= set(neg) and len(neg) >= 4
    assert all(p.import_price[t] > 0 for t in neg)  # export only is negative
    cap = p.battery.capacity_kwh * p.battery.max_soc_frac
    sol = build_and_solve(p)
    # precondition: spare room in the battery in every negative quarter
    assert all(sol.soc_kwh[t] < cap - 1e-3 for t in neg)
    assert all(sol.export_kwh[t] == pytest.approx(0.0, abs=1e-6) for t in neg)
    assert float(np.sum(sol.pv_used_kwh[list(neg)])) > 0  # the PV went somewhere
    assert float(np.sum(sol.charge_ac_kwh[list(neg)])) > 0  # ... into the battery


def test_negative_import_prices_cause_charging():
    snap = _snap(_prices(import_dip=-0.6), _pv(0.0), [0.05] * N_ABS, steering="ems_lp")
    p = _problem(snap)
    neg = [t for t, x in enumerate(p.import_price) if x < 0]
    assert set(NEG_IMPORT) <= set(neg)
    sol = build_and_solve(p)
    assert float(np.sum(sol.charge_ac_kwh[neg])) > 0.5
    assert float(np.sum(sol.import_kwh[neg])) > float(sum(p.load_kwh[t] for t in neg))


@pytest.mark.parametrize(
    ("steering", "option", "expect_curtail"),
    [
        ("ems_lp", True, False),
        ("alphaess_own", False, False),
        ("alphaess_own", True, True),
    ],
)
def test_curtailment_only_when_supported_and_not_ems_lp(
    steering, option, expect_curtail
):
    # Full battery and a very negative feed-in: curtailing is the only cheap way.
    snap = _snap(
        _prices(feed_in_dip=-0.5),
        _pv(1.2),
        [0.0] * N_ABS,
        soc_kwh=10.0,
        steering=steering,
        pv_curtail_supported=option,
    )
    p = _problem(snap)
    sol = build_and_solve(p)
    curtailed = float(np.sum(sol.curtailed_kwh)) > 1e-6
    assert curtailed is expect_curtail
    if expect_curtail:
        # Cheaper than the alternative: exporting at the negative price costs more.
        no_curtail = build_and_solve(
            replace(p, inverter=replace(p.inverter, curtail_supported=False))
        )
        assert sol.objective < no_curtail.objective


# (reserve state, synthetic level floor in percent as a per-step floor or None)
_RESERVE_CASES = [
    pytest.param(None, id="reserve-off"),
    pytest.param(0.0, id="reserve-on-not-raised"),  # level floor below the minimum
    pytest.param(35.0, id="reserve-on-raised"),  # level floor above: higher wins
]


@pytest.mark.parametrize("level_percent", _RESERVE_CASES)
def test_plan_soc_never_goes_below_the_higher_floor(level_percent):
    snap = _snap(
        _prices(feed_in_dip=-0.05),
        _pv(),
        [0.3] * N_ABS,  # steady load, so the LP wants to discharge
        soc_kwh=5.0,
        steering="ems_lp",
    )
    p = _problem(snap)
    configured = snap.battery_min_soc_percent / 100.0
    floor = configured
    if level_percent is not None:
        p = replace(p, emergency_floor_frac=(level_percent / 100.0,) * p.steps)
        floor = max(configured, level_percent / 100.0)
    sol = build_and_solve(p)
    assert sol.status == "Optimal"
    assert float(np.min(sol.soc_kwh)) >= p.battery.capacity_kwh * floor - 1e-6


@pytest.mark.usefixtures("no_registry_cache")
@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"pv_curtail_supported": True}, "steering_ems_lp_no_executable_command"),
        ({}, "pv_curtail_not_supported"),
        ({"pv_curtail_supported": True, "steering": "alphaess_own"}, "allowed"),
    ],
)
def test_runner_keeps_the_curtail_reason_of_its_last_run(options, reason):
    import asyncio
    from types import SimpleNamespace

    from .test_ems_price_fill import TARIFF, _view_with_supplier
    from .test_ems_shadow_runner import CONFIG_FIELDS, _coordinator
    from .test_ems_shadow_runner import NOW as RUN_NOW

    coord = _coordinator()
    coord.entry = SimpleNamespace(entry_id="test-entry", data={}, options=options)
    coord.config = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF, **options})
    runner = coord.ems_shadow
    assert runner.curtail_reason is None  # before any run
    asyncio.run(runner.async_run(coord, RUN_NOW, _view_with_supplier(20)))
    assert runner.curtail_reason == reason
