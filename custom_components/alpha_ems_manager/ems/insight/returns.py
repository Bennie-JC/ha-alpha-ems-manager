"""Financial definitions as pure functions (no Home Assistant, no LP types).

The prose definitions live in ``docs/ems-ng/FINANCIAL_DEFINITIONS.md``. This
module composes ``accounting.NetReturn`` (import saving, export gain, wear) and
does not recompute those sums. Every quantity is a ``Reading`` of kind
``REALISED``; a missing input gives a reason, never a guessed number.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Final

from ...data_provider.reasons import (
    REASON_NO_INVESTMENT as ROI_UNAVAILABLE_NO_INVESTMENT,
)
from ...data_provider.reasons import (
    REASON_NO_REALISED_BENEFIT as ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT,
)
from ...data_provider.types import Kind, Reading, reading
from ...option_provenance import Origin
from ..assets.battery import BatterySpec
from .accounting import NetReturn

EUR: Final = "EUR"
DAYS_PER_YEAR: Final = 365.25

#: Documented default service life in years per device class. These are
#: UNCONFIRMED assumptions, not measurements; a user-entered life wins.
DEFAULT_LIFE_YEARS: Final[Mapping[str, float]] = {
    "battery": 15.0,
    "smart_boiler": 15.0,
}
FALLBACK_LIFE_YEARS: Final = 15.0


@dataclass(frozen=True)
class DeviceReturn:
    """Returns of one device (or the total) over one period."""

    device: str
    savings_vs_no_battery: Reading
    net_return: Reading
    residual_value: Reading
    payback_days: Reading


@dataclass(frozen=True)
class ReturnSummary:
    """Per-device returns and their total."""

    devices: tuple[DeviceReturn, ...]
    total: DeviceReturn


def _realised(
    quantity: str, value: float | None, reason: str | None = None, basis=None, **kw
) -> Reading:
    return reading(
        quantity,
        Kind.REALISED,
        value,
        EUR,
        reason=reason,
        basis=basis,
        **kw,
    )


def savings_vs_baseline(
    net: NetReturn,
    self_consumption: NetReturn | None = None,
    *,
    period: str | None = None,
) -> Reading:
    """Realised saving in EUR.

    Without ``self_consumption``: versus no battery and no smart boiler, i.e.
    import saving plus export gain (gross of wear). With it: the realised
    return of ``net`` minus that of plain self-consumption over the same
    flows, both after wear.
    """
    if self_consumption is None:
        value = net.import_saving_eur + net.export_gain_eur
        return _realised(
            "savings_vs_no_battery", value, period=period, basis="no_battery"
        )
    value = net.realized_eur - self_consumption.realized_eur
    return _realised(
        "savings_vs_self_consumption",
        value,
        period=period,
        basis="self_consumption",
    )


def roundtrip_loss_kwh(
    charged_ac_kwh: float, spec: BatterySpec, power_kw: float
) -> float:
    """Energy lost in a charge/discharge cycle at ``power_kw`` (efficiency band)."""
    if charged_ac_kwh < 0 or not math.isfinite(charged_ac_kwh):
        raise ValueError("charged_ac_kwh must be a finite, non-negative number")
    return charged_ac_kwh * (1.0 - spec.roundtrip_efficiency_at(power_kw))


def net_return_after_wear(
    net: NetReturn,
    *,
    period: str | None = None,
    loss_kwh: float | None = None,
) -> Reading:
    """Import saving plus export gain minus wear, in EUR.

    ``net.wear_eur`` is stored negative and is always included, also when it
    is zero. Conversion losses are already inside the realised grid flows, so
    ``loss_kwh`` is reported in the basis and never subtracted a second time.
    """
    value = net.import_saving_eur + net.export_gain_eur + net.wear_eur
    basis = {
        "import_saving_eur": net.import_saving_eur,
        "export_gain_eur": net.export_gain_eur,
        "wear_eur": net.wear_eur,
        "loss_kwh": loss_kwh,
    }
    return _realised("net_return_after_wear", value, period=period, basis=basis)


def _known_amount(amount: float | None) -> bool:
    return amount is not None and math.isfinite(amount) and amount > 0


def residual_value(
    investment_eur: float | None,
    invested_on: date | None,
    as_of: date,
    *,
    device_class: str = "battery",
    life_years: float | None = None,
) -> Reading:
    """Straight-line residual value, floored at 0.

    ``investment * max(0, 1 - age / life)``. ``basis`` holds the provenance:
    ``Origin.USER`` for a user-entered life, ``Origin.UNCONFIRMED`` for the
    documented default life of the device class.
    """
    if not _known_amount(investment_eur) or invested_on is None:
        return _realised("residual_value", None, reason=ROI_UNAVAILABLE_NO_INVESTMENT)
    if life_years is not None and not (math.isfinite(life_years) and life_years > 0):
        raise ValueError("life_years must be a positive, finite number")
    origin = Origin.USER if life_years is not None else Origin.UNCONFIRMED
    life = life_years or DEFAULT_LIFE_YEARS.get(device_class, FALLBACK_LIFE_YEARS)
    age_years = max(0.0, (as_of - invested_on).days / DAYS_PER_YEAR)
    value = investment_eur * max(0.0, 1.0 - age_years / life)
    basis = {
        "origin": origin,
        "life_years": life,
        "device_class": device_class,
        "age_years": age_years,
    }
    return _realised("residual_value", value, basis=basis, as_of=None)


def payback_time(
    investment_eur: float | None,
    residual: Reading,
    rate_eur_per_day: float | None,
) -> Reading:
    """Days to recover ``investment - residual`` at the running net-return rate.

    Unknown or non-positive investment: no-investment reason. No positive
    rate: no-benefit reason. Already recovered (residual >= investment): 0.0
    days with ``basis["recovered"]``.
    """
    if not _known_amount(investment_eur):
        return _payback(None, ROI_UNAVAILABLE_NO_INVESTMENT)
    if residual.value is None:
        return _payback(None, residual.reason)
    if rate_eur_per_day is None or not rate_eur_per_day > 0:
        return _payback(None, ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT)
    open_amount = investment_eur - residual.value
    if open_amount <= 0:
        return _payback(0.0, None, {"recovered": True})
    return _payback(open_amount / rate_eur_per_day, None, {"recovered": False})


def _payback(value, reason, basis=None) -> Reading:
    return reading(
        "payback_time", Kind.REALISED, value, "d", reason=reason, basis=basis
    )


def device_return(
    device: str,
    net: NetReturn,
    *,
    period_days: float,
    investment_eur: float | None,
    invested_on: date | None,
    as_of: date,
    device_class: str = "battery",
    life_years: float | None = None,
    period: str | None = None,
) -> DeviceReturn:
    """All four definitions for one device over a period of ``period_days``."""
    if not period_days > 0:
        raise ValueError("period_days must be positive")
    net_reading = net_return_after_wear(net, period=period)
    residual = residual_value(
        investment_eur,
        invested_on,
        as_of,
        device_class=device_class,
        life_years=life_years,
    )
    rate = net_reading.value / period_days
    return DeviceReturn(
        device,
        savings_vs_baseline(net, period=period),
        net_reading,
        residual,
        payback_time(investment_eur, residual, rate),
    )


def summarize(
    returns: Iterable[DeviceReturn],
    investments_eur: Mapping[str, float | None],
    *,
    period_days: float,
) -> ReturnSummary:
    """Total over devices. Any device without a known investment or residual
    makes the total's residual and payback unavailable (reason, no partial sum).
    """
    devices = tuple(returns)
    if not period_days > 0:
        raise ValueError("period_days must be positive")
    savings = math.fsum(d.savings_vs_no_battery.value or 0.0 for d in devices)
    net_total = math.fsum(d.net_return.value or 0.0 for d in devices)
    invest = [investments_eur.get(d.device) for d in devices]
    if not devices or not all(_known_amount(i) for i in invest):
        residual = _realised(
            "residual_value", None, reason=ROI_UNAVAILABLE_NO_INVESTMENT
        )
        total_invest = None
    else:
        total_invest = math.fsum(i for i in invest if i is not None)
        missing = [d for d in devices if d.residual_value.value is None]
        if missing:
            residual = _realised(
                "residual_value", None, reason=missing[0].residual_value.reason
            )
        else:
            residual = _realised(
                "residual_value",
                math.fsum(d.residual_value.value or 0.0 for d in devices),
                basis={
                    "origin": (
                        Origin.USER
                        if all(
                            d.residual_value.basis["origin"] is Origin.USER
                            for d in devices
                        )
                        else Origin.UNCONFIRMED
                    )
                },
            )
    total = DeviceReturn(
        "total",
        _realised("savings_vs_no_battery", savings, basis="no_battery"),
        _realised("net_return_after_wear", net_total),
        residual,
        payback_time(total_invest, residual, net_total / period_days),
    )
    return ReturnSummary(devices, total)
