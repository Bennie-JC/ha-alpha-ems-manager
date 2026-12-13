"""Golden tests for the per-quarter supplier tariff calculator (invented data)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry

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


def test_confirmed_fraction_markup_scales_the_market_price():
    starts = day_starts(date(2026, 6, 1))[:2]
    reg = registry(
        profile(
            [
                {**comp("feed_in_markup", 0.5), "unit": "fraction_of_supply_tariff"},
                comp("feed_in_markup", 0.01),
            ]
        )
    )
    t = calc(reg, [0.10, -0.20], starts)
    assert t[0].net_feed_in == pytest.approx(0.10 * 1.5 + 0.01)
    assert t[1].net_feed_in == pytest.approx(-0.20 * 1.5 + 0.01)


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
