"""One all-in price service for the LP, the sensors and the steering inputs.

Pure: this module imports nothing from Home Assistant. Every consumer that needs
an import or export price per quarter from the own store goes through
:class:`AllInPriceService`, which delegates to ``prices_for_quarters``. A
consumer that computes its own variant would diverge from the others; the
contract test ``tests/test_all_in_price_contract.py`` pins that.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo

from .from_options import TariffOptions, prices_for_quarters
from .rules import DUTCH_RULES, RuleSet


@dataclass(frozen=True, slots=True)
class AllInQuarter:
    """One quarter: market, all-in import and all-in export price (EUR/kWh)."""

    start: datetime
    market: float
    import_price: float
    export_price: float


class AllInPriceService:
    """Market, import and export price per quarter; the single price path."""

    @staticmethod
    def quarters(
        market: Sequence[float],
        starts: Sequence[datetime],
        options: TariffOptions,
        tz: tzinfo,
        rules: RuleSet = DUTCH_RULES,
    ) -> list[AllInQuarter]:
        """Price every quarter; raises ``ValueError`` like ``prices_for_quarters``."""
        buy, sell = prices_for_quarters(market, starts, options, tz, rules)
        return [
            AllInQuarter(start, m, b, s)
            for start, m, b, s in zip(starts, market, buy, sell, strict=True)
        ]

    @staticmethod
    def prices(
        market: Sequence[float],
        starts: Sequence[datetime],
        options: TariffOptions,
        tz: tzinfo,
        rules: RuleSet = DUTCH_RULES,
    ) -> tuple[list[float], list[float]]:
        """The ``(import, export)`` series of :meth:`quarters`."""
        rows = AllInPriceService.quarters(market, starts, options, tz, rules)
        return [r.import_price for r in rows], [r.export_price for r in rows]
