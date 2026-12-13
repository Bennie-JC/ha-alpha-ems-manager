"""Tests for the 2027 tariff model (synthetic values only)."""

from __future__ import annotations

import dataclasses

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import (
    TariffRules,
    breakeven_later_price,
    quarter_prices,
)

RULES = TariffRules(energy_tax=0.10)


def test_import_price() -> None:
    imp, _ = quarter_prices([0.10], RULES)
    assert imp[0] == pytest.approx(0.26015, abs=1e-9)


def test_export_price_and_refund_without_vat() -> None:
    assert quarter_prices([0.10], RULES)[1][0] == pytest.approx(0.1182, abs=1e-9)
    refund = dataclasses.replace(RULES, export_tax_refund=0.05)
    assert quarter_prices([0.10], refund)[1][0] == pytest.approx(0.1682, abs=1e-9)


def test_negative_market_not_clamped() -> None:
    imp, exp = quarter_prices([-0.05], RULES)
    assert exp[0] == pytest.approx(-0.0318, abs=1e-9)
    assert imp[0] == pytest.approx(0.07865, abs=1e-9)


def test_netting_export_equals_import() -> None:
    rules = dataclasses.replace(RULES, netting=True, export_tax_refund=0.05)
    imp, exp = quarter_prices([-0.05, 0.1, 0.3], rules)
    assert exp == imp
    assert exp is not imp


def test_lengths_and_empty() -> None:
    imp, exp = quarter_prices([0.1, 0.2, 0.3], RULES)
    assert len(imp) == len(exp) == 3
    assert quarter_prices([], RULES) == ([], [])


def test_rules_frozen_and_energy_tax_required() -> None:
    with pytest.raises(dataclasses.FrozenInstanceError):
        RULES.vat = 0.0  # type: ignore[misc]
    with pytest.raises(TypeError):
        TariffRules()  # type: ignore[call-arg]


def test_breakeven() -> None:
    assert breakeven_later_price(0.26015, 0.9, 0.05) == pytest.approx(
        0.344611, abs=1e-6
    )
    assert breakeven_later_price(0.1182, 0.9, 0.05) == pytest.approx(0.186889, abs=1e-6)
    assert breakeven_later_price(0.1, 1.0, 0.0) == pytest.approx(0.1)


@pytest.mark.parametrize("eff", [0.0, -0.1, 1.01, float("nan")])
def test_breakeven_bad_efficiency(eff: float) -> None:
    with pytest.raises(ValueError, match="round_trip_eff"):
        breakeven_later_price(0.1, eff, 0.0)


def test_floor_and_fee_default_off() -> None:
    assert RULES.export_floor is None
    assert RULES.feed_in_fee == 0.0
    assert quarter_prices([0.10, -0.05], RULES)[1] == pytest.approx([0.1182, -0.0318])


def test_export_floor_clamps_negative_export() -> None:
    floored = dataclasses.replace(RULES, export_floor=0.0)
    assert quarter_prices([-0.10], floored)[1][0] == 0.0
    assert quarter_prices([-0.10], RULES)[1][0] == pytest.approx(-0.0818)


def test_fee_applies_before_floor() -> None:
    fee = dataclasses.replace(RULES, feed_in_fee=0.01)
    assert quarter_prices([0.05], fee)[1][0] == pytest.approx(0.0582)
    floored = dataclasses.replace(fee, export_floor=0.07)
    assert quarter_prices([0.05], floored)[1][0] == 0.07


def test_floor_and_fee_ignored_under_netting() -> None:
    rules = dataclasses.replace(RULES, netting=True, export_floor=0.5, feed_in_fee=0.3)
    imp, exp = quarter_prices([0.05, -0.1], rules)
    assert exp == imp


def test_fraction_floor_beats_fee_reduced_price() -> None:
    rules = dataclasses.replace(
        RULES, export_adjustment=0.0, feed_in_fee=0.15, export_floor_fraction=0.5
    )
    assert quarter_prices([0.20], rules)[1][0] == pytest.approx(0.10)
    no_fee = dataclasses.replace(rules, feed_in_fee=0.0)
    assert quarter_prices([0.20], no_fee)[1][0] == pytest.approx(0.20)


def test_fraction_floor_never_lifts_non_positive_market() -> None:
    rules = dataclasses.replace(RULES, export_adjustment=0.0, export_floor_fraction=0.5)
    assert quarter_prices([-0.05], rules)[1][0] == pytest.approx(-0.05)
    assert quarter_prices([0.0], rules)[1][0] == 0.0


def test_fraction_floor_then_absolute_floor_and_netting() -> None:
    rules = dataclasses.replace(
        RULES,
        export_adjustment=0.0,
        feed_in_fee=0.15,
        export_floor_fraction=0.5,
        export_floor=0.12,
    )
    assert quarter_prices([0.20], rules)[1][0] == pytest.approx(0.12)
    netting = dataclasses.replace(rules, netting=True)
    imp, exp = quarter_prices([0.20], netting)
    assert exp == imp
