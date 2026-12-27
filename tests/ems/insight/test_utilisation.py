"""Utilisation of the perfect-foresight optimum (stored figures only)."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.insight.utilisation import (
    day_utilisation,
    rolling_utilisation,
)


def _row(day: str, ref=3.0, act=2.0, best=1.0, unequal=False):
    return {
        "date": day,
        "plain_self_consumption_cost_eur": ref,
        "actual_net_cost_eur": act,
        "hindsight_cost_eur": best,
        "end_inventory_unequal": unequal,
    }


def _regime(d: date) -> str:
    return "netting_2026" if d.year == 2026 else "post_netting_2027"


def test_day_ratio_and_negative_kept() -> None:
    got = day_utilisation(_row("2026-03-01"))
    assert got == {
        "ratio": 0.5,
        "numerator_eur": 1.0,
        "denominator_eur": 2.0,
        "reason": None,
    }
    assert day_utilisation(_row("2026-03-01", act=4.0))["ratio"] == -0.5


@pytest.mark.parametrize(
    "missing",
    ["plain_self_consumption_cost_eur", "actual_net_cost_eur", "hindsight_cost_eur"],
)
def test_missing_input_is_no_source(missing: str) -> None:
    row = _row("2026-03-01")
    row[missing] = None
    got = day_utilisation(row)
    assert got["ratio"] is None and got["reason"] == "no_source"
    assert day_utilisation(None)["reason"] == "no_source"


@pytest.mark.parametrize(("best", "ratio"), [(0.95, 0.0), (0.951, None)])
def test_denominator_boundary(best: float, ratio) -> None:
    got = day_utilisation(_row("2026-03-01", ref=1.0, act=1.0, best=best))
    if ratio is None:
        assert got["ratio"] is None and got["reason"] == "denominator_too_small"
    else:
        assert got["ratio"] == ratio and got["reason"] is None


def test_rolling_sums_per_regime_gap_and_unequal() -> None:
    rows = [
        _row("2026-12-31", unequal=True),
        _row("2027-01-02", act=2.5, best=1.0),
        _row("2027-01-03", act=2.0, best=1.0, unequal=True),
        _row("2027-01-04", ref=None),
        _row("2026-12-01"),  # outside 30d (age 34)
    ]
    got = rolling_utilisation(rows, "2027-01-05", _regime)
    cell = got["7d"]["post_netting_2027"]
    assert cell["days"] == 2 and cell["days_end_inventory_unequal"] == 1
    assert cell["numerator_eur"] == 1.5 and cell["denominator_eur"] == 4.0
    assert cell["ratio"] == 0.375 and cell["end_soc_basis"] == "minimum_equal"
    assert got["7d"]["netting_2026"]["days"] == 1
    assert got["30d"]["netting_2026"]["days"] == 1
    assert got["30d"]["post_netting_2027"]["days"] == 2


def test_rolling_small_denominator_cell_has_reason() -> None:
    rows = [_row("2027-01-02", act=3.0, best=3.0)]
    cell = rolling_utilisation(rows, "2027-01-03", _regime)["7d"]["post_netting_2027"]
    assert cell["ratio"] is None and cell["reason"] == "denominator_too_small"
