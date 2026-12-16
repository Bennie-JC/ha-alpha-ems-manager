"""Scenario comparison on one synthetic day: export, self-consumption and hold, each
with and without netting, on the production optimizer (``ems.optimizer``).

Variants are forced by constraining the production LP, not by re-implementing physics:

* ``export``: free plan, battery export and grid charging allowed, export margin 0;
* ``self_consumption``: battery export blocked (``battery_export_blocked``) and
  PV-only charging;
* ``hold``: every charge and discharge column zeroed
  (``build_and_solve(_zeroed=...)``).

``netting`` plans with the export price lifted to the import price (full netting credit)
and settles the credit with the twin's chronological ``net_metering_credit``.

Every variant is valued the same way: ``net = cash flow + terminal value - wear``.
The terminal value is the one ``EmsLP`` uses (``terminal_frac x median import price x
eta_d`` per DC kWh above the floor), so held energy is not free and exported energy is
not lost. A variant the LP cannot satisfy is reported as ``infeasible``.

Optional replay (``--replay <path>`` or ``TWIN_REPLAY``): one day (96 quarters) read
from a CSV with columns ``load_kw, pv_kw, spot_eur_kwh`` that lives OUTSIDE the
repository; a path inside a git work tree is refused. Nothing replay-derived is ever
written to a file: the aggregated result is only printed, after ``check_output``, and
errors never echo file contents. Without a replay path the harness runs synthetic only.

Only frames tagged synthetic (``generate_day`` or a preset) are accepted unless
``allow_external=True``. Output is a plain dict / markdown with no dates or series, and
is passed through the twin's ``check_output`` size guard. Nothing is written to any
inverter; the reserve and the inverter's own discharge cutoff are never touched (the
battery floor is the twin's ``soc_min_frac``).
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

from .battery import BatteryParams
from .ems_core import load_ems
from .frame import DT_H
from .integration_shim import PACKAGE
from .private_run import check_output, inside_git_worktree
from .strategies.ems_lp import NO_AC_LIMIT_KW, _pin_single_thread
from .synthetic import generate
from .tariff import TariffParams

VARIANTS = ("export", "self_consumption", "hold")
NETTING_YEAR = 2026
TOL = 1e-6
PRESETS = ("summer_day", "winter_day", "tie_3515_345")
TIE_IMPORT, TIE_EXPORT = 0.3515, 0.345  # the 0.0065 netting-gap case
DEFAULT_MARGIN = 0.01


DAY_DATES = {"summer": "2026-06-05", "winter": "2026-01-14"}  # generic days


def generate_day(kind: str = "summer", seed: int = 42, kwp: float = 4.0):
    """One synthetic day (96 quarters) of ``generate(2026)``, tagged synthetic."""
    if kind not in DAY_DATES:
        raise ValueError(f"unknown day kind {kind!r}; choose {', '.join(DAY_DATES)}")
    day = generate(year=2026, seed=seed, kwp=kwp).loc[DAY_DATES[kind]].copy()
    day.attrs["synthetic"] = True
    return day


@dataclass(frozen=True)
class Scenario:
    name: str
    load_kw: tuple
    pv_kw: tuple
    import_price: tuple
    export_price: tuple
    synthetic: bool = True


def scenario_from_frame(
    name: str, frame: pd.DataFrame, allow_external: bool = False
) -> Scenario:
    """Day frame under the 2026 tariff; refuses frames not tagged synthetic."""
    if not allow_external and not frame.attrs.get("synthetic", False):
        raise ValueError(
            "only synthetic frames are accepted (use synthetic.generate_day)"
        )
    spot = frame["spot_eur_kwh"].to_numpy(float)
    t = TariffParams.scenario("2026")
    return Scenario(
        name,
        tuple(frame["load_kw"].to_numpy(float)),
        tuple(frame["pv_kw"].to_numpy(float)),
        tuple(np.asarray(t.import_price(spot), float)),
        tuple(np.asarray(t.export_price(spot), float)),
        synthetic=bool(frame.attrs.get("synthetic", False)),
    )


REPLAY_COLUMNS = ("load_kw", "pv_kw", "spot_eur_kwh")


def load_replay(path) -> Scenario:
    """One replayed day from a CSV outside the repo. Errors never echo file contents."""
    p = Path(path)
    if inside_git_worktree(p):
        raise ValueError(
            "refusing a replay file inside a git work tree (privacy); "
            "keep it outside the repository"
        )
    if not p.is_file():
        raise ValueError("replay path is not a readable file")
    df = pd.read_csv(p)
    if set(REPLAY_COLUMNS) - set(df.columns):
        raise ValueError(f"replay file needs the columns {', '.join(REPLAY_COLUMNS)}")
    df = df[list(REPLAY_COLUMNS)].apply(pd.to_numeric, errors="coerce")
    if len(df) != 96 or not np.isfinite(df.to_numpy(float)).all():
        raise ValueError("replay file must hold exactly 96 finite quarter rows")
    if (df[["load_kw", "pv_kw"]] < 0).any().any():
        raise ValueError("replay load_kw and pv_kw must not be negative")
    return scenario_from_frame("replay", df, allow_external=True)


def preset(name: str) -> Scenario:
    if name == "summer_day":
        return scenario_from_frame(name, generate_day("summer"))
    if name == "winter_day":
        return scenario_from_frame(name, generate_day("winter"))
    if name == "tie_3515_345":
        base = scenario_from_frame(name, generate_day("summer"))
        n = len(base.load_kw)
        return replace(
            base, import_price=(TIE_IMPORT,) * n, export_price=(TIE_EXPORT,) * n
        )
    raise ValueError(f"unknown preset {name!r}; choose one of {', '.join(PRESETS)}")


def _specs(battery: BatteryParams, wear: float):
    load_ems("assets")
    bat = importlib.import_module(f"{PACKAGE}.ems.assets.battery")
    pv = importlib.import_module(f"{PACKAGE}.ems.assets.pv")
    eta_c, eta_d = battery.lp_efficiency("top")
    limit = battery.inverter_ac_kw
    spec = bat.BatterySpec(
        capacity_kwh=battery.capacity_kwh,
        min_soc_frac=battery.soc_min_frac,
        max_soc_frac=battery.soc_max_frac,
        max_charge_kw=battery.max_charge_kw,
        max_discharge_kw=battery.max_discharge_kw,
        bands=(
            bat.EfficiencyBand(
                max(battery.max_charge_kw, battery.max_discharge_kw), eta_c, eta_d
            ),
        ),
        standby_kw=0.0,
        wear_eur_per_dc_kwh=wear,
    )
    inv = pv.InverterSpec(
        max_ac_kw=limit if limit is not None else NO_AC_LIMIT_KW,
        curtail_supported=limit is not None,
    )
    return spec, inv, eta_d


def _problem(
    sc: Scenario,
    battery: BatteryParams,
    wear: float,
    netting: bool,
    margin: float,
    **extra,
):
    opt = load_ems("optimizer")
    spec, inv, eta_d = _specs(battery, wear)
    p_imp = np.asarray(sc.import_price, float)
    p_exp = np.asarray(sc.export_price, float)
    if netting:
        p_exp = p_imp.copy()  # netted export is credited at the import price
    p_exp, _ = opt.clamp_exports(list(p_imp), list(p_exp))
    slope = (
        0.8 * float(np.median(sc.import_price)) * eta_d
    )  # EmsLP terminal_frac default
    terminal = opt.TerminalValue(
        usable_kwh=spec.usable_kwh, breakpoints_kwh=(), slopes_eur_kwh=(slope,)
    )
    n = len(sc.load_kw)
    return opt.Problem(
        steps=n,
        step_h=DT_H,
        import_price=list(p_imp),
        export_price=p_exp,
        load_kwh=np.asarray(sc.load_kw) * DT_H,
        pv_kwh=np.asarray(sc.pv_kw) * DT_H,
        battery=spec,
        inverter=inv,
        soc0_kwh=battery.initial_soc_kwh,
        terminal=terminal,
        export_margin_eur_kwh=margin,
        **extra,
    ), terminal


def _solve(opt, problem, zeroed=frozenset()):
    raw = opt.build_and_solve(problem, time_limit_s=30.0, _zeroed=zeroed)
    return importlib.import_module(f"{opt.__name__}.result").to_plan(problem, raw)


def _settle(
    sc: Scenario, plan, battery: BatteryParams, terminal, wear: float, netting: bool
) -> dict:
    """Net EUR of a plan from its per-step flows, with the shared terminal value."""
    imp = np.array([s.import_kwh for s in plan.steps])
    exp = np.array([s.export_kwh for s in plan.steps])
    chg = np.array([s.charge_ac_kwh for s in plan.steps])
    dis = np.array([s.discharge_ac_kwh for s in plan.steps])
    p_imp, p_exp = (
        np.asarray(sc.import_price, float),
        np.asarray(sc.export_price, float),
    )
    cash = float(exp @ p_exp - imp @ p_imp)
    if netting:
        years = np.full(len(imp), NETTING_YEAR)
        credit = TariffParams.scenario("2026").net_metering_credit(
            years, imp / DT_H, exp / DT_H, p_imp, p_exp
        )
        cash += credit
    _, eta_d = battery.lp_efficiency("top")
    wear_eur = float(dis.sum() / eta_d * wear)
    term = float(terminal.value(plan.end_soc_kwh - battery.soc_min_kwh))
    return {
        "status": "ok",
        "net_eur": cash + term - wear_eur,
        "cash_eur": cash,
        "throughput_kwh": float(chg.sum() + dis.sum()),
        "wear_eur": wear_eur,
        "terminal_eur": term,
        "end_soc_kwh": float(plan.end_soc_kwh),
    }


def _classify(plan) -> str:
    """Free LP plan as a variant: no battery use = hold, no battery export = self."""
    dis = sum(s.discharge_ac_kwh for s in plan.steps)
    chg = sum(s.charge_ac_kwh for s in plan.steps)
    if dis + chg < TOL:
        return "hold"
    # Energy is fungible: export beyond the PV that is neither stored nor consumed
    # in this step came from the battery (the blocked variant has export <= pv_used).
    to_grid = sum(
        max(0.0, s.export_kwh - max(0.0, s.pv_used_kwh - s.charge_ac_kwh))
        for s in plan.steps
    )
    return "export" if to_grid > TOL else "self_consumption"


def compare(
    sc: Scenario,
    battery: BatteryParams | None = None,
    margin: float = DEFAULT_MARGIN,
    wear: float | None = None,
    allow_external: bool = False,
) -> dict:
    """Six variants plus the free LP choice, as a nested dict."""
    if not sc.synthetic and not allow_external:
        raise ValueError("only synthetic scenarios are accepted")
    battery = battery or BatteryParams()
    wear = battery.degradation_eur_kwh if wear is None else wear
    _pin_single_thread()
    opt = load_ems("optimizer")
    n = len(sc.load_kw)
    out: dict = {
        "scenario": sc.name,
        "export_margin_eur_kwh": margin,
        "wear_eur_kwh": wear,
        "variants": {},
    }
    chosen = {}
    for netting in (False, True):
        tag = "netting" if netting else "plain"
        forced = {
            "export": ({}, frozenset(), 0.0),
            "self_consumption": (
                {"battery_export_blocked": True, "pv_only_charge": [True] * n},
                frozenset(),
                0.0,
            ),
            "hold": (
                {},
                frozenset(
                    {(k, t) for k in ("charge_ac", "discharge_ac") for t in range(n)}
                ),
                0.0,
            ),
        }
        for name, (extra, zeroed, m) in forced.items():
            key = f"{name}_{tag}"
            try:
                problem, terminal = _problem(sc, battery, wear, netting, m, **extra)
                plan = _solve(opt, problem, zeroed)
                out["variants"][key] = _settle(
                    sc, plan, battery, terminal, wear, netting
                )
            except (opt.SolveError, opt.SolveTimeout):
                out["variants"][key] = {"status": "infeasible"}
        try:
            problem, _ = _problem(sc, battery, wear, netting, margin)
            chosen[tag] = _classify(_solve(opt, problem))
        except (opt.SolveError, opt.SolveTimeout):
            chosen[tag] = "infeasible"
    out["lp_chose"] = chosen
    return out


def sweep(
    sc: Scenario, margins=(0.0, 0.0065, 0.01, 0.02), wears=(0.0, 0.04), battery=None
) -> dict:
    """LP choice and self-consumption minus export net EUR, per margin and wear."""
    res = {}
    for w in wears:
        for m in margins:
            r = compare(sc, battery, margin=m, wear=w, allow_external=True)
            v = r["variants"]
            a, b = v["self_consumption_plain"], v["export_plain"]
            diff = (
                a["net_eur"] - b["net_eur"]
                if a["status"] == b["status"] == "ok"
                else None
            )
            res[f"m{m:g}_w{w:g}"] = {
                "lp_chose": r["lp_chose"]["plain"],
                "self_minus_export_eur": diff,
            }
    return res


def _round(obj, nd=4):
    if isinstance(obj, dict):
        return {k: _round(v, nd) for k, v in obj.items()}
    return round(obj, nd) if isinstance(obj, float) else obj


def to_markdown(result: dict) -> str:
    cols = ("net_eur", "throughput_kwh", "wear_eur", "terminal_eur", "end_soc_kwh")
    lines = [
        f"### {result['scenario']} (margin {result['export_margin_eur_kwh']}, "
        f"wear {result['wear_eur_kwh']})",
        "",
        "| variant | " + " | ".join(cols) + " |",
        "|---|" + "---|" * len(cols),
    ]
    for name, v in result["variants"].items():
        cells = (
            [str(v.get(c, "")) for c in cols]
            if v["status"] == "ok"
            else ["infeasible"] * len(cols)
        )
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines += ["", f"LP chose: {json.dumps(result['lp_chose'])}", ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--preset", choices=PRESETS, default="tie_3515_345")
    ap.add_argument("--margin", type=float, default=DEFAULT_MARGIN)
    ap.add_argument("--wear", type=float, default=None)
    ap.add_argument("--sweep", action="store_true", help="sweep export margin and wear")
    ap.add_argument(
        "--replay",
        default=os.environ.get("TWIN_REPLAY"),
        help="CSV of one replayed day OUTSIDE the repo (default: env TWIN_REPLAY)",
    )
    ap.add_argument("--format", choices=("md", "json"), default="md")
    a = ap.parse_args(argv)
    try:
        sc = load_replay(a.replay) if a.replay else preset(a.preset)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    if a.sweep:
        result = {"scenario": sc.name, "sweep": _round(sweep(sc))}
        text = json.dumps(result, indent=1)
    else:
        result = _round(
            compare(sc, margin=a.margin, wear=a.wear, allow_external=bool(a.replay))
        )
        text = to_markdown(result) if a.format == "md" else json.dumps(result, indent=1)
    check_output(result)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
