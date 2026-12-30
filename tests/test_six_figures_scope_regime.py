"""Six-figure sensor: each scope picks its own regime (year boundary)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.sensor_provider import (
    SIX_FIGURE_NAMES,
    SIX_FIGURE_SCOPES,
    flat_six_figures,
)

NET = "netting_2026"
POST = "post_netting_2027"


def _block(value: float) -> dict:
    return {n: {"value": value, "unit": "EUR"} for n in SIX_FIGURE_NAMES}


def _scope(**regimes: float) -> dict:
    return {"by_regime": {r: _block(v) for r, v in regimes.items()}}


def _six(case: str) -> dict:
    """Synthetic ``six_figures`` output for 31-12, 1-1 and 2-1."""
    empty = {"reason": "no sealed day yet"}
    if case == "31-12":
        return {
            "day": empty,
            "yesterday": _scope(netting_2026=1.0),
            "month": _scope(netting_2026=2.0),
            "year": _scope(netting_2026=3.0),
            "last_month": _scope(netting_2026=4.0),
            "last_year": empty,
            "lifetime": _scope(netting_2026=5.0),
        }
    if case == "1-1":
        return {
            "day": empty,
            "yesterday": _scope(netting_2026=1.0),
            "month": empty,
            "year": empty,
            "last_month": _scope(netting_2026=4.0),
            "last_year": _scope(netting_2026=3.0),
            "lifetime": _scope(netting_2026=5.0),
        }
    return {
        "day": empty,
        "yesterday": _scope(post_netting_2027=1.5),
        "month": _scope(post_netting_2027=1.5),
        "year": _scope(post_netting_2027=1.5),
        "last_month": _scope(netting_2026=4.0),
        "last_year": _scope(netting_2026=3.0),
        "lifetime": {
            "by_regime": {NET: _block(5.0), POST: _block(1.5)},
        },
    }


def test_last_year_keeps_2026_value_after_new_year() -> None:
    """AC-1."""
    attrs = flat_six_figures(_six("2-1"))
    assert attrs["six_figures_regime"] == POST
    for name in SIX_FIGURE_NAMES:
        assert attrs[f"last_year_{name}"] == 3.0
        assert attrs[f"last_year_{NET}_{name}"] == 3.0
        assert attrs[f"last_month_{name}"] == 4.0
    assert attrs["last_year_regime"] == NET


def test_lifetime_takes_latest_regime_and_lists_both() -> None:
    """AC-2."""
    attrs = flat_six_figures(_six("2-1"))
    assert attrs["lifetime_regime"] == POST
    assert attrs["lifetime_regimes"] == [NET, POST]
    for name in SIX_FIGURE_NAMES:
        assert attrs[f"lifetime_{name}"] == 1.5
        assert attrs[f"lifetime_{NET}_{name}"] == 5.0
        assert attrs[f"lifetime_{POST}_{name}"] == 1.5


@pytest.mark.parametrize("case", ["31-12", "1-1", "2-1"])
def test_scope_regime_published_for_every_scope(case: str) -> None:
    """AC-3: every scope has the key; the global regime is unchanged."""
    six = _six(case)
    attrs = flat_six_figures(six)
    for scope in SIX_FIGURE_SCOPES:
        assert f"{scope}_regime" in attrs
        regs = list(six[scope].get("by_regime") or {})
        if len(regs) == 1:
            assert attrs[f"{scope}_regime"] == regs[0]
        elif not regs:
            assert attrs[f"{scope}_regime"] is None
    expected = {"31-12": NET, "1-1": NET, "2-1": POST}[case]
    assert attrs["six_figures_regime"] == expected


@pytest.mark.parametrize("case", ["31-12", "1-1", "2-1"])
def test_no_scope_loses_value_to_another_regime(case: str) -> None:
    """AC-4 and AC-5: a scope with a sealed day always publishes a value."""
    six = _six(case)
    attrs = flat_six_figures(six)
    for scope in SIX_FIGURE_SCOPES:
        by_regime = six[scope].get("by_regime") or {}
        for name in SIX_FIGURE_NAMES:
            if by_regime:
                assert attrs[f"{scope}_{name}"] is not None, (scope, name)
            else:
                assert attrs[f"{scope}_{name}"] is None
                assert attrs[f"{scope}_{name}_reason"]
            for reg, blk in by_regime.items():
                assert attrs[f"{scope}_{reg}_{name}"] == blk[name]["value"]


def test_today_keeps_using_published_regime() -> None:
    """The provisional today value is judged against ``six_figures_regime``."""
    attrs = flat_six_figures(_six("2-1"), None)
    assert attrs["today_net_return_eur"] is None
    assert attrs["six_figures_regime"] == POST
