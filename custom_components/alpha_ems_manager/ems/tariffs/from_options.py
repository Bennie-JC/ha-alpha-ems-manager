"""Option-driven price builder: netting before a date, 2027 rules from it.

Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from typing import Any

from .model import TariffRules, quarter_prices
from .rule_status import FieldStatus, tariff_rule_statuses
from .rules import (
    CONFIRMED,
    DUTCH_RULES,
    RuleSet,
    energy_tax_at,
    netting_active_at,
    rules_for,
)

# Fallback for an option the caller left unset (no supplier profile applied).
# These are the numeric values the pricing always used when they were omitted;
# they are named here, not hidden in `TariffRules`. A caller with a profile
# passes its own terms (`purchase_margin_eur_kwh`, `export_adjustment_eur_kwh`).
_UNSET_PURCHASE_MARGIN_EUR_KWH = 0.015
_UNSET_EXPORT_ADJUSTMENT_EUR_KWH = 0.0182


def _year_in_table(day: date, rules: RuleSet) -> bool:
    return bool(rules.years) and rules.years[0].year <= day.year <= rules.years[-1].year


def tariff_rules_missing(
    raw_rules_from: Any, now_local_date: date, rules: RuleSet = DUTCH_RULES
) -> bool:
    """True in automatic mode when the table has no confirmed energy tax for the day.

    A set option (manual override) is never missing, even when malformed: the
    form validates it. An empty option means automatic: it is missing when the
    statutory table has no confirmed rule for ``now_local_date``, also when the
    date lies outside the table's years. Never raises. Only the repair issue and
    the price-unavailable reason read this; there is no "date is not set"
    warning any more. The caller passes the local date; there is no clock here.
    """
    if raw_rules_from is not None and str(raw_rules_from).strip():
        return False
    try:
        if not _year_in_table(now_local_date, rules):
            return True
        return rules_for(now_local_date, rules).energy_tax_eur_kwh.status != CONFIRMED
    except (StopIteration, ValueError, AttributeError, IndexError):
        return True


@dataclass(frozen=True)
class TariffOptions:
    """Tariff options. Prices in EUR/kWh, excl. VAT.

    ``rules_from`` is the single switch: quarters whose local date is before it
    use netting, quarters on or after it use the 2027 rules. With
    ``automatic_rules`` (no date entered) it is the statutory netting end and the
    energy tax comes from the statutory table. ``export_tax_refund_eur_kwh`` is a
    flat amount per exported kWh, applied on or after ``rules_from`` only. The
    optional export floor (None = off) and the per-kWh feed-in fee follow the
    same rule.
    """

    rules_from: date | None = None
    energy_tax_eur_kwh: float = 0.0
    export_tax_refund_eur_kwh: float = 0.0
    export_floor_eur_kwh: float | None = None
    feed_in_fee_eur_kwh: float = 0.0
    energy_tax_table: tuple[tuple[date, float], ...] = ()
    #: Supplier profile terms, excl. VAT. ``None`` uses the named fallback
    #: constants in this module; set only when a confirmed supplier profile is
    #: applied. The
    #: export adjustment holds the profile's feed-in compensation (markup plus
    #: bonus) only; its per-kWh fee is ``feed_in_fee_profile_eur_kwh`` and adds to
    #: the user's ``feed_in_fee_eur_kwh``. The fixed monthly fee is informational:
    #: it is never part of a per-kWh price.
    purchase_margin_eur_kwh: float | None = None
    export_adjustment_eur_kwh: float | None = None
    feed_in_fee_profile_eur_kwh: float | None = None
    feed_in_fee_fixed_month_eur: float | None = None
    export_floor_fraction_profile: float | None = None
    #: Per-profile terms for a window that spans profile changes (excl. VAT):
    #: ``(valid_from, margin, compensation, fee, fixed_month, floor_fraction)``,
    #: ascending by ``valid_from``. A quarter whose local date is not in
    #: ``unresolved_profile_dates`` takes the row with the latest ``valid_from``
    #: on or before that date. Empty keeps the plain path (the scalar profile
    #: fields above).
    profile_terms: tuple[tuple[date, float, float, float, float, float], ...] = ()
    #: Local dates of window quarters with no resolved profile. They are priced
    #: on the plain option path (never with another period's profile) and are
    #: listed here so a caller can gate trading on them.
    unresolved_profile_dates: tuple[date, ...] = ()
    #: True when the user left the date empty: the statutory table drives it.
    automatic_rules: bool = False
    #: ``"auto"`` (statutory netting end, no date entered) or ``"override"`` (a
    #: stored date wins).
    rules_from_source: str = "auto"

    @property
    def energy_tax_override(self) -> bool:
        """True when the user set a flat tax above 0 or a tax table.

        A flat 0.0 cannot be told from unset, so it is not an override.
        """
        return self.energy_tax_eur_kwh > 0.0 or bool(self.energy_tax_table)


@dataclass(frozen=True)
class PricedIntervals:
    """Prices per interval plus one flag each: True = built on a missing tax.

    An unconfirmed interval holds the fallback value, never a price without tax.
    """

    imports: list[float | None]
    exports: list[float | None]
    unconfirmed: tuple[bool, ...]


def parse_tax_table(raw: Any) -> tuple[tuple[date, float], ...]:
    """Parse a dated energy tax table: ``[["2026-01-01", 0.0916], ...]``.

    ``raw`` is a JSON text (or an already decoded list). None or an empty string
    gives no table. Rows must be strictly ascending by date; values finite and
    >= 0. Raises ValueError on anything else, never sorts silently.
    """
    if raw is None:
        return ()
    if isinstance(raw, str):
        if not raw.strip():
            return ()
        try:
            raw = json.loads(raw)
        except ValueError as err:
            raise ValueError(f"energy_tax_table must be valid JSON: {err}") from err
    if not isinstance(raw, (list, tuple)):
        raise ValueError("energy_tax_table must be a list of [date, value] rows")
    rows: list[tuple[date, float]] = []
    for row in raw:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise ValueError(f"energy_tax_table row must be [date, value], got {row!r}")
        raw_day, raw_value = row
        if not isinstance(raw_day, str):
            raise ValueError(f"energy_tax_table date must be a string, got {raw_day!r}")
        try:
            day = date.fromisoformat(raw_day)
        except ValueError as err:
            raise ValueError(
                f"energy_tax_table date must be an ISO date, got {raw_day!r}"
            ) from err
        if raw_value is None or raw_value == "":
            raise ValueError(f"energy_tax_table value is missing in {row!r}")
        value = _non_negative({"energy_tax_table": raw_value}, "energy_tax_table")
        if rows and day <= rows[-1][0]:
            raise ValueError(
                f"energy_tax_table dates must be strictly ascending, got {raw_day!r}"
            )
        rows.append((day, value))
    return tuple(rows)


def energy_tax_unset(
    options: TariffOptions | None,
    local_date: date,
    rules: RuleSet = DUTCH_RULES,
) -> bool:
    """True only without an override and with a missing statutory tax on the date."""
    if options is None or options.rules_from is None:
        return False
    if options.energy_tax_override:
        return False
    return energy_tax_at(local_date, rules)[0] is None


def user_tax_at(options: TariffOptions, local_date: date) -> float | None:
    """The user's own energy tax on ``local_date``; None without an override.

    A table row on or before the date wins, else a flat tax above 0.
    """
    tax: float | None = None
    for valid_from, value in options.energy_tax_table:
        if valid_from <= local_date:
            tax = value
        else:
            break
    if tax is None and options.energy_tax_eur_kwh > 0.0:
        tax = options.energy_tax_eur_kwh
    return tax


def tax_at(
    options: TariffOptions, local_date: date, rules: RuleSet = DUTCH_RULES
) -> float | None:
    """Energy tax valid on ``local_date``; None when it is not known.

    The user's own tax (``user_tax_at``) wins. Else the statutory value (None
    when missing, never 0). Announced values count.
    """
    tax = user_tax_at(options, local_date)
    if tax is None:
        tax = energy_tax_at(local_date, rules)[0]
    return tax


def _non_negative(opts: Mapping[str, Any], key: str) -> float:
    raw = opts.get(key)
    if raw is None or raw == "":
        return 0.0
    if isinstance(raw, bool):
        raise ValueError(f"{key} must be a number, got {raw!r}")
    try:
        value = float(raw)
    except (TypeError, ValueError) as err:
        raise ValueError(f"{key} must be a number, got {raw!r}") from err
    if not math.isfinite(value) or value < 0.0:
        raise ValueError(f"{key} must be finite and >= 0, got {raw!r}")
    return value


def options_from_mapping(opts: Mapping[str, Any] | None) -> TariffOptions:
    """Read tariff options; an empty or missing date means automatic rules.

    Raises ValueError on a malformed date or a negative or non-finite number.
    """
    opts = opts or {}
    raw_date = opts.get("tariff_rules_from")
    automatic = raw_date is None or str(raw_date).strip() == ""
    if automatic:
        rules_from = DUTCH_RULES.netting_ends
    elif isinstance(raw_date, datetime):
        raise ValueError(f"tariff_rules_from must be an ISO date, got {raw_date!r}")
    elif isinstance(raw_date, date):
        rules_from = raw_date
    else:
        try:
            rules_from = date.fromisoformat(str(raw_date))
        except ValueError as err:
            raise ValueError(
                f"tariff_rules_from must be an ISO date, got {raw_date!r}"
            ) from err
    return TariffOptions(
        rules_from=rules_from,
        automatic_rules=automatic,
        rules_from_source="auto" if automatic else "override",
        energy_tax_eur_kwh=_non_negative(opts, "energy_tax_eur_kwh"),
        export_tax_refund_eur_kwh=_non_negative(opts, "export_tax_refund_eur_kwh"),
        export_floor_eur_kwh=_optional_non_negative(opts, "export_floor_eur_kwh"),
        feed_in_fee_eur_kwh=_non_negative(opts, "feed_in_fee_eur_kwh"),
        energy_tax_table=parse_tax_table(opts.get("energy_tax_table")),
    )


def _optional_non_negative(opts: Mapping[str, Any], key: str) -> float | None:
    raw = opts.get(key)
    if raw is None or raw == "":
        return None
    return _non_negative(opts, key)


def options_from_config(cfg: Any) -> TariffOptions:
    """The tariff options of a config object (automatic when no date is set).

    Reads attributes with defaults, so a partial object works.
    """
    return options_from_mapping(
        {
            "tariff_rules_from": getattr(cfg, "tariff_rules_from", ""),
            "energy_tax_eur_kwh": getattr(cfg, "energy_tax_eur_kwh", None),
            "export_tax_refund_eur_kwh": getattr(
                cfg, "export_tax_refund_eur_kwh", None
            ),
            "export_floor_eur_kwh": getattr(cfg, "export_floor_eur_kwh", None),
            "feed_in_fee_eur_kwh": getattr(cfg, "feed_in_fee_eur_kwh", None),
            "energy_tax_table": getattr(cfg, "energy_tax_table", ""),
        }
    )


def config_rule_statuses(
    cfg: Any, local_date: date, rules: RuleSet = DUTCH_RULES
) -> tuple[FieldStatus, ...]:
    """Per-field statutory status for a config, with its override flags."""
    return tariff_rule_statuses(
        rules,
        local_date,
        energy_tax_override=options_from_config(cfg).energy_tax_override,
        tax_reduction_override=bool(
            str(getattr(cfg, "tax_reduction_eur_year", "") or "").strip()
        ),
    )


def _price_segments(
    market: Sequence[float],
    starts: Sequence[datetime],
    options: TariffOptions,
    tz: tzinfo,
    rules_set: RuleSet,
) -> tuple[list[float | None], list[float | None], list[bool]]:
    """Prices with None holes (and True flags) where the energy tax is missing."""
    if len(market) != len(starts):
        raise ValueError("market and starts must have the same length")
    if options.rules_from is None:
        raise ValueError("options.rules_from must be set")
    rules_from = options.rules_from
    imports: list[float | None] = []
    exports: list[float | None] = []
    unconfirmed: list[bool] = []

    unresolved = frozenset(options.unresolved_profile_dates)

    def profile_row(local: date) -> int | None:
        if local in unresolved:
            return None
        row: int | None = None
        for idx, term in enumerate(options.profile_terms):
            if term[0] <= local:
                row = idx
            else:
                break
        return row

    def segment(k: int) -> tuple[bool, bool, float | None, int | None]:
        local = starts[k].astimezone(tz).date()
        is_post = local >= rules_from
        # Netting ends by law on ``netting_ends``, whatever ``rules_from`` is.
        netting = (not is_post) and netting_active_at(local, rules_set)
        return is_post, netting, tax_at(options, local, rules_set), profile_row(local)

    i = 0
    n = len(market)
    while i < n:
        key = segment(i)
        j = i + 1
        while j < n and segment(j) == key:
            j += 1
        is_post, netting, tax, row = key
        if tax is None:
            imports.extend([None] * (j - i))
            exports.extend([None] * (j - i))
            unconfirmed.extend([True] * (j - i))
            i = j
            continue
        # Source: the profile term when set, else the named fallback.
        margin = options.purchase_margin_eur_kwh
        adjustment = options.export_adjustment_eur_kwh
        profile_fee = options.feed_in_fee_profile_eur_kwh
        floor_fraction = options.export_floor_fraction_profile
        if row is not None:
            _, margin, adjustment, profile_fee, _, floor_fraction = (
                options.profile_terms[row]
            )
        # Assumed fallbacks: the tariff gate blocks such quarters
        # (no_supplier_profile / unconfirmed profile), see assessment.py.
        if margin is None:
            margin = _UNSET_PURCHASE_MARGIN_EUR_KWH
        if adjustment is None:
            adjustment = _UNSET_EXPORT_ADJUSTMENT_EUR_KWH
        if is_post:
            rules = TariffRules(
                energy_tax=tax,
                purchase_margin=margin,
                export_adjustment=adjustment,
                netting=False,
                export_tax_refund=options.export_tax_refund_eur_kwh,
                export_floor=options.export_floor_eur_kwh,
                feed_in_fee=options.feed_in_fee_eur_kwh + (profile_fee or 0.0),
                export_floor_fraction=floor_fraction or 0.0,
            )
        else:
            rules = TariffRules(
                energy_tax=tax,
                purchase_margin=margin,
                export_adjustment=adjustment,
                netting=netting,
            )
        imp, exp = quarter_prices(market[i:j], rules)
        imports.extend(imp)
        exports.extend(exp)
        unconfirmed.extend([False] * (j - i))
        i = j
    return imports, exports, unconfirmed


def prices_for_quarters(
    market: Sequence[float],
    starts: Sequence[datetime],
    options: TariffOptions,
    tz: tzinfo,
    rules: RuleSet = DUTCH_RULES,
) -> tuple[list[float], list[float]]:
    """Return (import, export) prices per quarter; same length as ``market``.

    Raises ValueError when an interval has no known energy tax: it has no
    fallback here and a price without tax is never returned. Use
    ``priced_intervals_checked`` to get the fallback and a flag instead.
    """
    imports, exports, unconfirmed = _price_segments(market, starts, options, tz, rules)
    if any(unconfirmed):
        raise ValueError("energy tax is not known for every interval")
    return imports, exports  # type: ignore[return-value]


def priced_intervals_checked(
    market: Sequence[float | None],
    starts: Sequence[datetime],
    options: TariffOptions | None,
    tz: tzinfo,
    fallback_import: Sequence[float | None],
    fallback_export: Sequence[float | None],
    rules: RuleSet = DUTCH_RULES,
) -> PricedIntervals:
    """The one price adapter shared by the LP and the accounting.

    Without options the fallback sequences come back unchanged. With options
    every interval that has a market price is priced; an interval without one
    keeps its fallback value (a hole stays a hole). An interval whose energy tax
    is missing also keeps its fallback value and is flagged unconfirmed.
    """
    if not (len(market) == len(starts) == len(fallback_import) == len(fallback_export)):
        raise ValueError("market, starts and fallbacks must have the same length")
    out_imp = list(fallback_import)
    out_exp = list(fallback_export)
    flags = [False] * len(market)
    if options is None:
        return PricedIntervals(out_imp, out_exp, tuple(flags))
    known = [i for i, m in enumerate(market) if m is not None]
    if not known:
        return PricedIntervals(out_imp, out_exp, tuple(flags))
    new_imp, new_exp, new_flags = _price_segments(
        [market[i] for i in known],  # type: ignore[misc]
        [starts[i] for i in known],
        options,
        tz,
        rules,
    )
    for k, i in enumerate(known):
        if new_flags[k]:
            flags[i] = True
        else:
            out_imp[i], out_exp[i] = new_imp[k], new_exp[k]
    return PricedIntervals(out_imp, out_exp, tuple(flags))


def priced_intervals(
    market: Sequence[float | None],
    starts: Sequence[datetime],
    options: TariffOptions | None,
    tz: tzinfo,
    fallback_import: Sequence[float | None],
    fallback_export: Sequence[float | None],
    rules: RuleSet = DUTCH_RULES,
) -> tuple[list[float | None], list[float | None]]:
    """``priced_intervals_checked`` without the flags: ``(imports, exports)``."""
    result = priced_intervals_checked(
        market, starts, options, tz, fallback_import, fallback_export, rules
    )
    return result.imports, result.exports
