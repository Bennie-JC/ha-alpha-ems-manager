"""Diagnostics block for the EV shadow joint solve.

Pure and flat: numbers and closed enum strings only, no entity ids, secrets or
location data. The block is read-only and never feeds an actuator.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .ev_metrics import ACTUAL_JOINT_NOT_RUN, ACTUAL_REASONS, COST_BASES
from .shadow_joint import STATUS_FAILED, STATUS_OK, STATUS_SKIPPED

REASON_NOT_RUN = "not_run"


def _num(value: Any) -> float | None:
    return round(float(value), 4) if isinstance(value, (int, float)) else None


_FIGURES = ("cost_eur", "kwh", "quarters")
_ASSUMPTIONS = (
    "charger_efficiency",
    "wear_eur_per_dc_kwh",
    "stored_energy_value_eur_kwh",
    "reserve_floor_pct",
)
REASON_NOT_COMPUTED = "not_computed"
_KNOWN_REASONS = frozenset({"no_plan", "no_price", REASON_NOT_COMPUTED})


def _per_load(raw: Any) -> dict[str, float | None] | None:
    """Per-load LP cost in EUR (battery, loads, house); ``None`` when absent."""
    if not isinstance(raw, dict) or not raw:
        return None
    return {str(k): _num(v) for k, v in raw.items()}


def _variant(raw: Any) -> dict[str, Any]:
    """``cost_eur``/``kwh``/``quarters`` of one plan; null plus a closed reason."""
    if not isinstance(raw, dict):
        return {**dict.fromkeys(_FIGURES), "unknown_reason": REASON_NOT_COMPUTED}
    out: dict[str, Any] = {k: _num(raw.get(k)) for k in _FIGURES}
    quarters = raw.get("quarters")
    out["quarters"] = (
        quarters
        if isinstance(quarters, int) and not isinstance(quarters, bool)
        else None
    )
    reason = raw.get("unknown_reason")
    if any(v is None for v in out.values()):
        out["unknown_reason"] = (
            reason if reason in _KNOWN_REASONS else REASON_NOT_COMPUTED
        )
    else:
        out["unknown_reason"] = None
    return out


def _actual(raw: Any) -> dict[str, Any]:
    """Actual session charge; null figures carry one reason of the closed list."""
    if not isinstance(raw, dict):
        return {
            **dict.fromkeys(_FIGURES),
            "cost_basis": None,
            "unknown_reason": ACTUAL_JOINT_NOT_RUN,
        }
    out: dict[str, Any] = {k: _num(raw.get(k)) for k in _FIGURES}
    quarters = raw.get("quarters")
    out["quarters"] = (
        quarters
        if isinstance(quarters, int) and not isinstance(quarters, bool)
        else None
    )
    basis = raw.get("cost_basis")
    out["cost_basis"] = (
        basis if out["cost_eur"] is not None and basis in COST_BASES else None
    )
    reason = raw.get("unknown_reason")
    if out["kwh"] is None:
        out["unknown_reason"] = (
            reason if reason in ACTUAL_REASONS else (ACTUAL_JOINT_NOT_RUN)
        )
    else:
        out["unknown_reason"] = None
    return out


def _assumptions(raw: Any) -> dict[str, float | None]:
    raw = raw if isinstance(raw, dict) else {}
    return {k: _num(raw.get(k)) for k in _ASSUMPTIONS}


_NEGATIVE_PRICE_KEYS = (
    "negative_bare_quarters",
    "negative_all_in_quarters",
    "exception_quarters_used",
)


def _negative_price(raw: Any) -> dict[str, int | None]:
    """The three negative-price counters; every key is always present."""
    raw = raw if isinstance(raw, Mapping) else {}
    out: dict[str, int | None] = {}
    for key in _NEGATIVE_PRICE_KEYS:
        v = raw.get(key)
        out[key] = v if isinstance(v, int) and not isinstance(v, bool) else None
    return out


def _flag(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def shadow_joint_block(result: Any) -> dict[str, Any]:
    """Render a ``ShadowJointResult`` (or ``None``: enabled but not run yet)."""
    if result is None:
        return {
            "status": STATUS_SKIPPED,
            "reason": REASON_NOT_RUN,
            "actual": _actual(None),
        }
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
            "battery_to_car_kwh": _num(getattr(result, "battery_to_car_kwh", None)),
            "battery_to_car_quarters": getattr(result, "battery_to_car_quarters", None),
            "need_source": getattr(result, "need_source", None),
            "stop_time_local": getattr(result, "stop_time_local", None),
            "stop_shortfall_kwh": _num(getattr(result, "stop_shortfall_kwh", None)),
            "import_limit_kw": _num(getattr(result, "import_limit_kw", None)),
            "import_limit_source": getattr(result, "import_limit_source", None),
            "import_limit_hint": getattr(result, "import_limit_hint", None),
            "peak_sum_max_kw": _num(getattr(result, "peak_sum_max_kw", None)),
            "quarters_above_limit": getattr(result, "quarters_above_limit", None),
            "phase_limit_binding_quarters": getattr(
                result, "phase_limit_binding_quarters", None
            ),
            "per_load_eur": _per_load(getattr(result, "per_load_eur", None)),
            "penalty_eur": _num(getattr(result, "penalty_eur", None)),
            "surplus_routed_kwh": _num(getattr(result, "surplus_routed_kwh", None)),
            "surplus_export_after_kwh": _num(
                getattr(result, "surplus_export_after_kwh", None)
            ),
            "boiler_ordering_extra_eur": _num(
                getattr(result, "boiler_ordering_extra_eur", None)
            ),
            "boiler_ordering_relaxed": _flag(
                getattr(result, "boiler_ordering_relaxed", None)
            ),
            "negative_price": _negative_price(getattr(result, "negative_price", None)),
            "joint": _variant(getattr(result, "joint", None)),
            "side": _variant(getattr(result, "side", None)),
            "assumptions": _assumptions(getattr(result, "assumptions", None)),
            "actual": _actual(getattr(result, "actual", None)),
        }
    if status == STATUS_SKIPPED:
        block = {"status": STATUS_SKIPPED, "reason": reason, "actual": _actual(None)}
        ev_reason = getattr(result, "ev_reason", None)
        if ev_reason is not None:
            block["ev_reason"] = ev_reason
        return block
    if status == STATUS_FAILED:
        return {"status": STATUS_FAILED, "reason": reason, "actual": _actual(None)}
    return {
        "status": STATUS_FAILED,
        "reason": "unknown_status",
        "actual": _actual(None),
    }
