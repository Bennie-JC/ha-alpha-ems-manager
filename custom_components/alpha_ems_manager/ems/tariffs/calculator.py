"""Pure per-quarter supplier tariff calculator (no Home Assistant imports).

Turns a market price series and a registry profile into the import price, net
feed-in price and an earns/costs flag per quarter. Additive: the production
path is still ``quarter_prices``. No rate is hard-coded: the energy tax and the
VAT rate are inputs, and the energy tax (excl. VAT) is added exactly once.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo

from .registry import (
    FEED_IN_PER_KWH_KINDS,
    Profile,
    Registry,
    feed_in_sign,
    profile_at,
)
from .terms import unconfirmed_kinds


@dataclass(frozen=True, slots=True)
class QuarterTariff:
    """Prices for one quarter; money in EUR, per kWh unless named otherwise.

    ``fixed_monthly_eur`` (incl. VAT) and ``feed_in_fixed_month_eur`` (no VAT)
    are EUR per month and are never part of the per-kWh prices.
    """

    start: datetime
    import_price: float
    net_feed_in: float
    earns: bool
    fixed_monthly_eur: float
    feed_in_fixed_month_eur: float
    #: Kinds of unconfirmed components skipped in the amounts above. Those
    #: amounts then miss them: they are unknown, not a confirmed 0.
    unconfirmed_kinds: tuple[str, ...] = ()


# Kinds that are added as EUR/kWh; a fraction unit would be silently wrong.
_PER_KWH_ONLY = ("feed_in_markup", "feed_in_bonus")
# The one fraction unit that is supported: a statutory floor on feed-in, as a
# share of the bare market (supply) price.
FRACTION_UNIT = "fraction_of_supply_tariff"


def floor_feed_in(base: float, market: float, fraction: float) -> float:
    """Feed-in price with a statutory floor of ``fraction * market``.

    ``base`` is the feed-in price without the floor component. The floor only
    applies while the market price is positive: at ``market <= 0`` it never
    lifts the price. Shared by the calculator and the comparison simulator.
    """
    if market <= 0.0 or fraction <= 0.0:
        return base
    return max(base, fraction * market)


def _sum(profile: Profile, kind: str, *, confirmed_only: bool = True) -> float:
    total = 0.0
    for c in profile.components:
        if c.kind != kind or not (c.confirmed or not confirmed_only):
            continue
        if c.value is None:
            continue  # missing: never read as 0
        if kind == "feed_in_markup" and c.unit == FRACTION_UNIT:
            continue  # a floor, applied by markup_fraction
        if kind in _PER_KWH_ONLY and c.unit != "eur_per_kwh":
            raise ValueError(f"unsupported unit {c.unit!r} for {kind}")
        total += c.value
    return total


def markup_fraction(profile: Profile) -> float:
    """Largest confirmed fraction floor of the bare market price (0 if none)."""
    return max(
        (
            c.value
            for c in profile.components
            if c.kind == "feed_in_markup" and c.unit == FRACTION_UNIT and c.confirmed
        ),
        default=0.0,
    )


def _markup_excl_vat(profile: Profile, vat: float) -> float:
    total = 0.0
    for c in profile.components:
        if c.kind == "purchase_markup" and c.confirmed:
            total += c.value / (1.0 + vat) if c.incl_vat else c.value
    return total


def _tariff_for(
    start: datetime,
    m: float,
    profile: Profile,
    energy_tax_excl: float,
    vat: float,
    export_floor: float | None,
) -> QuarterTariff:
    import_price = (m + _markup_excl_vat(profile, vat) + energy_tax_excl) * (1.0 + vat)
    base = m + sum(
        feed_in_sign(kind) * _sum(profile, kind)
        for kind in sorted(FEED_IN_PER_KWH_KINDS)
    )
    net = floor_feed_in(base, m, markup_fraction(profile))
    if export_floor is not None:
        net = max(net, export_floor)
    fixed = sum(
        c.value if c.incl_vat else c.value * (1.0 + vat)
        for c in profile.components
        if c.kind == "fixed_monthly" and c.confirmed
    )
    return QuarterTariff(
        start=start,
        import_price=import_price,
        net_feed_in=net,
        earns=net > 0.0,
        fixed_monthly_eur=fixed,
        feed_in_fixed_month_eur=_sum(profile, "feed_in_fee_fixed_month"),
        unconfirmed_kinds=unconfirmed_kinds(profile),
    )


def supplier_quarter_tariffs(
    market: Sequence[float],
    starts: Sequence[datetime],
    registry: Registry,
    supplier_id: str,
    contract_id: str,
    tz: tzinfo,
    *,
    energy_tax_excl: float,
    vat: float,
    export_floor: float | None = None,
) -> list[QuarterTariff | None]:
    """Return one ``QuarterTariff`` per quarter, ``None`` without a profile.

    A confirmed ``feed_in_markup`` or ``feed_in_bonus`` whose unit is not
    ``eur_per_kwh`` raises ``ValueError`` (unconfirmed ones are skipped first).
    The one exception is a confirmed ``feed_in_markup`` in unit
    ``fraction_of_supply_tariff``: a statutory floor, so the net feed-in price
    is ``max(price without it, value * m)`` while ``m > 0`` (see
    ``floor_feed_in``). The ``fraction`` bonus is still refused; its fraction
    pricing lives in the comparison simulator.

    ``starts`` are aware datetimes (UTC); each is converted to ``tz`` to pick
    the profile by local date, so a profile change at local midnight switches
    exactly there and a clock-change day gives 92 or 100 results.

    import = (m + markup_excl + energy_tax_excl) * (1 + vat); a markup marked
    ``incl_vat`` is first divided by (1 + vat). Feed-in carries no VAT:
    net = m + feed_in_markup - fee_per_kwh + confirmed bonuses, then the floor.
    Unconfirmed
    components never count. ``earns`` is ``net > 0``.
    """
    if len(market) != len(starts):
        raise ValueError("market and starts must have the same length")
    cache: dict[date, Profile | None] = {}
    out: list[QuarterTariff | None] = []
    for start, m in zip(starts, market, strict=True):
        local = start.astimezone(tz).date()
        if local not in cache:
            cache[local] = profile_at(registry, supplier_id, contract_id, local)
        profile = cache[local]
        if profile is None:
            out.append(None)
        else:
            out.append(
                _tariff_for(start, m, profile, energy_tax_excl, vat, export_floor)
            )
    return out
