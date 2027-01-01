"""End-of-horizon value of stored energy (and of free capacity) over SoC.

The LP does not use a fixed reserve: it maximises a concave piecewise-linear
value of the DC energy ``x`` above the minimum SoC at the horizon end.

This is the only authoritative terminal value (D-0229, D-0230/D-0231). The
older DP ``TerminalValue`` in ``economic.py`` is legacy and goes away with
the DP optimizer.

Valuing the end SoC outside the LP (replay harness, ``tests/replay``): the
energy left in the battery at the horizon end is worth
``TerminalValue.value(end_soc_kwh - min_soc_kwh)`` EUR, the same function the LP
adds to its objective. A strategy total is therefore compared as
``cost_eur - terminal value of its end SoC`` (SoC-adjusted total); a plan that
ends emptier is not "cheaper" unless that gap exceeds the value it gave up.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from itertools import pairwise

from ..assets.battery import BatterySpec

_EPS = 1e-12


@dataclass(frozen=True)
class TerminalValue:
    """Concave piecewise-linear value (EUR) of ``x`` in [0, usable_kwh].

    ``breakpoints_kwh`` are the inner segment boundaries, strictly increasing
    and strictly inside (0, usable_kwh). ``slopes_eur_kwh`` has one more entry:
    segment i runs from boundary i-1 (0 for the first) to boundary i
    (usable_kwh for the last) with slope i. The value is 0 at x = 0.
    """

    usable_kwh: float
    breakpoints_kwh: tuple[float, ...]
    slopes_eur_kwh: tuple[float, ...]

    def __post_init__(self) -> None:
        bps, slopes = self.breakpoints_kwh, self.slopes_eur_kwh
        if not (math.isfinite(self.usable_kwh) and self.usable_kwh > 0):
            raise ValueError("usable_kwh must be finite and > 0")
        if len(slopes) != len(bps) + 1:
            raise ValueError(
                "slopes_eur_kwh must have one more entry than breakpoints_kwh"
            )
        if not all(math.isfinite(v) for v in (*bps, *slopes)):
            raise ValueError("breakpoints and slopes must be finite")
        edges = (0.0, *bps, self.usable_kwh)
        if any(b <= a for a, b in pairwise(edges)):
            raise ValueError(
                "breakpoints must be strictly increasing inside (0, usable_kwh)"
            )
        if any(b > a for a, b in pairwise(slopes)):
            raise ValueError("slopes must be non-increasing (concave)")

    @classmethod
    def constant(cls, usable_kwh: float, slope: float) -> TerminalValue:
        return cls(usable_kwh, (), (slope,))

    def intercepts(self) -> tuple[float, ...]:
        """Intercept a_i of each segment line so the function is continuous, a_0 = 0."""
        edges = self.breakpoints_kwh
        out = [0.0]
        for i, edge in enumerate(edges):
            out.append(
                out[-1] + (self.slopes_eur_kwh[i] - self.slopes_eur_kwh[i + 1]) * edge
            )
        return tuple(out)

    def value(self, x_kwh: float) -> float:
        """Value of ``x_kwh``, clamped to [0, usable_kwh]."""
        x = min(max(x_kwh, 0.0), self.usable_kwh)
        return min(
            a + s * x
            for a, s in zip(self.intercepts(), self.slopes_eur_kwh, strict=True)
        )


def terminal_from_scenarios(
    later_import_eur_kwh: Sequence[float],
    later_export_eur_kwh: Sequence[float],
    expected_load_kwh: float,
    expected_surplus_kwh: float,
    battery: BatterySpec,
    max_high_import_eur_kwh: float | None = None,
) -> TerminalValue:
    """Terminal value from the expected period after the horizon.

    Prices are effective per-quarter prices; load is the AC load not covered
    by PV and surplus the AC PV surplus, both after the horizon.
    ``max_high_import_eur_kwh`` optionally caps the import price behind the
    first slope (see ``conservative_import_price``).
    """
    _validate(
        later_import_eur_kwh,
        later_export_eur_kwh,
        expected_load_kwh,
        expected_surplus_kwh,
    )
    high = math.fsum(later_import_eur_kwh) / len(later_import_eur_kwh)
    return _build(
        high,
        later_export_eur_kwh,
        expected_load_kwh,
        expected_surplus_kwh,
        battery,
        max_high_import_eur_kwh,
    )


def terminal_from_outlook(
    later_import_eur_kwh: Sequence[float],
    later_export_eur_kwh: Sequence[float],
    expected_load_kwh: float,
    expected_surplus_kwh: float,
    battery: BatterySpec,
    peak_quantile: float = 0.8,
    max_high_import_eur_kwh: float | None = None,
) -> TerminalValue:
    """Like ``terminal_from_scenarios``, valuing expensive later peaks.

    The first (highest-value) slope uses the mean of the top-quantile later
    import prices (nearest rank): with ``n`` prices and ``q = peak_quantile``
    the top set holds ``k = max(1, ceil((1 - q) * n))`` prices. A short list
    (``n < 1 / (1 - q)``) or ``q = 1`` therefore uses the maximum price.
    ``peak_quantile`` must be finite and in (0, 1]. ``max_high_import_eur_kwh``
    optionally caps that price (see ``conservative_import_price``).
    """
    if not (math.isfinite(peak_quantile) and 0 < peak_quantile <= 1):
        raise ValueError("peak_quantile must be finite and in (0, 1]")
    _validate(
        later_import_eur_kwh,
        later_export_eur_kwh,
        expected_load_kwh,
        expected_surplus_kwh,
    )
    n = len(later_import_eur_kwh)
    # Round off float noise (e.g. (1 - 0.9) * 10 = 1.0000000000000009).
    k = max(1, math.ceil(round((1 - peak_quantile) * n, 9)))
    top = sorted(later_import_eur_kwh, reverse=True)[:k]
    return _build(
        math.fsum(top) / len(top),
        later_export_eur_kwh,
        expected_load_kwh,
        expected_surplus_kwh,
        battery,
        max_high_import_eur_kwh,
    )


def conservative_clamp_detail(
    later_import_eur_kwh: Sequence[float],
    trailing_import_eur_kwh: Sequence[float],
    quantile: float = 0.25,
) -> tuple[float, float, float, float, str]:
    """Inputs of ``conservative_import_price`` (diagnostics, read-only).

    Returns ``(outlook_mean, outlook_p25, trailing_mean, clamp_eur_kwh,
    binding)``. ``outlook_p25`` is the nearest-rank ``quantile`` of the later
    prices, ``clamp_eur_kwh = min(p25, trailing_mean)`` and ``binding`` says
    which bound is the lower one: ``p25``, ``mean`` or ``tie`` (equal).
    """
    if not (math.isfinite(quantile) and 0 < quantile <= 1):
        raise ValueError("quantile must be finite and in (0, 1]")
    if not len(later_import_eur_kwh) or not len(trailing_import_eur_kwh):
        raise ValueError("price series must not be empty")
    if not all(
        math.isfinite(v) for v in (*later_import_eur_kwh, *trailing_import_eur_kwh)
    ):
        raise ValueError("prices must be finite")
    ranked = sorted(later_import_eur_kwh)
    # Round off float noise (e.g. 0.29 * 100 = 28.999999999999996).
    rank = max(1, math.ceil(round(quantile * len(ranked), 9)))
    q_price = ranked[rank - 1]
    mean = math.fsum(trailing_import_eur_kwh) / len(trailing_import_eur_kwh)
    outlook_mean = math.fsum(later_import_eur_kwh) / len(later_import_eur_kwh)
    if q_price < mean:
        binding = "p25"
    elif mean < q_price:
        binding = "mean"
    else:
        binding = "tie"
    return (outlook_mean, q_price, mean, min(q_price, mean), binding)


def conservative_import_price(
    later_import_eur_kwh: Sequence[float],
    trailing_import_eur_kwh: Sequence[float],
    quantile: float = 0.25,
) -> float:
    """Capped import price behind the first terminal slope.

    ``min(q(later), mean(trailing))``: the nearest-rank quantile (default the
    25th percentile) of the later import prices, limited by the mean import
    price of the trailing window. Stored energy is never valued above what it
    can realistically avoid. Both inputs must be non-empty and finite.
    """
    return conservative_clamp_detail(
        later_import_eur_kwh, trailing_import_eur_kwh, quantile
    )[3]


#: Quarters of a complete local day and the minimum days per day type.
_QUARTERS_PER_DAY = 96
DAYTYPE_MIN_DAYS = 2


@dataclass(frozen=True)
class DaytypeShadowPrices:
    """Outlook import prices scaled by day type (shadow, diagnostics only).

    ``prices`` is ``None`` with a ``reason`` (``insufficient_history``,
    ``invalid_history``). ``proxy`` / ``target`` are the day type of the quarters
    standing in and of the day they stand in for; ``mixed`` when a window
    crossing midnight holds both.
    """

    prices: tuple[float, ...] | None
    proxy: str | None
    target: str | None
    reason: str | None


def _merge_types(types: Sequence[str]) -> str:
    return types[0] if len(set(types)) == 1 else "mixed"


def daytype_shadow_prices(
    import_prices: Sequence[float],
    step_dates: Sequence[date],
    history: Mapping[datetime, float],
    tz: tzinfo,
    day_type: Callable[[date], str],
) -> DaytypeShadowPrices:
    """Scale ``import_prices`` by the price ratio target day type / proxy day type.

    Quarter i stands in for the quarter exactly 24 h later: its proxy local date
    is ``step_dates[i]``, the target date the day after. The ratio is the mean
    market price of the complete local days (96 quarters) of the target type over
    that of the proxy type, from ``history`` (UTC quarter start -> EUR/kWh). Needs
    ``DAYTYPE_MIN_DAYS`` complete days of every type involved. Never raises.
    """
    if not step_dates or len(step_dates) != len(import_prices):
        return DaytypeShadowPrices(None, None, None, "insufficient_history")
    proxies = [day_type(d) for d in step_dates]
    targets = [day_type(d + timedelta(days=1)) for d in step_dates]
    proxy, target = _merge_types(proxies), _merge_types(targets)
    try:
        by_day: dict[date, list[float]] = defaultdict(list)
        for start, price in history.items():
            by_day[start.astimezone(tz).date()].append(float(price))
        means: dict[str, list[float]] = defaultdict(list)
        for day, values in by_day.items():
            if len(values) == _QUARTERS_PER_DAY and all(map(math.isfinite, values)):
                means[day_type(day)].append(math.fsum(values) / len(values))
    except (TypeError, ValueError, AttributeError, OverflowError):
        return DaytypeShadowPrices(None, proxy, target, "invalid_history")
    needed = set(proxies) | set(targets)
    if any(len(means.get(t, ())) < DAYTYPE_MIN_DAYS for t in needed):
        return DaytypeShadowPrices(None, proxy, target, "insufficient_history")
    avg = {t: math.fsum(means[t]) / len(means[t]) for t in needed}
    if any(not avg[t] > 0 for t in set(proxies)):
        return DaytypeShadowPrices(None, proxy, target, "invalid_history")
    scaled: list[float] = []
    for price, p, t in zip(import_prices, proxies, targets, strict=True):
        ratio = avg[t] / avg[p]
        if not (math.isfinite(ratio) and ratio >= 0):
            return DaytypeShadowPrices(None, proxy, target, "invalid_history")
        scaled.append(price * ratio)
    return DaytypeShadowPrices(tuple(scaled), proxy, target, None)


def _validate(
    imports: Sequence[float],
    exports: Sequence[float],
    load_kwh: float,
    surplus_kwh: float,
) -> None:
    if not len(imports) or not len(exports):
        raise ValueError("later price series must not be empty")
    if load_kwh < 0 or surplus_kwh < 0:
        raise ValueError("expected load and surplus must be >= 0")


def _build(
    high_import_eur_kwh: float,
    later_export_eur_kwh: Sequence[float],
    expected_load_kwh: float,
    expected_surplus_kwh: float,
    battery: BatterySpec,
    max_high_import_eur_kwh: float | None = None,
) -> TerminalValue:
    eta_c, eta_d = battery.nominal_efficiencies()
    w = battery.wear_eur_per_dc_kwh
    u = battery.usable_kwh
    if max_high_import_eur_kwh is not None:
        high_import_eur_kwh = min(high_import_eur_kwh, max_high_import_eur_kwh)
    s_high = high_import_eur_kwh * eta_d - w
    s_mid = min(
        s_high, math.fsum(later_export_eur_kwh) / len(later_export_eur_kwh) * eta_d - w
    )
    s_low = min(s_mid, min(later_export_eur_kwh) * eta_d - w)
    b1 = min(u, expected_load_kwh / eta_d)
    b2 = min(u, max(b1, u - expected_surplus_kwh * eta_c))

    ends: list[float] = []
    slopes: list[float] = []
    lower = 0.0
    for end, slope in ((b1, s_high), (b2, s_mid), (u, s_low)):
        if end - lower <= _EPS:
            continue
        if slopes and slopes[-1] == slope:
            ends[-1] = end
        else:
            ends.append(end)
            slopes.append(slope)
        lower = end
    if not slopes:  # unreachable for u > 0, kept for safety
        return TerminalValue.constant(u, s_low)
    ends[-1] = u
    return TerminalValue(u, tuple(ends[:-1]), tuple(slopes))
