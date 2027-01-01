"""Pure translation of the planned boiler power into a setpoint intent.

Data only: nothing here sends a command, names a service or an entity. A caller
in the execution layer decides whether and how to write the intent.

The EMS never invents an absolute setpoint: the intent always equals one of the
two values the owner gave (``low_c`` or ``high_c``).

Legionella is out of scope. A high setpoint below 60 C cannot express a
hygiene cycle, so the owner's own boiler regulation keeps its hygiene cycle.

Units: power kW, energy kWh per step, temperature C, time as aware datetimes.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from ...const import BOILER_SETPOINT_MAX_C, BOILER_SETPOINT_MIN_C

#: Synthetic defaults; real values come from the caller's configuration.
DEFAULT_STEP_MINUTES = 15.0
DEFAULT_MIN_BOOST_KWH = 0.1
DEFAULT_HYSTERESIS_KWH = 0.05
DEFAULT_MIN_DWELL_MINUTES = 30.0


@dataclass(frozen=True, slots=True)
class BoilerIntent:
    """Which setpoint the boiler should have from ``since`` on."""

    boost: bool
    setpoint_c: float
    since: datetime


def _number(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")
    return float(value)


def boiler_intent(
    planned_kw: float,
    previous: BoilerIntent | None,
    *,
    now: datetime,
    low_c: float,
    high_c: float,
    step_minutes: float = DEFAULT_STEP_MINUTES,
    min_boost_kwh: float = DEFAULT_MIN_BOOST_KWH,
    hysteresis_kwh: float = DEFAULT_HYSTERESIS_KWH,
    min_dwell_minutes: float = DEFAULT_MIN_DWELL_MINUTES,
    comfort_c: float | None = None,
) -> BoilerIntent:
    """Return the intent for the current quarter.

    The planned energy of the step is compared with ``min_boost_kwh``; once
    boosting, the boost stays until it drops below ``min_boost_kwh -
    hysteresis_kwh``. A change of target is held back while the previous intent
    is younger than ``min_dwell_minutes``; the first call has no dwell.

    ``comfort_c`` (default ``None``: the two-level behaviour above, unchanged)
    adds a middle level with ``low_c <= comfort_c <= high_c``: boost gives
    ``high_c``, no boost gives ``comfort_c``, and ``low_c`` only when the plan
    lets the tank coast (no planned energy in the step). Hysteresis applies to
    the boost decision; dwell applies to every change of level.
    """
    kw = _number("planned_kw", planned_kw)
    low = _number("low_c", low_c)
    high = _number("high_c", high_c)
    step = _number("step_minutes", step_minutes)
    min_boost = _number("min_boost_kwh", min_boost_kwh)
    hyst = _number("hysteresis_kwh", hysteresis_kwh)
    dwell = _number("min_dwell_minutes", min_dwell_minutes)
    if kw < 0.0:
        raise ValueError("planned_kw must not be negative")
    if step <= 0.0 or min_boost < 0.0 or hyst < 0.0 or dwell < 0.0:
        raise ValueError("step, threshold, hysteresis and dwell must be positive")
    if low >= high:
        raise ValueError("low_c must be below high_c")
    if not (
        BOILER_SETPOINT_MIN_C <= low <= BOILER_SETPOINT_MAX_C
        and BOILER_SETPOINT_MIN_C <= high <= BOILER_SETPOINT_MAX_C
    ):
        raise ValueError(
            "setpoints must lie within "
            f"{BOILER_SETPOINT_MIN_C}..{BOILER_SETPOINT_MAX_C} C"
        )

    comfort = None if comfort_c is None else _number("comfort_c", comfort_c)
    if comfort is not None and not (
        low <= comfort <= high
        and BOILER_SETPOINT_MIN_C <= comfort <= BOILER_SETPOINT_MAX_C
    ):
        raise ValueError("comfort_c must lie between low_c and high_c")

    energy = kw * step / 60.0
    if previous is not None and previous.boost:
        boost = energy >= min_boost - hyst
    else:
        boost = energy >= min_boost
    if comfort is None:
        level = high if boost else low
    elif boost:
        level = high
    else:
        level = low if energy <= 0.0 else comfort
    target = BoilerIntent(boost, level, now)

    if previous is None:
        return target
    if comfort is None:
        unchanged = boost == previous.boost
    else:
        unchanged = level == previous.setpoint_c
    if unchanged:
        return previous
    if now - previous.since < timedelta(minutes=dwell):
        return previous
    return target
