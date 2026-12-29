"""Finance cell source model: source, kind and closed reason codes."""

from __future__ import annotations

from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.insight import finance_cells as fc
from custom_components.alpha_ems_manager.ems_runtime.missed import regime_of
from custom_components.alpha_ems_manager.sensor_provider import (
    SIX_FIGURE_NAMES,
    SIX_FIGURE_SCOPES,
)


def _six(figure=None, scope_reason=None, regime="netting_2026"):
    block = {
        n: dict(figure or {"value": 1.0, "reason": None}) for n in SIX_FIGURE_NAMES
    }
    return {
        s: {"by_regime": {regime: block}, "reason": scope_reason}
        for s in SIX_FIGURE_SCOPES
    }


def _cells(six, regime="netting_2026"):
    return fc.build_cells(six, regime, SIX_FIGURE_SCOPES, SIX_FIGURE_NAMES)


@pytest.mark.parametrize("scope", SIX_FIGURE_SCOPES)
def test_scope_to_source_kind_table(scope: str) -> None:
    rows = [r for r in _cells(_six()) if r["scope"] == scope]
    assert [r["figure"] for r in rows] == list(SIX_FIGURE_NAMES)
    expected = (
        ("day report", "realised")
        if scope in ("day", "yesterday")
        else ("stored period", "realised")
    )
    assert all((r["source"], r["kind"]) == expected for r in rows)
    assert all(
        set(r) == {"scope", "figure", "value", "source", "kind", "reason_code"}
        for r in rows
    )
    assert all(r["value"] == 1.0 and r["reason_code"] is None for r in rows)


def test_theoretical_regime_gets_theoretical_kind(monkeypatch) -> None:
    assert frozenset() == fc.THEORETICAL_REGIMES
    monkeypatch.setattr(fc, "THEORETICAL_REGIMES", frozenset({"fake_regime"}))
    rows = _cells(_six(regime="fake_regime"), "fake_regime")
    assert {r["kind"] for r in rows if r["scope"] != "today"} == {"theoretical"}
    assert {r["kind"] for r in rows if r["scope"] == "today"} == {"provisional"}


def test_every_regime_is_classified() -> None:
    regimes = {regime_of(date(2026, 6, 1)), regime_of(date(2027, 6, 1))}
    assert regimes == {"netting_2026", "post_netting_2027"}
    for regime in regimes:
        assert fc.source_kind("day", regime)[1] == "realised"


def test_reason_codes_closed_set() -> None:
    names = SIX_FIGURE_NAMES
    cases = {
        "no sealed day of the current regime": "no_sealed_day",
        None: "no_value",
        "no value": "no_value",
        "something else": "unmapped",
        "missing_input:nonsense": "unmapped",
        "missing_input:wear_cost_eur": "missing_input:wear_cost_eur",
    }
    for reason, code in cases.items():
        assert fc.reason_code(reason, "bill_saving_eur", names) == code
    assert (
        fc.reason_code("no_input", "wear_cost_eur", names)
        == "missing_input:wear_cost_eur"
    )
    assert fc.reason_code("no_input", "bogus", names) == "unmapped"
    assert (
        fc.reason_code("no_input", "wear_cost_eur", names, scope_level=True)
        == "unmapped"
    )
    six = _six({"value": None, "reason": "missing input: wear_eur"})
    six["month"] = {"by_regime": {}, "reason": "weird"}
    six["year"] = {"by_regime": {}, "reason": "no sealed day in this period"}
    for r in _cells(six):
        code = r["reason_code"]
        assert code in fc.FINANCE_CELL_REASON_CODES or (
            code.startswith(fc.MISSING_INPUT_PREFIX)
            and code[len(fc.MISSING_INPUT_PREFIX) :] in SIX_FIGURE_NAMES
        )
        if r["scope"] == "month":
            assert code == "unmapped"
        if r["scope"] == "year":
            assert code == "no_sealed_day"
        if r["scope"] == "day":
            assert code == f"missing_input:{r['figure']}"


def test_today_cells_not_sealed_yet() -> None:
    rows = [r for r in _cells(_six()) if r["scope"] == "today"]
    assert [r["figure"] for r in rows] == list(SIX_FIGURE_NAMES)
    for r in rows:
        assert r["value"] is None
        assert (r["source"], r["kind"], r["reason_code"]) == (
            "sensor",
            "provisional",
            "not_sealed_yet",
        )
