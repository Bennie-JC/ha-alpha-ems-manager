"""Pure purchase rule: a grid charge buys only for a financial or a recovery reason.

No Home Assistant import, no I/O, no clock. Two reasons justify a purchase:

* **financial**: the best later discharge price, after both conversion losses and
  wear, beats the price paid now by at least the hurdle::

      later * eta_c * eta_d - price - eta_c * wear >= hurdle

  The inequality is the LP's own break-even (``breakeven_later_price``) with the
  hurdle added to the source price, so execution reuses the LP's parameters.
* **recovery**: the SoC is below the reserve floor, the energy does not exceed the
  shortfall (plus the minimum buy) and no trading happens in the same step.

Anything else is refused with :data:`REASON_PURCHASE_WITHOUT_REASON`. Without a
market (no price input at all) the legacy SoC-only classification applies.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ...const import (
    MIN_SAFETY_BUY_KWH,
    REASON_PURCHASE_WITHOUT_REASON,
    PurchaseClass,
)
from ..emergency_reserve.shortfall import reserve_shortfall_kwh
from ..tariffs.model import breakeven_later_price


@dataclass(frozen=True, slots=True)
class PurchaseMarket:
    """Prices and losses of one purchase, in the LP's own units.

    ``wear_eur_per_dc_kwh`` is the LP's wear per discharged kWh; ``hurdle_eur_kwh``
    its trade hurdle per AC kWh charged. ``best_later_price`` is the best price a
    later discharge earns or avoids (``None``: no later step).
    """

    import_price: float
    best_later_price: float | None
    eta_charge: float
    eta_discharge: float
    wear_eur_per_dc_kwh: float = 0.0
    hurdle_eur_kwh: float = 0.0


@dataclass(frozen=True, slots=True)
class PurchaseVerdict:
    """Class, publishable energy and, for a refusal, its named reason."""

    purchase_class: PurchaseClass
    kept_kwh: float
    refusal: str | None = None


def financial_buy_allowed(market: PurchaseMarket) -> bool:
    """Return whether the break-even inequality holds after losses, wear, hurdle."""
    values = (
        market.import_price,
        market.best_later_price,
        market.eta_charge,
        market.eta_discharge,
        market.wear_eur_per_dc_kwh,
        market.hurdle_eur_kwh,
    )
    if any(v is None or not math.isfinite(v) for v in values):
        return False
    round_trip = market.eta_charge * market.eta_discharge
    if not 0.0 < market.eta_charge <= 1.0 or not 0.0 < round_trip <= 1.0:
        return False
    needed = breakeven_later_price(
        market.import_price + market.hurdle_eur_kwh,
        round_trip,
        market.eta_charge * market.wear_eur_per_dc_kwh,
    )
    return market.best_later_price >= needed - 1e-12


def purchase_verdict(
    soc_kwh: float | None,
    current_floor_kwh: float,
    target_kwh: float,
    market: PurchaseMarket | None = None,
    *,
    trading: bool = False,
    capacity_kwh: float | None = None,
) -> PurchaseVerdict:
    """Return the verdict for a grid-charge target.

    ``kept_kwh`` is the energy that may be published: the target itself, except
    for a recovery, where a tail beyond the shortfall is trimmed. An unknown or
    non-finite SoC is never recovery. With a ``market`` a non-recovery buy needs
    the financial inequality; without one the legacy rule applies. With
    ``capacity_kwh`` a gap inside the shared shortfall tolerance is no recovery;
    unset keeps the untolerated gap.
    """
    shortfall = 0.0
    if (
        soc_kwh is not None
        and math.isfinite(soc_kwh)
        and math.isfinite(current_floor_kwh)
    ):
        shortfall = (
            max(0.0, current_floor_kwh - soc_kwh)
            if capacity_kwh is None
            else reserve_shortfall_kwh(current_floor_kwh, soc_kwh, capacity_kwh)
        )
        if (
            shortfall > 0
            and not trading
            and target_kwh <= shortfall + MIN_SAFETY_BUY_KWH
        ):
            return PurchaseVerdict(
                PurchaseClass.RESERVE_RECOVERY, min(target_kwh, shortfall)
            )
        if shortfall <= 0 and target_kwh < MIN_SAFETY_BUY_KWH:
            return PurchaseVerdict(PurchaseClass.PRECAUTIONARY_BLOCKED, 0.0)
    if market is not None and not financial_buy_allowed(market):
        return PurchaseVerdict(
            PurchaseClass.PRECAUTIONARY_BLOCKED, 0.0, REASON_PURCHASE_WITHOUT_REASON
        )
    return PurchaseVerdict(PurchaseClass.FINANCIAL, target_kwh)


def classify_purchase(
    soc_kwh: float | None,
    current_floor_kwh: float,
    target_kwh: float,
    market: PurchaseMarket | None = None,
    *,
    trading: bool = False,
    capacity_kwh: float | None = None,
) -> tuple[PurchaseClass, float]:
    """Return ``(class, kept_kwh)``; see :func:`purchase_verdict`."""
    verdict = purchase_verdict(
        soc_kwh,
        current_floor_kwh,
        target_kwh,
        market,
        trading=trading,
        capacity_kwh=capacity_kwh,
    )
    return verdict.purchase_class, verdict.kept_kwh


def recovery_verdict(energy_kwh: float, shortfall_kwh: float) -> PurchaseVerdict:
    """Verdict of rows already marked as recovery: always ``RESERVE_RECOVERY``.

    Never financial, whatever the neighbouring rows; the published energy is cut
    to the shortfall. Trade rows are judged separately by
    :func:`purchase_verdict` (no SoC, so never recovery).
    """
    shortfall = shortfall_kwh if math.isfinite(shortfall_kwh) else 0.0
    return PurchaseVerdict(
        PurchaseClass.RESERVE_RECOVERY, max(0.0, min(energy_kwh, shortfall))
    )
