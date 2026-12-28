"""Why the plan may leave energy above the reserve unused overnight (#4511).

Diagnostics only: a pure read of the published plan and of values the planner
already reports. It never touches the executed LP.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any, Final

#: Local hour the night window starts and ends (exclusive) at.
NIGHT_START_HOUR: Final = 22
NIGHT_END_HOUR: Final = 7
#: ``lp_plan_series.battery_kw`` comes from ``plan_to_quarter_rows`` with dwell
#: smoothing on, so it is the smoothed power.
SERIES_BASIS: Final = "post_smoothing"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _night(hour: int) -> bool:
    return hour >= NIGHT_START_HOUR or hour < NIGHT_END_HOUR


def smoothing_delta(
    raw_rows: Sequence[Any], smoothed_rows: Sequence[Any], step_h: float
) -> dict[str, Any]:
    """Sum of absolute raw-versus-smoothed battery differences over the plan."""
    if step_h <= 0 or len(raw_rows) != len(smoothed_rows):
        return {"abs_kwh": None, "abs_kw_sum": None, "changed_quarters": None}
    total = 0.0
    changed = 0
    for raw, smooth in zip(raw_rows, smoothed_rows, strict=True):
        diff = abs(float(raw.battery_kwh) - float(smooth.battery_kwh))
        total += diff
        changed += diff > 1e-9
    return {
        "abs_kwh": round(total, 3),
        "abs_kw_sum": round(total / step_h, 3),
        "changed_quarters": changed,
    }


def unused_above_reserve(
    steps: Sequence[Any],
    anchor: Any,
    step_h: float,
    reserve_kwh: float | None,
    as_local: Callable[[datetime], datetime],
) -> dict[str, Any]:
    """Minimum SoC of the next night window and the energy above reserve it keeps."""
    empty = {"night_min_soc_kwh": None, "unused_above_reserve_kwh_dc": None}
    reserve = _num(reserve_kwh)
    if reserve is None or step_h <= 0:
        return empty
    socs: list[float] = []
    started = False
    for k, step in enumerate(steps):
        # The plan anchor is UTC: the night is a local-time window (DST-safe).
        local = as_local(anchor + timedelta(hours=step_h * k))
        if _night(local.hour):
            started = True
            soc = _num(getattr(step, "soc_kwh", None))
            if soc is not None:
                socs.append(soc)
        elif started:
            break  # only the first (next) night window
    if not socs:
        return empty
    low = min(socs)
    return {
        "night_min_soc_kwh": round(low, 3),
        "unused_above_reserve_kwh_dc": round(max(low - reserve, 0.0), 3),
    }


def build(
    *,
    view: Any,
    raw_rows: Sequence[Any],
    smoothed_rows: Sequence[Any],
    reserve_kwh: float | None,
    hurdle: Mapping[str, Any] | None,
    terminal_basis: Any,
    as_local: Callable[[datetime], datetime],
) -> dict[str, Any]:
    """The ``plan_residual_explain`` block; null fields for missing inputs."""
    hurdle = hurdle if isinstance(hurdle, Mapping) else {}
    inputs = hurdle.get("inputs")
    inputs = inputs if isinstance(inputs, Mapping) else {}
    block: dict[str, Any] = {
        "effective_hurdle_eur_per_kwh": hurdle.get("effective_hurdle_eur_per_kwh"),
        "binding_margin": hurdle.get("binding_margin"),
        "hold_threshold_eur_per_kwh": inputs.get("hold_threshold_eur_per_kwh"),
        "terminal_basis": terminal_basis if isinstance(terminal_basis, str) else None,
        "series_battery_kw_basis": SERIES_BASIS,
        "night_window_local_hours": [NIGHT_START_HOUR, NIGHT_END_HOUR],
        "night_min_soc_kwh": None,
        "unused_above_reserve_kwh_dc": None,
        "smoothing_delta": {
            "abs_kwh": None,
            "abs_kw_sum": None,
            "changed_quarters": None,
        },
    }
    steps = () if view is None else tuple(getattr(view.plan, "steps", ()) or ())
    if view is None or not steps:
        return block
    block.update(
        unused_above_reserve(steps, view.anchor, view.step_h, reserve_kwh, as_local)
    )
    block["smoothing_delta"] = smoothing_delta(raw_rows, smoothed_rows, view.step_h)
    return block
