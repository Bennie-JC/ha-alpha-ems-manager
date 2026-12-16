"""Replay fixtures for ``ems/insight/returns.py``: sign, kind and 2026/2027 netting.

Synthetic, seeded series come from ``tests.replay.harness`` (no owner data). The
LP replay flows become ``StepFlow`` objects; the results of ``device_return`` are
compared with totals computed here by hand from the same flows and prices.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.const import ROI_MIN_SAMPLE_DAYS
from custom_components.alpha_ems_manager.data_provider.types import Kind
from custom_components.alpha_ems_manager.ems.insight.accounting import (
    StepFlow,
    net_return,
)
from custom_components.alpha_ems_manager.ems.insight.returns import (
    device_return,
    summarize,
)
from custom_components.alpha_ems_manager.ems.optimizer import TerminalValue
from custom_components.alpha_ems_manager.ems.tariffs import netting_active_at
from tests.ems.lp_scenario_helpers import battery
from tests.replay.harness import (
    NETTING_HAIRCUT,
    TOL,
    Scenario,
    prices_for,
    replay,
    synthetic_series,
)

AMS = ZoneInfo("Europe/Amsterdam")
N = 96
Q = timedelta(minutes=15)
DT_H = 0.25
WEAR = 0.02  # EUR per DC kWh discharged
STORED_VALUE = 0.15
MODES = ["on", "ending", "off"]
YEARS = [2026, 2027]
AS_OF = date(2027, 1, 1)


def _starts(year: int) -> list[datetime]:
    t = datetime(year, 12, 31, 12, tzinfo=AMS).astimezone(UTC)
    return [t + k * Q for k in range(N)]


def _flags(mode: str, year: int) -> list[bool]:
    if mode == "on":
        return [True] * N
    if mode == "off":
        return [False] * N
    return [netting_active_at(t.astimezone(AMS).date()) for t in _starts(year)]


def _case(mode: str, year: int):
    """Replay one window; return (scenario, flows as StepFlow, prices, soc0)."""
    flags = _flags(mode, year)
    market, load, pv = synthetic_series(seed=11 + year, steps=N)
    imp, exp = prices_for(market, flags)
    bat = battery(min_soc_frac=0.1, wear=0.0)
    term = TerminalValue.constant(bat.usable_kwh, STORED_VALUE)
    s = Scenario(tuple(imp), tuple(exp), tuple(load), tuple(pv), bat, 4.0, None, term)
    f = replay(s)["lp"].flows
    flows = [
        StepFlow(
            start=start,
            dt_h=DT_H,
            load_kwh=load[t],
            pv_kwh=pv[t],
            grid_import_kwh=f.import_kwh[t],
            grid_export_kwh=f.export_kwh[t],
            throughput_dc_kwh=f.charge_ac_kwh[t] + f.discharge_ac_kwh[t],
            soc_end_kwh=f.soc_kwh[t],
            discharge_dc_kwh=f.discharge_ac_kwh[t],
        )
        for t, start in enumerate(_starts(year))
    ]
    return s, flows, list(zip(imp, exp, strict=True))


def _hand_totals(s: Scenario, flows: list[StepFlow]) -> tuple[float, float, float]:
    """(import saving, export gain, wear) computed by hand, one step at a time."""
    saving = gain = wear = 0.0
    for t, fl in enumerate(flows):
        net = s.load_kwh[t] - s.pv_kwh[t]
        base_imp, base_exp = max(0.0, net), max(0.0, -net)
        if s.export_price[t] < 0:
            base_exp = 0.0
        saving += s.import_price[t] * (base_imp - fl.grid_import_kwh)
        gain += s.export_price[t] * (fl.grid_export_kwh - base_exp)
        wear -= WEAR * (fl.discharge_dc_kwh or 0.0)
    return saving, gain, wear


def _return(mode: str, year: int):
    s, flows, prices = _case(mode, year)
    net = net_return(flows, prices, WEAR, s.soc0_kwh, STORED_VALUE)
    dev = device_return(
        "battery",
        net,
        period_days=N * DT_H / 24.0,
        investment_eur=5000.0,
        invested_on=date(2025, 1, 1),
        as_of=AS_OF,
        # The replay covers hours: stand in for a full trailing window.
        sample_days=ROI_MIN_SAMPLE_DAYS,
    )
    return s, flows, net, dev


# ---------- sign and kind per quantity ----------------------------------------


def _quantities(dev):
    return {
        "savings_vs_no_battery": dev.savings_vs_no_battery,
        "net_return_after_wear": dev.net_return,
        "residual_value": dev.residual_value,
        "payback_time": dev.payback_days,
    }


# quantity -> (minimum allowed value, kinds that are allowed)
SIGN_KIND = [
    ("savings_vs_no_battery", -TOL, {Kind.REALISED, Kind.MEASURED}),
    ("net_return_after_wear", None, {Kind.REALISED, Kind.MEASURED}),
    ("residual_value", 0.0, {Kind.REALISED, Kind.MEASURED}),
    ("payback_time", 0.0, {Kind.REALISED, Kind.MEASURED}),
]


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize(("quantity", "floor", "kinds"), SIGN_KIND)
def test_sign_and_kind_of_every_quantity(quantity, floor, kinds, mode, year) -> None:
    _, _, _, dev = _return(mode, year)
    r = _quantities(dev)[quantity]
    assert r.quantity == quantity
    assert r.kind in kinds
    assert r.kind is not Kind.PLANNED
    assert r.kind is not Kind.FORECAST
    assert r.value is not None and math.isfinite(r.value)
    if floor is not None:
        assert r.value >= floor


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
def test_net_return_is_savings_minus_wear(mode, year) -> None:
    _, flows, net, dev = _return(mode, year)
    wear_cost = WEAR * sum(f.discharge_dc_kwh for f in flows)
    assert net.wear_eur == pytest.approx(-wear_cost)
    assert dev.net_return.value == pytest.approx(
        dev.savings_vs_no_battery.value - wear_cost, abs=TOL
    )


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
def test_savings_are_not_negative_when_the_battery_helps(mode, year) -> None:
    s, _, net, dev = _return(mode, year)
    assert dev.savings_vs_no_battery.value >= -TOL
    # with a battery that is actually used, the wear is a cost (negative)
    assert net.wear_eur <= 0.0
    assert s.soc0_kwh > 0


def test_a_run_is_deterministic() -> None:
    a = _return("ending", 2026)[3]
    b = _return("ending", 2026)[3]
    assert a == b


# ---------- hand-computed totals, netting on / ending / off --------------------


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
def test_totals_match_the_hand_computation(mode, year) -> None:
    s, flows, net, dev = _return(mode, year)
    saving, gain, wear = _hand_totals(s, flows)
    assert net.import_saving_eur == pytest.approx(saving, abs=TOL)
    assert net.export_gain_eur == pytest.approx(gain, abs=TOL)
    assert dev.savings_vs_no_battery.value == pytest.approx(saving + gain, abs=TOL)
    assert dev.net_return.value == pytest.approx(saving + gain + wear, abs=TOL)


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
def test_summary_total_is_the_sum_over_devices(mode, year) -> None:
    _, _, _, dev = _return(mode, year)
    summary = summarize([dev], {"battery": 5000.0}, period_days=N * DT_H / 24.0)
    assert summary.total.net_return.value == pytest.approx(dev.net_return.value)
    assert summary.total.savings_vs_no_battery.kind is Kind.REALISED
    assert summary.total.net_return.kind is Kind.REALISED


@pytest.mark.parametrize("year", YEARS)
@pytest.mark.parametrize("mode", MODES)
def test_export_price_follows_the_netting_sign(mode, year) -> None:
    """Netting: export paid at import minus haircut; off: strictly less."""
    s, _, _, _ = _return(mode, year)
    flags = _flags(mode, year)
    for t, on in enumerate(flags):
        gap = s.import_price[t] - s.export_price[t]
        if on:
            assert gap == pytest.approx(NETTING_HAIRCUT)
        else:
            assert gap > 0.05


def test_netting_flags_per_year() -> None:
    assert _flags("ending", 2026).count(True) == 48
    assert _flags("ending", 2027) == [False] * N
    assert _flags("on", 2027) == [True] * N


def test_ending_2027_equals_off_2027() -> None:
    """After 1 January 2027 no quarter nets, so 'ending' is the same as 'off'."""
    ending = _return("ending", 2027)[3]
    off = _return("off", 2027)[3]
    assert ending.net_return.value == pytest.approx(off.net_return.value, abs=TOL)
    assert ending.savings_vs_no_battery.value == pytest.approx(
        off.savings_vs_no_battery.value, abs=TOL
    )


def test_hand_checked_single_step_netting_on_and_off() -> None:
    """One export step, literal numbers: 1 kWh PV surplus exported at the price."""
    start = datetime(2026, 12, 31, 12, tzinfo=UTC)
    flow = StepFlow(start, DT_H, 0.0, 1.0, 0.0, 1.0, 0.0, 2.0, discharge_dc_kwh=0.0)
    on = net_return([flow], [(0.30, 0.2999)], 0.0, 2.0, 0.0)
    off = net_return([flow], [(0.30, 0.05)], 0.0, 2.0, 0.0)
    # no battery use: baseline equals actual, so nothing is saved or gained
    assert on.total_eur == pytest.approx(0.0)
    assert off.total_eur == pytest.approx(0.0)
    # battery absorbs 0.4 kWh that would have been exported: gain is negative
    absorb = StepFlow(start, DT_H, 0.0, 1.0, 0.0, 0.6, 0.4, 2.4, discharge_dc_kwh=0.0)
    assert net_return([absorb], [(0.30, 0.2999)], 0.0, 2.0, 0.0).export_gain_eur == (
        pytest.approx(-0.4 * 0.2999)
    )
    assert net_return([absorb], [(0.30, 0.05)], 0.0, 2.0, 0.0).export_gain_eur == (
        pytest.approx(-0.4 * 0.05)
    )
