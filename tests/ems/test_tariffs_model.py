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
