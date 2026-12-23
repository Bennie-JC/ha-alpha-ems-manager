"""Diagnostics block for the EV shadow joint solve.

Pure and flat: numbers and closed enum strings only, no entity ids, secrets or
location data. The block is read-only and never feeds an actuator.
"""

from __future__ import annotations

from typing import Any

from .shadow_joint import STATUS_FAILED, STATUS_OK, STATUS_SKIPPED

REASON_NOT_RUN = "not_run"


def _num(value: Any) -> float | None:
    return round(float(value), 4) if isinstance(value, (int, float)) else None


def shadow_joint_block(result: Any) -> dict[str, Any]:
    """Render a ``ShadowJointResult`` (or ``None``: enabled but not run yet)."""
    if result is None:
        return {"status": STATUS_SKIPPED, "reason": REASON_NOT_RUN}
    status = getattr(result, "status", None)
    reason = getattr(result, "reason", None)
    if status == STATUS_OK:
        steps = getattr(result, "dead_band_steps", None)
        return {
            "status": STATUS_OK,
            "shadow_net_cost_eur": _num(result.net_cost_eur),
            "ev_kwh": _num(result.ev_kwh),
            "boiler_kwh": _num(result.boiler_kwh),
            "battery_charge_kwh": _num(result.battery_charge_kwh),
            "battery_discharge_kwh": _num(result.battery_discharge_kwh),
            "export_kwh": _num(result.export_kwh),
            "dead_band_count": (
                len(steps)
                if isinstance(steps, (list, tuple, set, frozenset))
                else steps
                if isinstance(steps, int) and not isinstance(steps, bool)
                else None
            ),
            "need_source": getattr(result, "need_source", None),
            "import_limit_kw": _num(getattr(result, "import_limit_kw", None)),
            "import_limit_source": getattr(result, "import_limit_source", None),
        }
    if status == STATUS_SKIPPED:
        return {"status": STATUS_SKIPPED, "reason": reason}
    if status == STATUS_FAILED:
        return {"status": STATUS_FAILED, "reason": reason}
    return {"status": STATUS_FAILED, "reason": "unknown_status"}
