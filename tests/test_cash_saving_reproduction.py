"""finance_days.cash_saving_reproduction (#4912). Invented data only."""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    FinanceDay,
    encode_row,
)

DAY = "2030-01-10"


def _quarters(n: int = 96) -> list[dict[str, Any]]:
    # Alternating import and export quarters, never both in one quarter.
    return [
        {
            "grid_net_kwh": 0.3 if i % 2 == 0 else -0.2,
            "price": 0.30,
            "export_price_eur_kwh": 0.05,
        }
        for i in range(n)
    ]


def _cost(quarters: list[dict[str, Any]]) -> float:
    return sum(
        q["price"] * max(q["grid_net_kwh"], 0)
        - q["export_price_eur_kwh"] * max(-q["grid_net_kwh"], 0)
        for q in quarters
    )


def _block(quarters, **fields):
    store = SimpleNamespace(
        get_day=lambda d: {"quarter_history": {"quarters": quarters}}
    )
    coord = SimpleNamespace(evidence_store=store)
    rows = [encode_row(FinanceDay(date=DAY, **fields))]
    return diag._cash_saving_reproduction_block(coord, {"rows": rows})


def _fields(quarters, **extra):
    cwb, offset = 6.41, 0.37
    base = {
        "cost_without_battery_eur": cwb,
        "load_basis_offset_eur": offset,
        "cash_saving_eur": round(cwb - _cost(quarters) + offset, 4),
    }
    base.update(extra)
    return base


def test_reproduces_stored_value() -> None:
    q = _quarters()
    day = _block(q, **_fields(q))["days"][0]
    assert day["reason"] is None
    assert day["reproduced_cash_saving_eur"] == pytest.approx(
        day["stored_cash_saving_eur"], abs=1e-4
    )
    assert day["difference_eur"] == pytest.approx(0, abs=1e-4)
    assert day["quarters_used"] == 96
    assert day["quarters_expected"] == 96


def test_ev_kwh_is_separate_and_changes_nothing_else() -> None:
    q = _quarters()
    a = _block(q, **_fields(q))["days"][0]
    b = _block(q, **_fields(q, ev_kwh=12.5))["days"][0]
    assert b["ev_kwh"] == 12.5
    assert {k: v for k, v in a.items() if k != "ev_kwh"} == {
        k: v for k, v in b.items() if k != "ev_kwh"
    }


@pytest.mark.parametrize("breakage", ["net", "price", "export_price", "few"])
def test_missing_quarter_input_is_none_with_reason(breakage) -> None:
    q = _quarters()
    fields = _fields(q)
    if breakage == "net":
        q[3]["grid_net_kwh"] = None
    elif breakage == "price":
        q[0]["price"] = None
    elif breakage == "export_price":
        q[1]["export_price_eur_kwh"] = None
    else:
        q = q[:10]
    day = _block(q, **fields)["days"][0]
    assert day["reproduced_cash_saving_eur"] is None
    assert day["difference_eur"] is None
    assert day["reason"]


@pytest.mark.parametrize(
    "name", ["cost_without_battery_eur", "load_basis_offset_eur", "cash_saving_eur"]
)
def test_none_stored_input_is_none_with_reason(name) -> None:
    q = _quarters()
    day = _block(q, **_fields(q, **{name: None}))["days"][0]
    assert day["reproduced_cash_saving_eur"] is None
    assert day["difference_eur"] is None
    assert name in day["reason"]


def test_off_by_half_euro_is_reported_without_cause() -> None:
    q = _quarters()
    fields = _fields(q)
    fields["cash_saving_eur"] += 0.5
    block = _block(q, **fields)
    day = block["days"][0]
    assert day["difference_eur"] == pytest.approx(0.5, abs=1e-4)
    assert day["reason"] is None
    assert "not explained" in block["note"]


def test_no_rows_and_no_store_never_raise() -> None:
    coord = SimpleNamespace()
    assert diag._cash_saving_reproduction_block(coord, {})["reason"]
    rows = [encode_row(FinanceDay(date=DAY, cash_saving_eur=1.0))]
    day = diag._cash_saving_reproduction_block(coord, {"rows": rows})["days"][0]
    assert day["reproduced_cash_saving_eur"] is None
    assert day["reason"]


def test_net_source_split_and_price_estimated_counts() -> None:
    q = _quarters()
    for i, row in enumerate(q):
        row["grid_net_source"] = ["p1_integral", "sample_mean", "weird", None][i % 4]
    q[0]["price_estimated"] = True
    q[5]["price_estimated"] = True
    q[6]["price_estimated"] = False
    day = _block(q, **_fields(q))["days"][0]
    split = day["quarters_by_net_source"]
    assert split["p1_integral"]["quarters"] == 24
    assert split["sample_mean"]["quarters"] == 24
    assert split["unknown"]["quarters"] == 48
    assert sum(v["cost_eur"] for v in split.values()) == pytest.approx(
        day["quarter_cash_cost_eur"], abs=1e-3
    )
    # i % 4 == 0 are import quarters of p1_integral: 24 * 0.3 * 0.30
    assert split["p1_integral"]["cost_eur"] == pytest.approx(24 * 0.09, abs=1e-3)
    assert day["price_estimated_quarters"] == 2
    assert day["gap_quarters"] is None
    assert day["gap_quarters_reason"] == "no_gap_marker_in_quarter_rows"
    assert day["netting_quarters"] is None
    assert day["netting_quarters_reason"] == "no_import_export_split_in_quarter_rows"


def test_partial_view_on_day_with_missing_nets_keeps_strict_null() -> None:
    q = _quarters()
    fields = _fields(q)
    for row in q[:50]:
        row["grid_net_kwh"] = None
    q[60]["price"] = None  # import quarter without price
    q[61]["export_price_eur_kwh"] = None  # export quarter without price
    day = _block(q, **fields)["days"][0]
    assert day["reason"] == "quarter_without_grid_net_kwh"
    assert day["reproduced_cash_saving_eur"] is None
    assert day["difference_eur"] is None
    assert day["quarters_missing_net"] == 50
    assert day["quarters_missing_price"] == 2
    assert day["partial_quarters_used"] == 44
    assert day["partial_quarter_cash_cost_eur"] == pytest.approx(
        _cost(
            [
                r
                for r in q[50:]
                if r["price"] is not None and r["export_price_eur_kwh"] is not None
            ]
        ),
        abs=1e-4,
    )


def test_too_few_quarters_fills_partial_view_only() -> None:
    q = _quarters()[:10]
    day = _block(q, **_fields(q))["days"][0]
    assert day["reason"] == "too_few_quarters"
    assert day["reproduced_cash_saving_eur"] is None
    assert day["partial_quarters_used"] == 10
    assert day["quarters_missing_net"] == 0


def test_new_fields_null_without_quarter_history_or_store() -> None:
    day = _block(None, **_fields(_quarters()))["days"][0]
    assert day["reason"] == "no_quarter_history"
    for key in (
        "quarters_by_net_source",
        "price_estimated_quarters",
        "quarters_missing_net",
        "quarters_missing_price",
        "partial_quarter_cash_cost_eur",
        "partial_quarters_used",
    ):
        assert day[key] is None
    coord = SimpleNamespace()
    rows = [encode_row(FinanceDay(date=DAY, cash_saving_eur=1.0))]
    day = diag._cash_saving_reproduction_block(coord, {"rows": rows})["days"][0]
    assert day["partial_quarters_used"] is None


def test_bucket_costs_sum_to_quarter_cost_with_awkward_prices() -> None:
    # Seeded awkward values: per-bucket rounding alone breaks the identity.
    rng = random.Random(1)
    q = [
        {
            "grid_net_kwh": rng.uniform(-1, 1),
            "price": rng.uniform(0.05, 0.4),
            "export_price_eur_kwh": rng.uniform(0, 0.15),
            "grid_net_source": ["p1_integral", "sample_mean", None][i % 3],
        }
        for i in range(96)
    ]
    day = _block(q, **_fields(q))["days"][0]
    total = sum(v["cost_eur"] for v in day["quarters_by_net_source"].values())
    assert abs(total - day["quarter_cash_cost_eur"]) < 1e-9
    assert sum(v["quarters"] for v in day["quarters_by_net_source"].values()) == 96


def test_complete_day_partial_equals_strict() -> None:
    q = _quarters()
    day = _block(q, **_fields(q))["days"][0]
    assert day["quarters_missing_net"] == 0
    assert day["quarters_missing_price"] == 0
    assert day["partial_quarters_used"] == day["quarters_used"] == 96
    assert day["partial_quarter_cash_cost_eur"] == day["quarter_cash_cost_eur"]


def test_missing_price_counted_apart_from_missing_net() -> None:
    q = _quarters()
    fields = _fields(q)
    q[0]["price"] = None
    q[1]["export_price_eur_kwh"] = None
    q[2]["grid_net_kwh"] = None
    day = _block(q, **fields)["days"][0]
    assert day["quarters_missing_net"] == 1
    assert day["quarters_missing_price"] == 2
    assert day["partial_quarters_used"] == 93


@pytest.mark.parametrize("breakage", ["net", "price", "few"])
def test_split_is_null_on_day_without_strict_cost(breakage) -> None:
    q = _quarters()
    fields = _fields(q)
    q[3]["price_estimated"] = True
    if breakage == "net":
        q[4]["grid_net_kwh"] = None
    elif breakage == "price":
        q[0]["price"] = None
    else:
        q = q[:10]
    day = _block(q, **fields)["days"][0]
    assert day["reason"]
    assert day["quarters_by_net_source"] is None
    assert day["price_estimated_quarters"] is None
    assert day["partial_quarters_used"] is not None
