"""Net metering across the 2026/2027 boundary: prices, check and arbitrage block.

Synthetic quarter-hour windows go through the real price pipeline
(``priced_intervals_checked``) and ``assess_tariffs``. ``block_arbitrage`` is
``not assessment.confirmed``, as ``ems_bridge`` sets it.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.alpha_ems_manager.ems.tariffs import (
    TariffOptions,
    assess_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    priced_intervals_checked,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Source,
)
from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

AMS = ZoneInfo("Europe/Amsterdam")
Q = timedelta(minutes=15)
# Automatic rules: the statutory netting end drives the split.
OPTS = TariffOptions(rules_from=date(2027, 1, 1), energy_tax_eur_kwh=0.12)


def _quarters(start: datetime, end: datetime) -> list[datetime]:
    """Aware quarter starts in [start, end), stepped in UTC (DST safe)."""
    out: list[datetime] = []
    t = start.astimezone(UTC)
    stop = end.astimezone(UTC)
    while t < stop:
        out.append(t)
        t += Q
    return out


def _day(d: date) -> list[datetime]:
    nxt = d + timedelta(days=1)
    return _quarters(
        datetime(d.year, d.month, d.day, tzinfo=AMS),
        datetime(nxt.year, nxt.month, nxt.day, tzinfo=AMS),
    )


def _market(n: int) -> list[float]:
    # Non-flat synthetic profile.
    return [0.05 + 0.001 * (k % 24) for k in range(n)]


def _price(starts: list[datetime], options: TariffOptions = OPTS):
    mkt = _market(len(starts))
    res = priced_intervals_checked(mkt, starts, options, AMS, mkt, mkt)
    assert not any(res.unconfirmed)
    return res.imports, res.exports


def _assess(starts, imp, exp, resolution=None, options: TariffOptions = OPTS):
    out = assess_tariffs(
        options,
        resolution,
        starts[0].astimezone(AMS).date(),
        import_prices=imp,
        export_prices=exp,
        starts=starts,
        tz=AMS,
    )
    return out, not out.confirmed  # (assessment, block_arbitrage)


def _resolution(confirmed: bool) -> Resolution:
    comp = Component(
        kind="purchase_markup",
        value=0.01,
        unit="eur_kwh",
        incl_vat=False,
        condition=None,
        confirmed=confirmed,
        note=None,
    )
    profile = Profile(
        supplier_id="s",
        contract_id="c",
        valid_from=date(2026, 1, 1),
        valid_to=None,
        version=1,
        source=Source("https://example.test", date(2026, 1, 1), None),
        resolution="quarter",
        battery_double_tax="unknown",
        components=(comp,),
    )
    return Resolution(profile, False, ())


def test_2026_netting_import_equals_export_is_confirmed() -> None:
    starts = _day(date(2026, 6, 15))
    imp, exp = _price(starts)
    assert imp == exp
    out, block = _assess(starts, imp, exp)
    assert out.confirmed and out.reasons == ()
    assert block is False


def test_2027_feed_in_differs_and_equal_series_is_flagged() -> None:
    starts = _day(date(2027, 1, 1))
    imp, exp = _price(starts)
    assert imp != exp
    out, block = _assess(starts, imp, exp)
    assert out.confirmed and block is False
    # A flat equal series after netting is a guess: blocked.
    out, block = _assess(starts, imp, list(imp))
    assert out.reasons == ("import_equals_export",)
    assert block is True


def test_window_across_the_year_boundary_follows_the_steps() -> None:
    starts = _quarters(
        datetime(2026, 12, 31, 12, tzinfo=AMS), datetime(2027, 1, 1, 12, tzinfo=AMS)
    )
    assert len(starts) == 96
    imp, exp = _price(starts)
    half = 48  # 2026-12-31 12:00 .. 24:00 is netted
    assert imp[:half] == exp[:half]
    assert all(i != e for i, e in zip(imp[half:], exp[half:], strict=True))
    out, block = _assess(starts, imp, exp)
    assert out.confirmed and block is False
    # Equal series: the netted half is fine, the 2027 half is not.
    out, block = _assess(starts, imp, list(imp))
    assert out.reasons == ("import_equals_export",)
    assert block is True
    # Equal series only in the netted half stays confirmed.
    mixed = list(imp[:half]) + list(exp[half:])
    out, block = _assess(starts, imp, mixed)
    assert out.confirmed and block is False
    # A window entirely inside 2026 never flags equal prices.
    first = starts[:half]
    out, _ = _assess(first, imp[:half], imp[:half])
    assert out.confirmed


def test_unconfirmed_supplier_component_blocks_in_2026() -> None:
    starts = _day(date(2026, 6, 15))
    imp, exp = _price(starts)
    out, block = _assess(starts, imp, exp, _resolution(False))
    assert out.reasons == ("unconfirmed_supplier_profile:purchase_markup",)
    assert block is True
    out, block = _assess(starts, imp, exp, _resolution(True))
    assert out.confirmed and block is False


def test_dst_days_keep_92_and_100_quarters_and_the_split() -> None:
    for day, count in ((date(2026, 3, 29), 92), (date(2026, 10, 25), 100)):
        starts = _day(day)
        assert len(starts) == count
        imp, exp = _price(starts)
        assert imp == exp  # still netted on both days
        out, block = _assess(starts, imp, exp)
        assert out.confirmed and block is False
    # DST days next to the boundary do not shift it: 31 Dec 23:45 local is
    # netted, 1 Jan 00:00 local is not.
    starts = _quarters(
        datetime(2026, 12, 31, 23, 45, tzinfo=AMS),
        datetime(2027, 1, 1, 0, 15, tzinfo=AMS),
    )
    imp, exp = _price(starts)
    assert imp[0] == exp[0]
    assert imp[1] != exp[1]
