"""DP versus LP plan comparison, adjusted for the end state of charge.

Two strategies that end with different SoC distort a plain cost comparison,
so the record always carries both end SoCs and the LP objective, and offers
an SoC-adjusted delta at a caller-documented value per kWh. This compares two
plans (the DP uses the legacy efficiency, the LP uses bands); it is never a
bound. The adapter from the legacy ``EconomicPlan`` lives in the bridge.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from ..insight.comparison import Comparison
from ..optimizer.result import PlanResult

if TYPE_CHECKING:
    from ...economic import EconomicPlan

FIRST_ACTION_TOLERANCE_KWH = 0.05


@dataclass(frozen=True)
class PlanSummary:
    grid_import_kwh: tuple[float, ...]
    grid_export_kwh: tuple[float, ...]
    battery_charge_kwh: tuple[float, ...]
    battery_discharge_kwh: tuple[float, ...]
    end_soc_kwh: float
    #: End-of-step energy per step; empty when the source cannot provide it.
    soc_kwh: tuple[float, ...] = ()


@dataclass(frozen=True)
class CommonWindow:
    """Where the DP and the LP plan overlap: offsets into each and the length."""

    dp_offset: int
    lp_offset: int
    n: int


@dataclass(frozen=True)
class ComparisonRecord:
    dp_cost_eur: float
    lp_cost_eur: float
    delta_eur: float
    lp_objective_eur: float
    dp_end_soc_kwh: float
    lp_end_soc_kwh: float
    soc_adjusted_delta_eur: float
    first_action_agrees: bool


def summary_from_plan(plan: PlanResult) -> PlanSummary:
    """Map the per-step grid and battery fields of an LP plan."""
    return PlanSummary(
        grid_import_kwh=tuple(s.import_kwh for s in plan.steps),
        grid_export_kwh=tuple(s.export_kwh for s in plan.steps),
        battery_charge_kwh=tuple(s.charge_ac_kwh for s in plan.steps),
        battery_discharge_kwh=tuple(s.discharge_ac_kwh for s in plan.steps),
        end_soc_kwh=plan.end_soc_kwh,
        soc_kwh=tuple(s.soc_kwh for s in plan.steps),
    )


def summary_from_legacy_plan(plan: EconomicPlan | None) -> PlanSummary | None:
    """Map the legacy DP plan (``economic.desired``) to a summary.

    Units: the battery pair is AC, the energies (``soc_kwh``, ``end_soc_kwh``)
    are DC. ``None`` for a missing, unavailable or empty plan and when the
    interval indices are not consecutive.
    """
    if plan is None or not plan.available or not plan.intervals:
        return None
    ivs = plan.intervals
    soc: list[float] = []
    for i, iv in enumerate(ivs):
        if i + 1 < len(ivs):
            if ivs[i + 1].index != iv.index + 1:
                return None
            soc.append(ivs[i + 1].start_energy_dc_kwh)
        else:
            soc.append(plan.end_energy_dc_kwh)
    return PlanSummary(
        grid_import_kwh=tuple(iv.grid_import_kwh for iv in ivs),
        grid_export_kwh=tuple(iv.grid_export_kwh for iv in ivs),
        battery_charge_kwh=tuple(iv.battery_charge_ac_kwh for iv in ivs),
        battery_discharge_kwh=tuple(iv.battery_discharge_ac_kwh for iv in ivs),
        end_soc_kwh=soc[-1],
        soc_kwh=tuple(soc),
    )


def window_summary(s: PlanSummary, start: int, n: int) -> PlanSummary:
    """Slice ``n`` steps from ``start``; the end SoC is that of the window end."""
    if not s.soc_kwh or start < 0 or n < 1 or start + n > len(s.soc_kwh):
        raise ValueError("window outside the plan or no per-step energy")
    sl = slice(start, start + n)
    return PlanSummary(
        grid_import_kwh=s.grid_import_kwh[sl],
        grid_export_kwh=s.grid_export_kwh[sl],
        battery_charge_kwh=s.battery_charge_kwh[sl],
        battery_discharge_kwh=s.battery_discharge_kwh[sl],
        end_soc_kwh=s.soc_kwh[start + n - 1],
        soc_kwh=s.soc_kwh[sl],
    )


def common_window(
    dp_starts: Sequence[datetime],
    lp_start: datetime,
    dp_len: int,
    lp_len: int,
    step: timedelta,
) -> CommonWindow | str:
    """Align the DP on the LP grid; returns the window or ``'misaligned'``."""
    dp_offset = 0
    while dp_offset < len(dp_starts) and dp_starts[dp_offset] < lp_start:
        dp_offset += 1
    if dp_offset >= len(dp_starts):
        return "misaligned"
    gap = dp_starts[dp_offset] - lp_start
    lp_offset = next((k for k in (0, 1) if gap == k * step), None)
    if lp_offset is None:
        return "misaligned"
    n = min(dp_len - dp_offset, lp_len - lp_offset, len(dp_starts) - dp_offset)
    for j in range(1, n):
        if dp_starts[dp_offset + j] - dp_starts[dp_offset + j - 1] != step:
            n = j
            break
    if n < 1:
        return "misaligned"
    return CommonWindow(dp_offset, lp_offset, n)


def _cost(
    imp: Sequence[float],
    exp: Sequence[float],
    import_price: Sequence[float],
    export_price: Sequence[float],
) -> float:
    return sum(
        ip * i - ep * e
        for ip, ep, i, e in zip(import_price, export_price, imp, exp, strict=True)
    )


def soc_adjustment(
    soc_end_kwh: float, soc_end_reference_kwh: float, soc_value_eur_per_kwh: float
) -> float:
    """Value of ending above (positive) or below the reference energy."""
    return (soc_end_kwh - soc_end_reference_kwh) * soc_value_eur_per_kwh


def compare_plans(
    dp: PlanSummary,
    lp: PlanResult,
    import_price: Sequence[float],
    export_price: Sequence[float],
    soc_value_eur_per_kwh: float,
) -> ComparisonRecord:
    """Compare a DP plan with an LP plan; ``delta = dp_cost - lp_cost``."""
    return compare_summaries(
        dp,
        summary_from_plan(lp),
        import_price,
        export_price,
        soc_value_eur_per_kwh,
        lp.breakdown.total_eur,
    )


def compare_summaries(
    dp: PlanSummary,
    lp_sum: PlanSummary,
    import_price: Sequence[float],
    export_price: Sequence[float],
    soc_value_eur_per_kwh: float,
    lp_objective_eur: float = 0.0,
) -> ComparisonRecord:
    """Compare two summaries of equal length; ``delta = dp_cost - lp_cost``."""
    n = len(lp_sum.grid_import_kwh)
    lengths = {
        "dp grid_import": len(dp.grid_import_kwh),
        "dp grid_export": len(dp.grid_export_kwh),
        "dp battery_charge": len(dp.battery_charge_kwh),
        "dp battery_discharge": len(dp.battery_discharge_kwh),
        "import_price": len(import_price),
        "export_price": len(export_price),
    }
    # Per-step energies are optional: only a non-empty tuple is checked.
    if dp.soc_kwh:
        lengths["dp soc_kwh"] = len(dp.soc_kwh)
    if lp_sum.soc_kwh:
        lengths["lp soc_kwh"] = len(lp_sum.soc_kwh)
    bad = {k: v for k, v in lengths.items() if v != n}
    if bad:
        raise ValueError(
            f"all sequences must have the LP summary length {n}, got {bad}"
        )
    dp_cost = _cost(dp.grid_import_kwh, dp.grid_export_kwh, import_price, export_price)
    lp_cost = _cost(
        lp_sum.grid_import_kwh, lp_sum.grid_export_kwh, import_price, export_price
    )
    delta = dp_cost - lp_cost
    agrees = True
    if n:
        dp_net = dp.battery_charge_kwh[0] - dp.battery_discharge_kwh[0]
        lp_net = lp_sum.battery_charge_kwh[0] - lp_sum.battery_discharge_kwh[0]
        agrees = abs(dp_net - lp_net) <= FIRST_ACTION_TOLERANCE_KWH + 1e-12
    return ComparisonRecord(
        dp_cost_eur=dp_cost,
        lp_cost_eur=lp_cost,
        delta_eur=delta,
        lp_objective_eur=lp_objective_eur,
        dp_end_soc_kwh=dp.end_soc_kwh,
        lp_end_soc_kwh=lp_sum.end_soc_kwh,
        soc_adjusted_delta_eur=delta
        + soc_adjustment(lp_sum.end_soc_kwh, dp.end_soc_kwh, soc_value_eur_per_kwh),
        first_action_agrees=agrees,
    )


def comparison_for_insight(
    record: ComparisonRecord, soc_value_eur_per_kwh: float
) -> Comparison:
    """Express a record as the insight ``Comparison`` (a = DP, b = LP).

    Each net is ``-cost + end_soc * v``; wear is not part of it.
    """
    v = soc_value_eur_per_kwh
    a = -record.dp_cost_eur + record.dp_end_soc_kwh * v
    b = -record.lp_cost_eur + record.lp_end_soc_kwh * v
    return Comparison(
        a_net_eur=a,
        b_net_eur=b,
        delta_eur=a - b,
        a_end_soc_kwh=record.dp_end_soc_kwh,
        b_end_soc_kwh=record.lp_end_soc_kwh,
        soc_price_eur_kwh=v,
        label="shadow-estimate",
    )
