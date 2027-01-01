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


def _prov(regime: str | None = POST) -> dict:
    values = dict.fromkeys(("bill_saving_eur", "net_return_eur"), -1.55)
    return {"regime": regime, "values": values, "incomplete_minutes": 3}


def test_today_is_published_in_its_own_regime_on_1_1() -> None:
    """31-12 is sealed (netting_2026), 1-1 runs (post_netting_2027): no dash."""
    attrs = flat_six_figures(_six("1-1"), _prov())
    assert attrs["six_figures_regime"] == NET
    assert attrs["today_net_return_eur"] == pytest.approx(-1.55)
    assert attrs["today_kind"] == "provisional"
    assert attrs["today_regime"] == POST
    assert "today_net_return_eur_reason" not in attrs
    # the sealed periods keep the 2026 values: regimes are never summed
    assert attrs["yesterday_net_return_eur"] == pytest.approx(1.0)
    assert attrs["lifetime_net_return_eur"] == pytest.approx(5.0)
    today = {r["figure"]: r for r in attrs["cells"] if r["scope"] == "today"}[
        "net_return_eur"
    ]
    assert (today["value"], today["kind"], today["reason_code"]) == (
        pytest.approx(-1.55),
        "provisional",
        None,
    )


def test_today_without_provisional_keeps_not_sealed_yet() -> None:
    attrs = flat_six_figures(_six("1-1"), None)
    assert attrs["today_net_return_eur"] is None
    assert attrs["today_net_return_eur_reason_code"] == "not_sealed_yet"
    assert "today_kind" not in attrs
    # a figure the provisional mapping does not carry stays a dash with reason
    partial = flat_six_figures(_six("1-1"), _prov())
    assert partial["today_solar_benefit_eur"] is None
    assert partial["today_solar_benefit_eur_reason_code"] == "not_sealed_yet"


def test_today_net_return_is_the_cash_result_of_the_running_day() -> None:
    """Same running-day source as the net-return card: realized, no SoC value."""
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.insight.accounting import NetReturn
    from custom_components.alpha_ems_manager.ems.insight.finance_cells import (
        provisional_today,
    )

    net = NetReturn(1.0, 2.0, -0.5, 0.3, 2.8)
    insight = SimpleNamespace(
        net_today=net,
        net_today_reset=datetime(2027, 1, 1, 6, 0, tzinfo=UTC),
        incomplete_minutes_today=0,
    )
    prov = provisional_today(insight, False, datetime(2027, 1, 1).date(), POST, UTC)
    assert prov["values"]["net_return_eur"] == pytest.approx(net.realized_eur)
    assert prov["values"]["net_return_eur"] != pytest.approx(net.total_eur)
    attrs = flat_six_figures(_six("1-1"), prov)
    assert attrs["today_net_return_eur"] == pytest.approx(2.5)
