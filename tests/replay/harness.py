"""Replay harness: one synthetic series through the LP and two reference strategies.

All series are generated in code from a fixed seed (no owner data). A series is
replayed by the real LP (``build_and_solve``) and by two simple references:
``no_battery`` and ``self_consumption`` (PV surplus in, battery to load, never
below the floor). Per strategy the result reports the net cost (import cost minus
export revenue, wear excluded), the end SoC, the value of that end SoC and the
SoC-adjusted total ``cost - end SoC value``, the purchase count with a reason per
purchase, and floor violations.

The end SoC is valued at the LP's terminal value, see the module docstring of
``custom_components/alpha_ems_manager/ems/optimizer/terminal.py``: the value of
``end_soc - min_soc`` kWh under the scenario's ``TerminalValue``. Without a
terminal value the end SoC is valued at 0 and the adjusted total equals the cost.

Units: energies in kWh per quarter, prices in EUR/kWh, SoC in DC kWh, floors as a
fraction of capacity. ``check_units`` asserts the sign and unit of each input.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    TerminalValue,
    build_and_solve,
)
from custom_components.alpha_ems_manager.ems.tariffs.model import (
    TariffRules,
    quarter_prices,
)
from tests.ems.lp_scenario_helpers import DT, INV

TOL = 1e-6
NETTING_HAIRCUT = 0.0001  # same order as ems_bridge.NETTING_EXPORT_HAIRCUT_EUR_KWH
REASONS = ("load", "floor_recovery", "arbitrage", "terminal_value")
UNEXPLAINED = "unexplained"


@dataclass(frozen=True)
class Scenario:
    import_price: tuple[float, ...]
    export_price: tuple[float, ...]
    load_kwh: tuple[float, ...]
    pv_kwh: tuple[float, ...]
    battery: BatterySpec
    soc0_kwh: float
    floor_frac: tuple[float, ...] | None = None  # emergency floor per step
    terminal: TerminalValue | None = None

    @property
    def steps(self) -> int:
        return len(self.import_price)

    def problem(self) -> Problem:
        return Problem(
            steps=self.steps,
            step_h=DT,
            import_price=list(self.import_price),
            export_price=list(self.export_price),
            load_kwh=list(self.load_kwh),
            pv_kwh=list(self.pv_kwh),
            battery=self.battery,
            inverter=INV,
            soc0_kwh=self.soc0_kwh,
            emergency_floor_frac=self.floor_frac,
            terminal=self.terminal,
        )

    def floors_kwh(self) -> list[float]:
        """Active floor per step in DC kWh: physical floor or the emergency floor."""
        cap, lo = self.battery.capacity_kwh, self.battery.min_soc_frac
        fr = self.floor_frac or (0.0,) * self.steps
        hi = cap * self.battery.max_soc_frac
        return [min(max(lo, f) * cap, hi) for f in fr]


def synthetic_series(
    seed: int = 7, steps: int = 48
) -> tuple[list[float], list[float], list[float]]:
    """(market EUR/kWh, load kWh, pv kWh) per quarter: a cheap/dear wave plus noise."""
    rng = np.random.default_rng(seed)
    k = np.arange(steps)
    market = (
        0.10 + 0.12 * (np.sin(2 * np.pi * k / 24.0) > 0) + rng.normal(0, 0.005, steps)
    )
    load = 0.12 + 0.05 * rng.random(steps)
    pv = np.clip(0.6 * np.sin(np.pi * (k - 8) / 24.0), 0.0, None) * (k >= 8) * (k < 32)
    return market.tolist(), load.tolist(), pv.tolist()


def prices_for(
    market: Sequence[float], netting: Sequence[bool]
) -> tuple[list[float], list[float]]:
    """Import/export per quarter; ``netting[t]`` picks the net-metering terms."""
    on = TariffRules(0.12, 0.02, 0.0, netting=True)
    off = TariffRules(0.12, 0.02, 0.0, netting=False, feed_in_fee=0.01)
    imp_on, exp_on = quarter_prices(market, on)
    imp_off, exp_off = quarter_prices(market, off)
    imp = [imp_on[t] if n else imp_off[t] for t, n in enumerate(netting)]
    exp = [
        (exp_on[t] - NETTING_HAIRCUT) if n else exp_off[t]
        for t, n in enumerate(netting)
    ]
    return imp, exp


def check_units(s: Scenario) -> None:
    """Sign and unit asserts for every price and parameter of a scenario."""
    n, bat = s.steps, s.battery
    for name in ("export_price", "load_kwh", "pv_kwh"):
        assert len(getattr(s, name)) == n, name
    # Prices are EUR/kWh: a cent value (25.0) or a EUR/MWh value fails the bound.
    for i, e in zip(s.import_price, s.export_price, strict=True):
        assert -1.0 < e <= i < 1.0, (i, e)  # export never above import
    assert all(i > 0 for i in s.import_price)  # a consumer never gets paid to buy
    # Energies are kWh per quarter, never negative, and below the physical power.
    cap_kwh = (bat.max_charge_kw + INV.max_ac_kw) * DT
    assert all(0.0 <= v <= cap_kwh for v in s.load_kwh), "load kWh/quarter"
    assert all(0.0 <= v <= INV.max_ac_kw * DT for v in s.pv_kwh), "pv kWh/quarter"
    # Battery: positive size and power, efficiencies a fraction, wear >= 0.
    assert 0 < bat.capacity_kwh < 100
    assert 0 <= bat.min_soc_frac < bat.max_soc_frac <= 1
    assert bat.max_charge_kw > 0 and bat.max_discharge_kw > 0
    assert all(0 < b.eta_charge <= 1 and 0 < b.eta_discharge <= 1 for b in bat.bands)
    assert bat.wear_eur_per_dc_kwh >= 0
    lo, hi = bat.capacity_kwh * bat.min_soc_frac, bat.capacity_kwh * bat.max_soc_frac
    assert lo - TOL <= s.soc0_kwh <= hi + TOL or s.soc0_kwh >= 0
    assert 0.0 <= s.soc0_kwh <= bat.capacity_kwh
    # Floors are fractions of capacity (0.3, not 30).
    if s.floor_frac is not None:
        assert len(s.floor_frac) == n
        assert all(0.0 <= f <= 1.0 for f in s.floor_frac)
    if s.terminal is not None:
        assert s.terminal.usable_kwh == bat.usable_kwh
        assert all(0.0 <= sl < 1.0 for sl in s.terminal.slopes_eur_kwh)


@dataclass(frozen=True)
class Flows:
    import_kwh: list[float]
    export_kwh: list[float]
    charge_ac_kwh: list[float]
    discharge_ac_kwh: list[float]
    pv_used_kwh: list[float]
    soc_kwh: list[float]  # DC SoC at the end of each step


@dataclass
class ReplayResult:
    strategy: str
    cost_eur: float
    end_soc_kwh: float
    end_soc_value_eur: float
    purchases: list[tuple[int, str]] = field(default_factory=list)
    floor_violations: list[int] = field(default_factory=list)
    flows: Flows | None = None

    @property
    def adjusted_total_eur(self) -> float:
        """Cost minus the value of the energy left in the battery."""
        return self.cost_eur - self.end_soc_value_eur

    @property
    def purchase_count(self) -> int:
        return len(self.purchases)

    def unexplained(self) -> list[int]:
        return [t for t, why in self.purchases if why == UNEXPLAINED]


def _arrays(sol) -> Flows:
    return Flows(
        *(
            [float(v) for v in a]
            for a in (
                sol.import_kwh,
                sol.export_kwh,
                sol.charge_ac_kwh,
                sol.discharge_ac_kwh,
                sol.pv_used_kwh,
                sol.soc_kwh,
            )
        )
    )


def _breakeven(s: Scenario, t: int) -> float:
    b = s.battery.bands[0]
    return (s.import_price[t] + s.battery.wear_eur_per_dc_kwh) / (
        b.eta_charge * b.eta_discharge
    )


def classify_purchases(s: Scenario, f: Flows) -> list[tuple[int, str]]:
    """(step, reason) for every quarter with a grid import above the tolerance."""
    floors, out = s.floors_kwh(), []
    soc_prev = s.soc0_kwh
    for t in range(s.steps):
        soc = f.soc_kwh[t]
        if f.import_kwh[t] > TOL:
            grid_charge = max(0.0, f.charge_ac_kwh[t] - f.pv_used_kwh[t])
            if grid_charge <= TOL:
                why = "load"
            elif soc_prev < floors[t] - TOL or soc <= floors[t] + TOL:
                why = "floor_recovery"
            elif any(
                s.import_price[u] > _breakeven(s, t) for u in range(t + 1, s.steps)
            ):
                why = "arbitrage"
            elif s.terminal is not None and s.terminal.slopes_eur_kwh[0] > _breakeven(
                s, t
            ):
                why = "terminal_value"
            elif s.export_price[t] < 0 or any(
                s.export_price[u] > _breakeven(s, t) for u in range(t + 1, s.steps)
            ):
                why = "arbitrage"
            else:
                why = UNEXPLAINED
            out.append((t, why))
        soc_prev = soc
    return out


def floor_violations(s: Scenario, f: Flows) -> list[int]:
    """Steps that discharge or export stored energy below the active floor.

    A step violates when it starts below the floor and still discharges or exports
    more than the PV surplus, or when it ends below the floor after discharging.
    """
    floors, out, soc_prev = s.floors_kwh(), [], s.soc0_kwh
    for t in range(s.steps):
        below = soc_prev < floors[t] - TOL
        surplus = max(0.0, s.pv_kwh[t] - s.load_kwh[t])
        drained = f.discharge_ac_kwh[t] > TOL
        if (below and (drained or f.export_kwh[t] > surplus + TOL)) or (
            drained and f.soc_kwh[t] < floors[t] - TOL
        ):
            out.append(t)
        soc_prev = f.soc_kwh[t]
    return out


def _finish(name: str, s: Scenario, f: Flows) -> ReplayResult:
    cost = sum(i * p for i, p in zip(f.import_kwh, s.import_price, strict=True)) - sum(
        e * p for e, p in zip(f.export_kwh, s.export_price, strict=True)
    )
    end = f.soc_kwh[-1] if f.soc_kwh else s.soc0_kwh
    lo = s.battery.capacity_kwh * s.battery.min_soc_frac
    value = s.terminal.value(end - lo) if s.terminal is not None else 0.0
    return ReplayResult(
        name,
        cost,
        end,
        value,
        classify_purchases(s, f),
        floor_violations(s, f),
        f,
    )


def _simulate(s: Scenario, battery_on: bool) -> Flows:
    """Reference strategy: PV surplus charges, battery serves load above the floor."""
    b = s.battery.bands[0]
    floors = s.floors_kwh()
    hi = s.battery.capacity_kwh * s.battery.max_soc_frac
    soc = s.soc0_kwh
    cols: dict[str, list[float]] = {
        k: [] for k in ("imp", "exp", "chg", "dis", "pv", "soc")
    }
    for t in range(s.steps):
        load, pv = s.load_kwh[t], s.pv_kwh[t]
        pv_used = min(pv, load)
        surplus, need = pv - pv_used, load - pv_used
        chg = dis = 0.0
        if battery_on:
            room_ac = max(0.0, hi - soc) / b.eta_charge
            chg = min(surplus, room_ac, s.battery.max_charge_kw * DT)
            avail_ac = max(0.0, soc - floors[t]) * b.eta_discharge
            dis = min(need, avail_ac, s.battery.max_discharge_kw * DT)
            soc += b.eta_charge * chg - dis / b.eta_discharge
        cols["imp"].append(need - dis)
        cols["exp"].append(surplus - chg)
        cols["chg"].append(chg)
        cols["dis"].append(dis)
        cols["pv"].append(pv_used + chg)
        cols["soc"].append(soc)
    return Flows(
        cols["imp"], cols["exp"], cols["chg"], cols["dis"], cols["pv"], cols["soc"]
    )


def replay(s: Scenario) -> dict[str, ReplayResult]:
    """Replay a scenario: the LP and both reference strategies, keyed by name."""
    check_units(s)
    sol = build_and_solve(s.problem())
    assert sol.status == "Optimal", sol.status
    return {
        "lp": _finish("lp", s, _arrays(sol)),
        "no_battery": _finish("no_battery", s, _simulate(s, False)),
        "self_consumption": _finish("self_consumption", s, _simulate(s, True)),
    }


def report(results: dict[str, ReplayResult]) -> dict[str, dict[str, float | int]]:
    """Per strategy: cost, end SoC, SoC-adjusted total, purchase count."""
    return {
        k: {
            "cost_eur": r.cost_eur,
            "end_soc_kwh": r.end_soc_kwh,
            "adjusted_total_eur": r.adjusted_total_eur,
            "purchases": r.purchase_count,
        }
        for k, r in results.items()
    }
