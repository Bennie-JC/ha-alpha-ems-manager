"""Sensitivity module: invented series and invented tariff values only."""

from __future__ import annotations

import dataclasses
from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.comparison import (
    ContractCase,
    conflict_sensitivity,
    scale_volatility,
    simulate_annual_cost,
    volatility_sensitivity,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Source,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    CONFIRMED,
    RuleSet,
    RuleValue,
    YearRules,
)

VAT = 0.21
LOCAL = date(2030, 6, 1)
RULES = RuleSet(
    (YearRules(2030, RuleValue(0.05, CONFIRMED, "x"), RuleValue(0.0, CONFIRMED, "x")),),
    RuleValue(VAT, CONFIRMED, "x"),
    date(2000, 1, 1),
)


def make_market(n: int) -> list[float]:
    return [0.05 + 0.10 * ((i * 7) % 10) / 9 for i in range(n)]


def comp(kind, value, *, confirmed=True):
    return Component(kind, value, "eur", True, None, confirmed, None)


def profile(*components):
    return Profile(
        "demo",
        "c",
        date(2030, 1, 1),
        None,
        1,
        Source("https://example.invalid", date(2030, 1, 2), date(2030, 1, 1)),
        "quarter",
        "no",
        tuple(components),
    )


def flows(n: int, market: list[float], *, import_total=3000.0, export_total=1000.0):
    """Import at cheap quarters, export at dear quarters (battery-like)."""
    mean = sum(market) / n
    imp = [(import_total / n) * (1.3 if m < mean else 0.7) for m in market]
    exp = [(export_total / n) * (0.7 if m < mean else 1.3) for m in market]
    return imp, exp


def case(prof, n, market, *, flat=False):
    if flat:
        return ContractCase(prof, [3000.0 / n] * n, [1000.0 / n] * n)
    imp, exp = flows(n, market)
    return ContractCase(prof, imp, exp)


def run(contracts, n, market, **kw):
    return volatility_sensitivity(
        contracts,
        local_date=LOCAL,
        market=market,
        years=[2030] * n,
        rule_set=RULES,
        **kw,
    )


def test_factor_one_equals_base_simulator_result() -> None:
    n = 200
    market = make_market(n)
    c = case(profile(comp("purchase_markup", 0.02)), n, market)
    base = simulate_annual_cost(
        c.profile,
        local_date=LOCAL,
        market=market,
        import_kwh=c.import_kwh,
        export_kwh=c.export_kwh,
        years=[2030] * n,
        rule_set=RULES,
    )
    row = {r.label: r for r in run({"a": c}, n, market)["a"]}["x1"]
    assert (row.low, row.high) == (base.total_low, base.total_high)


@pytest.mark.parametrize("factor", [0.0, 0.5, 1.0, 1.5, 3.0])
def test_scaled_series_keeps_mean(factor) -> None:
    market = make_market(97)
    scaled = scale_volatility(market, factor)
    assert sum(scaled) / 97 == pytest.approx(sum(market) / 97)
    assert len(scaled) == 97


def test_scaling_can_make_prices_negative() -> None:
    scaled = scale_volatility([0.01, 0.02, 0.30], 3.0)
    assert min(scaled) < 0


def test_contracts_swap_order_between_two_factors_without_ranking() -> None:
    n = 400
    market = make_market(n)
    # A: high fixed cost, low markup. B: no fixed cost, high markup.
    a_prof = profile(comp("purchase_markup", 0.005), comp("fixed_monthly", 12.0))
    b_prof = profile(comp("purchase_markup", 0.0365))
    # A dispatches with a strong price spread, B stays flat.
    contracts = {
        "a": case(a_prof, n, market),
        "b": case(b_prof, n, market, flat=True),
    }
    table = run(contracts, n, market, factors=(0.0, 2.0))
    a = {r.label: r for r in table["a"]}
    b = {r.label: r for r in table["b"]}
    assert (a["x0"].high < b["x0"].low) != (a["x2"].high < b["x2"].low)
    assert (a["x0"].low > b["x0"].high) != (a["x2"].low > b["x2"].high)
    fields = {f.name for f in dataclasses.fields(table["a"][0])}
    assert fields == {"label", "low", "high", "conflict"}


def test_conflicting_markup_gives_wider_range_than_confirmed() -> None:
    n = 100
    market = make_market(n)
    prof = profile(comp("purchase_markup", 0.018))
    contracts = {"conf": case(prof, n, market), "plain": case(prof, n, market)}
    table = conflict_sensitivity(
        contracts,
        {"conf": {"purchase_markup": [0.0248]}},
        local_date=LOCAL,
        market=market,
        years=[2030] * n,
        rule_set=RULES,
    )
    (conflicted,) = table["conf"]
    (confirmed,) = table["plain"]
    assert conflicted.conflict is True
    assert (conflicted.high - conflicted.low) > (confirmed.high - confirmed.low)
    assert confirmed.high - confirmed.low == pytest.approx(0.0)


def test_profile_without_conflict_values_reports_conflict_false() -> None:
    n = 50
    market = make_market(n)
    contracts = {"a": case(profile(comp("purchase_markup", 0.02)), n, market)}
    for conflicts in ({}, {"a": {}}, {"a": {"purchase_markup": []}}):
        table = conflict_sensitivity(
            contracts,
            conflicts,
            local_date=LOCAL,
            market=market,
            years=[2030] * n,
            rule_set=RULES,
        )
        (row,) = table["a"]
        assert row.conflict is False
        assert row.low == row.high


def test_unknown_conflict_component_is_rejected() -> None:
    n = 10
    market = make_market(n)
    contracts = {"a": case(profile(comp("purchase_markup", 0.02)), n, market)}
    with pytest.raises(ValueError, match="unknown component"):
        conflict_sensitivity(
            contracts,
            {"a": {"fixed_monthly": [1.0]}},
            local_date=LOCAL,
            market=market,
            years=[2030] * n,
            rule_set=RULES,
        )


def test_output_size_independent_of_number_of_quarters() -> None:
    sizes = set()
    for n in (96, 35040):
        market = make_market(n)
        contracts = {"a": case(profile(comp("purchase_markup", 0.02)), n, market)}
        table = run(contracts, n, market)
        sizes.add(tuple(len(v) for v in table.values()))
    assert sizes == {(3,)}


NETTING_RULES = dataclasses.replace(RULES, netting_ends=date(2031, 1, 1))


def _flat_contracts(n):
    market = make_market(n)
    return market, {"a": case(profile(comp("purchase_markup", 0.02)), n, market)}


def test_volatility_passes_quarter_dates_to_the_simulator() -> None:
    n = 40
    market, contracts = _flat_contracts(n)
    base = {"local_date": LOCAL, "market": market, "years": [2030] * n}
    nets = volatility_sensitivity(contracts, rule_set=NETTING_RULES, **base)
    none = volatility_sensitivity(contracts, rule_set=RULES, **base)
    late = volatility_sensitivity(
        contracts,
        rule_set=NETTING_RULES,
        quarter_dates=[date(2031, 1, 1)] * n,
        **base,
    )
    assert nets["a"][0].low != none["a"][0].low
    assert late["a"] == none["a"]


def test_conflict_passes_quarter_dates_to_the_simulator() -> None:
    n = 40
    market, contracts = _flat_contracts(n)
    conflicts = {"a": {"purchase_markup": [0.03]}}
    base = {"local_date": LOCAL, "market": market, "years": [2030] * n}
    nets = conflict_sensitivity(contracts, conflicts, rule_set=NETTING_RULES, **base)
    none = conflict_sensitivity(contracts, conflicts, rule_set=RULES, **base)
    late = conflict_sensitivity(
        contracts,
        conflicts,
        rule_set=NETTING_RULES,
        quarter_dates=[date(2031, 1, 1)] * n,
        **base,
    )
    assert nets["a"][0].low != none["a"][0].low
    assert late["a"] == none["a"]
