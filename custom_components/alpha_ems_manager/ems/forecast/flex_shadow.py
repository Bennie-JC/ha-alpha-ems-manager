"""Pure shadow factor for the base-load part of a flex-route load forecast.

On an installation with a classified flex role the load bias correction is
passive: it only records ``bias_evidence`` rows. This module turns those rows
into a capped *shadow* factor for the base-load part only, and applies it to a
base series while re-adding the unchanged flex add-back
(``factor * base + addback``). Nothing here is wired into the LP series, any
option or any persisted state.

Sign convention: ``bias_pct = 100 x (forecast - actual) / actual``; positive
means over-forecast, so the target factor is ``1 / (1 + bias / 100)``.

Allowed importers: ``ems_runtime/learned.py`` and ``diagnostics.py`` only. The
LP path (``ems_runner.py``, ``_bias_scaled``) must never import it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from typing import Any

from .error_trend import BIAS_MAX_DEVIATION, BiasCorrection


def _parse_day(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def shadow_factor(rows: Iterable[Mapping[str, Any]], today: date) -> float:
    """Shadow factor for the base-load part; 1.0 without usable evidence."""
    try:
        parsed: list[tuple[date, bool, Any]] = []
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            day = _parse_day(row.get("day"))
            eligible = row.get("eligible")
            if day is None or not isinstance(eligible, bool):
                continue
            parsed.append((day, eligible, row.get("bias_pct")))
        parsed.sort(key=lambda item: item[0])
        state = BiasCorrection()
        for day, eligible, bias_pct in parsed:
            state = state.step_day(day, eligible, bias_pct)
        return float(state.effective(today)[0])
    except Exception:
        return 1.0


def shadow_series(
    base: Sequence[float], addback: Sequence[float], factor: float
) -> list[float]:
    """``factor * base + addback`` as a new list; the add-back is not scaled."""
    try:
        factor = float(factor)
    except (TypeError, ValueError):
        factor = 1.0
    if factor != factor:
        factor = 1.0
    factor = min(max(factor, 1.0 - BIAS_MAX_DEVIATION), 1.0 + BIAS_MAX_DEVIATION)
    return [factor * b + a for b, a in zip(base, addback, strict=True)]


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if value == value and abs(value) != float("inf") else None


def shadow_day_row(
    alignment_row: Mapping[str, Any], evidence_rows: Iterable[Mapping[str, Any]]
) -> dict[str, Any] | None:
    """Counterfactual row of one closed flex day (kWh only); None if incomplete.

    ``target = actual_base + addback``; ``shadow = factor * (lp - addback) +
    addback``; ``improvement = |lp - target| - |shadow - target|`` (positive:
    the shadow was closer). The factor uses evidence of strictly earlier days.
    """
    try:
        day = _parse_day(alignment_row.get("day"))
        lp = _number(alignment_row.get("lp_load_kwh"))
        addback = _number(alignment_row.get("addback_kwh"))
        actual = _number(alignment_row.get("actual_base_kwh"))
        if day is None or lp is None or addback is None or actual is None:
            return None
        earlier = [
            r
            for r in evidence_rows
            if isinstance(r, Mapping)
            and (d := _parse_day(r.get("day"))) is not None
            and d < day
        ]
        factor = shadow_factor(earlier, day)
        shadow = shadow_series([lp - addback], [addback], factor)[0]
        target = actual + addback
        return {
            "day": day.isoformat(),
            "factor": round(factor, 4),
            "lp_kwh": round(lp, 4),
            "shadow_kwh": round(shadow, 4),
            "target_kwh": round(target, 4),
            "improvement_kwh": round(abs(lp - target) - abs(shadow - target), 4),
        }
    except Exception:
        return None
