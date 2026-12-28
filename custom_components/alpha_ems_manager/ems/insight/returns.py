"""Financial definitions as pure functions (no Home Assistant, no LP types).

The prose definitions live in ``docs/ems-ng/FINANCIAL_DEFINITIONS.md``. This
module composes ``accounting.NetReturn`` (import saving, export gain, wear) and
does not recompute those sums. Every quantity is a ``Reading`` of kind
``REALISED``; a missing input gives a reason, never a guessed number.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from ...data_provider.reasons import (
    MIN_SAMPLE_DAYS as ROI_MIN_SAMPLE_DAYS,
)
from ...data_provider.reasons import (
    REASON_INSUFFICIENT_HISTORY as ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY,
)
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
    #: Payback inputs, so the total can apply the same definition.
    cumulative_net_eur: float | None = None
    trailing_mean_eur_per_day: float | None = None
    sample_days: int = 0
    #: Dates of the trailing window, for the seasonal payback estimate.
    window_dates: tuple[date, ...] = ()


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
    total of ``net`` (cash after wear plus SoC value) minus that of plain
    self-consumption over the same flows.
    """
    if self_consumption is None:
        value = net.import_saving_eur + net.export_gain_eur
        return _realised(
            "savings_vs_no_battery", value, period=period, basis="no_battery"
        )
    value = net.total_eur - self_consumption.total_eur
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
    cumulative_net_return_eur: float | None,
    trailing_mean_eur_per_day: float | None,
    sample_days: int,
    *,
    min_sample_days: int = ROI_MIN_SAMPLE_DAYS,
) -> Reading:
    """Days to earn back the open investment at the trailing mean net return.

    ``open = investment - cumulative_net_return`` (the depreciated value is not
    an input); ``payback = open / trailing_mean``, the mean being that of the
    net return after wear over the last sealed complete days. Unknown or
    non-positive investment: no-investment reason. Fewer than
    ``min_sample_days`` complete days: insufficient-history reason. Already
    recovered (open <= 0): 0.0 days with ``basis["recovered"]``. No positive
    mean: no-benefit reason.
    """
    if not _known_amount(investment_eur):
        return _payback(None, ROI_UNAVAILABLE_NO_INVESTMENT)
    if sample_days < min_sample_days or cumulative_net_return_eur is None:
        return _payback(None, ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY)
    open_amount = investment_eur - cumulative_net_return_eur
    if open_amount <= 0:
        return _payback(0.0, None, {"recovered": True})
    mean = trailing_mean_eur_per_day
    if mean is None or not math.isfinite(mean) or not mean > 0:
        return _payback(None, ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT)
    return _payback(open_amount / mean, None, {"recovered": False})


@dataclass(frozen=True)
class RealisedRoi:
    """Realised block: sealed history only (cumulative saving, counted days)."""

    investment_eur: float | None
    realised_net_saving_eur: float | None
    recovered_pct: float | None
    annual_return_pct: float | None
    reason: str | None


@dataclass(frozen=True)
class ForecastRoi:
    """Forecast block: trailing mean only; the realised sum only sets the rest."""

    remaining_payback_years: float | None
    forecast_annual_return_pct: float | None
    basis: str
    reason: str | None


FORECAST_BASIS: Final = "trailing_mean"
_ROI_YEAR_DAYS: Final = 365.0


def _finite(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def device_roi(
    investment_eur: float | None,
    cumulative_realised_eur: float | None,
    realised_days: int,
    trailing_mean_eur_per_day: float | None,
    sample_days: int,
    *,
    min_sample_days: int = ROI_MIN_SAMPLE_DAYS,
) -> tuple[RealisedRoi, ForecastRoi]:
    """Per-device ROI with strictly separate realised and forecast blocks.

    Realised: ``cumulative / investment`` (recovered) and
    ``cumulative / investment * 365 / realised_days`` (annual return); it never
    reads the trailing mean. Forecast: ``mean * 365 / investment`` and
    ``max(investment - cumulative, 0) / (mean * 365)`` years; the annual
    forecast never reads the realised sum. Unknown or non-positive investment:
    no-investment reason; fewer than ``min_sample_days`` days:
    insufficient-history; no positive mean (forecast) or no positive realised
    saving (annual return): no-benefit. Unknown never becomes zero.
    """
    if not _known_amount(investment_eur):
        return (
            RealisedRoi(None, None, None, None, ROI_UNAVAILABLE_NO_INVESTMENT),
            ForecastRoi(None, None, FORECAST_BASIS, ROI_UNAVAILABLE_NO_INVESTMENT),
        )
    invest = float(investment_eur)
    cum = cumulative_realised_eur if _finite(cumulative_realised_eur) else None

    # Realised block: investment, cumulative saving and counted days only.
    if cum is None:
        realised = RealisedRoi(
            invest, None, None, None, ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY
        )
    else:
        recovered = cum / invest * 100.0
        if realised_days < min_sample_days:
            annual, reason = None, ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY
        elif cum <= 0:
            annual, reason = None, ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT
        else:
            annual = cum / invest * _ROI_YEAR_DAYS / realised_days * 100.0
            reason = None
        realised = RealisedRoi(invest, cum, recovered, annual, reason)

    # Forecast block: trailing mean and sample days; cumulative only for the rest.
    mean = trailing_mean_eur_per_day
    if sample_days < min_sample_days or not _finite(mean):
        forecast = ForecastRoi(
            None, None, FORECAST_BASIS, ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY
        )
    elif not mean > 0:
        forecast = ForecastRoi(
            None, None, FORECAST_BASIS, ROI_PAYBACK_UNAVAILABLE_NO_BENEFIT
        )
    else:
        annual_fc = mean * _ROI_YEAR_DAYS / invest * 100.0
        if cum is None:
            forecast = ForecastRoi(
                None,
                annual_fc,
                FORECAST_BASIS,
                ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY,
            )
        else:
            remaining = max(invest - cum, 0.0) / (mean * _ROI_YEAR_DAYS)
            forecast = ForecastRoi(remaining, annual_fc, FORECAST_BASIS, None)
    return realised, forecast


def _payback(value, reason, basis=None) -> Reading:
    return reading(
        "payback_time", Kind.REALISED, value, "d", reason=reason, basis=basis
    )


#: Expected share of the yearly PV yield per calendar month (January first), a
#: rounded public profile for a Dutch latitude (PVGIS-style monthly irradiation
#: shape, no owner data). It sums to 1.0. An ESTIMATE, used only to scale a
#: reported payback figure; it never drives a dispatch decision.
SEASONAL_PV_YIELD_SHARE: Final[tuple[float, ...]] = (
    0.030,
    0.050,
    0.080,
    0.115,
    0.130,
    0.135,
    0.135,
    0.115,
    0.090,
    0.060,
    0.035,
    0.025,
)
SEASONAL_FACTOR_SOURCE: Final = "static_pv_yield_profile"
SEASONAL_LABEL: Final = "estimate"
#: Distinct calendar months needed before the seasonal figure is a number.
SEASONAL_MIN_MONTHS: Final = 3
#: Complete days a calendar month needs in the window to count as observed.
SEASONAL_MIN_DAYS_PER_MONTH: Final = 10


def seasonal_factor(window_dates: Sequence[date]) -> tuple[float, int, int] | None:
    """Multiplier for the observed trailing mean saving, with its coverage.

    ``factor = (1/12) / mean(share of the calendar month of each observed day)``:
    the average month's share of the yearly yield divided by the share the
    observed days sit in. Winter-only days (low share) give a factor above 1
    (the mean is scaled up, the payback gets shorter); summer-only days give a
    factor below 1 (the payback gets longer). Returns ``(factor, days_covered,
    months_covered)`` or ``None`` without observed days. Pure, no owner data.
    """
    if not window_dates:
        return None
    per_month = Counter(d.month for d in window_dates)
    months = sum(1 for n in per_month.values() if n >= SEASONAL_MIN_DAYS_PER_MONTH)
    mean_share = math.fsum(
        SEASONAL_PV_YIELD_SHARE[m - 1] * n for m, n in per_month.items()
    ) / len(window_dates)
    return (1.0 / 12.0) / mean_share, len(window_dates), months


def payback_seasonal(
    investment_eur: float | None,
    cumulative_net_return_eur: float | None,
    trailing_mean_eur_per_day: float | None,
    sample_days: int,
    window_dates: Sequence[date],
    *,
    min_sample_days: int = ROI_MIN_SAMPLE_DAYS,
    min_months: int = SEASONAL_MIN_MONTHS,
) -> Reading:
    """Payback in days with the trailing mean scaled by the seasonal factor.

    Same definition as ``payback_time`` (which stays untouched) except that the
    trailing mean is multiplied by ``seasonal_factor``. Reasons of
    ``payback_time`` carry over; fewer than ``min_months`` observed calendar
    months gives the insufficient-history reason, never a number. ``basis``
    names the factor source, the factor, the days and months covered and the
    label ``estimate``.
    """
    plain = payback_time(
        investment_eur,
        cumulative_net_return_eur,
        trailing_mean_eur_per_day,
        sample_days,
        min_sample_days=min_sample_days,
    )
    coverage = seasonal_factor(window_dates)
    basis: dict[str, object] = {
        "factor_source": SEASONAL_FACTOR_SOURCE,
        "label": SEASONAL_LABEL,
        "factor": None,
        "days_covered": 0 if coverage is None else coverage[1],
        "months_covered": 0 if coverage is None else coverage[2],
        "months_needed": min_months,
    }
    if plain.value is None:
        return _seasonal(None, plain.reason, basis)
    if coverage is None or coverage[2] < min_months:
        return _seasonal(None, ROI_PAYBACK_UNAVAILABLE_INSUFFICIENT_HISTORY, basis)
    factor = coverage[0]
    basis["factor"] = factor
    if plain.value == 0.0:
        return _seasonal(0.0, None, {**basis, "recovered": True})
    return _seasonal(plain.value / factor, None, {**basis, "recovered": False})


def _seasonal(value, reason, basis) -> Reading:
    return reading(
        "payback_seasonal_days", Kind.REALISED, value, "d", reason=reason, basis=basis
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
    trailing_mean_eur_per_day: float | None = None,
    sample_days: int | None = None,
    window_dates: Sequence[date] = (),
) -> DeviceReturn:
    """All four definitions for one device over a period of ``period_days``.

    The payback uses the trailing mean and complete-day count of the caller;
    without them the whole period (``period_days`` days) is the window.
    """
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
    if trailing_mean_eur_per_day is None:
        trailing_mean_eur_per_day = net_reading.value / period_days
    if sample_days is None:
        sample_days = int(period_days)
    return DeviceReturn(
        device,
        savings_vs_baseline(net, period=period),
        net_reading,
        residual,
        payback_time(
            investment_eur, net_reading.value, trailing_mean_eur_per_day, sample_days
        ),
        net_reading.value,
        trailing_mean_eur_per_day,
        sample_days,
        tuple(window_dates),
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
        payback_time(
            total_invest,
            math.fsum(d.cumulative_net_eur or 0.0 for d in devices),
            math.fsum(d.trailing_mean_eur_per_day or 0.0 for d in devices),
            min((d.sample_days for d in devices), default=0),
        ),
        net_total,
        math.fsum(d.trailing_mean_eur_per_day or 0.0 for d in devices),
        min(
            (d.sample_days for d in devices), default=0
        ),  # One shared window only; devices with different windows give none.
        devices[0].window_dates
        if devices and all(d.window_dates == devices[0].window_dates for d in devices)
        else (),
    )
    return ReturnSummary(devices, total)
