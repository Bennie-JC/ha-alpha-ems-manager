"""Cost ladder that splits the daily regret into three errors (pure).

Four costs of the same day on one accounting (the negated ``net_return``, same
wear value, same prices, same stored-energy value in every step):

(a) realised;
(b) the issued decisions (the plans of the evidence store) executed perfectly on
    the actual load and PV;
(c) the constrained hindsight plan (live reserve, end SoC at least the realised);
(d) the unconstrained hindsight optimum.

``execution = a - b``, ``forecast = b - c``, ``model_threshold = c - d``; the
three sum to ``regret = a - d`` by construction. A failed step makes every
component that depends on it, and the sum, ``not computed`` with the failed
step as reason; the regret itself only needs (a) and (d). The same assignment
per quarter is a diagnostic only: the day value is the KPI. No prices are
stored. Findings and their thresholds are not part of this module.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

from ..assets.battery import BatterySpec
from .accounting import StepFlow, net_return
from .missed import StepActual
from .value_labels import LABEL_MODEL, not_computed

SECTION_REGRET = "regret"

STEP_REALISED = "realised"
STEP_ISSUED = "issued"
STEP_CONSTRAINED = "constrained"
STEP_UNCONSTRAINED = "unconstrained"
STEPS = (STEP_REALISED, STEP_ISSUED, STEP_CONSTRAINED, STEP_UNCONSTRAINED)

COMPONENT_EXECUTION = "execution"
COMPONENT_FORECAST = "forecast"
COMPONENT_MODEL = "model_threshold"
#: component -> (minuend step, subtrahend step)
COMPONENTS = {
    COMPONENT_EXECUTION: (STEP_REALISED, STEP_ISSUED),
    COMPONENT_FORECAST: (STEP_ISSUED, STEP_CONSTRAINED),
    COMPONENT_MODEL: (STEP_CONSTRAINED, STEP_UNCONSTRAINED),
}

SPLIT_COMPUTED = "computed"
SPLIT_UNAVAILABLE = "unavailable"
REASON_NO_ISSUED_PLAN = "no_issued_plan"
REASON_ISSUED_COVERAGE_BELOW_MIN = "issued_coverage_below_min"
_DECIMALS = 6


def _step_reason(step: str) -> str:
    return f"step_failed:{step}"


def step_costs(
    flows: Sequence[StepFlow],
    prices: Sequence[tuple[float, float]],
    wear_eur_per_dc_kwh: float,
    soc_start_kwh: float,
    stored_value_eur_kwh: float,
) -> list[float]:
    """Cost (EUR, negated net return) per step; the list sums to the day cost.

    The stored-energy adjustment telescopes over the steps, so the per-step
    values add up to the day's ``net_return`` exactly.
    """
    costs: list[float] = []
    soc = soc_start_kwh
    for flow, price in zip(flows, prices, strict=True):
        part = net_return(
            [flow], [price], wear_eur_per_dc_kwh, soc, stored_value_eur_kwh
        )
        costs.append(-part.total_eur)
        soc = flow.soc_end_kwh
    return costs


def _is_stored(value: float | None) -> bool:
    return value is not None and math.isfinite(value)


def issued_coverage(planned_battery_kwh: Sequence[float | None]) -> float:
    """Share of steps with a finite issued battery value (1.0 for no steps)."""
    total = len(planned_battery_kwh)
    if total == 0:
        return 1.0
    return sum(1 for v in planned_battery_kwh if _is_stored(v)) / total


def fill_issued_gaps(
    planned_battery_kwh: Sequence[float | None], min_coverage: float | None
) -> tuple[list[float | None], int]:
    """The plan with missing steps filled with hold, and the filled count.

    ``min_coverage=None`` is strict: nothing is filled and a missing step is
    left as is. Otherwise the share of stored steps must reach ``min_coverage``
    or ``ValueError("issued_coverage_below_min:<stored>/<total>")`` is raised.
    """
    plan = list(planned_battery_kwh)
    if min_coverage is None:
        return plan, 0
    total = len(plan)
    stored = sum(1 for v in plan if _is_stored(v))
    if total and stored / total < min_coverage:
        raise ValueError(f"{REASON_ISSUED_COVERAGE_BELOW_MIN}:{stored}/{total}")
    return [v if _is_stored(v) else 0.0 for v in plan], total - stored


def replay_issued(
    planned_battery_kwh: Sequence[float | None],
    actuals: Sequence[StepActual],
    battery: BatterySpec,
    soc_start_kwh: float,
    step_h: float = 0.25,
    *,
    min_coverage: float | None = None,
) -> list[StepFlow]:
    """Execute the issued battery plan perfectly on the actual load and PV.

    ``planned_battery_kwh`` is battery AC energy per step (the LP's
    ``charge_ac_kwh`` / ``discharge_ac_kwh``, not the DC measured side),
    charge positive. The
    grid takes the balance; the plan is cut only by the battery's own power and
    SoC limits. Raises ``ValueError`` when a step has no issued plan. With
    ``min_coverage`` set, missing steps are held (0 kWh) when the stored share
    reaches it, else ``issued_coverage_below_min:<stored>/<total>`` is raised.
    """
    if len(planned_battery_kwh) != len(actuals):
        raise ValueError("plan and actuals must have the same number of steps")
    planned_battery_kwh, _ = fill_issued_gaps(planned_battery_kwh, min_coverage)
    band = battery.bands[0]
    lo = battery.capacity_kwh * battery.min_soc_frac
    hi = battery.capacity_kwh * battery.max_soc_frac
    soc = min(max(soc_start_kwh, lo), hi)
    flows: list[StepFlow] = []
    for planned, a in zip(planned_battery_kwh, actuals, strict=True):
        if planned is None or not math.isfinite(planned):
            raise ValueError(REASON_NO_ISSUED_PLAN)
        if planned >= 0:
            ac = min(planned, battery.max_charge_kw * step_h)
            dc = min(ac * band.eta_charge, hi - soc)
            ac = dc / band.eta_charge
            soc_next = soc + dc
            battery_ac = ac
        else:
            ac = min(-planned, battery.max_discharge_kw * step_h)
            dc = min(ac / band.eta_discharge, soc - lo)
            ac = dc * band.eta_discharge
            soc_next = soc - dc
            battery_ac = -ac
        net = a.load_kwh - a.pv_kwh + battery_ac
        flows.append(
            StepFlow(
                start=a.start,
                dt_h=step_h,
                load_kwh=a.load_kwh,
                pv_kwh=a.pv_kwh,
                grid_import_kwh=max(0.0, net),
                grid_export_kwh=max(0.0, -net),
                throughput_dc_kwh=abs(soc_next - soc),
                soc_end_kwh=soc_next,
                discharge_dc_kwh=max(soc - soc_next, 0.0),
            )
        )
        soc = soc_next
    return flows


def issued_plan_from_evidence(
    plans_section: Mapping[str, Any] | None,
    starts: Sequence[datetime],
    tz: tzinfo,
    *,
    min_coverage: float | None = None,
) -> list[float | None]:
    """The issued battery kWh per step from a stored ``plans`` day section.

    A quarter without a stored, computed plan is ``None``. With ``min_coverage``
    set those quarters become hold (0.0) when enough are stored, else
    ``ValueError("issued_coverage_below_min:<stored>/<total>")``.
    """
    quarters = (plans_section or {}).get("quarters")
    if not isinstance(quarters, Mapping):
        quarters = {}
    out: list[float | None] = []
    for start in starts:
        entry = quarters.get(start.astimezone(tz).strftime("%H:%M"))
        cell = entry.get("planned_battery_kwh") if isinstance(entry, Mapping) else None
        value = cell.get("value") if isinstance(cell, Mapping) else None
        ok = isinstance(value, int | float) and not isinstance(value, bool)
        out.append(float(value) if ok and math.isfinite(value) else None)
    return fill_issued_gaps(out, min_coverage)[0]


@dataclass(frozen=True)
class LadderInput:
    """Step cost totals and per-step costs; ``None`` marks a failed step."""

    costs: Mapping[str, Sequence[float] | None]
    labels: Sequence[str]
    failures: Mapping[str, str] | None = None
    #: gap-tolerant issued replay only; ``None`` keeps the record unchanged
    issued_filled_quarters: int | None = None
    issued_coverage: float | None = None


def _num(value: float | None, reason: str) -> dict[str, Any]:
    if value is None or not math.isfinite(value):
        return not_computed(reason)
    return {"value": round(value, _DECIMALS), "label": LABEL_MODEL}


def build_regret_record(ladder: LadderInput) -> dict[str, Any]:
    """The ``regret`` section of a day from the per-step costs of every rung."""
    failures = dict(ladder.failures or {})
    totals: dict[str, float | None] = {}
    for step in STEPS:
        series = ladder.costs.get(step)
        if series is None or len(series) != len(ladder.labels):
            totals[step] = None
            failures.setdefault(step, "not_computed")
        else:
            totals[step] = round(math.fsum(series), _DECIMALS)

    def diff(minuend: str, subtrahend: str) -> float | None:
        a, b = totals[minuend], totals[subtrahend]
        return None if a is None or b is None else round(a - b, _DECIMALS)

    def failed_reason(*steps: str) -> str:
        first = next(s for s in steps if totals[s] is None)
        return _step_reason(first)

    components: dict[str, dict[str, Any]] = {}
    for name, (hi, lo) in COMPONENTS.items():
        reason = failed_reason(hi, lo) if None in (totals[hi], totals[lo]) else ""
        components[name] = _num(diff(hi, lo), reason)
    regret_reason = (
        failed_reason(STEP_REALISED, STEP_UNCONSTRAINED)
        if None in (totals[STEP_REALISED], totals[STEP_UNCONSTRAINED])
        else ""
    )
    all_ok = all(t is not None for t in totals.values())
    split_ok = all_ok
    first_failed = next((s for s in STEPS if totals[s] is None), None)
    sum_value = (
        round(math.fsum(c["value"] for c in components.values()), _DECIMALS)
        if split_ok
        else None
    )
    quarters: dict[str, dict[str, Any]] = {}
    if split_ok:
        for i, label in enumerate(ladder.labels):
            row: dict[str, Any] = {}
            for name, (hi, lo) in COMPONENTS.items():
                row[name] = round(ladder.costs[hi][i] - ladder.costs[lo][i], _DECIMALS)  # type: ignore[index]
            quarters[label] = row
    record: dict[str, Any] = {
        "steps": {s: _num(totals[s], failures.get(s, "not_computed")) for s in STEPS},
        "regret_eur": _num(diff(STEP_REALISED, STEP_UNCONSTRAINED), regret_reason),
        "components": components,
        "sum_eur": _num(sum_value, _step_reason(first_failed or "")),
        "split": SPLIT_COMPUTED if split_ok else SPLIT_UNAVAILABLE,
        "failed_step": None if split_ok else first_failed,
        "failure_reasons": {
            s: failures[s] for s in STEPS if totals[s] is None and s in failures
        },
        "quarters": quarters,
        "quarters_note": "diagnostic only; the day value is the KPI",
        "steps_count": len(ladder.labels),
    }
    if ladder.issued_filled_quarters is not None:
        record["issued_filled_quarters"] = ladder.issued_filled_quarters
    if ladder.issued_coverage is not None:
        record["issued_coverage"] = round(ladder.issued_coverage, _DECIMALS)
    return record


def ladder_from_flows(
    run_flows: Sequence[StepFlow],
    actuals: Sequence[StepActual],
    soc_start_kwh: float,
    wear_eur_per_dc_kwh: float,
    stored_value_eur_kwh: float,
    tz: tzinfo,
    *,
    issued_flows: Sequence[StepFlow] | None,
    constrained_flows: Sequence[StepFlow] | None,
    unconstrained_flows: Sequence[StepFlow] | None,
    failures: Mapping[str, str] | None = None,
    issued_filled_quarters: int | None = None,
    issued_coverage: float | None = None,
) -> dict[str, Any]:
    """The ``regret`` record from the flows of the four rungs (``None``: failed).

    One accounting for every rung: the same prices, the same resolved wear and
    the same stored-energy value.
    """
    prices = [(a.import_price, a.export_price) for a in actuals]
    rungs = {
        STEP_REALISED: run_flows,
        STEP_ISSUED: issued_flows,
        STEP_CONSTRAINED: constrained_flows,
        STEP_UNCONSTRAINED: unconstrained_flows,
    }
    costs: dict[str, Sequence[float] | None] = {}
    failed = dict(failures or {})
    for step, flows in rungs.items():
        if flows is None or len(flows) != len(actuals):
            costs[step] = None
            failed.setdefault(step, "no_flows")
            continue
        try:
            costs[step] = step_costs(
                flows,
                prices,
                wear_eur_per_dc_kwh,
                soc_start_kwh,
                stored_value_eur_kwh,
            )
        except Exception as err:
            costs[step] = None
            failed.setdefault(step, type(err).__name__)
    labels = [a.start.astimezone(tz).strftime("%H:%M") for a in actuals]
    return build_regret_record(
        LadderInput(
            costs,
            labels,
            failed,
            issued_filled_quarters=issued_filled_quarters,
            issued_coverage=issued_coverage,
        )
    )


def unavailable_record(reason: str, steps: int | None = None) -> dict[str, Any]:
    """A record whose split is ``unavailable`` for one ``reason``."""
    return build_regret_record(
        LadderInput(
            costs=dict.fromkeys(STEPS),
            labels=(),
            failures=dict.fromkeys(STEPS, reason),
        )
    ) | {"steps_count": steps}
