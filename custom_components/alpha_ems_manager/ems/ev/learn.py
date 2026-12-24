"""Learn grid kWh per SoC point from completed EV sessions. Pure, never raises.

A session counts only when its energy window matches its SoC window: both SoC
values exist, the run starts near plug-in and ends near unplug, no other
session shares the plug-in and the SoC gain is large enough. The value is the
median of the newest valid sessions, kept only inside a sane range around the
configured model (``battery_kwh / 100 / efficiency``).
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable
from statistics import median
from typing import Any

from . import const as c
from .sessions import ChargeSession


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def model_kwh_per_pct(battery_kwh: Any, efficiency: Any) -> float | None:
    """Configured grid kWh per SoC point, or ``None`` when not usable."""
    cap, eff = _num(battery_kwh), _num(efficiency)
    if cap is None or eff is None or cap <= 0.0 or not 0.0 < eff <= 1.0:
        return None
    return cap / 100.0 / eff


def _minutes(a: Any, b: Any) -> float:
    return abs((a - b).total_seconds()) / 60.0


def session_kwh_per_pct(
    session: ChargeSession, plug_in_counts: Counter[Any]
) -> float | None:
    """Grid kWh per SoC point of one session, or ``None`` when not valid."""
    plug_in, unplug = session.plug_in, session.unplug
    soc_in, soc_out = _num(session.soc_plug_in), _num(session.soc_unplug)
    kwh = _num(session.kwh)
    if (
        plug_in is None
        or unplug is None
        or session.run_end is None
        or soc_in is None
        or soc_out is None
        or kwh is None
        or kwh <= 0.0
        or plug_in_counts[plug_in] != 1
    ):
        return None
    tol = c.LEARN_WINDOW_TOLERANCE_MIN
    try:
        if (
            _minutes(session.start, plug_in) > tol
            or _minutes(session.run_end, unplug) > tol
        ):
            return None
    except TypeError:
        return None
    gain = soc_out - soc_in
    if gain < c.LEARN_MIN_GAIN_PCT:
        return None
    return kwh / gain


def learned_kwh_per_pct(
    sessions: Iterable[ChargeSession] | None,
    battery_kwh: Any,
    efficiency: Any,
) -> float | None:
    """Median grid kWh per SoC point of the newest valid sessions, else ``None``.

    ``None`` means: use the configured model (fewer than ``LEARN_MIN_SESSIONS``
    valid sessions, no usable model value, or a median outside the range).
    """
    try:
        items = list(sessions or [])
        counts: Counter[Any] = Counter(
            s.plug_in for s in items if s.plug_in is not None
        )
        valid = [
            (s.start, v)
            for s in items
            if (v := session_kwh_per_pct(s, counts)) is not None
        ]
        if len(valid) < c.LEARN_MIN_SESSIONS:
            return None
        valid.sort(key=lambda item: item[0], reverse=True)
        value = median(v for _, v in valid[: c.LEARN_WINDOW])
        model = model_kwh_per_pct(battery_kwh, efficiency)
        if model is None or not (
            c.LEARN_RANGE_LOW * model <= value <= c.LEARN_RANGE_HIGH * model
        ):
            return None
        return value
    except Exception:
        return None
