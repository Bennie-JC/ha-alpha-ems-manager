"""Realised boiler energy and cost of a sealed finance day."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.insight.boiler_cost import (
    BOILER_MIN_COVERAGE,
    boiler_day_cost,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    EXTRA_FIELDS,
    NUMERIC_FIELDS,
    REQUIRED_FIELDS,
    build_day_row,
    decode_row,
    encode_row,
)

NONE3 = (None, None, None)


def test_full_day_hand_computed() -> None:
    kwh = [0.5, 0.0, 1.0, 0.25] * 24
    price = [0.10, 0.20, 0.30, 0.40] * 24
    got = boiler_day_cost(kwh, price, 96)
    # per 4 quarters: 1.75 kWh, cost 0.05 + 0 + 0.30 + 0.10 = 0.45
    assert got[0] == pytest.approx(42.0)
    assert got[1] == pytest.approx(10.8)
    # mean price 0.25 -> 42 * 0.25
    assert got[2] == pytest.approx(10.5)


def test_flat_reference_differs_from_realised_when_steered() -> None:
    kwh = [1.0] * 48 + [0.0] * 48
    price = [0.1] * 48 + [0.3] * 48
    _k, realised, flat = boiler_day_cost(kwh, price, 96)
    assert realised == pytest.approx(4.8)
    assert flat == pytest.approx(48 * 0.2)


def test_zero_boiler_day_is_zero_not_none() -> None:
    assert boiler_day_cost([0.0] * 96, [0.2] * 96, 96) == (0.0, 0.0, 0.0)


@pytest.mark.parametrize("quarters", [92, 100])
def test_dst_days(quarters: int) -> None:
    got = boiler_day_cost([0.5] * quarters, [0.2] * quarters, quarters)
    assert got[0] == pytest.approx(0.5 * quarters)
    assert got[1] == pytest.approx(0.1 * quarters)
    assert got[2] == pytest.approx(0.1 * quarters)


def test_coverage_threshold_edge_reading_gap() -> None:
    assert BOILER_MIN_COVERAGE == 0.8
    # 100 quarters: exactly 80 covered is enough, 79 is not.
    price = [0.2] * 100
    ok = [1.0] * 80 + [None] * 20
    assert boiler_day_cost(ok, price, 100)[0] == pytest.approx(80.0)
    assert boiler_day_cost([1.0] * 79 + [None] * 21, price, 100) == NONE3


def test_coverage_threshold_96_quarters_needs_77() -> None:
    """0.8 x 96 = 76.8: 77 covered quarters are usable, 76 are not."""
    price = [0.2] * 96
    assert boiler_day_cost([1.0] * 77 + [None] * 19, price, 96)[0] == pytest.approx(77)
    assert boiler_day_cost([1.0] * 76 + [None] * 20, price, 96) == NONE3


def test_coverage_threshold_edge_price_gap() -> None:
    kwh = [1.0] * 100
    assert boiler_day_cost(kwh, [0.2] * 80 + [None] * 20, 100)[1] == pytest.approx(16.0)
    assert boiler_day_cost(kwh, [0.2] * 79 + [None] * 21, 100) == NONE3


def test_gap_quarters_are_left_out_of_all_sums() -> None:
    kwh = [1.0] * 90 + [None] * 6
    price = [0.1] * 48 + [0.3] * 48
    k, c, f = boiler_day_cost(kwh, price, 96)
    assert k == pytest.approx(90.0)
    assert c == pytest.approx(48 * 0.1 + 42 * 0.3)
    assert f == pytest.approx(90.0 * 0.2)


@pytest.mark.parametrize(
    ("kwh", "price"),
    [
        (None, [0.2] * 96),
        ([], [0.2] * 96),
        ([1.0] * 96, None),
        ([1.0] * 96, [None] * 96),
    ],
)
def test_missing_series_or_prices_are_none_never_zero(kwh, price) -> None:
    assert boiler_day_cost(kwh, price, 96) == NONE3


def test_short_series_counts_as_missing_quarters() -> None:
    assert boiler_day_cost([1.0] * 50, [0.2] * 96, 96) == NONE3


def test_row_fields_round_trip_and_stay_out_of_required() -> None:
    for name in ("boiler_kwh", "boiler_cost_eur", "boiler_flat_cost_eur"):
        assert name in EXTRA_FIELDS
        assert name not in NUMERIC_FIELDS
        assert name not in REQUIRED_FIELDS
    row = build_day_row(
        "2026-12-01",
        "x",
        None,
        None,
        "",
        None,
        None,
        None,
        boiler_kwh=1.5,
        boiler_cost_eur=0.3,
        boiler_flat_cost_eur=0.4,
    )
    back = decode_row(encode_row(row))
    assert (back.boiler_kwh, back.boiler_cost_eur, back.boiler_flat_cost_eur) == (
        1.5,
        0.3,
        0.4,
    )
    legacy = {k: v for k, v in encode_row(row).items() if not k.startswith("boiler")}
    old = decode_row(legacy)
    assert old.boiler_kwh is None and old.complete == back.complete


def test_coordinator_settlement_helper_uses_the_price_store() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.coordinator import _boiler_day_settlement

    prices = [0.1, 0.3] * 48
    coordinator = SimpleNamespace(
        _prices_for_day=lambda _day, count: (prices[:count], prices[:count], "s")
    )
    record = SimpleNamespace(
        interval_count=96,
        role_kwh={"boiler": [1.0] * 96},
        boiler_planned_kwh=[0.5] * 96,
    )
    got = _boiler_day_settlement(coordinator, record, date(2026, 12, 1))
    assert got is not None
    assert got["planned_eur"] == pytest.approx(0.5 * sum(prices))
    assert got["measured_eur"] == pytest.approx(sum(prices))
    assert got["delta_eur"] == pytest.approx(0.5 * sum(prices))
    assert got["reference"] == "reference_measured"
    # Without a stored plan, prices or coverage the day carries a reason.
    record.boiler_planned_kwh = None
    assert _boiler_day_settlement(coordinator, record, date(2026, 12, 1)) == {
        "coverage": None,
        "reason": "no_plan",
    }
    record.boiler_planned_kwh = [None] * 96
    assert _boiler_day_settlement(coordinator, record, date(2026, 12, 1)) == {
        "coverage": None,
        "reason": "no_coverage",
    }
    record.boiler_planned_kwh = [0.5] * 96
    coordinator._prices_for_day = lambda *_a: None
    assert _boiler_day_settlement(coordinator, record, date(2026, 12, 1)) == {
        "coverage": None,
        "reason": "no_prices",
    }


def test_settlement_dict_round_trips_through_the_day_row() -> None:
    settlement = {
        "planned_kwh": 1.0,
        "delta_eur": -0.1,
        "reference": "reference_measured",
    }
    row = build_day_row(
        "2026-12-01",
        "v",
        None,
        None,
        "x",
        None,
        None,
        None,
        boiler_settlement=settlement,
    )
    assert row.boiler_settlement == settlement
    assert decode_row(encode_row(row)).boiler_settlement == settlement
