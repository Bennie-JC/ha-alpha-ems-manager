"""Read-only shadow-exit readiness checklist for the EV diagnostics.

Pure: plain inputs in, a list of ``{name, status, evidence}`` out. It never
switches a stage, never calls a service and never persists anything. ``ok``
appears only together with evidence; a source that is not persisted or not
available reports ``unknown`` with a reason.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

STATUS_OK: Final = "ok"
STATUS_MISSING: Final = "missing"
STATUS_UNKNOWN: Final = "unknown"

CHECK_CHARGER_WRITE_READBACK: Final = "charger_write_readback"
CHECK_PLAN_RESTORE: Final = "plan_restore_after_restart"
CHECK_IMPORT_LIMIT: Final = "import_limit_known"

#: Key of the persisted write state (``EvWriteState.snapshot``) that carries the
#: read-back verdict: set after a live write and by the shadow read test. It is
#: absent until a verdict exists, and the check then reports ``unknown``.
READBACK_KEY: Final = "readback_matches_write"


def _check(name: str, status: str, **evidence: Any) -> dict[str, Any]:
    return {"name": name, "status": status, "evidence": evidence}


def charger_write_readback_check(write_state: Any) -> dict[str, Any]:
    """Whether a persisted charger write was confirmed by a matching read-back."""
    name = CHECK_CHARGER_WRITE_READBACK
    if not isinstance(write_state, Mapping):
        return _check(name, STATUS_UNKNOWN, reason="write_state_unreadable")
    has_write = write_state.get("last_written") is not None
    if READBACK_KEY not in write_state:
        return _check(
            name,
            STATUS_UNKNOWN,
            reason="readback_not_persisted",
            write_recorded=has_write,
        )
    matched = write_state.get(READBACK_KEY)
    if matched is True and has_write:
        return _check(name, STATUS_OK, write_recorded=True, readback_matched=True)
    if matched is None or isinstance(matched, bool):
        return _check(
            name,
            STATUS_MISSING,
            reason="no_write" if not has_write else "no_matching_readback",
            write_recorded=has_write,
        )
    return _check(name, STATUS_UNKNOWN, reason="readback_invalid")


def plan_restore_check(outcome: Any) -> dict[str, Any]:
    """Whether the EV plan was restored after a restart."""
    name = CHECK_PLAN_RESTORE
    if outcome is None:
        return _check(name, STATUS_UNKNOWN, reason="no_restart_measured")
    if not isinstance(outcome, str):
        return _check(name, STATUS_UNKNOWN, reason="outcome_invalid")
    if outcome == "restored":
        return _check(name, STATUS_OK, outcome=outcome)
    if outcome == "empty" or outcome.startswith("rejected"):
        return _check(name, STATUS_MISSING, outcome=outcome)
    return _check(name, STATUS_UNKNOWN, reason="outcome_unrecognised", outcome=outcome)


def import_limit_check(value: Any) -> dict[str, Any]:
    """Whether ``ev_grid_import_limit_kw`` holds a finite positive value."""
    name = CHECK_IMPORT_LIMIT
    if value is None or value == "":
        return _check(name, STATUS_MISSING, reason="option_unset")
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return _check(name, STATUS_UNKNOWN, reason="value_invalid")
    try:
        number = float(value)
    except ValueError:
        return _check(name, STATUS_UNKNOWN, reason="value_invalid")
    if not math.isfinite(number) or number <= 0.0:
        return _check(name, STATUS_UNKNOWN, reason="value_invalid")
    return _check(name, STATUS_OK, import_limit_kw=number)


def build_shadow_exit_checks(
    write_state: Any, plan_restore_outcome: Any, import_limit_kw: Any
) -> list[dict[str, Any]]:
    """The three readiness checks, in a fixed order."""
    return [
        charger_write_readback_check(write_state),
        plan_restore_check(plan_restore_outcome),
        import_limit_check(import_limit_kw),
    ]
