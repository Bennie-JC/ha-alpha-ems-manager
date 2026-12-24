"""Attribution of the daily regret euros to categories (pure).

Re-partitions the euros of the regret ladder (``regret_ladder.py``) per quarter:
``execution`` cell -> ``execution``; ``model_threshold`` cell -> ``model`` (partly
unavoidable, as in ``regret_drivers.py``); ``forecast`` cell -> ``forecast_load``,
``forecast_pv`` and ``price`` by first-order exposure weights (basis
``apportioned``, not an exact counterfactual). A share the evidence does not
support goes to ``unknown`` with a reason code, never into another category.

``non_executable`` takes the execution euro of a quarter only when the caller
flags that quarter. No stored per-quarter executability signal exists
(``execution/executability.py`` and ``optimizer/hold_rounding.py`` keep none in
the evidence), so without a flag set the category is not computed (``no_signal``).

No I/O, no Home Assistant imports; no ladder value is changed and no new
efficiency, wear, reserve or stored-energy value is introduced. Never raises.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from typing import Any

from .value_labels import not_computed

SECTION_ATTRIBUTION = "attribution"

CAT_FORECAST_LOAD = "forecast_load"
CAT_FORECAST_PV = "forecast_pv"
CAT_PRICE = "price"
CAT_NON_EXECUTABLE = "non_executable"
CAT_EXECUTION = "execution"
CAT_MODEL = "model"
CAT_UNKNOWN = "unknown"
CATEGORIES = (
    CAT_FORECAST_LOAD,
    CAT_FORECAST_PV,
    CAT_PRICE,
    CAT_NON_EXECUTABLE,
    CAT_EXECUTION,
    CAT_MODEL,
    CAT_UNKNOWN,
)

BASIS_LADDER = "ladder_cell"
BASIS_APPORTIONED = "apportioned"
BASIS_FLAGGED = "caller_flag"
BASIS_NONE = "none"
BASES = {
    CAT_FORECAST_LOAD: BASIS_APPORTIONED,
    CAT_FORECAST_PV: BASIS_APPORTIONED,
    CAT_PRICE: BASIS_APPORTIONED,
    CAT_NON_EXECUTABLE: BASIS_FLAGGED,
    CAT_EXECUTION: BASIS_LADDER,
    CAT_MODEL: BASIS_LADDER,
    CAT_UNKNOWN: BASIS_NONE,
}

SPLIT_COMPUTED = "computed"
SPLIT_UNAVAILABLE = "unavailable"
REASON_NO_SIGNAL = "no_signal"
REASON_MISSING_EVIDENCE = "missing_evidence"
REASON_ZERO_WEIGHTS = "zero_weights"
REASON_NO_LADDER = "no_ladder"
REASON_BAD_CELL = "bad_ladder_cell"
#: Weights at or below this are treated as zero.
_ZERO_WEIGHT = 1e-9
_DECIMALS = 6

#: Evidence keys per quarter (planned vs actual kWh and price, planned battery kWh).
EVIDENCE_KEYS = (
    "load_planned_kwh",
    "load_actual_kwh",
    "pv_planned_kwh",
    "pv_actual_kwh",
    "price_planned",
    "price_actual",
    "battery_planned_kwh",
)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _r(value: float) -> float:
    return round(value, _DECIMALS)


def _weights(evidence: Any) -> tuple[dict[str, float] | None, str | None]:
    """Exposure weights per forecast category, or ``(None, reason)``."""
    if not isinstance(evidence, Mapping):
        return None, REASON_MISSING_EVIDENCE
    v = {k: _num(evidence.get(k)) for k in EVIDENCE_KEYS}
    if any(x is None for x in v.values()):
        return None, REASON_MISSING_EVIDENCE
    price = abs(v["price_actual"])  # type: ignore[arg-type]
    weights = {
        CAT_FORECAST_LOAD: abs(v["load_planned_kwh"] - v["load_actual_kwh"]) * price,  # type: ignore[operator]
        CAT_FORECAST_PV: abs(v["pv_planned_kwh"] - v["pv_actual_kwh"]) * price,  # type: ignore[operator]
        CAT_PRICE: abs(v["price_planned"] - v["price_actual"])  # type: ignore[operator]
        * abs(v["battery_planned_kwh"]),  # type: ignore[arg-type]
    }
    if not math.isfinite(sum(weights.values())) or (
        sum(weights.values()) <= _ZERO_WEIGHT
    ):
        return None, REASON_ZERO_WEIGHTS
    return weights, None


def _quarter(
    cell: Mapping[str, Any], evidence: Any, flagged: bool
) -> tuple[dict[str, float], str | None] | None:
    """Category euros and an unknown reason for one quarter, ``None`` if bad."""
    execution = _num(cell.get("execution"))
    forecast = _num(cell.get("forecast"))
    model = _num(cell.get("model_threshold"))
    if execution is None or forecast is None or model is None:
        return None
    out = dict.fromkeys(CATEGORIES, 0.0)
    out[CAT_MODEL] = _r(model)
    if flagged:
        out[CAT_NON_EXECUTABLE] = _r(execution)
    else:
        out[CAT_EXECUTION] = _r(execution)
    weights, reason = _weights(evidence)
    if weights is None:
        out[CAT_UNKNOWN] = _r(forecast)
        return out, reason
    total = sum(weights.values())
    names = list(weights)
    given = 0.0
    for name in names[:-1]:
        out[name] = _r(forecast * weights[name] / total)
        given += out[name]
    out[names[-1]] = _r(_r(forecast) - given)
    return out, None


def unavailable_attribution(reason: str) -> dict[str, Any]:
    """A day record without category values for one ``reason``."""
    return {
        "split": SPLIT_UNAVAILABLE,
        "reason": reason,
        "categories": {},
        "quarters": {},
    }


def build_attribution(
    regret: Mapping[str, Any] | None,
    evidence: Mapping[str, Mapping[str, Any]] | None = None,
    non_executable: Collection[str] | None = None,
) -> dict[str, Any]:
    """The ``attribution`` section of a day from a ``regret`` record.

    ``evidence`` maps quarter label -> the keys in ``EVIDENCE_KEYS``.
    ``non_executable`` is the caller's set of flagged quarter labels; ``None``
    means no signal (the category is then not computed, never 0 EUR).
    """
    try:
        if not isinstance(regret, Mapping):
            return unavailable_attribution(REASON_NO_LADDER)
        if regret.get("split") != SPLIT_COMPUTED:
            return unavailable_attribution(_ladder_reason(regret))
        quarters_in = regret.get("quarters")
        if not isinstance(quarters_in, Mapping):
            return unavailable_attribution(REASON_NO_LADDER)
        flags = None if non_executable is None else {str(x) for x in non_executable}
        evidence = evidence if isinstance(evidence, Mapping) else {}
        quarters: dict[str, Any] = {}
        totals = dict.fromkeys(CATEGORIES, 0.0)
        unknown_reasons: dict[str, int] = {}
        for label, cell in quarters_in.items():
            if not isinstance(cell, Mapping):
                return unavailable_attribution(REASON_BAD_CELL)
            res = _quarter(
                cell,
                evidence.get(label),
                flags is not None and str(label) in flags,
            )
            if res is None:
                return unavailable_attribution(REASON_BAD_CELL)
            values, reason = res
            row: dict[str, Any] = dict(values)
            if flags is None:
                row[CAT_NON_EXECUTABLE] = None
            if reason is not None:
                row["unknown_reason"] = reason
                unknown_reasons[reason] = unknown_reasons.get(reason, 0) + 1
            quarters[str(label)] = row
            for cat in CATEGORIES:
                totals[cat] += values[cat]
        categories: dict[str, Any] = {
            cat: {"value": _r(totals[cat]), "basis": BASES[cat]} for cat in CATEGORIES
        }
        if flags is None:
            categories[CAT_NON_EXECUTABLE] = not_computed(REASON_NO_SIGNAL)
        categories[CAT_UNKNOWN]["reasons"] = unknown_reasons
        return {
            "split": SPLIT_COMPUTED,
            "reason": None,
            "categories": categories,
            "quarters": quarters,
            "note": "apportioned by first-order weights; diagnostic only",
        }
    except (KeyError, TypeError, ValueError, AttributeError):
        return unavailable_attribution(REASON_BAD_CELL)


def _ladder_reason(regret: Mapping[str, Any]) -> str:
    failed = regret.get("failed_step")
    reasons = regret.get("failure_reasons")
    if isinstance(reasons, Mapping) and failed in reasons:
        return str(reasons[failed])
    return str(failed or REASON_NO_LADDER)
