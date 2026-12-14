"""Reserve-aware replay cases: floor, purchase reasons, end SoC, sign/unit asserts.

Synthetic series only (fixed seed). Parametrised over the three emergency-reserve
states: off, on-not-raised (constant floor) and on-raised (floor raised mid-horizon).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests.ems.lp_scenario_helpers import battery
from tests.replay.harness import (
    TOL,
    Scenario,
    check_units,
    prices_for,
    replay,
    report,
    synthetic_series,
)

N = 48
CAP = 8.0
FLOOR = 0.3
RAISED = 0.6
RAISE_AT = 24
WEAR = 0.0  # the reference strategies ignore wear: keep totals comparable


def _floor(state: str, base: float = FLOOR) -> tuple[float, ...] | None:
    if state == "off":
        return None
    if state == "on":
        return (base,) * N
    return tuple(base if t < RAISE_AT else RAISED for t in range(N))


STATES = ["off", "on", "raised"]


def _scenario(state: str, soc0: float, base: float = FLOOR) -> Scenario:
    market, load, pv = synthetic_series(seed=7, steps=N)
    # Net metering off: a real import/export spread, so the LP does arbitrage.
    imp, exp = prices_for(market, [False] * N)
    bat = battery(min_soc_frac=0.1, wear=WEAR)
    from custom_components.alpha_ems_manager.ems.optimizer import TerminalValue

    term = TerminalValue.constant(bat.usable_kwh, 0.15)
    return Scenario(
        tuple(imp),
        tuple(exp),
        tuple(load),
        tuple(pv),
        bat,
        soc0,
        _floor(state, base),
        term,
    )


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("soc0", [6.0, 1.0], ids=["above_floor", "below_floor"])
def test_no_purchase_without_reason_and_no_floor_violation(state, soc0) -> None:
    res = replay(_scenario(state, soc0))
    for name, r in res.items():
        assert r.unexplained() == [], (name, r.purchases)
        assert r.floor_violations == [], name


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("soc0", [6.0, 1.0], ids=["above_floor", "below_floor"])
def test_end_soc_reported_per_strategy_with_adjusted_total(state, soc0) -> None:
    s = _scenario(state, soc0)
    res = replay(s)
    rep = report(res)
    assert set(rep) == {"lp", "no_battery", "self_consumption"}
    lo = s.battery.capacity_kwh * s.battery.min_soc_frac
    for name, r in res.items():
        assert rep[name]["end_soc_kwh"] == r.end_soc_kwh
        assert 0.0 <= r.end_soc_kwh <= s.battery.capacity_kwh + TOL, name
        value = s.terminal.value(r.end_soc_kwh - lo)
        assert r.end_soc_value_eur == pytest.approx(value)
        assert r.adjusted_total_eur == pytest.approx(r.cost_eur - value)
    # Without the value of the end SoC the strategies are not comparable: the
    # LP and a plain no-battery run end at different SoC.
    assert res["lp"].end_soc_kwh != pytest.approx(res["no_battery"].end_soc_kwh)


@pytest.mark.parametrize("state", ["off", "on"])
def test_lp_is_never_worse_than_the_references_once_adjusted(state) -> None:
    # Start above the floor, so both references are feasible for the LP.
    res = replay(_scenario(state, 6.0))
    lp = res["lp"].adjusted_total_eur
    assert lp <= res["no_battery"].adjusted_total_eur + TOL
    assert lp <= res["self_consumption"].adjusted_total_eur + TOL


@pytest.mark.parametrize("state", ["on", "raised"])
def test_start_below_floor_recovers_with_reason_and_no_discharge(state) -> None:
    s = _scenario(state, 1.0)
    r = replay(s)["lp"]
    floors = s.floors_kwh()
    assert s.soc0_kwh < floors[0]
    assert any(why == "floor_recovery" for _, why in r.purchases)
    soc_prev = s.soc0_kwh
    for t in range(N):
        if soc_prev < floors[t] - TOL:
            assert r.flows.discharge_ac_kwh[t] <= TOL, t
        soc_prev = r.flows.soc_kwh[t]


def test_start_below_floor_off_has_no_floor_recovery() -> None:
    r = replay(_scenario("off", 1.0))["lp"]
    assert all(why != "floor_recovery" for _, why in r.purchases)


def test_floor_raised_mid_horizon_is_held_from_the_raise_on() -> None:
    s = _scenario("raised", 6.0)
    r = replay(s)["lp"]
    floors = s.floors_kwh()
    assert floors[RAISE_AT] > floors[RAISE_AT - 1]
    for t in range(N):
        assert r.flows.soc_kwh[t] >= floors[t] - TOL, t
    # The raise is reached by an earlier charge, not by a step-wise jump.
    assert r.flows.soc_kwh[RAISE_AT - 1] >= floors[RAISE_AT] - TOL


@pytest.mark.parametrize("state", ["on", "raised"])
def test_plus_one_rounding_of_the_floor_is_honoured(state) -> None:
    base = _scenario(state, 6.0)
    up = _scenario(state, 6.0, base=FLOOR + 0.01)  # the +1 % rounding
    assert up.floors_kwh()[0] - base.floors_kwh()[0] == pytest.approx(0.01 * CAP)
    r = replay(up)["lp"]
    floors = up.floors_kwh()
    assert all(r.flows.soc_kwh[t] >= floors[t] - TOL for t in range(N))
    assert r.floor_violations == []


# ---- sign and unit asserts ------------------------------------------------


def test_reference_scenario_passes_the_unit_asserts() -> None:
    for state in STATES:
        check_units(_scenario(state, 4.0))


def _bad(**over):
    return replace(_scenario("on", 4.0), **over)


@pytest.mark.parametrize(
    "case",
    [
        # prices: cents or EUR/MWh instead of EUR/kWh, sign flips, export > import
        ("import_price", tuple(p * 100 for p in _scenario("on", 4.0).import_price)),
        ("import_price", tuple(-p for p in _scenario("on", 4.0).import_price)),
        ("export_price", tuple(p + 1.0 for p in _scenario("on", 4.0).import_price)),
        ("export_price", tuple(p * 1000 for p in _scenario("on", 4.0).export_price)),
        # energies: negative, or kW instead of kWh per quarter
        ("load_kwh", (-0.1,) * N),
        ("load_kwh", (8.0,) * N),
        ("pv_kwh", (-0.2,) * N),
        ("pv_kwh", (60.0,) * N),
        # floor in percent instead of a fraction; wrong length
        ("floor_frac", (30.0,) * N),
        ("floor_frac", (-0.1,) * N),
        ("floor_frac", (0.3,) * (N - 1)),
        # start SoC negative or above capacity
        ("soc0_kwh", -1.0),
        ("soc0_kwh", 80.0),
    ],
    ids=lambda c: f"{c[0]}",
)
def test_unit_asserts_reject_wrong_sign_or_unit(case) -> None:
    name, value = case
    with pytest.raises(AssertionError):
        check_units(_bad(**{name: value}))


def test_unit_asserts_reject_a_capacity_in_wh() -> None:
    with pytest.raises(AssertionError):
        check_units(_bad(battery=battery(capacity_kwh=800.0), terminal=None))


@pytest.mark.parametrize(
    "kwargs", [{"wear": -0.01}, {"min_soc_frac": 0.9, "max_soc_frac": 0.5}]
)
def test_battery_spec_rejects_negative_wear_and_inverted_bounds(kwargs) -> None:
    with pytest.raises(ValueError, match=r"must be|need 0"):
        battery(**kwargs)
