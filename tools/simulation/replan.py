"""Hourly re-plan loop with the production LP over a rolling horizon.

At every hour ``t`` the loop builds a ``Problem`` over the next ``horizon_h``
hours from information available at ``t``, solves it with the production
``ems.optimizer.model.build_and_solve`` (HiGHS), executes only the first hour
against the ACTUAL load and PV, and carries the SoC forward.

Decision-time information:

* Load and PV for hours >= ``t`` come from the forecast columns (or the
  substituted series), never from actuals. Actuals only settle hour ``t``.
* Prices are visible up to ``known_until(t)``: the end of today, plus
  tomorrow from ``price_known_until_hour`` onwards (UTC). A later hour gets
  the price of the same hour on the latest earlier day that is known (a
  persistence guess); the real price never enters the ``Problem``.
"""

from __future__ import annotations

import argparse
import dataclasses
import math
import random
from collections.abc import Sequence
from datetime import datetime, timedelta

from .assumptions import Assumptions
from .bundle import Bundle

# ``privacy`` puts ``tools/`` on ``sys.path`` before ``strategy_sim`` is imported.
from .privacy import check_sim_output  # noqa: F401

import strategy_sim  # isort: skip

DEFAULT_TIME_LIMIT_S = 20.0
#: The inverter limit is not a simulation parameter; keep it non-binding.
_INVERTER_KW = 50.0
_EPS = 1e-9


class ReplanError(ValueError):
    """The loop cannot run with these inputs."""


def known_until(t: datetime, price_known_hour: int) -> datetime:
    """First timestamp whose price is NOT known at ``t`` (UTC day boundaries)."""
    midnight = t.replace(hour=0, minute=0, second=0, microsecond=0)
    days = 1 if t.hour < price_known_hour else 2
    return midnight + timedelta(days=days)


def noisy(series: Sequence[float], sigma: float, seed: int, salt: str) -> list[float]:
    """Seeded multiplicative log-normal error; depends on no actual value."""
    if sigma <= 0:
        return [float(v) for v in series]
    rng = random.Random(f"{seed}:{salt}")
    return [float(v) * math.exp(rng.gauss(0.0, sigma)) for v in series]


def _specs(a: Assumptions):
    p = argparse.Namespace(
        capacity_kwh=a.capacity_kwh,
        min_soc=a.min_soc,
        max_soc=a.max_soc,
        max_kw=max(a.max_charge_kw, a.max_discharge_kw),
        eta=a.efficiency_one_way,
        wear_eur_per_kwh=a.wear_eur_per_kwh,
        inverter_kw=_INVERTER_KW,
    )
    battery, inverter = strategy_sim.build_specs(p)
    battery = dataclasses.replace(
        battery,
        max_charge_kw=a.max_charge_kw,
        max_discharge_kw=a.max_discharge_kw,
    )
    return battery, inverter


class Replanner:
    """Holds the series and builds the decision-time ``Problem`` per hour."""

    def __init__(
        self,
        bundle: Bundle,
        assumptions: Assumptions,
        *,
        forecast_load: Sequence[float] | None = None,
        forecast_pv: Sequence[float] | None = None,
        noise_sigma: float = 0.0,
    ) -> None:
        rows = bundle.rows
        n = len(rows)
        self.bundle = bundle
        self.a = assumptions
        self.stamps = [r.timestamp for r in rows]
        self.imp = [r.import_price_eur_kwh for r in rows]
        self.exp = [r.export_price_eur_kwh for r in rows]
        self.act_load = [r.actual_load_kwh for r in rows]
        self.act_pv = [r.actual_pv_kwh for r in rows]
        load = [r.forecast_load_kwh for r in rows]
        pv = [r.forecast_pv_kwh for r in rows]
        if assumptions.forecast_source == "perfect":
            load, pv = list(self.act_load), list(self.act_pv)
        if forecast_load is not None:
            if len(forecast_load) != n:
                raise ReplanError("forecast_load must have one value per bundle row")
            load = [float(v) for v in forecast_load]
        if forecast_pv is not None:
            if len(forecast_pv) != n:
                raise ReplanError("forecast_pv must have one value per bundle row")
            pv = [float(v) for v in forecast_pv]
        seed = assumptions.seed
        self.fc_load = noisy(load, noise_sigma, seed, "load")
        self.fc_pv = noisy(pv, noise_sigma, seed, "pv")
        self.battery, self.inverter = _specs(assumptions)
        self.model = strategy_sim.import_integration("ems.optimizer.model")
        self.terminal_mod = strategy_sim.import_integration("ems.optimizer.terminal")

    def _forecast(self, i: int, t: int, actual: list[float], fc: list[float]) -> float:
        if self.a.forecast_source == "persistence" and i >= t:
            j = i - 24 * ((i - t) // 24 + 1)
            return actual[j] if j >= 0 else fc[i]
        return fc[i]

    def price(self, i: int, t: int) -> tuple[float, float]:
        """Import and export price of hour ``i`` as known at hour ``t``."""
        if self.a.tariff_regime == "flat":
            return self.imp[0], self.exp[0]
        limit = known_until(self.stamps[t], self.a.price_known_until_hour)
        j = i
        while self.stamps[j] >= limit and j - 24 >= 0:
            j -= 24
        if self.stamps[j] >= limit:  # no earlier day: repeat the last known hour
            j = max(k for k in range(t + 1) if self.stamps[k] < limit)
        return self.imp[j], self.exp[j]

    def problem(self, t: int, soc_kwh: float):
        """The ``Problem`` of hour ``t``: only information available at ``t``."""
        a = self.a
        steps = min(a.horizon_h, len(self.stamps) - t)
        idx = range(t, t + steps)
        prices = [self.price(i, t) for i in idx]
        imp = [p[0] for p in prices]
        exp, _ = self.model.clamp_exports(imp, [p[1] for p in prices])
        load = [self._forecast(i, t, self.act_load, self.fc_load) for i in idx]
        pv = [self._forecast(i, t, self.act_pv, self.fc_pv) for i in idx]
        extra: dict = {}
        if a.reserve_kind == "constant_floor":
            extra["emergency_floor_frac"] = (a.reserve_frac,) * steps
        usable = a.capacity_kwh * (a.max_soc - a.min_soc)
        if a.end_soc_value_eur_kwh > 0:
            extra["terminal"] = self.terminal_mod.TerminalValue(
                usable_kwh=usable,
                breakpoints_kwh=(),
                slopes_eur_kwh=(a.end_soc_value_eur_kwh,),
            )
        return self.model.Problem(
            steps=steps,
            step_h=1.0,
            import_price=imp,
            export_price=exp,
            load_kwh=load,
            pv_kwh=pv,
            battery=self.battery,
            inverter=self.inverter,
            soc0_kwh=soc_kwh,
            **extra,
        )


def run_replan(
    bundle: Bundle,
    assumptions: Assumptions,
    *,
    forecast_load: Sequence[float] | None = None,
    forecast_pv: Sequence[float] | None = None,
    noise_sigma: float = 0.0,
    max_hours: int | None = None,
    time_limit_s: float = DEFAULT_TIME_LIMIT_S,
) -> dict:
    """Run the loop; returns ``{"results": {...}, "hours": [per-hour records]}``.

    ``forecast_load`` replaces the bundle's forecast-load column (one value per
    row); scenario code uses it to test a variant series. ``hours`` stays in
    memory (decisions for tests); only ``results`` is written to disk.
    """
    a = assumptions
    rp = Replanner(
        bundle,
        a,
        forecast_load=forecast_load,
        forecast_pv=forecast_pv,
        noise_sigma=noise_sigma,
    )
    n = len(bundle.rows)
    count = n if max_hours is None else min(n, max_hours)
    eta = a.efficiency_one_way
    floor = a.capacity_kwh * a.min_soc
    ceil = a.capacity_kwh * a.max_soc
    soc = min(max(a.capacity_kwh * a.start_soc, floor), ceil)
    soc_start = soc
    tot = dict.fromkeys(("net", "imp", "exp", "charge", "discharge", "wear"), 0.0)
    failures = 0
    hours: list[dict] = []
    balance: list[dict] = []
    for t in range(count):
        problem = rp.problem(t, soc)
        try:
            raw = rp.model.build_and_solve(problem, time_limit_s=time_limit_s)
            c, d = float(raw.charge_ac_kwh[0]), float(raw.discharge_ac_kwh[0])
        except rp.model.SolveError:
            failures += 1
            c = d = 0.0
        # Execute hour t against ACTUAL load and PV; the battery follows the plan.
        new_soc = min(max(soc + c * eta - d / eta, floor), ceil)
        net = rp.act_load[t] - rp.act_pv[t] + c - d
        imp, exp = max(net, 0.0), max(-net, 0.0)
        export_price = min(rp.exp[t], rp.imp[t])
        wear = a.wear_eur_per_kwh * (d / eta + c * eta)
        tot["net"] += exp * export_price - imp * rp.imp[t] - wear
        tot["imp"] += imp
        tot["exp"] += exp
        tot["charge"] += c
        tot["discharge"] += d
        tot["wear"] += wear
        hours.append({"charge_ac_kwh": c, "discharge_ac_kwh": d, "soc_kwh": new_soc})
        # One hour step, so kWh equals kW. Battery: positive = discharge.
        balance.append(
            {
                "hour": t,
                "battery_kw": round(d - c, 6),
                "pv_kw": round(rp.act_pv[t], 6),
                "house_kw": round(rp.act_load[t], 6),
                "net_grid_kw": round(net, 6),
            }
        )
        soc = new_soc
    losses = tot["charge"] - tot["discharge"] - (soc - soc_start)
    corrected = tot["net"] + a.end_soc_value_eur_kwh * (soc - soc_start)
    results = {
        "net_eur": tot["net"],
        "imported_kwh": tot["imp"],
        "exported_kwh": tot["exp"],
        "cycles": tot["discharge"] / a.capacity_kwh,
        "wear_eur": tot["wear"],
        "losses_kwh": losses,
        "end_soc_kwh": soc,
        "soc_corrected_net_eur": corrected,
        "hours_simulated": count,
        "solve_failures": failures,
        # Basis of every export figure above: the net meter, not the battery.
        "export_basis": "net_grid",
        "balance_basis": (
            "battery_kw positive=discharge; net_grid_kw positive=import, "
            "negative=export (net of PV and battery); "
            "battery + pv - house = -net_grid"
        ),
        "hourly_balance": balance,
    }
    return {"results": results, "hours": hours}
