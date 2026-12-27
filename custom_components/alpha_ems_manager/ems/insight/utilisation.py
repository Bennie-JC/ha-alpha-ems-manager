"""Utilisation of the perfect-foresight optimum, from stored finance figures.

``utilisation = (reference - actual) / (reference - perfect_foresight)`` where
the reference is ``plain_self_consumption_cost_eur``, the actual cost is
``actual_net_cost_eur`` and the perfect foresight cost is the stored
``hindsight_cost_eur``. The windows sum numerator and denominator (sum/sum) per
regime, so the 2026 netting days never share a cell with 2027 days. The
hindsight end-SoC is "at least the actual, within tolerance" (``end_soc_basis``);
days flagged ``end_inventory_unequal`` are counted per window. Pure, total and
read-only: nothing is stored or recomputed here.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from datetime import date as date_type
from typing import Any, Final

#: Below this denominator (euro) the ratio is not meaningful and is ``None``.
MIN_DENOMINATOR_EUR: Final = 0.05
REASON_NO_SOURCE: Final = "no_source"
REASON_DENOMINATOR_TOO_SMALL: Final = "denominator_too_small"
END_SOC_BASIS: Final = "minimum_equal"
#: Rolling windows in local days up to and including the day.
WINDOWS: Final = (("7d", 7), ("30d", 30))
_DECIMALS: Final = 6


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _ratio(numerator: float, denominator: float) -> tuple[float | None, str | None]:
    if denominator < MIN_DENOMINATOR_EUR:
        return None, REASON_DENOMINATOR_TOO_SMALL
    return round(numerator / denominator, _DECIMALS), None


def _parts(row: Any) -> tuple[float, float] | None:
    if not isinstance(row, Mapping):
        return None
    reference = _num(row.get("plain_self_consumption_cost_eur"))
    actual = _num(row.get("actual_net_cost_eur"))
    perfect = _num(row.get("hindsight_cost_eur"))
    if reference is None or actual is None or perfect is None:
        return None
    return reference - actual, reference - perfect


def day_utilisation(row: Any) -> dict[str, Any]:
    """Utilisation of one finance day row (mapping).

    Returns ``{ratio, numerator_eur, denominator_eur, reason}``. A missing input
    gives ``no_source``, a denominator below ``MIN_DENOMINATOR_EUR`` gives
    ``denominator_too_small``; the ratio is then ``None``. A negative ratio is kept.
    """
    parts = _parts(row)
    if parts is None:
        return {
            "ratio": None,
            "numerator_eur": None,
            "denominator_eur": None,
            "reason": REASON_NO_SOURCE,
        }
    numerator, denominator = parts
    ratio, reason = _ratio(numerator, denominator)
    return {
        "ratio": ratio,
        "numerator_eur": round(numerator, _DECIMALS),
        "denominator_eur": round(denominator, _DECIMALS),
        "reason": reason,
    }


def rolling_utilisation(
    rows: Iterable[Mapping[str, Any]],
    day: date_type | str,
    regime_of: Callable[[date_type], str],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Utilisation summed over the last 7 and 30 local days, per regime.

    Reads finance rows dated within the window (``day`` included, ``day - N``
    excluded); a gap shortens ``days`` and is never extrapolated. Returns
    ``{'7d': {regime: cell}, '30d': {...}}`` with ``numerator_eur``,
    ``denominator_eur``, ``ratio``, ``days``, ``days_end_inventory_unequal``,
    ``end_soc_basis`` and ``reason`` per cell.
    """
    end = day if isinstance(day, date_type) else date_type.fromisoformat(day)
    result: dict[str, dict[str, dict[str, Any]]] = {k: {} for k, _n in WINDOWS}
    seen: set[date_type] = set()
    for row in rows:
        parts = _parts(row)
        if parts is None:
            continue
        try:
            d = date_type.fromisoformat(str(row.get("date")))
        except ValueError:
            continue
        age = (end - d).days
        if age < 0 or age >= WINDOWS[-1][1] or d in seen:
            continue
        seen.add(d)
        regime = regime_of(d)
        unequal = row.get("end_inventory_unequal") is True
        for key, length in WINDOWS:
            if age < length:
                cell = result[key].setdefault(
                    regime,
                    {
                        "numerator_eur": 0.0,
                        "denominator_eur": 0.0,
                        "days": 0,
                        "days_end_inventory_unequal": 0,
                    },
                )
                cell["numerator_eur"] += parts[0]
                cell["denominator_eur"] += parts[1]
                cell["days"] += 1
                cell["days_end_inventory_unequal"] += int(unequal)
    for windows in result.values():
        for cell in windows.values():
            ratio, reason = _ratio(cell["numerator_eur"], cell["denominator_eur"])
            cell["numerator_eur"] = round(cell["numerator_eur"], _DECIMALS)
            cell["denominator_eur"] = round(cell["denominator_eur"], _DECIMALS)
            cell["ratio"] = ratio
            cell["end_soc_basis"] = END_SOC_BASIS
            cell["reason"] = reason
    return result
