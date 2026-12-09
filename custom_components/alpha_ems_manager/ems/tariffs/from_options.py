"""Option-driven price builder: netting before a date, 2027 rules from it.

Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, tzinfo
from typing import Any

from .model import TariffRules, quarter_prices


@dataclass(frozen=True)
class TariffOptions:
    """Tariff options. Prices in EUR/kWh, excl. VAT.

    ``rules_from`` is the single switch: quarters whose local date is before it
    use netting, quarters on or after it use the 2027 rules. None means the
    feature is off. ``export_tax_refund_eur_kwh`` is a flat amount per exported
    kWh, applied on or after ``rules_from`` only.
    """

    rules_from: date | None = None
    energy_tax_eur_kwh: float = 0.0
    export_tax_refund_eur_kwh: float = 0.0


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


def options_from_mapping(opts: Mapping[str, Any]) -> TariffOptions | None:
    """Read tariff options; None when ``tariff_rules_from`` is missing or empty.

    Raises ValueError on a malformed date or a negative or non-finite number.
    """
    raw_date = opts.get("tariff_rules_from")
    if raw_date is None or raw_date == "":
        return None
    if isinstance(raw_date, datetime):
        raise ValueError(f"tariff_rules_from must be an ISO date, got {raw_date!r}")
    if isinstance(raw_date, date):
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
        energy_tax_eur_kwh=_non_negative(opts, "energy_tax_eur_kwh"),
        export_tax_refund_eur_kwh=_non_negative(opts, "export_tax_refund_eur_kwh"),
    )


def prices_for_quarters(
    market: Sequence[float],
    starts: Sequence[datetime],
    options: TariffOptions,
    tz: tzinfo,
) -> tuple[list[float], list[float]]:
    """Return (import, export) prices per quarter; same length as ``market``."""
    if len(market) != len(starts):
        raise ValueError("market and starts must have the same length")
    if options.rules_from is None:
        raise ValueError("options.rules_from must be set")
    pre = TariffRules(energy_tax=options.energy_tax_eur_kwh, netting=True)
    post = TariffRules(
        energy_tax=options.energy_tax_eur_kwh,
        netting=False,
        export_tax_refund=options.export_tax_refund_eur_kwh,
    )
    imports: list[float] = []
    exports: list[float] = []
    i = 0
    n = len(market)
    while i < n:
        is_post = starts[i].astimezone(tz).date() >= options.rules_from
        j = i
        while (
            j < n and (starts[j].astimezone(tz).date() >= options.rules_from) == is_post
        ):
            j += 1
        imp, exp = quarter_prices(market[i:j], post if is_post else pre)
        imports.extend(imp)
        exports.extend(exp)
        i = j
    return imports, exports
