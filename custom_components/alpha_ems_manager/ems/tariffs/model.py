"""2027 tariff model: effective import and export prices per quarter-hour.

Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .calculator import floor_feed_in


@dataclass(frozen=True)
class TariffRules:
    """Tariff parameters; all prices in EUR/kWh.

    ``purchase_margin`` and ``energy_tax`` are excl. VAT. ``export_adjustment``
    may be negative. ``export_tax_refund`` is paid per exported kWh without VAT
    (private export carries no VAT). ``energy_tax``, ``purchase_margin`` and
    ``export_adjustment`` have no default: the caller supplies them, so no
    supplier's terms are assumed silently. ``feed_in_fee`` is a supplier fee per
    exported kWh;
    ``export_floor`` (None = off) is the lowest final export price. Both apply
    outside netting only. ``export_floor_fraction`` is the statutory floor
    ``fraction * market`` (market > 0 only), applied before ``export_floor``.
    """

    energy_tax: float
    purchase_margin: float
    export_adjustment: float
    vat: float = 0.21
    netting: bool = False
    export_tax_refund: float = 0.0
    export_floor: float | None = None
    feed_in_fee: float = 0.0
    export_floor_fraction: float = 0.0


def quarter_prices(
    market: Sequence[float], rules: TariffRules
) -> tuple[list[float], list[float]]:
    """Return (import, export) prices per quarter for a market price series.

    import = (m + purchase_margin + energy_tax) * (1 + vat)
    export = m + export_adjustment + export_tax_refund
    With ``rules.netting`` the export price equals the import price and neither
    the floor nor the fee applies. Otherwise net = export - feed_in_fee and,
    when ``export_floor`` is set, export = max(net, export_floor), so the floor
    applies to the final price after the fee. Without a floor nothing is
    clamped: negative market prices give negative export prices.
    """
    factor = 1.0 + rules.vat
    base = rules.purchase_margin + rules.energy_tax
    imports = [(m + base) * factor for m in market]
    if rules.netting:
        return imports, list(imports)
    extra = rules.export_adjustment + rules.export_tax_refund
    fee = rules.feed_in_fee
    floor = rules.export_floor
    frac = rules.export_floor_fraction
    exports = [floor_feed_in(m + extra - fee, m, frac) for m in market]
    if floor is not None:
        exports = [max(x, floor) for x in exports]
    return imports, exports


def breakeven_later_price(
    source_price: float, round_trip_eff: float, wear_eur_per_kwh: float
) -> float:
    """Minimum price a stored kWh must later earn or avoid.

    = (source_price + wear_eur_per_kwh) / round_trip_eff

    Routes: grid-to-home (source = import now, later = import), grid-to-grid
    (source = import now, later = export), PV-deferred (source = export now,
    later = import or export). ``wear_eur_per_kwh`` is per kWh discharged.
    Raises ValueError when ``round_trip_eff`` is outside (0, 1].
    """
    if not 0.0 < round_trip_eff <= 1.0:
        raise ValueError(f"round_trip_eff must be in (0, 1], got {round_trip_eff}")
    return (source_price + wear_eur_per_kwh) / round_trip_eff
