"""finance_days.cash_saving_reproduction (#4912). Invented data only."""

from __future__ import annotations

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
