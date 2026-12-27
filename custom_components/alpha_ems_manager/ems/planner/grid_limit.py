"""One effective grid import limit from the connection size and the EV limit.

Pure: no Home Assistant import, no I/O. The result is the smaller of the
operator's ``ev_grid_import_limit_kw`` (used as given) and a limit derived from
``grid_connection_a_per_phase`` (3 phases x A x V x safety margin).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from ...const import CONF_GRID_CONNECTION_A_PER_PHASE
from .ev_inputs import import_limit_kw

#: Conservative share of the fuse rating that may be drawn from the grid.
GRID_IMPORT_SAFETY_MARGIN = 0.9
_PHASES = 3


def _connection_limit_kw(amps: Any, voltage_v: float) -> float | None:
    """Limit in kW from amps per phase; ``None`` for unset or invalid amps."""
    if amps is None or isinstance(amps, bool):
        return None
    try:
        value = float(amps)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return value * voltage_v * _PHASES * GRID_IMPORT_SAFETY_MARGIN / 1000.0


def effective_import_limit_kw(
    options: Mapping[str, Any], voltage_v: float
) -> float | None:
    """The smaller usable limit in kW, or ``None`` when neither is usable."""
    limits = [
        limit
        for limit in (
            import_limit_kw(options),
            _connection_limit_kw(
                options.get(CONF_GRID_CONNECTION_A_PER_PHASE), voltage_v
            ),
        )
        if limit is not None
    ]
    return min(limits) if limits else None


def phase_charge_limit(
    phase_limit_kw: float,
    phase_import_kw: Sequence[float | None],
    battery_charge_kw: float,
) -> tuple[float, int] | None:
    """The tightest per-phase charge allowance as ``(kw, phase number 1-3)``.

    The battery is assumed to charge evenly over the three phases, so each phase
    carries ``battery_charge_kw / 3`` of its reading. Per readable phase the
    non-battery import is ``max(0, reading - charge / 3)`` (export and negative
    readings count as zero import) and the allowance is ``3 x (limit - that)``,
    floored at zero. Unreadable (``None``) phases are skipped; ``None`` when no
    phase is readable or the limit is unusable.
    """
    if not math.isfinite(phase_limit_kw) or phase_limit_kw <= 0:
        return None
    share = max(0.0, battery_charge_kw) / _PHASES
    best: tuple[float, int] | None = None
    for number, reading in enumerate(phase_import_kw, start=1):
        if reading is None or not math.isfinite(reading):
            continue
        non_battery = max(0.0, reading - share)
        allowance = max(0.0, _PHASES * (phase_limit_kw - non_battery))
        if best is None or allowance < best[0]:
            best = (allowance, number)
    return best


def phase_charge_limit_kw(
    phase_limit_kw: float,
    phase_import_kw: Sequence[float | None],
    battery_charge_kw: float,
) -> float | None:
    """The tightest per-phase charge allowance in kW, or ``None``."""
    found = phase_charge_limit(phase_limit_kw, phase_import_kw, battery_charge_kw)
    return None if found is None else found[0]


def phase_limit_kw(amps: Any, voltage_v: float) -> float | None:
    """Per-phase limit in kW (A x V x safety margin); ``None`` when unusable."""
    single = _connection_limit_kw(amps, voltage_v)
    return None if single is None else single / _PHASES
