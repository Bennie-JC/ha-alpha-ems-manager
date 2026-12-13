"""Annual cost simulator: invented household and invented prices only."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from custom_components.alpha_ems_manager.ems.comparison import (
    netting_credit,
    simulate_annual_cost,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Source,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    CONFIRMED,
    UNCONFIRMED,
    RuleSet,
    RuleValue,
    YearRules,
)

N = 365 * 96
IMPORT = [3500.0 / N] * N
EXPORT = [1200.0 / N] * N
MARKET = [0.10] * N
YEARS = [2030] * N
VAT = 0.21


def _rules(
    tax_status=CONFIRMED, reduction=0.0, netting_ends=date(2000, 1, 1), tax=0.05
):
    year = YearRules(
        2030,
        RuleValue(tax, tax_status, "invented"),
        RuleValue(reduction, CONFIRMED if reduction is not None else UNCONFIRMED, ""),
    )
    return RuleSet((year,), RuleValue(VAT, CONFIRMED, "invented"), netting_ends)


def comp(kind, value, *, incl=True, condition=None, confirmed=True):
    return Component(kind, value, "eur", incl, condition, confirmed, None)


def profile(*components, double_tax="no"):
    return Profile(
        "demo",
        "flat",
        date(2030, 1, 1),
        None,
        1,
        Source("https://example.invalid", date(2030, 1, 2), date(2030, 1, 1)),
        "quarter",
        double_tax,
        tuple(components),
    )


def run(prof, **kw):
    kw.setdefault("rule_set", _rules())
    return simulate_annual_cost(
        prof,
        local_date=date(2030, 6, 1),
        market=MARKET,
        import_kwh=IMPORT,
        export_kwh=EXPORT,
        years=YEARS,
        **kw,
    )


def by_name(result):
    return {c.name: c for c in result.components}


def test_household_total_matches_hand_computation() -> None:
    prof = profile(
        comp("purchase_markup", 0.02, incl=False),
        comp("feed_in_markup", 0.01),
        comp("fixed_monthly", 5.0),
    )
    r = run(prof)
    imp = -3500 * (0.10 + 0.05) * 1.21 - 3500 * 0.02 * 1.21
    exp = 1200 * 0.10 + 1200 * 0.01
    fixed = -12 * 5.0
    assert r.total_low == pytest.approx(imp + exp + fixed)
    assert r.total_high == pytest.approx(r.total_low)
    assert r.provisional is False


def test_fixed_monthly_added_once_per_month_not_per_kwh() -> None:
    base = run(profile())
    with_fixed = run(profile(comp("fixed_monthly", 4.0)))
    assert with_fixed.total_low - base.total_low == pytest.approx(-48.0)
    assert by_name(with_fixed)["fixed_monthly"].low == pytest.approx(-48.0)


def test_vat_flag_per_component() -> None:
    comps = [
        comp("fixed_monthly", 10.0, incl=False),
        comp("feed_in_bonus", 0.02, incl=False),
        comp("feed_in_fee_fixed_month", 1.0, incl=True),
    ]
    r = by_name(run(profile(*comps)))
    assert r["fixed_monthly"].low == pytest.approx(-120 * 1.21)
    assert r["feed_in_bonus"].low == pytest.approx(1200 * 0.02 * 1.21)
    assert r["feed_in_fee_fixed_month"].low == pytest.approx(-12.0)


def test_unconfirmed_bonus_adds_nothing_to_low() -> None:
    prof = profile(comp("feed_in_bonus", 0.03, condition="slim"))
    r = run(prof)
    b = by_name(r)["feed_in_bonus"]
    assert b.status == UNCONFIRMED
    assert b.low == 0.0
    assert b.high == pytest.approx(1200 * 0.03)
    assert r.total_low < r.total_high
    assert r.provisional is True
    ok = by_name(run(prof, confirmed_conditions={"slim"}))["feed_in_bonus"]
    assert ok.status == CONFIRMED
    assert ok.low == ok.high == pytest.approx(36.0)


def test_unconfirmed_registry_cost_spans_zero_to_cost() -> None:
    r = by_name(run(profile(comp("fixed_monthly", 3.0, confirmed=False))))
    assert r["fixed_monthly"].low == pytest.approx(-36.0)
    assert r["fixed_monthly"].high == 0.0


def test_negative_feed_in_markup_is_a_deduction() -> None:
    r = by_name(run(profile(comp("feed_in_markup", -0.02))))
    assert r["feed_in_markup"].low == pytest.approx(-24.0)


def _double_tax_profile(state):
    return profile(comp("feed_in_bonus", 0.05, condition="batt"), double_tax=state)


def test_double_tax_yes_excludes_overlapping_bonus() -> None:
    r = run(
        _double_tax_profile("yes"),
        confirmed_conditions={"batt"},
        overlapping_conditions={"batt"},
        battery_double_tax_correction_eur=100.0,
    )
    c = by_name(r)
    assert c["feed_in_bonus"].status == "excluded"
    assert c["battery_double_tax_correction"].low == 100.0
    base = run(profile())
    assert r.total_low - base.total_low == pytest.approx(100.0)


def test_double_tax_unknown_returns_both_outcomes() -> None:
    kw = {
        "confirmed_conditions": {"batt"},
        "overlapping_conditions": {"batt"},
        "battery_double_tax_correction_eur": 100.0,
    }
    base = run(profile()).total_low
    r = run(_double_tax_profile("unknown"), **kw)
    # outcomes: correction only (+100) or bonus only (+60); never both
    assert r.total_high - base == pytest.approx(100.0)
    assert r.total_low - base == pytest.approx(60.0)
    assert r.provisional is True
    no = run(_double_tax_profile("no"), **kw)
    assert no.total_low - base == pytest.approx(60.0)


def test_netting_credit_is_separate_yearly_line() -> None:
    prof = profile()
    ended = run(prof)
    assert "netting_credit" not in by_name(ended)
    active = run(prof, rule_set=_rules(netting_ends=date(2031, 1, 1)))
    credit = by_name(active)["netting_credit"]
    imp_price = [(0.10 + 0.05) * 1.21] * N
    expected = netting_credit(YEARS, IMPORT, EXPORT, imp_price, MARKET)
    assert credit.low == credit.high == pytest.approx(expected)
    assert expected == pytest.approx(1200 * (0.15 * 1.21 - 0.10))
    assert active.total_low - ended.total_low == pytest.approx(expected)


def test_range_when_unconfirmed_and_point_when_confirmed() -> None:
    r = run(
        profile(),
        rule_set=_rules(tax_status=UNCONFIRMED),
    )
    assert by_name(r)["energy_tax"].status == UNCONFIRMED
    assert r.provisional is True
    r2 = run(
        profile(),
        rule_set=_rules(tax_status=UNCONFIRMED),
        energy_tax_alt_eur_kwh=0.04,
    )
    assert r2.total_low < r2.total_high
    assert r2.total_high - r2.total_low == pytest.approx(3500 * 0.01 * 1.21)
    assert run(profile()).total_low == run(profile()).total_high


def test_tax_reduction_unknown_is_not_counted_but_flagged() -> None:
    r = run(profile(), rule_set=_rules(reduction=None))
    c = by_name(r)["tax_reduction"]
    assert c.low == c.high == 0.0
    assert c.status == UNCONFIRMED
    known = by_name(run(profile(), rule_set=_rules(reduction=500.0)))
    assert known["tax_reduction"].low == pytest.approx(500 * 1.21)


def test_any_quarter_count_and_length_check() -> None:
    r = simulate_annual_cost(
        profile(),
        local_date=date(2030, 3, 30),
        market=[0.1] * 92,
        import_kwh=[1.0] * 92,
        export_kwh=[0.0] * 92,
        years=[2030] * 92,
        rule_set=_rules(),
    )
    assert by_name(r)["market_import"].low == pytest.approx(-92 * 0.1 * 1.21)
    with pytest.raises(ValueError, match="same length"):
        simulate_annual_cost(
            profile(),
            local_date=date(2030, 3, 30),
            market=[0.1] * 3,
            import_kwh=[1.0] * 2,
            export_kwh=[0.0] * 3,
            years=[2030] * 3,
            rule_set=_rules(),
        )


def test_components_carry_source_date_and_totals_only() -> None:
    r = run(profile(comp("fixed_monthly", 1.0)))
    assert by_name(r)["fixed_monthly"].source_date == date(2030, 1, 1)
    assert all(isinstance(c.low, float) for c in r.components)


def _boundary_run(dates, **kw):
    n = len(dates)
    imp, exp, mkt = [2.0] * n, [1.0] * n, [0.10] * n
    rules = _rules(netting_ends=date(2027, 1, 1))
    res = simulate_annual_cost(
        profile(),
        local_date=date(2030, 6, 1),
        market=mkt,
        import_kwh=imp,
        export_kwh=exp,
        years=[d.year for d in dates],
        quarter_dates=dates,
        rule_set=rules,
        **kw,
    )
    return res, imp, exp, mkt


def _expected_credit(years, imp, exp, mkt):
    imp_price = [(m + 0.05) * (1.0 + VAT) for m in mkt]
    return netting_credit(years, imp, exp, imp_price, mkt)


def test_series_crossing_the_end_date_nets_only_the_earlier_quarter() -> None:
    dates = [date(2026, 12, 31), date(2027, 1, 1)]
    res, imp, exp, mkt = _boundary_run(dates)
    expected = _expected_credit([2026], imp[:1], exp[:1], mkt[:1])
    assert expected != 0.0
    assert by_name(res)["netting_credit"].low == pytest.approx(expected)


def test_series_before_the_end_date_matches_the_whole_series_switch() -> None:
    dates = [date(2026, 3, 1), date(2026, 12, 31)]
    res, imp, exp, mkt = _boundary_run(dates)
    old = simulate_annual_cost(
        profile(),
        local_date=date(2026, 6, 1),
        market=mkt,
        import_kwh=imp,
        export_kwh=exp,
        years=[2026, 2026],
        rule_set=_rules(netting_ends=date(2027, 1, 1)),
    )
    assert by_name(res)["netting_credit"].low == pytest.approx(
        by_name(old)["netting_credit"].low
    )
    assert res.total_low == pytest.approx(old.total_low)


def test_series_on_or_after_the_end_date_has_no_netting_component() -> None:
    res, *_ = _boundary_run([date(2027, 1, 1), date(2027, 2, 1)])
    assert "netting_credit" not in by_name(res)


def test_multi_month_series_nets_only_the_2026_quarters() -> None:
    dates = [date(2026, 11, 1)] * 3 + [date(2026, 12, 15)] * 2
    dates += [date(2027, 1, 10)] * 4 + [date(2027, 2, 20)] * 3
    res, imp, exp, mkt = _boundary_run(dates)
    expected = _expected_credit([2026] * 5, imp[:5], exp[:5], mkt[:5])
    assert by_name(res)["netting_credit"].low == pytest.approx(expected)


def test_quarter_dates_length_is_checked() -> None:
    with pytest.raises(ValueError, match="same length"):
        simulate_annual_cost(
            profile(),
            local_date=date(2030, 6, 1),
            market=[0.1, 0.1],
            import_kwh=[1.0, 1.0],
            export_kwh=[1.0, 1.0],
            years=[2026, 2026],
            quarter_dates=[date(2026, 1, 1)],
            rule_set=_rules(),
        )


def test_unset_energy_tax_is_never_priced_as_zero() -> None:
    unset = _rules(tax=None, tax_status=UNCONFIRMED)
    with pytest.raises(ValueError, match="energy tax is not known"):
        run(profile(), rule_set=unset)
    r = run(profile(), rule_set=unset, energy_tax_alt_eur_kwh=0.04)
    c = by_name(r)["energy_tax"]
    assert c.status == UNCONFIRMED
    assert c.low == c.high == pytest.approx(-3500 * 0.04 * 1.21)


def _unit_comp(kind, value, unit, **kw):
    return replace(comp(kind, value, incl=False, **kw), unit=unit)


def test_fraction_bonus_is_a_share_of_export_market_value() -> None:
    export_market = sum(e * m for e, m in zip(EXPORT, MARKET, strict=True))
    prof = profile(_unit_comp("feed_in_bonus", 0.1, "fraction"))
    c = by_name(run(prof))["feed_in_bonus"]
    assert c.low == c.high == pytest.approx(0.1 * export_market)
    assert c.status == "confirmed"


def test_fraction_markup_is_a_floor_on_the_feed_in_price() -> None:
    prof = profile(
        _unit_comp("feed_in_markup", 0.5, "fraction_of_supply_tariff"),
        _unit_comp("feed_in_fee_per_kwh", 0.06, "eur_per_kwh"),
    )
    base = 0.06 * (1 + VAT)  # the simulator prices excl-VAT EUR/kWh incl. VAT
    expected = sum(
        e * (max(0.0, 0.5 * m - (m - base)) if m > 0 else 0.0)
        for e, m in zip(EXPORT, MARKET, strict=True)
    )
    c = by_name(run(prof))["feed_in_markup"]
    assert c.low == c.high == pytest.approx(expected)
    assert c.status == "confirmed"


def test_fraction_markup_floor_is_zero_when_the_price_is_above_it() -> None:
    prof = profile(_unit_comp("feed_in_markup", 0.5, "fraction_of_supply_tariff"))
    c = by_name(run(prof))["feed_in_markup"]
    assert c.low == c.high == 0.0


def test_unconfirmed_fraction_bonus_spans_zero_to_amount() -> None:
    prof = profile(_unit_comp("feed_in_bonus", 0.1, "fraction", confirmed=False))
    c = by_name(run(prof))["feed_in_bonus"]
    assert c.low == 0.0 and c.high > 0.0 and c.status == "unconfirmed"


def test_fraction_bonus_excluded_by_double_tax_overlap() -> None:
    prof = profile(
        _unit_comp("feed_in_bonus", 0.1, "fraction", condition="app"),
        double_tax="yes",
    )
    c = by_name(run(prof, overlapping_conditions={"app"}))["feed_in_bonus"]
    assert (c.low, c.high, c.status) == (0.0, 0.0, "excluded")


def test_other_units_keep_eur_per_kwh_behaviour() -> None:
    prof = profile(_unit_comp("feed_in_bonus", 0.02, "eur_per_kwh"))
    c = by_name(run(prof))["feed_in_bonus"]
    assert c.low == pytest.approx(sum(EXPORT) * 0.02 * (1 + VAT))


def test_calculator_and_simulator_agree_on_the_floored_feed_in_price() -> None:
    from datetime import UTC, datetime, timedelta
    from zoneinfo import ZoneInfo

    from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
        supplier_quarter_tariffs,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_registry,
        profile_at,
    )

    def comp_dict(kind, value, unit):
        return {
            "kind": kind,
            "value": value,
            "unit": unit,
            "incl_vat": True,
            "condition": None,
            "confirmed": True,
            "note": None,
        }

    reg = load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2030-01-01T00:00:00+00:00",
            "profiles": [
                {
                    "supplier_id": "demo",
                    "contract_id": "dyn",
                    "valid_from": "2030-01-01",
                    "valid_to": None,
                    "version": 1,
                    "source": {
                        "url": "https://example.invalid/t",
                        "retrieved_at": "2030-01-01",
                        "doc_date": None,
                    },
                    "resolution": "quarter",
                    "battery_double_tax": "no",
                    "components": [
                        comp_dict("feed_in_markup", 0.5, "fraction_of_supply_tariff"),
                        comp_dict("feed_in_fee_per_kwh", 0.06, "eur_per_kwh"),
                    ],
                }
            ],
        }
    )
    market = [0.10, 0.30, 0.0, -0.05, 0.12, 0.20]
    export = [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    tz = ZoneInfo("Europe/Amsterdam")
    t0 = datetime(2030, 6, 1, tzinfo=UTC)
    starts = [t0 + timedelta(minutes=15 * i) for i in range(len(market))]
    tariffs = supplier_quarter_tariffs(
        market, starts, reg, "demo", "dyn", tz, energy_tax_excl=0.1, vat=VAT
    )
    calc_income = sum(t.net_feed_in * e for t, e in zip(tariffs, export, strict=True))
    prof = profile_at(reg, "demo", "dyn", date(2030, 6, 1))
    res = simulate_annual_cost(
        prof,
        local_date=date(2030, 6, 1),
        market=market,
        import_kwh=[0.0] * len(market),
        export_kwh=export,
        years=[2030] * len(market),
        rule_set=_rules(),
    )
    parts = by_name(res)
    sim_income = (
        parts["market_export"].low
        + parts["feed_in_markup"].low
        + parts["feed_in_fee_per_kwh"].low
    )
    assert sim_income == pytest.approx(calc_income)
