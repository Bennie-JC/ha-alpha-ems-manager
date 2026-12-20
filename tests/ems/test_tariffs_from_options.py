"""Tests for the option-driven price builder."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import (
    TariffOptions,
    energy_tax_unset,
    options_from_config,
    options_from_mapping,
    parse_tax_table,
    priced_intervals,
    priced_intervals_checked,
    prices_for_quarters,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import tax_at
from custom_components.alpha_ems_manager.ems.tariffs.model import (
    TariffRules,
    quarter_prices,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    DUTCH_RULES,
    energy_tax_at,
)

AMS = ZoneInfo("Europe/Amsterdam")
D = date(2027, 1, 1)


def _starts(first_local: datetime, n: int) -> list[datetime]:
    first = first_local.astimezone(UTC)
    return [first + timedelta(minutes=15 * i) for i in range(n)]


def _opts(**kw) -> TariffOptions:
    return TariffOptions(rules_from=D, energy_tax_eur_kwh=0.10, **kw)


def test_after_date_uses_2027_rules():
    s = _starts(datetime(2027, 1, 1, tzinfo=AMS), 1)
    imp, exp = prices_for_quarters([0.10], s, _opts(), AMS)
    assert imp[0] == pytest.approx(0.26015, abs=1e-9)
    assert exp[0] == pytest.approx(0.1182, abs=1e-9)


def test_before_date_nets():
    s = _starts(datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 1)
    imp, exp = prices_for_quarters([0.10], s, _opts(), AMS)
    assert exp == imp
    assert imp[0] == pytest.approx(0.26015, abs=1e-9)


def test_straddle_switches_at_local_midnight():
    s = _starts(datetime(2026, 12, 31, 23, 0, tzinfo=AMS), 8)
    imp, exp = prices_for_quarters([0.10] * 8, s, _opts(), AMS)
    assert exp[:4] == imp[:4]
    for e in exp[4:]:
        assert e == pytest.approx(0.1182, abs=1e-9)


def test_refund_only_on_or_after_date():
    s = _starts(datetime(2026, 12, 31, 23, 0, tzinfo=AMS), 8)
    _, base = prices_for_quarters([0.10] * 8, s, _opts(), AMS)
    _, ref = prices_for_quarters(
        [0.10] * 8, s, _opts(export_tax_refund_eur_kwh=0.03), AMS
    )
    assert ref[:4] == base[:4]
    for a, b in zip(ref[4:], base[4:], strict=True):
        assert a - b == pytest.approx(0.03, abs=1e-12)


def test_negative_market_not_clamped():
    s = _starts(datetime(2027, 1, 1, tzinfo=AMS), 1)
    _, exp = prices_for_quarters([-0.05], s, _opts(), AMS)
    assert exp[0] == pytest.approx(-0.0318, abs=1e-9)


def test_local_date_used_not_utc():
    # 00:00 local on 1 Jan is 23:00 UTC on 31 Dec.
    s = _starts(datetime(2027, 1, 1, 0, 0, tzinfo=AMS), 1)
    assert s[0].date() == date(2026, 12, 31)
    _, exp = prices_for_quarters([0.10], s, _opts(), AMS)
    assert exp[0] == pytest.approx(0.1182, abs=1e-9)


def test_empty_and_length():
    assert prices_for_quarters([], [], _opts(), AMS) == ([], [])
    s = _starts(datetime(2027, 3, 28, tzinfo=AMS), 92)
    imp, exp = prices_for_quarters([0.1] * 92, s, _opts(), AMS)
    assert len(imp) == len(exp) == 92


@pytest.mark.parametrize("opts", [{}, {"tariff_rules_from": ""}])
def test_mapping_empty_is_automatic(opts):
    o = options_from_mapping(opts)
    assert o.automatic_rules is True
    assert o.rules_from == DUTCH_RULES.netting_ends


def test_mapping_none_is_automatic():
    o = options_from_mapping(None)
    assert o.automatic_rules is True
    assert o.rules_from == DUTCH_RULES.netting_ends


def test_manual_date_is_not_automatic():
    assert (
        options_from_mapping({"tariff_rules_from": "2027-03-01"}).automatic_rules
        is False
    )


def test_mapping_ok():
    o = options_from_mapping(
        {
            "tariff_rules_from": "2027-01-01",
            "energy_tax_eur_kwh": 0.1,
            "export_tax_refund_eur_kwh": "0.02",
        }
    )
    assert o == TariffOptions(D, 0.1, 0.02, rules_from_source="override")


@pytest.mark.parametrize(
    "opts",
    [
        {"tariff_rules_from": "nope"},
        {"tariff_rules_from": "2027-01-01", "energy_tax_eur_kwh": -0.1},
        {"tariff_rules_from": "2027-01-01", "energy_tax_eur_kwh": float("nan")},
        {"tariff_rules_from": "2027-01-01", "export_tax_refund_eur_kwh": -1},
        {"tariff_rules_from": "2027-01-01", "export_tax_refund_eur_kwh": "x"},
    ],
)
def test_mapping_invalid(opts):
    with pytest.raises(ValueError, match="must"):
        options_from_mapping(opts)


def test_length_mismatch_raises():
    with pytest.raises(ValueError, match="must"):
        prices_for_quarters([0.1], [], _opts(), AMS)


TABLE = ((date(2026, 1, 1), 0.0916), (date(2027, 1, 1), 0.0880))


def _tab(rules_from=date(2026, 1, 1), flat=0.05, refund=0.02) -> TariffOptions:
    return TariffOptions(
        rules_from=rules_from,
        energy_tax_eur_kwh=flat,
        export_tax_refund_eur_kwh=refund,
        energy_tax_table=TABLE,
    )


def _expected(market, starts, opts, tz=AMS):
    imp, exp = [], []
    for m, s in zip(market, starts, strict=True):
        local = s.astimezone(tz).date()
        tax = 0.05
        for d, v in TABLE:
            if d <= local:
                tax = v
        rules = (
            TariffRules(
                energy_tax=tax,
                purchase_margin=0.015,
                export_adjustment=0.0182,
                netting=False,
                export_tax_refund=opts.export_tax_refund_eur_kwh,
            )
            if local >= opts.rules_from
            else TariffRules(
                energy_tax=tax,
                purchase_margin=0.015,
                export_adjustment=0.0182,
                netting=True,
            )
        )
        i, e = quarter_prices([m], rules)
        imp += i
        exp += e
    return imp, exp


def test_tax_table_switches_at_local_midnight():
    s = _starts(datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 2)
    imp, _ = prices_for_quarters([0.1, 0.1], s, _tab(), AMS)
    a, _ = quarter_prices(
        [0.1],
        TariffRules(
            energy_tax=0.0916,
            purchase_margin=0.015,
            export_adjustment=0.0182,
            netting=False,
        ),
    )
    b, _ = quarter_prices(
        [0.1],
        TariffRules(
            energy_tax=0.0880,
            purchase_margin=0.015,
            export_adjustment=0.0182,
            netting=False,
        ),
    )
    assert imp[0] == pytest.approx(a[0])
    assert imp[1] == pytest.approx(b[0])
    assert imp[0] != imp[1]


def test_tax_table_and_rules_from_switch_together():
    opts = _tab(rules_from=date(2026, 6, 1))
    first = datetime(2025, 12, 31, 23, 0, tzinfo=AMS)
    starts = [first + timedelta(days=d) for d in (0, 1, 150, 152, 366, 367)]
    market = [0.1, 0.12, 0.08, 0.09, 0.11, 0.07]
    assert prices_for_quarters(market, starts, opts, AMS) == _expected(
        market, starts, opts
    )


def test_tax_table_uses_local_date_not_utc():
    local = _starts(datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 3)
    utc = [x.astimezone(UTC) for x in local]
    m = [0.1] * 3
    assert prices_for_quarters(m, utc, _tab(), AMS) == prices_for_quarters(
        m, local, _tab(), AMS
    )


def test_tax_before_first_row_uses_flat_value():
    s = _starts(datetime(2025, 12, 31, 12, 0, tzinfo=AMS), 1)
    imp, _ = prices_for_quarters([0.1], s, _tab(rules_from=date(2025, 1, 1)), AMS)
    want, _ = quarter_prices(
        [0.1],
        TariffRules(
            energy_tax=0.05,
            purchase_margin=0.015,
            export_adjustment=0.0182,
            netting=False,
        ),
    )
    assert imp == want


def test_empty_table_is_identical_to_flat_tax():
    s = _starts(datetime(2026, 12, 31, 20, 0, tzinfo=AMS), 40)
    m = [0.1 + 0.001 * i for i in range(40)]
    assert prices_for_quarters(m, s, _opts(), AMS) == prices_for_quarters(
        m, s, _opts(energy_tax_table=()), AMS
    )
    assert _opts().energy_tax_table == ()


@pytest.mark.parametrize(
    "raw",
    [
        '[["2027-01-01", 0.1], ["2026-01-01", 0.1]]',
        '[["2026-01-01", 0.1], ["2026-01-01", 0.2]]',
        '[["2026-01-01", -0.1]]',
        '[["2026-01-01", NaN]]',
        '[["2026-01-01", Infinity]]',
        '[["2026-13-01", 0.1]]',
        '[["2026-01-01"]]',
        '["2026-01-01"]',
        '{"2026-01-01": 0.1}',
        '[["2026-01-01", null]]',
        '[["2026-01-01", true]]',
        "not json",
    ],
)
def test_tax_table_invalid_rows_raise(raw):
    with pytest.raises(ValueError, match="energy_tax_table"):
        parse_tax_table(raw)


@pytest.mark.parametrize("raw", [None, "", "  ", []])
def test_tax_table_empty_is_no_table(raw):
    assert parse_tax_table(raw) == ()


def test_tax_table_through_options_mapping():
    opts = options_from_mapping(
        {
            "tariff_rules_from": "2026-01-01",
            "energy_tax_table": '[["2026-01-01", 0.0916]]',
        }
    )
    assert opts is not None
    assert opts.energy_tax_table == ((date(2026, 1, 1), 0.0916),)
    with pytest.raises(ValueError, match="energy_tax_table"):
        options_from_mapping(
            {"tariff_rules_from": "2026-01-01", "energy_tax_table": "x"}
        )


def test_parse_tax_table_is_exported():
    from custom_components.alpha_ems_manager.ems import tariffs

    assert "parse_tax_table" in tariffs.__all__


def test_default_table_is_empty():
    from custom_components.alpha_ems_manager import const

    assert const.DEFAULT_ENERGY_TAX_TABLE == ""
    assert TariffOptions().energy_tax_table == ()


# -- the shared adapter -------------------------------------------------------


def _adapter_opts(rules_from: date) -> TariffOptions:
    return TariffOptions(rules_from=rules_from, energy_tax_eur_kwh=0.088)


def test_adapter_without_options_is_identity():
    s = _starts(datetime(2027, 1, 1, tzinfo=AMS), 3)
    imp, exp = [0.1, None, 0.3], [0.01, 0.02, None]
    out_imp, out_exp = priced_intervals([0.05, None, 0.05], s, None, AMS, imp, exp)
    assert out_imp == imp
    assert out_exp == exp


def test_adapter_matches_lp_prices():
    s = _starts(datetime(2027, 1, 1, tzinfo=AMS), 1)
    imp, exp = priced_intervals([0.05], s, _adapter_opts(D), AMS, [9.0], [9.0])
    assert imp[0] == pytest.approx(0.18513, abs=1e-9)
    assert exp[0] == pytest.approx(0.0682, abs=1e-9)
    lp = prices_for_quarters([0.05], s, _adapter_opts(D), AMS)
    assert (imp, exp) == lp


def test_adapter_nets_before_rules_from():
    s = _starts(datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 1)
    imp, exp = priced_intervals([0.05], s, _adapter_opts(D), AMS, [9.0], [9.0])
    assert imp[0] == pytest.approx(0.18513, abs=1e-9)
    assert exp[0] == pytest.approx(0.18513, abs=1e-9)


def test_adapter_keeps_fallback_for_holes():
    s = _starts(datetime(2027, 1, 1, tzinfo=AMS), 3)
    imp, exp = priced_intervals(
        [0.05, None, 0.05],
        s,
        _adapter_opts(D),
        AMS,
        [1.0, 2.0, 3.0],
        [4.0, None, 6.0],
    )
    assert imp[1] == 2.0
    assert exp[1] is None
    assert imp[0] == pytest.approx(0.18513, abs=1e-9)
    assert exp[2] == pytest.approx(0.0682, abs=1e-9)


def test_adapter_local_date_across_dst():
    starts = [
        datetime(2026, 3, 28, 22, 45, tzinfo=UTC),  # local 23:45 on the 28th
        datetime(2026, 3, 28, 23, 0, tzinfo=UTC),  # local 00:00 on the 29th
        datetime(2026, 3, 29, 1, 0, tzinfo=UTC),  # local 03:00, after the gap
    ]
    imp, exp = priced_intervals(
        [0.05] * 3, starts, _adapter_opts(date(2026, 3, 29)), AMS, [0.0] * 3, [0.0] * 3
    )
    assert exp[0] == pytest.approx(imp[0])
    assert exp[1] == pytest.approx(0.0682, abs=1e-9)
    assert exp[2] == pytest.approx(0.0682, abs=1e-9)


def test_options_from_config_bare_object():
    for cfg in (SimpleNamespace(), SimpleNamespace(tariff_rules_from="")):
        auto = options_from_config(cfg)
        assert auto.automatic_rules is True
        assert auto.rules_from == DUTCH_RULES.netting_ends
    opts = options_from_config(SimpleNamespace(tariff_rules_from="2027-01-01"))
    assert opts is not None
    assert opts.rules_from == D
    assert opts.energy_tax_eur_kwh == 0.0
    assert opts.energy_tax_table == ()


def test_rules_from_source_auto_and_override():
    for raw in ({}, {"tariff_rules_from": ""}, {"tariff_rules_from": "  "}):
        o = options_from_mapping(raw)
        assert (o.rules_from, o.rules_from_source) == (D, "auto")
    o = options_from_mapping({"tariff_rules_from": "2027-03-01"})
    assert (o.rules_from, o.rules_from_source) == (date(2027, 3, 1), "override")
    assert options_from_config(SimpleNamespace()).rules_from_source == "auto"


def test_empty_date_never_returns_bare_market_prices():
    """Synthetic regression: an empty date gives all-in prices, import != export."""
    tz = ZoneInfo("Europe/Amsterdam")
    starts = [datetime(2027, 1, 5, 12, 0, tzinfo=tz)]
    imp, exp = prices_for_quarters(
        [0.10], starts, options_from_mapping({"tariff_rules_from": ""}), tz
    )
    assert imp[0] != 0.10
    assert imp[0] != exp[0]


def test_warn_from_date_constant_is_gone():
    from custom_components.alpha_ems_manager.ems.tariffs import from_options

    assert not hasattr(from_options, "TARIFF_RULES_WARN_FROM")


def test_automatic_tax_beyond_table_does_not_raise():
    from custom_components.alpha_ems_manager.ems.tariffs.from_options import tax_at

    o = options_from_mapping({})
    assert tax_at(o, date(2040, 1, 1)) == energy_tax_at(date(2027, 6, 1))[0]
    assert tax_at(o, date(2020, 1, 1)) == energy_tax_at(date(2026, 1, 1))[0]


def test_automatic_switch_at_local_midnight_over_netting_end():
    o = options_from_mapping({})
    mkt = [0.10] * 8
    starts = _starts(datetime(2026, 12, 31, 23, 0, tzinfo=AMS), 8)
    imp, exp = prices_for_quarters(mkt, starts, o, AMS)
    old = TariffRules(
        energy_tax=energy_tax_at(date(2026, 12, 31))[0],
        purchase_margin=0.015,
        export_adjustment=0.0182,
        netting=True,
    )
    new = TariffRules(
        energy_tax=energy_tax_at(date(2027, 1, 1))[0],
        purchase_margin=0.015,
        export_adjustment=0.0182,
        netting=False,
    )
    want_i, want_e = quarter_prices(mkt[:4], old)
    new_i, new_e = quarter_prices(mkt[4:], new)
    assert imp == pytest.approx(want_i + new_i)
    assert exp == pytest.approx(want_e + new_e)
    assert imp[0] != imp[4]


def test_automatic_tax_from_table_and_user_override():
    o = options_from_mapping({})
    assert tax_at(o, date(2026, 6, 1)) == energy_tax_at(date(2026, 6, 1))[0]
    assert tax_at(o, date(2027, 6, 1)) == energy_tax_at(date(2027, 6, 1))[0]
    assert energy_tax_unset(o, date(2027, 6, 1)) is False
    assert tax_at(o, date(2026, 12, 31)) == 0.09161
    assert tax_at(o, date(2027, 1, 1)) == 0.08802
    flat = options_from_mapping({"energy_tax_eur_kwh": 0.05})
    assert tax_at(flat, date(2027, 6, 1)) == 0.05
    table = options_from_mapping({"energy_tax_table": [["2027-01-01", 0.07]]})
    assert tax_at(table, date(2027, 6, 1)) == 0.07
    assert tax_at(table, date(2026, 6, 1)) == 0.09161  # before the table: statutory
    assert table.energy_tax_override and flat.energy_tax_override
    assert not o.energy_tax_override


def test_priced_intervals_empty_date_is_never_bare_market():
    mkt = [0.10, 0.20]
    starts = _starts(datetime(2027, 1, 5, 10, 0, tzinfo=AMS), 2)
    imp, _exp = priced_intervals(
        mkt,
        starts,
        options_from_config(SimpleNamespace(tariff_rules_from="")),
        AMS,
        [0.10, 0.20],
        [0.10, 0.20],
    )
    assert imp != mkt
    assert imp[0] > 0.10


def test_floor_and_fee_validation():
    base = {"tariff_rules_from": "2027-01-01"}
    for floor in (None, ""):
        assert (
            options_from_mapping(
                {**base, "export_floor_eur_kwh": floor}
            ).export_floor_eur_kwh
            is None
        )
    o = options_from_mapping(
        {**base, "export_floor_eur_kwh": "0", "feed_in_fee_eur_kwh": 0.01}
    )
    assert o.export_floor_eur_kwh == 0.0
    assert o.feed_in_fee_eur_kwh == 0.01
    for key in ("export_floor_eur_kwh", "feed_in_fee_eur_kwh"):
        for bad in (-0.01, float("nan"), float("inf"), "x"):
            with pytest.raises(ValueError, match="must"):
                options_from_mapping({**base, key: bad})


def test_floor_and_fee_ignored_without_rules_from_date():
    cfg = {"export_floor_eur_kwh": 0.5, "feed_in_fee_eur_kwh": 0.1}
    for raw in ({"tariff_rules_from": "", **cfg}, cfg):
        o = options_from_mapping(raw)
        assert o.automatic_rules is True
        assert o.export_floor_eur_kwh == 0.5


def test_floor_and_fee_only_after_rules_from():
    opts = _opts(export_floor_eur_kwh=0.2, feed_in_fee_eur_kwh=0.01)
    before = _starts(datetime(2026, 12, 31, 12, 0, tzinfo=AMS), 1)
    after = _starts(datetime(2027, 1, 1, 12, 0, tzinfo=AMS), 1)
    imp, exp = prices_for_quarters([0.05], before, opts, AMS)
    assert exp == imp
    _, exp = prices_for_quarters([0.05], after, opts, AMS)
    assert exp == [0.2]
    _, exp = prices_for_quarters([0.5], after, opts, AMS)
    assert exp[0] == pytest.approx(0.5 + 0.0182 - 0.01)


def _missing_rules():
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.tariffs.rules import (
        DUTCH_RULES,
        MISSING,
        RuleValue,
    )

    gap = RuleValue(None, MISSING, "not published")
    return replace(
        DUTCH_RULES,
        years=tuple(replace(y, energy_tax_eur_kwh=gap) for y in DUTCH_RULES.years),
    )


def test_energy_tax_unset_cases():
    on = {"rules_from": D}
    gap = _missing_rules()
    day = date(2027, 6, 1)
    assert energy_tax_unset(TariffOptions(**on), day, gap)
    assert not energy_tax_unset(TariffOptions(**on), day)  # statutory is known
    assert not energy_tax_unset(
        TariffOptions(**on, energy_tax_eur_kwh=0.0916), day, gap
    )
    assert not energy_tax_unset(
        TariffOptions(**on, energy_tax_table=((date(2026, 1, 1), 0.0916),)), day, gap
    )
    assert energy_tax_unset(TariffOptions(**on, energy_tax_eur_kwh=0.0), day, gap)
    assert not energy_tax_unset(TariffOptions(), day, gap)
    assert not energy_tax_unset(None, day, gap)


def test_missing_statutory_tax_is_never_zero_and_keeps_fallback():
    gap = _missing_rules()
    o = options_from_mapping({})
    assert tax_at(o, date(2027, 6, 1), gap) is None
    mkt = [0.10, 0.10]
    starts = _starts(datetime(2027, 1, 5, 10, 0, tzinfo=AMS), 2)
    res = priced_intervals_checked(mkt, starts, o, AMS, [0.5, 0.6], [0.2, 0.3], gap)
    assert res.unconfirmed == (True, True)
    assert res.imports == [0.5, 0.6]
    assert res.exports == [0.2, 0.3]
    with pytest.raises(ValueError, match="energy tax is not known"):
        prices_for_quarters(mkt, starts, o, AMS, gap)
    # a user override still prices the interval and is confirmed
    flat = options_from_mapping({"energy_tax_eur_kwh": 0.05})
    ok = priced_intervals_checked(mkt, starts, flat, AMS, [0.5, 0.6], [0.2, 0.3], gap)
    assert ok.unconfirmed == (False, False)
    assert ok.imports[0] == pytest.approx((0.10 + 0.015 + 0.05) * 1.21)


def test_priced_intervals_checked_mixed_and_holes():
    gap = _missing_rules()
    o = options_from_mapping({"energy_tax_table": [["2027-01-01", 0.07]]})
    starts = _starts(datetime(2026, 12, 31, 23, 0, tzinfo=AMS), 8)
    mkt = [0.1, None, 0.1, 0.1, 0.1, 0.1, 0.1, 0.1]
    fb = [9.0] * 8
    res = priced_intervals_checked(mkt, starts, o, AMS, fb, fb, gap)
    assert res.unconfirmed == (True, False, True, True) + (False,) * 4
    assert res.imports[1] == 9.0
    assert res.imports[0] == 9.0 and res.imports[4] != 9.0
    assert priced_intervals(mkt, starts, o, AMS, fb, fb) == (
        priced_intervals_checked(mkt, starts, o, AMS, fb, fb).imports,
        priced_intervals_checked(mkt, starts, o, AMS, fb, fb).exports,
    )


def test_frank_capture_all_in_price_needs_the_energy_tax():
    # Frank capture: market 0.185, total 0.35285 incl. VAT and energy tax.
    rules = {
        "vat": 0.21,
        "purchase_margin": 0.015,
        "export_adjustment": 0.0182,
        "netting": False,
    }
    taxed, _ = quarter_prices([0.185], TariffRules(energy_tax=0.0916, **rules))
    untaxed, _ = quarter_prices([0.185], TariffRules(energy_tax=0.0, **rules))
    assert taxed[0] == pytest.approx(0.35285, abs=1e-4)
    assert taxed[0] - untaxed[0] == pytest.approx(0.1108, abs=1e-4)


# --- legal end of netting, independent of rules_from ---


def _late_opts() -> TariffOptions:
    return TariffOptions(rules_from=date(2028, 1, 1), energy_tax_eur_kwh=0.10)


def test_netting_ends_at_legal_date_before_late_rules_from():
    s = _starts(datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 2)
    imp, exp = prices_for_quarters([0.10, 0.10], s, _late_opts(), AMS)
    assert exp[0] == imp[0]
    assert exp[1] != imp[1]
    plain = quarter_prices(
        [0.10],
        TariffRules(
            energy_tax=0.10,
            purchase_margin=0.015,
            export_adjustment=0.0182,
            netting=False,
        ),
    )
    assert (imp[1], exp[1]) == (plain[0][0], plain[1][0])
    assert imp[1] == imp[0]


def test_late_rules_from_keeps_no_refund_before_it():
    opts = TariffOptions(
        rules_from=date(2028, 1, 1),
        energy_tax_eur_kwh=0.10,
        export_tax_refund_eur_kwh=0.05,
    )
    s = _starts(datetime(2027, 6, 1, tzinfo=AMS), 1)
    _, exp = prices_for_quarters([0.10], s, opts, AMS)
    plain = quarter_prices(
        [0.10],
        TariffRules(
            energy_tax=0.10,
            purchase_margin=0.015,
            export_adjustment=0.0182,
            netting=False,
        ),
    )
    assert exp[0] == pytest.approx(plain[1][0])


@pytest.mark.parametrize("rules_from", [date(2026, 6, 1), D])
def test_rules_from_on_or_before_end_unchanged(rules_from):
    opts = TariffOptions(rules_from=rules_from, energy_tax_eur_kwh=0.10)
    s = _starts(datetime(2026, 12, 31, 23, 0, tzinfo=AMS), 8)
    imp, exp = prices_for_quarters([0.10] * 8, s, opts, AMS)
    post = quarter_prices(
        [0.10],
        TariffRules(
            energy_tax=0.10,
            purchase_margin=0.015,
            export_adjustment=0.0182,
            netting=False,
        ),
    )
    nets = quarter_prices(
        [0.10],
        TariffRules(
            energy_tax=0.10,
            purchase_margin=0.015,
            export_adjustment=0.0182,
            netting=True,
        ),
    )
    for k in range(8):
        is_post = k >= 4 or rules_from < D
        want = post if is_post else nets
        assert (imp[k], exp[k]) == (want[0][0], want[1][0])


def test_legal_end_across_cet_cest_change_day():
    # 2027-03-28 is the CEST change (92 quarters): netting is long over.
    opts = _late_opts()
    first = datetime(2027, 3, 28, tzinfo=AMS)
    s = _starts(first, 92)
    assert s[-1].astimezone(AMS).date() == date(2027, 3, 28)
    imp, exp = prices_for_quarters([0.10] * 92, s, opts, AMS)
    assert all(e != i for e, i in zip(exp, imp, strict=True))


def test_legal_end_on_dst_change_with_local_boundary():
    # Boundary on a 100-quarter day: a rules_from-independent end date set in
    # the ruleset is judged on the local date, here via a stub ruleset day.
    s = _starts(datetime(2026, 10, 25, tzinfo=AMS), 100)
    imp, exp = prices_for_quarters([0.10] * 100, s, _late_opts(), AMS)
    assert exp == imp  # still netting in October 2026


def test_year_boundary_utc_versus_local():
    # 2026-12-31 23:15 UTC is 2027-01-01 00:15 local: no netting.
    # 2026-12-31 22:45 UTC is 2026-12-31 23:45 local: still netting.
    s = [
        datetime(2026, 12, 31, 22, 45, tzinfo=UTC),
        datetime(2026, 12, 31, 23, 0, tzinfo=UTC),
    ]
    imp, exp = prices_for_quarters([0.10, 0.10], s, _late_opts(), AMS)
    assert exp[0] == imp[0]
    assert exp[1] != imp[1]
    # In UTC the whole pair is still 2026: both net.
    imp_u, exp_u = prices_for_quarters([0.10, 0.10], s, _late_opts(), UTC)
    assert exp_u == imp_u


def test_profile_floor_fraction_applies_after_rules_date_only():
    opts = _opts(
        export_adjustment_eur_kwh=0.0,
        feed_in_fee_profile_eur_kwh=0.15,
        export_floor_fraction_profile=0.5,
    )
    post = _starts(datetime(2027, 1, 1, tzinfo=AMS), 1)
    assert prices_for_quarters([0.20], post, opts, AMS)[1][0] == pytest.approx(0.10)
    assert prices_for_quarters([-0.05], post, opts, AMS)[1][0] == pytest.approx(-0.20)
    pre = _starts(datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 1)
    imp, exp = prices_for_quarters([0.20], pre, opts, AMS)
    assert exp == imp


# --- per-quarter supplier profile terms (#1402) ----------------------------------

ROW_2026 = (date(2026, 1, 1), 0.01, 0.02, 0.0, 0.0, 0.0)
ROW_2027 = (date(2027, 1, 1), 0.03, 0.05, 0.0, 0.0, 0.0)


def _profile_opts(**kw) -> TariffOptions:
    return TariffOptions(rules_from=date(2026, 1, 1), energy_tax_eur_kwh=0.10, **kw)


def test_window_crossing_the_year_uses_each_quarters_own_terms():
    opts = _profile_opts(profile_terms=(ROW_2026, ROW_2027))
    s = _starts(datetime(2026, 12, 31, 23, 30, tzinfo=AMS), 4)
    imp, exp = prices_for_quarters([0.10] * 4, s, opts, AMS)
    assert imp[:2] == [pytest.approx((0.10 + 0.01 + 0.10) * 1.21)] * 2
    assert imp[2:] == [pytest.approx((0.10 + 0.03 + 0.10) * 1.21)] * 2
    assert exp[:2] == [pytest.approx(0.12)] * 2
    assert exp[2:] == [pytest.approx(0.15)] * 2


def test_unresolved_date_uses_the_plain_path_never_another_years_terms():
    day = date(2027, 1, 1)
    opts = _profile_opts(profile_terms=(ROW_2026,), unresolved_profile_dates=(day,))
    s = _starts(datetime(2026, 12, 31, 23, 45, tzinfo=AMS), 2)
    imp, exp = prices_for_quarters([0.10] * 2, s, opts, AMS)
    assert imp[0] == pytest.approx((0.10 + 0.01 + 0.10) * 1.21)
    assert imp[1] == pytest.approx(0.26015)  # default margin, not 0.03
    assert exp[0] == pytest.approx(0.12)
    assert exp[1] == pytest.approx(0.1182)  # default adjustment, not 0.05/0.02


def test_profile_change_splits_a_segment_with_equal_rules():
    opts = _profile_opts(profile_terms=(ROW_2026, ROW_2027))
    s = _starts(datetime(2026, 12, 31, 12, tzinfo=AMS), 96 * 2)
    imp, _ = prices_for_quarters([0.10] * len(s), s, opts, AMS)
    assert len(set(imp)) == 2


def test_empty_profile_terms_equal_the_plain_path():
    s = _starts(datetime(2026, 12, 31, 23, 0, tzinfo=AMS), 8)
    plain = prices_for_quarters([0.10] * 8, s, _opts(), AMS)
    assert plain == prices_for_quarters(
        [0.10] * 8, s, _opts(profile_terms=(), unresolved_profile_dates=()), AMS
    )
