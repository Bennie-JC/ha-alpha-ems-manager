"""Boiler thermal buffer as a flexible LP load module (model only, no steering).

Pure standard-library code plus the ``..forecast.thermal`` COP helper: no Home
Assistant, no solver imports, no write path. The module implements the
``LoadModule`` protocol. Per step ``t`` it has the electrical power
``p_el[t]`` (kW), and over the horizon a tank temperature state ``T[0..n]``
and a band slack ``s[0..n]`` (degrees):

* dynamics (equality rows): ``T[t+1] = T[t] - loss*(T[t] - t_amb[t])
  + (COP[t]*p_el[t]*step_hours - draw_kwh_th[t]) / heat_capacity``, with
  ``T[0]`` fixed to the measured start temperature;
* band (ranged rows): ``t_min <= T[t] + s[t]`` and ``T[t] - s[t] <= t_max``;
  the slack is priced far above any energy price through ``costs``;
* legionella: with ``legionella_by_step`` set, ``T`` at that step has the
  lower bound ``legionella_min_c`` and gets no slack. The constructor refuses
  a target that full power cannot reach, so the LP is never silently infeasible;
* above-band heat: a continuous ``E[t] >= T[t+1] - BOILER_EFFICIENT_BAND_C``
  (``E >= 0``) per step is priced at ``factor * el_kwh_per_k * price[t]`` through
  ``price_costs``, so heat stored above the efficient band must pay for its
  lower efficiency. Steps up to the legionella deadline have no ``E`` (fixed 0).

``t_amb_c`` is the ambient temperature around the tank per step; it drives
the standing loss and is the source temperature of the heating COP. Thermal
parameters are estimates; calibrated values live outside git.

Example (synthetic values)::

    BoilerBufferLoad(
        steps=4,
        step_hours=0.25,
        power_max_kw=2.0,
        volume_l=200.0,
        t_min_c=45.0,
        t_max_c=65.0,
        start_temp_c=55.0,
        loss_per_step=0.002,
        t_amb_c=[15.0] * 4,
        draw_kwh_th=[0.0, 0.5, 0.0, 0.0],
    )
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any

from ...const import (
    BOILER_ABOVE_BAND_DEFAULT_FACTOR,
    BOILER_EFFICIENT_BAND_C,
    BOILER_ELEMENT_EFFICIENCY,
)
from ..forecast.thermal import (
    COP_MAX,
    DEFAULT_COP_HEATING,
    CopParams,
    cop_heating,
)
from .load import LoadRow, LoadSpec, _finite

WATER_KWH_PER_L_K = 4.186 / 3600.0

#: Lowest effective COP the model accepts (resistive-level efficiency).
COP_MIN_EFFECTIVE = 1.0
_INF = float("inf")


def step_temperature(
    inputs: Any,
    k: int,
    temp: float,
    power_kw: float,
    step_hours: float | None = None,
    learned: bool = True,
) -> float:
    """Tank temperature after step ``k`` at ``power_kw`` (the LP's own formula).

    Shared by ``BoilerBufferLoad`` (LP rows, reachability) and the plan display,
    so both model the same path. ``inputs`` is any object with the boiler fields
    (``BoilerBufferLoad`` or the bridge ``BoilerInputs``). Element steps use
    ``BOILER_ELEMENT_EFFICIENCY``, heat-pump steps the learned rate or the COP.
    """
    h = step_hours if step_hours is not None else inputs.step_hours
    cap = inputs.volume_l * WATER_KWH_PER_L_K
    amb = inputs.t_amb_c[k]
    draw_k = inputs.draw_kwh_th[k] / cap
    elements = inputs.element_steps
    rate = inputs.heat_kwh_el_per_k
    by = inputs.legionella_by_step
    base = temp - inputs.loss_per_step * (temp - amb)
    if learned and rate is not None and k not in elements and (by is None or k >= by):
        return base + power_kw * h / rate - draw_k
    if k in elements:
        eff = BOILER_ELEMENT_EFFICIENCY
    else:
        by_step = getattr(inputs, "cop_by_step", None)
        if by_step is not None:
            eff = by_step[k]
        else:
            params = getattr(inputs, "cop_heating_params", DEFAULT_COP_HEATING)
            eff = cop_heating(amb, params)
    return base + eff * power_kw * h / cap - draw_k


@dataclass(frozen=True)
class BoilerBufferLoad:
    """Thermal buffer model of one boiler over ``steps`` planning steps."""

    steps: int
    step_hours: float
    power_max_kw: float
    volume_l: float
    t_min_c: float
    t_max_c: float
    start_temp_c: float
    loss_per_step: float
    t_amb_c: tuple[float, ...]
    draw_kwh_th: tuple[float, ...]
    legionella_min_c: float = 60.0
    legionella_by_step: int | None = None
    #: Optional per-step electrical bound (kW); ``None`` = ``power_max_kw`` each
    #: step. ``power_max_kw`` itself still drives ``is_reachable``.
    power_max_kw_by_step: tuple[float, ...] | None = None
    #: Learned electric kWh per K of water rise in heat-pump mode; ``None`` keeps
    #: ``cop * p_el * dt / heat_capacity``. Steps before ``legionella_by_step``
    #: (element runs) and the reachability check keep the old formula.
    heat_kwh_el_per_k: float | None = None
    cop_heating_params: CopParams = DEFAULT_COP_HEATING
    #: Optional effective COP per step (water-temperature dependent, see
    #: ``boiler_thermal.band_cop``); ``None`` keeps ``cop_heating(t_amb)``.
    #: Values are bounded to [1, ``COP_MAX``] when the load is built.
    cop_by_step: tuple[float, ...] | None = None
    #: Steps heated by the resistive element (efficiency
    #: ``BOILER_ELEMENT_EFFICIENCY``, never the learned rate); empty = none.
    element_steps: Collection[int] = frozenset()
    #: Extra electricity share per K stored above ``efficient_band_c``; 0 = off.
    above_band_factor: float = BOILER_ABOVE_BAND_DEFAULT_FACTOR
    efficient_band_c: float = BOILER_EFFICIENT_BAND_C
    slack_penalty_eur_per_c: float = 1000.0
    #: Optional comfort target (degrees). ``None`` keeps the plain [min, max]
    #: band. Set: T aims at this value through a soft lower bound (slack priced
    #: above any energy price, far below the floor slack) and heat above it is
    #: priced by the above-band mechanism rebased on this value.
    t_comfort_c: float | None = None
    comfort_penalty_eur_per_c: float = 1.0
    #: Legionella run open: for the first ``band_release_steps`` steps the upper
    #: band is lifted to the measured temperature (no slack, no above-band cost
    #: for a hot tank). 0 = normal band.
    band_release_steps: int = 0
    name: str = "boiler_buffer"
    spec: LoadSpec = field(init=False)
    cop: tuple[float, ...] = field(init=False)
    heat_capacity_kwh_per_k: float = field(init=False)

    def __post_init__(self) -> None:
        if self.volume_l is None or isinstance(self.volume_l, bool):
            raise ValueError("volume_l must be a finite number")
        spec = LoadSpec(
            self.name,
            self.steps,
            power_max_kw=self.power_max_kw,
            step_hours=self.step_hours,
        )
        for nm in (
            "volume_l",
            "t_min_c",
            "t_max_c",
            "start_temp_c",
            "loss_per_step",
            "legionella_min_c",
            "slack_penalty_eur_per_c",
        ):
            _finite(nm, getattr(self, nm))
        amb = tuple(self.t_amb_c)
        draw = tuple(self.draw_kwh_th)
        for nm, series in (("t_amb_c", amb), ("draw_kwh_th", draw)):
            if len(series) != self.steps:
                raise ValueError(
                    f"{nm} must have {self.steps} entries, got {len(series)}"
                )
            for i, v in enumerate(series):
                _finite(f"{nm}[{i}]", v)
        if any(v < 0 for v in draw):
            raise ValueError("draw_kwh_th must be >= 0")
        if self.heat_kwh_el_per_k is not None:
            _finite("heat_kwh_el_per_k", self.heat_kwh_el_per_k)
            if self.heat_kwh_el_per_k <= 0:
                raise ValueError("heat_kwh_el_per_k must be > 0")
        if self.t_min_c > self.t_max_c:
            raise ValueError("t_min_c must be <= t_max_c")
        r = self.band_release_steps
        if isinstance(r, bool) or not isinstance(r, int) or not 0 <= r <= self.steps:
            raise ValueError(
                f"band_release_steps must be an integer in [0, {self.steps}], got {r!r}"
            )
        if self.volume_l <= 0:
            raise ValueError(f"volume_l must be > 0, got {self.volume_l!r}")
        if self.power_max_kw <= 0:
            raise ValueError(f"power_max_kw must be > 0, got {self.power_max_kw!r}")
        if not 0 <= self.loss_per_step < 1:
            raise ValueError("loss_per_step must be in [0, 1)")
        if self.slack_penalty_eur_per_c <= 0:
            raise ValueError("slack_penalty_eur_per_c must be > 0")
        if self.t_comfort_c is not None:
            _finite("t_comfort_c", self.t_comfort_c)
            _finite("comfort_penalty_eur_per_c", self.comfort_penalty_eur_per_c)
            if not self.t_min_c <= self.t_comfort_c <= self.t_max_c:
                raise ValueError("t_comfort_c must be within [t_min_c, t_max_c]")
            if not 0 < self.comfort_penalty_eur_per_c < self.slack_penalty_eur_per_c:
                raise ValueError("comfort penalty must be > 0 and < the floor penalty")
        if self.legionella_min_c > self.t_max_c:
            raise ValueError("legionella_min_c must be <= t_max_c")
        by = self.power_max_kw_by_step
        if by is not None:
            by = tuple(by)
            if len(by) != self.steps:
                raise ValueError(f"power_max_kw_by_step must have {self.steps} entries")
            for i, v in enumerate(by):
                _finite(f"power_max_kw_by_step[{i}]", v)
                if v < 0:
                    raise ValueError("power_max_kw_by_step must be >= 0")
            object.__setattr__(self, "power_max_kw_by_step", by)
        k = self.legionella_by_step
        if k is not None and (
            isinstance(k, bool) or not isinstance(k, int) or not 1 <= k <= self.steps
        ):
            raise ValueError(
                f"legionella_by_step must be an integer in [1, {self.steps}], got {k!r}"
            )
        if self.cop_by_step is None:
            cop = tuple(cop_heating(t, self.cop_heating_params) for t in amb)
        else:
            by_step = tuple(self.cop_by_step)
            if len(by_step) != self.steps:
                raise ValueError(f"cop_by_step must have {self.steps} values")
            for v in by_step:
                _finite("cop_by_step", v)
            cop = tuple(min(COP_MAX, max(COP_MIN_EFFECTIVE, v)) for v in by_step)
            object.__setattr__(self, "cop_by_step", cop)
        object.__setattr__(self, "element_steps", frozenset(self.element_steps))
        object.__setattr__(self, "spec", spec)
        object.__setattr__(self, "t_amb_c", amb)
        object.__setattr__(self, "draw_kwh_th", draw)
        object.__setattr__(self, "cop", cop)
        object.__setattr__(
            self,
            "heat_capacity_kwh_per_k",
            self.volume_l * WATER_KWH_PER_L_K,
        )
        if k is not None and not self.is_reachable():
            raise ValueError(
                f"legionella target {self.legionella_min_c} C is not reachable "
                f"by step {k} at full power from {self.start_temp_c} C"
            )

    def _uses_learned_rate(self, t: int) -> bool:
        """Heat-pump step with a learned rate; element steps before the legionella
        deadline keep the COP formula."""
        k = self.legionella_by_step
        return (
            self.heat_kwh_el_per_k is not None
            and t not in self.element_steps
            and (k is None or t >= k)
        )

    def _next_temp(
        self, t: int, temp: float, p_el_kw: float, learned: bool = True
    ) -> float:
        return step_temperature(self, t, temp, p_el_kw, learned=learned)

    def is_reachable(self) -> bool:
        """Whether full power reaches the legionella target by its step."""
        k = self.legionella_by_step
        if k is None:
            return True
        temp = self.start_temp_c
        for t in range(k):
            temp = self._next_temp(t, temp, self.power_max_kw, learned=False)
        return temp >= self.legionella_min_c - 1e-9

    def _row_heat_coeff(self, t: int) -> float:
        """Degrees of water rise per kW of electric power in step ``t``."""
        if self._uses_learned_rate(t):
            return self.step_hours / self.heat_kwh_el_per_k
        eff = BOILER_ELEMENT_EFFICIENCY if t in self.element_steps else self.cop[t]
        return eff * self.step_hours / self.heat_capacity_kwh_per_k

    # Column layout: p_el[0..n-1], T[0..n], s[0..n], E[0..n-1].
    def _temp(self, n: int, t: int) -> int:
        return n + t

    def _slack(self, n: int, t: int) -> int:
        return 2 * n + 1 + t

    def _above(self, n: int, t: int) -> int:
        return 3 * n + 2 + t

    def _comfort_slack(self, n: int, t: int) -> int:
        return 4 * n + 1 + t

    def _band_c(self) -> float:
        """Temperature above which stored heat is priced as above-band."""
        return self.efficient_band_c if self.t_comfort_c is None else self.t_comfort_c

    def _above_active(self, t: int) -> bool:
        """``E[t]`` exists for steps after the legionella deadline only."""
        k = self.legionella_by_step
        return (
            self.above_band_factor > 0
            and (k is None or t + 1 > k)
            and t + 1 > self.band_release_steps
        )

    def variables(self, n: int) -> list[str]:
        return (
            [f"{self.name}_pel_{t}" for t in range(n)]
            + [f"{self.name}_temp_{t}" for t in range(n + 1)]
            + [f"{self.name}_slack_{t}" for t in range(n + 1)]
            + [f"{self.name}_above_{t}" for t in range(n)]
            + (
                []
                if self.t_comfort_c is None
                else [f"{self.name}_comfort_slack_{t}" for t in range(n + 1)]
            )
        )

    def bounds(self, n: int) -> list[tuple[float, float]]:
        temp = [(self.start_temp_c, self.start_temp_c)] + [(-_INF, _INF)] * n
        slack = [(0.0, _INF)] * (n + 1)
        k = self.legionella_by_step
        if k is not None and k <= n:
            temp[k] = (self.legionella_min_c, _INF)
            slack[k] = (0.0, 0.0)
        by = self.power_max_kw_by_step
        if by is None:
            power = [(0.0, self.power_max_kw)] * n
        else:
            power = [
                (0.0, by[t] if t < len(by) else self.power_max_kw) for t in range(n)
            ]
        above = [(0.0, _INF if self._above_active(t) else 0.0) for t in range(n)]
        comfort: list[tuple[float, float]] = []
        if self.t_comfort_c is not None:
            comfort = [(0.0, _INF)] * (n + 1)
            if k is not None and k <= n:
                comfort[k] = (0.0, 0.0)
        return power + temp + slack + above + comfort

    def rows(self, n: int, offset: int) -> list[LoadRow]:
        rows: list[LoadRow] = []
        keep = 1.0 - self.loss_per_step
        for t in range(n):
            # T[t+1] - keep*T[t] - COP*dt/C * p_el = loss*T_amb - draw/C
            rhs = (
                self.loss_per_step * self.t_amb_c[t]
                - self.draw_kwh_th[t] / self.heat_capacity_kwh_per_k
            )
            rows.append(
                LoadRow(
                    (
                        offset + self._temp(n, t + 1),
                        offset + self._temp(n, t),
                        offset + t,
                    ),
                    (
                        1.0,
                        -keep,
                        -self._row_heat_coeff(t),
                    ),
                    rhs,
                    rhs,
                )
            )
        k = self.legionella_by_step
        for t in range(n + 1):
            if k is not None and t == k:
                # Hard target: the lower bound sits on the column, no slack.
                # The upper bound never sits below the current tank temperature:
                # a tank already above t_max_c (e.g. a legionella peak) cools
                # only slowly, so T <= t_max_c would make the LP infeasible.
                tcol = (offset + self._temp(n, t),)
                upper = max(self.t_max_c, self.start_temp_c)
                rows.append(LoadRow(tcol, (1.0,), -_INF, upper))
                continue
            cols = (offset + self._temp(n, t), offset + self._slack(n, t))
            rows.append(LoadRow(cols, (1.0, 1.0), self.t_min_c, _INF))
            upper = (
                max(self.t_max_c, self.start_temp_c)
                if self.band_release_steps > 0 and t <= self.band_release_steps
                else self.t_max_c
            )
            rows.append(LoadRow(cols, (1.0, -1.0), -_INF, upper))
            if self.t_comfort_c is not None:
                # Soft comfort target: T + s_comfort >= t_comfort.
                rows.append(
                    LoadRow(
                        (offset + self._temp(n, t), offset + self._comfort_slack(n, t)),
                        (1.0, 1.0),
                        self.t_comfort_c,
                        _INF,
                    )
                )
        for t in range(n):
            if self._above_active(t):
                # E[t] - T[t+1] >= -band
                rows.append(
                    LoadRow(
                        (offset + self._above(n, t), offset + self._temp(n, t + 1)),
                        (1.0, -1.0),
                        -self._band_c(),
                        _INF,
                    )
                )
        return rows

    def costs(self, n: int) -> list[float]:
        """EUR per unit column: only the slack is priced (far above energy)."""
        out = [0.0] * (2 * n + 1) + [self.slack_penalty_eur_per_c] * (n + 1)
        out += [0.0] * n
        if self.t_comfort_c is not None:
            out += [self.comfort_penalty_eur_per_c] * (n + 1)
        return out

    def penalty_columns(self, n: int) -> list[int]:
        """Column offsets of the slack columns (reported apart from the cost)."""
        return [self._slack(n, t) for t in range(n + 1)]

    def price_costs(self, n: int, import_price: Sequence[float]) -> list[float]:
        """EUR per K above the band per step: ``factor * el_kwh_per_k * price``."""
        out = [0.0] * (4 * n + 2)
        if self.t_comfort_c is not None:
            out += [0.0] * (n + 1)
        for t in range(n):
            if not self._above_active(t):
                continue
            if self._uses_learned_rate(t):
                el_per_k = self.heat_kwh_el_per_k
            else:
                el_per_k = self.heat_capacity_kwh_per_k / self.cop[t]
            out[self._above(n, t)] = (
                self.above_band_factor * el_per_k * max(float(import_price[t]), 0.0)
            )
        return out

    def contribution_kwh(self, solution: Sequence[float]) -> list[float]:
        """Per-step electrical energy (kWh): linear in ``p_el``."""
        return [float(solution[t]) * self.step_hours for t in range(self.steps)]
