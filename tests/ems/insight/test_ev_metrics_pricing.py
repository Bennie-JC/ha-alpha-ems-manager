"""``price_plan_kw``: one pricing basis for the joint and the side plan."""

from __future__ import annotations

import math

from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.insight.ev_metrics import (
    price_plan_kw,
    shadow_side_plan,
)

PRICES = [0.30, 0.10, 0.20, 0.10]


def test_full_quarters_priced() -> None:
    out = price_plan_kw([0.0, 4.0, 0.0, 4.0], PRICES, 0.25)
    assert out == {"cost_eur": 0.2, "kwh": 2.0, "quarters": 2, "unknown_reason": None}


def test_trimmed_last_quarter() -> None:
    out = price_plan_kw([0.0, 4.0, 0.0, 1.6], PRICES, 0.25)
    assert out["cost_eur"] == round(4 * 0.25 * 0.1 + 1.6 * 0.25 * 0.1, 4)
    assert out["kwh"] == 1.4
    assert out["quarters"] == 2


def test_unknown_price_of_a_planned_quarter_is_null_not_zero() -> None:
    out = price_plan_kw([4.0, 0.0], [math.nan, 0.1], 0.25)
    assert out["cost_eur"] is None
    assert out["kwh"] is None
    assert out["unknown_reason"] == "no_price"
    # an unpriced quarter without energy needs no price
    assert price_plan_kw([0.0, 4.0], [math.nan, 0.1], 0.25)["cost_eur"] == 0.1


def test_missing_inputs_give_no_plan() -> None:
    for args in (
        (None, PRICES, 0.25),
        ([1.0], None, 0.25),
        ([math.nan], PRICES, 0.25),
        (["x"], PRICES, 0.25),
        ([1.0], PRICES, 0.0),
    ):
        out = price_plan_kw(*args)
        assert out["cost_eur"] is None
        assert out["unknown_reason"] == "no_plan"


def test_side_plan_cost_equals_helper_on_same_inputs() -> None:
    charger = EvCharger(
        steps=4,
        plugged_in=True,
        departure_step=4,
        required_kwh=2.0,
        power_min_kw=1.4,
        power_max_kw=4.0,
        efficiency=0.9,
    )
    side = shadow_side_plan(charger, PRICES)
    out = price_plan_kw(side, PRICES, charger.step_hours)
    expected = sum(kw * 0.25 * p for kw, p in zip(side, PRICES, strict=True))
    assert out["cost_eur"] == round(expected, 4)
    assert out["quarters"] == sum(1 for kw in side if kw > 0)
