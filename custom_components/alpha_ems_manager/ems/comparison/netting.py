"""Annual netting credit (pure, no Home Assistant, no pandas).

The 2026 netting credit depends on the annual import and export volume of a
calendar year. It is NOT a per-quarter price: it cannot be expressed as a
price per quarter, only as a credit over a whole year. Per calendar year the
exported energy is netted chronologically up to the imported energy so far
(see ``netting_credit``); ``netting_fraction`` is the proportional view.

The caller supplies every price; this module holds no tax or price value.
"""

from __future__ import annotations

from collections.abc import Sequence

from ..tariffs.netting_cap import split_export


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

    The rows MUST be in ascending time order; the function does not sort. The
    cap is chronological, like the ledger: per row the year-to-date import and
    export *before* the row go to ``split_export``, and only the part within
    the headroom earns ``import_price - export_price``. The row's own import
    and export are added afterwards. The counters reset when ``years``
    changes. Export early in the year and import late therefore earns no
    credit, where the old proportional fraction would have credited it. This
    changes comparison numbers relative to the proportional model.
    """
    _check_lengths(years, import_kwh, export_kwh, import_price, export_price)
    credit = 0.0
    current_year: int | None = None
    ytd_import = 0.0
    ytd_export = 0.0
    for year, imp, exp, p_imp, p_exp in zip(
        years, import_kwh, export_kwh, import_price, export_price, strict=True
    ):
        if year != current_year:
            current_year = year
            ytd_import = 0.0
            ytd_export = 0.0
        at_import, _ = split_export(ytd_import, ytd_export, exp)
        credit += at_import * (p_imp - p_exp)
        ytd_import += imp
        ytd_export += exp
    return float(credit)
