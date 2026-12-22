"""Outcome of the EV shadow joint solve (battery, boiler, EV, export).

Pure data and arithmetic: nothing here reads Home Assistant or calls a service.
The shadow solve is a second problem beside the executed LP; its result is kept
in memory on ``ShadowRunner.shadow_joint`` and never reaches an actuator.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

STATUS_OK = "ok"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"

REASON_RECOGNITION_NOT_OK = "recognition_not_ok"
REASON_EXTENDED_DISPATCH_OPEN = "extended_dispatch_open"
REASON_NO_EV_SPEC = "no_ev_spec"


@dataclass(frozen=True)
class ShadowJointResult:
    """One shadow joint outcome. Values are ``None`` unless ``status == "ok"``.

    ``dead_band_steps`` and ``need_source`` stay ``None`` here; later steps fill
    them.
    """

    status: str
    reason: str | None = None
    net_cost_eur: float | None = None
    ev_kwh: float | None = None
    boiler_kwh: float | None = None
    battery_charge_kwh: float | None = None
    battery_discharge_kwh: float | None = None
    export_kwh: float | None = None
    dead_band_steps: Any = None
    need_source: str | None = None


def skipped(reason: str) -> ShadowJointResult:
    return ShadowJointResult(STATUS_SKIPPED, reason)


def failed(exc: BaseException) -> ShadowJointResult:
    return ShadowJointResult(STATUS_FAILED, type(exc).__name__)


def _load_kwh(plan: Any, kind: str, step_h: float) -> float:
    return float(
        sum(
            sum(i.kw) * step_h
            for i in plan.intents.values()
            if getattr(i, "kind", None) == kind
        )
    )


def from_plan(plan: Any, step_h: float) -> ShadowJointResult:
    """Summarise a solved joint ``PlanResult``."""
    b = plan.breakdown
    return ShadowJointResult(
        STATUS_OK,
        None,
        net_cost_eur=float(b.import_eur + b.export_eur),
        ev_kwh=_load_kwh(plan, "ev", step_h),
        boiler_kwh=_load_kwh(plan, "boiler", step_h),
        battery_charge_kwh=float(sum(s.charge_ac_kwh for s in plan.steps)),
        battery_discharge_kwh=float(sum(s.discharge_ac_kwh for s in plan.steps)),
        export_kwh=float(sum(s.export_kwh for s in plan.steps)),
    )
