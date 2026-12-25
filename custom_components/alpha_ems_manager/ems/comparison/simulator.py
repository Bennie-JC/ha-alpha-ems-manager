"""Annual cost simulator for one registry contract profile (pure Python).

No Home Assistant imports and no tariff constants: the profile (#494), the
rule set (#495) and every quantity come from the caller. Amounts are a *net
result* in EUR over the simulated period: positive = money earned, negative =
money paid. ``total_low`` is therefore the worst case and ``total_high`` the
best case.

VAT: every registry component states ``incl_vat``. A value with
``incl_vat`` False excludes VAT and the rule-set VAT rate is added; a value
with ``incl_vat`` True is used as stated. This holds for bonuses, feed-in
markups and fees, purchase markups and fixed costs alike. Market price flows
and the energy tax carry VAT on the import side only.

A component counts as confirmed only when the registry marks it confirmed and
its condition (if any) is in ``confirmed_conditions``. An unconfirmed
component contributes either nothing or its full amount, so it spans a range
from 0 to its amount. The annual netting credit is a separate yearly line
item (``netting_credit``), never part of the per-quarter prices. Only totals
and per-component sums are returned, never per-quarter values.

Fraction units: a ``feed_in_bonus`` with unit ``fraction`` is a fraction of
the export market value, ``market_export = sum(export_kwh[q] * market[q])``
(EUR excl. VAT). Amount = ``value * market_export``, with no VAT factor: the
base is the bare market value. A ``feed_in_markup`` with unit
``fraction_of_supply_tariff`` is a statutory floor, the same rule as the
tariff calculator (``floor_feed_in``): per quarter the feed-in price is
``max(price without it, value * market)`` while ``market > 0``; its amount is
the export-weighted top-up over the price without it. Every other unit keeps
the EUR/kWh behaviour (``export_kwh * value``).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from ..tariffs.calculator import floor_feed_in
from ..tariffs.registry import Component, Profile, feed_in_sign
from ..tariffs.rules import (
    CONFIRMED,
    DUTCH_RULES,
    RuleSet,
    netting_active_at,
    rules_at,
)
from .netting import netting_credit

MONTHS_PER_YEAR = 12
EXCLUDED = "excluded"
# Comparison-only status; not a tariff rule status (see tariffs/rules.py).
COMPARISON_UNCONFIRMED = "unconfirmed"

BATTERY_CORRECTION = "battery_double_tax_correction"

# A feed_in_bonus in this unit is a published cap, not a per-kWh price.
BONUS_CAP_UNIT = "eur_per_contract_year_max"


@dataclass(frozen=True, slots=True)
class ComponentResult:
    """One cost component: net result range in EUR, status and source date."""

    name: str
    low: float
    high: float
    status: str  # "confirmed", "unconfirmed" or "excluded"
    source_date: date | None


@dataclass(frozen=True, slots=True)
class SimulationResult:
    """Annual result: totals, per-component sums and the provisional flag."""

    total_low: float
    total_high: float
    components: tuple[ComponentResult, ...]
    provisional: bool


def _span(amount: float, counts: bool) -> tuple[float, float]:
    if counts:
        return amount, amount
    return min(0.0, amount), max(0.0, amount)


def _incl(value: float, incl_vat: bool, vat: float) -> float:
    return value if incl_vat else value * (1.0 + vat)


def _is_confirmed(comp: Component, confirmed_conditions: Collection[str]) -> bool:
    if comp.condition is not None and comp.condition not in confirmed_conditions:
        return False
    return comp.confirmed


def _is_floor(comp: Component) -> bool:
    return comp.kind == "feed_in_markup" and comp.unit == "fraction_of_supply_tariff"


def _is_fraction(comp: Component) -> bool:
    return (comp.kind == "feed_in_bonus" and comp.unit == "fraction") or _is_floor(comp)


def _feed_base(
    profile: Profile, confirmed_conditions: Collection[str], vat: float
) -> float:
    """Per-kWh feed-in terms of the confirmed components, without any floor."""
    total = 0.0
    for c in profile.components:
        if not _is_confirmed(c, confirmed_conditions) or _is_floor(c):
            continue
        if c.kind == "feed_in_bonus" and c.unit == "fraction":
            continue
        total += feed_in_sign(c.kind) * _incl(c.value, c.incl_vat, vat)
    return total


def _floor_amounts(
    profile: Profile,
    market: Sequence[float],
    export_kwh: Sequence[float],
    base_terms: float,
    confirmed_conditions: Collection[str],
) -> dict[int, float]:
    """Export-weighted floor top-up (EUR) per floor component, by list index.

    Only the largest confirmed floor applies, as in the calculator, so the
    whole confirmed top-up goes to that component (the first one on a tie) and
    the other confirmed floors get 0. An unconfirmed floor gets the extra
    top-up it would add on top of the confirmed floor, so it spans 0 to that.
    """
    floors = [(i, c) for i, c in enumerate(profile.components) if _is_floor(c)]
    confirmed = [(i, c) for i, c in floors if _is_confirmed(c, confirmed_conditions)]
    frac = max((c.value for _, c in confirmed), default=0.0)

    def _top_up(fraction: float) -> float:
        return sum(
            e * (floor_feed_in(m + base_terms, m, fraction) - (m + base_terms))
            for e, m in zip(export_kwh, market, strict=True)
        )

    confirmed_top_up = _top_up(frac)
    out = {i: 0.0 for i, _ in floors}
    if confirmed:
        largest = max(confirmed, key=lambda ic: ic[1].value)[0]
        out[largest] = confirmed_top_up
    for i, c in floors:
        if not _is_confirmed(c, confirmed_conditions):
            out[i] = _top_up(max(frac, c.value)) - confirmed_top_up
    return out


def _status(confirmed: bool) -> str:
    return CONFIRMED if confirmed else COMPARISON_UNCONFIRMED


def _build(
    profile: Profile,
    *,
    vat: float,
    sums: dict[str, float],
    market_export: float,
    floor_amounts: dict[int, float],
    confirmed_conditions: Collection[str],
    double_tax: str,
    correction: float,
    overlapping: Collection[str],
    source_date: date | None,
) -> list[ComponentResult]:
    """Components for one battery double-tax outcome (``yes`` or ``no``)."""
    out: list[ComponentResult] = []
    seen: dict[str, int] = {}
    imp, exp = sums["import"], sums["export"]
    for idx, comp in enumerate(profile.components):
        if comp.value is None or (
            comp.kind == "feed_in_bonus" and comp.unit == BONUS_CAP_UNIT
        ):
            # A missing price, or a bonus cap per contract year (not a per-kWh
            # rate): a zero-width, unconfirmed span (never invented, never
            # priced per kWh).
            seen[comp.kind] = seen.get(comp.kind, 0) + 1
            name = (
                comp.kind if seen[comp.kind] == 1 else f"{comp.kind}#{seen[comp.kind]}"
            )
            out.append(
                ComponentResult(name, 0.0, 0.0, COMPARISON_UNCONFIRMED, source_date)
            )
            continue
        amount_incl = _incl(comp.value, comp.incl_vat, vat)
        if comp.kind == "purchase_markup":
            amount = -imp * amount_incl
        elif _is_floor(comp):
            amount = floor_amounts[idx]
        elif _is_fraction(comp):
            amount = comp.value * market_export
        elif feed_in_sign(comp.kind):
            amount = feed_in_sign(comp.kind) * exp * amount_incl
        else:  # fixed_monthly, feed_in_fee_fixed_month
            amount = -MONTHS_PER_YEAR * amount_incl
        seen[comp.kind] = seen.get(comp.kind, 0) + 1
        name = comp.kind if seen[comp.kind] == 1 else f"{comp.kind}#{seen[comp.kind]}"
        if (
            comp.kind == "feed_in_bonus"
            and double_tax == "yes"
            and comp.condition in overlapping
        ):
            out.append(ComponentResult(name, 0.0, 0.0, EXCLUDED, source_date))
            continue
        confirmed = _is_confirmed(comp, confirmed_conditions)
        low, high = _span(amount, confirmed)
        out.append(ComponentResult(name, low, high, _status(confirmed), source_date))
    credit = correction if double_tax == "yes" else 0.0
    out.append(ComponentResult(BATTERY_CORRECTION, credit, credit, CONFIRMED, None))
    return out


def _merge(a: list[ComponentResult], b: list[ComponentResult]) -> list[ComponentResult]:
    merged: list[ComponentResult] = []
    for x, y in zip(a, b, strict=True):
        differs = (x.low, x.high, x.status) != (y.low, y.high, y.status)
        status = x.status if not differs else COMPARISON_UNCONFIRMED
        merged.append(
            replace(x, low=min(x.low, y.low), high=max(x.high, y.high), status=status)
        )
    return merged


def simulate_annual_cost(
    profile: Profile,
    *,
    local_date: date,
    market: Sequence[float],
    import_kwh: Sequence[float],
    export_kwh: Sequence[float],
    years: Sequence[int],
    confirmed_conditions: Collection[str] = frozenset(),
    battery_double_tax_correction_eur: float = 0.0,
    overlapping_conditions: Collection[str] = frozenset(),
    energy_tax_alt_eur_kwh: float | None = None,
    rule_set: RuleSet = DUTCH_RULES,
    quarter_dates: Sequence[date] | None = None,
) -> SimulationResult:
    """Return the annual net result of ``profile`` for the given quarter flows.

    ``market`` (EUR/kWh excl. VAT), ``import_kwh``, ``export_kwh`` and
    ``years`` (calendar year per quarter, for the netting step) hold one value
    per quarter; any length works (92, 96 or 100 quarters per day). The
    ``rule_set`` year of ``local_date`` supplies energy tax, tax reduction and
    VAT with their status. ``battery_double_tax_correction_eur`` is the
    caller's yearly credit (incl. VAT) when the profile says ``yes``; with
    ``unknown`` both outcomes form a range. Bonuses whose condition is in
    ``overlapping_conditions`` cover the same effect and are excluded when the
    correction counts. ``energy_tax_alt_eur_kwh`` is the other energy tax
    value for the range while the rule is unconfirmed. ``quarter_dates`` holds
    the local date per quarter: only quarters before ``rule_set.netting_ends``
    net, so a series that crosses the end date nets its earlier quarters and
    the ``netting_credit`` component is left out when none qualifies. The
    netting fraction of a partly netted year is computed over the netted
    quarters only. Without ``quarter_dates`` the whole series follows
    ``local_date``.
    """
    lengths = {len(market), len(import_kwh), len(export_kwh), len(years)}
    if quarter_dates is not None:
        lengths.add(len(quarter_dates))
    if len(lengths) > 1:
        raise ValueError("all input sequences must have the same length")
    vat_rule = rule_set.vat
    if vat_rule.value is None:
        raise ValueError("the rule set has no VAT rate")
    vat = vat_rule.value
    year_rules = rules_at(local_date, rule_set)
    source_date = profile.source.doc_date or profile.source.retrieved_at
    imp_total = float(sum(import_kwh))
    exp_total = float(sum(export_kwh))
    sums = {"import": imp_total, "export": exp_total}

    comps: list[ComponentResult] = []
    market_import = sum(i * m for i, m in zip(import_kwh, market, strict=True))
    market_export = sum(e * m for e, m in zip(export_kwh, market, strict=True))
    comps.append(
        ComponentResult(
            "market_import",
            -market_import * (1.0 + vat),
            -market_import * (1.0 + vat),
            _status(vat_rule.status == CONFIRMED),
            None,
        )
    )
    comps.append(
        ComponentResult("market_export", market_export, market_export, CONFIRMED, None)
    )

    tax_rule = year_rules.energy_tax_eur_kwh
    if tax_rule.value is None and energy_tax_alt_eur_kwh is None:
        # An unset tax is never priced as 0: the caller must give a bound.
        raise ValueError("energy tax is not known; pass energy_tax_alt_eur_kwh")
    tax = tax_rule.value if tax_rule.value is not None else energy_tax_alt_eur_kwh
    tax_cost = -imp_total * tax * (1.0 + vat)
    if tax_rule.status == CONFIRMED:
        lo = hi = tax_cost
    else:
        alt = -imp_total * (energy_tax_alt_eur_kwh or 0.0) * (1.0 + vat)
        lo, hi = (min(tax_cost, alt), max(tax_cost, alt))
        if energy_tax_alt_eur_kwh is None:
            lo = hi = tax_cost
    comps.append(
        ComponentResult(
            "energy_tax", lo, hi, _status(tax_rule.status == CONFIRMED), None
        )
    )

    red_rule = year_rules.tax_reduction_eur_year
    reduction = (red_rule.value or 0.0) * (1.0 + vat)
    red_known = red_rule.value is not None
    lo, hi = _span(reduction, red_rule.status == CONFIRMED and red_known)
    comps.append(
        ComponentResult(
            "tax_reduction",
            lo,
            hi,
            _status(red_rule.status == CONFIRMED and red_known),
            None,
        )
    )

    base_terms = _feed_base(profile, confirmed_conditions, vat)
    kwargs = {
        "vat": vat,
        "floor_amounts": _floor_amounts(
            profile, market, export_kwh, base_terms, confirmed_conditions
        ),
        "sums": sums,
        "market_export": market_export,
        "confirmed_conditions": confirmed_conditions,
        "correction": battery_double_tax_correction_eur,
        "overlapping": overlapping_conditions,
        "source_date": source_date,
    }
    if profile.battery_double_tax == "unknown":
        profile_comps = _merge(
            _build(profile, double_tax="yes", **kwargs),  # type: ignore[arg-type]
            _build(profile, double_tax="no", **kwargs),  # type: ignore[arg-type]
        )
    else:
        profile_comps = _build(profile, double_tax=profile.battery_double_tax, **kwargs)  # type: ignore[arg-type]
    comps.extend(profile_comps)

    if quarter_dates is None:
        keep = [True] * len(market) if netting_active_at(local_date, rule_set) else []
    else:
        keep = [d < rule_set.netting_ends for d in quarter_dates]
    if any(keep):
        confirmed = [
            c for c in profile.components if _is_confirmed(c, confirmed_conditions)
        ]

        def _sum_kind(kind: str) -> float:
            return sum(
                _incl(c.value, c.incl_vat, vat) for c in confirmed if c.kind == kind
            )

        markup = _sum_kind("purchase_markup")
        feed = base_terms
        import_price = [(m + tax) * (1.0 + vat) + markup for m in market]
        floors = [c.value for c in confirmed if _is_floor(c)]
        frac = max(floors, default=0.0)
        export_price = [floor_feed_in(m + feed, m, frac) for m in market]

        def _masked(seq: Sequence[Any]) -> list[Any]:
            return [v for v, k in zip(seq, keep, strict=True) if k]

        credit = netting_credit(
            _masked(years),
            _masked(import_kwh),
            _masked(export_kwh),
            _masked(import_price),
            _masked(export_price),
        )
        comps.append(ComponentResult("netting_credit", credit, credit, CONFIRMED, None))

    total_low = sum(c.low for c in comps)
    total_high = sum(c.high for c in comps)
    if profile.battery_double_tax == "unknown":
        # The overlap makes a plain sum of per-component bounds too wide: use
        # the two joint outcomes instead.
        totals = []
        for outcome in ("yes", "no"):
            part = _build(profile, double_tax=outcome, **kwargs)  # type: ignore[arg-type]
            others = [c for c in comps if c.name not in {p.name for p in profile_comps}]
            totals.append(
                (
                    sum(c.low for c in others) + sum(c.low for c in part),
                    sum(c.high for c in others) + sum(c.high for c in part),
                )
            )
        total_low = min(t[0] for t in totals)
        total_high = max(t[1] for t in totals)
    provisional = (
        any(c.status == COMPARISON_UNCONFIRMED for c in comps)
        or total_low != total_high
    )
    return SimulationResult(total_low, total_high, tuple(comps), provisional)
