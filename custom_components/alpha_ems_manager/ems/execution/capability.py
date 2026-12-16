"""Pure description of what the AlphaESS control path can do per quarter.

No Home Assistant import, no I/O, no clock. Every figure is read from
``const.py`` (the control constants) or from ``PlanLimits.from_specs``; this
module holds no limit of its own.

External and unverified: the cutoff resolution (``0.392`` vs ``0.4`` percent
per bit) and the write order differ per inverter model. They are carried as
fields to be read, not as claims about a particular device.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ...const import (
    CONTROL_CUTOFF_MAX_PERCENT,
    CONTROL_CUTOFF_MIN_PERCENT,
    CONTROL_CUTOFF_PERCENT_PER_BIT,
    CONTROL_DURATION_STEP_MINUTES,
    CONTROL_MAX_POWER_KW,
    CONTROL_MIN_POWER_KW,
    CONTROL_POWER_STEP_KW,
    CONTROL_TICK_ENERGY_HORIZON_SECONDS,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_INTENT_PV_ONLY_CHARGE,
    MIN_CONTROLLABLE_QUARTER_KWH,
    MIN_EXECUTABLE_QUARTER_KWH,
    QUARTER_SECONDS,
)
from ..assets.battery import BatterySpec
from ..assets.pv import InverterSpec
from .executability import PlanLimits

#: Row kinds the control path can execute.
EXECUTABLE_ROW_KINDS: tuple[str, ...] = (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
#: Added to the row kinds only while the extended-dispatch gate is open.
GATED_ROW_KINDS: tuple[str, ...] = (EXECUTION_INTENT_PV_ONLY_CHARGE,)
#: Actions that cannot be commanded at all.
UNCOMMANDABLE_ACTIONS: tuple[str, ...] = ("self_consume", "curtail", "target_soc")

# Guards against float noise when a value sits exactly on the step grid.
_EPS = 1e-9


@dataclass(frozen=True)
class ActuatorCapability:
    """Per-quarter limits of the control path, plus the plan limits it implies."""

    power_step_kw: float
    min_command_kw: float
    max_power_kw: float
    min_executable_quarter_kwh: float
    min_controllable_quarter_kwh: float
    duration_step_minutes: int
    cutoff_min_percent: float
    cutoff_max_percent: float
    cutoff_percent_per_bit: float
    tick_seconds: int
    horizon_seconds: float
    executable_row_kinds: tuple[str, ...]
    uncommandable_actions: tuple[str, ...]
    max_charge_kw: float
    max_discharge_kw: float
    soc_min_kwh: float
    soc_max_kwh: float
    max_ac_kw: float
    max_export_kw: float | None

    @classmethod
    def from_specs(
        cls,
        battery: BatterySpec,
        inverter: InverterSpec,
        max_export_kw: float | None,
        extended_dispatch_open: bool = False,
        pv_switch_open: bool = False,
    ) -> ActuatorCapability:
        limits = PlanLimits.from_specs(battery, inverter, max_export_kw)
        return cls(
            power_step_kw=CONTROL_POWER_STEP_KW,
            min_command_kw=CONTROL_MIN_POWER_KW,
            max_power_kw=CONTROL_MAX_POWER_KW,
            min_executable_quarter_kwh=MIN_EXECUTABLE_QUARTER_KWH,
            min_controllable_quarter_kwh=MIN_CONTROLLABLE_QUARTER_KWH,
            duration_step_minutes=CONTROL_DURATION_STEP_MINUTES,
            cutoff_min_percent=CONTROL_CUTOFF_MIN_PERCENT,
            cutoff_max_percent=CONTROL_CUTOFF_MAX_PERCENT,
            cutoff_percent_per_bit=CONTROL_CUTOFF_PERCENT_PER_BIT,
            tick_seconds=QUARTER_SECONDS,
            horizon_seconds=CONTROL_TICK_ENERGY_HORIZON_SECONDS,
            executable_row_kinds=EXECUTABLE_ROW_KINDS
            + (GATED_ROW_KINDS if extended_dispatch_open else ()),
            # Curtail (a PV-switch-off marker) follows the PV-switch flag only.
            uncommandable_actions=tuple(
                a
                for a in UNCOMMANDABLE_ACTIONS
                if not (pv_switch_open and a == "curtail")
            ),
            max_charge_kw=limits.max_charge_kw,
            max_discharge_kw=limits.max_discharge_kw,
            soc_min_kwh=limits.soc_min_kwh,
            soc_max_kwh=limits.soc_max_kwh,
            max_ac_kw=limits.max_ac_kw,
            max_export_kw=limits.max_export_kw,
        )

    def plan_limits(self) -> PlanLimits:
        """The ``PlanLimits`` these specs produced (no EV, boiler or airco)."""
        return PlanLimits(
            max_charge_kw=self.max_charge_kw,
            max_discharge_kw=self.max_discharge_kw,
            soc_min_kwh=self.soc_min_kwh,
            soc_max_kwh=self.soc_max_kwh,
            max_ac_kw=self.max_ac_kw,
            max_export_kw=self.max_export_kw,
        )

    def quantise_power_kw(self, kw: float) -> float:
        """Round a non-negative power down to the step grid.

        Zero below the minimum command, never above the maximum. Idempotent.
        """
        if not math.isfinite(kw) or kw < self.min_command_kw - _EPS:
            return 0.0
        steps = math.floor(min(kw, self.max_power_kw) / self.power_step_kw + _EPS)
        out = round(steps * self.power_step_kw, 10)
        if out < self.min_command_kw - _EPS:
            return 0.0
        return min(out, self.max_power_kw)

    def quarter_energy_steerable(self, kwh: float) -> bool:
        """True when a quarter objective reaches the controllable minimum."""
        return kwh + _EPS >= self.min_controllable_quarter_kwh
