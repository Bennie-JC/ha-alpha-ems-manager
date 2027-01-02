"""Shadow of the two write-budget options while they are OFF.

Pure and display only: nothing calls it yet, it steers nothing and writes
nothing. The budget numbers and thresholds are arguments of the caller, never
constants of this module.

Record keys (all optional, read defensively): ``start`` (window key),
``window`` (seconds), ``benefit`` (EUR of a financial write), ``hold_value``
(EUR), ``protects``, ``outcome`` (``"financial_write"`` marks a financial
write), ``skip_reason`` (``"hold_last_slot_reserved"`` marks a refused hold),
``reserve_margin`` and ``floor_margin`` (below 0 is a violation) and
``discharge_during_hold``.
"""

from __future__ import annotations

from typing import Any

from .write_budget_scenario_const import SCENARIO_DAILY_BUDGET

OUTCOME_FINANCIAL_WRITE = "financial_write"
REASON_LAST_SLOT_RESERVED = "hold_last_slot_reserved"

# Fixed what-if daily budget (D-0607); see the constant module for why it is
# independent of the live ``FINANCIAL_MAX_WRITES_PER_DAY``.
SCENARIO_LIMIT_16 = "limit_16"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value:
        return None
    return float(value)


def _result() -> dict[str, Any]:
    return {
        "extra_financial_writes": 0,
        "within_budget": True,
        "extra_value_eur": 0.0,
        "reserve_or_floor_violations": 0,
        "hold_discharge_violations": 0,
        "night_charge_or_emergency_conflicts": 0,
    }


def _window_key(record: dict[str, Any], index: int) -> Any:
    start = record.get("start")
    return start if start is not None else ("no_start", index)


def evaluate_write_budget_shadow(
    records: Any,
    financial_spent: Any,
    daily_budget: Any,
    restore_reserved: Any,
    min_benefit_eur: Any,
    floor_option_on: bool = False,
    release_option_on: bool = False,
    grid_charge_ahead: bool = False,
    day_hold_planned: bool = False,
) -> dict[str, Any]:
    """Return what the options would have allowed while they are OFF."""
    result = _result()
    try:
        return _evaluate(
            result,
            records,
            financial_spent,
            daily_budget,
            restore_reserved,
            min_benefit_eur,
            floor_option_on,
            release_option_on,
            grid_charge_ahead,
            day_hold_planned,
        )
    except Exception:
        return _result()


def _evaluate(
    result: dict[str, Any],
    records: Any,
    financial_spent: Any,
    daily_budget: Any,
    restore_reserved: Any,
    min_benefit_eur: Any,
    floor_option_on: bool,
    release_option_on: bool,
    grid_charge_ahead: bool,
    day_hold_planned: bool,
) -> dict[str, Any]:
    recs = [r for r in (records or []) if isinstance(r, dict)]
    spent = _num(financial_spent) or 0
    plan_slots = (_num(daily_budget) or 0) - (_num(restore_reserved) or 0)
    threshold = _num(min_benefit_eur)
    value_unknown = False

    # Floor variant: cheap, unprotected financial writes would be skipped.
    skipped = 0
    lost = 0.0
    if not floor_option_on:
        for rec in recs:
            if rec.get("outcome") != OUTCOME_FINANCIAL_WRITE or rec.get("protects"):
                continue
            benefit = _num(rec.get("benefit"))
            if benefit is None:
                # Unknown benefit: the skip cannot be valued.
                if threshold is not None:
                    skipped += 1
                    value_unknown = True
            elif threshold is not None and benefit < threshold:
                skipped += 1
                lost += benefit
    simulated_spent = spent - skipped

    # Release variant: one candidate per distinct refused hold window.
    windows: dict[Any, list[dict[str, Any]]] = {}
    for index, rec in enumerate(recs):
        windows.setdefault(_window_key(rec, index), []).append(rec)
    extra = 0
    gained = 0.0
    taken: list[list[dict[str, Any]]] = []
    if not release_option_on:
        for group in windows.values():
            if not any(
                r.get("skip_reason") == REASON_LAST_SLOT_RESERVED for r in group
            ):
                continue
            if grid_charge_ahead or day_hold_planned:
                result["night_charge_or_emergency_conflicts"] += 1
                continue
            if simulated_spent + extra + 1 <= plan_slots:
                extra += 1
                taken.append(group)
                values = [
                    v
                    for v in (_num(r.get("hold_value")) for r in group)
                    if v is not None
                ]
                if values:
                    gained += min(values)
                else:
                    value_unknown = True
            else:
                result["within_budget"] = False

    for group in taken:
        for rec in group:
            for key in ("reserve_margin", "floor_margin"):
                margin = _num(rec.get(key))
                if margin is not None and margin < 0:
                    result["reserve_or_floor_violations"] += 1
            if rec.get("discharge_during_hold"):
                result["hold_discharge_violations"] += 1

    result["extra_financial_writes"] = extra
    if value_unknown:
        result["extra_value_eur"] = None
    else:
        result["extra_value_eur"] = round(gained - lost, 2) + 0.0
    return result


def evaluate_write_budget_scenarios(
    records: Any,
    financial_spent: Any,
    restore_reserved: Any,
    min_benefit_eur: Any,
    **kwargs: Any,
) -> dict[str, dict[str, Any]]:
    """Return the fixed scenarios, same figure names as the live evaluation.

    Never raises; a malformed input leaves the scenario at its empty result.
    """
    return {
        SCENARIO_LIMIT_16: evaluate_write_budget_shadow(
            records,
            financial_spent,
            SCENARIO_DAILY_BUDGET,
            restore_reserved,
            min_benefit_eur,
            **kwargs,
        )
    }
