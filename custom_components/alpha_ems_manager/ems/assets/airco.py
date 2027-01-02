"""Airco comfort band and COP model as an LP asset module (forecast and reserve).

Pure standard-library code (no Home Assistant, no solver imports, no service
calls). The module implements the ``LoadModule`` protocol. Per step it has
two non-negative thermal decision variables, ``q_heat`` and ``q_cool`` (kW
thermal), a temperature state ``T`` and a comfort slack ``s`` (degrees):

* dynamics (equality rows): ``T[t+1] = a*T[t] + b*(q_heat[t] - q_cool[t])
  + c*T_out[t] + gain[t]``, with ``T[0]`` fixed to the measured start
  temperature (``gain`` is the optional ``gain_c``, e.g. solar gain, in
  degrees per step; absent means 0);
* band (ranged rows): ``t_min <= T[t] + s[t]`` and ``T[t] - s[t] <= t_max``;
* electrical power: ``q_heat / COP_heat(T_out) + q_cool / COP_cool(T_out)``.

The slack keeps the LP feasible in every case; it is priced far above any
energy price through the optional ``costs`` hook. Any slack is reported:
the plan then has ``comfort_violated`` and ``infeasible_reason`` and no
reserve. There is no actuator: the plan only feeds forecast and reserve.
The thermal parameters are a rough estimate and come from calibration
outside git. Both ``q`` variables are free to run in the same step only
when prices are negative (a burn-off); the planner should not act on that.

Example (synthetic values)::

    AircoLoad(
        steps=48,
        t_out_c=[30.0] * 48,
        start_temp_c=23.0,
        a=0.9,
        b=0.5,
        c=0.1,
        power_max_kw=2.0,
    )
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from ..forecast.thermal import (
    DEFAULT_COP_COOLING,
    DEFAULT_COP_HEATING,
    CopParams,
    cop_cooling,
    cop_heating,
)
from .load import LoadRow, LoadSpec, _finite

SLACK_TOL = 1e-6


@dataclass(frozen=True)
class AircoPlan:
    """Interpreted solution: electrical plan, temperatures and slack.

    ``reserve_kw`` is computed by ``plan()`` and covered by
    ``tests/ems/test_airco_model.py``, but it is informational only: no module
    reads it, and neither the planning problem nor the bridge uses it.
    """

    planned_kw: tuple[float, ...]
    temp_c: tuple[float, ...]
    slack_c: tuple[float, ...]
    reserve_kw: tuple[float, ...]
    comfort_violated: bool
    infeasible_reason: str | None
    # Electrical kW per step by mode; heat_kw + cool_kw == planned_kw.
    heat_kw: tuple[float, ...] = ()
    cool_kw: tuple[float, ...] = ()


@dataclass(frozen=True)
class AircoLoad:
    """Comfort band model of one airco over ``steps`` planning steps."""

    steps: int
    t_out_c: tuple[float, ...]
    start_temp_c: float
    a: float
    b: float
    c: float
    power_max_kw: float
    t_min_c: float = 20.0
    t_max_c: float = 24.0
    cop_heating_params: CopParams = DEFAULT_COP_HEATING
    cop_cooling_params: CopParams = DEFAULT_COP_COOLING
    slack_penalty_eur_per_c: float = 1000.0
    step_hours: float = 0.25
    name: str = "airco"
    # Optional per-step mode gating; None keeps both modes allowed everywhere.
    heat_allowed: tuple[bool, ...] | None = None
    cool_allowed: tuple[bool, ...] | None = None
    # Optional per-step additive gain (degrees C per step), e.g. solar gain.
    gain_c: tuple[float, ...] | None = None
    # Optional per-step comfort band (one entry per step); when set it replaces
    # the scalar ``t_min_c``/``t_max_c``. The band of step ``t`` bounds the
    # temperature at the end of that step; the start state uses step 0's band.
    t_min_by_step: tuple[float, ...] | None = None
    t_max_by_step: tuple[float, ...] | None = None
    # Optional room this unit serves (per-room planning); None for a single unit.
    room_id: str | None = None
    spec: LoadSpec = field(init=False)
    cop_heat: tuple[float, ...] = field(init=False)
    cop_cool: tuple[float, ...] = field(init=False)

    def __post_init__(self) -> None:
        spec = LoadSpec(
            self.name,
            self.steps,
            power_max_kw=self.power_max_kw,
            step_hours=self.step_hours,
        )
        t_out = tuple(self.t_out_c)
        if len(t_out) != self.steps:
            raise ValueError(
                f"t_out_c must have {self.steps} entries, got {len(t_out)}"
            )
        for i, v in enumerate(t_out):
            _finite(f"t_out_c[{i}]", v)
        for nm, gate in (
            ("heat_allowed", self.heat_allowed),
            ("cool_allowed", self.cool_allowed),
        ):
            if gate is not None:
                if len(gate) != self.steps:
                    raise ValueError(
                        f"{nm} must have {self.steps} entries, got {len(gate)}"
                    )
                object.__setattr__(self, nm, tuple(bool(v) for v in gate))
        if self.gain_c is not None:
            gain = tuple(self.gain_c)
            if len(gain) != self.steps:
                raise ValueError(
                    f"gain_c must have {self.steps} entries, got {len(gain)}"
                )
            for i, v in enumerate(gain):
                _finite(f"gain_c[{i}]", v)
            object.__setattr__(self, "gain_c", gain)
        for nm in ("start_temp_c", "a", "b", "c", "t_min_c", "t_max_c"):
            _finite(nm, getattr(self, nm))
        if (self.t_min_by_step is None) != (self.t_max_by_step is None):
            raise ValueError("t_min_by_step and t_max_by_step go together")
        if self.t_min_by_step is not None and self.t_max_by_step is not None:
            lows = tuple(self.t_min_by_step)
            highs = tuple(self.t_max_by_step)
            for nm, band in (("t_min_by_step", lows), ("t_max_by_step", highs)):
                if len(band) != self.steps:
                    raise ValueError(
                        f"{nm} must have {self.steps} entries, got {len(band)}"
                    )
                for i, v in enumerate(band):
                    _finite(f"{nm}[{i}]", v)
            if any(lo > hi for lo, hi in zip(lows, highs, strict=True)):
                raise ValueError("t_min_by_step must be <= t_max_by_step")
            object.__setattr__(self, "t_min_by_step", lows)
            object.__setattr__(self, "t_max_by_step", highs)
        _finite("slack_penalty_eur_per_c", self.slack_penalty_eur_per_c)
        if self.t_min_c > self.t_max_c:
            raise ValueError("t_min_c must be <= t_max_c")
        if self.b <= 0:
            raise ValueError(f"b must be > 0, got {self.b!r}")
        if self.slack_penalty_eur_per_c <= 0:
            raise ValueError("slack_penalty_eur_per_c must be > 0")
        object.__setattr__(self, "t_out_c", t_out)
        object.__setattr__(self, "spec", spec)
        object.__setattr__(
            self,
            "cop_heat",
            tuple(cop_heating(v, self.cop_heating_params) for v in t_out),
        )
        object.__setattr__(
            self,
            "cop_cool",
            tuple(cop_cooling(v, self.cop_cooling_params) for v in t_out),
        )

    # Column layout: q_heat[0..n-1], q_cool[0..n-1], T[0..n], s[0..n].
    def _qh(self, n: int, t: int) -> int:
        return t

    def _qc(self, n: int, t: int) -> int:
        return n + t

    def _temp(self, n: int, t: int) -> int:
        return 2 * n + t

    def _slack(self, n: int, t: int) -> int:
        return 3 * n + 1 + t

    def variables(self, n: int) -> list[str]:
        return (
            [f"{self.name}_qheat_{t}" for t in range(n)]
            + [f"{self.name}_qcool_{t}" for t in range(n)]
            + [f"{self.name}_temp_{t}" for t in range(n + 1)]
            + [f"{self.name}_slack_{t}" for t in range(n + 1)]
        )

    def bounds(self, n: int) -> list[tuple[float, float]]:
        inf = float("inf")
        qmax = lambda cops: [self.power_max_kw * cops[t] for t in range(n)]  # noqa: E731
        temp = [(self.start_temp_c, self.start_temp_c)] + [(-inf, inf)] * n
        heat = qmax(self.cop_heat)
        cool = qmax(self.cop_cool)
        if self.heat_allowed is not None:
            heat = [
                q if ok else 0.0 for q, ok in zip(heat, self.heat_allowed, strict=True)
            ]
        if self.cool_allowed is not None:
            cool = [
                q if ok else 0.0 for q, ok in zip(cool, self.cool_allowed, strict=True)
            ]
        return (
            [(0.0, q) for q in heat]
            + [(0.0, q) for q in cool]
            + temp
            + [(0.0, inf)] * (n + 1)
        )

    def rows(self, n: int, offset: int) -> list[LoadRow]:
        rows: list[LoadRow] = []
        for t in range(n):
            # T[t+1] - a*T[t] - b*qh + b*qc = c*T_out[t]
            rhs = self.c * self.t_out_c[t]
            if self.gain_c is not None:
                rhs += self.gain_c[t]
            rows.append(
                LoadRow(
                    (
                        offset + self._temp(n, t + 1),
                        offset + self._temp(n, t),
                        offset + self._qh(n, t),
                        offset + self._qc(n, t),
                    ),
                    (1.0, -self.a, -self.b, self.b),
                    rhs,
                    rhs,
                )
            )
        for t in range(n + 1):
            cols = (offset + self._temp(n, t), offset + self._slack(n, t))
            lo, hi = self.t_min_c, self.t_max_c
            if self.t_min_by_step is not None and self.t_max_by_step is not None:
                k = max(t - 1, 0)
                lo, hi = self.t_min_by_step[k], self.t_max_by_step[k]
            rows.append(LoadRow(cols, (1.0, 1.0), lo, float("inf")))
            rows.append(LoadRow(cols, (1.0, -1.0), -float("inf"), hi))
        return rows

    def costs(self, n: int) -> list[float]:
        """EUR per unit column: only the slack is priced (far above energy)."""
        out = [0.0] * (3 * n + 1)
        return out + [self.slack_penalty_eur_per_c] * (n + 1)

    def penalty_columns(self, n: int) -> list[int]:
        """Column offsets of the slack columns (reported apart from the cost)."""
        return [self._slack(n, t) for t in range(n + 1)]

    def contribution_kwh(self, solution: Sequence[float]) -> list[float]:
        """Per-step electrical energy (kWh) from the thermal variables."""
        n = self.steps
        return [
            (solution[t] / self.cop_heat[t] + solution[n + t] / self.cop_cool[t])
            * self.step_hours
            for t in range(n)
        ]

    def plan(self, solution: Sequence[float]) -> AircoPlan:
        """Plan, temperatures, slack and reserve from the variable values."""
        n = self.steps
        planned = tuple(e / self.step_hours for e in self.contribution_kwh(solution))
        heat_kw = tuple(solution[t] / self.cop_heat[t] for t in range(n))
        cool_kw = tuple(solution[n + t] / self.cop_cool[t] for t in range(n))
        temp = tuple(float(solution[self._temp(n, t)]) for t in range(n + 1))
        slack = tuple(float(solution[self._slack(n, t)]) for t in range(n + 1))
        worst = max(slack)
        violated = worst > SLACK_TOL
        reason = None
        if violated:
            reason = (
                f"comfort band left by up to {worst:.3g} degrees "
                f"in {sum(1 for s in slack if s > SLACK_TOL)} step(s)"
            )
        reserve = (
            (0.0,) * n
            if violated
            else tuple(max(0.0, self.power_max_kw - p) for p in planned)
        )
        return AircoPlan(
            planned, temp, slack, reserve, violated, reason, heat_kw, cool_kw
        )
