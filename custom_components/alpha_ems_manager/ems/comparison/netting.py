"""Annual netting credit (pure, no Home Assistant, no pandas).

The 2026 netting credit depends on the annual import and export volume of a
calendar year. It is NOT a per-quarter price: it cannot be expressed as a
price per quarter, only as a credit over a whole year. Per calendar year the
exported energy is netted proportionally up to the imported energy::

    f = min(1, import_kWh / export_kWh)
    credit = f * sum(export_kWh_t * (import_price_t - export_price_t))

The caller supplies every price; this module holds no tax or price value.
"""

from __future__ import annotations

from collections.abc import Sequence


def _check_lengths(*series: Sequence[float]) -> None:
    if len({len(s) for s in series}) > 1:
        raise ValueError("all input sequences must have the same length")


def netting_fraction(
    years: Sequence[int],
    import_kwh: Sequence[float],
    export_kwh: Sequence[float],
) -> dict[int, float]:
    """Return the netting fraction per calendar year.

    A year with zero (or negative) export gets 0.0, a year whose import is at
    least its export gets 1.0.
    """
    _check_lengths(years, import_kwh, export_kwh)
    imports: dict[int, float] = {}
    exports: dict[int, float] = {}
    for year, imp, exp in zip(years, import_kwh, export_kwh, strict=True):
        imports[year] = imports.get(year, 0.0) + imp
        exports[year] = exports.get(year, 0.0) + exp
    return {
        y: (min(1.0, imports[y] / e) if (e := exports[y]) > 0 else 0.0) for y in exports
    }


def netting_credit(
    years: Sequence[int],
    import_kwh: Sequence[float],
    export_kwh: Sequence[float],
    import_price: Sequence[float],
    export_price: Sequence[float],
) -> float:
    """Return the annual netting credit in EUR, summed over all calendar years.

    Every argument holds one value per quarter (``years`` is the calendar
    year of that quarter). Raises ``ValueError`` on unequal lengths.
    """
    _check_lengths(years, import_kwh, export_kwh, import_price, export_price)
    fractions = netting_fraction(years, import_kwh, export_kwh)
    gains: dict[int, float] = {}
    for year, exp, p_imp, p_exp in zip(
        years, export_kwh, import_price, export_price, strict=True
    ):
        gains[year] = gains.get(year, 0.0) + exp * (p_imp - p_exp)
    return float(sum(fractions[y] * g for y, g in gains.items()))
