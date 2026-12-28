"""Golden tests for the per-quarter supplier tariff calculator (invented data)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import from_options
from custom_components.alpha_ems_manager.ems.tariffs.all_in import AllInPriceService
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    TariffOptions,
    tax_at,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    DUTCH_RULES,
    rules_at,
    with_user_tax_reduction,
)

AMS = ZoneInfo("Europe/Amsterdam")
VAT = 0.21


def comp(kind, value, *, incl_vat=False, confirmed=True, condition=None):
    return {
        "kind": kind,
        "value": value,
        "unit": "eur_per_kwh",
        "incl_vat": incl_vat,
        "condition": condition,
        "confirmed": confirmed,
        "source_url": "https://example.invalid/proof",
        "source_date": "2026-11-01",
        "note": None,
    }


def profile(components, valid_from="2026-01-01", valid_to=None, version=1):
    return {
        "supplier_id": "demo",
        "contract_id": "dyn",
        "valid_from": valid_from,
        "valid_to": valid_to,
        "version": version,
        "source": {
            "url": "https://example.invalid/t",
            "retrieved_at": "2026-11-30",
            "doc_date": None,
        },
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": components,
    }


def registry(*profiles):
    return load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-12-01T08:00:00+00:00",
            "profiles": list(profiles),
        }
    )


def calc(reg, market, starts, tax=0.1, floor=None):
    return supplier_quarter_tariffs(
        market,
        starts,
        reg,
        "demo",
        "dyn",
        AMS,
        energy_tax_excl=tax,
        vat=VAT,
        export_floor=floor,
    )


def day_starts(local_date: date, tz=AMS):
    start = datetime(local_date.year, local_date.month, local_date.day, tzinfo=tz)
    end = start + timedelta(days=1)
    s = start.astimezone(UTC)
    e = datetime(*end.timetuple()[:3], tzinfo=tz).astimezone(UTC)
    out = []
    while s < e:
        out.append(s)
        s += timedelta(minutes=15)
    return out


BASE = [
    comp("purchase_markup", 0.02),
    comp("feed_in_markup", 0.01),
    comp("feed_in_fee_per_kwh", 0.004),
]


@pytest.mark.parametrize(
    ("m", "imp", "net"),
    [
        (0.10, (0.10 + 0.02 + 0.1) * 1.21, 0.10 + 0.01 - 0.004),
        (0.0, (0.02 + 0.1) * 1.21, 0.01 - 0.004),
        (-0.05, (-0.05 + 0.02 + 0.1) * 1.21, -0.05 + 0.01 - 0.004),
    ],
)
def test_golden_market_prices(m, imp, net):
    starts = day_starts(date(2026, 6, 1))[:1]
    [t] = calc(registry(profile(BASE)), [m], starts)
    assert t.import_price == pytest.approx(imp)
    assert t.net_feed_in == pytest.approx(net)
    assert t.earns is (net > 0)


def test_vat_inclusive_markup_divided_by_vat():
    reg = registry(profile([comp("purchase_markup", 0.0242, incl_vat=True)]))
    [t] = calc(reg, [0.1], day_starts(date(2026, 6, 1))[:1])
    assert t.import_price == pytest.approx((0.1 + 0.02 + 0.1) * 1.21)


def test_same_typed_override_is_21_percent_higher_when_stored_incl_vat():
    from custom_components.alpha_ems_manager.ems.tariffs.terms import (
        ProfileConfirmation,
        ProfileOverrides,
        UserTerms,
        resolve,
    )

    day = date(2026, 6, 1)
    base = registry(profile([comp("purchase_markup", 0.5, confirmed=False)]))
    base_profile = base.profiles[0]
    prices = {}
    for flag in (True, False):
        terms = UserTerms(
            profile_overrides=(
                ProfileOverrides(
                    1,
                    base_profile.valid_from,
                    (("purchase_markup", 0.0242),),
                    (("purchase_markup", flag),),
                ),
            ),
            confirmations=(ProfileConfirmation(1, base_profile.valid_from),),
        )
        resolved = resolve(base, terms, "demo", "dyn", day).profile
        reg = registry(
            profile(
                [
                    comp(
                        c.kind,
                        c.value,
                        incl_vat=c.incl_vat,
                        confirmed=c.confirmed,
                    )
                    for c in resolved.components
                ]
            )
        )
        [t] = calc(reg, [0.1], day_starts(day)[:1], tax=0.0)
        prices[flag] = t.import_price
    # incl. VAT: markup 0.0242 / 1.21 = 0.02 excl.; excl.: 0.0242 as typed.
    assert prices[True] == pytest.approx((0.1 + 0.02) * 1.21)
    assert prices[False] == pytest.approx((0.1 + 0.0242) * 1.21)
    assert prices[False] - prices[True] == pytest.approx(0.0042 * 1.21)


def test_bonus_only_when_confirmed():
    starts = day_starts(date(2026, 6, 1))[:1]
    conf = registry(profile([comp("feed_in_bonus", 0.03, condition="app")]))
    unconf = registry(
        profile([comp("feed_in_bonus", 0.03, condition="app", confirmed=False)])
    )
    assert calc(conf, [0.1], starts)[0].net_feed_in == pytest.approx(0.13)
    assert calc(unconf, [0.1], starts)[0].net_feed_in == pytest.approx(0.10)


def _unit(kind, unit, **kw):
    return {**comp(kind, 0.1, **kw), "unit": unit}


def test_confirmed_fraction_bonus_is_refused():
    starts = day_starts(date(2026, 6, 1))[:1]
    reg = registry(profile([_unit("feed_in_bonus", "fraction")]))
    with pytest.raises(ValueError, match="'fraction'"):
        calc(reg, [0.1], starts)


def _floor(frac, condition=None):
    return {
        **comp("feed_in_markup", frac, condition=condition),
        "unit": "fraction_of_supply_tariff",
    }


def _net(components, market):
    starts = day_starts(date(2026, 6, 1))[: len(market)]
    reg = registry(profile(components))
    return [t.net_feed_in for t in calc(reg, market, starts)]


def test_fraction_floor_lifts_a_price_below_it():
    # price without the floor: 0.10 - 0.06 = 0.04 < 0.5 * 0.10 = 0.05
    net = _net([_floor(0.5), comp("feed_in_fee_per_kwh", 0.06)], [0.10])
    assert net == [pytest.approx(0.05)]


def test_fraction_floor_inactive_above_it():
    # price without the floor: 0.10 + 0.01 = 0.11 > 0.05
    net = _net([_floor(0.5), comp("feed_in_markup", 0.01, condition="x")], [0.10])
    assert net == [pytest.approx(0.11)]


def test_fraction_floor_does_not_apply_at_zero_or_negative_market():
    net = _net([_floor(0.5), comp("feed_in_fee_per_kwh", 0.06)], [0.0, -0.20])
    assert net == [pytest.approx(-0.06), pytest.approx(-0.26)]


def test_fraction_floor_combines_with_eur_markup_and_export_floor():
    comps = [_floor(0.5), comp("feed_in_fee_per_kwh", 0.08)]
    # m=0.10: 0.02 < 0.05 -> 0.05; m=0.30: 0.22 > 0.15 -> 0.22
    assert _net(comps, [0.10, 0.30]) == [pytest.approx(0.05), pytest.approx(0.22)]
    starts = day_starts(date(2026, 6, 1))[:1]
    [t] = calc(registry(profile(comps)), [0.10], starts, floor=0.07)
    assert t.net_feed_in == pytest.approx(0.07)


def test_two_fraction_floors_use_only_the_largest():
    fee = comp("feed_in_fee_per_kwh", 0.08)
    market = [0.10, 0.30, 0.0, -0.05]
    expected = [
        pytest.approx(0.05),  # 0.02 lifted to 0.5 * 0.10, not to 0.04
        pytest.approx(0.22),  # above both floors
        pytest.approx(-0.08),  # no floor at m = 0
        pytest.approx(-0.13),  # no floor at m < 0
    ]
    # (kind, condition) must be unique per profile, so the second floor carries
    # a condition (the calculator does not gate on conditions).
    assert _net([_floor(0.4), _floor(0.5, "x"), fee], market) == expected
    assert _net([_floor(0.5), _floor(0.4, "x"), fee], market) == expected


def test_unconfirmed_floor_is_ignored_next_to_a_confirmed_one():
    unconfirmed = {**_floor(0.5, "x"), "confirmed": False}
    net = _net([_floor(0.4), unconfirmed, comp("feed_in_fee_per_kwh", 0.08)], [0.10])
    assert net == [pytest.approx(0.04)]


def test_unconfirmed_fraction_components_contribute_nothing():
    starts = day_starts(date(2026, 6, 1))[:1]
    reg = registry(
        profile(
            [
                _unit("feed_in_bonus", "fraction", confirmed=False),
                _unit("feed_in_markup", "fraction_of_supply_tariff", confirmed=False),
            ]
        )
    )
    assert calc(reg, [0.1], starts)[0].net_feed_in == pytest.approx(0.10)


def test_fixed_fees_kept_out_of_per_kwh():
    comps = [
        comp("fixed_monthly", 5.0),
        comp("feed_in_fee_fixed_month", 1.5),
    ]
    starts = day_starts(date(2026, 6, 1))[:1]
    [t] = calc(registry(profile(comps)), [0.1], starts)
    assert t.import_price == pytest.approx((0.1 + 0.1) * 1.21)
    assert t.net_feed_in == pytest.approx(0.1)
    assert t.fixed_monthly_eur == pytest.approx(6.05)
    assert t.feed_in_fixed_month_eur == pytest.approx(1.5)


def test_export_floor_and_earns_flag():
    starts = day_starts(date(2026, 6, 1))[:1]
    reg = registry(profile(BASE))
    [t] = calc(reg, [-0.2], starts, floor=-0.01)
    assert t.net_feed_in == -0.01
    assert t.earns is False


def test_tax_and_vat_applied_exactly_once():
    reg = registry(profile([]))
    starts = day_starts(date(2026, 6, 1))[:1]
    [zero] = calc(reg, [0.1], starts, tax=0.0)
    [taxed] = calc(reg, [0.1], starts, tax=0.09)
    assert zero.import_price == pytest.approx(0.1 * 1.21)
    assert taxed.import_price - zero.import_price == pytest.approx(0.09 * 1.21)
    assert taxed.net_feed_in == zero.net_feed_in == pytest.approx(0.1)


_DAY_2027 = date(2027, 1, 1)


def _prices(rules):
    """Tax, calculator prices and all-in prices for one 2027 day under ``rules``."""
    starts = day_starts(_DAY_2027)
    market = [0.05 + 0.001 * i for i in range(len(starts))]
    tax = tax_at(TariffOptions(), _DAY_2027, rules)
    calculator = supplier_quarter_tariffs(
        market,
        starts,
        registry(profile(BASE)),
        "demo",
        "dyn",
        AMS,
        energy_tax_excl=tax,
        vat=VAT,
    )
    all_in = AllInPriceService.quarters(
        market, starts, TariffOptions(rules_from=_DAY_2027), AMS, rules
    )
    assert len(calculator) == len(all_in) == 96
    return (
        tax,
        [(t.import_price, t.net_feed_in) for t in calculator],
        [(q.import_price, q.export_price) for q in all_in],
    )


def _assert_reduction_neutral(rules):
    """The tax and every quarter price equal the DUTCH_RULES ones (both paths)."""
    base_tax, base_calc, base_all_in = _prices(DUTCH_RULES)
    tax, calculator, all_in = _prices(rules)
    assert tax == pytest.approx(base_tax)
    assert calculator == pytest.approx(base_calc)
    assert all_in == pytest.approx(base_all_in)


@pytest.mark.parametrize("amount", ["0", "5000"])
def test_tax_reduction_never_enters_per_kwh_prices(amount):
    rules = with_user_tax_reduction(DUTCH_RULES, amount, "2027-01-01")
    # The reduction really changed, so the test varies something.
    assert rules_at(_DAY_2027, rules).tax_reduction_eur_year.value == float(amount)
    assert rules_at(_DAY_2027, DUTCH_RULES).tax_reduction_eur_year.value != float(
        amount
    )
    tax, _, _ = _prices(rules)
    assert tax == pytest.approx(0.08802)
    _assert_reduction_neutral(rules)


def test_counter_proof_reduction_spread_per_kwh_is_detected(monkeypatch):
    def spread(local_date, rules=DUTCH_RULES):
        year = rules_at(local_date, rules)
        value = (
            year.energy_tax_eur_kwh.value - year.tax_reduction_eur_year.value / 2900.0
        )
        return value, year.energy_tax_eur_kwh.status

    monkeypatch.setattr(from_options, "energy_tax_at", spread)
    rules = with_user_tax_reduction(DUTCH_RULES, "5000", "2027-01-01")
    with pytest.raises(AssertionError):
        _assert_reduction_neutral(rules)


def test_spring_day_has_92_quarters():
    starts = day_starts(date(2026, 3, 29))
    assert len(starts) == 92
    out = calc(registry(profile(BASE)), [0.1] * 92, starts)
    assert len(out) == 92
    assert all(t is not None for t in out)


def test_autumn_day_has_100_quarters():
    starts = day_starts(date(2026, 10, 25))
    assert len(starts) == 100
    assert len(calc(registry(profile(BASE)), [0.1] * 100, starts)) == 100


def test_profile_switch_at_local_midnight_and_missing_profile():
    reg = registry(
        profile([comp("purchase_markup", 0.01)], "2026-06-01", "2026-06-02", 1),
        profile([comp("purchase_markup", 0.05)], "2026-06-02", "2026-06-03", 2),
    )
    # Local 2026-06-01 23:45 and 2026-06-02 00:00 (CEST), then 06-03 00:00.
    starts = [
        datetime(2026, 6, 1, 23, 45, tzinfo=AMS).astimezone(UTC),
        datetime(2026, 6, 2, 0, 0, tzinfo=AMS).astimezone(UTC),
        datetime(2026, 6, 3, 0, 0, tzinfo=AMS).astimezone(UTC),
    ]
    a, b, c = calc(reg, [0.1] * 3, starts, tax=0.0)
    assert a.import_price == pytest.approx(0.11 * 1.21)
    assert b.import_price == pytest.approx(0.15 * 1.21)
    assert c is None


def test_length_mismatch_raises():
    with pytest.raises(ValueError, match="same length"):
        calc(registry(profile([])), [0.1], [])


def test_missing_and_unconfirmed_components_are_not_zero_filled():
    missing = comp("feed_in_markup", None, confirmed=False)
    missing["status"] = "missing"
    comps = [
        comp("purchase_markup", 0.02),
        missing,
        comp("fixed_monthly", 9.0, confirmed=False),
    ]
    starts = day_starts(date(2026, 6, 1))[:1]
    [t] = calc(registry(profile(comps)), [0.1], starts)
    # only the confirmed component counts: (m + markup + tax) * (1 + vat)
    assert t.import_price == pytest.approx((0.1 + 0.02 + 0.1) * 1.21)
    assert t.net_feed_in == pytest.approx(0.1)
    assert t.fixed_monthly_eur == 0.0


def test_missing_purchase_markup_is_never_priced_as_zero():
    missing = comp("purchase_markup", None, confirmed=False)
    missing["status"] = "missing"
    fixed = comp("fixed_monthly", None, confirmed=False)
    fixed["status"] = "missing"
    starts = day_starts(date(2026, 6, 1))[:1]
    [t] = calc(registry(profile([missing, fixed])), [0.1], starts)
    # a missing term adds nothing and raises nothing (null value, never a 0 entry)
    assert [c.value for c in calc_profile_components(missing, fixed)] == [None, None]
    assert t.import_price == pytest.approx((0.1 + 0.1) * 1.21)
    assert t.fixed_monthly_eur == 0.0


def calc_profile_components(*components):
    return registry(profile(list(components))).profiles[0].components


def test_unconfirmed_fixed_monthly_is_reported_not_a_confirmed_zero():
    reg = registry(
        profile(
            [
                comp("purchase_markup", 0.02),
                comp("fixed_monthly", 5.0, confirmed=False),
                comp("feed_in_fee_fixed_month", 1.0, confirmed=False),
            ]
        )
    )
    (q,) = calc(reg, [0.1], day_starts(date(2026, 6, 1))[:1])
    assert q.unconfirmed_kinds == ("feed_in_fee_fixed_month", "fixed_monthly")
    assert q.fixed_monthly_eur == 0.0  # skipped, flagged by unconfirmed_kinds


def test_fully_confirmed_profile_reports_no_unconfirmed_kinds():
    reg = registry(profile([comp("fixed_monthly", 5.0)]))
    (q,) = calc(reg, [0.1], day_starts(date(2026, 6, 1))[:1])
    assert q.unconfirmed_kinds == ()


def _missing(kind):
    c = comp(kind, None, confirmed=False)
    c["status"] = "missing"
    return c


def _frank_pair():
    p26 = profile(
        [
            comp("purchase_markup", 0.02),
            comp("feed_in_markup", 0.0182),
            comp("fixed_monthly", 7.0),
        ],
        "2026-01-01",
        "2027-01-01",
        1,
    )
    p27 = profile(
        [
            _floor(0.5),
            comp("feed_in_fee_per_kwh", 0.06),
            _missing("purchase_markup"),
            _missing("fixed_monthly"),
        ],
        "2027-01-01",
        None,
        2,
    )
    return registry(p26, p27)


def _boundary_starts():
    return [
        datetime(2026, 12, 31, 23, 45, tzinfo=AMS).astimezone(UTC),
        datetime(2027, 1, 1, 0, 0, tzinfo=AMS).astimezone(UTC),
    ]


def test_frank_boundary_2027_keeps_safe_fallback():
    old, new = calc(_frank_pair(), [0.1, 0.1], _boundary_starts())
    # last 2026 quarter: confirmed markup and fixed fee of the 2026 profile
    assert old.import_price == pytest.approx((0.1 + 0.02 + 0.1) * 1.21)
    assert old.fixed_monthly_eur == pytest.approx(7.0 * 1.21)
    assert old.net_feed_in == pytest.approx(0.1 + 0.0182)  # EUR markup added
    assert old.unconfirmed_kinds == ()
    # first 2027 quarter: no markup priced, no fixed fee
    assert new.import_price == pytest.approx((0.1 + 0.1) * 1.21)
    assert new.import_price < old.import_price
    # 0.10 - 0.06 fee = 0.04 is below the floor 0.5 * 0.10: the floor lifts it
    assert new.net_feed_in == pytest.approx(0.05)
    assert new.fixed_monthly_eur == 0.0


def test_frank_boundary_2027_missing_terms_are_flagged_not_zero_filled():
    reg = _frank_pair()
    old, new = calc(reg, [0.1, 0.1], _boundary_starts())
    assert old.unconfirmed_kinds == ()
    assert new.unconfirmed_kinds == ("fixed_monthly", "purchase_markup")
    by_kind = {c.kind: c for c in reg.profiles[1].components}
    for kind in ("purchase_markup", "fixed_monthly"):
        assert by_kind[kind].value is None
        assert by_kind[kind].confirmed is False
    # the confirmed fraction feed-in floor of 2027 stays in force
    # (market 0.10 - fee 0.06 = 0.04 would be below the floor of 0.05)
    assert new.net_feed_in == pytest.approx(0.5 * 0.1)


def test_feed_in_markup_is_added_not_deducted():
    starts = day_starts(date(2026, 6, 1))[:1]
    reg = registry(profile([comp("feed_in_markup", 0.0182)]))
    [t] = calc(reg, [0.10], starts)
    assert t.net_feed_in == pytest.approx(0.1182)
    assert t.net_feed_in > 0.10


def test_feed_in_fee_per_kwh_is_deducted():
    starts = day_starts(date(2026, 6, 1))[:1]
    reg = registry(profile([comp("feed_in_fee_per_kwh", 0.0182)]))
    [t] = calc(reg, [0.10], starts)
    assert t.net_feed_in == pytest.approx(0.0818)
    unconf = registry(profile([comp("feed_in_fee_per_kwh", 0.0182, confirmed=False)]))
    assert calc(unconf, [0.10], starts)[0].net_feed_in == pytest.approx(0.10)


def test_unconfirmed_bonus_never_counts():
    starts = day_starts(date(2026, 6, 1))[:1]
    cond = "frank_panel_control_daytime"
    markup = comp("feed_in_markup", 0.0182)

    def net(confirmed):
        bonus = comp("feed_in_bonus", 0.15, condition=cond, confirmed=confirmed)
        return calc(registry(profile([markup, bonus])), [0.10], starts)[0]

    assert net(False).net_feed_in == pytest.approx(0.1182)
    assert "feed_in_bonus" in net(False).unconfirmed_kinds
    assert net(True).net_feed_in == pytest.approx(0.1182 + 0.15)


@pytest.mark.parametrize("amount", [7.0, 7.25])
def test_fixed_monthly_incl_vat_not_double_taxed(amount):
    starts = day_starts(date(2026, 6, 1))[:1]
    plain = registry(profile([comp("purchase_markup", 0.02)]))
    with_fee = registry(
        profile(
            [
                comp("purchase_markup", 0.02),
                comp("fixed_monthly", amount, incl_vat=True),
            ]
        )
    )
    excl = registry(profile([comp("fixed_monthly", amount)]))
    [a] = calc(plain, [0.1], starts)
    [b] = calc(with_fee, [0.1], starts)
    [c] = calc(excl, [0.1], starts)
    assert b.fixed_monthly_eur == pytest.approx(
        amount
    )  # stored incl. VAT: no extra VAT
    assert b.import_price == pytest.approx(a.import_price)  # never per-kWh
    assert c.fixed_monthly_eur == pytest.approx(
        amount * 1.21
    )  # excl. VAT gets VAT once


def test_fixed_monthly_missing_is_not_zero():
    starts = day_starts(date(2026, 6, 1))[:1]
    reg = registry(profile([comp("purchase_markup", 0.02), _missing("fixed_monthly")]))
    [t] = calc(reg, [0.1], starts)
    assert t.fixed_monthly_eur == 0.0
    assert t.unconfirmed_kinds == ("fixed_monthly",)
    assert reg.profiles[0].components[1].value is None
