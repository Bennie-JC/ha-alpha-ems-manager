"""Read-only description of the EV shadow-to-live switch-over for diagnostics.

Pure: plain inputs in, one dict out. It never switches a stage, never calls a
service and never persists anything. The order it reports is:

1. every shadow-exit check is ``ok``;
2. the first live cycle reads the charger status before any write;
3. writes carry ``time_to_live``; when the EMS stops, the charger returns to its
   own behaviour after that time (dead-man).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

STATUS_OK: Final = "ok"

SWITCH_OVER_ORDER: Final = (
    "exit_checks_green",
    "charger_status_read_before_first_write",
    "writes_carry_time_to_live",
)


#: Exempt from the write gate: it can only turn green after the first live write.
GATE_EXEMPT: Final = ("charger_write_readback",)


def write_gate_blocker(checks: Sequence[Mapping[str, Any]] | None) -> str | None:
    """Name of the first non-green check that gates the first live write.

    ``charger_write_readback`` is exempt (it needs a live write to turn green).
    An empty or missing checklist blocks as ``checks_unavailable``.
    """
    rows = [c for c in (checks or []) if isinstance(c, Mapping)]
    if not rows:
        return "checks_unavailable"
    for row in rows:
        name = str(row.get("name", "unknown"))
        if name not in GATE_EXEMPT and row.get("status") != STATUS_OK:
            return name
    return None


def build_switch_over(
    stage: Any,
    checks: Sequence[Mapping[str, Any]] | None,
    ttl_minutes: int,
    gate_enabled: bool = False,
) -> dict[str, Any]:
    """The switch-over order and state, naming the first non-green check."""
    rows = [c for c in (checks or []) if isinstance(c, Mapping)]
    blocking = next((c for c in rows if c.get("status") != STATUS_OK), None)
    ready = bool(rows) and blocking is None
    return {
        "order": list(SWITCH_OVER_ORDER),
        "stage": stage if isinstance(stage, str) else None,
        "exit_checks_green": ready,
        "blocking_check": (
            None if blocking is None else str(blocking.get("name", "unknown"))
        ),
        "blocking_status": (
            None if blocking is None else str(blocking.get("status", "unknown"))
        ),
        "ready_for_live": ready,
        "write_gate_enabled": bool(gate_enabled),
        "write_gate_blocker": write_gate_blocker(rows) if gate_enabled else None,
        "dead_man_ttl_min": ttl_minutes,
    }
