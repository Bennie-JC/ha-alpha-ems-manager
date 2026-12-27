"""One effective grid import limit from the connection size and the EV limit.

Pure: no Home Assistant import, no I/O. The result is the smaller of the
operator's ``ev_grid_import_limit_kw`` (used as given) and a limit derived from
``grid_connection_a_per_phase`` (3 phases x A x V x safety margin).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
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
