"""Automatic tariff rules end to end (F-142), synthetic prices only.

Three guarantees: date-driven selection across 2026-12-31 / 2027-01-01, no
empty-date path to a bare (tax-free) price, and missing figures lead to
"unconfirmed", never to a default of 0.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs import (
    options_from_config,
    options_from_mapping,
    priced_intervals_checked,
    prices_for_quarters,
)
from custom_components.alpha_ems_manager.ems.tariffs.assessment import assess_tariffs
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    DUTCH_RULES,
    MISSING,
    RuleValue,
)

AMS = ZoneInfo("Europe/Amsterdam")
VAT = 1.21
TAX_2026 = 0.09161
TAX_2027 = 0.08802
MARKET = 0.10
MARGIN = 0.015  # TariffRules default purchase margin
EXPORT_ADJ = 0.0182  # TariffRules default export adjustment


def _cfg(**kw) -> SimpleNamespace:
    base = {"tariff_rules_from": "", "supplier_id": "synthetic_supplier"}
    return SimpleNamespace(**{**base, **kw})


def _window() -> list[datetime]:
    """Eight quarters from 23:00 on 2026-12-31 to 00:45 on 2027-01-01 (local)."""
    first = datetime(2026, 12, 31, 23, 0, tzinfo=AMS).astimezone(UTC)
    return [first + timedelta(minutes=15 * i) for i in range(8)]


def _no_tax_rules():
    gap = RuleValue(None, MISSING, "not published")
    return replace(
        DUTCH_RULES,
        years=tuple(replace(y, energy_tax_eur_kwh=gap) for y in DUTCH_RULES.years),
    )


def test_boundary_import_and_export_across_2027_01_01():
    opts = options_from_config(_cfg())
    assert opts.automatic_rules
    starts = _window()
    fb = [9.0] * 8
    res = priced_intervals_checked([MARKET] * 8, starts, opts, AMS, fb, fb)
    assert res.unconfirmed == (False,) * 8
    before, after = res.imports[:4], res.imports[4:]
    assert before == [pytest.approx((MARKET + MARGIN + TAX_2026) * VAT)] * 4
    assert after == [pytest.approx((MARKET + MARGIN + TAX_2027) * VAT)] * 4
    assert before[0] != pytest.approx(after[0])
    # netting until the end of 2026: export equals import; none from 2027
    assert res.exports[:4] == res.imports[:4]
    assert res.exports[4:] == [pytest.approx(MARKET + EXPORT_ADJ)] * 4
    assert res.exports[4] != pytest.approx(res.imports[4])


def test_boundary_is_local_midnight_not_utc():
    starts = _window()
    opts = options_from_config(_cfg())
    imp, _ = prices_for_quarters([MARKET] * 8, starts, opts, AMS)
    # 23:45 local on 2026-12-31 is 22:45 UTC: still the 2026 value
    assert imp[3] == pytest.approx((MARKET + MARGIN + TAX_2026) * VAT)
    assert imp[4] == pytest.approx((MARKET + MARGIN + TAX_2027) * VAT)


def test_explicit_date_is_a_user_override():
    opts = options_from_config(_cfg(tariff_rules_from="2026-12-31"))
    assert not opts.automatic_rules
    assert opts.rules_from_source == "override"
    imp, exp = prices_for_quarters([MARKET] * 8, _window(), opts, AMS)
    # the override date is the 31st: no netting in the whole window
    assert all(e == pytest.approx(MARKET + EXPORT_ADJ) for e in exp)
    assert imp[0] == pytest.approx((MARKET + MARGIN + TAX_2026) * VAT)


@pytest.mark.parametrize(
    "cfg",
    [
        SimpleNamespace(),
        _cfg(),
        _cfg(tariff_rules_from=None),
        _cfg(tariff_rules_from="   "),
        _cfg(tariff_rules_from="2027-01-01"),
        _cfg(tariff_rules_from=date(2026, 6, 1)),
        _cfg(energy_tax_eur_kwh=None, energy_tax_table=""),
    ],
)
def test_no_config_shape_returns_none(cfg):
    opts = options_from_config(cfg)
    assert opts is not None
    assert opts.rules_from is not None


@pytest.mark.parametrize(
    "cfg",
    [
        _cfg(tariff_rules_from="not-a-date"),
        _cfg(tariff_rules_from=datetime(2027, 1, 1)),
        _cfg(energy_tax_eur_kwh=-1),
        _cfg(energy_tax_table="garbage"),
    ],
)
def test_malformed_config_raises_instead_of_returning_none(cfg):
    with pytest.raises(ValueError, match=r"must be|ISO date"):
        options_from_config(cfg)


def test_mapping_none_and_empty_are_automatic_not_none():
    for raw in (None, {}, {"tariff_rules_from": ""}):
        opts = options_from_mapping(raw)
        assert opts is not None
        assert opts.automatic_rules
        assert opts.rules_from == DUTCH_RULES.netting_ends


def test_no_bare_price_in_automatic_mode():
    """The empty date never prices without the statutory tax."""
    opts = options_from_config(_cfg())
    assert opts.energy_tax_eur_kwh == 0.0 and not opts.energy_tax_override
    imp, _ = prices_for_quarters([MARKET] * 8, _window(), opts, AMS)
    assert all(p > MARKET * VAT for p in imp)


def test_missing_tax_is_unconfirmed_fallback_never_zero_tax():
    gap = _no_tax_rules()
    opts = options_from_config(_cfg())
    fb_i, fb_e = [0.5] * 8, [0.2] * 8
    res = priced_intervals_checked([MARKET] * 8, _window(), opts, AMS, fb_i, fb_e, gap)
    assert res.unconfirmed == (True,) * 8
    assert res.imports == fb_i and res.exports == fb_e
    bare = MARKET * VAT
    assert bare not in res.imports
    with pytest.raises(ValueError, match="energy tax is not known"):
        prices_for_quarters([MARKET] * 8, _window(), opts, AMS, gap)


def test_missing_tax_in_one_year_flags_only_that_side():
    gap = RuleValue(None, MISSING, "not published")
    y26, y27 = DUTCH_RULES.years
    rules = replace(DUTCH_RULES, years=(y26, replace(y27, energy_tax_eur_kwh=gap)))
    opts = options_from_config(_cfg())
    fb = [9.0] * 8
    res = priced_intervals_checked([MARKET] * 8, _window(), opts, AMS, fb, fb, rules)
    assert res.unconfirmed == (False,) * 4 + (True,) * 4
    assert res.imports[4:] == [9.0] * 4
    assert res.imports[0] == pytest.approx((MARKET + MARGIN + TAX_2026) * VAT)


def test_assessment_flags_missing_tax_and_import_equals_export():
    opts = options_from_config(_cfg())
    out = assess_tariffs(opts, None, date(2027, 1, 5), rule_set=_no_tax_rules())
    assert not out.confirmed
    assert "missing_energy_tax" in out.reasons
    same = assess_tariffs(
        opts,
        None,
        date(2027, 1, 5),
        import_prices=[0.3, 0.4],
        export_prices=[0.3, 0.4],
    )
    assert "import_equals_export" in same.reasons
    netted = assess_tariffs(
        opts,
        None,
        date(2026, 12, 31),
        import_prices=[0.3, 0.4],
        export_prices=[0.3, 0.4],
    )
    assert "import_equals_export" not in netted.reasons
    ok = assess_tariffs(
        opts,
        None,
        date(2026, 12, 31),
        import_prices=[0.3, 0.4],
        export_prices=[0.1, 0.2],
    )
    assert ok.confirmed
