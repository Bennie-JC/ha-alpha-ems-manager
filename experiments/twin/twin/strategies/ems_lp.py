"""``ems_lp``: rolling-horizon MPC on the shared EMS-NG optimizer (``ems.optimizer``).

Same information rules as ``MPC`` (known prices, live meter readings for the running
interval, forecast columns later), but the LP is built and solved by the production
optimizer through ``ems_core.load_ems``; ``strategies/lp.py`` is deliberately not used.

The optimizer wants concave efficiency bands, the twin's bands rise with power, so the
mapping uses one constant band per direction (``lp_efficiency("top")``).
The plan is then
re-simulated on the twin's true physics, so the result is a near-upper-bound (lesson
e00413a1), never a strict bound. The standby draw is added to the load as AC energy, as
the simulator does.
"""

from __future__ import annotations

import importlib
import time

import numpy as np

from ..battery import BatteryParams
from ..ems_core import load_ems
from ..frame import DT_H
from ..integration_shim import PACKAGE
from ..simulator import Info, State
from ..tariff import TariffParams
from .base import Strategy

MAX_HORIZON_STEPS = 192  # 48 h
NO_AC_LIMIT_KW = 1000.0  # inverter limit when the twin battery has no shared AC limit


_pinned = False


def _pin_single_thread() -> None:
    """Start the HiGHS global scheduler with one thread before the first solve.

    The scheduler is process-global and its thread count cannot change afterwards. The
    optimizer's solver uses the default (all cores), after which the twin's own LP
    (``threads=1``) fails with status "Not Set" in the same process.
    """
    global _pinned
    if _pinned:
        return
    import highspy

    h = highspy.Highs()
    h.setOptionValue("output_flag", False)
    h.setOptionValue("threads", 1)
    h.run()  # an empty model is enough to start the scheduler
    _pinned = True


class EmsLP(Strategy):
    name = "ems_lp"

    def __init__(
        self,
        battery: BatteryParams,
        tariff: TariffParams,
        terminal_frac: float = 0.8,
        max_horizon_steps: int = MAX_HORIZON_STEPS,
        time_limit_s: float = 10.0,
        pv_column: str = "pv_forecast_kw",
    ):
        _pin_single_thread()
        self.battery, self.tariff = battery, tariff
        self.terminal_frac, self.max_h = terminal_frac, max_horizon_steps
        self.time_limit, self.pv_column = time_limit_s, pv_column
        self.last_plan = None  # inspected by tests
        self._reset_diagnostics()

    def _reset_diagnostics(self) -> None:
        # No "step_times" key: run.py then takes the LP-strategy branch and copies
        # ``objective_eur`` to the existing ``lp_objective_eur`` summary key.
        self.diagnostics = {
            "solves": 0,
            "failures": 0,
            "solve_time_s": 0.0,
            "simultaneous_steps": 0,
        }

    def reset(self, ctx) -> None:
        self._reset_diagnostics()

    def forecast_arrays(self, info: Info, h: int):
        """Load and PV forecast (kW) for the next ``h`` steps, as issued then.

        Only the twin's existing issue API is used (``Info.forecasts``: per-issue noise
        that grows with lead, real ``IssuedForecasts`` when the frame carries them);
        there is no second
        forecast path. Step 0 is the live meter reading of the running interval.
        """
        fc = info.forecasts(h)
        load = fc["load_forecast_kw"].to_numpy(float).copy()
        pv = fc[self.pv_column].to_numpy(float).copy()
        load[0], pv[0] = info.load_kw, info.pv_kw
        return load, pv

    def build_problem(self, state: State, info: Info):
        """Map the twin's state and information set to an optimizer ``Problem``."""
        opt = load_ems("optimizer")
        load_ems(
            "assets"
        )  # loads the shim and the subpackage; the spec classes live in submodules
        battery_mod = importlib.import_module(f"{PACKAGE}.ems.assets.battery")
        pv_mod = importlib.import_module(f"{PACKAGE}.ems.assets.pv")
        b = self.battery
        kp = info.known_prices()
        h = min(len(kp), self.max_h)
        load, pv = self.forecast_arrays(info, h)
        p_imp = kp["import_price"].to_numpy(float)[:h]
        p_exp = kp["export_price"].to_numpy(float)[:h]
        eta_c, eta_d = b.lp_efficiency("top")
        limit = b.inverter_ac_kw
        battery = battery_mod.BatterySpec(
            capacity_kwh=b.capacity_kwh,
            min_soc_frac=b.soc_min_frac,
            max_soc_frac=b.soc_max_frac,
            max_charge_kw=b.max_charge_kw,
            max_discharge_kw=b.max_discharge_kw,
            bands=(
                battery_mod.EfficiencyBand(
                    max(b.max_charge_kw, b.max_discharge_kw), eta_c, eta_d
                ),
            ),
            standby_kw=0.0,
            wear_eur_per_dc_kwh=b.degradation_eur_kwh,
        )
        inverter = pv_mod.InverterSpec(
            max_ac_kw=limit if limit is not None else NO_AC_LIMIT_KW,
            curtail_supported=limit is not None,
        )
        usable = battery.usable_kwh
        slope = self.terminal_frac * float(np.median(p_imp)) * eta_d
        terminal = opt.TerminalValue(
            usable_kwh=usable, breakpoints_kwh=(), slopes_eur_kwh=(slope,)
        )
        soc0 = min(max(state.soc_kwh, b.soc_min_kwh), b.soc_max_kwh)
        p_exp, _ = opt.clamp_exports(p_imp, p_exp)
        return opt.Problem(
            steps=h,
            step_h=DT_H,
            import_price=p_imp,
            export_price=p_exp,
            load_kwh=(load + b.standby_kw) * DT_H,
            pv_kwh=pv * DT_H,
            battery=battery,
            inverter=inverter,
            soc0_kwh=soc0,
            terminal=terminal,
        )

    def decide(self, state: State, info: Info) -> float:
        opt = load_ems("optimizer")
        g = self.diagnostics
        try:
            problem = self.build_problem(state, info)
            t0 = time.perf_counter()
            plan = opt.solve_plan(problem, time_limit_s=self.time_limit)
            g["solve_time_s"] += time.perf_counter() - t0
        except (opt.SolveError, opt.SolveTimeout):
            g["failures"] += 1
            return 0.0
        self.last_plan = plan
        if g["solves"] == 0:
            g["objective_eur"] = plan.objective_eur  # plan made at the start of the run
            # Length of that plan in quarters (prices known to the end of the day,
            # capped at ``max_h``). The terminal value's median price is taken over
            # exactly this window.
            g["objective_steps"] = problem.steps
        g["solves"] += 1
        first = plan.steps[0]
        g["simultaneous_steps"] += int(0 in plan.simultaneous_steps)
        return float(first.charge_ac_kwh - first.discharge_ac_kwh) / DT_H
