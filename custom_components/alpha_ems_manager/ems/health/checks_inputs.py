"""Input health checks (pure): sensors, units and signs, energy balance.

Inputs are plain snapshots read from ``HealthInputs.values`` (built later by
the Home Assistant layer); nothing here touches Home Assistant.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from ...const import BALANCE_METERING_TOLERANCE
from ..energy.load_flow import assert_sums, separate
from .types import (
    BALANCE_TOLERANCE_KWH,
    GROUP_INPUTS,
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    SIGN_MIN_SAMPLES,
    SIGN_MISMATCH_SHARE,
    SIGN_NOISE_W,
    STALENESS_LIMIT_S,
    STALENESS_POWER_LIMIT_S,
    CheckResult,
    HealthInputs,
)

SENSORS_KEY = "sensors"
BALANCE_KEY = "balance"
UNAVAILABLE_STATES = frozenset({"unavailable", "unknown"})
#: Roles that are power readings (not battery charge): a constant value is
#: normal, so they get a 24 h limit. Every role is judged on the last report
#: (falling back to the last change), so a steady value is not stale.
POWER_ROLES = frozenset({"battery power", "house load", "solar power", "grid power"})


@dataclass(frozen=True)
class SensorSnapshot:
    """One selected sensor. ``state`` is None when the entity does not exist.

    ``expected_units`` empty means no unit expectation. ``expected_sign`` is
    +1 or -1 when independent evidence says which way the power should point
    (the convention is positive = import / charge); ``samples`` is the recent
    window, oldest first.
    """

    role: str
    state: str | None
    unit: str | None = None
    last_updated: datetime | None = None
    last_reported: datetime | None = None
    expected_units: tuple[str, ...] = ()
    expected_sign: int | None = None
    samples: tuple[float, ...] = ()


@dataclass(frozen=True)
class BalanceSnapshot:
    """Per-quarter kWh series: household total and the modelled flows."""

    total: tuple[float | None, ...]
    components: Mapping[str, tuple[float | None, ...]]


def _sensors(inputs: HealthInputs) -> Sequence[SensorSnapshot]:
    return inputs.values.get(SENSORS_KEY, ())  # type: ignore[return-value]


def _result(
    check_id: str, severity: str, fix_key: str, **params: object
) -> CheckResult:
    return CheckResult(check_id, GROUP_INPUTS, severity, fix_key, params)


def _is_stale(s: SensorSnapshot, now: datetime | None) -> bool:
    stamp = s.last_reported or s.last_updated
    limit = STALENESS_POWER_LIMIT_S if s.role in POWER_ROLES else STALENESS_LIMIT_S
    return now is None or stamp is None or (now - stamp).total_seconds() > limit


class SensorsAvailableCheck:
    """Every selected sensor exists, has a value and is fresh."""

    check_id = "sensors_available"
    group = GROUP_INPUTS

    def run(self, inputs: HealthInputs) -> list[CheckResult]:
        out: list[CheckResult] = []
        for s in _sensors(inputs):
            if s.state is None:
                out.append(
                    _result(
                        self.check_id,
                        SEVERITY_PROBLEM,
                        "health.sensor_missing",
                        role=s.role,
                    )
                )
            elif s.state in UNAVAILABLE_STATES:
                out.append(
                    _result(
                        self.check_id,
                        SEVERITY_PROBLEM,
                        "health.sensor_unavailable",
                        role=s.role,
                    )
                )
            elif _is_stale(s, inputs.now):
                out.append(
                    _result(
                        self.check_id,
                        SEVERITY_PROBLEM,
                        "health.sensor_stale",
                        role=s.role,
                    )
                )
        return out or [_result(self.check_id, SEVERITY_OK, "health.sensors_ok")]


class UnitsAndSignsCheck:
    """Units are the expected ones and the sign points the expected way."""

    check_id = "units_and_signs"
    group = GROUP_INPUTS

    def run(self, inputs: HealthInputs) -> list[CheckResult]:
        out: list[CheckResult] = []
        for s in _sensors(inputs):
            if s.state is None or s.state in UNAVAILABLE_STATES:
                continue  # reported by the availability check
            if s.expected_units and s.unit not in s.expected_units:
                out.append(
                    _result(
                        self.check_id,
                        SEVERITY_PROBLEM,
                        "health.unit_wrong",
                        role=s.role,
                        unit=s.unit or "",
                    )
                )
            if self._sign_swapped(s):
                out.append(
                    _result(
                        self.check_id,
                        SEVERITY_PROBLEM,
                        "health.sign_swapped",
                        role=s.role,
                    )
                )
        return out or [_result(self.check_id, SEVERITY_OK, "health.units_signs_ok")]

    @staticmethod
    def _sign_swapped(s: SensorSnapshot) -> bool:
        if s.expected_sign not in (1, -1) or len(s.samples) < SIGN_MIN_SAMPLES:
            return False
        strong = [v for v in s.samples if abs(v) >= SIGN_NOISE_W]
        if len(strong) < SIGN_MIN_SAMPLES:
            return False
        wrong = sum(1 for v in strong if (v > 0) != (s.expected_sign > 0))
        return wrong / len(strong) >= SIGN_MISMATCH_SHARE


class EnergyBalanceCheck:
    """The flows close against the household total, with no double counting."""

    check_id = "energy_balance"
    group = GROUP_INPUTS

    def run(self, inputs: HealthInputs) -> list[CheckResult]:
        snap = inputs.values.get(BALANCE_KEY)
        if not isinstance(snap, BalanceSnapshot):
            return []
        try:
            flow = separate(snap.total, snap.components)
            # tol=inf: the invariant helper returns the worst deviation; the
            # health tolerance below decides.
            residual = assert_sums(flow, float("inf"))
        except ValueError:
            return [_result(self.check_id, SEVERITY_PROBLEM, "health.balance_invalid")]
        # Quarter total that goes with the worst residual: it sizes the band.
        worst_total = 0.0
        for i, total in enumerate(flow.total):
            base, res = flow.base[i], flow.residual[i]
            parts = [c[i] for c in flow.components.values()]
            if total is None or base is None or res is None or None in parts:
                continue
            if abs(base + sum(parts) + res - total) >= residual:  # type: ignore[arg-type]
                worst_total = abs(total)
        # separate() leaves a quarter without base when the flows exceed the
        # total (a flow counted twice); assert_sums skips those, so surface them.
        for i, base in enumerate(flow.base):
            parts = [c[i] for c in flow.components.values()]
            total = flow.total[i]
            if base is None and total is not None and None not in parts:
                excess = sum(parts) - total  # type: ignore[arg-type]
                if excess > residual:
                    residual, worst_total = excess, abs(total)
        # A residual inside the metering band (P1 meter bias scales with the
        # energy metered) is no problem; a flow counted twice is far above it.
        band = max(BALANCE_TOLERANCE_KWH, BALANCE_METERING_TOLERANCE * worst_total)
        if residual > band:
            return [
                _result(
                    self.check_id,
                    SEVERITY_PROBLEM,
                    "health.balance_open",
                    residual_kwh=round(residual, 3),
                )
            ]
        if residual > BALANCE_TOLERANCE_KWH:
            return [
                _result(
                    self.check_id,
                    SEVERITY_OK,
                    "health.balance_ok",
                    reason="metering_tolerance",
                    residual_kwh=round(residual, 3),
                    band_kwh=round(band, 3),
                )
            ]
        return [_result(self.check_id, SEVERITY_OK, "health.balance_ok")]


CHECKS = (SensorsAvailableCheck(), UnitsAndSignsCheck(), EnergyBalanceCheck())
