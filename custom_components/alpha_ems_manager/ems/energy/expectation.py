"""Central energy expectation (today, tomorrow, horizon) built from the LP plan.

Pure: no Home Assistant imports. Every part comes from ``LoadFlow`` so that
``base + components + residual == total`` holds per quarter; the largest
deviation is exposed as ``max_deviation_kwh``.

Plan step ``i`` covers the quarter starting at ``plan_start + i * 15 min``
(default: the quarter that contains ``now``). Days are split on local dates, so
DST days hold 92 or 100 quarters, never an assumed 96. Devices absent from
``PlanResult.loads`` are omitted from ``components``, not reported as zero.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo

from ..optimizer.result import PlanResult
from .load_flow import LoadFlow, assert_sums, separate

QUARTER = timedelta(minutes=15)
QUARTER_H = 0.25

# Plan load key -> component name; anything else is reported as "other".
_CATEGORY = {
    "ev": "ev",
    "airco": "airco",
    "heat_pump": "airco",
    "heatpump": "airco",
    "hvac": "airco",
    "cooling": "airco",
    "boiler": "boiler",
    "dhw": "boiler",
    # ``BoilerBufferLoad.name``: the planned boiler load key (#3508).
    "boiler_buffer": "boiler",
}


def _category(key: str) -> str:
    low = key.lower()
    if low.startswith("airco_") and low[6:].isdigit():
        return "airco"
    return _CATEGORY.get(low, "other")


def modelled_price_mask(flags: Sequence[bool] | None, n: int) -> tuple[bool, ...]:
    """Per plan step: True when its price is only modelled, not published.

    The one definition of the rule: step ``i`` is modelled when ``flags[i]`` is
    true; steps beyond ``flags`` are not modelled, and absent flags mean no step
    is modelled.
    """
    if not flags:
        return (False,) * n
    return tuple(bool(flags[i]) if i < len(flags) else False for i in range(n))


@dataclass(frozen=True)
class DayExpectation:
    """One local day (kWh unless noted). Series are per quarter of that day."""

    day: date
    quarters: int
    flow: LoadFlow
    total_kwh: float
    base_kwh: float
    components_kwh: dict[str, float]
    pv_kwh: float
    import_kwh: float
    export_kwh: float
    net_import_kwh: float
    cost_eur: float | None
    #: Quarters of this day whose price is modelled; their boiler energy is
    #: left out of ``components_kwh["boiler"]`` and the totals.
    modelled_quarters: int = 0
    boiler_kwh_excluded_modelled: float = 0.0


@dataclass(frozen=True)
class EnergyExpectation:
    today: DayExpectation | None
    tomorrow: DayExpectation | None
    horizon: tuple[DayExpectation, ...]  # days after tomorrow
    actual_so_far_kwh: float
    # Plan energy still to come today (the plan runs from now, so its total is
    # already the remainder); ``actual_so_far_kwh`` is informational only.
    remaining_kwh: float
    max_deviation_kwh: float


def _sum(values: Sequence[float | None]) -> float:
    return float(sum(v for v in values if v is not None))


def _day(
    day: date,
    idx: list[int],
    plan: PlanResult,
    base: Sequence[float | None],
    comps: dict[str, list[float]],
    price: tuple[Sequence[float], Sequence[float]] | None,
    modelled: Sequence[bool] = (),
    boiler_raw: Sequence[float] = (),
) -> tuple[DayExpectation, float]:
    day_comps = {k: [v[i] for i in idx] for k, v in comps.items()}
    modelled_idx = [i for i in idx if i < len(modelled) and modelled[i]]
    excluded = sum(boiler_raw[i] for i in modelled_idx) if boiler_raw else 0.0
    total: list[float | None] = []
    for n, i in enumerate(idx):
        b = base[i]
        total.append(None if b is None else b + sum(v[n] for v in day_comps.values()))
    flow = separate(total, day_comps)
    deviation = assert_sums(flow)
    steps = [plan.steps[i] for i in idx]
    imp = sum(s.import_kwh for s in steps)
    exp = sum(s.export_kwh for s in steps)
    cost = None
    if price is not None:
        cost = sum(
            plan.steps[i].import_kwh * price[0][i]
            - plan.steps[i].export_kwh * price[1][i]
            for i in idx
        )
    return (
        DayExpectation(
            day=day,
            quarters=len(idx),
            flow=flow,
            total_kwh=_sum(flow.total),
            base_kwh=_sum(flow.base),
            components_kwh={k: _sum(v) for k, v in flow.components.items()},
            pv_kwh=sum(s.pv_used_kwh for s in steps),
            import_kwh=imp,
            export_kwh=exp,
            net_import_kwh=imp - exp,
            cost_eur=cost,
            modelled_quarters=len(modelled_idx),
            boiler_kwh_excluded_modelled=excluded,
        ),
        deviation,
    )


def build_expectation(
    plan: PlanResult,
    base_series: Sequence[float | None],
    actual_so_far: float,
    now: datetime,
    tz: tzinfo,
    *,
    plan_start: datetime | None = None,
    import_price: Sequence[float] | None = None,
    export_price: Sequence[float] | None = None,
    modelled_price: Sequence[bool] | None = None,
) -> EnergyExpectation:
    """Build the expectation; ``base_series`` is kWh per quarter, one per plan step.

    Plan loads are kW per step and become kWh with the 15-minute step. Cost is
    a plain sum of import*price - export*price and is only given when both price
    series (EUR/kWh per step) are passed. Raises ValueError on length mismatch.

    ``remaining_kwh`` is today's plan energy still to come: the plan starts at
    ``now``, so ``today.total_kwh`` is already the remainder and no measured
    amount is subtracted. ``actual_so_far_kwh`` (measured today, clamped to
    >= 0) is carried alongside for display; today's full total is
    ``actual_so_far_kwh + remaining_kwh``.

    ``modelled_price`` flags the steps whose price is only modelled (see
    :func:`modelled_price_mask`). Their boiler energy is set to 0 before the day
    sums, so the boiler component, the totals and the base stay consistent and
    drop by ``boiler_kwh_excluded_modelled``. Cost, import and export are the
    plan's grid figures and are not changed.
    """
    n = len(plan.steps)
    if len(base_series) < n:
        raise ValueError("base_series is shorter than the plan")
    if (import_price is None) != (export_price is None):
        raise ValueError("pass both import_price and export_price, or neither")
    price = None
    if import_price is not None and export_price is not None:
        if len(import_price) < n or len(export_price) < n:
            raise ValueError("price series are shorter than the plan")
        price = (import_price, export_price)
    comps: dict[str, list[float]] = {}
    for key, series in plan.loads.items():
        if len(series) < n:
            raise ValueError(f"plan load {key!r} is shorter than the plan")
        kwh = [float(series[i]) * QUARTER_H for i in range(n)]
        cat = _category(key)
        if cat in comps:
            comps[cat] = [a + b for a, b in zip(comps[cat], kwh, strict=True)]
        else:
            comps[cat] = kwh

    mask = modelled_price_mask(modelled_price, n)
    boiler_raw = [0.0] * n
    if any(mask) and "boiler" in comps:
        boiler_raw = list(comps["boiler"])
        comps["boiler"] = [
            0.0 if m else v for v, m in zip(boiler_raw, mask, strict=True)
        ]
    else:
        mask = (False,) * n

    start = plan_start
    if start is None:
        start = now.replace(
            minute=now.minute - now.minute % 15, second=0, microsecond=0
        )
    # Step in UTC: aware-datetime arithmetic is wall-clock and skips DST jumps.
    start_utc = start.astimezone(UTC)
    by_day: dict[date, list[int]] = {}
    for i in range(n):
        local = (start_utc + i * QUARTER).astimezone(tz)
        by_day.setdefault(local.date(), []).append(i)

    today = now.astimezone(tz).date()
    days: dict[date, DayExpectation] = {}
    worst = 0.0
    for d, idx in sorted(by_day.items()):
        exp, dev = _day(d, idx, plan, base_series, comps, price, mask, boiler_raw)
        days[d] = exp
        worst = max(worst, dev)
    t_exp = days.get(today)
    tomorrow = today + timedelta(days=1)
    actual = max(0.0, float(actual_so_far))
    return EnergyExpectation(
        today=t_exp,
        tomorrow=days.get(tomorrow),
        horizon=tuple(e for d, e in days.items() if d > tomorrow),
        actual_so_far_kwh=actual,
        remaining_kwh=0.0 if t_exp is None else max(0.0, t_exp.total_kwh),
        max_deviation_kwh=worst,
    )
